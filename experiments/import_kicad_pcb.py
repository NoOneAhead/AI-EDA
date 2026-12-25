"""Editable KiCad 8/9/10 -> AI-EDA Reverse-Import & Semantic Diff Engine.

Allows an engineer to open AI-EDA's exported `.kicad_pcb` in KiCad, move/rotate/flip components
or adjust copper tracks/vias, save it, and reverse-sync the verified edits back into AI-EDA.

Performs exact coordinate inverse transformation (KiCad Y-down mm -> AI-EDA Y-up um),
strict netlist/MPN/outline integrity checks, and emits `KiCadReverseSync/1` with
ready-to-apply AI-EDA `aieda_edits` and `review_move` `release_placement` refs.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

_EXP_DIR = Path(__file__).resolve().parent
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

from device_library import _atom, _child, _children, parse_sexpr


def from_kicad_xy(x_mm: float, y_mm: float, board_h_um: float) -> tuple[int, int]:
    """Transform KiCad Y-down millimetres strictly back to AI-EDA Y-up micrometres."""
    return (int(round(x_mm * 1000.0)), int(round(board_h_um - y_mm * 1000.0)))


def _fmt_mm_um(val_um: int) -> str:
    s = f"{val_um / 1000.0:.4f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _layer_to_int(lname: str, total_layers: int) -> int:
    if lname == "F.Cu":
        return 1
    if lname == "B.Cu":
        return total_layers
    m = re.fullmatch(r"In(\d+)\.Cu", lname)
    if m:
        return int(m.group(1)) + 1
    raise ValueError(f"Unsupported copper layer name in .kicad_pcb: {lname!r}")


def _parse_at(node: list[Any] | None) -> tuple[float, float, float]:
    if not node or len(node) < 3:
        raise ValueError(f"Malformed (at ...) S-expression: {node!r}")
    x = float(_atom(node, 1))
    y = float(_atom(node, 2))
    ang = 0.0
    if len(node) >= 4 and not isinstance(node[3], list):
        try:
            ang = float(_atom(node, 3))
        except ValueError:
            ang = 0.0
    return x, y, ang


def _canonical_seg(ax: int, ay: int, zx: int, zy: int, layer: int, width_um: int) -> tuple[tuple[int, int], tuple[int, int], int, int]:
    p0, p1 = sorted([(ax, ay), (zx, zy)])
    return (p0, p1, layer, width_um)


def _canonical_via(vx: int, vy: int, l1: int, l2: int, size_um: int, drill_um: int) -> tuple[int, int, int, int, int, int]:
    lo_l, hi_l = (l1, l2) if l1 <= l2 else (l2, l1)
    return (vx, vy, lo_l, hi_l, size_um, drill_um)


def _canonical_edge_seg(ax: int, ay: int, zx: int, zy: int) -> tuple[tuple[int, int], tuple[int, int]]:
    p0, p1 = sorted([(ax, ay), (zx, zy)])
    return (p0, p1)


def _extract_design_edges(board: dict[str, Any]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    bw_um, bh_um = int(round(float(board["size"][0]))), int(round(float(board["size"][1])))
    raw_outline = board.get("outline") or [[0, 0], [bw_um, 0], [bw_um, bh_um], [0, bh_um]]
    pts = [(int(round(float(pt[0]))), int(round(float(pt[1])))) for pt in raw_outline]
    if pts and pts[0] != pts[-1]:
        pts.append(pts[0])
    edges: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for a, z in zip(pts, pts[1:]):
        edges.append(_canonical_edge_seg(a[0], a[1], z[0], z[1]))
    for cutout in board.get("cutouts") or []:
        lo, hi = cutout
        cpts = [
            (int(round(float(lo[0]))), int(round(float(lo[1])))),
            (int(round(float(hi[0]))), int(round(float(lo[1])))),
            (int(round(float(hi[0]))), int(round(float(hi[1])))),
            (int(round(float(lo[0]))), int(round(float(hi[1])))),
        ]
        cpts.append(cpts[0])
        for a, z in zip(cpts, cpts[1:]):
            edges.append(_canonical_edge_seg(a[0], a[1], z[0], z[1]))
    return edges


def _extract_design_routes(design: dict[str, Any]) -> tuple[dict[str, Counter], dict[str, Counter]]:
    """Build canonical per-net segment & via multisets matching export_kicad.py encoding."""
    board = design["board"]
    routes = design.get("routes") or []
    n_layers = len(board.get("copper") or [35, 35])
    default_line_um = float(board.get("line", 150))
    net_rule_widths: dict[str, float] = {
        str(k): float(v)
        for k, v in ((board.get("rules") or {}).get("width_um") or {}).items()
        if isinstance(v, (int, float))
    }
    for dp in board.get("diff_pairs") or []:
        if isinstance(dp, dict) and isinstance(dp.get("width_um"), (int, float)):
            for dn in dp.get("nets") or []:
                net_rule_widths.setdefault(str(dn), float(dp["width_um"]))

    segs_by_net: dict[str, Counter] = {}
    vias_by_net: dict[str, Counter] = {}
    for r in routes:
        nname = str(r.get("net") or "")
        net_base_um = net_rule_widths.get(nname, default_line_um)
        widths = r.get("width_um")
        sc = segs_by_net.setdefault(nname, Counter())
        vc = vias_by_net.setdefault(nname, Counter())
        for si, seg in enumerate(r.get("lines") or []):
            a, z, layer = seg[0], seg[1], int(seg[2])
            if isinstance(widths, dict):
                seg_w_um = float(widths.get(str(si), widths.get(si, net_base_um)))
            elif isinstance(widths, list):
                seg_w_um = float(widths[si]) if si < len(widths) else net_base_um
            elif isinstance(widths, (int, float)):
                seg_w_um = float(widths)
            else:
                seg_w_um = net_base_um
            sc[
                _canonical_seg(
                    int(round(float(a[0]))),
                    int(round(float(a[1]))),
                    int(round(float(z[0]))),
                    int(round(float(z[1]))),
                    layer,
                    int(round(seg_w_um)),
                )
            ] += 1
        for via in r.get("vias") or []:
            vx = int(round(float(via["at"][0])))
            vy = int(round(float(via["at"][1])))
            l1 = int(via.get("first") or 1)
            l2 = int(via.get("last") or n_layers)
            size_um = int(round(float(via.get("land") or 500)))
            drill_um = int(round(float(via.get("finished") or via.get("tool") or 250)))
            vc[_canonical_via(vx, vy, l1, l2, size_um, drill_um)] += 1
    return segs_by_net, vias_by_net


def _extract_fp_properties(fp: list[Any]) -> dict[str, str]:
    props: dict[str, str] = {}
    for pr in _children(fp, "property"):
        k = _atom(pr, 1)
        v = _atom(pr, 2)
        if k:
            props[k] = v
    # Legacy KiCad 7 fallback if a footprint uses (fp_text reference "...")
    if "Reference" not in props:
        for ft in _children(fp, "fp_text"):
            kind = _atom(ft, 1).lower()
            if kind == "reference":
                props["Reference"] = _atom(ft, 2)
            elif kind == "value" and "Value" not in props:
                props["Value"] = _atom(ft, 2)
    return props


def _extract_pcb_edge_segments(root: list[Any], bh_um: float) -> tuple[list[tuple[tuple[int, int], tuple[int, int]]], list[float], list[float]]:
    edges: list[tuple[tuple[int, int], tuple[int, int]]] = []
    xs_mm: list[float] = []
    ys_mm: list[float] = []

    for gl in _children(root, "gr_line"):
        if _atom(_child(gl, "layer"), 1) != "Edge.Cuts":
            continue
        s, e = _child(gl, "start"), _child(gl, "end")
        if s and e:
            sx, sy = float(_atom(s, 1)), float(_atom(s, 2))
            ex, ey = float(_atom(e, 1)), float(_atom(e, 2))
            xs_mm.extend([sx, ex])
            ys_mm.extend([sy, ey])
            ax, ay = from_kicad_xy(sx, sy, bh_um)
            zx, zy = from_kicad_xy(ex, ey, bh_um)
            edges.append(_canonical_edge_seg(ax, ay, zx, zy))

    for gr in _children(root, "gr_rect"):
        if _atom(_child(gr, "layer"), 1) != "Edge.Cuts":
            continue
        s, e = _child(gr, "start"), _child(gr, "end")
        if s and e:
            x0, y0 = float(_atom(s, 1)), float(_atom(s, 2))
            x1, y1 = float(_atom(e, 1)), float(_atom(e, 2))
            xs_mm.extend([x0, x1])
            ys_mm.extend([y0, y1])
            corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
            for (sx, sy), (ex, ey) in zip(corners, corners[1:]):
                ax, ay = from_kicad_xy(sx, sy, bh_um)
                zx, zy = from_kicad_xy(ex, ey, bh_um)
                edges.append(_canonical_edge_seg(ax, ay, zx, zy))

    for gp in _children(root, "gr_poly"):
        if _atom(_child(gp, "layer"), 1) != "Edge.Cuts":
            continue
        pts_node = _child(gp, "pts")
        if not pts_node:
            continue
        raw_pts = [(float(_atom(xy, 1)), float(_atom(xy, 2))) for xy in _children(pts_node, "xy")]
        if len(raw_pts) >= 2:
            if raw_pts[0] != raw_pts[-1]:
                raw_pts.append(raw_pts[0])
            for (sx, sy), (ex, ey) in zip(raw_pts, raw_pts[1:]):
                xs_mm.extend([sx, ex])
                ys_mm.extend([sy, ey])
                ax, ay = from_kicad_xy(sx, sy, bh_um)
                zx, zy = from_kicad_xy(ex, ey, bh_um)
                edges.append(_canonical_edge_seg(ax, ay, zx, zy))

    return edges, xs_mm, ys_mm


def _edges_match(
    expected: list[tuple[tuple[int, int], tuple[int, int]]],
    actual: list[tuple[tuple[int, int], tuple[int, int]]],
    tol_um: int = 10,
) -> bool:
    if len(expected) != len(actual):
        return False
    remaining = list(actual)
    for (ea0, ea1) in expected:
        matched_idx = None
        for idx, (aa0, aa1) in enumerate(remaining):
            if (
                abs(ea0[0] - aa0[0]) <= tol_um
                and abs(ea0[1] - aa0[1]) <= tol_um
                and abs(ea1[0] - aa1[0]) <= tol_um
                and abs(ea1[1] - aa1[1]) <= tol_um
            ):
                matched_idx = idx
                break
        if matched_idx is None:
            return False
        remaining.pop(matched_idx)
    return True


def reverse_sync_kicad_pcb(
    design: dict[str, Any],
    pcb_source: Path | str,
    *,
    strict: bool = True,
    coord_tol_um: int = 0,
) -> dict[str, Any]:
    """Parse an edited `.kicad_pcb`, verify integrity against `design.json`, and emit `KiCadReverseSync/1`.

    Args:
        design: Original AI-EDA `design.json` dictionary.
        pcb_source: Path to the modified `.kicad_pcb` file (or raw S-expression text if newline-containing).
        strict: When True (default), raise `ValueError` on any integrity violation (missing/extra parts,
            unauthorized MPN change, pad-to-net rebinding `net_mismatch`, board outline modification,
            or non-orthogonal part rotation).
        coord_tol_um: Optional tolerance in um when deciding if a part moved (default 0 = exact um parity).
    """
    if isinstance(pcb_source, Path):
        pcb_text = pcb_source.read_text(encoding="utf-8")
        pcb_path_str: str | None = str(pcb_source)
    else:
        maybe_path = Path(pcb_source)
        if "\n" not in pcb_source and maybe_path.is_file():
            pcb_text = maybe_path.read_text(encoding="utf-8")
            pcb_path_str = str(maybe_path)
        else:
            pcb_text = pcb_source
            pcb_path_str = None

    roots = parse_sexpr(pcb_text)
    root = next((r for r in roots if isinstance(r, list) and r and r[0] == "kicad_pcb"), None)
    if not root:
        raise ValueError("Invalid .kicad_pcb: missing root (kicad_pcb ...) S-expression")

    board = design["board"]
    bw_um = int(round(float(board["size"][0])))
    bh_um = int(round(float(board["size"][1])))
    n_layers = len(board.get("copper") or [35, 35])

    # Build net ID -> net name table from root (net <id> "<name>")
    net_id_to_name: dict[int, str] = {0: ""}
    for nnode in _children(root, "net"):
        nid = int(_atom(nnode, 1, "0"))
        nname = _atom(nnode, 2, "")
        net_id_to_name[nid] = nname

    expected_parts: dict[str, dict[str, Any]] = {str(p["id"]): p for p in (board.get("parts") or [])}

    # Parse footprints
    parsed_parts: dict[str, dict[str, Any]] = {}
    duplicate_refs: list[str] = []
    npth_count = 0
    non_orthogonal_rotations: list[dict[str, Any]] = []

    for fp in _children(root, "footprint"):
        fp_lib = _atom(fp, 1)
        props = _extract_fp_properties(fp)
        ref = props.get("Reference", "")
        pads = _children(fp, "pad")
        is_npth_only = bool(pads) and all(_atom(pad, 2) == "np_thru_hole" for pad in pads)
        if fp_lib.startswith("MountingHole:") or (is_npth_only and ref not in expected_parts):
            npth_count += 1
            continue

        if ref in parsed_parts:
            duplicate_refs.append(ref)
            continue

        flayer = _atom(_child(fp, "layer"), 1, "F.Cu")
        if flayer not in ("F.Cu", "B.Cu"):
            raise ValueError(f"Footprint {ref!r} has invalid copper layer {flayer!r}")
        bottom = flayer == "B.Cu"

        fx_mm, fy_mm, raw_ang = _parse_at(_child(fp, "at"))
        nx_um, ny_um = from_kicad_xy(fx_mm, fy_mm, float(bh_um))
        mod90 = raw_ang % 90.0
        if min(mod90, 90.0 - mod90) > 1e-3:
            non_orthogonal_rotations.append({"id": ref, "angle_deg": raw_ang})
        rot_deg = int(round(raw_ang)) % 360

        pad_nets: dict[str, str] = {}
        pad_id_conflicts: list[dict[str, Any]] = []
        pad_count = 0
        for pad in pads:
            pnum = _atom(pad, 1)
            pad_count += 1
            net_node = _child(pad, "net")
            if net_node:
                nid = int(_atom(net_node, 1, "0"))
                explicit_name = _atom(net_node, 2, "")
                table_name = net_id_to_name.get(nid, "")
                if explicit_name and nid > 0 and table_name and explicit_name != table_name:
                    pad_id_conflicts.append(
                        {"id": ref, "pad": pnum, "pad_net_name": explicit_name, "net_table_name": table_name, "net_id": nid}
                    )
                actual_net = explicit_name if explicit_name else table_name
            else:
                actual_net = ""
            pad_nets[pnum] = actual_net

        parsed_parts[ref] = {
            "id": ref,
            "mpn": props.get("MPN"),
            "value": props.get("Value"),
            "at_um": [nx_um, ny_um],
            "rot": rot_deg,
            "bottom": bottom,
            "pad_count": pad_count,
            "pad_nets": pad_nets,
            "pad_id_conflicts": pad_id_conflicts,
        }

    # Integrity checks
    missing_parts = sorted(set(expected_parts.keys()) - set(parsed_parts.keys()))
    extra_parts = sorted(set(parsed_parts.keys()) - set(expected_parts.keys()))
    mpn_mismatches: list[dict[str, Any]] = []
    net_mismatches: list[dict[str, Any]] = []

    for ref in sorted(set(expected_parts.keys()) & set(parsed_parts.keys())):
        exp_p = expected_parts[ref]
        got_p = parsed_parts[ref]
        exp_mpn = str(exp_p["mpn"])
        if got_p["mpn"] is not None and str(got_p["mpn"]) != exp_mpn:
            mpn_mismatches.append({"id": ref, "expected_mpn": exp_mpn, "actual_mpn": str(got_p["mpn"])})

        sites = {str(s[0]): str(s[1]) for s in (exp_p.get("package") or {}).get("sites") or []}
        bind = exp_p.get("bind") or {}
        if got_p["pad_count"] != len(sites):
            net_mismatches.append(
                {
                    "id": ref,
                    "pad": "*",
                    "reason": "pad_count_mismatch",
                    "expected_count": len(sites),
                    "actual_count": got_p["pad_count"],
                }
            )
            continue
        for conflict in got_p["pad_id_conflicts"]:
            net_mismatches.append({**conflict, "reason": "pad_net_id_name_conflict"})
        for pnum, pfunc in sorted(sites.items()):
            want_net = str(bind.get(pnum) or bind.get(pfunc) or "")
            if want_net == "-":
                want_net = ""
            actual_net = got_p["pad_nets"].get(pnum)
            if actual_net is None:
                net_mismatches.append({"id": ref, "pad": pnum, "expected_net": want_net, "actual_net": None, "reason": "missing_pad"})
            elif actual_net != want_net:
                net_mismatches.append({"id": ref, "pad": pnum, "expected_net": want_net, "actual_net": actual_net, "reason": "net_mismatch"})

    # Board outline integrity check
    expected_edges = _extract_design_edges(board)
    actual_edges, edge_xs_mm, edge_ys_mm = _extract_pcb_edge_segments(root, float(bh_um))
    bw_exp_mm = round(bw_um / 1000.0, 3)
    bh_exp_mm = round(bh_um / 1000.0, 3)
    bw_act_mm = round(max(edge_xs_mm) - min(edge_xs_mm), 3) if edge_xs_mm else 0.0
    bh_act_mm = round(max(edge_ys_mm) - min(edge_ys_mm), 3) if edge_ys_mm else 0.0
    outline_bbox_ok = abs(bw_act_mm - bw_exp_mm) <= 0.01 and abs(bh_act_mm - bh_exp_mm) <= 0.01
    outline_edges_ok = _edges_match(expected_edges, actual_edges, tol_um=10)
    board_outline_unchanged = bool(actual_edges) and outline_bbox_ok and outline_edges_ok

    npth_expected = len(board.get("npth") or [])
    all_passed = (
        not missing_parts
        and not extra_parts
        and not duplicate_refs
        and not mpn_mismatches
        and not net_mismatches
        and board_outline_unchanged
        and not non_orthogonal_rotations
    )

    integrity_checks: dict[str, Any] = {
        "missing_parts": missing_parts,
        "extra_parts": extra_parts,
        "duplicate_refs": duplicate_refs,
        "mpn_mismatches": mpn_mismatches,
        "net_mismatches": net_mismatches,
        "non_orthogonal_rotations": non_orthogonal_rotations,
        "board_outline_unchanged": board_outline_unchanged,
        "board_mm_expected": [bw_exp_mm, bh_exp_mm],
        "board_mm_actual": [bw_act_mm, bh_act_mm],
        "npth_count_expected": npth_expected,
        "npth_count_actual": npth_count,
        "all_passed": all_passed,
    }

    if strict and not all_passed:
        reasons: list[str] = []
        if missing_parts:
            reasons.append(f"missing_parts={missing_parts[:5]}")
        if extra_parts:
            reasons.append(f"extra_parts={extra_parts[:5]}")
        if duplicate_refs:
            reasons.append(f"duplicate_refs={duplicate_refs[:5]}")
        if mpn_mismatches:
            reasons.append(f"mpn_mismatch={mpn_mismatches[:5]}")
        if net_mismatches:
            reasons.append(f"net_mismatch={net_mismatches[:5]}")
        if not board_outline_unchanged:
            reasons.append(f"board_outline_changed(expected={bw_exp_mm}x{bh_exp_mm}mm,actual={bw_act_mm}x{bh_act_mm}mm)")
        if non_orthogonal_rotations:
            reasons.append(f"non_orthogonal_rotations={non_orthogonal_rotations[:5]}")
        raise ValueError("KiCad reverse-sync integrity check failed: " + "; ".join(reasons))

    # Placement diff (moved / rotated / side-flipped parts)
    moved_parts: list[dict[str, Any]] = []
    for ref in sorted(set(expected_parts.keys()) & set(parsed_parts.keys())):
        exp_p = expected_parts[ref]
        got_p = parsed_parts[ref]
        old_x = int(round(float(exp_p["at"][0])))
        old_y = int(round(float(exp_p["at"][1])))
        old_rot = int(exp_p.get("rot", 0)) % 360
        old_bottom = bool(exp_p.get("bottom", False))
        new_x, new_y = got_p["at_um"]
        new_rot = got_p["rot"]
        new_bottom = got_p["bottom"]
        dx, dy = new_x - old_x, new_y - old_y
        if abs(dx) > coord_tol_um or abs(dy) > coord_tol_um or new_rot != old_rot or new_bottom != old_bottom:
            moved_parts.append(
                {
                    "id": ref,
                    "mpn": str(exp_p["mpn"]),
                    "old_at_um": [old_x, old_y],
                    "new_at_um": [new_x, new_y],
                    "delta_um": [dx, dy],
                    "old_rot": old_rot,
                    "new_rot": new_rot,
                    "old_bottom": old_bottom,
                    "new_bottom": new_bottom,
                }
            )

    # Copper track & via geometry diff per net
    orig_segs_by_net, orig_vias_by_net = _extract_design_routes(design)
    new_segs_by_net: dict[str, Counter] = {}
    new_vias_by_net: dict[str, Counter] = {}

    for seg in _children(root, "segment"):
        s, e = _child(seg, "start"), _child(seg, "end")
        if not s or not e:
            continue
        ax, ay = from_kicad_xy(float(_atom(s, 1)), float(_atom(s, 2)), float(bh_um))
        zx, zy = from_kicad_xy(float(_atom(e, 1)), float(_atom(e, 2)), float(bh_um))
        w_um = int(round(float(_atom(_child(seg, "width"), 1, "0")) * 1000.0))
        layer = _layer_to_int(_atom(_child(seg, "layer"), 1, "F.Cu"), n_layers)
        nid = int(_atom(_child(seg, "net"), 1, "0"))
        nname = net_id_to_name.get(nid, "")
        new_segs_by_net.setdefault(nname, Counter())[_canonical_seg(ax, ay, zx, zy, layer, w_um)] += 1

    for via in _children(root, "via"):
        vx_mm, vy_mm, _ = _parse_at(_child(via, "at"))
        vx, vy = from_kicad_xy(vx_mm, vy_mm, float(bh_um))
        size_um = int(round(float(_atom(_child(via, "size"), 1, "0.5")) * 1000.0))
        drill_um = int(round(float(_atom(_child(via, "drill"), 1, "0.25")) * 1000.0))
        lnode = _child(via, "layers")
        l1 = _layer_to_int(_atom(lnode, 1, "F.Cu"), n_layers)
        l2 = _layer_to_int(_atom(lnode, 2, "B.Cu"), n_layers)
        nid = int(_atom(_child(via, "net"), 1, "0"))
        nname = net_id_to_name.get(nid, "")
        new_vias_by_net.setdefault(nname, Counter())[_canonical_via(vx, vy, l1, l2, size_um, drill_um)] += 1

    all_route_nets = sorted(
        set(orig_segs_by_net.keys())
        | set(orig_vias_by_net.keys())
        | set(new_segs_by_net.keys())
        | set(new_vias_by_net.keys())
    )
    modified_nets: list[dict[str, Any]] = []
    for nname in all_route_nets:
        os_c = orig_segs_by_net.get(nname, Counter())
        ns_c = new_segs_by_net.get(nname, Counter())
        ov_c = orig_vias_by_net.get(nname, Counter())
        nv_c = new_vias_by_net.get(nname, Counter())
        segs_added = sum((ns_c - os_c).values())
        segs_removed = sum((os_c - ns_c).values())
        vias_added = sum((nv_c - ov_c).values())
        vias_removed = sum((ov_c - nv_c).values())
        if segs_added or segs_removed or vias_added or vias_removed:
            modified_nets.append(
                {
                    "net": nname,
                    "old_segments": sum(os_c.values()),
                    "new_segments": sum(ns_c.values()),
                    "segments_added": segs_added,
                    "segments_removed": segs_removed,
                    "old_vias": sum(ov_c.values()),
                    "new_vias": sum(nv_c.values()),
                    "vias_added": vias_added,
                    "vias_removed": vias_removed,
                }
            )

    # Emit ready-to-apply AI-EDA patch edits + review_move release_placement refs + MCP eval edits
    aieda_edits: list[dict[str, Any]] = []
    mcp_eval_edits: list[dict[str, Any]] = []
    pose_overrides: dict[str, str] = {}
    for mp in moved_parts:
        edit: dict[str, Any] = {
            "op": "move",
            "id": mp["id"],
            "at": mp["new_at_um"],
            "rot": mp["new_rot"],
        }
        if mp["new_bottom"] != mp["old_bottom"]:
            edit["bottom"] = mp["new_bottom"]
        aieda_edits.append(edit)
        mcp_eval_edits.append({"id": mp["id"], "at_um": mp["new_at_um"], "rot": mp["new_rot"]})
        pose_overrides[mp["id"]] = f"{_fmt_mm_um(mp['new_at_um'][0])}mm,{_fmt_mm_um(mp['new_at_um'][1])}mm,{mp['new_rot']}"

    moved_refs = [mp["id"] for mp in moved_parts]
    review_move = {
        "keep_placement": True,
        "release_placement": moved_refs[:32],
        "release_placement_all": moved_refs,
        "truncated_to_32": len(moved_refs) > 32,
    }

    return {
        "schema": "KiCadReverseSync/1",
        "ok": all_passed,
        "source_kicad_pcb": pcb_path_str,
        "board_size_um": [bw_um, bh_um],
        "parts_checked": len(expected_parts),
        "moved_parts": moved_parts,
        "modified_nets": modified_nets,
        "integrity_checks": integrity_checks,
        "aieda_edits": aieda_edits,
        "review_move": review_move,
        "mcp_eval_edits": mcp_eval_edits,
        "pose_overrides": pose_overrides,
    }


def _find_footprint_span(pcb_text: str, ref: str) -> tuple[int, int]:
    """Locate the exact character slice `(start, end)` of the `(footprint ...)` block for `ref`."""
    marker = f'(property "Reference" "{ref}"'
    prop_idx = pcb_text.find(marker)
    if prop_idx < 0:
        raise ValueError(f"Footprint reference {ref!r} not found in .kicad_pcb")
    fp_start = pcb_text.rfind("  (footprint ", 0, prop_idx)
    if fp_start < 0:
        fp_start = pcb_text.rfind("(footprint ", 0, prop_idx)
    if fp_start < 0:
        raise ValueError(f"Could not locate enclosing (footprint ...) for {ref!r}")
    depth = 0
    in_str = False
    i = fp_start
    n = len(pcb_text)
    while i < n:
        ch = pcb_text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return fp_start, i + 1
        i += 1
    raise ValueError(f"Unclosed (footprint ...) block for {ref!r}")


def _build_synthetic_4l_fixture() -> dict[str, Any]:
    """Minimal 4L board fixture with C_NRST used ONLY when build/stm32-industrial-can-rs485-usbc-4L is absent."""
    return {
        "laminate": {"nominal_board_um": 1600},
        "board": {
            "size": [60000, 40000],
            "line": 150,
            "gap": 150,
            "copper": [35, 35, 35, 35],
            "dielectric": [200, 1060, 200],
            "planes": {"2": "GND", "3": "V3V3"},
            "npth": [[[4000, 4000], 3200], [[56000, 36000], 3200]],
            "rules": {"copper_edge_um": 300},
            "parts": [
                {
                    "id": "C_NRST",
                    "mpn": "C0603C104K5RACTU",
                    "at": [25000, 18000],
                    "rot": 0,
                    "bottom": False,
                    "bind": {"1": "NRST", "2": "GND"},
                    "package": {
                        "kind": "C0603",
                        "body": [2400, 1100],
                        "height": 800,
                        "parameters": {"value": "100nF"},
                        "sites": [
                            ["1", "A", "passive", [-800, 0], "p"],
                            ["2", "B", "passive", [800, 0], "p"],
                        ],
                        "lands": {"p": {"size": [900, 960], "rect": True}},
                    },
                },
                {
                    "id": "R_NRST",
                    "mpn": "RC0603FR-0710KL",
                    "at": [35000, 18000],
                    "rot": 90,
                    "bottom": True,
                    "bind": {"1": "V3V3", "2": "NRST"},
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
            ],
        },
        "routes": [
            {
                "net": "NRST",
                "lines": [
                    [[24200, 18000], [35000, 18000], 1],
                    [[35000, 18000], [35000, 18800], 4],
                ],
                "vias": [{"at": [35000, 18000], "first": 1, "last": 4, "land": 500, "finished": 250}],
            }
        ],
    }


def run_self_test(project_dir: Path | None = None) -> dict[str, Any]:
    """Run built-in positive and negative reverse-sync verification tests."""
    import export_kicad

    repo_root = _EXP_DIR.parent
    proj = project_dir or (repo_root / "build" / "stm32-industrial-can-rs485-usbc-4L")
    design_path = proj / "design.json"
    pcb_path = proj / "kicad" / f"{proj.name}.kicad_pcb"

    if design_path.is_file():
        design = json.loads(design_path.read_text(encoding="utf-8"))
        if pcb_path.is_file():
            raw_pcb = pcb_path.read_text(encoding="utf-8")
            pcb_src: Path | str = pcb_path
        else:
            raw_pcb = export_kicad.build_kicad_pcb(design, name=proj.name)
            pcb_src = raw_pcb
        fixture_kind = "real_project"
        project_label = str(proj)
    elif project_dir is not None:
        raise FileNotFoundError(f"Missing design.json in requested project directory {proj}")
    else:
        design = _build_synthetic_4l_fixture()
        raw_pcb = export_kicad.build_kicad_pcb(design, name="synthetic_4l_selftest")
        pcb_src = raw_pcb
        fixture_kind = "synthetic_fallback (build/stm32-industrial-can-rs485-usbc-4L not present)"
        project_label = "synthetic_4l_selftest"

    # 1. Exact lossless round-trip
    rt = reverse_sync_kicad_pcb(design, pcb_src)
    assert rt["schema"] == "KiCadReverseSync/1", f"Unexpected schema: {rt['schema']}"
    assert rt["ok"] is True, "Round-trip ok must be True"
    assert len(rt["moved_parts"]) == 0, f"Expected 0 moved_parts on lossless round-trip, got {rt['moved_parts']}"
    assert len(rt["modified_nets"]) == 0, f"Expected 0 modified_nets on lossless round-trip, got {rt['modified_nets']}"
    assert len(rt["integrity_checks"]["net_mismatches"]) == 0, "Expected 0 net mismatches"
    assert rt["integrity_checks"]["all_passed"] is True, "Integrity checks must pass"
    assert rt["aieda_edits"] == [], "Expected empty aieda_edits on lossless round-trip"
    assert rt["review_move"]["release_placement"] == [], "Expected empty release_placement"

    # 2. Synthetic KiCad engineer edit: move C_NRST by +1.5 mm in X and rotate +90 deg
    part_ids = {p["id"] for p in design["board"]["parts"]}
    target_ref = "C_NRST" if "C_NRST" in part_ids else sorted(part_ids)[0]
    orig_part = next(p for p in design["board"]["parts"] if p["id"] == target_ref)
    old_x_um, old_y_um = int(round(float(orig_part["at"][0]))), int(round(float(orig_part["at"][1])))
    old_rot = int(orig_part.get("rot", 0)) % 360
    new_rot_exp = (old_rot + 90) % 360

    s_idx, e_idx = _find_footprint_span(raw_pcb, target_ref)
    fp_block = raw_pcb[s_idx:e_idx]
    at_match = re.search(r"(\(at\s+)([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)(?:\s+([-+]?\d+(?:\.\d+)?))?(\))", fp_block)
    assert at_match is not None, f"Could not find (at ...) inside {target_ref}"
    new_x_mm = float(at_match.group(2)) + 1.5
    new_y_mm = float(at_match.group(3))
    edited_fp = (
        fp_block[: at_match.start()]
        + f"{at_match.group(1)}{new_x_mm:.4f} {new_y_mm:.4f} {new_rot_exp}{at_match.group(5)}"
        + fp_block[at_match.end() :]
    )
    edited_pcb = raw_pcb[:s_idx] + edited_fp + raw_pcb[e_idx:]

    with tempfile.TemporaryDirectory() as td:
        edit_path = Path(td) / "edited.kicad_pcb"
        edit_path.write_text(edited_pcb, encoding="utf-8")
        rep_edit = reverse_sync_kicad_pcb(design, edit_path)

    assert rep_edit["ok"] is True
    assert rep_edit["integrity_checks"]["all_passed"] is True
    assert len(rep_edit["moved_parts"]) == 1, f"Expected 1 moved part, got {rep_edit['moved_parts']}"
    mp = rep_edit["moved_parts"][0]
    assert mp["id"] == target_ref
    assert mp["delta_um"] == [1500, 0], f"Expected delta_um=[1500, 0], got {mp['delta_um']}"
    assert mp["old_at_um"] == [old_x_um, old_y_um]
    assert mp["new_at_um"] == [old_x_um + 1500, old_y_um]
    assert mp["old_rot"] == old_rot
    assert mp["new_rot"] == new_rot_exp
    assert rep_edit["aieda_edits"] == [
        {"op": "move", "id": target_ref, "at": [old_x_um + 1500, old_y_um], "rot": new_rot_exp}
    ], f"Unexpected aieda_edits: {rep_edit['aieda_edits']}"
    assert rep_edit["review_move"]["release_placement"] == [target_ref]

    # 2b. Synthetic trace edit + side-flip check
    seg_m = re.search(r"(\(segment \(start )([-+]?\d+(?:\.\d+)?) ([-+]?\d+(?:\.\d+)?)(\).*?\(net )(\d+)(\))", raw_pcb)
    assert seg_m is not None, "Expected at least one (segment ...) in PCB"
    nudged_x = float(seg_m.group(2)) + 0.25
    trace_edited_pcb = (
        raw_pcb[: seg_m.start()]
        + f"{seg_m.group(1)}{nudged_x:.4f} {seg_m.group(3)}{seg_m.group(4)}{seg_m.group(5)}{seg_m.group(6)}"
        + raw_pcb[seg_m.end() :]
    )
    rep_trace = reverse_sync_kicad_pcb(design, trace_edited_pcb)
    assert len(rep_trace["modified_nets"]) == 1, f"Expected 1 modified net, got {rep_trace['modified_nets']}"
    assert rep_trace["modified_nets"][0]["segments_added"] == 1
    assert rep_trace["modified_nets"][0]["segments_removed"] == 1

    # 2c. Synthetic board-side flip (F.Cu <-> B.Cu) check
    orig_layer = "B.Cu" if bool(orig_part.get("bottom", False)) else "F.Cu"
    flipped_layer = "F.Cu" if orig_layer == "B.Cu" else "B.Cu"
    flipped_fp = fp_block.replace(f'(layer "{orig_layer}")', f'(layer "{flipped_layer}")', 1)
    rep_flip = reverse_sync_kicad_pcb(design, raw_pcb[:s_idx] + flipped_fp + raw_pcb[e_idx:])
    assert len(rep_flip["moved_parts"]) == 1
    assert rep_flip["moved_parts"][0]["old_bottom"] != rep_flip["moved_parts"][0]["new_bottom"]
    assert rep_flip["aieda_edits"][0].get("bottom") == rep_flip["moved_parts"][0]["new_bottom"]

    # 3. Negative counterexample: unauthorized pad-net swap MUST raise ValueError
    pad_net_m = re.search(r'(\(pad "1" .*?\(net )\d+ "([^"]+)"(\))', fp_block)
    assert pad_net_m is not None, f"Could not find pad 1 net in {target_ref}"
    orig_net_name = pad_net_m.group(2)
    tampered_net = "GND" if orig_net_name != "GND" else "V3V3"
    bad_fp = fp_block[: pad_net_m.start()] + f'{pad_net_m.group(1)}999 "{tampered_net}"{pad_net_m.group(3)}' + fp_block[pad_net_m.end() :]
    bad_pcb = raw_pcb[:s_idx] + bad_fp + raw_pcb[e_idx:]
    caught_net_swap = False
    net_swap_err = ""
    try:
        reverse_sync_kicad_pcb(design, bad_pcb)
    except ValueError as exc:
        caught_net_swap = "net_mismatch" in str(exc)
        net_swap_err = str(exc)
    assert caught_net_swap, f"Unauthorized pad-net swap was NOT rejected with ValueError(net_mismatch): {net_swap_err!r}"

    # 3b. Negative counterexample: unauthorized MPN tamper MUST raise ValueError
    bad_mpn_fp = fp_block.replace(f'(property "MPN" "{orig_part["mpn"]}"', '(property "MPN" "FAKE-MPN-999"', 1)
    assert bad_mpn_fp != fp_block, f"Could not locate MPN property in {target_ref}"
    bad_mpn_pcb = raw_pcb[:s_idx] + bad_mpn_fp + raw_pcb[e_idx:]
    caught_mpn = False
    try:
        reverse_sync_kicad_pcb(design, bad_mpn_pcb)
    except ValueError as exc:
        caught_mpn = "mpn_mismatch" in str(exc)
    assert caught_mpn, "Unauthorized MPN tamper was NOT rejected with ValueError"

    # 3c. Negative counterexample: modified board outline MUST raise ValueError
    edge_m = re.search(r'(\(gr_line \(start [-+]?\d+(?:\.\d+)? [-+]?\d+(?:\.\d+)?\) \(end )([-+]?\d+(?:\.\d+)?)( [-+]?\d+(?:\.\d+)?\) .*?\(layer "Edge\.Cuts"\))', raw_pcb)
    assert edge_m is not None
    bad_edge_pcb = raw_pcb[: edge_m.start()] + f"{edge_m.group(1)}{float(edge_m.group(2)) + 2.0:.4f}{edge_m.group(3)}" + raw_pcb[edge_m.end() :]
    caught_outline = False
    try:
        reverse_sync_kicad_pcb(design, bad_edge_pcb)
    except ValueError as exc:
        caught_outline = "board_outline_changed" in str(exc)
    assert caught_outline, "Modified board outline was NOT rejected with ValueError"

    return {
        "self_test": "PASS",
        "fixture_kind": fixture_kind,
        "project": project_label,
        "roundtrip": {
            "parts_checked": rt["parts_checked"],
            "moved_parts": len(rt["moved_parts"]),
            "modified_nets": len(rt["modified_nets"]),
            "net_mismatches": len(rt["integrity_checks"]["net_mismatches"]),
        },
        "synthetic_move_edit": {
            "id": mp["id"],
            "delta_um": mp["delta_um"],
            "old_rot": mp["old_rot"],
            "new_rot": mp["new_rot"],
            "aieda_edits": rep_edit["aieda_edits"],
            "review_move_release_placement": rep_edit["review_move"]["release_placement"],
        },
        "synthetic_trace_edit": rep_trace["modified_nets"][0],
        "negative_checks": {
            "pad_net_swap_rejected": caught_net_swap,
            "mpn_tamper_rejected": caught_mpn,
            "outline_change_rejected": caught_outline,
        },
    }


def _resolve_design_path(target: Path) -> Path:
    if target.is_dir():
        cand = target / "design.json"
        if cand.is_file():
            return cand
        raise FileNotFoundError(f"No design.json found in directory {target}")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Reverse-import an edited KiCad .kicad_pcb into AI-EDA semantic diff & edits."
    )
    ap.add_argument("design", type=Path, nargs="?", help="Path to original design.json or AI-EDA project directory")
    ap.add_argument("kicad_pcb", type=Path, nargs="?", help="Path to modified .kicad_pcb file")
    ap.add_argument("--out", type=Path, default=None, help="Optional path to write KiCadReverseSync/1 JSON report")
    ap.add_argument("--non-strict", action="store_true", help="Emit report with ok=false instead of raising on integrity errors")
    ap.add_argument("--self-test", action="store_true", help="Run built-in lossless round-trip, edit, and negative tests")
    args = ap.parse_args(argv)

    if args.self_test:
        res = run_self_test(args.design if args.design and args.design.is_dir() else None)
        print(json.dumps(res, indent=2))
        return 0

    if args.design is None or args.kicad_pcb is None:
        ap.error("Provide <design.json|project_dir> <modified.kicad_pcb>, or pass --self-test")

    design_path = _resolve_design_path(args.design)
    design = json.loads(design_path.read_text(encoding="utf-8"))
    report = reverse_sync_kicad_pcb(design, args.kicad_pcb, strict=not args.non_strict)
    text = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(text.encode("utf-8"))
    print(text, end="")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
