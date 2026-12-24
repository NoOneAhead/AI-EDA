"""IPC-7351B/C parametric land-pattern generator, LibrePCB (CC0) importer, and AI-EDA device card sealer.

Zero external dependencies; strictly separates datasheet-verified/CC0 certified cards
(`library/certified/devices`) from workspace provisional cards (`AIEDA_PROVISIONAL_DIR`)
and never scrapes or bundles third-party proprietary catalogs.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

# IPC-7351B/C standard solder-joint goals (mm) per Density Level:
#   A = Most (maximum land protrusion, rugged / hand-solderable)
#   B = Nominal (standard commercial reflow)
#   C = Least (high-density compact)
_IPC_GOALS: dict[str, dict[str, dict[str, float]]] = {
    "chip_small": {  # <= 1608 (0603 / 0402)
        "A": {"toe": 0.40, "heel": 0.00, "side": 0.05, "courtyard": 0.25},
        "B": {"toe": 0.30, "heel": 0.00, "side": 0.00, "courtyard": 0.20},
        "C": {"toe": 0.20, "heel": 0.00, "side": -0.05, "courtyard": 0.15},
    },
    "chip_std": {  # >= 2012 (0805 / 1206 / 1210 / inductors / SMB)
        "A": {"toe": 0.55, "heel": 0.00, "side": 0.05, "courtyard": 0.50},
        "B": {"toe": 0.35, "heel": 0.00, "side": 0.00, "courtyard": 0.25},
        "C": {"toe": 0.15, "heel": 0.00, "side": -0.05, "courtyard": 0.15},
    },
    "gull_wing_coarse": {  # pitch > 0.625 mm (SOIC, SOT-23, SOT-223)
        "A": {"toe": 0.55, "heel": 0.45, "side": 0.05, "courtyard": 0.50},
        "B": {"toe": 0.35, "heel": 0.35, "side": 0.03, "courtyard": 0.25},
        "C": {"toe": 0.15, "heel": 0.25, "side": 0.01, "courtyard": 0.10},
    },
    "gull_wing_fine": {  # pitch <= 0.625 mm (TSSOP, LQFP 0.5/0.4mm)
        "A": {"toe": 0.55, "heel": 0.45, "side": 0.01, "courtyard": 0.50},
        "B": {"toe": 0.35, "heel": 0.35, "side": -0.02, "courtyard": 0.25},
        "C": {"toe": 0.15, "heel": 0.25, "side": -0.04, "courtyard": 0.10},
    },
    "qfn": {  # QFN / VQFN / DFN no-lead
        "A": {"toe": 0.40, "heel": 0.00, "side": -0.04, "courtyard": 0.50},
        "B": {"toe": 0.30, "heel": 0.00, "side": -0.04, "courtyard": 0.25},
        "C": {"toe": 0.20, "heel": 0.00, "side": -0.04, "courtyard": 0.10},
    },
}

# Standard fabrication & placement tolerances (mm) per IPC-7351B
_FAB_TOL_MM = 0.05
_PLACE_TOL_MM = 0.05


def even_um(val_mm: float, lo: int = 100, hi: int = 50000) -> int:
    """Convert millimetres to an even micrometre integer accepted by AI-EDA Pattern::parse."""
    um = int(round(val_mm * 1000.0 / 2.0)) * 2
    return max(lo, min(hi, um))


def fmt_mm(um: int) -> str:
    return f"{um / 1000.0:.3f}".rstrip("0").rstrip(".") + "mm"


def _rms_margin(dim_tol_mm: float) -> float:
    return math.sqrt(dim_tol_mm * dim_tol_mm + _FAB_TOL_MM * _FAB_TOL_MM + _PLACE_TOL_MM * _PLACE_TOL_MM)


def ipc7351_footprint(
    family: str,
    *,
    density: str = "B",
    pins: int = 2,
    pitch_mm: float = 0.0,
    body_w_mm: float = 0.0,
    body_h_mm: float = 0.0,
    height_mm: float = 1.0,
    lead_span_mm: float = 0.0,
    lead_len_mm: float = 0.0,
    lead_w_mm: float = 0.0,
    tol_mm: float = 0.10,
    ep_mm: float = 0.0,
    rows: int = 1,
    cols: int = 1,
    drill_mm: float = 0.90,
    pad_dia_mm: float = 0.0,
    tab_w_mm: float = 0.0,
    tab_h_mm: float = 0.0,
) -> dict[str, Any]:
    """Compute IPC-7351B/C parametric land pattern + mask/paste/courtyard/silk + AI-EDA DSL.

    Supports:
      - chip (0402, 0603, 0805, 1206, 1210, SMB, shielded inductors)
      - soic, tssop, ssop, dfn
      - lqfp, tqfp, qfn, vqfn
      - sot23_3, sot23_5, sot23_6, sc70_3, sc70_5, sot223
      - header (1xN / 2xN pin headers, JST-XH, Phoenix terminal blocks)
    """
    fam = family.strip().lower()
    dens = density.strip().upper()
    if dens not in ("A", "B", "C"):
        raise ValueError(f"IPC-7351 density must be A, B, or C (got {density!r})")

    mask_exp_um = 50 if pitch_mm and pitch_mm <= 0.55 else 60
    paste_ratio = 0.92 if (pitch_mm and pitch_mm <= 0.55) else 0.96

    if fam in ("chip", "0402", "0603", "0805", "1206", "1210", "smb", "sma", "inductor"):
        presets = {
            "0402": (1.00, 0.50, 0.35, 0.25, 0.50, 0.05),
            "0603": (1.60, 0.80, 0.80, 0.35, 0.80, 0.10),
            "0805": (2.00, 1.25, 1.25, 0.45, 1.25, 0.15),
            "1206": (3.20, 1.60, 1.40, 0.50, 1.60, 0.20),
            "1210": (3.20, 2.50, 1.80, 0.55, 2.50, 0.20),
            "smb": (5.30, 3.60, 2.40, 1.15, 2.00, 0.25),
            "sma": (5.00, 2.60, 2.20, 1.10, 1.50, 0.25),
        }
        if fam in presets and body_w_mm <= 0:
            body_w_mm, body_h_mm, height_mm, lead_len_mm, lead_w_mm, tol_mm = presets[fam]
        if body_w_mm <= 0 or body_h_mm <= 0:
            raise ValueError("chip footprint requires body_w_mm and body_h_mm")
        if lead_len_mm <= 0:
            lead_len_mm = max(0.22, body_w_mm * 0.22)
        if lead_w_mm <= 0:
            lead_w_mm = body_h_mm
        g = _IPC_GOALS["chip_small" if body_w_mm <= 1.7 else "chip_std"][dens]
        rms = _rms_margin(tol_mm)
        z_max = body_w_mm + 2.0 * g["toe"] + rms
        g_min = max(0.24, body_w_mm - 2.0 * lead_len_mm - 2.0 * g["heel"] - rms)
        pad_x = (z_max - g_min) / 2.0
        pad_y = max(0.30, lead_w_mm + 2.0 * g["side"] + rms * 0.5)
        span_x = (z_max + g_min) / 2.0
        span_um = even_um(span_x)
        pw_um = even_um(pad_x)
        ph_um = even_um(pad_y)
        if span_um <= pw_um + 160:
            span_um = pw_um + even_um(0.26)
        bw_um = even_um(max(body_w_mm, (span_um + pw_um) / 1000.0 + 0.16))
        bh_um = even_um(max(body_h_mm, ph_um / 1000.0 + 0.16))
        ht_um = even_um(height_mm, 100, 50000)
        geom = f"chip({fmt_mm(span_um)},{fmt_mm(pw_um)},{fmt_mm(ph_um)},{fmt_mm(bw_um)},{fmt_mm(bh_um)})"
        cy = g["courtyard"]
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [even_um(bw_um / 1000.0 + 2 * cy), even_um(bh_um / 1000.0 + 2 * cy)],
            "mask_expansion_um": mask_exp_um,
            "paste_ratio": paste_ratio,
            "pad_um": [pw_um, ph_um],
            "span_um": span_um,
        }

    if fam in ("soic", "tssop", "ssop", "sop"):
        if pins < 4 or pins % 2 != 0:
            raise ValueError(f"{fam} requires even pin count >= 4")
        if pitch_mm <= 0:
            pitch_mm = 1.27 if fam == "soic" else 0.65
        if lead_span_mm <= 0:
            lead_span_mm = 6.00 if fam == "soic" else 6.40
        if lead_len_mm <= 0:
            lead_len_mm = 0.80 if fam == "soic" else 0.60
        if lead_w_mm <= 0:
            lead_w_mm = 0.45 if fam == "soic" else 0.28
        g = _IPC_GOALS["gull_wing_coarse" if pitch_mm > 0.625 else "gull_wing_fine"][dens]
        rms = _rms_margin(tol_mm)
        z_max = lead_span_mm + 2.0 * g["toe"] + rms
        g_min = max(1.20, lead_span_mm - 2.0 * lead_len_mm - 2.0 * g["heel"] - rms)
        pad_len = (z_max - g_min) / 2.0
        pad_w = min(pitch_mm - 0.22, max(0.24, lead_w_mm + 2.0 * g["side"] + rms * 0.4))
        span_um = even_um((z_max + g_min) / 2.0)
        pl_um = even_um(pad_len)
        pw_um = even_um(pad_w)
        pitch_um = even_um(pitch_mm)
        if pitch_um <= pw_um + 160:
            pw_um = max(200, ((pitch_um - 200) // 2) * 2)
        bw_um = even_um(max(body_w_mm or lead_span_mm, (span_um + pl_um) / 1000.0))
        bh_um = even_um(max(body_h_mm or ((pins // 2) * pitch_mm + 0.6), (pins // 2 - 1) * pitch_mm + pw_um / 1000.0 + 0.6))
        ht_um = even_um(height_mm, 100, 50000)
        dsl_name = "tssop" if fam == "tssop" else "soic"
        geom = f"{dsl_name}({pins},{fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)})"
        cy = g["courtyard"]
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [even_um(bw_um / 1000.0 + 2 * cy), even_um(bh_um / 1000.0 + 2 * cy)],
            "mask_expansion_um": mask_exp_um,
            "paste_ratio": paste_ratio,
            "pad_um": [pl_um, pw_um],
            "span_um": span_um,
        }

    if fam in ("sot23_3", "sot23_5", "sot23_6", "sc70_3", "sc70_5", "sc70_6", "sot"):
        cnt = pins if fam == "sot" else int(fam.split("_")[1])
        is_sc70 = fam.startswith("sc70")
        if pitch_mm <= 0:
            pitch_mm = (0.65 if is_sc70 else 0.95) if cnt >= 5 else (1.30 if is_sc70 else 1.90)
        if lead_span_mm <= 0:
            lead_span_mm = 2.10 if is_sc70 else 2.80
        if lead_len_mm <= 0:
            lead_len_mm = 0.35 if is_sc70 else 0.45
        if lead_w_mm <= 0:
            lead_w_mm = 0.25 if is_sc70 else 0.40
        g = _IPC_GOALS["gull_wing_coarse" if pitch_mm > 0.625 else "gull_wing_fine"][dens]
        rms = _rms_margin(tol_mm)
        z_max = lead_span_mm + 2.0 * g["toe"] + rms
        g_min = max(0.80, lead_span_mm - 2.0 * lead_len_mm - 2.0 * g["heel"] - rms)
        pl_um = even_um((z_max - g_min) / 2.0)
        pw_um = even_um(min(pitch_mm - 0.22, max(0.30, lead_w_mm + 2.0 * g["side"] + rms * 0.4)))
        span_um = even_um((z_max + g_min) / 2.0)
        pitch_um = even_um(pitch_mm)
        bw_um = even_um(max(body_w_mm or (lead_span_mm + 0.4), (span_um + pl_um) / 1000.0))
        bh_um = even_um(max(body_h_mm or (2.20 if is_sc70 else 3.00), ((cnt + 1) // 2 - 1) * pitch_mm + pw_um / 1000.0 + 0.4))
        ht_um = even_um(height_mm or (1.00 if is_sc70 else 1.20), 100, 50000)
        geom = f"sot({cnt},{fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)})"
        cy = g["courtyard"]
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [even_um(bw_um / 1000.0 + 2 * cy), even_um(bh_um / 1000.0 + 2 * cy)],
            "mask_expansion_um": mask_exp_um,
            "paste_ratio": paste_ratio,
            "pad_um": [pl_um, pw_um],
            "span_um": span_um,
        }

    if fam in ("sot223", "dpak", "d2pak", "tab"):
        # 3-terminal power tab package: pin 1, pin 3 on left; thermal tab pin 2 on right
        pitch_um = even_um(pitch_mm or 2.30)
        span_um = even_um(lead_span_mm or 6.20)
        pl_um = even_um(lead_len_mm or 1.60)
        pw_um = even_um(lead_w_mm or 0.90)
        tw_um = even_um(tab_w_mm or 1.80)
        th_um = even_um(tab_h_mm or 3.30)
        bw_um = even_um(max(body_w_mm or 7.60, (span_um + max(pl_um, tw_um)) / 1000.0))
        bh_um = even_um(max(body_h_mm or 6.70, 2.0 * pitch_um / 1000.0 + pw_um / 1000.0 + 0.5))
        ht_um = even_um(height_mm or 1.80, 100, 50000)
        geom = f"tab({fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)},{fmt_mm(tw_um)},{fmt_mm(th_um)})"
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [bw_um + 500, bh_um + 500],
            "mask_expansion_um": 60,
            "paste_ratio": 0.85,
            "pad_um": [pl_um, pw_um],
            "tab_um": [tw_um, th_um],
            "span_um": span_um,
        }

    if fam in ("qfn", "vqfn", "ufqfpn", "dfn"):
        is_dual = fam == "dfn"
        if is_dual and (pins < 4 or pins % 2 != 0):
            raise ValueError("DFN requires even pin count >= 4")
        if not is_dual and (pins < 8 or pins % 4 != 0):
            raise ValueError("QFN requires pin count multiple of 4 >= 8")
        if body_w_mm <= 0:
            raise ValueError("QFN/DFN requires body_w_mm")
        if body_h_mm <= 0:
            body_h_mm = body_w_mm
        if pitch_mm <= 0:
            pitch_mm = 0.50
        if lead_len_mm <= 0:
            lead_len_mm = 0.40
        if lead_w_mm <= 0:
            lead_w_mm = min(0.28, pitch_mm * 0.52)
        g = _IPC_GOALS["qfn"][dens]
        rms = _rms_margin(tol_mm)
        z_max = body_w_mm + 2.0 * g["toe"] + rms
        g_min = max(0.50, body_w_mm - 2.0 * lead_len_mm - 2.0 * g["heel"] - rms)
        pl_um = even_um((z_max - g_min) / 2.0)
        pw_um = even_um(min(pitch_mm - 0.18, max(0.20, lead_w_mm + 2.0 * g["side"] + rms * 0.3)))
        span_um = even_um((z_max + g_min) / 2.0)
        pitch_um = even_um(pitch_mm)
        ep_um = 0
        if ep_mm > 0:
            # Pattern::parse requires split QFN EP % 8 == 0 and span > pl + ep
            ep_um = int(round(ep_mm * 1000.0 / 8.0)) * 8
            max_ep = ((span_um - pl_um - 320) // 8) * 8
            ep_um = max(800, min(ep_um, max_ep))
        if not is_dual:
            per_side = pins // 4
            min_span = (per_side - 1) * pitch_um + pw_um + pl_um + 200
            if span_um < min_span:
                span_um = ((min_span + 1) // 2) * 2
        bw_um = even_um(max(body_w_mm, (span_um + pl_um) / 1000.0 + 0.10))
        bh_um = even_um(max(body_h_mm, (span_um + pl_um) / 1000.0 + 0.10))
        ht_um = even_um(height_mm or 0.90, 100, 50000)
        dsl = "dfn" if is_dual else "qfn"
        if ep_um > 0:
            geom = f"{dsl}({pins},{fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)},{fmt_mm(ep_um)})"
        else:
            geom = f"{dsl}({pins},{fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)})"
        cy = g["courtyard"]
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [even_um(bw_um / 1000.0 + 2 * cy), even_um(bh_um / 1000.0 + 2 * cy)],
            "mask_expansion_um": 50,
            "paste_ratio": 0.90,
            "ep_paste_coverage_target": 0.60 if ep_um > 0 else 0.0,
            "pad_um": [pl_um, pw_um],
            "span_um": span_um,
            "ep_um": ep_um,
        }

    if fam in ("lqfp", "tqfp", "qfp"):
        if pins < 8 or pins % 4 != 0:
            raise ValueError("LQFP requires pin count multiple of 4 >= 8")
        if pitch_mm <= 0:
            pitch_mm = 0.50
        if lead_span_mm <= 0:
            lead_span_mm = (pins // 4) * pitch_mm + 3.0
        if lead_len_mm <= 0:
            lead_len_mm = 0.60
        if lead_w_mm <= 0:
            lead_w_mm = 0.24 if pitch_mm <= 0.5 else 0.35
        g = _IPC_GOALS["gull_wing_coarse" if pitch_mm > 0.625 else "gull_wing_fine"][dens]
        rms = _rms_margin(tol_mm)
        z_max = lead_span_mm + 2.0 * g["toe"] + rms
        g_min = max(2.0, lead_span_mm - 2.0 * lead_len_mm - 2.0 * g["heel"] - rms)
        pl_um = even_um((z_max - g_min) / 2.0)
        pw_um = even_um(min(pitch_mm - 0.18, max(0.22, lead_w_mm + 2.0 * g["side"] + rms * 0.3)))
        span_um = even_um((z_max + g_min) / 2.0)
        pitch_um = even_um(pitch_mm)
        per_side = pins // 4
        min_span = (per_side - 1) * pitch_um + pw_um + pl_um + 200
        if span_um < min_span:
            span_um = ((min_span + 1) // 2) * 2
        bw_um = even_um(max(body_w_mm or lead_span_mm, (span_um + pl_um) / 1000.0))
        bh_um = bw_um
        ht_um = even_um(height_mm or 1.60, 100, 50000)
        geom = f"lqfp({pins},{fmt_mm(pitch_um)},{fmt_mm(span_um)},{fmt_mm(pl_um)},{fmt_mm(pw_um)})"
        cy = g["courtyard"]
        return {
            "standard": f"IPC-7351B-Density-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [even_um(bw_um / 1000.0 + 2 * cy), even_um(bh_um / 1000.0 + 2 * cy)],
            "mask_expansion_um": 50,
            "paste_ratio": 0.92,
            "pad_um": [pl_um, pw_um],
            "span_um": span_um,
        }

    if fam in ("header", "pinheader", "jst_xh", "phoenix"):
        if rows < 1 or cols < 1:
            raise ValueError("header requires rows >= 1 and cols >= 1")
        if pitch_mm <= 0:
            pitch_mm = 3.50 if fam == "phoenix" else (2.50 if fam == "jst_xh" else 2.54)
        drill_um = even_um(drill_mm)
        # IPC-2222 Level B annular ring: pad >= drill + 0.50 mm (capped by pitch - 0.35 mm)
        dia_mm = pad_dia_mm or min(pitch_mm - 0.35, drill_mm + 0.65)
        dia_um = even_um(dia_mm)
        if dia_um < drill_um + 240:
            dia_um = drill_um + 240
        pitch_um = even_um(pitch_mm)
        if pitch_um <= dia_um + 100:
            raise ValueError(f"header pitch {pitch_um}um too small for pad {dia_um}um")
        bw_um = even_um(body_w_mm or (cols * pitch_mm + (2.0 if fam in ("jst_xh", "phoenix") else 0.2)))
        bh_um = even_um(body_h_mm or (rows * pitch_mm + (3.2 if fam in ("jst_xh", "phoenix") else 0.2)))
        ht_um = even_um(height_mm or (8.5 if fam == "phoenix" else 7.0), 100, 50000)
        geom = f"header({rows},{cols},{fmt_mm(pitch_um)},{fmt_mm(dia_um)},{fmt_mm(drill_um)},{fmt_mm(bw_um)},{fmt_mm(bh_um)})"
        return {
            "standard": f"IPC-2222-Level-{dens}",
            "family": fam,
            "geometry": geom,
            "body_um": [bw_um, bh_um],
            "height_um": ht_um,
            "courtyard_um": [bw_um + 500, bh_um + 500],
            "mask_expansion_um": 60,
            "drill_um": drill_um,
            "pad_dia_um": dia_um,
        }

    raise ValueError(f"Unsupported IPC-7351 footprint family: {family!r}")


# ---------------------------------------------------------------------------
# Minimal S-expression parser shared by LibrePCB (.lp) importer
# ---------------------------------------------------------------------------
def parse_sexpr(text: str) -> list[Any]:
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch == ";":
            while i < n and text[i] != "\n":
                i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                else:
                    buf.append(text[j])
                    j += 1
            if j >= n:
                raise ValueError("Unterminated string in S-expression")
            tokens.append('"' + "".join(buf) + '"')
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()":
                j += 1
            tokens.append(text[i:j])
            i = j

    stack: list[list[Any]] = [[]]
    for tok in tokens:
        if tok == "(":
            node: list[Any] = []
            stack[-1].append(node)
            stack.append(node)
        elif tok == ")":
            if len(stack) == 1:
                raise ValueError("Unbalanced ')' in S-expression")
            stack.pop()
        elif tok.startswith('"') and tok.endswith('"'):
            stack[-1].append(tok[1:-1])
        else:
            stack[-1].append(tok)
    if len(stack) != 1:
        raise ValueError("Unclosed '(' in S-expression")
    return stack[0]


def _child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def _children(node: list[Any], tag: str) -> list[list[Any]]:
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def _atom(node: list[Any] | None, idx: int = 1, default: str = "") -> str:
    if not node or idx >= len(node) or isinstance(node[idx], list):
        return default
    return str(node[idx])


def _check_pad_overlaps(pads: list[tuple[int, int, int, int]]) -> None:
    for i, (x1, y1, w1, h1) in enumerate(pads):
        for j in range(i):
            x0, y0, w0, h0 = pads[j]
            if abs(x1 - x0) * 2 < (w1 + w0) and abs(y1 - y0) * 2 < (h1 + h0):
                raise ValueError(
                    f"Overlapping pads #{j + 1} ({x0},{y0} {w0}x{h0}) and #{i + 1} ({x1},{y1} {w1}x{h1})"
                )


def _sanitize_pin_name(raw: str, number: int) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", raw.strip().lstrip("~")).strip("_")
    if not s or not s[0].isalpha():
        s = f"P{number}_{s}" if s else f"P{number}"
    return s[:28]


def parse_librepcb_package(text: str) -> dict[str, Any]:
    """Parse a LibrePCB (CC0) `package.lp` file into exact pads and envelope."""
    roots = parse_sexpr(text)
    pkg = next((r for r in roots if isinstance(r, list) and r and r[0] == "librepcb_package"), None)
    if not pkg:
        raise ValueError("Not a valid (librepcb_package ...) file")
    name = _atom(_child(pkg, "name"))
    desc = _atom(_child(pkg, "description"))
    author = _atom(_child(pkg, "author"))
    version = _atom(_child(pkg, "version"), 1, "1.0")
    pad_names: dict[str, str] = {}
    for p in _children(pkg, "pad"):
        uid = _atom(p, 1)
        pname = _atom(_child(p, "name")) or uid
        pad_names[uid] = pname

    fps = _children(pkg, "footprint")
    if not fps:
        raise ValueError(f"LibrePCB package {name!r} has no (footprint ...)")
    fp = fps[0]
    pads: list[dict[str, Any]] = []
    for fpad in _children(fp, "pad"):
        uid = _atom(fpad, 1)
        pkg_pad = _atom(_child(fpad, "package_pad")) or uid
        pos = _child(fpad, "position")
        size = _child(fpad, "size")
        rot = float(_atom(_child(fpad, "rotation"), 1, "0"))
        if not pos or not size:
            continue
        x_mm, y_mm = float(_atom(pos, 1, "0")), float(_atom(pos, 2, "0"))
        w_mm, h_mm = float(_atom(size, 1, "0")), float(_atom(size, 2, "0"))
        if abs(rot % 180.0 - 90.0) < 1e-3:
            w_mm, h_mm = h_mm, w_mm
        hole = _child(fpad, "hole")
        drill_mm = float(_atom(_child(hole, "diameter"), 1, "0")) if hole else 0.0
        pads.append(
            {
                "uid": pkg_pad,
                "name": pad_names.get(pkg_pad, pkg_pad),
                "x_um": even_um(x_mm, -50000, 50000),
                "y_um": even_um(y_mm, -50000, 50000),
                "w_um": even_um(w_mm),
                "h_um": even_um(h_mm),
                "drill_um": even_um(drill_mm, 0, 10000) if drill_mm > 0 else 0,
            }
        )
    if len(pads) < 2:
        raise ValueError(f"LibrePCB package {name!r} has fewer than 2 pads")

    # Sort numeric pads canonically; keep non-numeric pads stable after numeric
    def _sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
        s = item["name"].strip()
        if s.isdigit():
            return (0, int(s), s)
        return (1, 0, s)

    pads.sort(key=_sort_key)
    _check_pad_overlaps([(p["x_um"], p["y_um"], p["w_um"], p["h_um"]) for p in pads])

    min_x = min(p["x_um"] - p["w_um"] // 2 for p in pads)
    max_x = max(p["x_um"] + p["w_um"] // 2 for p in pads)
    min_y = min(p["y_um"] - p["h_um"] // 2 for p in pads)
    max_y = max(p["y_um"] + p["h_um"] // 2 for p in pads)
    bw_um = even_um(max((max_x - min_x) / 1000.0 + 0.2, 1.0), 200, 100000)
    bh_um = even_um(max((max_y - min_y) / 1000.0 + 0.2, 1.0), 200, 100000)

    return {
        "name": name,
        "description": desc,
        "author": author,
        "version": version,
        "pads": pads,
        "body_um": [bw_um, bh_um],
        "geometry": "lands(" + ", ".join(f"{p['x_um']} {p['y_um']} {p['w_um']} {p['h_um']}" for p in pads) + ")",
    }


def parse_librepcb_device(text: str) -> dict[str, Any]:
    """Parse a LibrePCB (CC0) `device.lp` file mapping package pads to component signals."""
    roots = parse_sexpr(text)
    dev = next((r for r in roots if isinstance(r, list) and r and r[0] == "librepcb_device"), None)
    if not dev:
        raise ValueError("Not a valid (librepcb_device ...) file")
    pad_to_signal: dict[str, str] = {}
    for p in _children(dev, "pad"):
        pad_uid = _atom(p, 1)
        sig_uid = _atom(_child(p, "signal"))
        if pad_uid in pad_to_signal:
            raise ValueError(f"Duplicate pad mapping in LibrePCB device: {pad_uid}")
        pad_to_signal[pad_uid] = sig_uid
    return {
        "name": _atom(_child(dev, "name")),
        "description": _atom(_child(dev, "description")),
        "author": _atom(_child(dev, "author")),
        "version": _atom(_child(dev, "version"), 1, "1.0"),
        "pad_to_signal": pad_to_signal,
    }


def parse_librepcb_component(text: str) -> dict[str, dict[str, str]]:
    """Parse a LibrePCB (CC0) `component.lp` file to extract signal names & electrical roles."""
    roots = parse_sexpr(text)
    cmp_node = next((r for r in roots if isinstance(r, list) and r and r[0] == "librepcb_component"), None)
    if not cmp_node:
        raise ValueError("Not a valid (librepcb_component ...) file")
    signals: dict[str, dict[str, str]] = {}
    for sig in _children(cmp_node, "signal"):
        uid = _atom(sig, 1)
        sname = _atom(_child(sig, "name")) or uid
        role = _atom(_child(sig, "role"), 1, "passive").lower()
        signals[uid] = {"name": sname, "role": role}
    return signals


def _map_librepcb_role(name: str, raw_role: str) -> str:
    n = name.upper()
    if n in ("GND", "VSS", "AGND", "PGND", "DGND", "EP", "PAD") or n.startswith(("GND", "VSS")):
        return "ground_in"
    if n in ("VCC", "VDD", "VDDA", "VIN", "PVIN", "VBUS", "AVDD", "VDDIO") or n.startswith(("VCC", "VDD", "VIN")):
        return "power_in"
    if n in ("NC", "DNC") or n.startswith("NC"):
        return "nc"
    return {
        "input": "input",
        "output": "output",
        "inout": "io",
        "opendrain": "io",
        "power": "power_in",
        "passive": "passive",
    }.get(raw_role, "passive")


def import_librepcb_device(
    *,
    mpn: str,
    manufacturer: str,
    package_lp: str,
    device_lp: str | None = None,
    component_lp: str | None = None,
    height_um: int = 1200,
    datasheet_url: str = "",
    license_id: str = "CC0-1.0",
    supply_mv: list[int] | None = None,
    verified: bool = False,
) -> dict[str, Any]:
    """Convert a LibrePCB (CC0) package (+ optional device/component) into an AI-EDA device card."""
    if "CC-BY-SA" in license_id.upper():
        raise ValueError("LibrePCB importer is strictly for CC0 / permissive packages, not CC-BY-SA")
    if verified and not datasheet_url.startswith("https://"):
        raise ValueError("Verified certified card requires an https:// manufacturer datasheet_url")

    pkg = parse_librepcb_package(package_lp)
    dev = parse_librepcb_device(device_lp) if device_lp else None
    sigs = parse_librepcb_component(component_lp) if component_lp else {}

    pins: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for idx, pad in enumerate(pkg["pads"], start=1):
        sig_uid = dev["pad_to_signal"].get(pad["uid"], "") if dev else ""
        sig_info = sigs.get(sig_uid, {})
        raw_name = sig_info.get("name") or pad["name"]
        pname = _sanitize_pin_name(raw_name, idx)
        if pname in used_names:
            pname = f"{pname}_{idx}"
        used_names.add(pname)
        role = _map_librepcb_role(pname, sig_info.get("role", "passive"))
        pins.append({"number": idx, "name": pname, "role": role})

    pkg_ident = re.sub(r"[^A-Za-z0-9_]", "_", pkg["name"] or "LIBREPCB_PKG").strip("_") or "LIBREPCB_PKG"
    if not pkg_ident[0].isalpha():
        pkg_ident = "P_" + pkg_ident

    card: dict[str, Any] = {
        "format": 1,
        "mpn": mpn,
        "manufacturer": manufacturer,
        "revision": pkg["version"] or "1.0.0",
        "package": pkg_ident[:32],
        "geometry": pkg["geometry"],
        "body_um": pkg["body_um"],
        "height_um": int(height_um),
        "pins": pins,
        "constraints": {"bypass": [], "tie": []},
        "sources": [
            s for s in [datasheet_url, f"librepcb://{pkg['name']} ({license_id})"] if s
        ],
    }
    if any(p["role"] == "power_in" for p in pins):
        card["supply_mv"] = supply_mv or [3000, 3600]
    if verified:
        card["library_tier"] = "verified"
        card["verification"] = {
            "datasheet_url": datasheet_url,
            "package_source": f"LibrePCB CC0 ({pkg['name']}) cross-checked against datasheet",
            "pinout_verified": True,
            "dimensions_verified": True,
            "verified_pin_count": len(pins),
            "license": license_id,
        }
    else:
        card["provisional"] = True
    return card


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def seal_device_card(card: dict[str, Any], out_dir: Path) -> tuple[Path, str]:
    """Validate structural invariants and write `<MPN>.json` + `<MPN>.sha256`."""
    mpn = str(card.get("mpn") or "").strip()
    if not mpn or len(mpn) > 40 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", mpn):
        raise ValueError(f"Invalid AI-EDA MPN: {mpn!r}")
    tier = card.get("library_tier")
    if tier == "verified":
        if card.get("provisional") is True:
            raise ValueError(f"{mpn}: verified card cannot set provisional=true")
        ver = card.get("verification") or {}
        if not str(ver.get("datasheet_url", "")).startswith("https://"):
            raise ValueError(f"{mpn}: verified card requires https:// verification.datasheet_url")
        if ver.get("pinout_verified") is not True or ver.get("dimensions_verified") is not True:
            raise ValueError(f"{mpn}: verified card requires pinout_verified & dimensions_verified")
        if ver.get("verified_pin_count") != len(card.get("pins", [])):
            raise ValueError(f"{mpn}: verified_pin_count mismatch")
        if "CC-BY-SA" in str(ver.get("license", "")).upper():
            raise ValueError(f"{mpn}: CC-BY-SA cards must be isolated in third_party_kicad")
    elif tier == "third_party_kicad":
        lic = str(card.get("license", ""))
        if "CC-BY-SA-4.0" not in lic or "KiCad" not in lic or not str(card.get("attribution", "")).strip():
            raise ValueError(f"{mpn}: third_party_kicad requires CC-BY-SA-4.0 KiCad license & attribution")
    elif card.get("provisional") is not True:
        raise ValueError(f"{mpn}: non-core card must specify library_tier or provisional=true")

    out_dir.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(card, indent=2, ensure_ascii=False) + "\n"
    raw_bytes = raw.encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    json_path = out_dir / f"{mpn}.json"
    sha_path = out_dir / f"{mpn}.sha256"
    json_path.write_bytes(raw_bytes)
    sha_path.write_bytes((digest + "\n").encode("utf-8"))
    return json_path, digest
