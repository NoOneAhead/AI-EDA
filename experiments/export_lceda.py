"""Compliant JLCPCB / EasyEDA (嘉立创 EDA) Dual-Target Exporter & Independent Readback Verifier.

Generates two zero-scraping, 100% legal EasyEDA import deliverables directly from AI-EDA's
`design.json` + public MPN-to-LCSC order-code table (NEVER scrapes or redistributes
proprietary EasyEDA/JLCPCB library files or UUIDs):

  1. `<name>_lceda_pro_kicad.zip` (RECOMMENDED for 嘉立创 EDA 专业版 / EasyEDA Pro):
     Bundles `kicad-cli`-verified KiCad 8/9/10 `.kicad_pro` + `.kicad_pcb` + `.kicad_sch` + `.net`
     where every footprint and schematic symbol carries public `LCSC` and `Manufacturer` properties,
     plus `BOM_LCSC.csv` and a bilingual import guide (`README_LCEDA_IMPORT.txt`).
     In EasyEDA Pro: `文件 -> 导入 -> KiCad` -> select the ZIP or extracted folder.

  2. `<name>_easyeda_std.json` (Native EasyEDA Standard `"docType": "3"` open PCB JSON):
     Directly importable in both 嘉立创 EDA 标准版 (`文件 -> 打开 -> EasyEDA...`) and 专业版!
     Encodes board outline (`BoardOutLine` layer 10), all copper layers (`1`, `2`, `21`..`20+inner`),
     component `LIB` groups with `Supplier Part` (LCSC) / `Manufacturer Part` (MPN) / `package`,
     exact SMD & PTH `PAD`s, copper `TRACK`s, `VIA`s, NPTH `HOLE`s, and `COPPERAREA` planes/zones
     in EasyEDA's native 10 mil (`0.254 mm`) canvas unit.
     Independently verified by both our standalone structural/unit/parity checker AND
     `OpenHardwareAtlas`'s `atlas.easyeda.document()` parser when available on disk.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

_EXP_DIR = Path(__file__).resolve().parent
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

import export_kicad
import fab_pack

# EasyEDA Standard PCB JSON canvas unit is 10 mil = 0.254 mm = 254.0 um
UM_PER_EE_UNIT = 254.0
ORIGIN_X_EE = 4000.0
ORIGIN_Y_EE = 3000.0


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fe(v: float) -> str:
    if abs(v) < 1e-9:
        v = 0.0
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _ee_xy(x_um: float, y_um: float, board_h_um: float) -> tuple[float, float]:
    """Convert AI-EDA Y-up um to EasyEDA Standard Y-down 10-mil canvas coordinates."""
    return (
        ORIGIN_X_EE + float(x_um) / UM_PER_EE_UNIT,
        ORIGIN_Y_EE + (float(board_h_um) - float(y_um)) / UM_PER_EE_UNIT,
    )


def _ee_layer_id(layer: int, total_layers: int) -> str:
    if layer == 1:
        return "1"
    if layer == total_layers:
        return "2"
    # EasyEDA Standard inner copper layers start at 21 (Inner1 = 21, Inner2 = 22, ...)
    return str(20 + (layer - 1))


def _pad_is_pth_um(land: dict[str, Any]) -> tuple[bool, float]:
    pth = land.get("pth_um")
    if isinstance(pth, (list, tuple)) and pth:
        dia = float(pth[1]) if len(pth) >= 2 and isinstance(pth[1], (int, float)) and pth[1] > 0 else float(pth[0])
        if dia > 0:
            return True, dia
    elif isinstance(pth, (int, float)) and pth > 0:
        return True, float(pth)
    for key in ("drill", "hole_um", "drill_um", "finished"):
        val = land.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return True, float(val)
    return False, 0.0


def _clean_attr(val: str) -> str:
    return str(val).replace("~", "_").replace("`", "'").replace("#@$", "_")


def _ref_prefix(ref: str) -> str:
    out = []
    for ch in ref:
        if ch.isalpha():
            out.append(ch)
        else:
            break
    return "".join(out) or "U"


def build_easyeda_std_pcb_json(design: dict[str, Any], name: str = "aieda_board") -> dict[str, Any]:
    """Build a compliant EasyEDA Standard `docType: "3"` PCB JSON document from AI-EDA `design.json`."""
    board = design["board"]
    routes = design.get("routes") or []
    bw_um, bh_um = float(board["size"][0]), float(board["size"][1])
    copper_um = board.get("copper") or [35, 35]
    n_layers = len(copper_um)

    # Layer table conforming to EasyEDA Standard PCB JSON specification
    layers: list[str] = [
        "1~TopLayer~#FF0000~true~true~true~",
        "2~BottomLayer~#0000FF~true~true~true~",
        "3~TopSilkLayer~#FFCC00~true~true~true~",
        "4~BottomSilkLayer~#66CC33~true~true~true~",
        "5~TopPasteMaskLayer~#808080~true~true~true~",
        "6~BottomPasteMaskLayer~#800000~true~true~true~",
        "7~TopSolderMaskLayer~#800080~true~true~true~",
        "8~BottomSolderMaskLayer~#AA00FF~true~true~true~",
        "9~Ratlines~#6464FF~false~true~true~",
        "10~BoardOutLine~#FF00FF~true~true~true~",
        "11~Multi-Layer~#C0C0C0~true~true~true~",
        "12~Document~#FFFFFF~true~true~true~",
        "13~TopAssembly~#33CC99~true~true~true~",
        "14~BottomAssembly~#5555FF~true~true~true~",
        "15~Mechanical~#F022F0~true~true~true~",
    ]
    inner_colors = ["#800000", "#008000", "#008080", "#808000", "#800080", "#0080FF"]
    planes_map = {int(k): str(v) for k, v in (board.get("planes") or {}).items()}
    for l_idx in range(2, n_layers):
        ee_lid = _ee_layer_id(l_idx, n_layers)
        inner_num = l_idx - 1
        col = inner_colors[(inner_num - 1) % len(inner_colors)]
        lkind = "Plane" if l_idx in planes_map else "Signal"
        layers.append(f"{ee_lid}~Inner{inner_num}~{col}~true~true~true~{lkind}")

    gge_seq = 0

    def next_id() -> str:
        nonlocal gge_seq
        gge_seq += 1
        return f"gge{gge_seq}"

    shapes: list[str] = []

    # 1. Board Outline (layer 10 = BoardOutLine) + interior cutouts only
    raw_outline = board.get("outline") or [[0, 0], [bw_um, 0], [bw_um, bh_um], [0, bh_um]]
    has_custom_outline = bool(board.get("outline")) and len(board.get("outline") or []) > 4
    out_pts = [_ee_xy(pt[0], pt[1], bh_um) for pt in raw_outline]
    if out_pts and out_pts[0] != out_pts[-1]:
        out_pts.append(out_pts[0])
    out_str = " ".join(f"{_fe(x)} {_fe(y)}" for x, y in out_pts)
    shapes.append(f"TRACK~1~10~~{out_str}~{next_id()}~0")

    for cutout in board.get("cutouts") or []:
        lo, hi = cutout
        if has_custom_outline and (
            float(lo[0]) <= 1.0
            or float(lo[1]) <= 1.0
            or float(hi[0]) >= bw_um - 1.0
            or float(hi[1]) >= bh_um - 1.0
        ):
            continue
        cpts = [
            _ee_xy(lo[0], lo[1], bh_um),
            _ee_xy(hi[0], lo[1], bh_um),
            _ee_xy(hi[0], hi[1], bh_um),
            _ee_xy(lo[0], hi[1], bh_um),
        ]
        cpts.append(cpts[0])
        cstr = " ".join(f"{_fe(x)} {_fe(y)}" for x, y in cpts)
        shapes.append(f"TRACK~1~10~~{cstr}~{next_id()}~0")

    # 2. NPTH Mounting Holes
    for hole in board.get("npth") or []:
        at, dia_um = hole[0], float(hole[1])
        hx, hy = _ee_xy(at[0], at[1], bh_um)
        hr_ee = (dia_um * 0.5) / UM_PER_EE_UNIT
        shapes.append(f"HOLE~{_fe(hx)}~{_fe(hy)}~{_fe(hr_ee)}~{next_id()}~0")

    # 3. Component LIB groups (pads + assembly outline + silkscreen refdes + public LCSC metadata)
    for p in sorted(board.get("parts") or [], key=lambda x: str(x["id"])):
        ref = str(p["id"])
        mpn = str(p["mpn"])
        pkg = p.get("package") or {}
        pkg_kind = str(pkg.get("kind") or "PART")
        val = str((pkg.get("parameters") or {}).get("value") or mpn)
        bottom = bool(p.get("bottom", False))
        side_layer = "2" if bottom else "1"
        silk_layer = "4" if bottom else "3"
        asm_layer = "14" if bottom else "13"
        rot_deg = int(p.get("rot", 0)) % 360
        ax_um, ay_um = float(p["at"][0]), float(p["at"][1])
        cx_ee, cy_ee = _ee_xy(ax_um, ay_um, bh_um)

        lcsc_code, mfg_name = export_kicad._part_lcsc_and_mfg(design, mpn)
        attr_pairs = [
            "package", _clean_attr(pkg_kind),
            "pre", _clean_attr(_ref_prefix(ref)),
            "Manufacturer Part", _clean_attr(mpn),
        ]
        if lcsc_code:
            attr_pairs.extend(["Supplier Part", _clean_attr(lcsc_code), "LCSC", _clean_attr(lcsc_code)])
        if mfg_name:
            attr_pairs.extend(["Manufacturer", _clean_attr(mfg_name)])
        attr_str = "`".join(attr_pairs)

        lib_gid = next_id()
        # EasyEDA LIB header fields (checked against docs.easyeda.com + OpenHardwareAtlas atlas/easyeda.py):
        # 0=LIB, 1=x, 2=y, 3=c_para, 4=rot, 5=importFlag, 6=id, 7=layerId, 8=uuid, 9=locked
        group_items: list[str] = [
            f"LIB~{_fe(cx_ee)}~{_fe(cy_ee)}~{attr_str}~{rot_deg}~0~{lib_gid}~{side_layer}~~0"
        ]

        # Body outline in board coordinates on TopAssembly (13) / BottomAssembly (14)
        body = pkg.get("body") or [1200, 900]
        bo = pkg.get("body_offset") or [0, 0]
        dx_um = -float(bo[0]) if bottom else float(bo[0])
        dy_um = float(bo[1])
        bw_part, bh_part = float(body[0]), float(body[1])
        for _ in range(rot_deg // 90):
            dx_um, dy_um = -dy_um, dx_um
            bw_part, bh_part = bh_part, bw_part
        bcx_um, bcy_um = ax_um + dx_um, ay_um + dy_um
        bpts = [
            _ee_xy(bcx_um - bw_part * 0.5, bcy_um - bh_part * 0.5, bh_um),
            _ee_xy(bcx_um + bw_part * 0.5, bcy_um - bh_part * 0.5, bh_um),
            _ee_xy(bcx_um + bw_part * 0.5, bcy_um + bh_part * 0.5, bh_um),
            _ee_xy(bcx_um - bw_part * 0.5, bcy_um + bh_part * 0.5, bh_um),
        ]
        bpts.append(bpts[0])
        bstr = " ".join(f"{_fe(x)} {_fe(y)}" for x, y in bpts)
        group_items.append(f"TRACK~0.5~{asm_layer}~~{bstr}~{next_id()}~0")

        # Refdes (P, visible on silkscreen) & Value (N, hidden on assembly)
        tx_ee, ty_ee = _ee_xy(bcx_um, bcy_um + bh_part * 0.5 + 550.0, bh_um)
        vx_ee, vy_ee = _ee_xy(bcx_um, bcy_um - bh_part * 0.5 - 550.0, bh_um)
        mirror_flag = "1" if bottom else ""
        # TEXT fields: 0=TEXT, 1=type(P/N), 2=x, 3=y, 4=strokeW, 5=rot, 6=mirror, 7=layer, 8=net, 9=fontSize, 10=text, 11=path, 12=display, 13=id, 14=font, 15=locked
        group_items.append(
            f"TEXT~P~{_fe(tx_ee)}~{_fe(ty_ee)}~0.5~0~{mirror_flag}~{silk_layer}~~3.2~{_clean_attr(ref)}~~1~{next_id()}~default~0"
        )
        group_items.append(
            f"TEXT~N~{_fe(vx_ee)}~{_fe(vy_ee)}~0.5~0~{mirror_flag}~{asm_layer}~~2.8~{_clean_attr(val)}~~0~{next_id()}~default~0"
        )

        # Component Pads (absolute board coordinates + exact orthogonal rotated dimensions)
        lands = pkg.get("lands") or {}
        bind = p.get("bind") or {}
        for site in pkg.get("sites") or []:
            pnum = str(site[0])
            pfunc = str(site[1])
            u_um = -float(site[3][0]) if bottom else float(site[3][0])
            v_um = float(site[3][1])
            land = lands.get(site[4]) or {}
            sz = land.get("size") or [500, 500]
            pw_um, ph_um = float(sz[0]), float(sz[1])
            for _ in range(rot_deg // 90):
                u_um, v_um = -v_um, u_um
                pw_um, ph_um = ph_um, pw_um
            px_ee, py_ee = _ee_xy(ax_um + u_um, ay_um + v_um, bh_um)
            pw_ee = pw_um / UM_PER_EE_UNIT
            ph_ee = ph_um / UM_PER_EE_UNIT

            net_name = str(bind.get(pnum) or bind.get(pfunc) or "")
            if net_name == "-":
                net_name = ""
            net_clean = _clean_attr(net_name)

            is_pth, drill_um = _pad_is_pth_um(land)
            if is_pth:
                pad_shape = "ELLIPSE"
                pad_layer = "11"  # Multi-Layer
                hole_r_ee = (drill_um * 0.5) / UM_PER_EE_UNIT
            else:
                pad_shape = "RECT" if land.get("rect", True) else "ELLIPSE"
                pad_layer = side_layer
                hole_r_ee = 0.0

            # PAD fields: 0=PAD, 1=shape, 2=x, 3=y, 4=w, 5=h, 6=layerId, 7=net, 8=pin, 9=holeRadius, 10=points, 11=rot, 12=id, 13=holeLen, 14=holePts, 15=plated, 16=locked
            group_items.append(
                f"PAD~{pad_shape}~{_fe(px_ee)}~{_fe(py_ee)}~{_fe(pw_ee)}~{_fe(ph_ee)}~{pad_layer}~{net_clean}~{_clean_attr(pnum)}~{_fe(hole_r_ee)}~~0~{next_id()}~0~~Y~0"
            )
            for vip in land.get("vip_um") or []:
                vu = -(float(site[3][0]) + float(vip[0])) if bottom else (float(site[3][0]) + float(vip[0]))
                vv = float(site[3][1]) + float(vip[1])
                for _ in range(rot_deg // 90):
                    vu, vv = -vv, vu
                vx_ee, vy_ee = _ee_xy(ax_um + vu, ay_um + vv, bh_um)
                v_dia_ee = float(vip[4] if len(vip) > 4 else 500) / UM_PER_EE_UNIT
                v_hr_ee = (float(vip[3] if len(vip) > 3 else vip[2]) * 0.5) / UM_PER_EE_UNIT
                shapes.append(
                    f"VIA~{_fe(vx_ee)}~{_fe(vy_ee)}~{_fe(v_dia_ee)}~{net_clean}~{_fe(v_hr_ee)}~{next_id()}~0"
                )

        shapes.append("#@$".join(group_items))

    # 4. Copper Tracks & Vias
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
        nname = _clean_attr(str(r.get("net") or ""))
        net_base_um = net_rule_widths.get(str(r.get("net") or ""), default_line_um)
        widths = r.get("width_um")
        for si, seg in enumerate(r.get("lines") or []):
            a, z, layer = seg[0], seg[1], int(seg[2])
            ax_ee, ay_ee = _ee_xy(a[0], a[1], bh_um)
            zx_ee, zy_ee = _ee_xy(z[0], z[1], bh_um)
            if isinstance(widths, dict):
                seg_w_um = float(widths.get(str(si), widths.get(si, net_base_um)))
            elif isinstance(widths, list):
                seg_w_um = float(widths[si]) if si < len(widths) else net_base_um
            elif isinstance(widths, (int, float)):
                seg_w_um = float(widths)
            else:
                seg_w_um = net_base_um
            w_ee = seg_w_um / UM_PER_EE_UNIT
            ee_lid = _ee_layer_id(layer, n_layers)
            shapes.append(
                f"TRACK~{_fe(w_ee)}~{ee_lid}~{nname}~{_fe(ax_ee)} {_fe(ay_ee)} {_fe(zx_ee)} {_fe(zy_ee)}~{next_id()}~0"
            )

        for via in r.get("vias") or []:
            vx_ee, vy_ee = _ee_xy(via["at"][0], via["at"][1], bh_um)
            dia_ee = float(via.get("land") or 500) / UM_PER_EE_UNIT
            hole_r_ee = (float(via.get("finished") or via.get("tool") or 250) * 0.5) / UM_PER_EE_UNIT
            shapes.append(
                f"VIA~{_fe(vx_ee)}~{_fe(vy_ee)}~{_fe(dia_ee)}~{nname}~{_fe(hole_r_ee)}~{next_id()}~0"
            )

    # 5. Planes & Split Copper Zones (COPPERAREA)
    edge_clr_um = max(
        300.0,
        float((board.get("rules") or {}).get("edge_um") or (board.get("rules") or {}).get("copper_edge_um") or 400.0),
    )
    plane_ee_pts: list[tuple[float, float]] = [
        _ee_xy(edge_clr_um, bh_um - edge_clr_um, bh_um),
        _ee_xy(bw_um - edge_clr_um, bh_um - edge_clr_um, bh_um),
        _ee_xy(bw_um - edge_clr_um, edge_clr_um, bh_um),
        _ee_xy(edge_clr_um, edge_clr_um, bh_um),
    ]
    if has_custom_outline:
        try:
            from shapely.geometry import Polygon as _ShPoly

            opoly = _ShPoly(out_pts[:-1] if len(out_pts) > 3 and out_pts[0] == out_pts[-1] else out_pts)
            if not opoly.is_valid:
                opoly = opoly.buffer(0)
            inset = opoly.buffer(-(edge_clr_um / UM_PER_EE_UNIT), join_style=2)
            if inset.geom_type == "MultiPolygon":
                inset = max(inset.geoms, key=lambda g: g.area)
            if not inset.is_empty and inset.geom_type == "Polygon":
                coords = list(inset.exterior.coords)[:-1]
                if len(coords) >= 3:
                    plane_ee_pts = [(float(x), float(y)) for x, y in coords]
        except Exception:
            pass
    for l_idx, nname in sorted(planes_map.items()):
        ee_lid = _ee_layer_id(l_idx, n_layers)
        pts_flat = " ".join(f"{_fe(x)} {_fe(y)}" for x, y in plane_ee_pts)
        svg_path = "M" + " ".join(f"{_fe(x)},{_fe(y)}" for x, y in plane_ee_pts) + "z"
        shapes.append(
            f'COPPERAREA~1~{ee_lid}~{_clean_attr(nname)}~{pts_flat}~1~solid~{next_id()}~spoke~none~[["{svg_path}"]]'
        )

    for z in board.get("zones") or []:
        ee_lid = _ee_layer_id(int(z["layer"]), n_layers)
        nname = _clean_attr(str(z["net"]))
        lo, hi = z["lo"], z["hi"]
        zpts = [
            _ee_xy(lo[0], hi[1], bh_um),
            _ee_xy(hi[0], hi[1], bh_um),
            _ee_xy(hi[0], lo[1], bh_um),
            _ee_xy(lo[0], lo[1], bh_um),
        ]
        pts_flat = " ".join(f"{_fe(x)} {_fe(y)}" for x, y in zpts)
        svg_path = "M" + " ".join(f"{_fe(x)},{_fe(y)}" for x, y in zpts) + "z"
        shapes.append(
            f'COPPERAREA~1~{ee_lid}~{nname}~{pts_flat}~1~solid~{next_id()}~spoke~none~[["{svg_path}"]]'
        )

    bw_ee = bw_um / UM_PER_EE_UNIT
    bh_ee = bh_um / UM_PER_EE_UNIT
    return {
        "head": {
            "docType": "3",
            "editorVersion": "6.5.44",
            "newgId": True,
            "c_para": {
                "Title": name,
                "Generator": "AI-EDA 1.0.0 (Zero-Scraping EasyEDA Std JSON Export)",
            },
            "x": _fe(ORIGIN_X_EE),
            "y": _fe(ORIGIN_Y_EE),
            "hasIdFlag": True,
            "importFlag": 0,
            "transformList": "",
        },
        "canvas": f"CA~1000~1000~#000000~yes~#FFFFFF~10~1000~1000~line~0.5~mm~1~45~visible~0.5~{_fe(ORIGIN_X_EE)}~{_fe(ORIGIN_Y_EE)}~0~none",
        "shape": shapes,
        "layers": layers,
        "objects": [
            "All~true~false",
            "Component~true~true",
            "Prefix~true~true",
            "Name~true~false",
            "Track~true~true",
            "Pad~true~true",
            "Via~true~true",
            "Hole~true~true",
            "Copper_Area~true~true",
        ],
        "BBox": {
            "x": round(ORIGIN_X_EE, 4),
            "y": round(ORIGIN_Y_EE, 4),
            "width": round(bw_ee, 4),
            "height": round(bh_ee, 4),
        },
        "preference": {
            "hideFootprints": "",
            "hideNets": "",
        },
        "DRCRULE": {
            "Default": {
                "trackWidth": round(default_line_um / UM_PER_EE_UNIT, 4),
                "clearance": round(float(board.get("gap", 150)) / UM_PER_EE_UNIT, 4),
                "viaHoleDiameter": round(float((board.get("through_um") or [300, 250, 500])[2]) / UM_PER_EE_UNIT, 4),
                "viaHoleD": round(float((board.get("through_um") or [300, 250, 500])[1]) / UM_PER_EE_UNIT, 4),
            },
            "isRealtime": False,
            "isDrcOnRoutingOrPlace": False,
            "checkObjectToCopperarea": True,
            "showDRCRoutingLine": True,
        },
        "netColors": {},
    }


def verify_easyeda_std_json(design: dict[str, Any], ee_json_path: Path) -> dict[str, Any]:
    """Independently verify exported EasyEDA Standard `docType: "3"` PCB JSON + OpenHardwareAtlas cross-check."""
    raw_bytes = ee_json_path.read_bytes()
    doc = json.loads(raw_bytes.decode("utf-8"))
    if str((doc.get("head") or {}).get("docType")) != "3":
        raise ValueError("EasyEDA JSON head.docType must be '3'")

    board = design["board"]
    routes = design.get("routes") or []
    exp_layers = len(board.get("copper") or [35, 35])
    exp_parts = {str(p["id"]): p for p in (board.get("parts") or [])}
    exp_pads = sum(len((p.get("package") or {}).get("sites") or []) for p in exp_parts.values())
    exp_segs = sum(len(r.get("lines") or []) for r in routes)
    exp_vip_vias = sum(
        len(((p.get("package") or {}).get("lands") or {}).get(s[4], {}).get("vip_um") or [])
        for p in exp_parts.values()
        for s in ((p.get("package") or {}).get("sites") or [])
    )
    exp_vias = sum(len(r.get("vias") or []) for r in routes) + exp_vip_vias
    exp_holes = len(board.get("npth") or [])
    exp_zones = len(board.get("planes") or {}) + len(board.get("zones") or {})

    lib_refs: set[str] = set()
    pad_count = 0
    seg_count = 0
    via_count = 0
    hole_count = 0
    zone_count = 0
    outline_xs: list[float] = []
    outline_ys: list[float] = []
    pad_net_mismatches: list[str] = []

    for shape in doc.get("shape") or []:
        if shape.startswith("LIB~"):
            group = shape.split("#@$")
            ref = ""
            for item in group[1:]:
                if item.startswith("TEXT~P~"):
                    ref = item.split("~")[10]
                    break
            lib_refs.add(ref)
            exp_p = exp_parts.get(ref)
            bind = (exp_p.get("bind") or {}) if exp_p else {}
            sites = {str(s[0]): str(s[1]) for s in ((exp_p or {}).get("package") or {}).get("sites") or []}
            for item in group[1:]:
                if item.startswith("PAD~"):
                    pad_count += 1
                    v = item.split("~")
                    pnum, got_net = v[8], v[7]
                    want_net = str(bind.get(pnum) or bind.get(sites.get(pnum, "")) or "")
                    if want_net == "-":
                        want_net = ""
                    if got_net != _clean_attr(want_net):
                        pad_net_mismatches.append(f"{ref}.{pnum}: got {got_net!r}, expected {want_net!r}")
        elif shape.startswith("TRACK~"):
            v = shape.split("~")
            if v[2] == "10":
                nums = [float(x) for x in v[4].split()]
                outline_xs.extend(nums[0::2])
                outline_ys.extend(nums[1::2])
            else:
                seg_count += 1
        elif shape.startswith("VIA~"):
            via_count += 1
        elif shape.startswith("HOLE~"):
            hole_count += 1
        elif shape.startswith("COPPERAREA~"):
            zone_count += 1

    if lib_refs != set(exp_parts.keys()):
        raise ValueError(
            f"EasyEDA LIB refdes mismatch: missing={sorted(set(exp_parts) - lib_refs)}, extra={sorted(lib_refs - set(exp_parts))}"
        )
    if pad_net_mismatches:
        raise ValueError(f"EasyEDA pad-to-net mismatches: {pad_net_mismatches[:5]}")
    if (
        pad_count != exp_pads
        or seg_count != exp_segs
        or via_count != exp_vias
        or hole_count != exp_holes
        or zone_count != exp_zones
    ):
        raise ValueError(
            f"EasyEDA element parity mismatch: pads={pad_count}/{exp_pads}, segs={seg_count}/{exp_segs}, "
            f"vias={via_count}/{exp_vias}, holes={hole_count}/{exp_holes}, zones={zone_count}/{exp_zones}"
        )

    bw_got_mm = round((max(outline_xs) - min(outline_xs)) * 0.254, 3) if outline_xs else 0.0
    bh_got_mm = round((max(outline_ys) - min(outline_ys)) * 0.254, 3) if outline_ys else 0.0
    bw_exp_mm = round(float(board["size"][0]) / 1000.0, 3)
    bh_exp_mm = round(float(board["size"][1]) / 1000.0, 3)
    if abs(bw_got_mm - bw_exp_mm) > 0.02 or abs(bh_got_mm - bh_exp_mm) > 0.02:
        raise ValueError(f"EasyEDA BoardOutLine size mismatch: got {bw_got_mm}x{bh_got_mm}mm, expected {bw_exp_mm}x{bh_exp_mm}mm")

    # Optional cross-check with local OpenHardwareAtlas EasyEDA Standard parser if available
    atlas_check: dict[str, Any] = {"available": False}
    atlas_root = export_kicad.resolve_atlas_root()
    if atlas_root is not None and (atlas_root / "atlas" / "easyeda.py").is_file():
        if str(atlas_root) not in sys.path:
            sys.path.insert(0, str(atlas_root))
        from atlas import easyeda as atlas_easyeda

        parsed = atlas_easyeda.document(raw_bytes)
        st = parsed["stats"]
        # Note: atlas/easyeda.py always tags "layers_from_editor_config" on valid EasyEDA JSON (informational only).
        fatal_warnings = [w for w in (parsed.get("warnings") or []) if w != "layers_from_editor_config"]
        atlas_check = {
            "available": True,
            "layers": st["layer_count"],
            "components": st["components"],
            "pads": st["pads"],
            "segments": st["segments"],
            "vias": st["vias"],
            "zones": st["zones"],
            "warnings": sorted(parsed.get("warnings") or []),
            "parity_ok": (
                st["layer_count"] == exp_layers
                and st["components"] == len(exp_parts)
                and st["pads"] == exp_pads
                and st["segments"] == exp_segs
                and st["vias"] == exp_vias
                and st["zones"] == exp_zones
                and not fatal_warnings
            ),
        }
        if not atlas_check["parity_ok"]:
            raise ValueError(f"OpenHardwareAtlas EasyEDA parser parity mismatch: {atlas_check}")

    return {
        "schema": "EasyEDAStdVerification/1",
        "ok": True,
        "docType": "3",
        "layers": exp_layers,
        "board_mm": [bw_got_mm, bh_got_mm],
        "components": len(lib_refs),
        "pads": pad_count,
        "segments": seg_count,
        "vias": via_count,
        "npth_holes": hole_count,
        "zones": zone_count,
        "atlas_easyeda_readback": atlas_check,
    }


def _import_guide_text(name: str, layers: int, lcsc_mapped: int, parts_total: int) -> str:
    return (
        f"# 嘉立创 EDA 导入指南 / EasyEDA Import Guide ({name})\n\n"
        f"板层 / Layers: {layers}L | 器件 / Parts: {parts_total} | 立创公开料号映射 / Public LCSC Mapped: {lcsc_mapped}/{parts_total}\n\n"
        "## 方式 1（推荐）：嘉立创 EDA 专业版 (EasyEDA Pro) 一键导入 KiCad 工程包\n"
        f"文件：`{name}_lceda_pro_kicad.zip`（已通过真实 kicad-cli DRC/ERC 验证，全部封装与符号均自带 `LCSC` 料号属性）\n"
        "步骤：\n"
        "  1. 打开 嘉立创 EDA 专业版（桌面客户端或网页版 pro.lceda.cn）。\n"
        "  2. 菜单栏点击 `文件 -> 导入 -> KiCad`。\n"
        f"  3. 选择 `{name}_lceda_pro_kicad.zip`（或解压后的 `.kicad_pro` + `.kicad_pcb` + `.kicad_sch`）。\n"
        "  4. 导入后在 PCB 页面按 `Shift+B` 重建全部铺铜区域，并在 `设计 -> 检查 DRC` 复核嘉立创工艺规则。\n"
        "  5. 打开 `工具 -> BOM` 即可自动识别全部器件的 `LCSC` 商城编号，用于 3D 预览与嘉立创 SMT 下单核价。\n\n"
        "## 方式 2：嘉立创 EDA 标准版 / 专业版 直接打开原生 EasyEDA 标准版 PCB JSON\n"
        f"文件：`{name}_easyeda_std.json`（开放 `docType: \"3\"` 规范，已通过独立解析器回读校验）\n"
        "步骤：\n"
        "  1. 在 嘉立创 EDA 标准版（lceda.cn）点击 `文件 -> 打开 -> EasyEDA...`，选择该 JSON 文件即可打开 PCB；\n"
        "     或在 嘉立创 EDA 专业版点击 `文件 -> 导入 -> EasyEDA (Standard)`。\n"
        "  2. 打开后请执行 `Shift+B` 重建铺铜（COPPERAREA）并复核 DRC 与过孔/板框边界。\n\n"
        "## 合规与验证范围说明 / Compliance & Verification Notice\n"
        "- 本导出包 100% 由 AI-EDA 自有几何与公开 MPN->LCSC 订货编号表生成，未抓取、未缓存、未分发任何嘉立创官方私有器件库文件。\n"
        "- KiCad 8/9 工程已由本机 kicad-cli 与 OpenHardwareAtlas 独立校验；EasyEDA 标准版 JSON 已由独立结构与 OpenHardwareAtlas EasyEDA 解析器离线校验，但尚未在嘉立创 EDA 桌面客户端内人工点击打开复测。\n"
    )


def export_lceda_package(project_dir: Path, *, name: str | None = None, out_dir: Path | None = None) -> dict[str, Any]:
    """Export EasyEDA Pro (KiCad+LCSC ZIP) + EasyEDA Standard (docType 3 JSON) into `<project>/lceda_import/`."""
    design_path = project_dir / "design.json"
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json in {project_dir}")
    design = json.loads(design_path.read_text(encoding="utf-8"))
    board = design["board"]
    proj_name = name or project_dir.name
    layers = len(board.get("copper") or [35, 35])
    parts = board.get("parts") or []

    dest = out_dir or (project_dir / "lceda_import")
    dest.mkdir(parents=True, exist_ok=True)

    # Ensure KiCad project exists with LCSC properties (reuse project_dir/kicad if present and matching name)
    kdir = project_dir / "kicad"
    req_kicad_files = [
        kdir / f"{proj_name}.kicad_pro",
        kdir / f"{proj_name}.kicad_pcb",
        kdir / f"{proj_name}.kicad_sch",
        kdir / f"{proj_name}.net",
    ]
    if not all(p.is_file() for p in req_kicad_files):
        export_kicad.export_kicad_project(project_dir, name=proj_name, out_dir=kdir)
    else:
        # Ensure existing .kicad_pcb has LCSC properties if any part is mapped
        mapped_any = any(export_kicad._part_lcsc_and_mfg(design, str(p["mpn"]))[0] for p in parts)
        if mapped_any and '(property "LCSC"' not in (kdir / f"{proj_name}.kicad_pcb").read_text(encoding="utf-8"):
            export_kicad.export_kicad_project(project_dir, name=proj_name, out_dir=kdir)

    lcsc_mapped = sum(1 for p in parts if export_kicad._part_lcsc_and_mfg(design, str(p["mpn"]))[0])

    # 1. Build EasyEDA Standard docType=3 JSON & independently verify it
    ee_doc = build_easyeda_std_pcb_json(design, name=proj_name)
    ee_json_path = dest / f"{proj_name}_easyeda_std.json"
    ee_bytes = (json.dumps(ee_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    ee_json_path.write_bytes(ee_bytes)
    ee_verify = verify_easyeda_std_json(design, ee_json_path)

    # 2. Build EasyEDA Pro one-click KiCad+LCSC ZIP bundle
    readme_text = _import_guide_text(proj_name, layers, lcsc_mapped, len(parts))
    readme_path = dest / "README_LCEDA_IMPORT.txt"
    readme_path.write_text(readme_text, encoding="utf-8")

    pro_zip_path = dest / f"{proj_name}_lceda_pro_kicad.zip"
    zip_members: list[str] = []
    with zipfile.ZipFile(pro_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for kf in req_kicad_files:
            zf.write(kf, arcname=kf.name)
            zip_members.append(kf.name)
        bom_csv = project_dir / "fab_release" / "BOM_SMT.csv"
        if bom_csv.is_file():
            zf.write(bom_csv, arcname="BOM_LCSC.csv")
            zip_members.append("BOM_LCSC.csv")
        zf.writestr("README_LCEDA_IMPORT.txt", readme_text.encode("utf-8"))
        zip_members.append("README_LCEDA_IMPORT.txt")

    pro_zip_bytes = pro_zip_path.read_bytes()
    manifest = {
        "schema": "LCEDAExportPack/1",
        "ok": True,
        "recommended_target": "EasyEDA Pro (嘉立创 EDA 专业版) via KiCad 8/9+LCSC ZIP",
        "project_name": proj_name,
        "layers": layers,
        "parts_total": len(parts),
        "lcsc_mapped_parts": lcsc_mapped,
        "easyeda_pro_kicad_zip": str(pro_zip_path),
        "easyeda_std_json": str(ee_json_path),
        "easyeda_std_verification": ee_verify,
        "compliance_notice": (
            "Zero third-party proprietary EasyEDA/JLCPCB library scraping or bundling; "
            "100% generated from AI-EDA design.json + public MPN-to-LCSC order codes."
        ),
        "gui_verification_notice": (
            "Verified offline by standalone parser + OpenHardwareAtlas EasyEDA parser (and kicad-cli for KiCad ZIP); "
            "not yet manually opened inside EasyEDA Desktop GUI."
        ),
        "files": {
            pro_zip_path.name: {
                "bytes": len(pro_zip_bytes),
                "sha256": _sha256_bytes(pro_zip_bytes),
                "members": sorted(zip_members),
            },
            ee_json_path.name: {
                "bytes": len(ee_bytes),
                "sha256": _sha256_bytes(ee_bytes),
            },
            readme_path.name: {
                "bytes": readme_path.stat().st_size,
                "sha256": _sha256_bytes(readme_path.read_bytes()),
            },
        },
    }
    (dest / "lceda_manifest.json").write_bytes((json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return manifest


def _run_self_test() -> dict[str, Any]:
    """Run positive & negative counterexample verification for EasyEDA Pro + Standard export."""
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "demo_lceda"
        proj.mkdir()
        design = {
            "laminate": {"nominal_board_um": 1600},
            "verified_parts": {
                "TPS54302DDCR": {"manufacturer": "Texas Instruments"},
                "RC0603FR-0710KL": {"manufacturer": "YAGEO"},
                "TSW-104-07-G-S": {"manufacturer": "Samtec"},
            },
            "board": {
                "size": [40000, 30000],
                "line": 150,
                "gap": 150,
                "copper": [35, 18, 18, 35],
                "dielectric": [110, 1274, 110],
                "planes": {"2": "GND", "3": "V3V3"},
                "zones": [{"net": "V5V", "layer": 4, "lo": [2000, 2000], "hi": [15000, 12000]}],
                "npth": [[[3500, 3500], 3200], [[36500, 26500], 3200]],
                "rules": {"copper_edge_um": 300},
                "parts": [
                    {
                        "id": "U1",
                        "mpn": "TPS54302DDCR",
                        "at": [15000, 15000],
                        "rot": 90,
                        "bottom": False,
                        "bind": {"1": "GND", "2": "SW", "3": "VIN", "4": "FB", "5": "VIN", "6": "BOOT"},
                        "package": {
                            "kind": "SOT23_6",
                            "body": [3000, 3000],
                            "height": 1100,
                            "parameters": {},
                            "sites": [
                                ["1", "GND", "ground_in", [-1300, 950], "p"],
                                ["2", "SW", "passive", [-1300, 0], "p"],
                                ["3", "VIN", "power_in", [-1300, -950], "p"],
                                ["4", "FB", "input", [1300, -950], "p"],
                                ["5", "EN", "input", [1300, 0], "p"],
                                ["6", "BOOT", "passive", [1300, 950], "p"],
                            ],
                            "lands": {"p": {"size": [1100, 560], "rect": True}},
                        },
                    },
                    {
                        "id": "R1",
                        "mpn": "RC0603FR-0710KL",
                        "at": [25000, 15000],
                        "rot": 0,
                        "bottom": True,
                        "bind": {"1": "SW", "2": "FB"},
                        "package": {
                            "kind": "R0603",
                            "body": [2400, 1100],
                            "height": 800,
                            "parameters": {"value": "10k"},
                            "sites": [
                                ["1", "A", "passive", [-800, 0], "p"],
                                ["2", "B", "passive", [800, 0], "p"],
                            ],
                            "lands": {"p": {"size": [900, 960], "rect": True}},
                        },
                    },
                    {
                        "id": "J1",
                        "mpn": "TSW-104-07-G-S",
                        "at": [34000, 15000],
                        "rot": 0,
                        "bottom": False,
                        "bind": {"1": "GND"},
                        "package": {
                            "kind": "TSW1x4",
                            "body": [2540, 2540],
                            "height": 5840,
                            "parameters": {},
                            "sites": [["1", "GND", "passive", [0, 0], "1"]],
                            "lands": {"1": {"size": [1800, 1800], "rect": False, "pth_um": [1060, 1020, 20]}},
                        },
                    },
                ],
            },
            "routes": [
                {
                    "net": "SW",
                    "lines": [
                        [[15000, 13700], [15000, 11500], 1],
                        [[15000, 11500], [25800, 11500], 1],
                        [[25800, 11500], [25800, 15000], 4],
                    ],
                    "width_um": {"1": 400},
                    "vias": [{"at": [25800, 11500], "first": 1, "last": 4, "land": 550, "finished": 250}],
                }
            ],
        }
        (proj / "design.json").write_text(json.dumps(design), encoding="utf-8")

        manifest = export_lceda_package(proj, name="demo_4l")
        assert manifest["ok"] is True
        assert manifest["lcsc_mapped_parts"] == 3
        assert manifest["easyeda_std_verification"]["ok"] is True
        if manifest["easyeda_std_verification"]["atlas_easyeda_readback"]["available"]:
            assert manifest["easyeda_std_verification"]["atlas_easyeda_readback"]["parity_ok"] is True
        with zipfile.ZipFile(manifest["easyeda_pro_kicad_zip"]) as zf:
            names = set(zf.namelist())
            assert {"demo_4l.kicad_pro", "demo_4l.kicad_pcb", "demo_4l.kicad_sch", "demo_4l.net", "README_LCEDA_IMPORT.txt"} <= names
            pcb_txt = zf.read("demo_4l.kicad_pcb").decode("utf-8")
            assert '(property "LCSC" "' in pcb_txt
        results["positive_dual_target_4l"] = {
            "lcsc_mapped": f"{manifest['lcsc_mapped_parts']}/{manifest['parts_total']}",
            "std_verification": manifest["easyeda_std_verification"],
        }

        # Negative counterexample: corrupt a pad net in EasyEDA JSON -> verifier MUST reject!
        ee_path = Path(manifest["easyeda_std_json"])
        bad_text = ee_path.read_text(encoding="utf-8").replace("~SW~2~", "~WRONG_NET~2~", 1)
        bad_path = proj / "bad_easyeda.json"
        bad_path.write_text(bad_text, encoding="utf-8")
        caught = False
        try:
            verify_easyeda_std_json(design, bad_path)
        except ValueError as exc:
            caught = "pad-to-net mismatches" in str(exc)
        assert caught, "Verifier failed to catch corrupted EasyEDA pad net!"
        results["negative_corrupted_pad_net_caught"] = True

    return {"self_test": "PASS", "cases": results}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export AI-EDA project for JLCPCB / EasyEDA Pro & Standard.")
    ap.add_argument("project_dir", nargs="?", type=Path)
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        print(json.dumps(_run_self_test(), indent=2, ensure_ascii=False))
        return 0
    if args.project_dir is None:
        ap.error("Provide a project_dir or use --self-test")
    m = export_lceda_package(args.project_dir, name=args.name, out_dir=args.out)
    print(json.dumps(m, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
