"""Pad-Aware Silkscreen RS-274X Gerber Generator & Outer Copper Balance Verifier.

Uses real `gerbonara` (1.6.3+) and `shapely` to:
  1. Load actual solder mask openings (`Mask1.gbr` / `Mask{N}.gbr`), drills,
     and board outline from `cam/` (plus `design.json` pad mask envelopes).
  2. Generate clean RS-274X `Silk1.gbr` (Top) and `Silk2.gbr` (Bottom when
     bottom parts exist) containing:
       - Vector Hershey/stroke reference designators in strictly uniform
         0° / 90° orientation (`silk_orientation_consistency >= 0.95`),
         automatically placed in clearance-checked slots outside ALL solder
         mask openings (`silk_pad_overlaps == 0`) and inside the board edge
         margin (`>= 300 um`, `silk_edge_overlaps == 0`).
       - Pad-safe assembly corner ticks and Pin-1 dots strictly clear of all
         mask openings, drills, and board edges.
  3. Round-trip parse every generated silkscreen Gerber with `gerbonara.GerberFile.open()`
     to independently verify 0 pad-mask overlaps, 0 edge-margin overlaps, and
     minimum clearance metrics.
  4. Compute exact outer copper coverage (`L1` vs `L_bottom`) and
     `outer_copper_balance_delta_pct` directly from `gerbonara`-parsed copper
     primitives clipped to the board outline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import warnings
from collections import Counter
from pathlib import Path
from typing import Any

import gerbonara as gb
from gerbonara.apertures import (
    CircleAperture,
    ExcellonTool,
    ObroundAperture,
    PolygonAperture,
    RectangleAperture,
)
from gerbonara.graphic_objects import Arc, Flash, Line, Region
import shapely as sh
from shapely.affinity import rotate as sh_rotate
from shapely.geometry import LineString, Point, Polygon, box as sh_box
from shapely.ops import unary_union
from shapely.strtree import STRtree

# Clean single-stroke Hershey-style vector font on a 4 (X: 0..4) x 6 (Y: 0..6, Y-up) grid.
# Each entry is a list of polylines; each polyline is a sequence of (x, y) grid points.
STROKE_FONT: dict[str, list[list[tuple[float, float]]]] = {
    "0": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0)], [(0.5, 1.5), (3.5, 4.5)]],
    "1": [[(1, 5), (2, 6), (2, 0)], [(0.5, 0), (3.5, 0)]],
    "2": [[(0, 5), (1, 6), (3, 6), (4, 5), (4, 3.5), (0, 0), (4, 0)]],
    "3": [[(0, 5), (1, 6), (3, 6), (4, 5), (4, 4), (3, 3), (1.5, 3)], [(3, 3), (4, 2), (4, 1), (3, 0), (1, 0), (0, 1)]],
    "4": [[(3, 0), (3, 6), (0, 2), (4, 2)]],
    "5": [[(4, 6), (0, 6), (0, 3.5), (3, 3.5), (4, 2.5), (4, 1), (3, 0), (1, 0), (0, 1)]],
    "6": [[(3.5, 5.5), (2.5, 6), (1, 6), (0, 5), (0, 1), (1, 0), (3, 0), (4, 1), (4, 2.5), (3, 3.5), (0, 3.5)]],
    "7": [[(0, 6), (4, 6), (1.5, 0)]],
    "8": [[(1, 3), (0, 4), (0, 5), (1, 6), (3, 6), (4, 5), (4, 4), (3, 3), (1, 3), (0, 2), (0, 1), (1, 0), (3, 0), (4, 1), (4, 2), (3, 3)]],
    "9": [[(0.5, 0.5), (1.5, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6), (0, 5), (0, 3.5), (1, 2.5), (4, 2.5)]],
    "A": [[(0, 0), (0, 4), (2, 6), (4, 4), (4, 0)], [(0, 2), (4, 2)]],
    "B": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)], [(3, 3), (4, 2), (4, 1), (3, 0), (0, 0)]],
    "C": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0), (3, 0), (4, 1)]],
    "D": [[(0, 0), (0, 6), (2.5, 6), (4, 4.5), (4, 1.5), (2.5, 0), (0, 0)]],
    "E": [[(4, 6), (0, 6), (0, 0), (4, 0)], [(0, 3), (3, 3)]],
    "F": [[(0, 0), (0, 6), (4, 6)], [(0, 3), (3, 3)]],
    "G": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0), (3, 0), (4, 1), (4, 3), (2, 3)]],
    "H": [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    "I": [[(0.5, 6), (3.5, 6)], [(2, 6), (2, 0)], [(0.5, 0), (3.5, 0)]],
    "J": [[(1, 6), (4, 6)], [(3, 6), (3, 1), (2, 0), (1, 0), (0, 1)]],
    "K": [[(0, 0), (0, 6)], [(4, 6), (0, 2.5)], [(1.5, 3.8), (4, 0)]],
    "L": [[(0, 6), (0, 0), (4, 0)]],
    "M": [[(0, 0), (0, 6), (2, 3), (4, 6), (4, 0)]],
    "N": [[(0, 0), (0, 6), (4, 0), (4, 6)]],
    "O": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0)]],
    "P": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)]],
    "Q": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6), (0, 5), (0, 1), (1, 0)], [(2.5, 1.5), (4, 0)]],
    "R": [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)], [(2, 3), (4, 0)]],
    "S": [[(4, 5), (3, 6), (1, 6), (0, 5), (0, 4), (1, 3), (3, 3), (4, 2), (4, 1), (3, 0), (1, 0), (0, 1)]],
    "T": [[(0, 6), (4, 6)], [(2, 6), (2, 0)]],
    "U": [[(0, 6), (0, 1), (1, 0), (3, 0), (4, 1), (4, 6)]],
    "V": [[(0, 6), (2, 0), (4, 6)]],
    "W": [[(0, 6), (0.8, 0), (2, 3.2), (3.2, 0), (4, 6)]],
    "X": [[(0, 0), (4, 6)], [(0, 6), (4, 0)]],
    "Y": [[(0, 6), (2, 3), (4, 6)], [(2, 3), (2, 0)]],
    "Z": [[(0, 6), (4, 6), (0, 0), (4, 0)]],
    "_": [[(0, 0), (4, 0)]],
    "-": [[(0.5, 3), (3.5, 3)]],
    "+": [[(0.5, 3), (3.5, 3)], [(2, 1.5), (2, 4.5)]],
    ".": [[(1.8, 0), (2.2, 0)]],
    "/": [[(0.5, 0), (3.5, 6)]],
    " ": [],
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _um_from_gb(val: float, unit) -> float:
    """Convert a gerbonara coordinate/dimension to micrometers."""
    if unit == gb.MM:
        return float(val) * 1000.0
    if unit == gb.Inch:
        return float(val) * 25400.0
    return float(val) * 1000.0


def _gb_obj_to_shapely_um(obj) -> sh.Geometry | None:
    """Convert a parsed gerbonara graphic object (Flash/Line/Arc/Region) to exact shapely geometry in µm."""
    unit = getattr(obj, "unit", gb.MM)
    if isinstance(obj, Region):
        pts = [(_um_from_gb(x, unit), _um_from_gb(y, unit)) for x, y in obj.outline]
        if len(pts) < 3:
            return None
        poly = Polygon(pts)
        return poly.buffer(0) if not poly.is_valid else poly

    ap = getattr(obj, "aperture", None)
    if ap is None:
        return None
    ap_unit = getattr(ap, "unit", unit)

    if isinstance(obj, Flash):
        cx = _um_from_gb(obj.x, unit)
        cy = _um_from_gb(obj.y, unit)
        if isinstance(ap, (CircleAperture, ExcellonTool)):
            r = _um_from_gb(ap.diameter, ap_unit) * 0.5
            return Point(cx, cy).buffer(max(r, 0.5), quad_segs=24)
        if isinstance(ap, RectangleAperture):
            w = _um_from_gb(ap.w, ap_unit)
            h = _um_from_gb(ap.h, ap_unit)
            geom = sh_box(cx - w * 0.5, cy - h * 0.5, cx + w * 0.5, cy + h * 0.5)
            rot = float(getattr(ap, "rotation", 0.0) or 0.0)
            if abs(rot) > 1e-6:
                geom = sh_rotate(geom, math.degrees(rot), origin=(cx, cy))
            return geom
        if isinstance(ap, ObroundAperture):
            w = _um_from_gb(ap.w, ap_unit)
            h = _um_from_gb(ap.h, ap_unit)
            if w >= h:
                r = h * 0.5
                half = max(0.0, (w - h) * 0.5)
                geom = LineString([(cx - half, cy), (cx + half, cy)]).buffer(r, quad_segs=16)
            else:
                r = w * 0.5
                half = max(0.0, (h - w) * 0.5)
                geom = LineString([(cx, cy - half), (cx, cy + half)]).buffer(r, quad_segs=16)
            rot = float(getattr(ap, "rotation", 0.0) or 0.0)
            if abs(rot) > 1e-6:
                geom = sh_rotate(geom, math.degrees(rot), origin=(cx, cy))
            return geom
        if isinstance(ap, PolygonAperture):
            r = _um_from_gb(ap.diameter, ap_unit) * 0.5
            n = max(3, int(getattr(ap, "n_vertices", 6)))
            rot = float(getattr(ap, "rotation", 0.0) or 0.0)
            pts = [
                (cx + r * math.cos(rot + 2 * math.pi * k / n), cy + r * math.sin(rot + 2 * math.pi * k / n))
                for k in range(n)
            ]
            return Polygon(pts)
        # Generic aperture bounding fallback
        if hasattr(ap, "diameter"):
            r = _um_from_gb(ap.diameter, ap_unit) * 0.5
            return Point(cx, cy).buffer(max(r, 0.5), quad_segs=16)
        return Point(cx, cy).buffer(50.0, quad_segs=12)

    if isinstance(obj, Line):
        x1, y1 = _um_from_gb(obj.x1, unit), _um_from_gb(obj.y1, unit)
        x2, y2 = _um_from_gb(obj.x2, unit), _um_from_gb(obj.y2, unit)
        if isinstance(ap, CircleAperture):
            r = _um_from_gb(ap.diameter, ap_unit) * 0.5
        elif isinstance(ap, RectangleAperture):
            r = max(_um_from_gb(ap.w, ap_unit), _um_from_gb(ap.h, ap_unit)) * 0.5
        else:
            r = 50.0
        if math.hypot(x2 - x1, y2 - y1) < 1e-3:
            return Point(x1, y1).buffer(max(r, 0.5), quad_segs=16)
        return LineString([(x1, y1), (x2, y2)]).buffer(max(r, 0.5), quad_segs=16)

    if isinstance(obj, Arc):
        # Sample arc into polyline
        x1, y1 = _um_from_gb(obj.x1, unit), _um_from_gb(obj.y1, unit)
        x2, y2 = _um_from_gb(obj.x2, unit), _um_from_gb(obj.y2, unit)
        cx = x1 + _um_from_gb(obj.cx, unit)
        cy = y1 + _um_from_gb(obj.cy, unit)
        rad = math.hypot(x1 - cx, y1 - cy)
        a1 = math.atan2(y1 - cy, x1 - cx)
        a2 = math.atan2(y2 - cy, x2 - cx)
        if obj.clockwise:
            while a2 >= a1:
                a2 -= 2 * math.pi
        else:
            while a2 <= a1:
                a2 += 2 * math.pi
        steps = max(8, int(abs(a2 - a1) / (math.pi / 16)))
        pts = [
            (cx + rad * math.cos(a1 + (a2 - a1) * k / steps), cy + rad * math.sin(a1 + (a2 - a1) * k / steps))
            for k in range(steps + 1)
        ]
        r = _um_from_gb(getattr(ap, "diameter", 0.15), ap_unit) * 0.5
        return LineString(pts).buffer(max(r, 0.5), quad_segs=12)

    return None


def _board_polygon_um(board: dict[str, Any]) -> Polygon:
    raw = board.get("outline") or []
    if len(raw) >= 3:
        poly = Polygon([(float(p[0]), float(p[1])) for p in raw])
        return poly.buffer(0) if not poly.is_valid else poly
    w, h = float(board["size"][0]), float(board["size"][1])
    return sh_box(0.0, 0.0, w, h)


def _part_body_box_um(part: dict[str, Any]) -> tuple[float, float, float, float]:
    pkg = part["package"]
    x, y = float(part["at"][0]), float(part["at"][1])
    dx, dy = (float(v) for v in pkg.get("body_offset", [0, 0]))
    if part.get("bottom"):
        dx = -dx
    w, h = float(pkg["body"][0]), float(pkg["body"][1])
    for _ in range((int(part.get("rot", 0)) % 360) // 90):
        dx, dy = -dy, dx
        w, h = h, w
    cx, cy = x + dx, y + dy
    return (cx - w * 0.5, cy - h * 0.5, cx + w * 0.5, cy + h * 0.5)


def _design_mask_geoms_um(board: dict[str, Any], *, bottom: bool) -> list[sh.Geometry]:
    """Extract all solder mask openings on the requested face (+ PTH on both faces) from design.json."""
    geoms: list[sh.Geometry] = []
    for part in board.get("parts") or []:
        p_bot = bool(part.get("bottom", False))
        pkg = part.get("package") or {}
        lands = pkg.get("lands") or {}
        ax, ay = float(part["at"][0]), float(part["at"][1])
        rot = int(part.get("rot", 0)) % 360
        for site in pkg.get("sites") or []:
            u, v = float(site[3][0]), float(site[3][1])
            land = lands.get(site[4]) or {}
            is_pth = bool(land.get("pth_um"))
            if p_bot != bottom and not is_pth:
                continue
            mw, mh = land.get("mask") or land.get("size") or [0, 0]
            mw, mh = float(mw), float(mh)
            if mw <= 0 or mh <= 0:
                continue
            if p_bot:
                u = -u
            for _ in range(rot // 90):
                u, v, mw, mh = -v, u, mh, mw
            px, py = ax + u, ay + v
            if land.get("rect", True):
                geoms.append(sh_box(px - mw * 0.5, py - mh * 0.5, px + mw * 0.5, py + mh * 0.5))
            else:
                geoms.append(Point(px, py).buffer(max(mw, mh) * 0.5, quad_segs=20))
    return geoms


def _load_cam_mask_and_drills_um(
    board: dict[str, Any],
    cam_dir: Path | None,
    *,
    bottom: bool,
) -> tuple[list[sh.Geometry], list[sh.Geometry]]:
    """Load real solder mask openings and drill holes via gerbonara + design.json pad masks."""
    n_layers = len(board.get("copper") or [35, 35])
    masks = _design_mask_geoms_um(board, bottom=bottom)
    drills: list[sh.Geometry] = []

    for at, dia in board.get("npth") or []:
        drills.append(Point(float(at[0]), float(at[1])).buffer(float(dia) * 0.5, quad_segs=24))

    if cam_dir is not None and cam_dir.is_dir():
        mask_name = f"Mask{n_layers}.gbr" if bottom else "Mask1.gbr"
        mask_path = cam_dir / mask_name
        if mask_path.is_file():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                gf = gb.GerberFile.open(mask_path)
            for obj in gf.objects:
                if getattr(obj, "polarity_dark", True):
                    g = _gb_obj_to_shapely_um(obj)
                    if g is not None and not g.is_empty:
                        masks.append(g)

        for drl_path in sorted(cam_dir.glob("*.drl")):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ef = gb.ExcellonFile.open(drl_path)
            for obj in ef.objects:
                g = _gb_obj_to_shapely_um(obj)
                if g is not None and not g.is_empty:
                    drills.append(g)

    return masks, drills


def _render_text_strokes(
    text: str,
    origin_x: float,
    origin_y: float,
    height_um: float,
    angle_deg: int,
    *,
    mirror_x: bool = False,
) -> tuple[list[tuple[tuple[float, float], tuple[float, float]]], tuple[float, float, float, float]]:
    """Render stroke text at 0° or 90° and return (segments_um, bbox_um)."""
    assert angle_deg in (0, 90), f"Only uniform 0/90 orientations allowed, got {angle_deg}"
    clean = text.upper()
    scale_y = height_um / 6.0
    char_w = height_um * 0.54
    scale_x = char_w / 4.0
    pitch = height_um * 0.74
    total_w = max(char_w, (len(clean) - 1) * pitch + char_w) if clean else 0.0

    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for idx, ch in enumerate(clean):
        glyph = STROKE_FONT.get(ch, STROKE_FONT["-"])
        x_off = idx * pitch
        for poly in glyph:
            pts_local = []
            for gx, gy in poly:
                lx = x_off + gx * scale_x
                ly = gy * scale_y
                if mirror_x:
                    lx = total_w - lx
                if angle_deg == 0:
                    px, py = origin_x + lx, origin_y + ly
                else:
                    # 90° CCW: text reads bottom-to-top
                    px, py = origin_x - ly, origin_y + lx
                pts_local.append((px, py))
            for a, b in zip(pts_local, pts_local[1:]):
                segs.append((a, b))

    if angle_deg == 0:
        bbox = (origin_x, origin_y, origin_x + total_w, origin_y + height_um)
    else:
        bbox = (origin_x - height_um, origin_y, origin_x, origin_y + total_w)
    return segs, bbox


def _write_silk_gerber(
    path: Path,
    segments_um: list[tuple[tuple[float, float], tuple[float, float]]],
    dots_um: list[tuple[float, float]],
    *,
    bottom: bool = False,
    stroke_um: float = 150.0,
    dot_um: float = 350.0,
) -> str:
    """Write standard RS-274X Gerber silkscreen file (metric FSLAX46Y46, X2 attributes)."""
    func = "Legend,Bot" if bottom else "Legend,Top"
    lines = [
        "G04 AI-EDA Pad-Aware Silkscreen Gerber (silk_copper_cam.py)*",
        f"%TF.FileFunction,{func}*%",
        "%TF.FilePolarity,Positive*%",
        "%FSLAX46Y46*%",
        "%MOMM*%",
        "%LPD*%",
        f"%ADD10C,{stroke_um / 1000.0:.3f}*%",
        f"%ADD11C,{dot_um / 1000.0:.3f}*%",
        "G01*",
    ]

    def _coord(v_um: float) -> int:
        # FSLAX46Y46 in mm: 1 mm = 1,000,000 units => 1 um = 1,000 units
        return int(round(v_um * 1000.0))

    if segments_um:
        lines.append("D10*")
        for (x1, y1), (x2, y2) in segments_um:
            lines.append(f"X{_coord(x1)}Y{_coord(y1)}D02*")
            lines.append(f"X{_coord(x2)}Y{_coord(y2)}D01*")

    if dots_um:
        lines.append("D11*")
        for dx, dy in dots_um:
            lines.append(f"X{_coord(dx)}Y{_coord(dy)}D03*")

    lines.append("M02*")
    content = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="ascii")
    return content


def verify_silkscreen_gerber(
    silk_path: Path,
    design: dict[str, Any],
    cam_dir: Path | None = None,
    *,
    bottom: bool = False,
    edge_margin_um: float = 300.0,
) -> dict[str, Any]:
    """Round-trip parse silk_path with real gerbonara and verify 0 pad-mask & 0 edge overlaps."""
    board = design["board"]
    board_poly = _board_polygon_um(board)
    safe_board = board_poly.buffer(-edge_margin_um + 1.0)  # 1 um numerical tolerance

    masks, drills = _load_cam_mask_and_drills_um(board, cam_dir, bottom=bottom)
    mask_tree = STRtree(masks) if masks else None
    mask_union = unary_union(masks) if masks else sh.GeometryCollection()
    drill_union = unary_union(drills) if drills else sh.GeometryCollection()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        parsed = gb.GerberFile.open(silk_path)

    silk_geoms: list[sh.Geometry] = []
    pad_overlaps = 0
    drill_overlaps = 0
    edge_overlaps = 0
    min_mask_gap = math.inf
    min_edge_gap = math.inf
    overlap_samples: list[dict[str, Any]] = []

    for idx, obj in enumerate(parsed.objects):
        if not getattr(obj, "polarity_dark", True):
            continue
        geom = _gb_obj_to_shapely_um(obj)
        if geom is None or geom.is_empty:
            continue
        silk_geoms.append(geom)

        # Pad-mask overlap & minimum gap
        if mask_tree is not None:
            hit_idxs = mask_tree.query(geom, predicate="intersects")
            if len(hit_idxs) > 0:
                # Filter out pure boundary touches (< 1 um^2 intersection area)
                real_hit = any(geom.intersection(masks[i]).area > 1.0 for i in hit_idxs)
                if real_hit:
                    pad_overlaps += 1
                    min_mask_gap = 0.0
                    if len(overlap_samples) < 8:
                        overlap_samples.append({"obj_index": idx, "kind": "pad_mask", "bounds_um": [round(v, 1) for v in geom.bounds]})
            if min_mask_gap > 0.0:
                d_mask = float(geom.distance(mask_union))
                min_mask_gap = min(min_mask_gap, d_mask)

        if not drill_union.is_empty and geom.intersection(drill_union).area > 1.0:
            drill_overlaps += 1

        # Board edge margin check (>= edge_margin_um)
        if not safe_board.covers(geom):
            edge_overlaps += 1
            if len(overlap_samples) < 8:
                overlap_samples.append({"obj_index": idx, "kind": "edge_margin", "bounds_um": [round(v, 1) for v in geom.bounds]})
        d_edge = float(geom.distance(board_poly.exterior)) if board_poly.covers(geom) else 0.0
        min_edge_gap = min(min_edge_gap, d_edge)

    ok = (len(silk_geoms) > 0) and (pad_overlaps == 0) and (edge_overlaps == 0) and (drill_overlaps == 0)
    return {
        "file": str(silk_path),
        "face": "bottom" if bottom else "top",
        "gerbonara_parsed_objects": len(parsed.objects),
        "silk_primitives": len(silk_geoms),
        "silk_pad_overlaps": pad_overlaps,
        "silk_drill_overlaps": drill_overlaps,
        "silk_edge_overlaps": edge_overlaps,
        "min_silk_to_mask_clearance_um": round(min_mask_gap, 1) if math.isfinite(min_mask_gap) else None,
        "min_silk_to_edge_um": round(min_edge_gap, 1) if math.isfinite(min_edge_gap) else None,
        "edge_margin_target_um": edge_margin_um,
        "overlap_samples": overlap_samples,
        "gerbonara_roundtrip_ok": ok,
    }


def generate_face_silkscreen(
    design: dict[str, Any],
    cam_dir: Path | None,
    out_path: Path,
    *,
    bottom: bool = False,
    stroke_um: float = 150.0,
    dot_um: float = 350.0,
    mask_clearance_um: float = 160.0,
    edge_margin_um: float = 300.0,
) -> dict[str, Any]:
    """Generate pad-aware, edge-safe, uniformly oriented silkscreen Gerber for one board face."""
    board = design["board"]
    face_parts = [p for p in (board.get("parts") or []) if bool(p.get("bottom", False)) == bottom]
    board_poly = _board_polygon_um(board)
    half_stroke = stroke_um * 0.5
    # Centerline safe area ensures outer edge of buffered ink stays >= edge_margin_um inside outline
    safe_centerline = board_poly.buffer(-(edge_margin_um + half_stroke + 5.0))
    safe_dot_center = board_poly.buffer(-(edge_margin_um + dot_um * 0.5 + 5.0))

    masks, drills = _load_cam_mask_and_drills_um(board, cam_dir, bottom=bottom)
    keepout_mask = unary_union(masks).buffer(mask_clearance_um + half_stroke) if masks else sh.GeometryCollection()
    keepout_drills = unary_union(drills).buffer(220.0 + half_stroke) if drills else sh.GeometryCollection()
    hard_keepout = unary_union([g for g in (keepout_mask, keepout_drills) if not g.is_empty]) if (masks or drills) else sh.GeometryCollection()

    dot_keepout_mask = unary_union(masks).buffer(mask_clearance_um + dot_um * 0.5) if masks else sh.GeometryCollection()
    dot_keepout_drills = unary_union(drills).buffer(220.0 + dot_um * 0.5) if drills else sh.GeometryCollection()
    dot_keepout = unary_union([g for g in (dot_keepout_mask, dot_keepout_drills) if not g.is_empty]) if (masks or drills) else sh.GeometryCollection()

    body_boxes: dict[str, sh.Geometry] = {}
    for p in face_parts:
        x0, y0, x1, y1 = _part_body_box_um(p)
        body_boxes[str(p["id"])] = sh_box(x0, y0, x1, y1)
    all_bodies_union = unary_union(list(body_boxes.values())).buffer(120.0) if body_boxes else sh.GeometryCollection()

    # Sort parts: connectors & large ICs first, then passives top-to-bottom / left-to-right
    def _part_sort_key(p: dict[str, Any]) -> tuple[int, float, float]:
        x0, y0, x1, y1 = _part_body_box_um(p)
        area = (x1 - x0) * (y1 - y0)
        return (0 if area > 12_000_000 else 1, -area, x0)

    ordered_parts = sorted(face_parts, key=_part_sort_key)

    all_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    all_dots: list[tuple[float, float]] = []
    placed_silk_boxes: list[sh.Geometry] = []
    placed_labels: list[dict[str, Any]] = []
    unplaced_refs: list[str] = []

    # 1. Place assembly corner ticks & Pin-1 dots first (small footprint, strictly pad/edge safe)
    ticks_placed = 0
    dots_placed = 0
    for p in ordered_parts:
        ref = str(p["id"])
        pkg = p.get("package") or {}
        sites = pkg.get("sites") or []
        x0, y0, x1, y1 = _part_body_box_um(p)
        bw, bh = x1 - x0, y1 - y0
        pad_out = 180.0
        ox0, oy0, ox1, oy1 = x0 - pad_out, y0 - pad_out, x1 + pad_out, y1 + pad_out
        tk = min(850.0, max(280.0, min(bw, bh) * 0.24))

        # 4 corner L-brackets (each leg tested individually so we never clip a pad or edge!)
        corner_legs = [
            ((ox0, oy0 + tk), (ox0, oy0)),
            ((ox0, oy0), (ox0 + tk, oy0)),
            ((ox1 - tk, oy0), (ox1, oy0)),
            ((ox1, oy0), (ox1, oy0 + tk)),
            ((ox1, oy1 - tk), (ox1, oy1)),
            ((ox1, oy1), (ox1 - tk, oy1)),
            ((ox0 + tk, oy1), (ox0, oy1)),
            ((ox0, oy1), (ox0, oy1 - tk)),
        ]
        for a, b in corner_legs:
            seg_geom = LineString([a, b])
            if not safe_centerline.covers(seg_geom):
                continue
            if not hard_keepout.is_empty and hard_keepout.intersects(seg_geom):
                continue
            all_segments.append((a, b))
            placed_silk_boxes.append(seg_geom.buffer(half_stroke + 140.0))
            ticks_placed += 1

        # Pin-1 dot for multi-pin parts (>= 3 pins) or polarized diodes/LEDs
        is_polarized = len(sites) >= 3 or "LED" in str(pkg.get("kind") or "").upper() or ref.startswith("D_")
        if is_polarized and sites:
            s1 = next((s for s in sites if str(s[0]) == "1"), sites[0])
            u, v = float(s1[3][0]), float(s1[3][1])
            if bottom:
                u = -u
            for _ in range((int(p.get("rot", 0)) % 360) // 90):
                u, v = -v, u
            p1x, p1y = float(p["at"][0]) + u, float(p["at"][1]) + v
            cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
            vx, vy = p1x - cx, p1y - cy
            vl = math.hypot(vx, vy) or 1.0
            ux, uy = vx / vl, vy / vl
            dot_cands = []
            for dist_out in (650.0, 900.0, 1200.0, 1550.0):
                dot_cands.append((p1x + ux * dist_out, p1y + uy * dist_out))
                dot_cands.append((p1x + ux * dist_out - uy * 400.0, p1y + uy * dist_out + ux * 400.0))
                dot_cands.append((p1x + ux * dist_out + uy * 400.0, p1y + uy * dist_out - ux * 400.0))
            for dx, dy in dot_cands:
                pt = Point(dx, dy)
                if not safe_dot_center.covers(pt):
                    continue
                if not dot_keepout.is_empty and dot_keepout.intersects(pt):
                    continue
                if any(b.intersects(pt.buffer(dot_um * 0.5 + 120.0)) for b in placed_silk_boxes):
                    continue
                all_dots.append((dx, dy))
                placed_silk_boxes.append(pt.buffer(dot_um * 0.5 + 180.0))
                dots_placed += 1
                break

    # 2. Place Reference Designators (strictly uniform 0° preferred, 90° fallback)
    def _try_place_label(
        ref: str,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        angles: tuple[int, ...],
        heights: tuple[float, ...],
        *,
        avoid_bodies: bool,
        max_ring: int,
    ) -> dict[str, Any] | None:
        cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        rings = [320.0, 580.0, 900.0, 1300.0, 1800.0, 2400.0, 3200.0, 4200.0, 5400.0, 6800.0][:max_ring]
        shifts = [0.0, -700.0, 700.0, -1500.0, 1500.0, -2500.0, 2500.0]

        for ang in angles:
            for ht in heights:
                pitch = ht * 0.74
                cw = ht * 0.54
                tw = max(cw, (len(ref) - 1) * pitch + cw)
                w_box = tw if ang == 0 else ht
                h_box = ht if ang == 0 else tw

                candidates: list[tuple[float, float]] = []
                # If over-body allowed, also consider centered over pad-free body interior (great for large ICs/connectors!)
                if not avoid_bodies:
                    if ang == 0:
                        candidates.append((cx - w_box * 0.5, cy - h_box * 0.5))
                    else:
                        candidates.append((cx + w_box * 0.5, cy - h_box * 0.5))

                for d in rings:
                    for shf in shifts:
                        if ang == 0:
                            # Above, Below, Right, Left
                            candidates.append((cx - w_box * 0.5 + shf, y1 + d))
                            candidates.append((cx - w_box * 0.5 + shf, y0 - d - h_box))
                            candidates.append((x1 + d, cy - h_box * 0.5 + shf))
                            candidates.append((x0 - d - w_box, cy - h_box * 0.5 + shf))
                        else:
                            # Right, Left, Above, Below (origin_x is right edge for 90° CCW)
                            candidates.append((x1 + d + w_box, cy - h_box * 0.5 + shf))
                            candidates.append((x0 - d, cy - h_box * 0.5 + shf))
                            candidates.append((cx + w_box * 0.5 + shf, y1 + d))
                            candidates.append((cx + w_box * 0.5 + shf, y0 - d - h_box))

                for ox, oy in candidates:
                    if ang == 0:
                        bx0, by0, bx1, by1 = ox, oy, ox + w_box, oy + h_box
                    else:
                        bx0, by0, bx1, by1 = ox - w_box, oy, ox, oy + h_box
                    cand_box = sh_box(bx0, by0, bx1, by1)
                    if not safe_centerline.covers(cand_box):
                        continue
                    if not hard_keepout.is_empty and hard_keepout.intersects(cand_box):
                        continue
                    if avoid_bodies and not all_bodies_union.is_empty and all_bodies_union.intersects(cand_box):
                        continue
                    pad_box = cand_box.buffer(half_stroke + 140.0)
                    if any(pb.intersects(pad_box) for pb in placed_silk_boxes):
                        continue
                    # Exact stroke-level check as final guarantee
                    segs, bbox = _render_text_strokes(ref, ox, oy, ht, ang, mirror_x=bottom)
                    if not segs:
                        continue
                    seg_union = unary_union([LineString([a, b]) for a, b in segs])
                    if not safe_centerline.covers(seg_union):
                        continue
                    if not hard_keepout.is_empty and hard_keepout.intersects(seg_union):
                        continue
                    return {
                        "ref": ref,
                        "angle_deg": ang,
                        "height_um": ht,
                        "bbox_um": [round(v, 1) for v in bbox],
                        "over_body": not avoid_bodies,
                        "segments": segs,
                        "reserve_box": pad_box,
                    }
        return None

    for p in ordered_parts:
        ref = str(p["id"])
        x0, y0, x1, y1 = _part_body_box_um(p)
        # Priority order maximizes 0° uniformity (keeping silk_orientation_consistency near 1.00)
        # and avoids placing text over component bodies whenever possible!
        placed = (
            _try_place_label(ref, x0, y0, x1, y1, (0,), (850.0, 720.0), avoid_bodies=True, max_ring=6)
            or _try_place_label(ref, x0, y0, x1, y1, (0,), (620.0,), avoid_bodies=True, max_ring=8)
            or _try_place_label(ref, x0, y0, x1, y1, (0,), (720.0, 620.0), avoid_bodies=False, max_ring=8)
            or _try_place_label(ref, x0, y0, x1, y1, (90,), (720.0, 620.0), avoid_bodies=True, max_ring=8)
            or _try_place_label(ref, x0, y0, x1, y1, (0, 90), (550.0,), avoid_bodies=False, max_ring=10)
        )
        if placed is not None:
            all_segments.extend(placed["segments"])
            placed_silk_boxes.append(placed["reserve_box"])
            placed_labels.append(
                {
                    "ref": placed["ref"],
                    "angle_deg": placed["angle_deg"],
                    "height_um": placed["height_um"],
                    "bbox_um": placed["bbox_um"],
                    "over_body": placed["over_body"],
                }
            )
        else:
            unplaced_refs.append(ref)

    gbr_text = _write_silk_gerber(
        out_path,
        all_segments,
        all_dots,
        bottom=bottom,
        stroke_um=stroke_um,
        dot_um=dot_um,
    )
    verify = verify_silkscreen_gerber(
        out_path,
        design,
        cam_dir,
        bottom=bottom,
        edge_margin_um=edge_margin_um,
    )

    angles = Counter(lbl["angle_deg"] for lbl in placed_labels)
    total_placed = len(placed_labels)
    # Orientation consistency: fraction in dominant 0°/90° axis AND 100% within {0°, 90°}
    in_0_90_ratio = (
        sum(c for a, c in angles.items() if a in (0, 90)) / total_placed if total_placed else 1.0
    )
    dominant_ratio = (max(angles.values()) / total_placed) if total_placed else 1.0

    return {
        "face": "bottom" if bottom else "top",
        "file": str(out_path),
        "bytes": len(gbr_text.encode("ascii")),
        "sha256": _sha256_bytes(gbr_text.encode("ascii")),
        "parts_on_face": len(face_parts),
        "placed_refdes_count": total_placed,
        "unplaced_refs": unplaced_refs,
        "corner_ticks_drawn": ticks_placed,
        "pin1_dots_drawn": dots_placed,
        "angle_counts_deg": {str(k): v for k, v in sorted(angles.items())},
        "silk_orientation_in_0_90_ratio": round(in_0_90_ratio, 4),
        "silk_orientation_consistency": round(dominant_ratio, 4),
        "labels": placed_labels,
        "roundtrip_verification": verify,
    }


def _copper_coverage_from_gerber(gbr_path: Path, board_poly: Polygon, npth_union: sh.Geometry) -> dict[str, Any]:
    """Compute exact copper area coverage % from a Gerber copper layer via gerbonara + shapely."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gf = gb.GerberFile.open(gbr_path)

    # Batch dark segments/flashes and apply clear polarity transitions in exact Gerber plot order
    copper = sh.GeometryCollection()
    pending_dark: list[sh.Geometry] = []
    pending_clear: list[sh.Geometry] = []

    def _flush_dark() -> None:
        nonlocal copper, pending_dark
        if pending_dark:
            u = unary_union(pending_dark)
            copper = u if copper.is_empty else copper.union(u)
            pending_dark = []

    def _flush_clear() -> None:
        nonlocal copper, pending_clear
        if pending_clear:
            u = unary_union(pending_clear)
            if not copper.is_empty:
                copper = copper.difference(u)
            pending_clear = []

    for obj in gf.objects:
        geom = _gb_obj_to_shapely_um(obj)
        if geom is None or geom.is_empty:
            continue
        if getattr(obj, "polarity_dark", True):
            _flush_clear()
            pending_dark.append(geom)
        else:
            _flush_dark()
            pending_clear.append(geom)
    _flush_dark()
    _flush_clear()

    valid_board = board_poly.difference(npth_union) if not npth_union.is_empty else board_poly
    board_area_um2 = float(valid_board.area)
    clipped = copper.intersection(valid_board) if not copper.is_empty else sh.GeometryCollection()
    copper_area_um2 = float(clipped.area)
    pct = (100.0 * copper_area_um2 / board_area_um2) if board_area_um2 > 0 else 0.0

    return {
        "file": str(gbr_path),
        "gerbonara_objects": len(gf.objects),
        "board_area_mm2": round(board_area_um2 / 1e6, 3),
        "copper_area_mm2": round(copper_area_um2 / 1e6, 3),
        "coverage_pct": round(pct, 3),
    }


def compute_outer_copper_balance(
    design: dict[str, Any],
    cam_dir: Path,
    *,
    target_max_delta_pct: float = 15.0,
) -> dict[str, Any]:
    """Compute true outer copper coverage (L1 vs L_bottom) via gerbonara parsed primitives."""
    board = design["board"]
    n_layers = len(board.get("copper") or [35, 35])
    top_gbr = cam_dir / "L1.gbr"
    bot_gbr = cam_dir / f"L{n_layers}.gbr"
    if not top_gbr.is_file() or not bot_gbr.is_file():
        return {
            "status": "UNKNOWN",
            "reason": f"missing_outer_copper_gerbers:{top_gbr.name},{bot_gbr.name}",
            "outer_copper_balance_delta_pct": None,
        }

    board_poly = _board_polygon_um(board)
    npth_geoms = [
        Point(float(at[0]), float(at[1])).buffer(float(dia) * 0.5, quad_segs=24)
        for at, dia in (board.get("npth") or [])
    ]
    npth_union = unary_union(npth_geoms) if npth_geoms else sh.GeometryCollection()

    top_info = _copper_coverage_from_gerber(top_gbr, board_poly, npth_union)
    bot_info = _copper_coverage_from_gerber(bot_gbr, board_poly, npth_union)
    delta_pct = round(abs(top_info["coverage_pct"] - bot_info["coverage_pct"]), 3)

    return {
        "status": "PASS" if delta_pct <= target_max_delta_pct else "ADVISORY",
        "target_max_delta_pct": target_max_delta_pct,
        "top_layer": "L1",
        "bottom_layer": f"L{n_layers}",
        "top": top_info,
        "bottom": bot_info,
        "outer_copper_balance_delta_pct": delta_pct,
    }


def run_silk_and_copper_cam(
    project_dir: Path,
    *,
    out_dir: Path | None = None,
    edge_margin_um: float = 300.0,
    mask_clearance_um: float = 160.0,
) -> dict[str, Any]:
    """Generate & verify Silk1.gbr (+ Silk2.gbr if bottom parts exist) and outer copper balance."""
    design_path = project_dir / "design.json"
    cam_dir = project_dir / "cam"
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json in {project_dir}")

    raw_design = design_path.read_bytes()
    design = json.loads(raw_design)
    board = design["board"]
    target_dir = out_dir or (project_dir / "silk_cam")
    target_dir.mkdir(parents=True, exist_ok=True)

    cam_arg = cam_dir if cam_dir.is_dir() else None
    top_res = generate_face_silkscreen(
        design,
        cam_arg,
        target_dir / "Silk1.gbr",
        bottom=False,
        edge_margin_um=edge_margin_um,
        mask_clearance_um=mask_clearance_um,
    )

    has_bottom = any(bool(p.get("bottom", False)) for p in (board.get("parts") or []))
    bot_res = None
    if has_bottom:
        bot_res = generate_face_silkscreen(
            design,
            cam_arg,
            target_dir / "Silk2.gbr",
            bottom=True,
            edge_margin_um=edge_margin_um,
            mask_clearance_um=mask_clearance_um,
        )

    copper_res = (
        compute_outer_copper_balance(design, cam_dir)
        if cam_dir.is_dir()
        else {"status": "UNKNOWN", "reason": "missing_cam_dir", "outer_copper_balance_delta_pct": None}
    )

    # Aggregate silk metrics across active faces
    faces = [top_res] + ([bot_res] if bot_res else [])
    total_pad_overlaps = sum(f["roundtrip_verification"]["silk_pad_overlaps"] for f in faces)
    total_edge_overlaps = sum(f["roundtrip_verification"]["silk_edge_overlaps"] for f in faces)
    total_drill_overlaps = sum(f["roundtrip_verification"]["silk_drill_overlaps"] for f in faces)
    all_roundtrip_ok = all(f["roundtrip_verification"]["gerbonara_roundtrip_ok"] for f in faces)

    all_angles: Counter[int] = Counter()
    for f in faces:
        for k, v in f["angle_counts_deg"].items():
            all_angles[int(k)] += v
    total_lbls = sum(all_angles.values())
    orient_consistency = round(max(all_angles.values()) / total_lbls, 4) if total_lbls else 1.0

    min_mask_cl = min(
        (
            f["roundtrip_verification"]["min_silk_to_mask_clearance_um"]
            for f in faces
            if f["roundtrip_verification"]["min_silk_to_mask_clearance_um"] is not None
        ),
        default=None,
    )
    min_edge_cl = min(
        (
            f["roundtrip_verification"]["min_silk_to_edge_um"]
            for f in faces
            if f["roundtrip_verification"]["min_silk_to_edge_um"] is not None
        ),
        default=None,
    )

    report = {
        "schema": "SilkCopperCamAudit/1",
        "gerbonara_version": getattr(gb, "__version__", "unknown"),
        "design_sha256": _sha256_bytes(raw_design),
        "silk_top": top_res,
        "silk_bottom": bot_res,
        "outer_copper_balance": copper_res,
        "summary": {
            "gerbonara_roundtrip_ok": all_roundtrip_ok,
            "silk_pad_overlaps": total_pad_overlaps,
            "silk_drill_overlaps": total_drill_overlaps,
            "silk_edge_overlaps": total_edge_overlaps,
            "silk_orientation_consistency": orient_consistency,
            "min_silk_to_mask_clearance_um": min_mask_cl,
            "min_silk_to_edge_um": min_edge_cl,
            "outer_copper_balance_delta_pct": copper_res.get("outer_copper_balance_delta_pct"),
            "top_copper_coverage_pct": (copper_res.get("top") or {}).get("coverage_pct"),
            "bottom_copper_coverage_pct": (copper_res.get("bottom") or {}).get("coverage_pct"),
            "status": "PASS" if (all_roundtrip_ok and total_pad_overlaps == 0 and total_edge_overlaps == 0 and orient_consistency >= 0.95) else "FAIL",
        },
        "aesthetics_metrics": {
            "silk_pad_overlaps": total_pad_overlaps,
            "silk_edge_overlaps": total_edge_overlaps,
            "silk_orientation_consistency": orient_consistency,
            "outer_copper_balance_delta_pct": copper_res.get("outer_copper_balance_delta_pct"),
        },
    }
    (target_dir / "silk_copper_audit.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _run_self_test() -> dict[str, Any]:
    """Run positive (dual-sided synthetic + Stage 4 if present) and negative counterexample tests."""
    results: dict[str, Any] = {}

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cam = root / "cam"
        cam.mkdir()

        # Synthetic 40mm x 30mm 4L board with Top + Bottom components + known copper rectangles
        synth_design = {
            "board": {
                "size": [40000, 30000],
                "copper": [35, 18, 18, 35],
                "dielectric": [110, 1274, 110],
                "npth": [[[4000, 4000], 3200], [[36000, 26000], 3200]],
                "parts": [
                    {
                        "id": "U_MCU",
                        "mpn": "STM32G431CBU6",
                        "at": [20000, 15000],
                        "rot": 0,
                        "bottom": False,
                        "package": {
                            "kind": "UFQFPN48",
                            "body": [7800, 7800],
                            "lands": {"1": {"size": [800, 300], "mask": [900, 400], "rect": True}},
                            "sites": [
                                ["1", "P1", "io", [-3450, 2500], "1"],
                                ["2", "P2", "io", [-3450, 1500], "1"],
                                ["3", "P3", "io", [3450, -2500], "1"],
                            ],
                        },
                    },
                    {
                        "id": "R1",
                        "mpn": "RC0603FR-071KL",
                        "at": [10000, 15000],
                        "rot": 0,
                        "bottom": False,
                        "package": {
                            "kind": "R0603",
                            "body": [2482, 1022],
                            "lands": {"1": {"size": [772, 862], "mask": [872, 962], "rect": True}},
                            "sites": [["1", "A", "passive", [-775, 0], "1"], ["2", "B", "passive", [775, 0], "1"]],
                        },
                    },
                    {
                        "id": "C1",
                        "mpn": "C0603C104K5RACTU",
                        "at": [10000, 18000],
                        "rot": 90,
                        "bottom": False,
                        "package": {
                            "kind": "C0603",
                            "body": [2482, 1022],
                            "lands": {"1": {"size": [772, 862], "mask": [872, 962], "rect": True}},
                            "sites": [["1", "A", "passive", [-775, 0], "1"], ["2", "B", "passive", [775, 0], "1"]],
                        },
                    },
                    {
                        "id": "C_BOT1",
                        "mpn": "C0603C104K5RACTU",
                        "at": [20000, 8000],
                        "rot": 0,
                        "bottom": True,
                        "package": {
                            "kind": "C0603",
                            "body": [2482, 1022],
                            "lands": {"1": {"size": [772, 862], "mask": [872, 962], "rect": True}},
                            "sites": [["1", "A", "passive", [-775, 0], "1"], ["2", "B", "passive", [775, 0], "1"]],
                        },
                    },
                ],
            },
            "routes": [],
        }
        (root / "design.json").write_text(json.dumps(synth_design), encoding="utf-8")

        # Write real Mask1.gbr, Mask4.gbr, L1.gbr (10x10mm = 100mm2), L4.gbr (8x10mm = 80mm2)
        (cam / "Mask1.gbr").write_text(
            "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10R,0.872X0.962*%\nG01*\nD10*\n"
            "X9225000Y15000000D03*\nX10775000Y15000000D03*\nM02*\n",
            encoding="ascii",
        )
        (cam / "Mask4.gbr").write_text(
            "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10R,0.872X0.962*%\nG01*\nD10*\n"
            "X19225000Y8000000D03*\nX20775000Y8000000D03*\nM02*\n",
            encoding="ascii",
        )
        (cam / "L1.gbr").write_text(
            "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10R,10.000X10.000*%\nG01*\nD10*\n"
            "X20000000Y15000000D03*\nM02*\n",
            encoding="ascii",
        )
        (cam / "L4.gbr").write_text(
            "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10R,8.000X10.000*%\nG01*\nD10*\n"
            "X20000000Y15000000D03*\nM02*\n",
            encoding="ascii",
        )

        # Positive test 1: dual-sided synthetic board
        rep_syn = run_silk_and_copper_cam(root, out_dir=root / "out")
        assert rep_syn["summary"]["status"] == "PASS", rep_syn["summary"]
        assert rep_syn["summary"]["gerbonara_roundtrip_ok"] is True
        assert rep_syn["summary"]["silk_pad_overlaps"] == 0
        assert rep_syn["summary"]["silk_edge_overlaps"] == 0
        assert rep_syn["summary"]["silk_orientation_consistency"] >= 0.95
        assert (root / "out" / "Silk1.gbr").is_file() and (root / "out" / "Silk2.gbr").is_file()
        # Check copper area math: board area = 1200 - 2*pi*1.6^2 = 1183.915 mm2; L1=100mm2 (8.447%), L4=80mm2 (6.757%)
        assert abs(rep_syn["outer_copper_balance"]["top"]["copper_area_mm2"] - 100.0) < 0.05
        assert abs(rep_syn["outer_copper_balance"]["bottom"]["copper_area_mm2"] - 80.0) < 0.05
        results["positive_dual_sided_synthetic"] = rep_syn["summary"]

        # Negative counterexample 1: silk text deliberately drawn directly over R1 pad at (9.225, 15.0)
        bad_pad_silk = root / "bad_pad_Silk1.gbr"
        bad_segs, _ = _render_text_strokes("R1", 8900.0, 14600.0, 850.0, 0)
        _write_silk_gerber(bad_pad_silk, bad_segs, [], bottom=False)
        v_bad_pad = verify_silkscreen_gerber(bad_pad_silk, synth_design, cam, bottom=False)
        assert v_bad_pad["silk_pad_overlaps"] > 0 and v_bad_pad["gerbonara_roundtrip_ok"] is False
        results["negative_silk_on_pad_caught"] = {
            "silk_pad_overlaps": v_bad_pad["silk_pad_overlaps"],
            "gerbonara_roundtrip_ok": v_bad_pad["gerbonara_roundtrip_ok"],
        }

        # Negative counterexample 2: silk stroke violating 300 um board edge margin (at x=50 um)
        bad_edge_silk = root / "bad_edge_Silk1.gbr"
        _write_silk_gerber(bad_edge_silk, [((50.0, 10000.0), (50.0, 14000.0))], [], bottom=False)
        v_bad_edge = verify_silkscreen_gerber(bad_edge_silk, synth_design, cam, bottom=False)
        assert v_bad_edge["silk_edge_overlaps"] > 0 and v_bad_edge["gerbonara_roundtrip_ok"] is False
        results["negative_silk_on_edge_caught"] = {
            "silk_edge_overlaps": v_bad_edge["silk_edge_overlaps"],
            "gerbonara_roundtrip_ok": v_bad_edge["gerbonara_roundtrip_ok"],
        }

    # Positive test 2: Stage 4 board if present on disk
    repo_root = Path(__file__).resolve().parent.parent
    stage4_dir = repo_root / "build" / "stm32-industrial-can-rs485-usbc-4L"
    if (stage4_dir / "design.json").is_file() and (stage4_dir / "cam").is_dir():
        with tempfile.TemporaryDirectory() as td2:
            rep_s4 = run_silk_and_copper_cam(stage4_dir, out_dir=Path(td2))
            assert rep_s4["summary"]["status"] == "PASS", rep_s4["summary"]
            assert rep_s4["summary"]["silk_pad_overlaps"] == 0
            assert rep_s4["summary"]["silk_edge_overlaps"] == 0
            assert rep_s4["summary"]["silk_orientation_consistency"] >= 0.95
            assert rep_s4["silk_top"]["placed_refdes_count"] == rep_s4["silk_top"]["parts_on_face"]
            results["positive_stage4_board"] = rep_s4["summary"]

    return {"self_test": "PASS", "gerbonara_version": getattr(gb, "__version__", "unknown"), "cases": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pad-Aware Silkscreen Gerber Generator & Copper Balance Verifier.")
    parser.add_argument("project_dir", nargs="?", type=Path, help="Project directory containing design.json and cam/")
    parser.add_argument("--out", type=Path, default=None, help="Output directory (defaults to <project_dir>/silk_cam)")
    parser.add_argument("--edge-margin-um", type=float, default=300.0, help="Board edge keepout margin in um")
    parser.add_argument("--mask-clearance-um", type=float, default=160.0, help="Solder mask clearance in um")
    parser.add_argument("--self-test", action="store_true", help="Run positive & negative self-test suite")
    args = parser.parse_args(argv)

    if args.self_test:
        print(json.dumps(_run_self_test(), indent=2))
        return 0

    if args.project_dir is None:
        parser.error("Provide a project_dir or use --self-test")

    report = run_silk_and_copper_cam(
        args.project_dir,
        out_dir=args.out,
        edge_margin_um=args.edge_margin_um,
        mask_clearance_um=args.mask_clearance_um,
    )
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
