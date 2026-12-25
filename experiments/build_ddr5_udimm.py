"""JEDEC MO-329 DDR5-5600 16GB (1Rx8) 288-Pin 10-Layer Full 64-Bit UDIMM Builder & End-to-End Verifier.

Generates workspace provisional cards (strictly isolated in `AIEDA_PROVISIONAL_DIR` with `.sha256`
sidecars; never modifying the sealed core or 130-part verified catalog) for DDR5 active ICs and
288-pin gold edge fingers, combines them with certified passives, synthesizes & routes a
10-layer 1.270 mm (`JEDEC-MO329-10L-1.27mm`, 4 solid planes `L2:GND / L4:VDDQ / L7:VDD / L9:GND`,
6 controlled-impedance 80-ohm routing layers) FULL 64-BIT DDR5-5600 UDIMM (64 DQ + 8 DM_N +
16 coupled DQS + 14 CA + 4 CK + 2 CS_N + PMIC5100 + SPD5118) through `aieda.exe hdi -`,
and runs the complete commercial verification toolchain:
  - `commercial_export` (Gerber ZIP w/ pad-aware silkscreen, SMT BOM/CPL, KiCad 8/9 + live `kicad-cli`
    PCB DRC & Sch ERC, EasyEDA Pro + EasyEDA Standard `docType: "3"` export, L4 electrical audit)
  - `export_3d` (STEP AP214 + glTF 2.0 GLB matte-black ENIG)
  - Standalone WebGL PBR 3D HTML viewer (`ddr5-udimm-16gb-10L-3d.html`)

Engineering honesty contract:
  - Because `MT60B2G8HB-48B`, `P8911-Y0Z`, `SPD5118-Y1B`, `XAL4020-102ME`, `RC0402FR-07240RL`,
    and the 288-pin edge-finger banks are provisional workspace cards (and true DDR5-5600 mass
    production additionally requires ultra-low-loss laminate, full 3D IBIS-AMI/S-parameter SI/PDN
    simulation, fabricator impedance coupon verification, and lab VNA/eye signoff),
    `library_tier="provisional"`, `measured=false`, `qualified=false`, and `production=false`
    are strictly preserved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
EXP_DIR = Path(__file__).resolve().parent
if str(EXP_DIR) not in sys.path:
    sys.path.insert(0, str(EXP_DIR))

import export_3d
import pcb_live
import verify_commercial_4l as v4


def _seal_card(card: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{card['mpn']}.json"
    raw = (json.dumps(card, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    path.with_suffix(".sha256").write_text(f"{digest}\n", encoding="utf-8")
    return path


def _make_dram_fbga82() -> dict[str, Any]:
    """Micron MT60B2G8HB-48B 16Gb x8 DDR5 SDRAM, portrait FBGA-82 (9.0 x 11.0 mm, 0.80 mm pitch).

    Follows JEDEC MO-210 split-wing ballout: left 3 columns (u=-3600,-2800,-2000 um) +
    wide 4.0 mm empty center escape channel + right 3 columns (u=+2000,+2800,+3600 um)
    across 13 rows (v=-4800..+4800 um, 78 balls) + 4 inner power/GND anchor balls = 82 balls.
    """
    rows = [-4800 + 800 * r for r in range(13)]  # -4800 .. +4800 um (v=-4800 faces gold fingers!)
    cols_l = [-3600, -2800, -2000]
    cols_r = [2000, 2800, 3600]
    coords: list[tuple[int, int]] = []
    # Order lower rows (near edge fingers) first for clean signal pin assignment
    for v in rows:
        for u in cols_l + cols_r:
            coords.append((u, v))
    coords.extend([(-1200, -4800), (1200, -4800), (-1200, 4800), (1200, 4800)])
    assert len(coords) == 82

    # Full 64-bit x8 pin mapping across the 4 outer/center-channel escape columns
    # (u=-3600,-2000,+2000,+3600 um) + bottom center-mouth DQS_T/C anchor balls (±1200,-4800),
    # keeping middle columns (u=±2800 um) as physical RFU balls so ALL 34 active balls escape
    # cleanly outward or into the 4.0 mm center channel on 10L 0.20mm/0.60mm IPC vias.
    pin_spec: dict[int, tuple[str, str]] = {
        # Row 0 (v=-4800, bottom edge facing gold fingers): wide-open center mouth for coupled DQS_T/C!
        0: ("VDDQ_1", "power_in"),
        5: ("DQ0", "io"),
        78: ("DQS_T", "io"),
        79: ("DQS_C", "io"),
        # Row 1 (v=-4000): DQ1..DQ4
        6: ("DQ1", "io"),
        8: ("DQ2", "io"),
        9: ("DQ3", "io"),
        11: ("DQ4", "io"),
        # Row 2 (v=-3200): DQ5, VSS_1, DM_N, DQ6
        12: ("DQ5", "io"),
        14: ("VSS_1", "ground_in"),
        15: ("DM_N", "io"),
        17: ("DQ6", "io"),
        # Row 3 (v=-2400): DQ7, VDDQ_2, VSS_2
        18: ("DQ7", "io"),
        20: ("VDDQ_2", "passive"),
        23: ("VSS_2", "ground_in"),
        # Row 5 (v=-800): VDDQ_3, VSS_3, CA0, CA1
        30: ("VDDQ_3", "passive"),
        32: ("VSS_3", "ground_in"),
        33: ("CA0", "input"),
        35: ("CA1", "input"),
        # Row 7 (v=+800): CA2, CA3, CA4, CA5
        42: ("CA2", "input"),
        44: ("CA3", "input"),
        45: ("CA4", "input"),
        47: ("CA5", "input"),
        # Row 9 (v=+2400): CA6, CS_N, VSS_4, RESET_N
        54: ("CA6", "input"),
        56: ("CS_N", "input"),
        57: ("VSS_4", "ground_in"),
        59: ("RESET_N", "input"),
        # Row 10 (v=+3200): ZQ on upper-right edge so R_ZQ sits above DRAM, keeping lower DQS corridor wide open!
        65: ("ZQ", "passive"),
        # Row 11 (v=+4000): ALERT_N, VDD_2, VPP_1
        66: ("ALERT_N", "io"),
        68: ("VDD_2", "passive"),
        71: ("VPP_1", "power_in"),
        # Row 12 (v=+4800, top edge facing upper bypass & clock spine): VDD_1, CK_T/C
        72: ("VDD_1", "power_in"),
        74: ("CK_T", "input"),
        75: ("CK_C", "input"),
    }

    pins = []
    land_tokens = []
    for idx, (u, v) in enumerate(coords):
        pname, prole = pin_spec.get(idx, (f"RFU_{idx + 1}", "nc"))
        pins.append({"number": idx + 1, "name": pname, "role": prole})
        # 320 um JEDEC MO-210 NSMD ball pad on 800 um pitch (105.7 um diagonal dogbone gap to 600 um via)
        land_tokens.append(f"{u} {v} 320 320")

    return {
        "format": 1,
        "provisional": True,
        "mpn": "MT60B2G8HB-48B",
        "manufacturer": "Micron Technology",
        "revision": "provisional-ddr5-fbga82-3",
        "package": "FBGA82_DDR5",
        "geometry": f"lands({', '.join(land_tokens)})",
        "body_um": [9000, 11000],
        "height_um": 1200,
        "supply_mv": [1045, 1900],
        "pins": pins,
        "constraints": {
            "bypass": [
                {"pin": "VDD_1", "return": "VSS_4", "value": "100nF", "center_um": 14000, "trace_um": 24000},
                {"pin": "VDDQ_1", "return": "VSS_2", "value": "100nF", "center_um": 14000, "trace_um": 24000},
                {"pin": "VPP_1", "return": "VSS_4", "value": "100nF", "center_um": 14000, "trace_um": 24000},
            ],
            "tie": [],
        },
        "parameters": {
            "type": "dram",
            "standard": "DDR5-5600",
            "density_gb": 16,
            "org": "2Gx8",
        },
        "sources": [
            "https://www.micron.com/products/memory/dram-components/ddr5-sdram",
            "openhardwareatlas://board/818b9766ca573ec825079e4a (KarpelesLab/guide ddr5-testbed MT60B2G8HB-48B:A BGA-82_11x9mm)",
        ],
    }


def _make_pmic5100() -> dict[str, Any]:
    """Renesas P8911 / JEDEC JESD301-1 PMIC5100 DDR5 On-DIMM PMIC, QFN-32+EP (5.0 x 5.0 mm, 0.50 mm pitch)."""
    # 32 peripheral pins + 1 exposed pad = 33 pins, active signal pins staggered >=1.0 mm apart!
    pin_defs = [
        # West (1..8, directly facing L_VDD upper & SPD5118 lower): SW_VDD, VOUT_1V8, LSCL, LSDA
        ("SW_VDD_1", "passive"),
        ("NC_2", "nc"),
        ("VOUT_1V8", "source(1.8V)"),
        ("NC_4", "nc"),
        ("LSCL", "io"),
        ("NC_6", "nc"),
        ("LSDA", "io"),
        ("NC_8", "nc"),
        # South (9..16, facing 5V gold fingers): VIN_BULK1, PGND_IN, VR_EN, PWR_GOOD (corner!)
        ("NC_9", "nc"),
        ("VIN_BULK1", "power_in"),
        ("NC_11", "nc"),
        ("PGND_IN", "ground_in"),
        ("VR_EN", "input"),
        ("NC_14", "nc"),
        ("NC_15", "nc"),
        ("PWR_GOOD", "output"),
        # East (17..24, facing L_VPP & L_VDDQ)
        ("SW_VPP", "passive"),
        ("NC_18", "nc"),
        ("FB_VPP", "input"),
        ("NC_20", "nc"),
        ("FB_VDDQ", "input"),
        ("NC_22", "nc"),
        ("SW_VDDQ_1", "passive"),
        ("NC_24", "nc"),
        # North (25..32)
        ("NC_25", "nc"),
        ("GSI_N", "output"),
        ("NC_27", "nc"),
        ("AGND_2", "ground_in"),
        ("NC_29", "nc"),
        ("FB_VDD", "input"),
        ("NC_31", "nc"),
        ("NC_32", "nc"),
        # Center thermal pad (33)
        ("EP", "ground_in"),
    ]
    return {
        "format": 1,
        "provisional": True,
        "mpn": "P8911-Y0Z",
        "manufacturer": "Renesas Electronics",
        "revision": "provisional-pmic5100-1",
        "package": "QFN32_EP",
        "geometry": "qfn(32,0.5mm,4.9mm,0.822mm,0.216mm,2.6mm)",
        "body_um": [5822, 5822],
        "height_um": 850,
        "supply_mv": [4250, 5500],
        "pins": [{"number": i + 1, "name": n, "role": r} for i, (n, r) in enumerate(pin_defs)],
        "constraints": {
            "bypass": [
                {"pin": "VIN_BULK1", "return": "PGND_IN", "value": "10uF", "center_um": 14000, "trace_um": 24000},
            ],
            "tie": [],
        },
        "parameters": {
            "type": "pmic",
            "vout_mv": 1800,
            "standard": "JEDEC_JESD301-1_PMIC5100",
            "rails": ["VDD_1V1", "VDDQ_1V1", "VPP_1V8", "V1V8_MGMT"],
        },
        "sources": [
            "https://www.renesas.com/en/products/memory-interface-products/ddr5-dimm-chipsets/p8911-pmic5100-power-management-ic-ddr5-udimm-sodimm",
        ],
    }


def _make_spd5118() -> dict[str, Any]:
    """JEDEC JESD300-5 SPD5118 Hub + Thermal Sensor, DFN-8+EP (3.0 x 3.6 mm, 0.80 mm pitch)."""
    # 8 peripheral pins (left 4, right 4) at 0.80 mm pitch + EP = 9 pins
    # Right side ordered so LSCL/LSDA (upper) face U_PMIC directly and VBIAS (bottom-right) faces C_SPD cleanly!
    lands = [
        "-1350 1200 700 360",   # 1 HSCL
        "-1350 400 700 360",    # 2 HSDA
        "-1350 -400 700 360",   # 3 HSA
        "-1350 -1200 700 360",  # 4 VSS
        "1350 -1200 700 360",   # 5 VBIAS (bottom-right, directly above C_SPD!)
        "1350 -400 700 360",    # 6 VIO
        "1350 400 700 360",     # 7 LSDA (upper-right, facing U_PMIC!)
        "1350 1200 700 360",    # 8 LSCL (upper-right, facing U_PMIC!)
        "0 0 1100 1800",        # 9 EP
    ]
    pin_defs = [
        ("HSCL", "io"),
        ("HSDA", "io"),
        ("HSA", "input"),
        ("VSS", "ground_in"),
        ("VBIAS", "power_in"),
        ("VIO", "passive"),
        ("LSDA", "io"),
        ("LSCL", "io"),
        ("EP", "ground_in"),
    ]
    return {
        "format": 1,
        "provisional": True,
        "mpn": "SPD5118-Y1B",
        "manufacturer": "Renesas Electronics",
        "revision": "provisional-spd5118-2",
        "package": "DFN8_SPD5118",
        "geometry": f"lands({', '.join(lands)})",
        "body_um": [3400, 3600],
        "height_um": 750,
        "supply_mv": [1700, 1980],
        "pins": [{"number": i + 1, "name": n, "role": r} for i, (n, r) in enumerate(pin_defs)],
        "constraints": {
            "bypass": [
                {"pin": "VBIAS", "return": "VSS", "value": "100nF", "center_um": 14000, "trace_um": 24000},
            ],
            "tie": [],
        },
        "parameters": {"type": "spd_hub", "standard": "JEDEC_JESD300-5"},
        "sources": [
            "https://www.renesas.com/en/products/memory-interface-products/ddr5-dimm-chipsets/spd5118-spd-hub-and-temperature-sensor",
        ],
    }


def _make_inductor_xal4020() -> dict[str, Any]:
    """Coilcraft XAL4020-102ME shielded 1.0 uH 9.6A DDR5 PMIC power inductor (4.0x4.0x2.0 mm)."""
    return {
        "format": 1,
        "provisional": True,
        "mpn": "XAL4020-102ME",
        "manufacturer": "Coilcraft",
        "revision": "provisional-xal4020-1",
        "package": "IND4040",
        "geometry": "chip(3.25mm,1.572mm,3.262mm,4.982mm,4mm)",
        "body_um": [4982, 4000],
        "height_um": 2000,
        "pins": [
            {"number": 1, "name": "A", "role": "passive"},
            {"number": 2, "name": "B", "role": "passive"},
        ],
        "constraints": {"bypass": [], "tie": []},
        "parameters": {"type": "inductor", "value": "1.0uH", "isat_a": 9.6, "dcr_mohm": 13.25},
        "sources": ["https://www.coilcraft.com/getmedia/c8532a6e-5d75-47cc-84a8-578161a3c616/xal40xx.pdf"],
    }


def _make_r0402_240r() -> dict[str, Any]:
    """240 Ohm 1% 0402 ZQ calibration resistor (JEDEC JESD79-5 mandatory R_ZQ = 240 Ohm +/-1%)."""
    return {
        "format": 1,
        "provisional": True,
        "mpn": "RC0402FR-07240RL",
        "manufacturer": "YAGEO",
        "revision": "provisional-zq-240r-1",
        "package": "R0402",
        "geometry": "chip(1.05mm,0.636mm,0.544mm,1.846mm,0.704mm)",
        "body_um": [1846, 704],
        "height_um": 350,
        "pins": [
            {"number": 1, "name": "A", "role": "passive"},
            {"number": 2, "name": "B", "role": "passive"},
        ],
        "constraints": {"bypass": [], "tie": []},
        "parameters": {"type": "resistor", "value": "240R"},
        "sources": ["https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"],
    }


def _make_edge_bank(mpn: str, count: int, start_pin: int, *, mirror_x: bool, face_label: str) -> dict[str, Any]:
    """Create one JEDEC MO-329 DDR5 0.85 mm pitch gold edge-finger bank (75 pins left or 69 pins right)."""
    mid = (count - 1) // 2
    land_tokens = []
    pins = []
    for k in range(count):
        u = (k - mid) * 850
        if mirror_x:
            u = -u
        land_tokens.append(f"{u} 0 560 2600")
        pins.append({"number": k + 1, "name": f"P{start_pin + k}", "role": "passive"})
    body_w = (count - 1) * 850 + 600
    assert body_w % 2 == 0 and body_w <= 100000
    return {
        "format": 1,
        "provisional": True,
        "mpn": mpn,
        "manufacturer": "JEDEC MO-329",
        "revision": "provisional-ddr5-edge-1",
        "package": "DDR5_EDGE_FINGER",
        "geometry": f"lands({', '.join(land_tokens)})",
        "body_um": [body_w, 2600],
        "height_um": 100,
        "pins": pins,
        "constraints": {"bypass": [], "tie": []},
        "parameters": {
            "type": "connector",
            "style": "edge_finger",
            "pitch_um": 850,
            "face": face_label,
        },
        "sources": ["https://www.jedec.org/standards-documents/docs/mo-329 (288-pin DDR5 UDIMM 0.85mm gold fingers)"],
    }


def generate_provisional_cards(prov_dir: Path) -> None:
    if prov_dir.exists():
        shutil.rmtree(prov_dir)
    _seal_card(_make_dram_fbga82(), prov_dir)
    _seal_card(_make_pmic5100(), prov_dir)
    _seal_card(_make_spd5118(), prov_dir)
    _seal_card(_make_inductor_xal4020(), prov_dir)
    _seal_card(_make_r0402_240r(), prov_dir)
    _seal_card(_make_edge_bank("DDR5-EDGE-FA75", 75, 1, mirror_x=False, face_label="Front Left Pins 1-75"), prov_dir)
    _seal_card(_make_edge_bank("DDR5-EDGE-FB69", 69, 76, mirror_x=False, face_label="Front Right Pins 76-144"), prov_dir)
    _seal_card(_make_edge_bank("DDR5-EDGE-BA75", 75, 145, mirror_x=True, face_label="Back Left Pins 145-219"), prov_dir)
    _seal_card(_make_edge_bank("DDR5-EDGE-BB69", 69, 220, mirror_x=True, face_label="Back Right Pins 220-288"), prov_dir)


def build_ddr5_request() -> tuple[dict[str, Any], dict[str, Any]]:
    """Construct the complete 10-layer 1.27 mm JEDEC MO-329 DDR5-5600 16GB Full 64-Bit UDIMM request."""
    # Exact pin maps on the 4 edge-finger banks (all 288 physical gold fingers present!).
    # ALL 64 DQ + 8 DM_N + 16 coupled DQS + 14 CA + 4 CK + 2 CS_N + PMIC/SPD/power aligned directly
    # beneath their corresponding DRAM byte lanes to minimize crosstalk, length skew, and detours.
    fa_bind = {f"P{p}": "-" for p in range(1, 76)}
    ba_bind = {f"P{p}": "-" for p in range(145, 220)}
    fb_bind = {f"P{p}": "-" for p in range(76, 145)}
    bb_bind = {f"P{p}": "-" for p in range(220, 289)}

    # --- Power & Sideband Management ---
    # CRITICAL: Front pin s (1..144) and Back pin s+144 share the EXACT same X coordinate!
    # Every active signal slot uses EITHER front OR back (never two different nets at the same X),
    # while shared power/GND slots tie front+back to the SAME net for dual-sided current sharing.
    for s in (1, 71, 73):
        fa_bind[f"P{s}"] = "VIN_5V"
        ba_bind[f"P{s + 144}"] = "VIN_5V"
    for s in (2, 16, 30, 44, 75):
        fa_bind[f"P{s}"] = "GND"
        ba_bind[f"P{s + 144}"] = "GND"
    for s in (76, 98, 112, 126, 143):
        fb_bind[f"P{s}"] = "GND"
        bb_bind[f"P{s + 144}"] = "GND"

    fa_bind["P69"] = "RESET_N"
    fa_bind["P70"] = "ALERT_N"
    fa_bind["P72"] = "HSCL"
    fa_bind["P74"] = "HSDA"
    ba_bind["P202"] = "VR_EN"  # slot 58 (back)
    fb_bind["P77"] = "PWR_GOOD"

    # --- Subchannel A (Left 4 DRAMs: U_DRAM0..U_DRAM3, FULL 32-bit DQ + 4 DM_N + 4 Coupled DQS) ---
    # Each lane occupies 13 strictly disjoint X slots (even/odd interleaved front vs back; DQS adjacent front pair!)
    ch_a_lanes = [
        # (lane, dqs_t_s, dqs_c_s, front_dq0..3_s, front_dm_s, back_dq4..7_s)
        (0, 9, 10, (3, 5, 7, 12), 14, (4, 6, 8, 13)),
        (1, 23, 24, (17, 19, 21, 26), 28, (18, 20, 22, 27)),
        (2, 37, 38, (31, 33, 35, 40), 42, (32, 34, 36, 41)),
        (3, 51, 52, (45, 47, 49, 54), 56, (46, 48, 50, 55)),
    ]
    for lane, s_dp, s_dn, f_slots, s_dm, b_slots in ch_a_lanes:
        fa_bind[f"P{s_dp}"] = f"DQS{lane}_A_T"
        fa_bind[f"P{s_dn}"] = f"DQS{lane}_A_C"
        for bit, s in enumerate(f_slots):
            fa_bind[f"P{s}"] = f"DQ{lane}_A{bit}"
        fa_bind[f"P{s_dm}"] = f"DM{lane}_A"
        for bit, s in enumerate(b_slots, start=4):
            ba_bind[f"P{s + 144}"] = f"DQ{lane}_A{bit}"

    # Subchannel A Clock (front slots 59,60) & Command/Address CA[6:0]+CS (back slots 61..68)
    fa_bind["P59"] = "CK0_A_T"
    fa_bind["P60"] = "CK0_A_C"
    ba_bind["P205"] = "CS0_A_N"  # slot 61
    for bit, s in enumerate((62, 63, 64, 65, 66, 67, 68)):
        ba_bind[f"P{s + 144}"] = f"CA{bit}_A"

    # --- Subchannel B (Right 4 DRAMs: U_DRAM4..U_DRAM7, FULL 32-bit DQ + 4 DM_N + 4 Coupled DQS) ---
    # Clock (front slots 78,79), CS + CA[6:0] (back slots 80..85, 97, 144) — 100% disjoint from every DQ/DQS slot!
    fb_bind["P78"] = "CK0_B_T"
    fb_bind["P79"] = "CK0_B_C"
    bb_bind["P224"] = "CS0_B_N"  # slot 80
    for bit, s in enumerate((81, 82, 83, 84, 85, 97, 144)):
        bb_bind[f"P{s + 144}"] = f"CA{bit}_B"

    ch_b_lanes = [
        # (lane, dqs_t_s, dqs_c_s, front_dq0..3_s, front_dm_s, back_dq4..7_s)
        (0, 91, 92, (86, 88, 90, 94), 96, (87, 89, 93, 95)),
        (1, 105, 106, (99, 101, 103, 108), 110, (100, 102, 104, 109)),
        (2, 119, 120, (113, 115, 117, 122), 124, (114, 116, 118, 123)),
        (3, 134, 135, (127, 129, 131, 137), 139, (128, 130, 132, 138)),
    ]
    for lane, s_dp, s_dn, f_slots, s_dm, b_slots in ch_b_lanes:
        fb_bind[f"P{s_dp}"] = f"DQS{lane}_B_T"
        fb_bind[f"P{s_dn}"] = f"DQS{lane}_B_C"
        for bit, s in enumerate(f_slots):
            fb_bind[f"P{s}"] = f"DQ{lane}_B{bit}"
        fb_bind[f"P{s_dm}"] = f"DM{lane}_B"
        for bit, s in enumerate(b_slots, start=4):
            bb_bind[f"P{s + 144}"] = f"DQ{lane}_B{bit}"

    # Guarantee ZERO opposing front/back different-net X-slot collisions across all 288 edge fingers!
    for s in range(1, 76):
        fn, bn = fa_bind[f"P{s}"], ba_bind[f"P{s + 144}"]
        assert fn == "-" or bn == "-" or fn == bn, f"Left slot {s} collision: front={fn} vs back={bn}"
    for s in range(76, 145):
        fn, bn = fb_bind[f"P{s}"], bb_bind[f"P{s + 144}"]
        assert fn == "-" or bn == "-" or fn == bn, f"Right slot {s} collision: front={fn} vs back={bn}"

    instances: list[dict[str, Any]] = [
        {
            "id": "J_DIMM_FA",
            "mpn": "DDR5-EDGE-FA75",
            "bind": fa_bind,
            "roles": {"P1": "source(5V)", "P2": "ground"},
        },
        {"id": "J_DIMM_BA", "mpn": "DDR5-EDGE-BA75", "bind": ba_bind},
        {"id": "J_DIMM_FB", "mpn": "DDR5-EDGE-FB69", "bind": fb_bind},
        {"id": "J_DIMM_BB", "mpn": "DDR5-EDGE-BB69", "bind": bb_bind},
        # --- Center On-DIMM PMIC5100 (5V -> VDD_1V1, VDDQ_1V1, VPP_1V8, V1V8_MGMT) ---
        {
            "id": "U_PMIC",
            "mpn": "P8911-Y0Z",
            "bind": {
                "SW_VDD_1": "SW_VDD", "NC_2": "-", "VOUT_1V8": "V1V8_MGMT", "NC_4": "-",
                "LSCL": "LSCL", "NC_6": "-", "LSDA": "LSDA", "NC_8": "-",
                "NC_9": "-", "VIN_BULK1": "VIN_5V", "NC_11": "-", "PGND_IN": "GND",
                "VR_EN": "VR_EN", "NC_14": "-", "NC_15": "-", "PWR_GOOD": "PWR_GOOD",
                "SW_VPP": "SW_VPP", "NC_18": "-", "FB_VPP": "VPP_1V8", "NC_20": "-",
                "FB_VDDQ": "VDDQ_1V1", "NC_22": "-", "SW_VDDQ_1": "SW_VDDQ", "NC_24": "-",
                "NC_25": "-", "GSI_N": "ALERT_N", "NC_27": "-", "AGND_2": "GND",
                "NC_29": "-", "FB_VDD": "VDD_1V1", "NC_31": "-", "NC_32": "-",
                "EP": "GND",
            },
        },
        # 3x Shielded DDR5 PMIC Power Inductors (Coilcraft XAL4020-102ME 1.0uH 9.6A)
        {"id": "L_VDD", "mpn": "XAL4020-102ME", "bind": {"A": "SW_VDD", "B": "VDD_1V1"}, "roles": {"B": "source(1.1V)"}},
        {"id": "L_VDDQ", "mpn": "XAL4020-102ME", "bind": {"A": "SW_VDDQ", "B": "VDDQ_1V1"}, "roles": {"B": "source(1.1V)"}},
        {"id": "L_VPP", "mpn": "XAL4020-102ME", "bind": {"A": "SW_VPP", "B": "VPP_1V8"}, "roles": {"B": "source(1.8V)"}},
        # PMIC Bulk Input/Output Capacitors (Certified MLCCs)
        {"id": "C_PMIC_IN1", "mpn": "C0805C106K4PACTU", "bind": {"A": "VIN_5V", "B": "GND"}, "bypass": "U_PMIC.VIN_BULK1"},
        {"id": "C_PMIC_IN2", "mpn": "C0603C104K5RACTU", "bind": {"A": "VIN_5V", "B": "GND"}},
        {"id": "C_PMIC_VDD", "mpn": "C0805C226M4PACTU", "bind": {"A": "VDD_1V1", "B": "GND"}},
        {"id": "C_PMIC_VDDQ", "mpn": "C0805C226M4PACTU", "bind": {"A": "VDDQ_1V1", "B": "GND"}},
        {"id": "C_PMIC_VPP", "mpn": "C0805C106K4PACTU", "bind": {"A": "VPP_1V8", "B": "GND"}},
        {"id": "C_PMIC_1V8", "mpn": "C0402C105K8PACTU", "bind": {"A": "V1V8_MGMT", "B": "GND"}},
        # --- SPD5118 Hub + Integrated Thermal Sensor ---
        {
            "id": "U_SPD",
            "mpn": "SPD5118-Y1B",
            "bind": {
                "HSCL": "HSCL", "HSDA": "HSDA", "HSA": "SPD_HSA", "VSS": "GND",
                "LSDA": "LSDA", "LSCL": "LSCL", "VIO": "V1V8_MGMT", "VBIAS": "V1V8_MGMT", "EP": "GND",
            },
        },
        {"id": "C_SPD", "mpn": "C0402C104K4RACTU", "bind": {"A": "V1V8_MGMT", "B": "GND"}, "bypass": "U_SPD.VBIAS"},
        {"id": "R_HSA", "mpn": "RC0402FR-0710KL", "bind": {"A": "SPD_HSA", "B": "GND"}},
        {"id": "R_LSCL", "mpn": "RC0402FR-074K7L", "bind": {"A": "V1V8_MGMT", "B": "LSCL"}},
        {"id": "R_LSDA", "mpn": "RC0402FR-074K7L", "bind": {"A": "V1V8_MGMT", "B": "LSDA"}},
        {"id": "R_PG", "mpn": "RC0402FR-0710KL", "bind": {"A": "V1V8_MGMT", "B": "PWR_GOOD"}},
    ]

    # --- 8x Micron 16Gb x8 DDR5 SDRAMs (U_DRAM0..U_DRAM3 = Ch A, U_DRAM4..U_DRAM7 = Ch B) ---
    # Plus 8x 240R ZQ calibration resistors + 16x Top & 16x Bottom 0402 decoupling MLCCs!
    dram_xs = [11.0, 24.0, 37.0, 50.0, 83.8, 96.8, 109.8, 122.8]
    zones: list[dict[str, Any]] = [
        # Center PMIC + 3 Inductors + SPD5118 island
        {"rect_mm": [63.2, 14.2, 70.4, 21.4], "parts": ["U_PMIC"], "rotations": [0]},
        {"rect_mm": [56.2, 21.8, 62.6, 28.4], "parts": ["L_VDD"], "rotations": [0]},
        {"rect_mm": [71.2, 21.8, 77.6, 28.4], "parts": ["L_VDDQ"], "rotations": [0]},
        {"rect_mm": [71.2, 11.2, 77.6, 17.6], "parts": ["L_VPP"], "rotations": [0]},
        {"rect_mm": [56.6, 10.6, 61.2, 15.2], "parts": ["U_SPD"], "rotations": [0]},
        {"rect_mm": [60.8, 10.0, 63.2, 13.4], "parts": ["C_SPD"]},
        {"rect_mm": [55.6, 6.2, 59.0, 9.8], "parts": ["R_HSA"]},
        {"rect_mm": [55.8, 15.4, 63.0, 21.6], "parts": ["C_PMIC_1V8", "R_LSCL", "R_LSDA"]},
        {"rect_mm": [63.4, 5.4, 71.4, 13.8], "parts": ["C_PMIC_IN1", "C_PMIC_IN2", "R_PG"]},
        {
            "rect_mm": [62.6, 22.0, 71.2, 29.8],
            "parts": [
                "C_PMIC_VDD", "C_PMIC_VDDQ", "C_PMIC_VPP",
            ],
        },
    ]
    bottom_parts: list[str] = ["C_PMIC_IN2", "C_PMIC_1V8"]

    for i in range(8):
        ch = "A" if i < 4 else "B"
        lane = i if i < 4 else i - 4
        dx = dram_xs[i]
        uid = f"U_DRAM{i}"
        dbind: dict[str, str] = {
            "DQ0": f"DQ{lane}_{ch}0",
            "DQ1": f"DQ{lane}_{ch}1",
            "DQ2": f"DQ{lane}_{ch}2",
            "DQ3": f"DQ{lane}_{ch}3",
            "DQ4": f"DQ{lane}_{ch}4",
            "DQ5": f"DQ{lane}_{ch}5",
            "DQ6": f"DQ{lane}_{ch}6",
            "DQ7": f"DQ{lane}_{ch}7",
            "DM_N": f"DM{lane}_{ch}",
            "DQS_T": f"DQS{lane}_{ch}_T",
            "DQS_C": f"DQS{lane}_{ch}_C",
            "ZQ": f"ZQ_{i}",
            "CK_T": f"CK0_{ch}_T",
            "CK_C": f"CK0_{ch}_C",
            "CS_N": f"CS0_{ch}_N",
            "CA0": f"CA0_{ch}",
            "CA1": f"CA1_{ch}",
            "CA2": f"CA2_{ch}",
            "CA3": f"CA3_{ch}",
            "CA4": f"CA4_{ch}",
            "CA5": f"CA5_{ch}",
            "CA6": f"CA6_{ch}",
            "RESET_N": "RESET_N",
            "ALERT_N": "ALERT_N",
            "VPP_1": "VPP_1V8",
            "VDD_1": "VDD_1V1",
            "VDD_2": "VDD_1V1",
            "VDDQ_1": "VDDQ_1V1",
            "VDDQ_2": "VDDQ_1V1",
            "VDDQ_3": "VDDQ_1V1",
            "VSS_1": "GND",
            "VSS_2": "GND",
            "VSS_3": "GND",
            "VSS_4": "GND",
        }
        # Populate exact RFU keys present on MT60B2G8HB-48B
        dram_card = _make_dram_fbga82()
        for pinfo in dram_card["pins"]:
            dbind.setdefault(pinfo["name"], "-")

        instances.append({"id": uid, "mpn": "MT60B2G8HB-48B", "bind": dbind})
        instances.append({"id": f"R_ZQ{i}", "mpn": "RC0402FR-07240RL", "bind": {"A": f"ZQ_{i}", "B": "GND"}})
        # Top bypass caps (VDD, VDDQ, VPP) + Bottom decoupling MLCCs (non-bypass, directly behind DRAM!)
        instances.append({"id": f"C_D{i}_VDD", "mpn": "C0402C104K4RACTU", "bind": {"A": "VDD_1V1", "B": "GND"}, "bypass": f"{uid}.VDD_1"})
        instances.append({"id": f"C_D{i}_VDDQ", "mpn": "C0402C104K4RACTU", "bind": {"A": "VDDQ_1V1", "B": "GND"}, "bypass": f"{uid}.VDDQ_1"})
        instances.append({"id": f"C_D{i}_VPP", "mpn": "C0402C104K4RACTU", "bind": {"A": "VPP_1V8", "B": "GND"}, "bypass": f"{uid}.VPP_1"})
        instances.append({"id": f"C_B_D{i}_1", "mpn": "C0402C105K8PACTU", "bind": {"A": "VDD_1V1", "B": "GND"}})
        instances.append({"id": f"C_B_D{i}_2", "mpn": "C0402C104K4RACTU", "bind": {"A": "VDDQ_1V1", "B": "GND"}})
        bottom_parts.extend([f"C_B_D{i}_1", f"C_B_D{i}_2"])

        # Pin DRAM strictly into its JEDEC Raw Card A slot (9.0 x 11.0 mm centered at (dx, 17.5))
        zones.append({"rect_mm": [dx - 5.2, 11.4, dx + 5.2, 23.6], "parts": [uid], "rotations": [0]})
        # Keep each DRAM's ZQ resistor + front/back decoupling caps neatly in its column (total 22 zones <= 32)
        zones.append(
            {
                "rect_mm": [dx - 5.4, 5.2, dx + 5.4, 29.8],
                "parts": [f"R_ZQ{i}", f"C_D{i}_VDD", f"C_D{i}_VDDQ", f"C_D{i}_VPP", f"C_B_D{i}_1", f"C_B_D{i}_2"],
            }
        )

    # 10 Controlled-Impedance 80-Ohm Differential Pairs (8x coupled DQS strobes + 2x Subchannel Clocks)
    diff_pairs: list[dict[str, Any]] = [
        {"nets": ["CK0_A_T", "CK0_A_C"], "target_ohm": 80.0, "width_um": 100, "gap_um": 120, "max_skew_um": 600},
        {"nets": ["CK0_B_T", "CK0_B_C"], "target_ohm": 80.0, "width_um": 100, "gap_um": 120, "max_skew_um": 600},
    ]
    for ch in ("A", "B"):
        for lane in range(4):
            diff_pairs.append(
                {
                    "nets": [f"DQS{lane}_{ch}_T", f"DQS{lane}_{ch}_C"],
                    "target_ohm": 80.0,
                    "width_um": 100,
                    "gap_um": 120,
                    "max_skew_um": 500,
                    "group": f"DQS_CH_{ch}",
                    "group_skew_um": 3000,
                }
            )

    # Exact JEDEC MO-329 DDR5 UDIMM 20-vertex CCW stepped board outline (133.35 x 31.25 mm):
    # - Bottom gold-finger tab (x=2.00..131.35 mm, y=0..4.00 mm)
    # - Offset DDR5 key notch between Pin 75 and Pin 76 (x=67.35..71.09 mm, y=0..4.50 mm)
    # - Left & right retaining clip latch notches (y=14.50..18.50 mm, depth 2.00 mm)
    outline_mm = [
        [2.00, 0.00],
        [67.35, 0.00],
        [67.35, 4.50],
        [71.09, 4.50],
        [71.09, 0.00],
        [131.35, 0.00],
        [131.35, 4.00],
        [133.35, 4.00],
        [133.35, 14.50],
        [131.35, 15.30],
        [131.35, 17.70],
        [133.35, 18.50],
        [133.35, 31.25],
        [0.00, 31.25],
        [0.00, 18.50],
        [2.00, 17.70],
        [2.00, 15.30],
        [0.00, 14.50],
        [0.00, 4.00],
        [2.00, 4.00],
    ]
    # Matching routing/placement keepout rectangles for the 5 edge notches
    cutouts_mm = [
        [67.35, 0.00, 71.09, 4.50],      # Bottom DDR5 offset key notch
        [0.00, 0.00, 2.00, 4.00],        # Bottom-left gold tab step
        [131.35, 0.00, 133.35, 4.00],    # Bottom-right gold tab step
        [0.00, 14.50, 2.00, 18.50],      # Left retaining latch notch
        [131.35, 14.50, 133.35, 18.50],  # Right retaining latch notch
    ]

    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 10,
            "size_mm": [133.35, 31.25],
            "instances": instances,
            "layout": {
                "outline_mm": outline_mm,
                "cutouts_mm": cutouts_mm,
                "bottom_parts": bottom_parts,
                "planes": {
                    "2": "GND",
                    "4": "VDDQ_1V1",
                    "6": "VPP_1V8",
                    "7": "VDD_1V1",
                    "9": "GND",
                },
                "rail_widths_um": {
                    "VIN_5V": 200,
                },
                "zones": zones,
                "banks": [
                    {
                        "side": "south",
                        "signals": ["DQS0_A_T", "DQS0_B_T"],
                        "inset_um": 700,
                        "gap_um": 4760,
                        "compact": True,
                    },
                    {
                        "side": "south",
                        "signals": ["DQ0_A4", "DQ0_B4"],
                        "inset_um": 700,
                        "gap_um": 4760,
                        "compact": True,
                        "bottom": True,
                    },
                ],
                "diff_pairs": diff_pairs,
                "row_weight": 54,
                "repeat_weight": 72,
            },
        },
        "common": {
            "ambient_c": [0, 65],
            "outline": "rect",
            "solder_mask": "both",
            "finish": "ENIG",
            "max_temperature_rise_c": 30,
            "minimum_trace_gap_mm": [0.10, 0.10],
            "min_finished_via_mm": 0.20,
            "dc_path_drop_fraction_max": 0.05,
            "interface": "jedec-mo329-ddr5-udimm-16gb-1rx8-64bit",
            "manufacture": "10L-1.27mm-jedec-raw-card-c-80ohm",
            "budget": {"time_s": 180, "rss_mib": 2048, "logical_cpus": 4, "manual_edits": 0},
        },
    }

    l4_conditions = {
        "ambient_max_c": 55.0,
        "rail_voltages_v": {
            "GND": 0.0,
            "VIN_5V": 5.0,
            "VDD_1V1": 1.1,
            "VDDQ_1V1": 1.1,
            "VPP_1V8": 1.8,
            "V1V8_MGMT": 1.8,
        },
        "rail_currents_ma": {
            "GND": 650.0,
            "VIN_5V": 480.0,
            "VDD_1V1": 500.0,
            "VDDQ_1V1": 350.0,
            "VPP_1V8": 120.0,
            "V1V8_MGMT": 30.0,
        },
    }
    return req, l4_conditions


def build_and_verify(out_dir: Path, prov_dir: Path) -> dict[str, Any]:
    exe = str(v4.find_aieda_exe())
    generate_provisional_cards(prov_dir)
    req, l4_cond = build_ddr5_request()

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    req_snapshot = out_dir.parent / f"{out_dir.name}-request.json"
    req_snapshot.write_text(json.dumps(req, indent=2), encoding="utf-8")

    env = dict(os.environ)
    env["AIEDA_PROVISIONAL_DIR"] = str(prov_dir)

    t0 = time.perf_counter()
    proc = subprocess.run(
        [exe, "hdi", "-", "--out", str(out_dir)],
        input=json.dumps(req),
        capture_output=True,
        text=True,
        env=env,
    )
    synth_s = round(time.perf_counter() - t0, 2)
    if proc.returncode != 0:
        raise RuntimeError(f"DDR5 synthesis failed (exit {proc.returncode}): {proc.stderr or proc.stdout}")
    resp = json.loads(proc.stdout)
    if not resp.get("ok"):
        raise RuntimeError(f"DDR5 synthesis blocked/open: {json.dumps(resp, indent=2)[:1500]}")

    proj_name = out_dir.name
    # Run first-class `commercial_export` (silk_copper_cam + fab_pack + KiCad + EasyEDA Pro/Std + L4)
    ce_proc = subprocess.run(
        [exe, "hdi", "-"],
        input=json.dumps(
            {
                "op": "commercial_export",
                "package": str(out_dir),
                "name": proj_name,
                "l4_conditions": l4_cond,
            }
        ),
        capture_output=True,
        text=True,
        env=env,
    )
    if ce_proc.returncode != 0:
        raise RuntimeError(f"commercial_export failed: {ce_proc.stderr or ce_proc.stdout}")
    ce = json.loads(ce_proc.stdout)

    # Export 3D STEP + GLB (Matte-Black ENIG, no CPU heatsink/PCIe bracket)
    mech_dir = out_dir / "mechanical"
    mech = export_3d.export_mechanical(
        out_dir,
        step_out=mech_dir / f"{proj_name}.step",
        glb_out=mech_dir / f"{proj_name}.glb",
        name=proj_name,
        theme="black",
        heatsink=False,
        bracket=False,
    )

    # Export interactive standalone 3D WebGL PBR HTML viewer
    html_out = REPO_ROOT / "build" / f"{proj_name}-3d.html"
    if html_out.exists():
        html_out.unlink()
    pcb_live.export(html_out, pcb_live.SPOOL, design=out_dir / "design.json", theme="black")

    design = json.loads((out_dir / "design.json").read_text(encoding="utf-8"))
    summary = {
        "schema": "DDR5UDIMMBuildSummary/1",
        "ok": True,
        "synth_s": synth_s,
        "board_mm": [design["board"]["size"][0] / 1000.0, design["board"]["size"][1] / 1000.0],
        "layers": len(design["board"]["copper"]),
        "thickness_mm": round((sum(design["board"]["copper"]) + sum(design["board"]["dielectric"])) / 1000.0, 3),
        "parts": len(design["board"]["parts"]),
        "routes": len(design["routes"]),
        "diff_pairs": (design.get("diff_pairs") or {}).get("summary"),
        "commercial_export": ce,
        "mechanical_3d": mech,
        "html_3d_viewer": str(html_out),
    }
    (out_dir / "ddr5_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "build" / "ddr5-udimm-16gb-10L")
    ap.add_argument("--prov", type=Path, default=REPO_ROOT / "build" / "provisional-ddr5-udimm")
    args = ap.parse_args()
    res = build_and_verify(args.out, args.prov)
    print(
        json.dumps(
            {
                "ok": res["ok"],
                "synth_s": res["synth_s"],
                "board_mm": res["board_mm"],
                "layers": res["layers"],
                "thickness_mm": res["thickness_mm"],
                "parts": res["parts"],
                "routes": res["routes"],
                "diff_pairs": res["diff_pairs"],
                "kicad_cli": res["commercial_export"]["kicad_export"]["kicad_cli"],
                "silk_summary": res["commercial_export"]["silk_copper_cam"]["summary"],
                "lceda_export": res["commercial_export"]["lceda_export"],
                "l4_summary": res["commercial_export"]["l4_electrical_audit"],
                "step_solids": res["mechanical_3d"]["step"]["solids"],
                "glb_triangles": res["mechanical_3d"]["glb"]["triangles"],
                "html_3d_viewer": res["html_3d_viewer"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
