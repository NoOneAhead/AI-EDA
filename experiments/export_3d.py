"""Export verified AI-EDA hardware_project designs to ISO 10303-21 STEP AP214 (.step)
and Khronos glTF 2.0 Binary (.glb) 3D mechanical models.

Standard-library only (zero third-party CAD dependencies). Reads verified
design.json (+ optional receipt.json SHA-256 check) and generates:
  - STEP AP214 B-Rep assembly with exact stepped PCB outline extrusion,
    real cylindrical NPTH mounting hole voids, and colored MANIFOLD_SOLID_BREP
    component & mechanical solids (heatsink, rear PCIe I/O bracket).
  - glTF 2.0 binary (.glb) PBR scene (metallic-roughness, Y-up meters) with
    stepped PCB, copper pads/traces, multi-part components, and named nodes.

Scope disclosure: Procedural mechanical envelopes derived from AI-EDA package
dimensions and board geometry. Intended for enclosure/clearance screening and
3D visualization; not a substitute for manufacturer-certified STEP models.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path
from typing import Iterable


THEMES = {
    "black": (0.06, 0.08, 0.09),
    "green": (0.04, 0.25, 0.14),
    "blue": (0.05, 0.16, 0.34),
    "red": (0.34, 0.05, 0.06),
}


def _mm(v: float) -> float:
    return float(v) * 1e-3


def _load_design(source: Path) -> tuple[dict, str]:
    """Load design.json from a project directory or direct file path; verify receipt if present."""
    if source.is_dir():
        design_path = source / "design.json"
        receipt_path = source / "receipt.json"
    else:
        design_path = source
        receipt_path = source.parent / "receipt.json"
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json at {design_path}")
    raw = design_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_bytes())
        expected = (receipt.get("entries") or {}).get("design.json")
        if expected and expected != digest:
            raise ValueError(
                f"Receipt SHA-256 mismatch for design.json (expected {expected[:12]}, got {digest[:12]})"
            )
    return json.loads(raw), digest


def _board_thickness_mm(design: dict) -> float:
    lam = design.get("laminate") or {}
    if isinstance(lam.get("nominal_board_um"), (int, float)) and lam["nominal_board_um"] > 0:
        return float(lam["nominal_board_um"]) * 1e-3
    board = design["board"]
    total_um = sum(board.get("copper") or []) + sum(board.get("dielectric") or [])
    return max(0.4, total_um * 1e-3) if total_um > 0 else 1.6


def _board_outline_ccw_mm(board: dict) -> list[tuple[float, float]]:
    w_mm, h_mm = _mm(board["size"][0]), _mm(board["size"][1])
    raw = board.get("outline") or []
    if len(raw) >= 3:
        pts = [(_mm(p[0]), _mm(p[1])) for p in raw]
    else:
        pts = [(0.0, 0.0), (w_mm, 0.0), (w_mm, h_mm), (0.0, h_mm)]
    # Remove consecutive duplicates
    clean: list[tuple[float, float]] = []
    for p in pts:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-6:
            clean.append(p)
    if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) < 1e-6:
        clean.pop()
    # Ensure counter-clockwise winding
    area2 = 0.0
    n = len(clean)
    for i in range(n):
        x0, y0 = clean[i]
        x1, y1 = clean[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    if area2 < 0.0:
        clean.reverse()
    return clean


def _classify_part(part: dict) -> str:
    pid = str(part.get("id") or "")
    pkg = part.get("package") or {}
    kind = str(pkg.get("kind") or "").upper()
    mpn = str(part.get("mpn") or "").upper()
    cstyle = str(((pkg.get("source") or {}).get("connector_style")) or "").lower()
    pins = pkg.get("sites") or []
    if cstyle == "edge_finger" or re.search(r"PCIE.?EDGE|EDGE.?FINGER", kind):
        return "edge"
    if re.search(r"M2.?KEY|M2.?NVME|NGFF", kind) or re.search(r"M2.?NVME|NGFF", mpn):
        return "m2_slot"
    if re.search(r"CR2032|COIN|BATT", kind) or re.search(r"CR2032|BS-7", mpn) or pid.startswith("BT_"):
        return "coin_batt"
    if re.search(r"HDMI", kind) or re.search(r"HDMI", mpn):
        return "hdmi"
    if re.search(r"RJ45|MAGJACK", kind) or re.search(r"RJ45", mpn):
        return "rj45"
    if re.search(r"USBA.?DUAL|USB3.?DUAL|USB2.?DUAL", kind) or re.search(r"USBA.?DUAL|USB3.?STACK|USB2.?STACK", mpn):
        return "usba_dual"
    if re.search(r"USB.?C|USBC", kind) or re.search(r"USB4105|USBC", mpn):
        return "usbc"
    if re.search(r"FPC.?ZIF|MIPI.?CSI|MIPI.?DSI|PCIE.?FPC", kind) or re.search(r"FPC.?ZIF|MIPI.?FPC|PCIE.?FPC", mpn):
        return "fpc_zif"
    if re.search(r"RF.?SHIELD|WIFI.?BT|RF.?CAN", kind) or re.search(r"CYW43|WIFI.?RF", mpn):
        return "rf_can"
    if re.search(r"MICROSD|MICRO[_-]?SD|TF[_-]?CARD|SD[_-]?SLOT|DM3AT|DM3D", kind) or re.search(r"DM3AT|DM3D|MICROSD|104031|503398", mpn):
        return "microsd"
    if re.search(r"RPI.?GPIO|GPIO.?40|HAT.?40", kind) or re.search(r"RPI.?GPIO|GPIO-40P", mpn):
        return "hat_40p"
    if re.search(r"TACT|PTS645|PWR.?BTN|SW[_-]?TACT|B3U", kind) or re.search(r"PTS645|TACT|PWR-BTN|B3U-1000|TL3305", mpn):
        return "tact_btn"
    if re.search(r"PHOENIX[_-]?PT|PHOENIX[_-]?MCV|PHOENIX", kind) or re.match(r"^(?:19846\d\d|18436\d\d|17256\d\d|17257\d\d)$", mpn):
        return "phoenix_term"
    if re.search(r"JST[_-]?XH", kind) or re.match(r"^[BS]\d+B-XH-A", mpn):
        return "jst_xh"
    if re.search(r"ATX|MOLEX.?4|PWR.?4P", kind) or re.search(r"ATX.?4P|MOLEX-39", mpn):
        return "atx4"
    if re.search(r"FAN.?4P|PWM.?FAN|KK.?254", kind) or re.search(r"FAN-4P|47053", mpn):
        return "fan4"
    if cstyle == "shielded_io" or re.search(r"DP.?CONN|SFP", kind):
        return "shield_io"
    if cstyle == "tag_connect" or re.search(r"TC2030|SWD.?PAD", kind):
        return "tag"
    if cstyle == "smd_jst" or re.search(r"JST.?GH|JST.?SH|PICOBLADE", kind):
        return "jst"
    if cstyle == "power_pad" or re.search(r"PWR.?PAD|LUG|XT30|XT60", kind):
        return "pwr_pad"
    if re.match(r"^TS[WM]", kind):
        return "header"
    if kind in ("PHOENIX-PT", "PHOENIX-MCV", "JST-XH"):
        return "terminal"
    if re.search(r"FBGA|DDR3|DDR4|DDR5|LPDDR", kind) or re.search(r"MT41K|MT53E|MT60B|W632G|DDR", mpn):
        return "dram"
    if len(pins) >= 100 or re.search(r"BGA|FTG\d+", kind):
        return "bga"
    if re.search(r"IND|NR40|SRR|XAL|XEL|CDRH|SHIELD", kind) or re.match(r"^L[_0-9]", pid) or "NR4018" in mpn:
        return "inductor"
    if re.search(r"OSC|XO|XTAL|DSC1001", kind) or re.match(r"^Y[_0-9]", pid):
        return "osc"
    if re.search(r"LQFP|TQFP|QFP", kind):
        return "lqfp"
    if re.search(r"SOIC|SOP|TSSOP|MSOP", kind):
        return "soic"
    if re.search(r"SOT23|SOT-23|SOT223|SC70", kind):
        return "sot"
    if re.search(r"QFN|DFN|WSON|TDSON|VQFN", kind):
        return "qfn"
    if "LED" in kind or re.match(r"^D[_0-9]", pid) or "LTST" in mpn:
        return "led"
    tail = pid.split("_")[-1]
    if len(pins) == 2 and (tail.startswith("C") or re.match(r"^C0\d|^C1\d|^C2\d", kind)):
        return "mlcc"
    if len(pins) == 2 and (tail.startswith("R") or re.match(r"^R0\d|^R1\d|^R2\d", kind)):
        return "res"
    if len(pins) == 2:
        return "mlcc"
    return "ic"


def _part_transform(part: dict, board_thick_mm: float):
    """Return local->board-mm transform (u, v, z_above_face) -> (x_mm, y_mm, z_mm)."""
    ax, ay = _mm(part["at"][0]), _mm(part["at"][1])
    pkg = part.get("package") or {}
    bo = pkg.get("body_offset") or [0, 0]
    ox, oy = _mm(bo[0]), _mm(bo[1])
    bottom = bool(part.get("bottom", False))
    side = -1.0 if bottom else 1.0
    z_face = 0.0 if bottom else board_thick_mm
    rad = math.radians(float(part.get("rot", 0)))
    ca, sa = math.cos(rad), math.sin(rad)

    def xf(u: float, v: float, zl: float) -> tuple[float, float, float]:
        ux = (u + ox) * side
        vy = v + oy
        return (ax + ux * ca - vy * sa, ay + vy * ca + ux * sa, z_face + side * zl)

    def xfp(u: float, v: float, zl: float) -> tuple[float, float, float]:
        ux = u * side
        return (ax + ux * ca - v * sa, ay + v * ca + ux * sa, z_face + side * zl)

    return xf, xfp, side, z_face


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


# ---------------------------------------------------------------------------
# Ear-clipping polygon triangulation (for glTF 2.0 stepped PCB faces)
# ---------------------------------------------------------------------------
def _point_in_tri_2d(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
) -> bool:
    def sign(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1, d2, d3 = sign(p, a, b), sign(p, b, c), sign(p, c, a)
    has_neg = (d1 < -1e-9) or (d2 < -1e-9) or (d3 < -1e-9)
    has_pos = (d1 > 1e-9) or (d2 > 1e-9) or (d3 > 1e-9)
    return not (has_neg and has_pos)


def _earcut_ccw(poly: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    idxs = list(range(len(poly)))
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idxs) > 3 and guard < 4096:
        guard += 1
        clipped = False
        n = len(idxs)
        for i in range(n):
            ia, ib, ic = idxs[(i - 1) % n], idxs[i], idxs[(i + 1) % n]
            a, b, c = poly[ia], poly[ib], poly[ic]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-9:
                continue
            if any(
                _point_in_tri_2d(poly[k], a, b, c)
                for k in idxs
                if k not in (ia, ib, ic)
            ):
                continue
            tris.append((ia, ib, ic))
            idxs.pop(i)
            clipped = True
            break
        if not clipped:
            break
    if len(idxs) == 3:
        tris.append((idxs[0], idxs[1], idxs[2]))
    return tris


def _clean_uz_poly_ccw(uz_poly: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Remove consecutive duplicates and normalize a 2D (u, z) polygon to CCW winding."""
    clean: list[tuple[float, float]] = []
    for u, z in uz_poly:
        p = (float(u), float(z))
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-5:
            clean.append(p)
    if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) < 1e-5:
        clean.pop()
    if len(clean) < 3:
        return []
    area2 = 0.0
    n = len(clean)
    for i in range(n):
        u0, z0 = clean[i]
        u1, z1 = clean[(i + 1) % n]
        area2 += u0 * z1 - u1 * z0
    if abs(area2) < 1e-7:
        return []
    if area2 < 0.0:
        clean.reverse()
    return clean


def _offset_polygon_inward(
    poly_ccw: list[tuple[float, float]], dist: float
) -> list[tuple[float, float]]:
    """Compute exact uniform-thickness mitered inward offset of a convex CCW 2D polygon."""
    n = len(poly_ccw)
    if n < 3 or dist <= 0.0:
        return list(poly_ccw)
    norms: list[tuple[float, float]] = []
    for i in range(n):
        x0, y0 = poly_ccw[i]
        x1, y1 = poly_ccw[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-9:
            norms.append((0.0, 0.0))
        else:
            norms.append((-dy / seg_len, dx / seg_len))
    out: list[tuple[float, float]] = []
    for i in range(n):
        n_prev = norms[(i - 1) % n]
        n_curr = norms[i]
        denom = 1.0 + n_prev[0] * n_curr[0] + n_prev[1] * n_curr[1]
        if denom < 1e-4:
            bx, by = n_curr[0] * dist, n_curr[1] * dist
        else:
            scale = dist / denom
            bx = (n_prev[0] + n_curr[0]) * scale
            by = (n_prev[1] + n_curr[1]) * scale
        out.append((poly_ccw[i][0] + bx, poly_ccw[i][1] + by))
    return out


def _hdmi_uz_profile(
    hw: float, z0: float, z1: float, chamfer: float
) -> list[tuple[float, float]]:
    """Classic 6-vertex HDMI / Micro-HDMI hexagonal trapezoid (CCW in (u, z))."""
    ch = max(0.05, min(chamfer, hw * 0.45, (z1 - z0) * 0.45))
    return [
        (-(hw - ch), z0),
        (+(hw - ch), z0),
        (+hw, z0 + ch),
        (+hw, z1),
        (-hw, z1),
        (-hw, z0 + ch),
    ]


def _stadium_uz_profile(
    hw: float, z0: float, z1: float, radius: float, corner_steps: int = 3
) -> list[tuple[float, float]]:
    """Rounded stadium / oblong cross-section (CCW in (u, z)) strictly inside [-hw, +hw] x [z0, z1]."""
    sh = z1 - z0
    r = max(0.05, min(radius, hw * 0.46, sh * 0.495))
    steps = max(2, int(corner_steps))
    pts: list[tuple[float, float]] = []
    # Four corner arcs in CCW order: bottom-right, top-right, top-left, bottom-left
    corners = [
        (hw - r, z0 + r, -0.5 * math.pi, 0.0),
        (hw - r, z1 - r, 0.0, 0.5 * math.pi),
        (-(hw - r), z1 - r, 0.5 * math.pi, math.pi),
        (-(hw - r), z0 + r, math.pi, 1.5 * math.pi),
    ]
    for cu, cz, a0, a1 in corners:
        for k in range(steps + 1):
            ang = a0 + (a1 - a0) * (k / steps)
            p = (cu + r * math.cos(ang), cz + r * math.sin(ang))
            if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-4:
                pts.append(p)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts.pop()
    return _clean_uz_poly_ccw(pts)


# ---------------------------------------------------------------------------
# ISO 10303-21 STEP AP214 B-Rep Builder
# ---------------------------------------------------------------------------
def _step_str(s: str) -> str:
    clean = re.sub(r"[^\x20-\x7e]", "_", s).replace("'", "''")
    return f"'{clean}'"


def _fmt(v: float) -> str:
    if abs(v) < 1e-9:
        v = 0.0
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return s if "." in s else s + "."


class StepAP214Builder:
    """Standards-compliant ISO 10303-21 STEP AP214 solid B-Rep writer."""

    def __init__(self, product_name: str):
        self.entities: list[str] = []
        self.product_name = product_name
        self.solids: list[int] = []
        self.styles: list[int] = []
        self._color_cache: dict[tuple[float, float, float], int] = {}

        # Global AP214 header entities & millimeter unit context
        self.app_ctx = self._add("APPLICATION_CONTEXT('automotive design')")
        self._add(
            f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{self.app_ctx})"
        )
        self.prod_ctx = self._add(f"PRODUCT_CONTEXT('',#{self.app_ctx},'mechanical')")
        self.prod = self._add(
            f"PRODUCT({_step_str(product_name)},{_step_str(product_name)},'AI-EDA 3D PCB Assembly',(#{self.prod_ctx}))"
        )
        self.pdf = self._add(f"PRODUCT_DEFINITION_FORMATION('1','',#{self.prod})")
        self.pdc = self._add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{self.app_ctx},'design')")
        self.pd = self._add(f"PRODUCT_DEFINITION('design','',#{self.pdf},#{self.pdc})")
        self.pds = self._add(f"PRODUCT_DEFINITION_SHAPE('','',#{self.pd})")

        self.len_unit = self._add("( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
        self.ang_unit = self._add("( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
        self.sa_unit = self._add("( NAMED_UNIT(*) SOLID_ANGLE_UNIT() SI_UNIT($,.STERADIAN.) )")
        self.unc = self._add(
            f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-05),#{self.len_unit},"
            f"'distance_accuracy_value','confusion accuracy')"
        )
        self.geom_ctx = self._add(
            f"( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
            f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{self.unc})) "
            f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{self.len_unit},#{self.ang_unit},#{self.sa_unit})) "
            f"REPRESENTATION_CONTEXT('Context3D','3D Context with UNIT and UNCERTAINTY') )"
        )
        self.origin = self._point((0.0, 0.0, 0.0))
        self.z_dir = self._dir((0.0, 0.0, 1.0))
        self.x_dir = self._dir((1.0, 0.0, 0.0))
        self.root_axis = self._add(f"AXIS2_PLACEMENT_3D('Origin',#{self.origin},#{self.z_dir},#{self.x_dir})")

    def _add(self, expr: str) -> int:
        eid = len(self.entities) + 1
        self.entities.append(f"#{eid}={expr};")
        return eid

    def _point(self, p: tuple[float, float, float]) -> int:
        return self._add(f"CARTESIAN_POINT('',({_fmt(p[0])},{_fmt(p[1])},{_fmt(p[2])}))")

    def _dir(self, d: tuple[float, float, float]) -> int:
        nx, ny, nz = _normalize(d)
        return self._add(f"DIRECTION('',({_fmt(nx)},{_fmt(ny)},{_fmt(nz)}))")

    def _axis2(
        self,
        origin: tuple[float, float, float],
        axis: tuple[float, float, float],
        ref_dir: tuple[float, float, float],
    ) -> int:
        # Ensure ref_dir is orthogonal to axis
        a = _normalize(axis)
        dot_ar = _dot(ref_dir, a)
        r = (ref_dir[0] - dot_ar * a[0], ref_dir[1] - dot_ar * a[1], ref_dir[2] - dot_ar * a[2])
        if math.sqrt(_dot(r, r)) < 1e-6:
            cand = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
            r = _cross(a, cand)
        return self._add(f"AXIS2_PLACEMENT_3D('',#{self._point(origin)},#{self._dir(a)},#{self._dir(r)})")

    def _vertex(self, p: tuple[float, float, float]) -> int:
        return self._add(f"VERTEX_POINT('',#{self._point(p)})")

    def _line_edge(
        self,
        v0: int,
        v1: int,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
    ) -> int:
        d = _sub(p1, p0)
        length = math.sqrt(_dot(d, d))
        vec = self._add(f"VECTOR('',#{self._dir(d)},{_fmt(max(length, 1e-6))})")
        line = self._add(f"LINE('',#{self._point(p0)},#{vec})")
        return self._add(f"EDGE_CURVE('',#{v0},#{v1},#{line},.T.)")

    def _circle_edge(
        self,
        v0: int,
        v1: int,
        center: tuple[float, float, float],
        axis: tuple[float, float, float],
        ref_dir: tuple[float, float, float],
        radius: float,
    ) -> int:
        ax2 = self._axis2(center, axis, ref_dir)
        circ = self._add(f"CIRCLE('',#{ax2},{_fmt(radius)})")
        return self._add(f"EDGE_CURVE('',#{v0},#{v1},#{circ},.T.)")

    def _style_solid(self, solid_id: int, rgb: tuple[float, float, float]) -> None:
        key = (round(rgb[0], 3), round(rgb[1], 3), round(rgb[2], 3))
        psa = self._color_cache.get(key)
        if psa is None:
            col = self._add(f"COLOUR_RGB('',{_fmt(key[0])},{_fmt(key[1])},{_fmt(key[2])})")
            fac = self._add(f"FILL_AREA_STYLE_COLOUR('',#{col})")
            fas = self._add(f"FILL_AREA_STYLE('',(#{fac}))")
            ssfa = self._add(f"SURFACE_STYLE_FILL_AREA(#{fas})")
            sss = self._add(f"SURFACE_SIDE_STYLE('',(#{ssfa}))")
            ssu = self._add(f"SURFACE_STYLE_USAGE(.BOTH.,#{sss})")
            psa = self._add(f"PRESENTATION_STYLE_ASSIGNMENT((#{ssu}))")
            self._color_cache[key] = psa
        self.styles.append(self._add(f"STYLED_ITEM('',(#{psa}),#{solid_id})"))

    def _plane_face(
        self,
        outer_oedges: list[int],
        origin: tuple[float, float, float],
        normal: tuple[float, float, float],
        ref_dir: tuple[float, float, float],
        inner_loops: list[list[int]] | None = None,
    ) -> int:
        plane = self._add(f"PLANE('',#{self._axis2(origin, normal, ref_dir)})")
        el = self._add(f"EDGE_LOOP('',({','.join(f'#{e}' for e in outer_oedges)}))")
        bounds = [self._add(f"FACE_OUTER_BOUND('',#{el},.T.)")]
        for loop in inner_loops or []:
            iel = self._add(f"EDGE_LOOP('',({','.join(f'#{e}' for e in loop)}))")
            bounds.append(self._add(f"FACE_BOUND('',#{iel},.T.)"))
        return self._add(f"ADVANCED_FACE('',({','.join(f'#{b}' for b in bounds)}),#{plane},.T.)")

    def _finish_solid(self, name: str, faces: list[int], rgb: tuple[float, float, float]) -> int:
        shell = self._add(f"CLOSED_SHELL('',({','.join(f'#{f}' for f in faces)}))")
        solid = self._add(f"MANIFOLD_SOLID_BREP({_step_str(name)},#{shell})")
        self.solids.append(solid)
        self._style_solid(solid, rgb)
        return solid

    def add_extruded_polygon(
        self,
        name: str,
        poly_ccw: list[tuple[float, float]],
        z0: float,
        z1: float,
        holes: list[tuple[float, float, float]],
        rgb: tuple[float, float, float],
    ) -> int:
        """Watertight MANIFOLD_SOLID_BREP extruded along +Z with cylindrical through-holes."""
        n = len(poly_ccw)
        pts_bot = [(x, y, z0) for x, y in poly_ccw]
        pts_top = [(x, y, z1) for x, y in poly_ccw]
        v_bot = [self._vertex(p) for p in pts_bot]
        v_top = [self._vertex(p) for p in pts_top]

        e_bot = [self._line_edge(v_bot[i], v_bot[(i + 1) % n], pts_bot[i], pts_bot[(i + 1) % n]) for i in range(n)]
        e_top = [self._line_edge(v_top[i], v_top[(i + 1) % n], pts_top[i], pts_top[(i + 1) % n]) for i in range(n)]
        e_vert = [self._line_edge(v_bot[i], v_top[i], pts_bot[i], pts_top[i]) for i in range(n)]

        faces: list[int] = []
        # Outer side walls (outward normals)
        for i in range(n):
            j = (i + 1) % n
            edge_vec = _sub(pts_bot[j], pts_bot[i])
            out_norm = _normalize((edge_vec[1], -edge_vec[0], 0.0))
            oe = [
                self._add(f"ORIENTED_EDGE('',*,*,#{e_bot[i]},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_vert[j]},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_top[i]},.F.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_vert[i]},.F.)"),
            ]
            faces.append(self._plane_face(oe, pts_bot[i], out_norm, edge_vec))

        # Cylindrical through-holes (each split cleanly into two 180-deg half-cylinders)
        top_inner: list[list[int]] = []
        bot_inner: list[list[int]] = []
        for hx, hy, rad in holes:
            if rad <= 0.05:
                continue
            p_b0, p_b1 = (hx + rad, hy, z0), (hx - rad, hy, z0)
            p_t0, p_t1 = (hx + rad, hy, z1), (hx - rad, hy, z1)
            vb0, vb1 = self._vertex(p_b0), self._vertex(p_b1)
            vt0, vt1 = self._vertex(p_t0), self._vertex(p_t1)
            # Semicircle curves defined CCW around +Z: arc0 (b0->b1 via +Y), arc1 (b1->b0 via -Y)
            cb0 = self._circle_edge(vb0, vb1, (hx, hy, z0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), rad)
            cb1 = self._circle_edge(vb1, vb0, (hx, hy, z0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), rad)
            ct0 = self._circle_edge(vt0, vt1, (hx, hy, z1), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), rad)
            ct1 = self._circle_edge(vt1, vt0, (hx, hy, z1), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), rad)
            sv0 = self._line_edge(vb0, vt0, p_b0, p_t0)
            sv1 = self._line_edge(vb1, vt1, p_b1, p_t1)

            # Top plane (+Z): inner hole loop runs CW (.F.)
            top_inner.append([
                self._add(f"ORIENTED_EDGE('',*,*,#{ct1},.F.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{ct0},.F.)"),
            ])
            # Bottom plane (-Z): inner hole loop runs CCW around +Z = CW around -Z (.T.)
            bot_inner.append([
                self._add(f"ORIENTED_EDGE('',*,*,#{cb0},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{cb1},.T.)"),
            ])
            # Two half-cylindrical hole wall faces (normal points INWARD into hole -> same_sense=.F.)
            cyl = self._add(
                f"CYLINDRICAL_SURFACE('',#{self._axis2((hx, hy, z0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))},{_fmt(rad)})"
            )
            for cb, ct, va, vb in [(cb0, ct0, sv0, sv1), (cb1, ct1, sv1, sv0)]:
                # Viewed from inside the hole (normal inward), loop is b_end -> b_start -> t_start -> t_end
                oe_cyl = [
                    self._add(f"ORIENTED_EDGE('',*,*,#{cb},.F.)"),
                    self._add(f"ORIENTED_EDGE('',*,*,#{va},.T.)"),
                    self._add(f"ORIENTED_EDGE('',*,*,#{ct},.T.)"),
                    self._add(f"ORIENTED_EDGE('',*,*,#{vb},.F.)"),
                ]
                el_c = self._add(f"EDGE_LOOP('',({','.join(f'#{e}' for e in oe_cyl)}))")
                fb_c = self._add(f"FACE_OUTER_BOUND('',#{el_c},.T.)")
                faces.append(self._add(f"ADVANCED_FACE('',(#{fb_c}),#{cyl},.F.)"))

        # Top face (+Z, CCW outer loop)
        oe_top = [self._add(f"ORIENTED_EDGE('',*,*,#{e_top[i]},.T.)") for i in range(n)]
        faces.append(self._plane_face(oe_top, pts_top[0], (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), top_inner))
        # Bottom face (-Z, reverse outer loop)
        oe_bot = [self._add(f"ORIENTED_EDGE('',*,*,#{e_bot[i]},.F.)") for i in reversed(range(n))]
        faces.append(self._plane_face(oe_bot, pts_bot[0], (0.0, 0.0, -1.0), (1.0, 0.0, 0.0), bot_inner))

        return self._finish_solid(name, faces, rgb)

    def add_box(
        self,
        name: str,
        xf,
        u0: float,
        v0: float,
        u1: float,
        v1: float,
        z0: float,
        z1: float,
        rgb: tuple[float, float, float],
    ) -> int:
        """Watertight 8-vertex, 12-edge, 6-face MANIFOLD_SOLID_BREP box in arbitrary right-handed transform."""
        if u0 > u1:
            u0, u1 = u1, u0
        if v0 > v1:
            v0, v1 = v1, v0
        if z0 > z1:
            z0, z1 = z1, z0
        if (u1 - u0) < 1e-4 or (v1 - v0) < 1e-4 or (z1 - z0) < 1e-4:
            return -1
        # Map 8 corners; verify Jacobian determinant sign to keep outward winding for bottom-mirrored parts!
        o = xf(u0, v0, z0)
        ex = _sub(xf(u1, v0, z0), o)
        ey = _sub(xf(u0, v1, z0), o)
        ez = _sub(xf(u0, v0, z1), o)
        det = _dot(_cross(ex, ey), ez)
        if det < 0.0:
            # Flip local U so mapped frame stays right-handed
            u0, u1 = u1, u0
        pts = [
            xf(u0, v0, z0),  # 0
            xf(u1, v0, z0),  # 1
            xf(u1, v1, z0),  # 2
            xf(u0, v1, z0),  # 3
            xf(u0, v0, z1),  # 4
            xf(u1, v0, z1),  # 5
            xf(u1, v1, z1),  # 6
            xf(u0, v1, z1),  # 7
        ]
        verts = [self._vertex(p) for p in pts]
        edge_pairs = [
            (0, 1), (1, 2), (2, 3), (3, 0),  # bottom 0..3
            (4, 5), (5, 6), (6, 7), (7, 4),  # top 4..7
            (0, 4), (1, 5), (2, 6), (3, 7),  # vertical 8..11
        ]
        edges = [self._line_edge(verts[a], verts[b], pts[a], pts[b]) for a, b in edge_pairs]
        # 6 faces with guaranteed outward-pointing normals (CCW viewed from outside)
        face_defs = [
            # (list of (edge_idx, forward), origin_idx, u_to_idx, v_to_idx)
            ([(0, False), (3, False), (2, False), (1, False)], 0, 3, 1),  # bottom (-Z)
            ([(4, True), (5, True), (6, True), (7, True)], 4, 5, 7),      # top (+Z)
            ([(0, True), (9, True), (4, False), (8, False)], 0, 1, 4),    # front (-Y)
            ([(1, True), (10, True), (5, False), (9, False)], 1, 2, 5),   # right (+X)
            ([(2, True), (11, True), (6, False), (10, False)], 2, 3, 6),  # back (+Y)
            ([(3, True), (8, True), (7, False), (11, False)], 3, 0, 7),   # left (-X)
        ]
        faces = []
        for elist, oi, ui, vi in face_defs:
            oe = [
                self._add(f"ORIENTED_EDGE('',*,*,#{edges[ei]},{'.T.' if fwd else '.F.'})")
                for ei, fwd in elist
            ]
            du = _sub(pts[ui], pts[oi])
            dv = _sub(pts[vi], pts[oi])
            norm = _normalize(_cross(du, dv))
            faces.append(self._plane_face(oe, pts[oi], norm, du))
        return self._finish_solid(name, faces, rgb)

    def add_cylinder(
        self,
        name: str,
        xf,
        cu: float,
        cv: float,
        z0: float,
        z1: float,
        radius: float,
        rgb: tuple[float, float, float],
    ) -> int:
        """Watertight MANIFOLD_SOLID_BREP cylinder (2 half-cylindrical walls + 2 circular caps)."""
        if radius <= 0.05 or abs(z1 - z0) < 1e-4:
            return -1
        c0 = xf(cu, cv, z0)
        c1 = xf(cu, cv, z1)
        ax = _normalize(_sub(c1, c0))
        rx = _normalize(_sub(xf(cu + radius, cv, z0), c0))
        ry = _cross(ax, rx)
        p_b0 = (c0[0] + rx[0] * radius, c0[1] + rx[1] * radius, c0[2] + rx[2] * radius)
        p_b1 = (c0[0] - rx[0] * radius, c0[1] - rx[1] * radius, c0[2] - rx[2] * radius)
        p_t0 = (c1[0] + rx[0] * radius, c1[1] + rx[1] * radius, c1[2] + rx[2] * radius)
        p_t1 = (c1[0] - rx[0] * radius, c1[1] - rx[1] * radius, c1[2] - rx[2] * radius)
        vb0, vb1 = self._vertex(p_b0), self._vertex(p_b1)
        vt0, vt1 = self._vertex(p_t0), self._vertex(p_t1)
        neg_rx = (-rx[0], -rx[1], -rx[2])
        cb0 = self._circle_edge(vb0, vb1, c0, ax, rx, radius)
        cb1 = self._circle_edge(vb1, vb0, c0, ax, neg_rx, radius)
        ct0 = self._circle_edge(vt0, vt1, c1, ax, rx, radius)
        ct1 = self._circle_edge(vt1, vt0, c1, ax, neg_rx, radius)
        sv0 = self._line_edge(vb0, vt0, p_b0, p_t0)
        sv1 = self._line_edge(vb1, vt1, p_b1, p_t1)
        cyl = self._add(f"CYLINDRICAL_SURFACE('',#{self._axis2(c0, ax, rx)},{_fmt(radius)})")
        faces = []
        for cb, ct, va, vb in [(cb0, ct0, sv0, sv1), (cb1, ct1, sv1, sv0)]:
            oe = [
                self._add(f"ORIENTED_EDGE('',*,*,#{cb},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{vb},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{ct},.F.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{va},.F.)"),
            ]
            el = self._add(f"EDGE_LOOP('',({','.join(f'#{e}' for e in oe)}))")
            fb = self._add(f"FACE_OUTER_BOUND('',#{el},.T.)")
            faces.append(self._add(f"ADVANCED_FACE('',(#{fb}),#{cyl},.T.)"))
        # Top cap (+ax)
        oe_top = [
            self._add(f"ORIENTED_EDGE('',*,*,#{ct0},.T.)"),
            self._add(f"ORIENTED_EDGE('',*,*,#{ct1},.T.)"),
        ]
        faces.append(self._plane_face(oe_top, c1, ax, rx))
        # Bottom cap (-ax)
        oe_bot = [
            self._add(f"ORIENTED_EDGE('',*,*,#{cb1},.F.)"),
            self._add(f"ORIENTED_EDGE('',*,*,#{cb0},.F.)"),
        ]
        faces.append(self._plane_face(oe_bot, c0, (-ax[0], -ax[1], -ax[2]), rx))
        return self._finish_solid(name, faces, rgb)

    def add_xz_prism(
        self,
        name: str,
        xf,
        uz_poly: list[tuple[float, float]],
        v0: float,
        v1: float,
        rgb: tuple[float, float, float],
    ) -> int:
        """Watertight MANIFOLD_SOLID_BREP extruded from a 2D (u, z) polygon along local v in [v0, v1]."""
        poly = _clean_uz_poly_ccw(uz_poly)
        if len(poly) < 3:
            return -1
        if v0 > v1:
            v0, v1 = v1, v0
        if (v1 - v0) < 1e-4:
            return -1
        # Verify Jacobian determinant so outward winding is preserved for mirrored / bottom transforms
        o = xf(0.0, v0, 0.0)
        ex = _sub(xf(1.0, v0, 0.0), o)
        ey = _sub(xf(0.0, v1, 0.0), o)
        ez = _sub(xf(0.0, v0, 1.0), o)
        if _dot(_cross(ex, ey), ez) < 0.0:
            v0, v1 = v1, v0
            o = xf(0.0, v0, 0.0)
            ex = _sub(xf(1.0, v0, 0.0), o)
            ey = _sub(xf(0.0, v1, 0.0), o)
            ez = _sub(xf(0.0, v0, 1.0), o)

        n = len(poly)
        pts_f = [xf(u, v0, z) for u, z in poly]
        pts_b = [xf(u, v1, z) for u, z in poly]
        vf_verts = [self._vertex(p) for p in pts_f]
        vb_verts = [self._vertex(p) for p in pts_b]

        e_f = [self._line_edge(vf_verts[i], vf_verts[(i + 1) % n], pts_f[i], pts_f[(i + 1) % n]) for i in range(n)]
        e_b = [self._line_edge(vb_verts[i], vb_verts[(i + 1) % n], pts_b[i], pts_b[(i + 1) % n]) for i in range(n)]
        e_d = [self._line_edge(vf_verts[i], vb_verts[i], pts_f[i], pts_b[i]) for i in range(n)]

        faces: list[int] = []
        # Side walls (CCW viewed from outside: F_i -> B_i -> B_j -> F_j)
        for i in range(n):
            j = (i + 1) % n
            du_w = _sub(pts_b[i], pts_f[i])
            dv_w = _sub(pts_f[j], pts_f[i])
            norm = _normalize(_cross(du_w, dv_w))
            oe = [
                self._add(f"ORIENTED_EDGE('',*,*,#{e_d[i]},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_b[i]},.T.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_d[j]},.F.)"),
                self._add(f"ORIENTED_EDGE('',*,*,#{e_f[i]},.F.)"),
            ]
            faces.append(self._plane_face(oe, pts_f[i], norm, du_w))

        # Front cap (v = v0, outward normal ex x ez = -ey)
        n_front = _normalize(_cross(ex, ez))
        oe_front = [self._add(f"ORIENTED_EDGE('',*,*,#{e_f[i]},.T.)") for i in range(n)]
        faces.append(self._plane_face(oe_front, pts_f[0], n_front, _sub(pts_f[1], pts_f[0])))

        # Back cap (v = v1, outward normal +ey = -n_front)
        n_back = (-n_front[0], -n_front[1], -n_front[2])
        oe_back = [self._add(f"ORIENTED_EDGE('',*,*,#{e_b[i]},.F.)") for i in reversed(range(n))]
        faces.append(self._plane_face(oe_back, pts_b[0], n_back, _sub(pts_b[1], pts_b[0])))

        return self._finish_solid(name, faces, rgb)

    def add_profile_wall(
        self,
        name_prefix: str,
        xf,
        outer_uz: list[tuple[float, float]],
        inner_uz: list[tuple[float, float]],
        v0: float,
        v1: float,
        rgb: tuple[float, float, float],
        seg_names: list[str] | None = None,
    ) -> list[int]:
        """Extrude a hollow closed-ring thin-wall shell as mitered watertight trapezoidal prisms."""
        n = len(outer_uz)
        if n < 3 or len(inner_uz) != n:
            return []
        solids: list[int] = []
        for k in range(n):
            k1 = (k + 1) % n
            quad = [outer_uz[k], outer_uz[k1], inner_uz[k1], inner_uz[k]]
            sub = seg_names[k] if (seg_names and k < len(seg_names)) else f"WALL_{k}"
            sid = self.add_xz_prism(f"{name_prefix}_{sub}", xf, quad, v0, v1, rgb)
            if sid >= 0:
                solids.append(sid)
        return solids

    def build(self) -> str:
        items = ",".join([f"#{self.root_axis}"] + [f"#{s}" for s in self.solids])
        rep = self._add(
            f"ADVANCED_BREP_SHAPE_REPRESENTATION({_step_str(self.product_name)},({items}),#{self.geom_ctx})"
        )
        self._add(f"SHAPE_DEFINITION_REPRESENTATION(#{self.pds},#{rep})")
        if self.styles:
            style_refs = ",".join(f"#{s}" for s in self.styles)
            self._add(f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({style_refs}),#{self.geom_ctx})")
        header = [
            "ISO-10303-21;",
            "HEADER;",
            "FILE_DESCRIPTION(('AI-EDA Mechanical 3D PCB Assembly (provisional procedural solids)'),'2;1');",
            f"FILE_NAME({_step_str(self.product_name + '.step')},'2026-12-23T00:00:00',('AI-EDA'),('AI-EDA'),'AI-EDA STEP AP214','AI-EDA','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));",
            "ENDSEC;",
            "DATA;",
        ]
        footer = ["ENDSEC;", "END-ISO-10303-21;"]
        return "\n".join(header + self.entities + footer) + "\n"


# ---------------------------------------------------------------------------
# Khronos glTF 2.0 Binary (.glb) PBR Mesh Builder
# ---------------------------------------------------------------------------
class GlbBuilder:
    """Zero-dependency Khronos glTF 2.0 binary (.glb) PBR scene exporter (Y-up meters)."""

    def __init__(self, name: str, cx_mm: float, cy_mm: float, theme: str = "black"):
        self.name = name
        self.cx = cx_mm
        self.cy = cy_mm
        mask = THEMES.get(theme, THEMES["black"])
        self.materials: list[dict] = [
            {"name": "PCB_Soldermask", "pbrMetallicRoughness": {"baseColorFactor": [*mask, 1.0], "metallicFactor": 0.06, "roughnessFactor": 0.62}},
            {"name": "FR4_Core_Edge", "pbrMetallicRoughness": {"baseColorFactor": [0.36, 0.34, 0.23, 1.0], "metallicFactor": 0.02, "roughnessFactor": 0.78}},
            {"name": "ENIG_Gold", "pbrMetallicRoughness": {"baseColorFactor": [0.92, 0.74, 0.30, 1.0], "metallicFactor": 0.94, "roughnessFactor": 0.16}},
            {"name": "Tin_Silver", "pbrMetallicRoughness": {"baseColorFactor": [0.82, 0.85, 0.88, 1.0], "metallicFactor": 0.92, "roughnessFactor": 0.20}},
            {"name": "Brushed_Steel", "pbrMetallicRoughness": {"baseColorFactor": [0.74, 0.78, 0.82, 1.0], "metallicFactor": 0.88, "roughnessFactor": 0.26}},
            {"name": "Anodized_Aluminum", "pbrMetallicRoughness": {"baseColorFactor": [0.14, 0.16, 0.19, 1.0], "metallicFactor": 0.82, "roughnessFactor": 0.34}},
            {"name": "IC_Charcoal", "pbrMetallicRoughness": {"baseColorFactor": [0.12, 0.135, 0.155, 1.0], "metallicFactor": 0.06, "roughnessFactor": 0.54}},
            {"name": "BT_Substrate", "pbrMetallicRoughness": {"baseColorFactor": [0.08, 0.28, 0.20, 1.0], "metallicFactor": 0.08, "roughnessFactor": 0.42}},
            {"name": "MLCC_Tan", "pbrMetallicRoughness": {"baseColorFactor": [0.69, 0.49, 0.29, 1.0], "metallicFactor": 0.08, "roughnessFactor": 0.22}},
            {"name": "Plastic_Black", "pbrMetallicRoughness": {"baseColorFactor": [0.06, 0.07, 0.08, 1.0], "metallicFactor": 0.04, "roughnessFactor": 0.48}},
            {"name": "Plastic_Cream", "pbrMetallicRoughness": {"baseColorFactor": [0.92, 0.90, 0.84, 1.0], "metallicFactor": 0.02, "roughnessFactor": 0.46}},
            {"name": "LED_Emerald", "pbrMetallicRoughness": {"baseColorFactor": [0.14, 0.96, 0.44, 1.0], "metallicFactor": 0.05, "roughnessFactor": 0.14}, "emissiveFactor": [0.10, 0.72, 0.28]},
            {"name": "LED_Amber", "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.64, 0.10, 1.0], "metallicFactor": 0.05, "roughnessFactor": 0.14}, "emissiveFactor": [0.78, 0.45, 0.06]},
            {"name": "Copper_Trace", "pbrMetallicRoughness": {"baseColorFactor": [0.78, 0.48, 0.24, 1.0], "metallicFactor": 0.84, "roughnessFactor": 0.28}},
            {"name": "Ferrite_Dark", "pbrMetallicRoughness": {"baseColorFactor": [0.19, 0.20, 0.22, 1.0], "metallicFactor": 0.10, "roughnessFactor": 0.62}},
            {"name": "Thermal_Pad", "pbrMetallicRoughness": {"baseColorFactor": [0.48, 0.52, 0.56, 1.0], "metallicFactor": 0.02, "roughnessFactor": 0.78}},
            {"name": "USB_Blue", "pbrMetallicRoughness": {"baseColorFactor": [0.06, 0.36, 0.88, 1.0], "metallicFactor": 0.04, "roughnessFactor": 0.44}},
            {"name": "Phoenix_Green", "pbrMetallicRoughness": {"baseColorFactor": [0.176, 0.478, 0.275, 1.0], "metallicFactor": 0.03, "roughnessFactor": 0.44}},
            {"name": "Plastic_Ivory", "pbrMetallicRoughness": {"baseColorFactor": [0.94, 0.92, 0.85, 1.0], "metallicFactor": 0.02, "roughnessFactor": 0.46}},
        ]
        self.mat_idx = {m["name"]: i for i, m in enumerate(self.materials)}
        # Group geometry into named nodes -> dict[mat_name, (positions, normals, indices)]
        self.nodes: list[tuple[str, dict[str, tuple[list[float], list[float], list[int]]]]] = []
        self._node_map: dict[str, dict[str, tuple[list[float], list[float], list[int]]]] = {}

    def _bucket(self, node_name: str, mat_name: str):
        mats = self._node_map.get(node_name)
        if mats is None:
            mats = {}
            self._node_map[node_name] = mats
            self.nodes.append((node_name, mats))
        buf = mats.get(mat_name)
        if buf is None:
            buf = ([], [], [])
            mats[mat_name] = buf
        return buf

    def _to_gltf(self, p_mm: tuple[float, float, float]) -> tuple[float, float, float]:
        # Right-handed Y-up meters: X=East, Y=Up (Z_pcb), Z=South (-Y_pcb)
        return ((p_mm[0] - self.cx) * 1e-3, p_mm[2] * 1e-3, -(p_mm[1] - self.cy) * 1e-3)

    def add_tri(
        self,
        node: str,
        mat: str,
        a_mm: tuple[float, float, float],
        b_mm: tuple[float, float, float],
        c_mm: tuple[float, float, float],
    ) -> None:
        a, b, c = self._to_gltf(a_mm), self._to_gltf(b_mm), self._to_gltf(c_mm)
        n = _normalize(_cross(_sub(b, a), _sub(c, a)))
        pos, nrm, idx = self._bucket(node, mat)
        base = len(pos) // 3
        pos.extend((*a, *b, *c))
        nrm.extend((*n, *n, *n))
        idx.extend((base, base + 1, base + 2))

    def add_quad(
        self,
        node: str,
        mat: str,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
    ) -> None:
        self.add_tri(node, mat, p0, p1, p2)
        self.add_tri(node, mat, p0, p2, p3)

    def add_box(
        self,
        node: str,
        mat: str,
        xf,
        u0: float,
        v0: float,
        u1: float,
        v1: float,
        z0: float,
        z1: float,
    ) -> None:
        if u0 > u1:
            u0, u1 = u1, u0
        if v0 > v1:
            v0, v1 = v1, v0
        if z0 > z1:
            z0, z1 = z1, z0
        o = xf(u0, v0, z0)
        ex = _sub(xf(u1, v0, z0), o)
        ey = _sub(xf(u0, v1, z0), o)
        ez = _sub(xf(u0, v0, z1), o)
        if _dot(_cross(ex, ey), ez) < 0.0:
            u0, u1 = u1, u0
        p = [
            xf(u0, v0, z0), xf(u1, v0, z0), xf(u1, v1, z0), xf(u0, v1, z0),
            xf(u0, v0, z1), xf(u1, v0, z1), xf(u1, v1, z1), xf(u0, v1, z1),
        ]
        # Outward CCW faces in board right-handed coordinates (preserved by _to_gltf det=+1)
        self.add_quad(node, mat, p[4], p[5], p[6], p[7])  # top
        self.add_quad(node, mat, p[0], p[3], p[2], p[1])  # bottom
        self.add_quad(node, mat, p[0], p[1], p[5], p[4])  # front
        self.add_quad(node, mat, p[1], p[2], p[6], p[5])  # right
        self.add_quad(node, mat, p[2], p[3], p[7], p[6])  # back
        self.add_quad(node, mat, p[3], p[0], p[4], p[7])  # left

    def add_cylinder(
        self,
        node: str,
        mat: str,
        xf,
        cu: float,
        cv: float,
        z0: float,
        z1: float,
        r: float,
        segs: int = 20,
    ) -> None:
        o = xf(cu, cv, z0)
        ex = _sub(xf(cu + r, cv, z0), o)
        ey = _sub(xf(cu, cv + r, z0), o)
        ez = _sub(xf(cu, cv, z1), o)
        flip = _dot(_cross(ex, ey), ez) < 0.0
        c0, c1 = xf(cu, cv, z0), xf(cu, cv, z1)
        for i in range(segs):
            a0 = 2.0 * math.pi * i / segs
            a1 = 2.0 * math.pi * (i + 1) / segs
            if flip:
                a0, a1 = -a0, -a1
            b0 = xf(cu + math.cos(a0) * r, cv + math.sin(a0) * r, z0)
            b1 = xf(cu + math.cos(a1) * r, cv + math.sin(a1) * r, z0)
            t0 = xf(cu + math.cos(a0) * r, cv + math.sin(a0) * r, z1)
            t1 = xf(cu + math.cos(a1) * r, cv + math.sin(a1) * r, z1)
            self.add_quad(node, mat, b0, b1, t1, t0)
            self.add_tri(node, mat, c1, t0, t1)
            self.add_tri(node, mat, c0, b1, b0)

    def add_extruded_polygon(
        self,
        node: str,
        mat_face: str,
        mat_edge: str,
        poly_ccw: list[tuple[float, float]],
        z0: float,
        z1: float,
    ) -> None:
        tris = _earcut_ccw(poly_ccw)
        for ia, ib, ic in tris:
            a, b, c = poly_ccw[ia], poly_ccw[ib], poly_ccw[ic]
            self.add_tri(node, mat_face, (a[0], a[1], z1), (b[0], b[1], z1), (c[0], c[1], z1))
            self.add_tri(node, mat_face, (a[0], a[1], z0), (c[0], c[1], z0), (b[0], b[1], z0))
        n = len(poly_ccw)
        for i in range(n):
            a, b = poly_ccw[i], poly_ccw[(i + 1) % n]
            self.add_quad(
                node,
                mat_edge,
                (a[0], a[1], z0),
                (b[0], b[1], z0),
                (b[0], b[1], z1),
                (a[0], a[1], z1),
            )

    def add_xz_prism(
        self,
        node: str,
        mat: str,
        xf,
        uz_poly: list[tuple[float, float]],
        v0: float,
        v1: float,
    ) -> None:
        """Extrude a 2D (u, z) cross-section along local v in [v0, v1] with outward CCW faces."""
        poly = _clean_uz_poly_ccw(uz_poly)
        if len(poly) < 3:
            return
        if v0 > v1:
            v0, v1 = v1, v0
        if (v1 - v0) < 1e-4:
            return
        o = xf(0.0, v0, 0.0)
        ex = _sub(xf(1.0, v0, 0.0), o)
        ey = _sub(xf(0.0, v1, 0.0), o)
        ez = _sub(xf(0.0, v0, 1.0), o)
        if _dot(_cross(ex, ey), ez) < 0.0:
            v0, v1 = v1, v0
        pts_f = [xf(u, v0, z) for u, z in poly]
        pts_b = [xf(u, v1, z) for u, z in poly]
        for ia, ib, ic in _earcut_ccw(poly):
            self.add_tri(node, mat, pts_f[ia], pts_f[ib], pts_f[ic])
            self.add_tri(node, mat, pts_b[ia], pts_b[ic], pts_b[ib])
        n = len(poly)
        for i in range(n):
            j = (i + 1) % n
            self.add_quad(node, mat, pts_f[i], pts_b[i], pts_b[j], pts_f[j])

    def add_profile_wall(
        self,
        node: str,
        mat: str,
        xf,
        outer_uz: list[tuple[float, float]],
        inner_uz: list[tuple[float, float]],
        v0: float,
        v1: float,
    ) -> None:
        """Extrude a hollow closed-ring thin-wall shell as mitered trapezoidal quads."""
        n = len(outer_uz)
        if n < 3 or len(inner_uz) != n:
            return
        for k in range(n):
            k1 = (k + 1) % n
            quad = [outer_uz[k], outer_uz[k1], inner_uz[k1], inner_uz[k]]
            self.add_xz_prism(node, mat, xf, quad, v0, v1)

    def build_bytes(self) -> bytes:
        bin_chunks = bytearray()
        buffer_views: list[dict] = []
        accessors: list[dict] = []
        meshes: list[dict] = []
        gltf_nodes: list[dict] = []

        def push_bytes(raw: bytes, target: int) -> int:
            while len(bin_chunks) % 4 != 0:
                bin_chunks.append(0)
            offset = len(bin_chunks)
            bin_chunks.extend(raw)
            bv_id = len(buffer_views)
            buffer_views.append(
                {"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target}
            )
            return bv_id

        for node_name, mats in self.nodes:
            primitives = []
            for mat_name, (pos, nrm, idx) in mats.items():
                if not idx:
                    continue
                n_verts = len(pos) // 3
                xs, ys, zs = pos[0::3], pos[1::3], pos[2::3]
                p_min = [min(xs), min(ys), min(zs)]
                p_max = [max(xs), max(ys), max(zs)]

                bv_pos = push_bytes(struct.pack(f"<{len(pos)}f", *pos), 34962)
                acc_pos = len(accessors)
                accessors.append(
                    {
                        "bufferView": bv_pos,
                        "componentType": 5126,
                        "count": n_verts,
                        "type": "VEC3",
                        "min": p_min,
                        "max": p_max,
                    }
                )
                bv_nrm = push_bytes(struct.pack(f"<{len(nrm)}f", *nrm), 34962)
                acc_nrm = len(accessors)
                accessors.append(
                    {"bufferView": bv_nrm, "componentType": 5126, "count": n_verts, "type": "VEC3"}
                )
                bv_idx = push_bytes(struct.pack(f"<{len(idx)}I", *idx), 34963)
                acc_idx = len(accessors)
                accessors.append(
                    {"bufferView": bv_idx, "componentType": 5125, "count": len(idx), "type": "SCALAR"}
                )
                primitives.append(
                    {
                        "attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm},
                        "indices": acc_idx,
                        "material": self.mat_idx[mat_name],
                    }
                )
            if primitives:
                mesh_id = len(meshes)
                meshes.append({"name": node_name, "primitives": primitives})
                gltf_nodes.append({"name": node_name, "mesh": mesh_id})

        while len(bin_chunks) % 4 != 0:
            bin_chunks.append(0)

        doc = {
            "asset": {
                "version": "2.0",
                "generator": "AI-EDA Mechanical 3D Exporter (provisional procedural solids)",
            },
            "scene": 0,
            "scenes": [{"name": self.name, "nodes": list(range(len(gltf_nodes)))}],
            "nodes": gltf_nodes,
            "meshes": meshes,
            "materials": self.materials,
            "accessors": accessors,
            "bufferViews": buffer_views,
            "buffers": [{"byteLength": len(bin_chunks)}],
        }
        json_bytes = bytearray(json.dumps(doc, separators=(",", ":")).encode("utf-8"))
        while len(json_bytes) % 4 != 0:
            json_bytes.append(0x20)

        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunks)
        out = bytearray()
        out.extend(struct.pack("<4sII", b"glTF", 2, total_len))
        out.extend(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        out.extend(json_bytes)
        out.extend(struct.pack("<II", len(bin_chunks), 0x004E4942))
        out.extend(bin_chunks)
        return bytes(out)


# ---------------------------------------------------------------------------
# Unified Component & Assembly Emitter (drives BOTH STEP AP214 & glTF 2.0)
# ---------------------------------------------------------------------------
def _emit_component(
    step: StepAP214Builder | None,
    glb: GlbBuilder | None,
    part: dict,
    board_thick_mm: float,
    heatsink: bool,
    bracket: bool,
    bounds_out: list[float] | None = None,
) -> None:
    cls = _classify_part(part)
    pid = str(part["id"])
    mpn = str(part.get("mpn") or "")
    label = f"{pid} ({mpn})"
    pkg = part.get("package") or {}
    bw = _mm((pkg.get("body") or [1200, 900])[0])
    bh = _mm((pkg.get("body") or [1200, 900])[1])
    ht = _mm(pkg.get("height") or 900)
    xf, xfp, side, _ = _part_transform(part, board_thick_mm)
    ax, ay = _mm(part["at"][0]), _mm(part["at"][1])
    sites = pkg.get("sites") or []
    lands = pkg.get("lands") or {}

    def _track_xy(fn, u0: float, v0: float, u1: float, v1: float) -> None:
        if bounds_out is None:
            return
        for u in (u0, u1):
            for v in (v0, v1):
                wx, wy, _ = fn(u, v, 0.0)
                if wx < bounds_out[0]:
                    bounds_out[0] = wx
                if wy < bounds_out[1]:
                    bounds_out[1] = wy
                if wx > bounds_out[2]:
                    bounds_out[2] = wx
                if wy > bounds_out[3]:
                    bounds_out[3] = wy

    def box(sub: str, mat: str, rgb: tuple[float, float, float], u0, v0, u1, v1, z0, z1, use_pin_xf=False):
        fn = xfp if use_pin_xf else xf
        _track_xy(fn, u0, v0, u1, v1)
        if step is not None:
            step.add_box(f"{label}_{sub}" if sub else label, fn, u0, v0, u1, v1, z0, z1, rgb)
        if glb is not None:
            glb.add_box(pid, mat, fn, u0, v0, u1, v1, z0, z1)

    def cyl(sub: str, mat: str, rgb: tuple[float, float, float], cu, cv, z0, z1, r, use_pin_xf=False):
        fn = xfp if use_pin_xf else xf
        _track_xy(fn, cu - r, cv - r, cu + r, cv + r)
        if step is not None:
            step.add_cylinder(f"{label}_{sub}" if sub else label, fn, cu, cv, z0, z1, r, rgb)
        if glb is not None:
            glb.add_cylinder(pid, mat, fn, cu, cv, z0, z1, r)

    def xz_prism(sub: str, mat: str, rgb: tuple[float, float, float], uz_poly: list[tuple[float, float]], v0: float, v1: float, use_pin_xf=False):
        if not uz_poly:
            return
        fn = xfp if use_pin_xf else xf
        u_lo = min(p[0] for p in uz_poly)
        u_hi = max(p[0] for p in uz_poly)
        _track_xy(fn, u_lo, v0, u_hi, v1)
        if step is not None:
            step.add_xz_prism(f"{label}_{sub}" if sub else label, fn, uz_poly, v0, v1, rgb)
        if glb is not None:
            glb.add_xz_prism(pid, mat, fn, uz_poly, v0, v1)

    def profile_wall(
        sub_prefix: str,
        mat: str,
        rgb: tuple[float, float, float],
        outer_uz: list[tuple[float, float]],
        inner_uz: list[tuple[float, float]],
        v0: float,
        v1: float,
        seg_names: list[str] | None = None,
        use_pin_xf=False,
    ):
        if not outer_uz:
            return
        fn = xfp if use_pin_xf else xf
        u_lo = min(p[0] for p in outer_uz)
        u_hi = max(p[0] for p in outer_uz)
        _track_xy(fn, u_lo, v0, u_hi, v1)
        if step is not None:
            prefix = f"{label}_{sub_prefix}" if sub_prefix else label
            step.add_profile_wall(prefix, fn, outer_uz, inner_uz, v0, v1, rgb, seg_names=seg_names)
        if glb is not None:
            glb.add_profile_wall(pid, mat, fn, outer_uz, inner_uz, v0, v1)

    C_IC = (0.12, 0.135, 0.155)
    C_BT = (0.08, 0.28, 0.20)
    C_GOLD = (0.92, 0.74, 0.30)
    C_TIN = (0.82, 0.85, 0.88)
    C_STEEL = (0.74, 0.78, 0.82)
    C_ALU = (0.15, 0.17, 0.20)
    C_TAN = (0.69, 0.49, 0.29)
    C_FER = (0.19, 0.20, 0.22)
    C_BLK = (0.06, 0.07, 0.08)
    C_CRM = (0.92, 0.90, 0.84)
    C_IVORY = (0.94, 0.92, 0.85)
    C_PHX = (0.176, 0.478, 0.275)  # Industrial Phoenix green (#2d7a46)
    C_GRN = (0.14, 0.96, 0.44)
    C_AMB = (1.0, 0.64, 0.10)

    if cls == "edge":
        # Export gleaming ENIG gold fingers in glTF; keep STEP concise with one finger bar per group
        for s in sites:
            u, v = _mm(s[3][0]), _mm(s[3][1])
            ld = lands.get(s[4]) or {}
            pw = _mm((ld.get("size") or [600, 3800])[0]) * 0.94
            ph = _mm((ld.get("size") or [600, 3800])[1]) * 0.98
            if glb is not None:
                glb.add_box(pid, "ENIG_Gold", xfp, u - pw / 2, v - ph / 2, u + pw / 2, v + ph / 2, 0.0, 0.08)
        if step is not None:
            step.add_box(f"{label}_FINGERS", xf, -bw / 2, -bh / 2, bw / 2, bh / 2, 0.0, 0.08, C_GOLD)
        _track_xy(xf, -bw / 2, -bh / 2, bw / 2, bh / 2)
        return

    if cls == "bga":
        ball_z, sub_z = 0.34, 0.42
        die_z = max(0.95, ht - ball_z - sub_z)
        z_top = ball_z + sub_z + die_z
        is_ihs = bool(re.search(r"BCM27|SOC_IHS", mpn + " " + str(pkg.get("kind") or ""), re.I))
        box("SUBSTRATE", "BT_Substrate", C_BT, -bw * 0.485, -bh * 0.485, bw * 0.485, bh * 0.485, ball_z, ball_z + sub_z)
        if is_ihs:
            box("IHS_BASE", "Brushed_Steel", C_STEEL, -bw * 0.45, -bh * 0.45, bw * 0.45, bh * 0.45, ball_z + sub_z, ball_z + sub_z + 0.42)
            box("IHS_LID", "Tin_Silver", C_TIN, -bw * 0.40, -bh * 0.40, bw * 0.40, bh * 0.40, ball_z + sub_z + 0.42, z_top + 0.45)
        else:
            box("DIE", "IC_Charcoal", C_IC, -bw * 0.43, -bh * 0.43, bw * 0.43, bh * 0.43, ball_z + sub_z, z_top)
        if glb is not None:
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                if abs(u) > bw * 0.36 or abs(v) > bh * 0.36:
                    glb.add_cylinder(pid, "Tin_Silver", xfp, u, v, 0.0, ball_z, 0.21, segs=8)
        if heatsink and not is_ihs and bw >= 12.0:
            pad_h, base_h, fin_h = 0.35, 1.75, 5.8
            hw, hh = bw * 0.96, bh * 0.96
            z0, z1, z2, z3 = z_top, z_top + pad_h, z_top + pad_h + base_h, z_top + pad_h + base_h + fin_h
            box("TIM", "Thermal_Pad", (0.48, 0.52, 0.56), -bw * 0.40, -bh * 0.40, bw * 0.40, bh * 0.40, z0, z1)
            box("HS_BASE", "Anodized_Aluminum", C_ALU, -hw / 2, -hh / 2, hw / 2, hh / 2, z1, z2)
            n_fins, fin_t, span = 10, 0.58, hh * 0.90
            for k in range(n_fins):
                fv = -span / 2 + k * (span / (n_fins - 1))
                box(f"HS_FIN{k}", "Anodized_Aluminum", C_ALU, -hw * 0.48, fv - fin_t / 2, hw * 0.48, fv + fin_t / 2, z2, z3)
        return

    if cls == "dram":
        box("SUB", "BT_Substrate", C_BT, -bw * 0.47, -bh * 0.47, bw * 0.47, bh * 0.47, 0.16, 0.38)
        box("BODY", "IC_Charcoal", C_IC, -bw * 0.45, -bh * 0.45, bw * 0.45, bh * 0.45, 0.38, max(1.1, ht))
        return

    if cls == "usba_dual":
        H = max(14.5, ht)
        wall = 0.62
        vf, vr = -bh / 2, bh / 2
        z_div0, z_div1 = H * 0.44, H * 0.56
        is_usb3 = bool(re.search(r"USB3", mpn + " " + pid + " " + str(pkg.get("kind") or ""), re.I))
        t_mat, t_rgb = ("USB_Blue", (0.05, 0.42, 0.92)) if is_usb3 else ("Plastic_Black", C_BLK)
        # True 5-wall hollow stainless cage + center septum + slim recessed tongues
        box("SHIELD_L", "Brushed_Steel", C_STEEL, -bw / 2, vf, -bw / 2 + wall, vr, 0.05, H)
        box("SHIELD_R", "Brushed_Steel", C_STEEL, bw / 2 - wall, vf, bw / 2, vr, 0.05, H)
        box("SHIELD_B", "Brushed_Steel", C_STEEL, -bw / 2, vr - wall, bw / 2, vr, 0.05, H)
        box("SHIELD_T", "Brushed_Steel", C_STEEL, -bw / 2, vf, bw / 2, vr, H - wall, H)
        box("SHIELD_BOT", "Brushed_Steel", C_STEEL, -bw / 2, vf, bw / 2, vr, 0.05, 0.95)
        box("DIVIDER", "Brushed_Steel", C_STEEL, -bw / 2 + wall, vf, bw / 2 - wall, vr, z_div0, z_div1)
        for tag, z_hi in [("LO", z_div0), ("HI", H - wall)]:
            tz1 = z_hi - 0.55
            tz0 = tz1 - 1.45
            box(f"TONGUE_{tag}", t_mat, t_rgb, -bw * 0.41, vf + 1.15, bw * 0.41, vr - 2.0, tz0, tz1)
        return

    if cls == "fpc_zif":
        H = max(2.6, ht)
        max_pin_v = max((_mm(s[3][1]) for s in sites), default=bh * 0.32)
        vf, vr = -bh * 0.47, min(bh * 0.26, max_pin_v - 0.42)
        box("BODY", "Plastic_Cream", C_CRM, -bw * 0.49, vf, bw * 0.49, vr, 0.05, H * 0.76)
        box("LATCH", "Plastic_Black", C_BLK, -bw * 0.43, vf + 1.35, bw * 0.43, vr + 0.12, H * 0.74, H)
        return

    if cls == "rf_can":
        H = max(2.0, ht)
        box("CAN_BASE", "Brushed_Steel", C_STEEL, -bw * 0.48, -bh * 0.48, bw * 0.48, bh * 0.48, 0.06, H * 0.78)
        box("CAN_LID", "Tin_Silver", C_TIN, -bw * 0.44, -bh * 0.44, bw * 0.44, bh * 0.44, H * 0.78, H)
        return

    if cls == "microsd":
        H = max(1.8, ht)
        wall = 0.45
        pin_vs = [_mm(s[3][1]) for s in sites]
        max_pin_v = max(pin_vs, default=0.0)
        vf = -bh * 0.48
        vr = min(bh * 0.44, max_pin_v - 0.55) if (pin_vs and max_pin_v > bh * 0.22) else bh * 0.48
        # True 4-wall hollow brushed stainless-steel stamped cage with push-push card slot opening
        box("CAGE_ROOF", "Brushed_Steel", C_STEEL, -bw * 0.48, vf, bw * 0.48, vr, H - 0.28, H)
        box("CAGE_L", "Brushed_Steel", C_STEEL, -bw * 0.48, vf, -bw * 0.48 + wall, vr, 0.05, H - 0.28)
        box("CAGE_R", "Brushed_Steel", C_STEEL, bw * 0.48 - wall, vf, bw * 0.48, vr, 0.05, H - 0.28)
        box("CAGE_REAR", "Brushed_Steel", C_STEEL, -bw * 0.48, vr - wall, bw * 0.48, vr, 0.05, H - 0.28)
        box("FRONT_LIP", "Brushed_Steel", C_STEEL, -bw * 0.48 + wall, vf, bw * 0.48 - wall, vf + min(1.3, (vr - vf) * 0.2), 0.05, 0.22)
        # Raised stamped top cover plate & dark recessed interior slot cavity
        box("STAMP_TOP", "Tin_Silver", C_TIN, -bw * 0.34, vf + 1.5, bw * 0.34, vr - 1.1, H, H + 0.12)
        box("SLOT_CAV", "Plastic_Black", C_BLK, -bw * 0.44, vr - wall - 0.9, bw * 0.44, vr - wall, 0.20, H - 0.30)
        if glb is not None:
            for k in range(8):
                ku = -bw * 0.32 + k * (bw * 0.64 / 7.0)
                glb.add_box(pid, "ENIG_Gold", xf, ku - 0.15, vf + 0.45, ku + 0.15, vf + 1.9, 0.22, 0.48)
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                glb.add_box(pid, "ENIG_Gold", xfp, u - 0.18, v - 0.35, u + 0.18, v + 0.35, 0.0, 0.35)
        return

    if cls == "phoenix_term":
        # Phoenix 3.5 mm Screw/Pluggable Terminal Block (#2d7a46 green housing, recessed dark wire ports, slotted screws on top)
        H = max(7.5, ht)
        pin_coords = sorted((_mm(s[3][0]), _mm(s[3][1])) for s in sites)
        if not pin_coords:
            pin_coords = [(-1.75, 0.0), (1.75, 0.0)]
        us = [p[0] for p in pin_coords]
        pitch = min((us[i + 1] - us[i] for i in range(len(us) - 1) if us[i + 1] - us[i] > 0.5), default=3.5)
        v_scr = sum(p[1] for p in pin_coords) / len(pin_coords)
        v_scr = max(-bh * 0.12, min(bh * 0.18, v_scr))
        vf, vr = -bh / 2.0, bh / 2.0
        v_cav = -bh * 0.16
        z_port_lo = 1.15
        z_deck = max(H - 1.35, H * 0.78)
        z_port_hi = min(H * 0.62, z_deck - 0.65)
        bay_half = min(pitch * 0.34, 1.15)
        well_r = min(pitch * 0.35, 1.20)
        r_scr = min(well_r - 0.12, 1.02)

        # Lower base floor, solid rear body, and upper front brow above wire ports
        box("BASE", "Phoenix_Green", C_PHX, -bw / 2.0, vf, bw / 2.0, vr, 0.05, z_port_lo)
        box("REAR_BODY", "Phoenix_Green", C_PHX, -bw / 2.0, v_cav, bw / 2.0, vr, z_port_lo, z_deck)
        box("FRONT_BROW", "Phoenix_Green", C_PHX, -bw / 2.0, vf, bw / 2.0, v_cav, z_port_hi, z_deck)
        # Top turret front & rear rails framing recessed screw wells
        if v_scr - well_r > vf + 0.15:
            box("TOP_RAIL_F", "Phoenix_Green", C_PHX, -bw / 2.0, vf, bw / 2.0, v_scr - well_r, z_deck, H)
        if vr > v_scr + well_r + 0.15:
            box("TOP_RAIL_R", "Phoenix_Green", C_PHX, -bw / 2.0, v_scr + well_r, bw / 2.0, vr, z_deck, H)

        # Side walls & inter-pin partitions for both front wire ports and top screw wells
        div_spans_port: list[tuple[float, float]] = []
        div_spans_top: list[tuple[float, float]] = []
        cur_p, cur_t = -bw / 2.0, -bw / 2.0
        for u_pin in us:
            if u_pin - bay_half > cur_p + 0.08:
                div_spans_port.append((cur_p, u_pin - bay_half))
            cur_p = u_pin + bay_half
            if u_pin - well_r > cur_t + 0.08:
                div_spans_top.append((cur_t, u_pin - well_r))
            cur_t = u_pin + well_r
        if bw / 2.0 > cur_p + 0.08:
            div_spans_port.append((cur_p, bw / 2.0))
        if bw / 2.0 > cur_t + 0.08:
            div_spans_top.append((cur_t, bw / 2.0))

        for k, (ua, ub) in enumerate(div_spans_port):
            box(f"PORT_DIV{k}", "Phoenix_Green", C_PHX, ua, vf, ub, v_cav, z_port_lo, z_port_hi)
        for k, (ua, ub) in enumerate(div_spans_top):
            box(f"TOP_DIV{k}", "Phoenix_Green", C_PHX, ua, v_scr - well_r, ub, v_scr + well_r, z_deck, H)

        # Per-pin dark recessed wire-entry ports, brass/tin clamp cage, and metallic slotted screw heads
        for k, (u_pin, v_pin) in enumerate(pin_coords):
            box(f"PORT_CAV{k}", "Plastic_Black", C_BLK, u_pin - bay_half, v_cav - 0.55, u_pin + bay_half, v_cav, z_port_lo, z_port_hi)
            box(f"CLAMP_LO{k}", "Tin_Silver", C_TIN, u_pin - bay_half * 0.74, vf + 0.55, u_pin + bay_half * 0.74, v_cav - 0.55, z_port_lo + 0.12, z_port_lo + 0.68)
            box(f"CLAMP_HI{k}", "Tin_Silver", C_TIN, u_pin - bay_half * 0.74, vf + 0.55, u_pin + bay_half * 0.74, v_cav - 0.55, z_port_hi - 0.68, z_port_hi - 0.12)
            # Recessed metallic slotted screw head inside top well (lower cylinder + split slotted cap halves)
            z_slot_bot = H - 0.62
            z_scr_top = H - 0.22
            cyl(f"SCREW_BASE{k}", "Brushed_Steel", C_STEEL, u_pin, v_scr, z_deck - 0.05, z_slot_bot, r_scr)
            half_w = r_scr * 0.76
            slot_half = 0.17
            box(f"SCREW_L{k}", "Tin_Silver", C_TIN, u_pin - half_w, v_scr - half_w, u_pin - slot_half, v_scr + half_w, z_slot_bot, z_scr_top)
            box(f"SCREW_R{k}", "Tin_Silver", C_TIN, u_pin + slot_half, v_scr - half_w, u_pin + half_w, v_scr + half_w, z_slot_bot, z_scr_top)
            box(f"SCREW_SLOT{k}", "Plastic_Black", C_BLK, u_pin - slot_half, v_scr - half_w * 0.92, u_pin + slot_half, v_scr + half_w * 0.92, z_slot_bot, z_slot_bot + 0.10)
            if glb is not None:
                glb.add_cylinder(pid, "Tin_Silver", xfp, u_pin, v_pin, 0.0, 0.35, 0.45, segs=10)
        return

    if cls == "jst_xh":
        kind_u = str(pkg.get("kind") or "").upper()
        mpn_u = mpn.upper()
        is_ra = bool(
            re.search(r"(?:^|[_-])RA(?:$|[_-])|RIGHT[_-]?ANGLE", kind_u)
            or re.match(r"^S\d+B-XH", mpn_u)
        )
        pin_half = 0.32  # 0.64 mm square datasheet post
        out_x = bw / 2.0
        out_y = bh / 2.0

        if is_ra:
            # Right-Angle Side-Entry JST-XH (e.g. S4B-XH-A): ivory nylon 4-wall horizontal shroud open at -v
            # with top latch keying slot, horizontal square gold posts, and rear 90-deg bent tail leads
            H = max(4.2, ht)
            wall = min(0.80, bw * 0.10, H * 0.16)
            vf = -out_y
            max_pin_v = max((_mm(s[3][1]) for s in sites), default=bh * 0.30)
            v_back_out = min(out_y, max(vf + bh * 0.55, max_pin_v - 0.55))
            v_back_in = max(vf + 1.8, v_back_out - 1.35)
            z_bot = 0.05
            z_floor = z_bot + wall
            z_roof = max(z_floor + 1.4, H - wall)
            slot_half = min(max(1.2, (out_x - wall) * 0.36), 2.35)
            slot_d = min(2.4, max(0.8, (v_back_in - vf) * 0.34))

            # 4-wall hollow horizontal shroud (front -v completely open for horizontal XHP plug!)
            box("BASE", "Plastic_Ivory", C_IVORY, -out_x, vf, out_x, v_back_out, z_bot, z_floor)
            box("WALL_L", "Plastic_Ivory", C_IVORY, -out_x, vf, -out_x + wall, v_back_out, z_floor, z_roof)
            box("WALL_R", "Plastic_Ivory", C_IVORY, out_x - wall, vf, out_x, v_back_out, z_floor, z_roof)
            box("WALL_BACK", "Plastic_Ivory", C_IVORY, -out_x + wall, v_back_in, out_x - wall, v_back_out, z_floor, z_roof)
            # Top roof with iconic front center latch/keying cutout
            box("TOP_REAR", "Plastic_Ivory", C_IVORY, -out_x, vf + slot_d, out_x, v_back_out, z_roof, H)
            if -slot_half > -out_x + wall * 0.5:
                box("TOP_FL", "Plastic_Ivory", C_IVORY, -out_x, vf, -slot_half, vf + slot_d, z_roof, H)
            if out_x - wall * 0.5 > slot_half:
                box("TOP_FR", "Plastic_Ivory", C_IVORY, slot_half, vf, out_x, vf + slot_d, z_roof, H)
            # Molded rear side support cheeks framing the bent pins (strictly within [-out_y, +out_y])
            v_leg_end = min(out_y, max(v_back_out + 0.25, max_pin_v + 0.65))
            if v_leg_end > v_back_out + 0.10:
                box("LEG_L", "Plastic_Ivory", C_IVORY, -out_x, v_back_out, -out_x + wall, v_leg_end, z_bot, min(z_roof, z_floor + 1.2))
                box("LEG_R", "Plastic_Ivory", C_IVORY, out_x - wall, v_back_out, out_x, v_leg_end, z_bot, min(z_roof, z_floor + 1.2))

            # Horizontal gleaming gold square contact posts projecting forward into the open horizontal cavity
            z_pin = z_floor + (z_roof - z_floor) * 0.48
            v_pin_tip = min(v_back_in - 0.5, vf + 1.15)
            for k, s in enumerate(sites):
                u, vp = _mm(s[3][0]), _mm(s[3][1])
                box(
                    f"PIN{k}",
                    "ENIG_Gold",
                    C_GOLD,
                    u - pin_half,
                    v_pin_tip,
                    u + pin_half,
                    v_back_in,
                    z_pin - pin_half,
                    z_pin + pin_half,
                    use_pin_xf=True,
                )
                if glb is not None:
                    # 90-degree bent tinned tail lead from rear shroud wall down into rear PTH pad
                    v_tail = min(out_y - pin_half, max(v_back_out + 0.15, vp))
                    glb.add_box(
                        pid,
                        "Tin_Silver",
                        xfp,
                        u - pin_half,
                        v_back_out - 0.08,
                        u + pin_half,
                        v_tail + pin_half,
                        z_pin - pin_half,
                        z_pin + pin_half,
                    )
                    glb.add_box(
                        pid,
                        "Tin_Silver",
                        xfp,
                        u - pin_half,
                        v_tail - pin_half,
                        u + pin_half,
                        v_tail + pin_half,
                        0.0,
                        z_pin + pin_half,
                    )
            return

        # Vertical Top-Entry JST-XH Shrouded Header: off-white/ivory nylon 4-wall hollow cavity + front keying slot + gold vertical pins
        H = max(5.8, ht)
        wall = 0.72
        max_u = max((abs(_mm(s[3][0])) for s in sites), default=bw * 0.35)
        max_v = max((abs(_mm(s[3][1])) for s in sites), default=0.0)
        in_x = max_u + pin_half + 0.55
        in_y = max_v + pin_half + 0.55
        rib_t = min(0.32, max(0.0, out_y - (in_y + wall)))
        rear_y = out_y - rib_t
        z_base = 1.35
        z_sill = 2.25
        slot_half = min(max(1.2, (out_x - wall) * 0.38), 2.35)

        # Base floor + hollow perimeter walls (Left, Right, Rear inset for flush ribs, Front with keying slot!)
        box("BASE", "Plastic_Ivory", C_IVORY, -out_x, -out_y, out_x, rear_y, 0.05, z_base)
        box("WALL_L", "Plastic_Ivory", C_IVORY, -out_x, -out_y, -out_x + wall, rear_y, z_base, H)
        box("WALL_R", "Plastic_Ivory", C_IVORY, out_x - wall, -out_y, out_x, rear_y, z_base, H)
        box("WALL_REAR", "Plastic_Ivory", C_IVORY, -out_x, rear_y - wall, out_x, rear_y, z_base, H)
        box("FRONT_SILL", "Plastic_Ivory", C_IVORY, -out_x, -out_y, out_x, -out_y + wall, z_base, z_sill)
        if -slot_half > -out_x + wall * 0.5:
            box("FRONT_L", "Plastic_Ivory", C_IVORY, -out_x, -out_y, -slot_half, -out_y + wall, z_sill, H)
        if out_x - wall * 0.5 > slot_half:
            box("FRONT_R", "Plastic_Ivory", C_IVORY, slot_half, -out_y, out_x, -out_y + wall, z_sill, H)
        # Rear outer stiffening ribs characteristic of JST-XH (kept strictly inside [-bh/2, +bh/2])
        if rib_t >= 0.08:
            for sx in (-1.0, 1.0):
                rx = sx * (out_x * 0.55)
                box(f"RIB_{'L' if sx < 0 else 'R'}", "Plastic_Ivory", C_IVORY, rx - 0.35, rear_y, rx + 0.35, out_y, z_base, H - 0.35)
        # Gleaming gold vertical square contact posts seated cleanly on the base at exact pad coordinates
        for k, s in enumerate(sites):
            u, v = _mm(s[3][0]), _mm(s[3][1])
            box(f"PIN{k}", "ENIG_Gold", C_GOLD, u - pin_half, v - pin_half, u + pin_half, v + pin_half, 0.25, H - 0.90, use_pin_xf=True)
        return

    if cls == "hat_40p":
        H = max(7.2, ht)
        wall, pin_half, clear = 0.60, 0.30, 0.48
        max_u = max((abs(_mm(s[3][0])) for s in sites), default=bw * 0.42)
        max_v = max((abs(_mm(s[3][1])) for s in sites), default=bh * 0.28)
        in_x, in_y = max_u + pin_half + clear, max_v + pin_half + clear
        out_x, out_y = max(bw * 0.49, in_x + wall), max(bh * 0.49, in_y + wall)
        # Base + 4-wall hollow perimeter shroud enclosing ALL pins with guaranteed clearance!
        box("BASE", "Plastic_Black", C_BLK, -out_x, -out_y, out_x, out_y, 0.05, 2.2)
        box("WALL_L", "Plastic_Black", C_BLK, -out_x, -out_y, -in_x, out_y, 2.2, H * 0.86)
        box("WALL_R", "Plastic_Black", C_BLK, in_x, -out_y, out_x, out_y, 2.2, H * 0.86)
        box("WALL_B", "Plastic_Black", C_BLK, -out_x, in_y, out_x, out_y, 2.2, H * 0.86)
        box("WALL_FL", "Plastic_Black", C_BLK, -out_x, -out_y, -2.4, -in_y, 2.2, H * 0.86)
        box("WALL_FR", "Plastic_Black", C_BLK, 2.4, -out_y, out_x, -in_y, 2.2, H * 0.86)
        if glb is not None:
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                glb.add_box(pid, "ENIG_Gold", xfp, u - pin_half, v - pin_half, u + pin_half, v + pin_half, 2.0, H)
        return

    if cls == "tact_btn":
        kind_u = str(pkg.get("kind") or "").upper()
        raw_axis = (pkg.get("source") or {}).get("actuation_axis")
        if isinstance(raw_axis, str) and raw_axis.lower() in ("+z", "-z", "+x", "-x", "+y", "-y"):
            axis = raw_axis.lower()
        elif re.search(r"(?:^|[_-])(?:RA|SIDE)(?:$|[_-])|RIGHT[_-]?ANGLE", kind_u):
            axis = "-x"
        else:
            axis = "+z"
        white_cap = bool(re.search(r"WHITE|IVORY|WHT", mpn + " " + pid, re.I))
        cap_mat, cap_rgb = ("Plastic_Ivory", C_IVORY) if white_cap else ("Plastic_Black", C_BLK)
        if axis in ("-x", "+x", "-y", "+y"):
            H = max(0.8, ht)
            if axis in ("-x", "+x"):
                depth, width = bw, bh
            else:
                depth, width = bh, bw

            def _map_st(s: float, t: float) -> tuple[float, float]:
                if axis == "-x":
                    return (s, t)
                if axis == "+x":
                    return (-s, -t)
                if axis == "-y":
                    return (-t, s)
                return (t, -s)

            def _inv_st(u: float, v: float) -> tuple[float, float]:
                if axis == "-x":
                    return (u, v)
                if axis == "+x":
                    return (-u, -v)
                if axis == "-y":
                    return (v, -u)
                return (-v, u)

            def box_st(sub: str, mat: str, rgb: tuple[float, float, float], s0, t0, s1, t1, z0, z1):
                p0 = _map_st(s0, t0)
                p1 = _map_st(s1, t1)
                box(sub, mat, rgb, min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1]), z0, z1)

            recess = min(0.95, depth * 0.30)
            rear_trim = min(0.10, depth * 0.05)
            s_body0 = -depth / 2.0 + recess
            s_body1 = depth / 2.0 - rear_trim
            t_body = width * 0.46
            t_outer = width * 0.50
            z_body0 = min(0.06, H * 0.08)
            z_body1 = H * 0.78
            # 1. Rear molded plastic housing recessed along actuation axis for the side actuator
            box_st("HOUSING", "Plastic_Black", C_BLK, s_body0, -t_body, s_body1, t_body, z_body0, z_body1)
            # 2. Stamped stainless steel top cover + folded side bracket flanges (strictly within envelope)
            box_st("SHIELD_TOP", "Brushed_Steel", C_STEEL, s_body0, -t_outer, s_body1, t_outer, z_body1, H)
            box_st("SHIELD_L", "Brushed_Steel", C_STEEL, s_body0, -t_outer, s_body1, -t_body, 0.02, z_body1)
            box_st("SHIELD_R", "Brushed_Steel", C_STEEL, s_body0, t_body, s_body1, t_outer, 0.02, z_body1)
            # 3. Horizontal side-actuated plunger cap extending flush to the declared actuation face
            cap_len = min(1.05, depth * 0.35)
            cap_half_t = min(width * 0.26, 0.85)
            cap_z0 = max(0.55, H * 0.24)
            cap_z1 = min(H - 0.45, H * 0.80)
            if cap_z1 <= cap_z0 + 0.10:
                cap_z0, cap_z1 = H * 0.20, H * 0.82
            box_st("CAP_SIDE", cap_mat, cap_rgb, -depth / 2.0, -cap_half_t, -depth / 2.0 + cap_len, cap_half_t, cap_z0, cap_z1)
            # 4. GLB gull-wing tinned solder leads connecting pad sites into the switch body
            if glb is not None:
                half_u, half_v = bw / 2.0, bh / 2.0
                for s in sites:
                    u, v = _mm(s[3][0]), _mm(s[3][1])
                    sc, tc = _inv_st(u, v)
                    if abs(tc) >= t_body * 0.6:
                        sa = max(s_body0 + 0.15, min(s_body1 - 0.15, sc))
                        ta = -t_body if tc < 0.0 else t_body
                    else:
                        sa = s_body1 - 0.10 if sc >= s_body0 else s_body0
                        ta = max(-t_body * 0.8, min(t_body * 0.8, tc))
                    ua, va = _map_st(sa, ta)
                    fu0 = max(-half_u, min(u, ua) - 0.20)
                    fu1 = min(half_u, max(u, ua) + 0.20)
                    fv0 = max(-half_v, min(v, va) - 0.20)
                    fv1 = min(half_v, max(v, va) + 0.20)
                    glb.add_box(pid, "Tin_Silver", xfp, fu0, fv0, fu1, fv1, 0.0, min(0.24, H * 0.20))
                    ru0 = max(-half_u, ua - 0.18)
                    ru1 = min(half_u, ua + 0.18)
                    rv0 = max(-half_v, va - 0.18)
                    rv1 = min(half_v, va + 0.18)
                    glb.add_box(pid, "Tin_Silver", xfp, ru0, rv0, ru1, rv1, 0.0, min(0.42, z_body1 * 0.45))
            return

        H = max(2.6, ht)
        cw = min(bw * 0.82, max(bw - 1.2, bw * 0.72))
        ch = min(bh * 0.86, max(bh - 0.8, bh * 0.76))
        z_base = min(H * 0.50, 2.2)
        z_bezel = min(H * 0.66, z_base + 0.62)
        # Dark molded base housing + silver metallic stamped bezel frame + 4 corner bosses + cylindrical actuator
        box("HOUSING", "Plastic_Black", C_BLK, -cw / 2.0, -ch / 2.0, cw / 2.0, ch / 2.0, 0.06, z_base)
        box("BEZEL", "Brushed_Steel", C_STEEL, -cw * 0.49, -ch * 0.49, cw * 0.49, ch * 0.49, z_base, z_bezel)
        for sx in (-1.0, 1.0):
            box(f"CRIMP_{'L' if sx < 0 else 'R'}", "Brushed_Steel", C_STEEL, sx * (cw * 0.49) - 0.14, -ch * 0.22, sx * (cw * 0.49) + 0.14, ch * 0.22, 0.45, z_bezel)
            for sy in (-1.0, 1.0):
                cyl(f"BOSS_{'L' if sx < 0 else 'R'}{'B' if sy < 0 else 'T'}", "Plastic_Black", C_BLK, sx * cw * 0.37, sy * ch * 0.37, z_bezel, z_bezel + 0.16, min(cw, ch) * 0.07)
        cyl("CAP", cap_mat, cap_rgb, 0.0, 0.0, z_bezel, H, min(cw, ch) * 0.28)
        if glb is not None:
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                bu = (1.0 if u >= 0 else -1.0) * cw * 0.48
                glb.add_box(pid, "Tin_Silver", xfp, min(bu, u) - 0.20, v - 0.22, max(bu, u) + 0.20, v + 0.22, 0.0, 0.36)
        return

    if cls == "rj45":
        H = max(9.5, ht)
        overhang = (ax - bh / 2 + 0.25) if (bracket and int(part.get("rot", 0)) == 270 and 0 < ax - bh / 2 < 4.5) else 0.0
        vf, vr = -bh / 2 - overhang, bh / 2
        wall, f_thick = 0.68, 0.52
        mw, kw, lw = min(bw * 0.76, 11.8), 6.4, 3.6
        z_floor, z_top = 0.80, H - wall
        z_main = z_floor + (z_top - z_floor) * 0.66
        z_mid = z_main + (z_top - z_main) * 0.48
        # True 5-wall hollow stainless MagJack + stepped 8P8C faceplate + deep rear backplate
        box("SHIELD_L", "Brushed_Steel", C_STEEL, -bw / 2, vf, -bw / 2 + wall, vr, 0.05, H)
        box("SHIELD_R", "Brushed_Steel", C_STEEL, bw / 2 - wall, vf, bw / 2, vr, 0.05, H)
        box("SHIELD_B", "Brushed_Steel", C_STEEL, -bw / 2, vr - wall, bw / 2, vr, 0.05, H)
        box("SHIELD_T", "Brushed_Steel", C_STEEL, -bw / 2, vf, bw / 2, vr, H - wall, H)
        box("SHIELD_BOT", "Brushed_Steel", C_STEEL, -bw / 2, vf, bw / 2, vr, 0.05, z_floor)
        box("FACE_L", "Brushed_Steel", C_STEEL, -bw / 2 + wall, vf, -mw / 2, vf + f_thick, z_floor, H - 2.85)
        box("FACE_R", "Brushed_Steel", C_STEEL, mw / 2, vf, bw / 2 - wall, vf + f_thick, z_floor, H - 2.85)
        box("STEP_TL", "Brushed_Steel", C_STEEL, -kw / 2, vf, -lw / 2, vf + f_thick, z_mid, z_top)
        box("STEP_TR", "Brushed_Steel", C_STEEL, lw / 2, vf, kw / 2, vf + f_thick, z_mid, z_top)
        box("BACK_CAV", "Plastic_Black", C_BLK, -mw / 2, vr - 2.2, mw / 2, vr - wall, z_floor, z_top)
        box("LED_LNK", "LED_Emerald", C_GRN, -bw / 2 + 1.3, vf + 0.04, -bw / 2 + 3.5, vf + 0.90, H - 2.80, H - 1.15)
        box("LED_ACT", "LED_Amber", C_AMB, bw / 2 - 3.5, vf + 0.04, bw / 2 - 1.3, vf + 0.90, H - 2.80, H - 1.15)
        if glb is not None:
            for k in range(8):
                ku = -3.57 + k * 1.02
                glb.add_box(pid, "ENIG_Gold", xf, ku - 0.16, vf + 1.8, ku + 0.16, vf + 4.8, z_floor + 0.15, z_floor + 1.75)
        return

    if cls == "usbc":
        shell_w = min(bw, 8.94)
        target_h = min(max(2.85, ht - 0.16), 3.18)
        shell_h = min(target_h, max(1.0, ht - 0.04))
        z0 = min(0.16, max(0.02, ht - shell_h))
        z_top = z0 + shell_h
        wall = min(0.36, shell_h * 0.15, shell_w * 0.08)
        overhang = (ax - bh / 2 + 0.25) if (bracket and int(part.get("rot", 0)) == 270 and 0 < ax - bh / 2 < 5.0) else 0.0
        max_pin_v = max((_mm(s[3][1]) for s in sites), default=bh * 0.35)
        vf = -bh * 0.50 - overhang
        vr = min(bh * 0.50, max(vf + max(1.8, bh * 0.35), min(bh * 0.36, max_pin_v - 0.65)))
        back_t = min(0.48, max(0.20, (vr - vf) * 0.10))
        cav_d = min(0.75, max(0.25, (vr - vf - back_t) * 0.18))
        hw = shell_w / 2.0
        r_end = min(shell_h * 0.42, hw * 0.42)
        outer_uz = _stadium_uz_profile(hw, z0, z_top, r_end, corner_steps=3)
        inner_uz = _offset_polygon_inward(outer_uz, wall)
        # True rounded stadium/oblong hollow stainless USB-C shell + rear shield backplate
        profile_wall("SHELL", "Brushed_Steel", C_STEEL, outer_uz, inner_uz, vf, vr)
        xz_prism("SHELL_BACK", "Brushed_Steel", C_STEEL, inner_uz, vr - back_t, vr)
        cav_uz = _offset_polygon_inward(inner_uz, 0.03)
        xz_prism("CAVITY", "Plastic_Black", C_BLK, cav_uz, vr - back_t - cav_d, vr - back_t)
        # Central suspended matte-black LCP mid-plate tongue + subtle GLB gold contact pads
        tongue_hw = min(shell_w * 0.36, max(0.6, hw - r_end + 0.20))
        tz0, tz1 = z0 + shell_h * 0.42, z0 + shell_h * 0.58
        tv0, tv1 = vf + min(0.35, (vr - vf) * 0.12), vr - back_t - cav_d
        if tv1 > tv0 + 0.15:
            box("TONGUE", "Plastic_Black", C_BLK, -tongue_hw, tv0, tongue_hw, tv1, tz0, tz1)
            if glb is not None:
                n_pins = 10
                cv0 = tv0 + 0.14
                cv1 = min(tv1 - 0.12, tv0 + 2.10)
                if cv1 > cv0 + 0.15:
                    for k in range(n_pins):
                        ku = -tongue_hw * 0.78 + k * (tongue_hw * 1.56 / (n_pins - 1))
                        glb.add_box(pid, "ENIG_Gold", xf, ku - 0.10, cv0, ku + 0.10, cv1, tz1, min(z_top - wall - 0.05, tz1 + 0.05))
                        glb.add_box(pid, "ENIG_Gold", xf, ku - 0.10, cv0, ku + 0.10, cv1, max(z0 + wall + 0.05, tz0 - 0.05), tz0)
        return

    if cls == "hdmi":
        is_micro = bool(re.search(r"MICRO.?HDMI|HDMI.?D", mpn + " " + str(pkg.get("kind") or ""), re.I)) or bw < 10.0
        shell_w = min(bw, 6.45) if is_micro else min(bw, 14.8)
        target_h = max(2.70, min(ht, 3.05)) if is_micro else max(5.2, min(ht, 5.8))
        shell_h = min(target_h, max(1.0, ht - 0.04))
        z0 = min(0.14 if is_micro else 0.16, max(0.02, ht - shell_h))
        z_top = z0 + shell_h
        wall = min(0.34 if is_micro else 0.50, shell_h * 0.15, shell_w * 0.08)
        chamfer = min(0.85 if is_micro else 1.80, shell_w * 0.21, shell_h * 0.42)
        max_pin_v = max((_mm(s[3][1]) for s in sites), default=bh * 0.35)
        vf = -bh * 0.50
        vr = min(bh * 0.50, max(vf + max(1.8, bh * 0.35), min(bh * 0.36, max_pin_v - 0.65)))
        back_t = min(0.48, max(0.20, (vr - vf) * 0.10))
        ins_d = min(1.05, max(0.30, (vr - vf - back_t) * 0.24))
        hw = shell_w / 2.0
        outer_uz = _hdmi_uz_profile(hw, z0, z_top, chamfer)
        inner_uz = _offset_polygon_inward(outer_uz, wall)
        # Signature 6-segment hollow bottom-chamfered hexagonal HDMI shell + rear shield backplate
        hdmi_wall_names = ["WALL_BOT", "WALL_BR", "WALL_R", "WALL_TOP", "WALL_L", "WALL_BL"]
        profile_wall("SHELL", "Brushed_Steel", C_STEEL, outer_uz, inner_uz, vf, vr, seg_names=hdmi_wall_names)
        xz_prism("SHELL_BACK", "Brushed_Steel", C_STEEL, inner_uz, vr - back_t, vr)
        # Recessed dark interior insulator block + visible gold contact tongue inside D-shaped mouth
        ins_uz = _offset_polygon_inward(inner_uz, 0.03)
        xz_prism("INSULATOR", "Plastic_Black", C_BLK, ins_uz, vr - back_t - ins_d, vr - back_t)
        tongue_hw = min(shell_w * 0.32, max(0.5, hw - chamfer - wall * 0.25 + 0.15))
        tz0, tz1 = z0 + shell_h * 0.40, z0 + shell_h * 0.56
        tv0, tv1 = vf + min(0.36, (vr - vf) * 0.12), vr - back_t - ins_d
        if tv1 > tv0 + 0.15:
            box("TONGUE", "ENIG_Gold", C_GOLD, -tongue_hw, tv0, tongue_hw, tv1, tz0, tz1)
        return

    if cls == "m2_slot":
        H = max(4.2, ht)
        box("BASE", "Plastic_Black", C_BLK, -bw / 2, -bh / 2, bw / 2, bh / 2, 0.05, H)
        box("SLOT", "ENIG_Gold", C_GOLD, -bw * 0.44, -bh * 0.20, bw * 0.44, bh * 0.20, H * 0.42, H * 0.74)
        return

    if cls == "coin_batt":
        r_cell = min(bw, bh) * 0.44
        box("HOLDER", "Plastic_Black", C_BLK, -bw * 0.48, -bh * 0.48, bw * 0.48, bh * 0.48, 0.05, 1.4)
        cyl("CR2032", "Brushed_Steel", C_STEEL, 0.0, 0.0, 1.2, max(4.4, ht), r_cell)
        box("CLIP", "Tin_Silver", C_TIN, -bw * 0.18, -bh * 0.46, bw * 0.18, bh * 0.46, max(4.4, ht), max(4.8, ht + 0.4))
        return

    if cls in ("atx4", "fan4"):
        H = max(7.5 if cls == "atx4" else 8.5, ht)
        mat, rgb = ("Plastic_Cream", C_CRM) if cls == "atx4" else ("Plastic_Black", C_BLK)
        box("HOUSING", mat, rgb, -bw * 0.48, -bh * 0.48, bw * 0.48, bh * 0.48, 0.05, H)
        for s in sites:
            u, v = _mm(s[3][0]), _mm(s[3][1])
            box("PIN", "ENIG_Gold", C_GOLD, u - 0.32, v - 0.32, u + 0.32, v + 0.32, 0.2, H * 0.82, use_pin_xf=True)
        return

    if cls == "inductor":
        H = max(1.6, ht)
        cw, ch = bw * 0.86, bh * 0.88
        box("CORE", "Ferrite_Dark", C_FER, -cw / 2, -ch / 2, cw / 2, ch / 2, 0.12, H)
        box("TERM_L", "Tin_Silver", C_TIN, -bw * 0.48, -ch * 0.44, -cw * 0.32, ch * 0.44, 0.0, 0.52)
        box("TERM_R", "Tin_Silver", C_TIN, cw * 0.32, -ch * 0.44, bw * 0.48, ch * 0.44, 0.0, 0.52)
        return

    if cls in ("lqfp", "soic", "sot", "qfn", "ic"):
        H = max(0.85, ht)
        scale = 0.70 if cls == "lqfp" else (0.58 if cls == "soic" else (0.84 if cls == "sot" else 0.82))
        scale_h = 0.70 if cls == "lqfp" else (0.88 if cls == "soic" else (0.46 if cls == "sot" else 0.82))
        box("BODY", "IC_Charcoal", C_IC, -bw * scale / 2, -bh * scale_h / 2, bw * scale / 2, bh * scale_h / 2, 0.08, H)
        if glb is not None:
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                ld = lands.get(s[4]) or {}
                pw = _mm((ld.get("size") or [240, 650])[0]) * 0.76
                ph = _mm((ld.get("size") or [240, 650])[1]) * 0.76
                glb.add_box(pid, "Tin_Silver", xfp, u - pw / 2, v - ph / 2, u + pw / 2, v + ph / 2, 0.0, 0.32)
        return

    if cls == "osc":
        H = max(0.85, ht)
        box("BASE", "IC_Charcoal", C_IC, -bw * 0.44, -bh * 0.44, bw * 0.44, bh * 0.44, 0.02, H * 0.48)
        box("LID", "Brushed_Steel", C_STEEL, -bw * 0.42, -bh * 0.42, bw * 0.42, bh * 0.42, H * 0.48, H)
        return

    if cls == "led":
        along = bw >= bh
        L, W, H = max(bw, bh) * 0.78, min(bw, bh) * 0.72, max(0.60, ht)
        w0, h0 = (L, W) if along else (W, L)
        amber = bool(re.search(r"ACT|ERR|WARN", pid, re.I))
        box("BASE", "Plastic_Cream", C_CRM, -w0 / 2, -h0 / 2, w0 / 2, h0 / 2, 0.02, 0.22)
        box("DOME", "LED_Amber" if amber else "LED_Emerald", C_AMB if amber else C_GRN, -w0 * 0.28, -h0 * 0.33, w0 * 0.28, h0 * 0.33, 0.22, H)
        return

    if cls == "mlcc":
        along = bw >= bh
        L, W, H = max(bw, bh) * 0.78, min(bw, bh) * 0.74, max(0.55, ht)
        w0, h0 = (L, W) if along else (W, L)
        if along:
            box("BODY", "MLCC_Tan", C_TAN, -w0 * 0.28, -h0 * 0.46, w0 * 0.28, h0 * 0.46, 0.04, H)
            box("CAP_L", "Tin_Silver", C_TIN, -w0 * 0.52, -h0 * 0.48, -w0 * 0.26, h0 * 0.48, 0.0, H + 0.03)
            box("CAP_R", "Tin_Silver", C_TIN, w0 * 0.26, -h0 * 0.48, w0 * 0.52, h0 * 0.48, 0.0, H + 0.03)
        else:
            box("BODY", "MLCC_Tan", C_TAN, -w0 * 0.46, -h0 * 0.28, w0 * 0.46, h0 * 0.28, 0.04, H)
            box("CAP_B", "Tin_Silver", C_TIN, -w0 * 0.48, -h0 * 0.52, w0 * 0.48, -h0 * 0.26, 0.0, H + 0.03)
            box("CAP_T", "Tin_Silver", C_TIN, -w0 * 0.48, h0 * 0.26, w0 * 0.48, h0 * 0.52, 0.0, H + 0.03)
        return

    if cls == "res":
        along = bw >= bh
        L, W, H = max(bw, bh) * 0.76, min(bw, bh) * 0.72, max(0.42, ht * 0.75)
        w0, h0 = (L, W) if along else (W, L)
        box("BODY", "Plastic_Black", C_BLK, -w0 * 0.34, -h0 * 0.44, w0 * 0.34, h0 * 0.44, 0.02, H)
        if along:
            box("CAP_L", "Tin_Silver", C_TIN, -w0 * 0.52, -h0 * 0.48, -w0 * 0.30, h0 * 0.48, 0.0, H + 0.02)
            box("CAP_R", "Tin_Silver", C_TIN, w0 * 0.30, -h0 * 0.48, w0 * 0.52, h0 * 0.48, 0.0, H + 0.02)
        else:
            box("CAP_B", "Tin_Silver", C_TIN, -w0 * 0.48, -h0 * 0.52, w0 * 0.48, -h0 * 0.30, 0.0, H + 0.02)
            box("CAP_T", "Tin_Silver", C_TIN, -w0 * 0.48, h0 * 0.30, w0 * 0.48, h0 * 0.52, 0.0, H + 0.02)
        return

    if cls in ("tag", "pwr_pad"):
        for i, s in enumerate(sites):
            u, v = _mm(s[3][0]), _mm(s[3][1])
            ld = lands.get(s[4]) or {}
            pw = _mm((ld.get("size") or [780, 780])[0])
            if cls == "tag":
                cyl(f"P{i}", "ENIG_Gold", C_GOLD, u, v, 0.0, 0.08, pw * 0.46, use_pin_xf=True)
            else:
                ph = _mm((ld.get("size") or [780, 780])[1])
                box(f"P{i}", "ENIG_Gold", C_GOLD, u - pw / 2, v - ph / 2, u + pw / 2, v + ph / 2, 0.0, 0.22, use_pin_xf=True)
        return

    if cls in ("jst", "terminal", "header"):
        H = max(2.8 if cls == "jst" else 4.2, ht)
        mat, rgb = ("Plastic_Cream", C_CRM) if cls == "jst" else ("Plastic_Black", C_BLK)
        max_u = max((abs(_mm(s[3][0])) for s in sites), default=bw * 0.35)
        out_x = max(bw / 2, max_u + 0.72) if cls == "jst" else bw / 2
        box("HOUSING", mat, rgb, -out_x, -bh / 2, out_x, bh / 2, 0.05, H if cls != "header" else 2.5)
        if glb is not None:
            for s in sites:
                u, v = _mm(s[3][0]), _mm(s[3][1])
                glb.add_box(pid, "ENIG_Gold", xfp, u - 0.25, v - 0.25, u + 0.25, v + 0.25, 0.2, H)
        return

    box("BODY", "IC_Charcoal", C_IC, -bw * 0.43, -bh * 0.43, bw * 0.43, bh * 0.43, 0.06, max(0.8, ht))


def _emit_pcie_bracket(
    step: StepAP214Builder | None,
    glb: GlbBuilder | None,
    board: dict,
    board_thick_mm: float,
) -> None:
    parts = board.get("parts") or []
    has_edge = any(_classify_part(p) == "edge" for p in parts)
    west_io = [
        p
        for p in parts
        if _classify_part(p) in ("rj45", "usbc", "hdmi", "shield_io") and _mm(p["at"][0]) < 16.0
    ]
    if not has_edge or not west_io:
        return
    h_mm = _mm(board["size"][1])
    bx0, bx1 = -1.15, -0.15
    z_lo, z_hi = -3.2, board_thick_mm + 14.8
    y_bot, y_top = 2.0, h_mm + 6.5
    id_xf = lambda u, v, z: (u, v, z)
    C_BRK = (0.76, 0.80, 0.84)

    def emit_strip(tag, x0, y0, x1, y1, za, zb):
        if step is not None:
            step.add_box(f"PCIe_BRACKET_{tag}", id_xf, x0, y0, x1, y1, za, zb, C_BRK)
        if glb is not None:
            glb.add_box("PCIe_Bracket", "Brushed_Steel", id_xf, x0, y0, x1, y1, za, zb)

    # Compute sorted Y cutout windows for West I/O ports
    holes = []
    for p in west_io:
        pkg = p.get("package") or {}
        bw, bh = _mm(pkg["body"][0]), _mm(pkg["body"][1])
        dy = bw if int(p.get("rot", 0)) % 180 != 0 else bh
        py = _mm(p["at"][1])
        pht = _mm(pkg.get("height") or 4000)
        holes.append((py - dy / 2 - 0.4, py + dy / 2 + 0.4, board_thick_mm + 0.15, board_thick_mm + pht + 0.45))
    holes.sort()

    cur_y = y_bot
    for i, (hy0, hy1, hz0, hz1) in enumerate(holes):
        if hy0 > cur_y + 0.2:
            emit_strip(f"SOLID_{i}", bx0, cur_y, bx1, hy0, z_lo, z_hi)
        if hz0 > z_lo + 0.2:
            emit_strip(f"BELOW_{i}", bx0, hy0, bx1, hy1, z_lo, hz0)
        if z_hi > hz1 + 0.2:
            emit_strip(f"ABOVE_{i}", bx0, hy0, bx1, hy1, hz1, z_hi)
        cur_y = max(cur_y, hy1)
    if y_top > cur_y + 0.2:
        emit_strip("TOP_TAIL", bx0, cur_y, bx1, y_top, z_lo, z_hi)
    # Top 90-degree chassis screw mounting flange
    emit_strip("FLANGE", bx0, y_top - 1.2, bx0 + 11.5, y_top, z_lo, z_hi)


def _emit_glb_copper(glb: GlbBuilder, design: dict, board_thick_mm: float) -> None:
    """Add crisp top/bottom copper traces & ENIG pads onto the glTF 2.0 scene."""
    board = design["board"]
    layers = len(board.get("copper") or [35, 35])
    default_w = _mm(board.get("line") or 150)
    diff_w = {}
    for dp in board.get("diff_pairs") or []:
        for net in dp.get("nets") or []:
            diff_w[net] = _mm(dp.get("width_um") or 140)
    rule_w = {k: _mm(v) for k, v in ((board.get("rules") or {}).get("width_um") or {}).items()}
    id_xf = lambda u, v, z: (u, v, z)

    for run in design.get("routes") or []:
        net = run.get("net") or ""
        w_base = diff_w.get(net, rule_w.get(net, default_w))
        for seg in run.get("lines") or []:
            a, b, layer = seg[0], seg[1], int(seg[2])
            if layer not in (1, layers):
                continue
            ax, ay, bx, by = _mm(a[0]), _mm(a[1]), _mm(b[0]), _mm(b[1])
            dx, dy = bx - ax, by - ay
            length = math.hypot(dx, dy)
            if length < 1e-4:
                continue
            nx, ny = -dy / length * (w_base * 0.5), dx / length * (w_base * 0.5)
            z0 = board_thick_mm if layer == 1 else -0.04
            z1 = board_thick_mm + 0.04 if layer == 1 else 0.0
            p0, p1, p2, p3 = (ax - nx, ay - ny, z1), (bx - nx, by - ny, z1), (bx + nx, by + ny, z1), (ax + nx, ay + ny, z1)
            if layer == 1:
                glb.add_quad("Copper_Top", "Copper_Trace", p0, p1, p2, p3)
            else:
                glb.add_quad("Copper_Bottom", "Copper_Trace", p0, p3, p2, p1)

    # NPTH mounting hole ENIG ground collars
    for at, dia in board.get("npth") or []:
        mx, my, r = _mm(at[0]), _mm(at[1]), _mm(dia) * 0.5
        glb.add_cylinder("Mounting_Holes", "ENIG_Gold", id_xf, mx, my, -0.04, 0.02, r + 0.9, segs=18)
        glb.add_cylinder("Mounting_Holes", "ENIG_Gold", id_xf, mx, my, board_thick_mm - 0.02, board_thick_mm + 0.04, r + 0.9, segs=18)
        glb.add_cylinder("Mounting_Holes", "Plastic_Black", id_xf, mx, my, -0.06, board_thick_mm + 0.06, r, segs=18)


def export_mechanical(
    source: Path,
    step_out: Path | None = None,
    glb_out: Path | None = None,
    *,
    name: str | None = None,
    theme: str = "black",
    heatsink: bool = True,
    bracket: bool = True,
) -> dict:
    """Export design to STEP AP214 (.step) and/or binary glTF 2.0 (.glb). Returns summary metrics."""
    design, digest = _load_design(source)
    board = design["board"]
    prod_name = name or (source.name if source.is_dir() else source.stem)
    thick_mm = _board_thickness_mm(design)
    poly_ccw = _board_outline_ccw_mm(board)
    w_mm, h_mm = _mm(board["size"][0]), _mm(board["size"][1])
    holes = [(_mm(at[0]), _mm(at[1]), _mm(dia) * 0.5) for at, dia in (board.get("npth") or [])]

    step = StepAP214Builder(prod_name) if step_out else None
    glb = GlbBuilder(prod_name, w_mm * 0.5, h_mm * 0.5, theme=theme) if glb_out else None

    if step is not None:
        step.add_extruded_polygon(
            "PCB_SUBSTRATE",
            poly_ccw,
            0.0,
            thick_mm,
            holes,
            THEMES.get(theme, THEMES["black"]),
        )
    if glb is not None:
        glb.add_extruded_polygon("PCB_Substrate", "PCB_Soldermask", "FR4_Core_Edge", poly_ccw, 0.0, thick_mm)
        _emit_glb_copper(glb, design, thick_mm)

    parts = board.get("parts") or []
    envelope_tol_mm = 0.15
    envelope_violations: list[dict] = []
    max_overhang_mm = 0.0
    for part in parts:
        emitted_xy = [float("inf"), float("inf"), float("-inf"), float("-inf")]
        _emit_component(
            step,
            glb,
            part,
            thick_mm,
            heatsink=heatsink,
            bracket=bracket,
            bounds_out=emitted_xy,
        )
        if emitted_xy[0] <= emitted_xy[2] and emitted_xy[1] <= emitted_xy[3]:
            pkg = part.get("package") or {}
            bw = _mm((pkg.get("body") or [1200, 900])[0])
            bh = _mm((pkg.get("body") or [1200, 900])[1])
            xf, _, _, _ = _part_transform(part, thick_mm)
            decl_pts = [
                xf(u, v, 0.0)
                for u in (-bw / 2.0, bw / 2.0)
                for v in (-bh / 2.0, bh / 2.0)
            ]
            dx0 = min(p[0] for p in decl_pts)
            dy0 = min(p[1] for p in decl_pts)
            dx1 = max(p[0] for p in decl_pts)
            dy1 = max(p[1] for p in decl_pts)
            # Intentional West-edge PCIe bracket overhang when bracket=True is excluded
            cls = _classify_part(part)
            allow_west_overhang = (
                bracket and cls in ("rj45", "usbc") and int(part.get("rot", 0)) == 270
            )
            over_xmin = 0.0 if allow_west_overhang else max(0.0, dx0 - emitted_xy[0])
            over_xmax = max(0.0, emitted_xy[2] - dx1)
            over_ymin = max(0.0, dy0 - emitted_xy[1])
            over_ymax = max(0.0, emitted_xy[3] - dy1)
            over = max(over_xmin, over_xmax, over_ymin, over_ymax)
            if over > max_overhang_mm:
                max_overhang_mm = over
            if over > envelope_tol_mm:
                envelope_violations.append(
                    {
                        "id": str(part["id"]),
                        "mpn": str(part.get("mpn") or ""),
                        "class": cls,
                        "overhang_mm": round(over, 4),
                        "declared_xy_mm": [round(dx0, 3), round(dy0, 3), round(dx1, 3), round(dy1, 3)],
                        "emitted_xy_mm": [round(v, 3) for v in emitted_xy],
                    }
                )

    if bracket:
        _emit_pcie_bracket(step, glb, board, thick_mm)

    summary = {
        "schema": "MechanicalExport3D/1",
        "name": prod_name,
        "design_sha256": digest,
        "board_mm": [round(w_mm, 3), round(h_mm, 3), round(thick_mm, 3)],
        "outline_vertices": len(poly_ccw),
        "npth_holes": len(holes),
        "parts_exported": len(parts),
        "heatsink": heatsink,
        "bracket": bracket,
        "envelope_check": {
            "ok": len(envelope_violations) == 0,
            "tolerance_mm": envelope_tol_mm,
            "max_overhang_mm": round(max_overhang_mm, 4),
            "violation_count": len(envelope_violations),
            "violations": envelope_violations,
        },
        "qualified": False,
        "measured": False,
        "scope": "Procedural 3D mechanical solids derived from AI-EDA package geometry; for enclosure screening & visualization only",
    }

    if step_out is not None and step is not None:
        step_out.parent.mkdir(parents=True, exist_ok=True)
        text = step.build()
        step_out.write_text(text, encoding="ascii")
        summary["step"] = {
            "path": str(step_out),
            "bytes": step_out.stat().st_size,
            "entities": len(step.entities),
            "solids": len(step.solids),
            "sha256": hashlib.sha256(text.encode("ascii")).hexdigest(),
        }

    if glb_out is not None and glb is not None:
        glb_out.parent.mkdir(parents=True, exist_ok=True)
        blob = glb.build_bytes()
        glb_out.write_bytes(blob)
        tri_count = sum(
            len(idx) // 3
            for _, mats in glb.nodes
            for _, _, idx in mats.values()
        )
        summary["glb"] = {
            "path": str(glb_out),
            "bytes": len(blob),
            "nodes": len(glb.nodes),
            "triangles": tri_count,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export AI-EDA PCB design to STEP AP214 (.step) and glTF 2.0 (.glb).")
    parser.add_argument("source", type=Path, help="Project output directory or path to design.json")
    parser.add_argument("--step", type=Path, default=None, help="Output STEP AP214 (.step) file path")
    parser.add_argument("--glb", type=Path, default=None, help="Output glTF 2.0 binary (.glb) file path")
    parser.add_argument("--name", type=str, default=None, help="Assembly name")
    parser.add_argument("--theme", choices=sorted(THEMES.keys()), default="black", help="Soldermask color theme")
    parser.add_argument("--no-heatsink", action="store_true", help="Omit extruded aluminum BGA heatsink")
    parser.add_argument("--no-bracket", action="store_true", help="Omit PCIe rear I/O stainless bracket")
    args = parser.parse_args(argv)

    step_out = args.step
    glb_out = args.glb
    if step_out is None and glb_out is None:
        base = args.source if args.source.is_dir() else args.source.parent
        mech = base / "mechanical"
        stem = args.name or base.name
        step_out = mech / f"{stem}.step"
        glb_out = mech / f"{stem}.glb"

    report = export_mechanical(
        args.source,
        step_out=step_out,
        glb_out=glb_out,
        name=args.name,
        theme=args.theme,
        heatsink=not args.no_heatsink,
        bracket=not args.no_bracket,
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
