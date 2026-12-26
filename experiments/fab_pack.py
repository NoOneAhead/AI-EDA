"""Board-house-ready manufacturing release packager (Gerber + Drill + SMT BOM + calibrated CPL).

Strictly uses public MPN -> LCSC order-code, JLCPCB Basic/Extended tier hint, and package
rotation-offset mappings only; never scrapes, caches, or redistributes third-party proprietary
symbol/footprint libraries.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

# Public MPN -> LCSC order-code + IPC-7351 -> JLCPCB SMT tape rotation offset (deg CCW)
# + public JLCPCB Basic vs Extended catalog tier hint (`basic: bool`).
# Callers can pass a custom JSON mapping file to extend or override entries without modifying code.
DEFAULT_SMT_MAP: dict[str, dict[str, Any]] = {
    # --- MCUs & Wireless ---
    "STM32F103C8T6": {"lcsc": "C8734", "rot_offset_deg": 0, "basic": False},
    "STM32F103C8T6TR": {"lcsc": "C8734", "rot_offset_deg": 0, "basic": False},
    "STM32F103CBT6": {"lcsc": "C8324", "rot_offset_deg": 0, "basic": False},
    "STM32F405VGT6": {"lcsc": "C15743", "rot_offset_deg": 0, "basic": False},
    "STM32F405RGT6": {"lcsc": "C15742", "rot_offset_deg": 0, "basic": False},
    "STM32F072C8T6": {"lcsc": "C81720", "rot_offset_deg": 0, "basic": False},
    "STM32G431CBU6": {"lcsc": "C529356", "rot_offset_deg": 0, "basic": False},
    "STM32G030F6P6": {"lcsc": "C724040", "rot_offset_deg": 0, "basic": False},
    "RP2040": {"lcsc": "C2040", "rot_offset_deg": 0, "basic": False},
    "ESP32-S3-WROOM-1": {"lcsc": "C2913202", "rot_offset_deg": 0, "basic": False},
    "ESP32-C3-MINI-1": {"lcsc": "C4134951", "rot_offset_deg": 0, "basic": False},
    # --- Power / Battery / Monitors / Inductors ---
    "TPS54302DDCR": {"lcsc": "C312142", "rot_offset_deg": 180, "basic": False},
    "TPS563201DDCR": {"lcsc": "C116592", "rot_offset_deg": 180, "basic": False},
    "TPS62130ARGTR": {"lcsc": "C128024", "rot_offset_deg": 0, "basic": False},
    "MP2315GJ-Z": {"lcsc": "C45889", "rot_offset_deg": 0, "basic": False},
    "LMR51420XDDCR": {"lcsc": "C5149201", "rot_offset_deg": 180, "basic": False},
    "TLV75533PDBVR": {"lcsc": "C484217", "rot_offset_deg": 180, "basic": False},
    "AP2112K-3.3TRG1": {"lcsc": "C51118", "rot_offset_deg": 180, "basic": False},
    "AMS1117-3.3": {"lcsc": "C6186", "rot_offset_deg": 0, "basic": True},
    "LM1117IMPX-3.3": {"lcsc": "C23984", "rot_offset_deg": 0, "basic": False},
    "XC6206P332MR": {"lcsc": "C2891841", "rot_offset_deg": 0, "basic": True},
    "TP4056": {"lcsc": "C16581", "rot_offset_deg": 0, "basic": False},
    "BQ24074RGTR": {"lcsc": "C54313", "rot_offset_deg": 0, "basic": False},
    "INA219AIDCNR": {"lcsc": "C87469", "rot_offset_deg": 0, "basic": False},
    "B0505S-1WR3": {"lcsc": "C85397", "rot_offset_deg": 0, "basic": False},
    "NR4018T2R2M": {"lcsc": "C913207", "rot_offset_deg": 0, "basic": False},
    "NR4018T4R7M": {"lcsc": "C92936", "rot_offset_deg": 0, "basic": False},
    "NR5040T100M": {"lcsc": "C49581196", "rot_offset_deg": 0, "basic": False},
    "NR6045T100M": {"lcsc": "C166133", "rot_offset_deg": 0, "basic": False},
    # --- Precision Analog / Sensors / References ---
    "OPA2333AIDR": {"lcsc": "C38732", "rot_offset_deg": 0, "basic": False},
    "LM358DR": {"lcsc": "C5423", "rot_offset_deg": 0, "basic": True},
    "MCP6002T-I_SN": {"lcsc": "C7377", "rot_offset_deg": 0, "basic": False},
    "MCP6002T-I/SN": {"lcsc": "C7377", "rot_offset_deg": 0, "basic": False},
    "ADS1115IDGSR": {"lcsc": "C37593", "rot_offset_deg": 0, "basic": False},
    "REF3030AIDBZR": {"lcsc": "C282859", "rot_offset_deg": 0, "basic": False},
    "TL431AIDBZR": {"lcsc": "C23892", "rot_offset_deg": 0, "basic": False},
    "BME280": {"lcsc": "C92489", "rot_offset_deg": 0, "basic": False},
    "TMP117AIDRVR": {"lcsc": "C699536", "rot_offset_deg": 0, "basic": False},
    # --- Isolation / Power Switches / Gate Drivers / Diodes / ESD ---
    "ISO1042DWVR": {"lcsc": "C2671714", "rot_offset_deg": 0, "basic": False},
    "ADUM1201ARZ": {"lcsc": "C529163", "rot_offset_deg": 0, "basic": False},
    "PC817X1NSZ0F": {"lcsc": "C5351", "rot_offset_deg": 0, "basic": False},
    "AO3400A": {"lcsc": "C20054", "rot_offset_deg": 0, "basic": True},
    "AO3401A": {"lcsc": "C15127", "rot_offset_deg": 0, "basic": True},
    "SI2302CDS": {"lcsc": "C15904", "rot_offset_deg": 0, "basic": True},
    "UCC27517DBVR": {"lcsc": "C130424", "rot_offset_deg": 180, "basic": False},
    "SS34": {"lcsc": "C8679", "rot_offset_deg": 0, "basic": True},
    "SS14": {"lcsc": "C2480", "rot_offset_deg": 0, "basic": True},
    "1N4148WS": {"lcsc": "C2128", "rot_offset_deg": 0, "basic": True},
    "BAT54S": {"lcsc": "C82211", "rot_offset_deg": 0, "basic": True},
    "PESD5V0S1UL": {"lcsc": "C155913", "rot_offset_deg": 0, "basic": False},
    "PRTR5V0U2X": {"lcsc": "C12333", "rot_offset_deg": 0, "basic": False},
    "USBLC6-2SC6": {"lcsc": "C7519", "rot_offset_deg": 180, "basic": True},
    "TPD2E2U06DCKR": {"lcsc": "C151883", "rot_offset_deg": 0, "basic": False},
    "ESD2CAN24DBZRQ1": {"lcsc": "C2891772", "rot_offset_deg": 0, "basic": False},
    "SMBJ24CA": {"lcsc": "C78388", "rot_offset_deg": 0, "basic": False},
    # --- Interfaces / Memory / Clocks ---
    "CP2102N-A02-GQFN24": {"lcsc": "C964632", "rot_offset_deg": 0, "basic": False},
    "CH340C": {"lcsc": "C84681", "rot_offset_deg": 0, "basic": True},
    "FT232RL": {"lcsc": "C490691", "rot_offset_deg": 0, "basic": False},
    "MAX3232ESE": {"lcsc": "C15846", "rot_offset_deg": 0, "basic": False},
    "TCAN332DR": {"lcsc": "C2061224", "rot_offset_deg": 0, "basic": False},
    "SN65HVD230DR": {"lcsc": "C12084", "rot_offset_deg": 0, "basic": False},
    "SN65HVD75DR": {"lcsc": "C128261", "rot_offset_deg": 0, "basic": False},
    "THVD1450DR": {"lcsc": "C2651783", "rot_offset_deg": 0, "basic": False},
    "MCP2515-I_SO": {"lcsc": "C12211", "rot_offset_deg": 0, "basic": False},
    "MCP2515-I/SO": {"lcsc": "C12211", "rot_offset_deg": 0, "basic": False},
    "LAN8720AI-CP": {"lcsc": "C41313", "rot_offset_deg": 0, "basic": False},
    "AT24C256C-SSHL-T": {"lcsc": "C13045", "rot_offset_deg": 0, "basic": False},
    "W25Q64JVSSIQ": {"lcsc": "C83140", "rot_offset_deg": 0, "basic": False},
    "W25Q128JVSIQ": {"lcsc": "C113767", "rot_offset_deg": 0, "basic": False},
    "DS3231SN": {"lcsc": "C9866", "rot_offset_deg": 0, "basic": False},
    "ABM8G-8.000MHZ-4Y-T3": {"lcsc": "C2905353", "rot_offset_deg": 0, "basic": False},
    "ABM8G-12.000MHZ-4Y-T3": {"lcsc": "C276421", "rot_offset_deg": 0, "basic": False},
    "ABM8G-16.000MHZ-4Y-T3": {"lcsc": "C1985423", "rot_offset_deg": 0, "basic": False},
    "ABM8G-25.000MHZ-4Y-T3": {"lcsc": "C398336", "rot_offset_deg": 0, "basic": False},
    "ABS07-32.768KHZ-T": {"lcsc": "C130253", "rot_offset_deg": 0, "basic": False},
    # --- Connectors & Electro-Mechanical ---
    "USB4110-GF-A": {"lcsc": "C2927037", "rot_offset_deg": 0, "basic": False},
    "USB4105-GF-A": {"lcsc": "C2765186", "rot_offset_deg": 0, "basic": False},
    "HR911105A": {"lcsc": "C12074", "rot_offset_deg": 0, "basic": False},
    "DM3AT-SF-PEJM5": {"lcsc": "C114218", "rot_offset_deg": 0, "basic": False},
    "B2B-XH-A": {"lcsc": "C158012", "rot_offset_deg": 0, "basic": False},
    "B3B-XH-A": {"lcsc": "C144394", "rot_offset_deg": 0, "basic": False},
    "B4B-XH-A": {"lcsc": "C144395", "rot_offset_deg": 0, "basic": False},
    "B6B-XH-A": {"lcsc": "C144397", "rot_offset_deg": 0, "basic": False},
    "S4B-XH-A": {"lcsc": "C157925", "rot_offset_deg": 0, "basic": False},
    "1984617": {"lcsc": "C290843", "rot_offset_deg": 0, "basic": False},
    "1984620": {"lcsc": "C290844", "rot_offset_deg": 0, "basic": False},
    "1984633": {"lcsc": "C290845", "rot_offset_deg": 0, "basic": False},
    "1984646": {"lcsc": "C290846", "rot_offset_deg": 0, "basic": False},
    "1984659": {"lcsc": "C290847", "rot_offset_deg": 0, "basic": False},
    "PTS645SM43SMTR92LFS": {"lcsc": "C221880", "rot_offset_deg": 0, "basic": False},
    "PJ-002A": {"lcsc": "C2961147", "rot_offset_deg": 0, "basic": False},
    "TSW-102-07-G-S": {"lcsc": "C7402729", "rot_offset_deg": 0, "basic": False},
    "TSW-103-07-G-S": {"lcsc": "C3335811", "rot_offset_deg": 0, "basic": False},
    "TSW-104-07-G-S": {"lcsc": "C3335156", "rot_offset_deg": 0, "basic": False},
    "TSW-106-07-G-S": {"lcsc": "C37208", "rot_offset_deg": 0, "basic": False},
    # --- 0603 Resistors ---
    "RC0603JR-070RL": {"lcsc": "C21189", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0710RL": {"lcsc": "C23090", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0722RL": {"lcsc": "C23345", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0747RL": {"lcsc": "C23145", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-07100RL": {"lcsc": "C22790", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-07120RL": {"lcsc": "C22787", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-07330RL": {"lcsc": "C23138", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-07470RL": {"lcsc": "C23179", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-071KL": {"lcsc": "C21190", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-072K2L": {"lcsc": "C21191", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-074K7L": {"lcsc": "C23162", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-075K1L": {"lcsc": "C23186", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0710KL": {"lcsc": "C25804", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0722KL": {"lcsc": "C25822", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-0747KL": {"lcsc": "C25824", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-07100KL": {"lcsc": "C25803", "rot_offset_deg": 0, "basic": True},
    "RC0603FR-071ML": {"lcsc": "C22935", "rot_offset_deg": 0, "basic": True},
    # --- 0402 Resistors ---
    "RC0402JR-070RL": {"lcsc": "C17168", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-0722RL": {"lcsc": "C25075", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-071KL": {"lcsc": "C11702", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-074K7L": {"lcsc": "C25905", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-075K1L": {"lcsc": "C25906", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-0710KL": {"lcsc": "C25744", "rot_offset_deg": 0, "basic": True},
    "RC0402FR-07100KL": {"lcsc": "C25790", "rot_offset_deg": 0, "basic": True},
    # --- Capacitors (0402 / 0603 / 0805 / 1206) ---
    "C0603C100J5GACTU": {"lcsc": "C1634", "rot_offset_deg": 0, "basic": True},
    "C0603C180J5GACTU": {"lcsc": "C1647", "rot_offset_deg": 0, "basic": True},
    "C0603C220J5GACTU": {"lcsc": "C1653", "rot_offset_deg": 0, "basic": True},
    "C0603C101J5GACTU": {"lcsc": "C14858", "rot_offset_deg": 0, "basic": True},
    "C0603C102K5RACTU": {"lcsc": "C1588", "rot_offset_deg": 0, "basic": True},
    "C0603C103K5RACTU": {"lcsc": "C57112", "rot_offset_deg": 0, "basic": True},
    "C0603C104K5RACTU": {"lcsc": "C14663", "rot_offset_deg": 0, "basic": True},
    "C0603C105K4RACTU": {"lcsc": "C15849", "rot_offset_deg": 0, "basic": True},
    "C0603C475K8PACTU": {"lcsc": "C19666", "rot_offset_deg": 0, "basic": True},
    "C0402C104K4RACTU": {"lcsc": "C1525", "rot_offset_deg": 0, "basic": True},
    "C0402C105K8PACTU": {"lcsc": "C52923", "rot_offset_deg": 0, "basic": True},
    "CL05A106MQ5NUNC": {"lcsc": "C15525", "rot_offset_deg": 0, "basic": True},
    "C0805C106K4PACTU": {"lcsc": "C15850", "rot_offset_deg": 0, "basic": True},
    "C0805C226M4PACTU": {"lcsc": "C45783", "rot_offset_deg": 0, "basic": True},
    "CL31A106KBHNNNE": {"lcsc": "C13585", "rot_offset_deg": 0, "basic": True},
    "CL31A226KAHNNNE": {"lcsc": "C12891", "rot_offset_deg": 0, "basic": True},
    # --- Ferrite Bead & Indicator LEDs ---
    "BLM18PG121SN1D": {"lcsc": "C14709", "rot_offset_deg": 0, "basic": True},
    "LTST-C191KGKT": {"lcsc": "C72043", "rot_offset_deg": 0, "basic": True},
    "LTST-C191KRKT": {"lcsc": "C125099", "rot_offset_deg": 0, "basic": True},
    "LTST-C191TBKT": {"lcsc": "C72041", "rot_offset_deg": 0, "basic": True},
    "LTST-C191KSKT": {"lcsc": "C125100", "rot_offset_deg": 0, "basic": True},
}

# Package-family fallback rotation offsets (deg CCW) for JLCPCB SMT orientation calibration
DEFAULT_PACKAGE_OFFSETS: dict[str, int] = {
    "SOT23_5": 180,
    "SOT23_6": 180,
    "DBV0005A": 180,
    "DBV0006A": 180,
    "DDC0006A": 180,
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mm(um: float) -> float:
    return round(float(um) / 1000.0, 4)


def _is_tht_part(part: dict[str, Any]) -> bool:
    pkg = part.get("package") or {}
    params = pkg.get("parameters") or {}
    if str(params.get("mount") or "").upper() == "THT":
        return True
    lands = pkg.get("lands") or {}
    for ld in lands.values():
        if ld.get("pth_um") or ld.get("drill") or ld.get("hole_um") or ld.get("pth"):
            return True
    kind = str(pkg.get("kind") or "").upper()
    return bool(re.search(r"TSW|PHOENIX|JST_XH|HEADER|HDR|PINHEADER|RJ45_MAG|DC_JACK|SIP4", kind))


def _synthesize_silkscreen_gbr(design: dict[str, Any], face_bottom: bool = False) -> str:
    """Synthesize a clean RS-274X component outline + Pin-1 silkscreen Gerber directly from design.json."""
    b = design["board"]
    bw_um, bh_um = b["size"]
    lines: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    for p in b.get("parts") or []:
        if bool(p.get("bottom", False)) != face_bottom:
            continue
        pkg = p.get("package") or {}
        body = pkg.get("body") or [1200, 900]
        bo = pkg.get("body_offset") or [0, 0]
        ax, ay = int(p["at"][0]), int(p["at"][1])
        rot = int(p.get("rot", 0)) % 360
        side = -1 if face_bottom else 1

        def xf(u: int, v: int) -> tuple[int, int]:
            ux = (u + int(bo[0])) * side
            vy = v + int(bo[1])
            if rot == 90:
                rx, ry = -vy, ux
            elif rot == 180:
                rx, ry = -ux, -vy
            elif rot == 270:
                rx, ry = vy, -ux
            else:
                rx, ry = ux, vy
            return (ax + rx, ay + ry)

        hw, hh = int(body[0]) // 2 + 120, int(body[1]) // 2 + 120
        corners = [xf(-hw, -hh), xf(hw, -hh), xf(hw, hh), xf(-hw, hh), xf(-hw, -hh)]
        for a, z in zip(corners, corners[1:]):
            if 150 <= a[0] <= bw_um - 150 and 150 <= a[1] <= bh_um - 150 and 150 <= z[0] <= bw_um - 150 and 150 <= z[1] <= bh_um - 150:
                lines.append((a, z, 120))
        # Pin-1 dot on corner (-hw, +hh)
        p1 = xf(-hw - 180, hh + 180)
        if 200 <= p1[0] <= bw_um - 200 and 200 <= p1[1] <= bh_um - 200:
            lines.append((p1, (p1[0] + 100, p1[1]), 220))

    func = "Legend,Bot" if face_bottom else "Legend,Top"
    out = [
        "G04 AI-EDA generated assembly silkscreen*",
        f"%TF.FileFunction,{func}*%",
        "%TF.FilePolarity,Positive*%",
        "%FSLAX46Y46*%",
        "%MOMM*%",
        "%LPD*%",
        "%ADD10C,0.120*%",
        "%ADD11C,0.220*%",
        "G01*",
    ]
    for a, z, w in lines:
        out.append("D11*" if w >= 200 else "D10*")
        out.append(f"X{a[0] * 1000}Y{a[1] * 1000}D02*")
        out.append(f"X{z[0] * 1000}Y{z[1] * 1000}D01*")
    out.append("M02*")
    return "\n".join(out) + "\n"


def _standard_gerber_name(raw_name: str, layers: int) -> str | None:
    if raw_name == "Outline.gbr":
        return "Edge_Cuts.gko"
    if raw_name == "Silk1.gbr":
        return "F_SilkS.gto"
    if raw_name == f"Silk{layers}.gbr":
        return "B_SilkS.gbo"
    if raw_name == "Mask1.gbr":
        return "F_Mask.gts"
    if raw_name == f"Mask{layers}.gbr":
        return "B_Mask.gbs"
    if raw_name == "Paste1.gbr":
        return "F_Paste.gtp"
    if raw_name == f"Paste{layers}.gbr":
        return "B_Paste.gbp"
    if raw_name == "L1.gbr":
        return "F_Cu.gtl"
    if raw_name == f"L{layers}.gbr":
        return "B_Cu.gbl"
    m = re.fullmatch(r"L(\d+)\.gbr", raw_name)
    if m:
        idx = int(m.group(1))
        if 1 < idx < layers:
            return f"In{idx - 1}_Cu.g{idx}l"
    if raw_name.endswith(".drl"):
        return raw_name
    return None


def _validate_gerber(name: str, text: str) -> None:
    if "%FSLAX46Y46*%" not in text or "%MOMM*%" not in text or "M02*" not in text:
        raise ValueError(f"Invalid RS-274X Gerber file {name}: missing mandatory header/M02")


def _validate_drill(name: str, text: str) -> None:
    if not text.startswith("M48") or "M30" not in text:
        raise ValueError(f"Invalid Excellon drill file {name}: missing M48/M30")


def build_fab_release(
    project_dir: Path,
    *,
    out_dir: Path | None = None,
    smt_map_path: Path | None = None,
    enable_lcsc_mapping: bool = True,
    apply_jlc_rotation_calibration: bool = True,
) -> dict[str, Any]:
    """Package Gerber ZIP + BOM_SMT.csv + CPL_SMT.csv + fab_manifest.json from a verified AI-EDA project."""
    design_path = project_dir / "design.json"
    cam_dir = project_dir / "cam"
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json in {project_dir}")
    if not cam_dir.is_dir():
        raise FileNotFoundError(f"Missing cam/ directory in {project_dir}")

    design = json.loads(design_path.read_text(encoding="utf-8"))
    board = design["board"]
    layers = len(board["copper"])
    bw_mm, bh_mm = _mm(board["size"][0]), _mm(board["size"][1])

    smt_map = dict(DEFAULT_SMT_MAP)
    if smt_map_path is not None:
        custom = json.loads(smt_map_path.read_text(encoding="utf-8"))
        if not isinstance(custom, dict):
            raise ValueError("Custom SMT mapping JSON must be an object mapping MPN -> {lcsc, rot_offset_deg, basic}")
        smt_map.update(custom)

    rel_dir = out_dir or (project_dir / "fab_release")
    gerber_dir = rel_dir / "gerbers"
    gerber_dir.mkdir(parents=True, exist_ok=True)

    # 1. Collect & standardize Gerbers + Excellon Drills
    gerber_files: dict[str, bytes] = {}
    for f in sorted(cam_dir.iterdir()):
        if not f.is_file():
            continue
        std_name = _standard_gerber_name(f.name, layers)
        if not std_name:
            continue
        txt = f.read_text(encoding="utf-8")
        if std_name.endswith(".drl"):
            _validate_drill(std_name, txt)
        else:
            _validate_gerber(std_name, txt)
        raw_bytes = txt.encode("utf-8")
        gerber_files[std_name] = raw_bytes
        (gerber_dir / std_name).write_bytes(raw_bytes)

    has_bottom_parts = any(p.get("bottom") for p in board.get("parts") or [])
    silkscreen_source = "cam_native" if "F_SilkS.gto" in gerber_files else None

    # Prefer gerbonara-verified, 0-pad-overlap silkscreen from silk_cam/ when present
    silk_cam_dir = project_dir / "silk_cam"
    pad_aware_top = silk_cam_dir / "Silk1.gbr"
    if pad_aware_top.is_file():
        txt_top = pad_aware_top.read_text(encoding="utf-8")
        _validate_gerber("F_SilkS.gto", txt_top)
        b_top = txt_top.encode("utf-8")
        gerber_files["F_SilkS.gto"] = b_top
        (gerber_dir / "F_SilkS.gto").write_bytes(b_top)
        silkscreen_source = "gerbonara_pad_aware"

    if has_bottom_parts:
        pad_aware_bot = next(
            (p for p in (silk_cam_dir / "Silk2.gbr", silk_cam_dir / f"Silk{layers}.gbr") if p.is_file()),
            None,
        )
        if pad_aware_bot is not None:
            txt_bot = pad_aware_bot.read_text(encoding="utf-8")
            _validate_gerber("B_SilkS.gbo", txt_bot)
            b_bot = txt_bot.encode("utf-8")
            gerber_files["B_SilkS.gbo"] = b_bot
            (gerber_dir / "B_SilkS.gbo").write_bytes(b_bot)

    # Synthesize top/bottom silkscreen only if neither CAM nor silk_cam provided legend
    if "F_SilkS.gto" not in gerber_files:
        silk_top = _synthesize_silkscreen_gbr(design, face_bottom=False)
        _validate_gerber("F_SilkS.gto", silk_top)
        b_top = silk_top.encode("utf-8")
        gerber_files["F_SilkS.gto"] = b_top
        (gerber_dir / "F_SilkS.gto").write_bytes(b_top)
        silkscreen_source = "synthesized_outline"
    if has_bottom_parts and "B_SilkS.gbo" not in gerber_files:
        silk_bot = _synthesize_silkscreen_gbr(design, face_bottom=True)
        _validate_gerber("B_SilkS.gbo", silk_bot)
        b_bot = silk_bot.encode("utf-8")
        gerber_files["B_SilkS.gbo"] = b_bot
        (gerber_dir / "B_SilkS.gbo").write_bytes(b_bot)
        if silkscreen_source == "gerbonara_pad_aware":
            silkscreen_source = "gerbonara_pad_aware_top_only"

    required_fab = ["F_Cu.gtl", "B_Cu.gbl", "F_Mask.gts", "B_Mask.gbs", "Edge_Cuts.gko"]
    missing_fab = [k for k in required_fab if k not in gerber_files]
    if missing_fab:
        raise ValueError(f"Incomplete fabrication package, missing: {missing_fab}")

    zip_path = rel_dir / "gerbers.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(gerber_files.items()):
            zf.writestr(name, data)

    # 2. Generate grouped SMT BOM (JLCPCB / PCBWay compatible) & calibrated Pick-and-Place CPL
    parts = board.get("parts") or []
    verified_map = design.get("verified_parts") or {}
    prov_map = design.get("provisional_parts") or {}
    kicad_map = design.get("third_party_kicad_parts") or {}

    bom_groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    bom_meta: dict[tuple[str, str, str], dict[str, str]] = {}
    cpl_rows: list[dict[str, Any]] = []
    mapped_lcsc_count = 0
    lcsc_basic_count = 0
    lcsc_extended_count = 0
    calibrated_count = 0

    for p in sorted(parts, key=lambda x: str(x["id"])):
        ref = str(p["id"])
        mpn = str(p["mpn"])
        pkg = p.get("package") or {}
        pkg_kind = str(pkg.get("kind") or "UNKNOWN")
        params = pkg.get("parameters") or {}
        val = str(params.get("value") or mpn)
        bottom = bool(p.get("bottom", False))
        x_mm, y_mm = _mm(p["at"][0]), _mm(p["at"][1])
        if not (-2.0 <= x_mm <= bw_mm + 2.0 and -2.0 <= y_mm <= bh_mm + 2.0):
            raise ValueError(f"CPL coordinate out of board bounds for {ref}: ({x_mm}, {y_mm}) mm vs {bw_mm}x{bh_mm} mm")

        tier = (
            "provisional" if mpn in prov_map
            else "third_party_kicad" if mpn in kicad_map
            else "verified" if mpn in verified_map
            else "core"
        )
        maker = (
            (verified_map.get(mpn) or prov_map.get(mpn) or kicad_map.get(mpn) or {}).get("manufacturer", "")
        )
        entry = smt_map.get(mpn) or {}
        lcsc = str(entry.get("lcsc") or "") if enable_lcsc_mapping else ""
        if lcsc:
            mapped_lcsc_count += 1
            if entry.get("basic") is True:
                lcsc_tier = "Basic"
                lcsc_basic_count += 1
            else:
                lcsc_tier = "Extended"
                lcsc_extended_count += 1
        else:
            lcsc_tier = ""

        if apply_jlc_rotation_calibration:
            if "rot_offset_deg" in entry:
                rot_off = int(entry["rot_offset_deg"])
            else:
                rot_off = int(DEFAULT_PACKAGE_OFFSETS.get(pkg_kind, 0))
        else:
            rot_off = 0
        if rot_off != 0:
            calibrated_count += 1

        raw_rot = int(p.get("rot", 0)) % 360
        # Bottom parts are mirrored across X in PCB view before CCW placement rotation
        base_rot = (-raw_rot) % 360 if bottom else raw_rot
        cal_rot = (base_rot + rot_off) % 360
        mount = "THT" if _is_tht_part(p) else "SMT"

        gkey = (val, pkg_kind, mpn)
        bom_groups[gkey].append(ref)
        bom_meta[gkey] = {
            "manufacturer": maker,
            "lcsc": lcsc,
            "lcsc_tier": lcsc_tier,
            "tier": tier,
            "mount": mount,
        }
        cpl_rows.append(
            {
                "Designator": ref,
                "Mid X": f"{x_mm:.4f}mm",
                "Mid Y": f"{y_mm:.4f}mm",
                "Layer": "Bottom" if bottom else "Top",
                "Rotation": cal_rot,
                "MPN": mpn,
                "Package": pkg_kind,
                "Rotation_Offset_Deg": rot_off,
                "Mount": mount,
            }
        )

    bom_buf = io.StringIO()
    bom_writer = csv.writer(bom_buf, lineterminator="\n")
    bom_writer.writerow(
        [
            "Comment",
            "Designator",
            "Footprint",
            "MPN",
            "Manufacturer",
            "LCSC Part #",
            "Quantity",
            "Mount",
            "Library Tier",
            "LCSC Library Tier",
        ]
    )
    bom_refs_check: set[str] = set()
    for (val, pkg_kind, mpn), refs in sorted(bom_groups.items(), key=lambda item: item[1][0]):
        meta = bom_meta[(val, pkg_kind, mpn)]
        bom_refs_check.update(refs)
        bom_writer.writerow(
            [
                val,
                ",".join(refs),
                pkg_kind,
                mpn,
                meta["manufacturer"],
                meta["lcsc"],
                len(refs),
                meta["mount"],
                meta["tier"],
                meta["lcsc_tier"],
            ]
        )
    bom_bytes = bom_buf.getvalue().encode("utf-8")
    (rel_dir / "BOM_SMT.csv").write_bytes(bom_bytes)

    cpl_buf = io.StringIO()
    cpl_cols = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "MPN", "Package", "Rotation_Offset_Deg", "Mount"]
    cpl_writer = csv.DictWriter(cpl_buf, fieldnames=cpl_cols, lineterminator="\n")
    cpl_writer.writeheader()
    cpl_refs_check: set[str] = set()
    for row in cpl_rows:
        cpl_refs_check.add(row["Designator"])
        cpl_writer.writerow(row)
    cpl_bytes = cpl_buf.getvalue().encode("utf-8")
    (rel_dir / "CPL_SMT.csv").write_bytes(cpl_bytes)

    design_refs = {str(p["id"]) for p in parts}
    if bom_refs_check != design_refs or cpl_refs_check != design_refs:
        raise RuntimeError("BOM/CPL refdes parity check failed against design.json")

    manifest = {
        "schema": "FabReleasePack/1",
        "board_mm": [bw_mm, bh_mm],
        "layers": layers,
        "parts_total": len(parts),
        "smt_parts": sum(1 for r in cpl_rows if r["Mount"] == "SMT"),
        "tht_parts": sum(1 for r in cpl_rows if r["Mount"] == "THT"),
        "lcsc_mapping_enabled": enable_lcsc_mapping,
        "lcsc_mapped_parts": mapped_lcsc_count,
        "lcsc_unmapped_parts": len(parts) - mapped_lcsc_count,
        "lcsc_basic_parts": lcsc_basic_count,
        "lcsc_extended_parts": lcsc_extended_count,
        "rotation_calibration_applied": apply_jlc_rotation_calibration,
        "rotation_calibrated_parts": calibrated_count,
        "silkscreen_source": silkscreen_source,
        "compliance_notice": "Public MPN/LCSC order-code and SMT rotation-offset mapping only; no third-party proprietary symbol/footprint files scraped or bundled.",
        "files": {
            "gerbers.zip": {"bytes": zip_path.stat().st_size, "sha256": _sha256_bytes(zip_path.read_bytes()), "members": sorted(gerber_files.keys())},
            "BOM_SMT.csv": {"bytes": len(bom_bytes), "sha256": _sha256_bytes(bom_bytes)},
            "CPL_SMT.csv": {"bytes": len(cpl_bytes), "sha256": _sha256_bytes(cpl_bytes)},
        },
        "readback_checks": {
            "gerber_headers_ok": True,
            "drill_headers_ok": True,
            "bom_cpl_design_parity_ok": True,
            "cpl_bounds_ok": True,
            "pad_aware_silkscreen": silkscreen_source == "gerbonara_pad_aware",
        },
    }
    (rel_dir / "fab_manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build board-house-ready Gerber + Drill + SMT BOM + calibrated CPL package.")
    ap.add_argument("project_dir", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--smt-map", type=Path, default=None)
    ap.add_argument("--no-lcsc", action="store_true")
    ap.add_argument("--no-rot-cal", action="store_true")
    args = ap.parse_args(argv)
    m = build_fab_release(
        args.project_dir,
        out_dir=args.out,
        smt_map_path=args.smt_map,
        enable_lcsc_mapping=not args.no_lcsc,
        apply_jlc_rotation_calibration=not args.no_rot_cal,
    )
    print(json.dumps(m, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
