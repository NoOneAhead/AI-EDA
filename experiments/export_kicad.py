"""Lossless editable KiCad 8/9 exporter (.kicad_pcb, .kicad_sch, .net, .kicad_pro) + independent readback verifier.

Converts any AI-EDA `design.json` (+ `schematic.json`) into editable KiCad project files with exact
coordinate transformation (AI-EDA Y-up um -> KiCad Y-down mm), full copper layers/stackup, footprints,
pads, net bindings, tracks, vias, planes/split zones, NPTH mounting holes, and silkscreen.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from device_library import parse_sexpr, _atom, _child, _children

try:
    from fab_pack import DEFAULT_SMT_MAP as _PUBLIC_LCSC_MAP
except Exception:
    _PUBLIC_LCSC_MAP = {}


def _part_lcsc_and_mfg(design: dict[str, Any], mpn: str) -> tuple[str, str]:
    """Return public (lcsc_order_code, manufacturer) metadata without scraping proprietary libraries."""
    lcsc = str((_PUBLIC_LCSC_MAP.get(mpn) or {}).get("lcsc") or "")
    mfg = ""
    for bucket in ("verified_parts", "provisional_parts", "third_party_kicad_parts"):
        entry = (design.get(bucket) or {}).get(mpn)
        if isinstance(entry, dict) and entry.get("manufacturer"):
            mfg = str(entry["manufacturer"])
            break
    return lcsc, mfg


def resolve_atlas_root() -> Path | None:
    """Locate an optional local OpenHardwareAtlas checkout without hardcoding machine paths.

    Resolution order:
      1. `OPENHARDWARE_ATLAS_ROOT` environment variable
      2. `OPENHARDWAREATLAS_ROOT` environment variable (legacy alias)
      3. Sibling directory `../OpenHardwareAtlas` next to the AI-EDA repository root
    Returns None when absent so callers degrade gracefully.
    """
    env_val = os.environ.get("OPENHARDWARE_ATLAS_ROOT") or os.environ.get("OPENHARDWAREATLAS_ROOT")
    if env_val:
        cand = Path(env_val)
        return cand if cand.is_dir() else None
    sibling = Path(__file__).resolve().parents[2] / "OpenHardwareAtlas"
    return sibling if sibling.is_dir() else None


def find_kicad_cli() -> str | None:
    """Locate kicad-cli on PATH or standard KiCad install directories."""
    found = shutil.which("kicad-cli")
    if found:
        return found
    candidates: list[Path] = []
    if sys.platform == "win32":
        roots = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "KiCad",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad",
        ]
        for r in roots:
            if r.is_dir():
                candidates.extend(sorted(r.glob("*/bin/kicad-cli.exe"), reverse=True))
                direct = r / "bin" / "kicad-cli.exe"
                if direct.is_file():
                    candidates.append(direct)
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
    else:
        candidates.extend([Path("/usr/bin/kicad-cli"), Path("/usr/local/bin/kicad-cli")])
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _uid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"aieda.kicad.{seed}"))


def _q(text: str) -> str:
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _f(v: float) -> str:
    if abs(v) < 1e-9:
        v = 0.0
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _layer_name(layer: int, total_layers: int) -> str:
    if layer == 1:
        return "F.Cu"
    if layer == total_layers:
        return "B.Cu"
    return f"In{layer - 1}.Cu"


def _to_kicad_xy(x_um: float, y_um: float, board_h_um: float) -> tuple[float, float]:
    return (x_um / 1000.0, (board_h_um - y_um) / 1000.0)


def _pad_is_pth(land: dict[str, Any]) -> tuple[bool, float]:
    pth = land.get("pth_um")
    if isinstance(pth, (list, tuple)) and pth:
        # AI-EDA encodes PTH as [tool_um, finished_um, ...]
        dia = float(pth[1]) if len(pth) >= 2 and isinstance(pth[1], (int, float)) and pth[1] > 0 else float(pth[0])
        if dia > 0:
            return True, dia / 1000.0
    elif isinstance(pth, (int, float)) and pth > 0:
        return True, float(pth) / 1000.0
    for key in ("drill", "hole_um", "drill_um", "finished"):
        val = land.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return True, float(val) / 1000.0
    return False, 0.0


def build_kicad_pcb(design: dict[str, Any], name: str = "aieda_board") -> str:
    """Emit a lossless, editable KiCad 8 `.kicad_pcb` S-expression from AI-EDA `design.json`."""
    board = design["board"]
    routes = design.get("routes") or []
    bw_um, bh_um = float(board["size"][0]), float(board["size"][1])
    bw_mm, bh_mm = bw_um / 1000.0, bh_um / 1000.0
    copper_um = board.get("copper") or [35, 35]
    dielectric_um = board.get("dielectric") or [1500]
    n_layers = len(copper_um)
    nom_thick_mm = (
        float(design.get("laminate", {}).get("nominal_board_um", 0)) / 1000.0
        or round((sum(copper_um) + sum(dielectric_um)) / 1000.0, 3)
    )

    # Collect canonical sorted net table (0 = "")
    net_names: set[str] = set()
    for p in board.get("parts") or []:
        for net in (p.get("bind") or {}).values():
            if net and net != "-":
                net_names.add(str(net))
    for r in routes:
        if r.get("net"):
            net_names.add(str(r["net"]))
    for net in (board.get("planes") or {}).values():
        if net:
            net_names.add(str(net))
    for z in board.get("zones") or []:
        if z.get("net"):
            net_names.add(str(z["net"]))
    net_id: dict[str, int] = {"": 0}
    for idx, nname in enumerate(sorted(net_names), start=1):
        net_id[nname] = idx

    out: list[str] = [
        "(kicad_pcb",
        "  (version 20240108)",
        '  (generator "aieda")',
        '  (generator_version "1.0.0")',
        "  (general",
        f"    (thickness {_f(nom_thick_mm)})",
        "    (legacy_teardrops no)",
        "  )",
        '  (paper "A4")',
        "  (title_block",
        f"    (title {_q(name)})",
        '    (comment 1 "Exported from AI-EDA editable design.json")',
        "  )",
        "  (layers",
        '    (0 "F.Cu" signal)',
    ]
    for l in range(2, n_layers):
        ltype = "power" if str(l) in (board.get("planes") or {}) or any(z.get("layer") == l for z in board.get("zones") or []) else "signal"
        out.append(f'    ({l - 1} "In{l - 1}.Cu" {ltype})')
    out.extend(
        [
            '    (31 "B.Cu" signal)',
            '    (32 "B.Adhes" user "B.Adhesive")',
            '    (33 "F.Adhes" user "F.Adhesive")',
            '    (34 "B.Paste" user)',
            '    (35 "F.Paste" user)',
            '    (36 "B.SilkS" user "B.Silkscreen")',
            '    (37 "F.SilkS" user "F.Silkscreen")',
            '    (38 "B.Mask" user)',
            '    (39 "F.Mask" user)',
            '    (44 "Edge.Cuts" user)',
            '    (46 "B.CrtYd" user "B.Courtyard")',
            '    (47 "F.CrtYd" user "F.Courtyard")',
            '    (48 "B.Fab" user)',
            '    (49 "F.Fab" user)',
            "  )",
            "  (setup",
            "    (stackup",
            '      (layer "F.SilkS" (type "Top Silk Screen"))',
            '      (layer "F.Paste" (type "Top Solder Paste"))',
            '      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))',
        ]
    )
    for idx in range(n_layers):
        lname = _layer_name(idx + 1, n_layers)
        out.append(f'      (layer "{lname}" (type "copper") (thickness {_f(copper_um[idx] / 1000.0)}))')
        if idx < len(dielectric_um):
            out.append(
                f'      (layer "dielectric {idx + 1}" (type "core") (thickness {_f(dielectric_um[idx] / 1000.0)}) (material "FR4") (epsilon_r 4.5))'
            )
    out.extend(
        [
            '      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))',
            '      (layer "B.Paste" (type "Bottom Solder Paste"))',
            '      (layer "B.SilkS" (type "Bottom Silk Screen"))',
            '      (copper_finish "ENIG")',
            "    )",
            "    (pad_to_mask_clearance 0.05)",
            "  )",
        ]
    )

    # Net declarations
    for nname, nid in sorted(net_id.items(), key=lambda kv: kv[1]):
        out.append(f"  (net {nid} {_q(nname)})")

    # Board outline polygon (Edge.Cuts)
    raw_outline = board.get("outline") or [[0, 0], [bw_um, 0], [bw_um, bh_um], [0, bh_um]]
    has_custom_outline = bool(board.get("outline")) and len(board.get("outline") or []) > 4
    pts = [_to_kicad_xy(pt[0], pt[1], bh_um) for pt in raw_outline]
    if pts and pts[0] != pts[-1]:
        pts.append(pts[0])
    for i, (a, z) in enumerate(zip(pts, pts[1:])):
        out.append(
            f'  (gr_line (start {_f(a[0])} {_f(a[1])}) (end {_f(z[0])} {_f(z[1])}) '
            f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{_uid(f"edge.{i}")}"))'
        )
    # Interior board cutouts only (skip border-touching cutouts already carved by custom outline polygon)
    for ci, cutout in enumerate(board.get("cutouts") or []):
        lo, hi = cutout
        if has_custom_outline and (
            float(lo[0]) <= 1.0
            or float(lo[1]) <= 1.0
            or float(hi[0]) >= bw_um - 1.0
            or float(hi[1]) >= bh_um - 1.0
        ):
            continue
        cpts = [
            _to_kicad_xy(lo[0], lo[1], bh_um),
            _to_kicad_xy(hi[0], lo[1], bh_um),
            _to_kicad_xy(hi[0], hi[1], bh_um),
            _to_kicad_xy(lo[0], hi[1], bh_um),
        ]
        cpts.append(cpts[0])
        for j, (a, z) in enumerate(zip(cpts, cpts[1:])):
            out.append(
                f'  (gr_line (start {_f(a[0])} {_f(a[1])}) (end {_f(z[0])} {_f(z[1])}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{_uid(f"cut.{ci}.{j}")}"))'
            )

    # NPTH mounting holes
    for hi, hole in enumerate(board.get("npth") or []):
        at, dia_um = hole[0], float(hole[1])
        hx, hy = _to_kicad_xy(at[0], at[1], bh_um)
        dia_mm = dia_um / 1000.0
        out.extend(
            [
                f'  (footprint "MountingHole:NPTH_{_f(dia_mm)}mm"',
                '    (layer "F.Cu")',
                f'    (uuid "{_uid(f"npth.{hi}")}")',
                f"    (at {_f(hx)} {_f(hy)})",
                f'    (property "Reference" "H{hi + 1}" (at 0 0 0) (layer "F.SilkS") (hide yes) (uuid "{_uid(f"npth.{hi}.ref")}"))',
                f'    (property "Value" "NPTH_{_f(dia_mm)}mm" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "{_uid(f"npth.{hi}.val")}"))',
                f'    (pad "" np_thru_hole circle (at 0 0) (size {_f(dia_mm)} {_f(dia_mm)}) (drill {_f(dia_mm)}) (layers "*.Cu" "*.Mask") (uuid "{_uid(f"npth.{hi}.pad")}"))',
                "  )",
            ]
        )

    # Component footprints
    vip_vias: list[tuple[float, float, float, float, int, str, str]] = []
    for p in board.get("parts") or []:
        ref = str(p["id"])
        mpn = str(p["mpn"])
        pkg = p.get("package") or {}
        pkg_kind = str(pkg.get("kind") or "PART")
        bottom = bool(p.get("bottom", False))
        flayer = "B.Cu" if bottom else "F.Cu"
        silk_l = "B.SilkS" if bottom else "F.SilkS"
        fab_l = "B.Fab" if bottom else "F.Fab"
        crt_l = "B.CrtYd" if bottom else "F.CrtYd"
        paste_l = "B.Paste" if bottom else "F.Paste"
        mask_l = "B.Mask" if bottom else "F.Mask"
        fx, fy = _to_kicad_xy(p["at"][0], p["at"][1], bh_um)
        rot_deg = int(p.get("rot", 0)) % 360
        # In KiCad, footprint rotation is CCW on screen (Y-down), which matches AI-EDA CCW rotation on Y-up!
        # Wait: let's keep exact pad placement by computing exact pad local coords matching AI-EDA transform!
        # Since AI-EDA maps (u, v) -> (ax + u*side*ca - v*sa, ay + v*ca + u*side*sa) in Y-up,
        # in KiCad Y-down (dx = +u*side*ca - v*sa, dy = -(v*ca + u*side*sa)):
        # KiCad transforms pad local (lx, ly) with footprint angle theta by:
        #   dx =  lx*cos(theta) + ly*sin(theta)
        #   dy = -lx*sin(theta) + ly*cos(theta)
        # Setting theta = rot_deg and (lx, ly) = (u*side, -v):
        #   dx =  (u*side)*ca + (-v)*sa = u*side*ca - v*sa  (EXACT MATCH!)
        #   dy = -(u*side)*sa + (-v)*ca = -(v*ca + u*side*sa) (EXACT MATCH!)
        side = -1.0 if bottom else 1.0
        body = pkg.get("body") or [1200, 900]
        bo = pkg.get("body_offset") or [0, 0]
        hw, hh = (float(body[0]) / 2000.0), (float(body[1]) / 2000.0)
        ox, oy = (float(bo[0]) / 1000.0) * side, -(float(bo[1]) / 1000.0)
        val = str((pkg.get("parameters") or {}).get("value") or mpn)

        txt_just = " (justify mirror)" if bottom else ""
        lcsc_code, mfg_name = _part_lcsc_and_mfg(design, mpn)
        out.extend(
            [
                f'  (footprint {_q(f"AIEDA:{pkg_kind}")}',
                f'    (layer "{flayer}")',
                f'    (uuid "{_uid(f"fp.{ref}")}")',
                f"    (at {_f(fx)} {_f(fy)} {rot_deg})",
                f'    (property "Reference" {_q(ref)} (at {_f(ox)} {_f(oy - hh - 0.7)} 0) (layer "{fab_l}") (effects (font (size 0.6 0.6) (thickness 0.1)){txt_just}) (uuid "{_uid(f"fp.{ref}.ref")}"))',
                f'    (property "Value" {_q(val)} (at {_f(ox)} {_f(oy + hh + 0.7)} 0) (layer "{fab_l}") (hide yes) (effects (font (size 0.6 0.6) (thickness 0.1)){txt_just}) (uuid "{_uid(f"fp.{ref}.val")}"))',
                f'    (property "MPN" {_q(mpn)} (at 0 0 0) (layer "{fab_l}") (hide yes) (effects (font (size 0.6 0.6) (thickness 0.1)){txt_just}) (uuid "{_uid(f"fp.{ref}.mpn")}"))',
            ]
        )
        if lcsc_code:
            out.append(
                f'    (property "LCSC" {_q(lcsc_code)} (at 0 0 0) (layer "{fab_l}") (hide yes) (effects (font (size 0.6 0.6) (thickness 0.1)){txt_just}) (uuid "{_uid(f"fp.{ref}.lcsc")}"))'
            )
        if mfg_name:
            out.append(
                f'    (property "Manufacturer" {_q(mfg_name)} (at 0 0 0) (layer "{fab_l}") (hide yes) (effects (font (size 0.6 0.6) (thickness 0.1)){txt_just}) (uuid "{_uid(f"fp.{ref}.mfg")}"))'
            )
        out.extend(
            [
                f'    (fp_rect (start {_f(ox - hw)} {_f(oy - hh)}) (end {_f(ox + hw)} {_f(oy + hh)}) (stroke (width 0.12) (type solid)) (fill none) (layer "{fab_l}") (uuid "{_uid(f"fp.{ref}.fab")}"))',
                f'    (fp_rect (start {_f(ox - hw - 0.2)} {_f(oy - hh - 0.2)}) (end {_f(ox + hw + 0.2)} {_f(oy + hh + 0.2)}) (stroke (width 0.05) (type solid)) (fill none) (layer "{crt_l}") (uuid "{_uid(f"fp.{ref}.crt")}"))',
            ]
        )

        lands = pkg.get("lands") or {}
        bind = p.get("bind") or {}
        for site in pkg.get("sites") or []:
            pnum = str(site[0])
            pfunc = str(site[1])
            raw_xy = site[3]
            land_key = site[4]
            land = lands.get(land_key) or {}
            sz = land.get("size") or [500, 500]
            pw_mm, ph_mm = float(sz[0]) / 1000.0, float(sz[1]) / 1000.0
            lx = (float(raw_xy[0]) / 1000.0) * side
            ly = -(float(raw_xy[1]) / 1000.0)
            net_name = str(bind.get(pnum) or bind.get(pfunc) or "")
            if net_name == "-":
                net_name = ""
            nid = net_id.get(net_name, 0)
            is_pth, drill_mm = _pad_is_pth(land)
            if is_pth:
                pad_type = "thru_hole"
                shape = "circle"
                layers_str = '"*.Cu" "*.Mask"'
                drill_str = f" (drill {_f(drill_mm)})"
            else:
                pad_type = "smd"
                shape = "rect" if land.get("rect", True) else "circle"
                layers_str = f'"{flayer}" "{paste_l}" "{mask_l}"'
                drill_str = ""
            net_str = f" (net {nid} {_q(net_name)})" if nid else ""
            out.append(
                f'    (pad {_q(pnum)} {pad_type} {shape} (at {_f(lx)} {_f(ly)} {rot_deg}) '
                f'(size {_f(pw_mm)} {_f(ph_mm)}){drill_str} (layers {layers_str}){net_str} '
                f'(pinfunction {_q(pfunc)}) (uuid "{_uid(f"fp.{ref}.pad.{pnum}")}"))'
            )
            for vi_idx, vip in enumerate(land.get("vip_um") or []):
                vu = (float(raw_xy[0]) + float(vip[0])) * side
                vv = float(raw_xy[1]) + float(vip[1])
                for _ in range((rot_deg % 360) // 90):
                    vu, vv = -vv, vu
                vx, vy = _to_kicad_xy(p["at"][0] + vu, p["at"][1] + vv, bh_um)
                v_drill = float(vip[3] if len(vip) > 3 else vip[2]) / 1000.0
                v_size = float(vip[4] if len(vip) > 4 else 500) / 1000.0
                vip_vias.append((vx, vy, v_size, v_drill, nid, net_name, f"vip.{ref}.{pnum}.{vi_idx}"))
        out.append("  )")

    # Copper tracks & vias
    default_line_um = float(board.get("line", 150))
    net_rule_widths = {
        str(k): float(v)
        for k, v in ((board.get("rules") or {}).get("width_um") or {}).items()
        if isinstance(v, (int, float))
    }
    for dp in board.get("diff_pairs") or []:
        if isinstance(dp, dict) and isinstance(dp.get("width_um"), (int, float)):
            for dn in dp.get("nets") or []:
                net_rule_widths.setdefault(str(dn), float(dp["width_um"]))

    for r in routes:
        nname = str(r.get("net") or "")
        nid = net_id.get(nname, 0)
        net_base_um = net_rule_widths.get(nname, default_line_um)
        widths = r.get("width_um")
        for si, seg in enumerate(r.get("lines") or []):
            a, z, layer = seg[0], seg[1], int(seg[2])
            ax, ay = _to_kicad_xy(a[0], a[1], bh_um)
            zx, zy = _to_kicad_xy(z[0], z[1], bh_um)
            if isinstance(widths, dict):
                seg_w_um = float(widths.get(str(si), widths.get(si, net_base_um)))
            elif isinstance(widths, list):
                seg_w_um = float(widths[si]) if si < len(widths) else net_base_um
            elif isinstance(widths, (int, float)):
                seg_w_um = float(widths)
            else:
                seg_w_um = net_base_um
            w_mm = seg_w_um / 1000.0
            lname = _layer_name(layer, n_layers)
            out.append(
                f'  (segment (start {_f(ax)} {_f(ay)}) (end {_f(zx)} {_f(zy)}) '
                f'(width {_f(w_mm)}) (layer "{lname}") (net {nid}) (uuid "{_uid(f"seg.{nname}.{si}")}"))'
            )
        for vi, via in enumerate(r.get("vias") or []):
            vx, vy = _to_kicad_xy(via["at"][0], via["at"][1], bh_um)
            size_mm = float(via.get("land") or 500) / 1000.0
            drill_mm = float(via.get("finished") or via.get("tool") or 250) / 1000.0
            l1 = _layer_name(int(via.get("first") or 1), n_layers)
            l2 = _layer_name(int(via.get("last") or n_layers), n_layers)
            out.append(
                f'  (via (at {_f(vx)} {_f(vy)}) (size {_f(size_mm)}) (drill {_f(drill_mm)}) '
                f'(layers "{l1}" "{l2}") (net {nid}) (uuid "{_uid(f"via.{nname}.{vi}")}"))'
            )
    for vx, vy, v_size, v_drill, vnid, _vnname, vkey in vip_vias:
        out.append(
            f'  (via (at {_f(vx)} {_f(vy)}) (size {_f(v_size)}) (drill {_f(v_drill)}) '
            f'(layers "F.Cu" "B.Cu") (net {vnid}) (uuid "{_uid(vkey)}"))'
        )

    # Full planes & split copper zones (refilled dynamically by KiCad with true antipads & thermals)
    gap_mm = float(board.get("gap", 150)) / 1000.0
    edge_clr_mm = max(
        0.30,
        float((board.get("rules") or {}).get("edge_um") or (board.get("rules") or {}).get("copper_edge_um") or 400) / 1000.0,
    )
    plane_zpts: list[tuple[float, float]] = [
        (edge_clr_mm, edge_clr_mm),
        (bw_mm - edge_clr_mm, edge_clr_mm),
        (bw_mm - edge_clr_mm, bh_mm - edge_clr_mm),
        (edge_clr_mm, bh_mm - edge_clr_mm),
    ]
    if has_custom_outline:
        try:
            from shapely.geometry import Polygon as _ShPoly

            opoly = _ShPoly(pts[:-1] if len(pts) > 3 and pts[0] == pts[-1] else pts)
            if not opoly.is_valid:
                opoly = opoly.buffer(0)
            inset = opoly.buffer(-edge_clr_mm, join_style=2)
            if inset.geom_type == "MultiPolygon":
                inset = max(inset.geoms, key=lambda g: g.area)
            if not inset.is_empty and inset.geom_type == "Polygon":
                coords = list(inset.exterior.coords)[:-1]
                if len(coords) >= 3:
                    plane_zpts = [(float(x), float(y)) for x, y in coords]
        except Exception:
            pass

    zone_idx = 0
    for l_str, nname in sorted((board.get("planes") or {}).items(), key=lambda kv: int(kv[0])):
        layer = int(l_str)
        lname = _layer_name(layer, n_layers)
        nid = net_id.get(str(nname), 0)
        pts_s = " ".join(f"(xy {_f(x)} {_f(y)})" for x, y in plane_zpts)
        out.extend(
            [
                f'  (zone (net {nid}) (net_name {_q(nname)}) (layer "{lname}") (uuid "{_uid(f"plane.{zone_idx}")}")',
                '    (hatch edge 0.5)',
                f'    (connect_pads (clearance {_f(gap_mm)}))',
                '    (min_thickness 0.15)',
                '    (filled_areas_thickness no)',
                '    (fill (thermal_gap 0.2) (thermal_bridge_width 0.25))',
                f'    (polygon (pts {pts_s}))',
                "  )",
            ]
        )
        zone_idx += 1

    for z in board.get("zones") or []:
        layer = int(z["layer"])
        lname = _layer_name(layer, n_layers)
        nname = str(z["net"])
        nid = net_id.get(nname, 0)
        lo, hi = z["lo"], z["hi"]
        p0 = _to_kicad_xy(lo[0], hi[1], bh_um)
        p1 = _to_kicad_xy(hi[0], hi[1], bh_um)
        p2 = _to_kicad_xy(hi[0], lo[1], bh_um)
        p3 = _to_kicad_xy(lo[0], lo[1], bh_um)
        pts_s = " ".join(f"(xy {_f(x)} {_f(y)})" for x, y in [p0, p1, p2, p3])
        out.extend(
            [
                f'  (zone (net {nid}) (net_name {_q(nname)}) (layer "{lname}") (uuid "{_uid(f"zone.{zone_idx}")}")',
                '    (hatch edge 0.5)',
                f'    (connect_pads (clearance {_f(gap_mm)}))',
                '    (min_thickness 0.15)',
                '    (filled_areas_thickness no)',
                '    (fill (thermal_gap 0.2) (thermal_bridge_width 0.25))',
                f'    (polygon (pts {pts_s}))',
                "  )",
            ]
        )
        zone_idx += 1

    out.append(")")
    return "\n".join(out) + "\n"


_SCH_GRID = 2.54  # Standard KiCad 100 mil schematic grid (mm)

_SCH_BLOCKS: list[tuple[str, str, tuple[int, int, int]]] = [
    ("power", "POWER", (180, 45, 35)),
    ("mcu", "MCU & CORE", (35, 85, 165)),
    ("usb_comms", "USB & COMMS", (15, 125, 115)),
    ("analog", "ANALOG & SENSORS", (135, 65, 160)),
    ("connectors", "CONNECTORS & DEBUG", (175, 105, 20)),
    ("passives", "PASSIVES & DECOUPLING", (75, 95, 115)),
]


def _snap_sch(v: float) -> float:
    return round(round(v / _SCH_GRID) * _SCH_GRID, 4)


def _snap_up_sch(v: float) -> float:
    return round(math.ceil(v / _SCH_GRID - 1e-9) * _SCH_GRID, 4)


def _sch_net_kind(net_name: str) -> str:
    """Classify a net as 'gnd', 'power', or 'signal' for schematic label styling."""
    u = net_name.strip().upper()
    if not u or u == "-":
        return "nc"
    if u in {"GND", "AGND", "DGND", "PGND", "SGND", "EARTH", "CHASSIS", "0V", "COM"} or u.startswith(
        ("GND_", "AGND", "DGND", "PGND", "VSS")
    ):
        return "gnd"
    if u in {"V3V3", "V5V", "VBUS", "VIN", "VCC", "VDD", "VBAT", "VREF", "PWR"} or u.startswith(
        (
            "V3V",
            "V5V",
            "V12",
            "V24",
            "V1V",
            "V2V",
            "VBUS",
            "VIN",
            "VCC",
            "VDD",
            "VBAT",
            "VREF",
            "AVDD",
            "DVDD",
            "PVDD",
            "+3V",
            "+5V",
            "+12V",
            "+24V",
            "3V3",
            "5V",
            "PWR_",
        )
    ):
        return "power"
    return "signal"


def _classify_schematic_blocks(parts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Assign board parts into clean functional schematic blocks using general electrical/refdes rules."""
    mcu_ids: set[str] = set()
    power_ic_ids: set[str] = set()
    flash_ic_ids: set[str] = set()
    comms_ic_ids: set[str] = set()

    for p in parts:
        ref = str(p["id"]).upper()
        mpn = str(p["mpn"]).upper()
        sites = (p.get("package") or {}).get("sites") or []
        pin_names = {str(s[1]).upper() for s in sites}
        n_pins = len(sites)
        if ref.startswith("U"):
            if n_pins >= 16 or any(
                k in ref or k in mpn
                for k in ("MCU", "STM32", "ESP32", "RP2040", "NRF5", "ATMEGA", "SAMD", "GD32", "LPC", "FPGA", "CPU")
            ):
                mcu_ids.add(ref)
            elif any(
                k in ref or k in mpn
                for k in ("LDO", "BUCK", "BOOST", "REG", "PMIC", "DCDC", "TPS5", "TPS6", "AP21", "LM11", "AMS11", "MP15", "LM25")
            ) or ({"VIN", "VOUT"} <= pin_names) or ({"SW", "FB"} <= pin_names) or ({"VIN", "SW"} <= pin_names):
                power_ic_ids.add(ref)
            elif any(k in ref or k in mpn for k in ("FLASH", "EEPROM", "FRAM", "SRAM", "W25Q", "AT24", "GD25", "MX25")):
                flash_ic_ids.add(ref)
            elif any(
                k in ref or k in mpn
                for k in ("USB", "CAN", "485", "232", "ETH", "PHY", "RF", "LORA", "BLE", "WIFI", "UART", "SN65", "THVD", "TJA10", "MAX485", "CP210", "CH340", "FT232", "USBLC")
            ):
                comms_ic_ids.add(ref)

    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key, _, _ in _SCH_BLOCKS}

    for p in parts:
        ref = str(p["id"]).upper()
        mpn = str(p["mpn"]).upper()
        pkg = p.get("package") or {}
        kind = str(pkg.get("kind") or "").upper()
        sites = pkg.get("sites") or []
        n_pins = len(sites)
        bind = p.get("bind") or {}
        nets_u = {str(v).upper() for v in bind.values() if v and str(v) != "-"}
        sig_nets_u = {n for n in nets_u if _sch_net_kind(n) == "signal"}
        bypass = str(p.get("bypass") or "").upper()
        bypass_target = bypass.split(".", 1)[0] if bypass else ""

        def _has_any(haystack: str, tokens: tuple[str, ...]) -> bool:
            return any(t in haystack for t in tokens)

        def _nets_have(tokens: tuple[str, ...]) -> bool:
            return any(any(t in n for t in tokens) for n in sig_nets_u)

        # 1. Connectors, debug headers, switches, test points, status LEDs
        is_connector = (
            ref.startswith(("J", "CN", "CON", "TP", "SW", "BTN"))
            or _has_any(kind, ("HEADER", "HDR", "TSW", "JST", "PHOENIX", "USBC", "USB_C", "RJ45", "CONN", "TERM", "SMA", "BNC"))
            or _has_any(ref, ("SWD", "JTAG", "DEBUG", "DBG"))
        )
        is_pwr_led = _has_any(ref, ("LED_PWR", "D_PWR", "PWR_LED")) or ("LED_PWR" in " ".join(sig_nets_u))
        is_status_led = (
            (ref.startswith(("D_", "LED")) or "LED" in kind or "LED" in ref)
            and not is_pwr_led
            and not _has_any(ref, ("ESD", "TVS", "CAN", "485", "USB"))
        )

        if is_pwr_led:
            block = "power"
        elif is_connector or is_status_led:
            block = "connectors"
        # 2. Main MCU, oscillators, reset network, and local memory
        elif (
            ref in mcu_ids
            or ref in flash_ic_ids
            or (bypass_target and bypass_target in flash_ic_ids)
            or ref.startswith(("Y", "X_"))
            or _has_any(kind, ("XTAL", "OSC"))
            or _has_any(ref, ("HSE", "LSE", "XTAL", "OSC", "NRST", "RESET", "FLASH", "EEPROM"))
            or _nets_have(("HSE", "LSE", "XTAL", "NRST", "RESET", "FLASH_"))
        ):
            block = "mcu"
        # 3. Dedicated analog front-end & sensors (check before net-based power heuristics so current-sense on SW_NODE stays Analog)
        elif (
            _has_any(ref, ("AIN", "ADC", "DAC", "AMP", "OPAMP", "SENS", "SENSE", "TEMP", "NTC", "THERM", "IMU", "HALL", "SHUNT", "ISENSE", "FILT"))
            or _has_any(mpn, ("INA", "ADS1", "OPA", "LM358", "MCP6", "BME", "BMP", "MPU", "SHT", "TMP"))
            or _nets_have(("AIN", "ADC", "DAC", "SENS", "TEMP", "ISENSE", "VREF_BUF", "AGND"))
        ):
            block = "analog"
        # 4. Power regulators, power switches/gate drivers, and dedicated power-stage passives
        elif (
            ref in power_ic_ids
            or (bypass_target and bypass_target in power_ic_ids)
            or ref.startswith("Q")
            or _has_any(ref, ("LDO", "BUCK", "BOOST", "REG", "PMIC", "DCDC", "PWR", "VBUS", "VIN", "DRV", "BOOT", "CBUS", "CVDD", "RGH", "RGL", "RPDH", "RPDL"))
            or _has_any(mpn, ("UCC27", "LM510", "IR21", "DRV8", "BSC0", "BSC1"))
            or _nets_have(("GATE_H", "GATE_L", "HO_DRV", "LO_DRV", "SW_NODE", "BOOT_", "BUS48", "VMOT", "VDRV"))
            or (ref.startswith("L") and _nets_have(("SW", "LX", "VOUT", "BUCK", "BOOST")))
        ):
            block = "power"
        # 5. USB & Industrial/Field Comms (transceivers, ESD, CC, termination)
        elif (
            ref in comms_ic_ids
            or (bypass_target and bypass_target in comms_ic_ids)
            or _has_any(ref, ("USB", "CAN", "485", "232", "ETH", "PHY", "ESD", "TVS", "TERM", "CC1", "CC2", "UART", "RF", "ANT"))
            or _has_any(mpn, ("USBLC", "ESD", "SN65", "THVD", "TJA10", "MAX485", "MAX3232", "CP210", "CH340"))
            or _nets_have(("USB", "CAN_", "CANH", "CANL", "RS485", "RS232", "ETH_", "RMII", "USBC_CC"))
        ):
            block = "usb_comms"
        # 6. Decoupling banks and remaining passives
        else:
            block = "passives"

        grouped[block].append(p)

    # Keep deterministic, readable ordering inside each block: hero ICs (>=16 pins) first by descending pin count, then medium ICs, then alpha by refdes
    for key in grouped:
        grouped[key].sort(
            key=lambda p: (
                0
                if len((p.get("package") or {}).get("sites") or []) >= 16
                else (1 if len((p.get("package") or {}).get("sites") or []) >= 6 else (2 if len((p.get("package") or {}).get("sites") or []) >= 3 else 3)),
                -len((p.get("package") or {}).get("sites") or []),
                str(p["id"]),
            )
        )
    return grouped


def _select_sch_paper(total_w: float, total_h: float) -> str:
    """Pick the smallest standard KiCad sheet paper that comfortably fits the layout + title block."""
    # Leave room for sheet border (20 mm) and KiCad's bottom-right title block (~110 x 40 mm)
    need_w = total_w + 20.0
    need_h = total_h + 45.0
    for paper, pw, ph in (
        ("A3", 420.0, 297.0),
        ("A2", 594.0, 420.0),
        ("A1", 841.0, 594.0),
        ("A0", 1189.0, 841.0),
    ):
        if need_w <= pw - 15.0 and need_h <= ph - 15.0:
            return f'"{paper}"'
    return f'"User" {_f(math.ceil(need_w / 10.0) * 10.0)} {_f(math.ceil(need_h / 10.0) * 10.0)}'


def build_kicad_sch_and_netlist(design: dict[str, Any], name: str = "aieda_board") -> tuple[str, str]:
    """Emit a human-readable modular KiCad 8/9 `.kicad_sch` schematic and matching `.net` netlist.

    Components are organized into labeled functional sheet blocks (Power, MCU & Core, USB & Comms,
    Analog & Sensors, Connectors & Debug, Passives & Decoupling) on a strict 2.54 mm grid with
    color-coded power/ground/signal global labels aligned to stub wires and zero overlapping geometry.
    """
    board = design["board"]
    parts = sorted(board.get("parts") or [], key=lambda p: str(p["id"]))
    sch_uid = _uid(f"sch.{name}")

    # Build unique lib_symbols per MPN with exact 2.54 mm grid pins & non-overlapping internal pin names
    unique_mpns: dict[str, dict[str, Any]] = {}
    for p in parts:
        unique_mpns.setdefault(str(p["mpn"]), p)

    sym_lib_lines: list[str] = []
    # mpn -> (half_w, half_h, [(pnum, pfunc, px_lib, py_lib, angle), ...])
    sym_geom: dict[str, tuple[float, float, list[tuple[str, str, float, float, int]]]] = {}

    for mpn, p in unique_mpns.items():
        pkg = p.get("package") or {}
        sites = pkg.get("sites") or []
        n_left = (len(sites) + 1) // 2
        n_right = len(sites) - n_left
        n_max = max(n_left, n_right, 1)

        left_sites = sites[:n_left]
        right_sites = sites[n_left:]
        max_l_name = max((len(str(s[1])) for s in left_sites), default=1)
        max_r_name = max((len(str(s[1])) for s in right_sites), default=1)

        if len(sites) <= 2:
            half_w = 5.08
        else:
            needed_w = (max_l_name + max_r_name) * 0.95 + 5.08
            half_w = min(20.32, max(7.62, _snap_up_sch(needed_w / 2.0)))

        if n_max == 1:
            y_slots = [0.0]
            half_h = 2.54
        elif n_max == 2:
            y_slots = [2.54, -2.54]
            half_h = 5.08
        else:
            top_idx = n_max // 2
            y_slots = [round((top_idx - k) * _SCH_GRID, 4) for k in range(n_max)]
            half_h = round(max(abs(y) for y in y_slots) + _SCH_GRID, 4)

        sym_id = f"AIEDA:{mpn}"
        sym_lib_lines.extend(
            [
                f'    (symbol {_q(sym_id)} (pin_names (offset 1.016)) (in_bom yes) (on_board yes)',
                f'      (property "Reference" "U" (at 0 {_f(half_h + _SCH_GRID)} 0) (effects (font (size 1.27 1.27))))',
                f'      (property "Value" {_q(mpn)} (at 0 {_f(-half_h - _SCH_GRID)} 0) (effects (font (size 1.27 1.27))))',
                f'      (property "Footprint" {_q(f"AIEDA:{pkg.get("kind", "PART")}")} (at 0 0 0) (effects (font (size 1.27 1.27)) hide))',
                f'      (symbol {_q(f"{mpn}_0_1")}',
                f'        (rectangle (start {_f(-half_w)} {_f(half_h)}) (end {_f(half_w)} {_f(-half_h)}) (stroke (width 0.254) (type default)) (fill (type background)))',
                "      )",
                f'      (symbol {_q(f"{mpn}_1_1")}',
            ]
        )
        offsets: list[tuple[str, str, float, float, int]] = []
        for idx, site in enumerate(sites):
            pnum, pfunc = str(site[0]), str(site[1])
            if idx < n_left:
                px_lib = round(-half_w - _SCH_GRID, 4)
                py_lib = y_slots[idx]
                angle = 0
            else:
                ridx = idx - n_left
                px_lib = round(half_w + _SCH_GRID, 4)
                py_lib = y_slots[ridx]
                angle = 180
            offsets.append((pnum, pfunc, px_lib, py_lib, angle))
            sym_lib_lines.append(
                f'        (pin passive line (at {_f(px_lib)} {_f(py_lib)} {angle}) (length 2.54) '
                f'(name {_q(pfunc)} (effects (font (size 1.016 1.016)))) '
                f'(number {_q(pnum)} (effects (font (size 1.016 1.016)))))'
            )
        sym_geom[mpn] = (half_w, half_h, offsets)
        sym_lib_lines.extend(["      )", "    )"])

    # Compute exact non-overlapping cell reaches (symbol + pins + stub wires + global labels + ref/val text)
    stub_len = 5.08  # 2 grid units
    cell_metrics: dict[str, tuple[float, float, float, float]] = {}
    for p in parts:
        ref = str(p["id"])
        mpn = str(p["mpn"])
        pkg = p.get("package") or {}
        val = str((pkg.get("parameters") or {}).get("value") or mpn)
        bind = p.get("bind") or {}
        half_w, half_h, offsets = sym_geom[mpn]
        max_l_net = 0
        max_r_net = 0
        for pnum, pfunc, _, _, angle in offsets:
            nname = str(bind.get(pnum) or bind.get(pfunc) or "")
            if nname and nname != "-":
                if angle == 0:
                    max_l_net = max(max_l_net, len(nname))
                else:
                    max_r_net = max(max_r_net, len(nname))
        left_lbl = (max_l_net * 1.12 + 4.5) if max_l_net > 0 else 2.54
        right_lbl = (max_r_net * 1.12 + 4.5) if max_r_net > 0 else 2.54
        title_half = _snap_up_sch(max(len(ref), len(val)) * 0.72 + 2.54)
        left_reach = max(_snap_up_sch(half_w + _SCH_GRID + stub_len + left_lbl), title_half)
        right_reach = max(_snap_up_sch(half_w + _SCH_GRID + stub_len + right_lbl), title_half)
        top_reach = _snap_up_sch(half_h + 5.08)
        bot_reach = _snap_up_sch(half_h + 5.08)
        cell_metrics[ref] = (left_reach, right_reach, top_reach, bot_reach)

    # Layout each non-empty functional block into local coordinates (relative to block top-left)
    grouped = _classify_schematic_blocks(parts)
    pad_x = 7.62
    header_h = 10.16
    pad_bot = 7.62
    col_gap = 7.62
    row_gap = 7.62

    block_layouts: list[dict[str, Any]] = []
    for bkey, btitle, brgb in _SCH_BLOCKS:
        bparts = grouped[bkey]
        if not bparts:
            continue

        local_pos: list[tuple[dict[str, Any], float, float]] = []
        first_pins = len((bparts[0].get("package") or {}).get("sites") or [])
        if first_pins >= 24 and len(bparts) > 1:
            # Hero IC on left column, companion parts packed in tidy 2-col grid to its right
            hero = bparts[0]
            hl, hr, ht, hb = cell_metrics[str(hero["id"])]
            hx = _snap_sch(pad_x + hl)
            hy = _snap_sch(header_h + ht)
            local_pos.append((hero, hx, hy))
            hero_right = hx + hr
            hero_bottom = hy + hb

            rest = bparts[1:]
            sub_cols = 1 if len(rest) <= 3 else 2
            sub_rows = [rest[i : i + sub_cols] for i in range(0, len(rest), sub_cols)]
            col_l = [0.0] * sub_cols
            col_r = [0.0] * sub_cols
            for row in sub_rows:
                for ci, rp in enumerate(row):
                    rl, rr, _, _ = cell_metrics[str(rp["id"])]
                    col_l[ci] = max(col_l[ci], rl)
                    col_r[ci] = max(col_r[ci], rr)
            col_cx: list[float] = []
            cur_x = _snap_up_sch(hero_right + col_gap)
            for ci in range(sub_cols):
                cx = _snap_sch(cur_x + col_l[ci])
                col_cx.append(cx)
                cur_x = _snap_up_sch(cx + col_r[ci] + col_gap)
            cur_y = header_h
            for row in sub_rows:
                rt_max = max(cell_metrics[str(rp["id"])][2] for rp in row)
                rb_max = max(cell_metrics[str(rp["id"])][3] for rp in row)
                cy = _snap_sch(cur_y + rt_max)
                for ci, rp in enumerate(row):
                    local_pos.append((rp, col_cx[ci], cy))
                cur_y = _snap_up_sch(cy + rb_max + row_gap)
            max_x = max(hero_right, cur_x - col_gap)
            max_y = max(hero_bottom, cur_y - row_gap)
        else:
            # Tidy balanced grid inside block
            n_bp = len(bparts)
            cols = 1 if n_bp == 1 else (2 if n_bp <= 6 else 3)
            rows = [bparts[i : i + cols] for i in range(0, n_bp, cols)]
            col_l = [0.0] * cols
            col_r = [0.0] * cols
            for row in rows:
                for ci, rp in enumerate(row):
                    rl, rr, _, _ = cell_metrics[str(rp["id"])]
                    col_l[ci] = max(col_l[ci], rl)
                    col_r[ci] = max(col_r[ci], rr)
            col_cx = []
            cur_x = pad_x
            for ci in range(cols):
                cx = _snap_sch(cur_x + col_l[ci])
                col_cx.append(cx)
                cur_x = _snap_up_sch(cx + col_r[ci] + col_gap)
            cur_y = header_h
            for row in rows:
                rt_max = max(cell_metrics[str(rp["id"])][2] for rp in row)
                rb_max = max(cell_metrics[str(rp["id"])][3] for rp in row)
                cy = _snap_sch(cur_y + rt_max)
                for ci, rp in enumerate(row):
                    local_pos.append((rp, col_cx[ci], cy))
                cur_y = _snap_up_sch(cy + rb_max + row_gap)
            max_x = cur_x - col_gap
            max_y = cur_y - row_gap

        # Ensure header text fits cleanly inside block width
        min_title_w = _snap_up_sch(len(f"{btitle} ({len(bparts)})") * 2.2 + 2 * pad_x)
        bw = max(_snap_up_sch(max_x + pad_x), min_title_w)
        bh = _snap_up_sch(max_y + pad_bot)
        block_layouts.append(
            {
                "key": bkey,
                "title": btitle,
                "rgb": brgb,
                "w": bw,
                "h": bh,
                "parts": local_pos,
            }
        )

    # Arrange functional blocks cleanly in 2 rows (max 3 per row) with generous gutters
    margin_x = 20.32
    margin_y = 20.32
    block_gap_x = 12.70
    block_gap_y = 12.70
    blocks_per_row = 3 if len(block_layouts) >= 4 else max(1, len(block_layouts))
    block_rows = [block_layouts[i : i + blocks_per_row] for i in range(0, len(block_layouts), blocks_per_row)]

    placed_blocks: list[dict[str, Any]] = []
    cur_by = margin_y
    sheet_max_x = margin_x
    for brow in block_rows:
        row_h = max(b["h"] for b in brow)
        cur_bx = margin_x
        for b in brow:
            bx = _snap_sch(cur_bx)
            by = _snap_sch(cur_by)
            placed_blocks.append({**b, "x": bx, "y": by, "draw_h": row_h})
            cur_bx = _snap_up_sch(bx + b["w"] + block_gap_x)
            sheet_max_x = max(sheet_max_x, bx + b["w"])
        cur_by = _snap_up_sch(cur_by + row_h + block_gap_y)
    sheet_max_y = max(margin_y, cur_by - block_gap_y)

    paper_decl = _select_sch_paper(sheet_max_x + margin_x, sheet_max_y + margin_y)

    sch: list[str] = [
        "(kicad_sch",
        "  (version 20231120)",
        '  (generator "aieda")',
        '  (generator_version "1.0.0")',
        f'  (uuid "{sch_uid}")',
        f"  (paper {paper_decl})",
        "  (title_block",
        f"    (title {_q(name)})",
        '    (comment 1 "Modular functional-block schematic exported from AI-EDA")',
        "  )",
        "  (lib_symbols",
    ]
    sch.extend(sym_lib_lines)
    sch.append("  )")

    # Emit labeled functional block boxes
    for b in placed_blocks:
        r, g, bl = b["rgb"]
        x0, y0 = b["x"], b["y"]
        x1, y1 = round(x0 + b["w"], 4), round(y0 + b["draw_h"], 4)
        label_txt = f"{b['title']} ({len(b['parts'])})"
        sch.extend(
            [
                f"  (rectangle (start {_f(x0)} {_f(y0)}) (end {_f(x1)} {_f(y1)})",
                f"    (stroke (width 0.3048) (type dash) (color {r} {g} {bl} 1))",
                f"    (fill (type color) (color {r} {g} {bl} 0.05))",
                f'    (uuid "{_uid(f"blk.box.{b["key"]}")}")',
                "  )",
                f'  (text {_q(label_txt)} (exclude_from_sim no) (at {_f(x0 + 2.54)} {_f(y0 + 5.08)} 0)',
                f"    (effects (font (size 2.54 2.54) (thickness 0.35) (bold yes) (color {r} {g} {bl} 1)) (justify left bottom))",
                f'    (uuid "{_uid(f"blk.title.{b["key"]}")}")',
                "  )",
            ]
        )

    # Emit placed symbols, stub wires, power/signal global labels, and no-connect flags
    net_nodes: dict[str, list[tuple[str, str, str]]] = {}
    placed_boxes: list[tuple[str, float, float, float, float]] = []

    for b in placed_blocks:
        bx, by = b["x"], b["y"]
        for p, lx_rel, ly_rel in b["parts"]:
            ref = str(p["id"])
            mpn = str(p["mpn"])
            pkg = p.get("package") or {}
            val = str((pkg.get("parameters") or {}).get("value") or mpn)
            bind = p.get("bind") or {}
            half_w, half_h, offsets = sym_geom[mpn]
            sx = _snap_sch(bx + lx_rel)
            sy = _snap_sch(by + ly_rel)
            lr, rr, tr, br = cell_metrics[ref]
            placed_boxes.append((ref, sx - lr, sy - tr, sx + rr, sy + br))

            lcsc_code, mfg_name = _part_lcsc_and_mfg(design, mpn)
            sch.extend(
                [
                    f'  (symbol (lib_id {_q(f"AIEDA:{mpn}")}) (at {_f(sx)} {_f(sy)} 0) (unit 1) (in_bom yes) (on_board yes)',
                    f'    (uuid "{_uid(f"sym.{ref}")}")',
                    f'    (property "Reference" {_q(ref)} (at {_f(sx)} {_f(sy - half_h - _SCH_GRID)} 0) (effects (font (size 1.27 1.27) (bold yes))))',
                    f'    (property "Value" {_q(val)} (at {_f(sx)} {_f(sy + half_h + _SCH_GRID)} 0) (effects (font (size 1.27 1.27))))',
                    f'    (property "Footprint" {_q(f"AIEDA:{pkg.get("kind", "PART")}")} (at {_f(sx)} {_f(sy)} 0) (effects (font (size 1.27 1.27)) hide))',
                    f'    (property "MPN" {_q(mpn)} (at {_f(sx)} {_f(sy)} 0) (effects (font (size 1.27 1.27)) hide))',
                ]
            )
            if lcsc_code:
                sch.append(
                    f'    (property "LCSC" {_q(lcsc_code)} (at {_f(sx)} {_f(sy)} 0) (effects (font (size 1.27 1.27)) hide))'
                )
            if mfg_name:
                sch.append(
                    f'    (property "Manufacturer" {_q(mfg_name)} (at {_f(sx)} {_f(sy)} 0) (effects (font (size 1.27 1.27)) hide))'
                )
            for pnum, _, _, _, _ in offsets:
                sch.append(f'    (pin {_q(pnum)} (uuid "{_uid(f"sym.{ref}.pin.{pnum}")}"))')
            sch.extend(
                [
                    "    (instances",
                    f"      (project {_q(name)}",
                    f'        (path "/{sch_uid}"',
                    f"          (reference {_q(ref)})",
                    "          (unit 1)",
                    "        )",
                    "      )",
                    "    )",
                    "  )",
                ]
            )

            for pnum, pfunc, px_lib, py_lib, angle in offsets:
                # KiCad lib_symbol uses Y-up, while schematic sheet uses Y-down!
                pin_sx = round(sx + px_lib, 4)
                pin_sy = round(sy - py_lib, 4)
                net_name = str(bind.get(pnum) or bind.get(pfunc) or "")
                if not net_name or net_name == "-":
                    sch.append(f'  (no_connect (at {_f(pin_sx)} {_f(pin_sy)}) (uuid "{_uid(f"nc.{ref}.{pnum}")}"))')
                else:
                    net_nodes.setdefault(net_name, []).append((ref, pnum, pfunc))
                    lx = round(pin_sx + (-stub_len if angle == 0 else stub_len), 4)
                    ly = pin_sy
                    sch.append(
                        f"  (wire (pts (xy {_f(pin_sx)} {_f(pin_sy)}) (xy {_f(lx)} {_f(ly)})) "
                        f'(stroke (width 0) (type default)) (uuid "{_uid(f"wire.{ref}.{pnum}")}"))'
                    )
                    lrot = 180 if angle == 0 else 0
                    ljust = "right" if angle == 0 else "left"
                    nkind = _sch_net_kind(net_name)
                    if nkind == "gnd":
                        shape = "passive"
                        font_fx = "(font (size 1.016 1.016) (bold yes) (color 0 92 175 1))"
                    elif nkind == "power":
                        shape = "bidirectional"
                        font_fx = "(font (size 1.016 1.016) (bold yes) (color 180 28 28 1))"
                    else:
                        shape = "bidirectional"
                        font_fx = "(font (size 1.016 1.016) (color 0 110 60 1))"
                    sch.append(
                        f"  (global_label {_q(net_name)} (shape {shape}) (at {_f(lx)} {_f(ly)} {lrot}) "
                        f'(effects {font_fx} (justify {ljust})) (uuid "{_uid(f"lbl.{ref}.{pnum}")}"))'
                    )

    # Sanity check: mathematically verify zero overlapping symbol+label bounding cells
    for i, (r1, ax0, ay0, ax1, ay1) in enumerate(placed_boxes):
        for r2, bx0, by0, bx1, by1 in placed_boxes[:i]:
            if ax0 < bx1 - 1e-3 and ax1 > bx0 + 1e-3 and ay0 < by1 - 1e-3 and ay1 > by0 + 1e-3:
                raise RuntimeError(f"Internal schematic layout overlap between {r1} and {r2}")

    sch.extend(
        [
            "  (sheet_instances",
            '    (path "/" (page "1"))',
            "  )",
            ")",
        ]
    )
    sch_text = "\n".join(sch) + "\n"

    # Standard KiCad Eeschema .net netlist
    netl: list[str] = [
        '(export (version "E")',
        "  (design",
        f'    (source {_q(f"{name}.kicad_sch")})',
        '    (tool "AI-EDA 1.0.0")',
        "  )",
        "  (components",
    ]
    for p in parts:
        ref = str(p["id"])
        mpn = str(p["mpn"])
        pkg = p.get("package") or {}
        val = str((pkg.get("parameters") or {}).get("value") or mpn)
        lcsc_code, mfg_name = _part_lcsc_and_mfg(design, mpn)
        netl.extend(
            [
                f'    (comp (ref {_q(ref)})',
                f'      (value {_q(val)})',
                f'      (footprint {_q(f"AIEDA:{pkg.get("kind", "PART")}")})',
                f'      (property (name "MPN") (value {_q(mpn)}))',
            ]
        )
        if lcsc_code:
            netl.append(f'      (property (name "LCSC") (value {_q(lcsc_code)}))')
        if mfg_name:
            netl.append(f'      (property (name "Manufacturer") (value {_q(mfg_name)}))')
        netl.append("    )")
    netl.append("  )")
    netl.append("  (nets")
    for code, (nname, nodes) in enumerate(sorted(net_nodes.items()), start=1):
        netl.append(f'    (net (code "{code}") (name {_q(nname)})')
        for ref, pnum, pfunc in sorted(nodes):
            netl.append(f'      (node (ref {_q(ref)}) (pin {_q(pnum)}) (pinfunction {_q(pfunc)}))')
        netl.append("    )")
    netl.extend(["  )", ")"])
    return sch_text, "\n".join(netl) + "\n"


def verify_kicad_export(design: dict[str, Any], pcb_path: Path, sch_path: Path | None = None) -> dict[str, Any]:
    """Independently re-parse and verify exported `.kicad_pcb` geometry, layers, nets, and footprints."""
    board = design["board"]
    routes = design.get("routes") or []
    pcb_text = pcb_path.read_text(encoding="utf-8")
    roots = parse_sexpr(pcb_text)
    root = next((r for r in roots if isinstance(r, list) and r and r[0] == "kicad_pcb"), None)
    if not root:
        raise ValueError("Exported .kicad_pcb missing root (kicad_pcb ...)")

    # 1. Standalone S-expr parity verification
    layers_node = _child(root, "layers")
    cu_layers = [
        _atom(item, 1)
        for item in (layers_node[1:] if layers_node else [])
        if isinstance(item, list) and _atom(item, 1).endswith(".Cu")
    ]
    fps = _children(root, "footprint")
    part_fps: dict[str, list[Any]] = {}
    lcsc_tagged_count = 0
    npth_count = 0
    for fp in fps:
        props = {_atom(pr, 1): _atom(pr, 2) for pr in _children(fp, "property")}
        if _atom(fp, 1).startswith("MountingHole:"):
            npth_count += 1
        else:
            part_fps[props.get("Reference", "")] = fp
            if props.get("LCSC"):
                lcsc_tagged_count += 1

    expected_parts = {str(p["id"]): p for p in board.get("parts") or []}
    if set(part_fps.keys()) != set(expected_parts.keys()):
        raise ValueError(
            f"Footprint refdes mismatch: missing={sorted(set(expected_parts) - set(part_fps))}, "
            f"extra={sorted(set(part_fps) - set(expected_parts))}"
        )

    pad_net_mismatches: list[str] = []
    pad_total = 0
    for ref, fp in part_fps.items():
        p = expected_parts[ref]
        bind = p.get("bind") or {}
        sites = {str(s[0]): str(s[1]) for s in (p.get("package") or {}).get("sites") or []}
        fp_pads = _children(fp, "pad")
        pad_total += len(fp_pads)
        if len(fp_pads) != len(sites):
            pad_net_mismatches.append(f"{ref}: pad count {len(fp_pads)} != {len(sites)}")
            continue
        for pad in fp_pads:
            pnum = _atom(pad, 1)
            net_node = _child(pad, "net")
            actual_net = _atom(net_node, 2) if net_node else ""
            want_net = str(bind.get(pnum) or bind.get(sites.get(pnum, "")) or "")
            if want_net == "-":
                want_net = ""
            if actual_net != want_net:
                pad_net_mismatches.append(f"{ref}.{pnum}: got {actual_net!r}, expected {want_net!r}")
    if pad_net_mismatches:
        raise ValueError(f"Pad-to-net mismatches in .kicad_pcb: {pad_net_mismatches[:5]}")

    segs = _children(root, "segment")
    vias = _children(root, "via")
    zones = _children(root, "zone")
    expected_segs = sum(len(r.get("lines") or []) for r in routes)
    expected_vip_vias = sum(
        len(((p.get("package") or {}).get("lands") or {}).get(s[4], {}).get("vip_um") or [])
        for p in (board.get("parts") or [])
        for s in ((p.get("package") or {}).get("sites") or [])
    )
    expected_vias = sum(len(r.get("vias") or []) for r in routes) + expected_vip_vias
    expected_zones = len(board.get("planes") or {}) + len(board.get("zones") or [])
    if len(segs) != expected_segs or len(vias) != expected_vias or len(zones) != expected_zones:
        raise ValueError(
            f"Copper element mismatch: segs {len(segs)}/{expected_segs}, vias {len(vias)}/{expected_vias}, zones {len(zones)}/{expected_zones}"
        )

    # Check Edge.Cuts bounding box matches board size_mm
    edge_xs: list[float] = []
    edge_ys: list[float] = []
    for gl in _children(root, "gr_line"):
        if _atom(_child(gl, "layer")) == "Edge.Cuts":
            s, e = _child(gl, "start"), _child(gl, "end")
            if s and e:
                edge_xs.extend([float(_atom(s, 1)), float(_atom(e, 1))])
                edge_ys.extend([float(_atom(s, 2)), float(_atom(e, 2))])
    bw_got = round(max(edge_xs) - min(edge_xs), 3) if edge_xs else 0.0
    bh_got = round(max(edge_ys) - min(edge_ys), 3) if edge_ys else 0.0
    bw_exp = round(board["size"][0] / 1000.0, 3)
    bh_exp = round(board["size"][1] / 1000.0, 3)
    if abs(bw_got - bw_exp) > 0.01 or abs(bh_got - bh_exp) > 0.01:
        raise ValueError(f"Edge.Cuts size mismatch: got {bw_got}x{bh_got}mm, expected {bw_exp}x{bh_exp}mm")

    # 2. Optional cross-check with local OpenHardwareAtlas KiCad parser if available
    atlas_check: dict[str, Any] = {"available": False}
    atlas_root = resolve_atlas_root()
    if atlas_root is not None and (atlas_root / "atlas" / "kicad.py").is_file():
        if str(atlas_root) not in sys.path:
            sys.path.insert(0, str(atlas_root))
        from atlas import kicad as atlas_kicad

        parsed = atlas_kicad.board(pcb_text.encode("utf-8"))
        st = parsed["stats"]
        atlas_check = {
            "available": True,
            "layers": st["layer_count"],
            "components": st["components"],
            "nets": st["nets"],
            "pads": st["pads"],
            "segments": st["segments"],
            "vias": st["vias"],
            "zones": st["zones"],
            "thickness_mm": st["thickness_mm"],
            "warnings": sorted(parsed.get("warnings") or []),
            "parity_ok": (
                st["layer_count"] == len(board["copper"])
                and st["segments"] == expected_segs
                and st["vias"] == expected_vias
                and st["zones"] == expected_zones
                and not parsed.get("warnings")
            ),
        }
        if not atlas_check["parity_ok"]:
            raise ValueError(f"OpenHardwareAtlas KiCad parser parity mismatch: {atlas_check}")

    # 3. Real kicad-cli DRC check with zone refill (honestly report not_installed when absent!)
    kicad_cli = find_kicad_cli()
    if kicad_cli:
        ver_proc = subprocess.run([kicad_cli, "--version"], capture_output=True, text=True)
        drc_out = pcb_path.with_suffix(".drc.json")
        proc = subprocess.run(
            [kicad_cli, "pcb", "drc", "--refill-zones", "--format", "json", "--output", str(drc_out), str(pcb_path)],
            capture_output=True,
            text=True,
        )
        cli_status: dict[str, Any] = {
            "status": "ran",
            "version": ver_proc.stdout.strip() or None,
            "returncode": proc.returncode,
            "report": str(drc_out),
        }
        if drc_out.is_file():
            drc_data = json.loads(drc_out.read_text(encoding="utf-8"))
            viols = drc_data.get("violations") or []
            unconn = drc_data.get("unconnected_items") or []
            by_type: dict[str, int] = {}
            err_count = 0
            warn_count = 0
            for v in viols:
                k = f"{v.get('type')}:{v.get('severity')}"
                by_type[k] = by_type.get(k, 0) + 1
                if v.get("severity") == "error":
                    err_count += 1
                elif v.get("severity") == "warning":
                    warn_count += 1
            cli_status.update(
                {
                    "errors": err_count,
                    "warnings": warn_count,
                    "unconnected": len(unconn),
                    "violations_by_type": by_type,
                }
            )
    else:
        note = (
            "kicad-cli not found on host; verified via standalone S-expr + optional OpenHardwareAtlas KiCad parser"
            if atlas_check.get("available")
            else "kicad-cli not found on host; verified via standalone S-expr parser"
        )
        cli_status = {"status": "not_installed", "note": note}

    sch_ok = None
    sch_blocks: list[str] = []
    sch_cli_status: dict[str, Any] = {"status": "skipped"}
    if sch_path is not None and sch_path.is_file():
        sch_roots = parse_sexpr(sch_path.read_text(encoding="utf-8"))
        sch_root = next((r for r in sch_roots if isinstance(r, list) and r and r[0] == "kicad_sch"), None)
        sch_syms = _children(sch_root, "symbol") if sch_root else []
        sch_ok = len(sch_syms) == len(expected_parts)
        if not sch_ok:
            raise ValueError(f"Schematic symbol count {len(sch_syms)} != {len(expected_parts)}")
        if sch_root:
            sch_blocks = [_atom(t, 1) for t in _children(sch_root, "text") if _atom(t, 1)]

        # Optional/non-fatal live kicad-cli schematic ERC + netlist export verification
        if kicad_cli:
            erc_out = sch_path.with_suffix(".erc.json")
            cli_net_out = sch_path.with_suffix(".cli.net")
            erc_proc = subprocess.run(
                [kicad_cli, "sch", "erc", "--format", "json", "--output", str(erc_out), str(sch_path)],
                capture_output=True,
                text=True,
            )
            net_proc = subprocess.run(
                [kicad_cli, "sch", "export", "netlist", "--format", "kicadsexpr", "--output", str(cli_net_out), str(sch_path)],
                capture_output=True,
                text=True,
            )
            sch_cli_status = {
                "status": "ran",
                "version": cli_status.get("version"),
                "erc_returncode": erc_proc.returncode,
                "erc_report": str(erc_out),
                "netlist_returncode": net_proc.returncode,
                "netlist_export_ok": net_proc.returncode == 0 and cli_net_out.is_file(),
            }
            if net_proc.stderr.strip():
                sch_cli_status["netlist_stderr"] = net_proc.stderr.strip()
            if erc_out.is_file():
                try:
                    erc_data = json.loads(erc_out.read_text(encoding="utf-8"))
                    erc_viols = [v for s in (erc_data.get("sheets") or []) for v in (s.get("violations") or [])]
                    erc_by_type: dict[str, int] = {}
                    erc_errs = 0
                    erc_warns = 0
                    for v in erc_viols:
                        k = f"{v.get('type')}:{v.get('severity')}"
                        erc_by_type[k] = erc_by_type.get(k, 0) + 1
                        if v.get("severity") == "error":
                            erc_errs += 1
                        elif v.get("severity") == "warning":
                            erc_warns += 1
                    sch_cli_status.update(
                        {
                            "erc_errors": erc_errs,
                            "erc_warnings": erc_warns,
                            "erc_violations_by_type": erc_by_type,
                        }
                    )
                except Exception as exc:
                    sch_cli_status["erc_parse_error"] = str(exc)
            if cli_net_out.is_file():
                try:
                    # Verify KiCad's own schematic netlist matches design.json pin-for-pin
                    exp_net_pins: dict[str, set[tuple[str, str]]] = {}
                    for ref, p in expected_parts.items():
                        bind = p.get("bind") or {}
                        for site in (p.get("package") or {}).get("sites") or []:
                            pnum, pfunc = str(site[0]), str(site[1])
                            nn = str(bind.get(pnum) or bind.get(pfunc) or "")
                            if nn and nn != "-":
                                exp_net_pins.setdefault(nn, set()).add((ref, pnum))
                    cli_roots = parse_sexpr(cli_net_out.read_text(encoding="utf-8"))
                    cli_export = next((r for r in cli_roots if isinstance(r, list) and r and r[0] == "export"), None)
                    cli_nets_node = _child(cli_export, "nets") if cli_export else None
                    got_net_pins: dict[str, set[tuple[str, str]]] = {}
                    for nnode in (_children(cli_nets_node, "net") if cli_nets_node else []):
                        nname = _atom(_child(nnode, "name"), 1)
                        if not nname or nname.startswith("unconnected-("):
                            continue
                        pins_set = {
                            (_atom(_child(nd, "ref"), 1), _atom(_child(nd, "pin"), 1))
                            for nd in _children(nnode, "node")
                        }
                        got_net_pins[nname] = pins_set
                    sch_cli_status["netlist_nets_count"] = len(got_net_pins)
                    sch_cli_status["netlist_parity_ok"] = got_net_pins == exp_net_pins
                except Exception as exc:
                    sch_cli_status["netlist_parity_error"] = str(exc)
        else:
            sch_cli_status = {"status": "not_installed"}

    return {
        "schema": "KiCadExportVerification/1",
        "ok": True,
        "layers": len(cu_layers),
        "board_mm": [bw_got, bh_got],
        "footprints": len(part_fps),
        "lcsc_tagged_footprints": lcsc_tagged_count,
        "npth_holes": npth_count,
        "pads": pad_total,
        "segments": len(segs),
        "vias": len(vias),
        "zones": len(zones),
        "schematic_symbols_ok": sch_ok,
        "schematic_blocks": sch_blocks,
        "atlas_kicad_readback": atlas_check,
        "kicad_cli": cli_status,
        "kicad_cli_sch": sch_cli_status,
    }


def export_kicad_project(project_dir: Path, *, name: str | None = None, out_dir: Path | None = None) -> dict[str, Any]:
    """Export complete editable KiCad 8 project (.kicad_pcb, .kicad_sch, .net, .kicad_pro) + verification report."""
    design_path = project_dir / "design.json"
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json in {project_dir}")
    design = json.loads(design_path.read_text(encoding="utf-8"))
    proj_name = name or project_dir.name
    kdir = out_dir or (project_dir / "kicad")
    kdir.mkdir(parents=True, exist_ok=True)

    pcb_text = build_kicad_pcb(design, name=proj_name)
    sch_text, net_text = build_kicad_sch_and_netlist(design, name=proj_name)
    board = design["board"]
    line_mm = round(float(board.get("line", 150)) / 1000.0, 4)
    gap_mm = round(float(board.get("gap", 150)) / 1000.0, 4)
    through = board.get("through_um") or [300, 250, 500]
    via_drill_mm = round(float(through[1] if len(through) >= 2 else 250) / 1000.0, 4)
    via_dia_mm = round(float(through[2] if len(through) >= 3 else 500) / 1000.0, 4)
    min_fin_mm = round(float(board.get("min_finished_um", 250)) / 1000.0, 4)
    edge_clr_mm = round(
        max(0.25, float((board.get("rules") or {}).get("edge_um") or (board.get("rules") or {}).get("copper_edge_um") or 400) / 1000.0),
        4,
    )
    pro_text = json.dumps(
        {
            "meta": {"filename": f"{proj_name}.kicad_pro", "version": 1},
            "board": {
                "design_settings": {
                    "rules": {
                        "min_clearance": gap_mm,
                        "min_track_width": line_mm,
                        "min_via_diameter": min(via_dia_mm, 0.5),
                        "min_via_annular_width": 0.05,
                        "min_through_hole_diameter": min(min_fin_mm, via_drill_mm),
                        "min_hole_clearance": gap_mm,
                        "min_copper_edge_clearance": min(edge_clr_mm, 0.3),
                        "solder_mask_clearance": 0.05,
                        "solder_mask_min_width": 0.08,
                    }
                }
            },
            "net_settings": {
                "classes": [
                    {
                        "name": "Default",
                        "clearance": gap_mm,
                        "track_width": line_mm,
                        "via_diameter": via_dia_mm,
                        "via_drill": via_drill_mm,
                    }
                ]
            },
            "sheets": [[_uid(f"sch.{proj_name}"), "Root"]],
        },
        indent=2,
    ) + "\n"

    pcb_path = kdir / f"{proj_name}.kicad_pcb"
    sch_path = kdir / f"{proj_name}.kicad_sch"
    net_path = kdir / f"{proj_name}.net"
    pro_path = kdir / f"{proj_name}.kicad_pro"
    pcb_path.write_bytes(pcb_text.encode("utf-8"))
    sch_path.write_bytes(sch_text.encode("utf-8"))
    net_path.write_bytes(net_text.encode("utf-8"))
    pro_path.write_bytes(pro_text.encode("utf-8"))

    report = verify_kicad_export(design, pcb_path, sch_path)
    report["files"] = {
        pcb_path.name: {"bytes": pcb_path.stat().st_size, "sha256": hashlib.sha256(pcb_path.read_bytes()).hexdigest()},
        sch_path.name: {"bytes": sch_path.stat().st_size, "sha256": hashlib.sha256(sch_path.read_bytes()).hexdigest()},
        net_path.name: {"bytes": net_path.stat().st_size, "sha256": hashlib.sha256(net_path.read_bytes()).hexdigest()},
        pro_path.name: {"bytes": pro_path.stat().st_size, "sha256": hashlib.sha256(pro_path.read_bytes()).hexdigest()},
    }
    (kdir / "kicad_verify.json").write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export AI-EDA project to editable KiCad 8/9 files and verify readback.")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    rep = export_kicad_project(args.project_dir, name=args.name, out_dir=args.out)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
