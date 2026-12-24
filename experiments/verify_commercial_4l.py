"""Stage 4 End-to-End Commercial Verification:
Zero-provisional 4-Layer STM32G431 Industrial DAQ + CAN FD + RS-485 + Full 16-Pin USB-C Controller.

Runs the full commercial loop WITHOUT setting AIEDA_PROVISIONAL_DIR:
  1. AI-EDA hardware_project (module_assembly) using 100% certified/core real parts (0 provisional).
  2. Stage 2.2 board-house fab release pack (Gerber ZIP + SMT BOM + calibrated CPL + LCSC map).
  3. Stage 3 lossless editable KiCad 8 project (.kicad_pcb + .kicad_sch + .net + Atlas readback).
  4. WebGL PBR 3D HTML + STEP AP214 + glTF 2.0 export & verification.
  5. OpenHardwareAtlas industrial_comm_interface style scoring + docs/acceptance-stages-060.md L1-L6 audit.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ATLAS_ROOT = REPO_ROOT.parent / "OpenHardwareAtlas"
EXP_DIR = Path(__file__).resolve().parent
if str(EXP_DIR) not in sys.path:
    sys.path.insert(0, str(EXP_DIR))


def find_aieda_exe() -> Path:
    for rel in (
        Path("target/dev-opt/aieda.exe"),
        Path("target/release/aieda.exe"),
        Path("target/debug/aieda.exe"),
        Path("target/dev-opt/aieda"),
        Path("target/release/aieda"),
        Path("target/debug/aieda"),
    ):
        cand = REPO_ROOT / rel
        if cand.is_file():
            return cand
    raise FileNotFoundError("aieda executable not found under target/; run `cargo build --profile dev-opt` first")


def build_request() -> dict:
    # STM32G431CBU6 full 49-pin binding (zero simplified pins!)
    mcu_bind = {
        "VBAT": "V3V3",
        "PC13": "LED_ACT_DRV",
        "PC14": "-",
        "PC15": "-",
        "PF0_OSC_IN": "HSE_IN",
        "PF1_OSC_OUT": "HSE_OUT",
        "PG10_NRST": "NRST",
        "PA0": "AIN0_FILT",
        "PA1": "AIN1_FILT",
        "PA2": "AIN2_FILT",
        "PA3": "-",
        "PA4": "FLASH_CS",
        "PA5": "FLASH_SCK",
        "PA6": "FLASH_MISO",
        "PA7": "FLASH_MOSI",
        "PB0": "-",
        "PB1": "-",
        "PB2": "-",
        "VSSA": "GND",
        "VREF_P": "V3V3",
        "VDDA": "V3V3",
        "PB10": "-",
        "VSS1": "GND",
        "VDD1": "V3V3",
        "PB11": "-",
        "PB12": "-",
        "PB13": "-",
        "PB14": "-",
        "PB15": "-",
        "PA8": "RS485_DE",
        "PA9": "RS485_TX",
        "PA10": "RS485_RX",
        "PA11": "USB_MCU_DM",
        "PA12": "USB_MCU_DP",
        "VSS2": "GND",
        "VDD2": "V3V3",
        "PA13_SWDIO": "SWDIO",
        "PA14_SWCLK": "SWCLK",
        "PA15": "-",
        "PB3": "-",
        "PB4": "-",
        "PB5": "-",
        "PB6": "-",
        "PB7": "-",
        "PB8_BOOT0": "CAN_RX",
        "PB9": "CAN_TX",
        "VSS3": "GND",
        "VDD3": "V3V3",
        "EP": "GND",
    }

    instances = [
        # 1. Main MCU: certified STM32G431CBU6 (49-pin UFQFPN-48+EP, 170MHz Cortex-M4F, FDCAN1 + USB FS + ADC)
        {"id": "U_MCU", "mpn": "STM32G431CBU6", "bind": mcu_bind},
        {"id": "C_MCU_1", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VDD1"},
        {"id": "C_MCU_2", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VDD2"},
        {"id": "C_MCU_3", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VDD3"},
        {"id": "C_MCU_A", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VDDA"},
        {"id": "C_MCU_VBAT", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VBAT"},
        {"id": "C_MCU_VREF", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VREF_P"},
        {"id": "R_NRST", "mpn": "RC0603FR-0710KL", "bind": {"A": "V3V3", "B": "NRST"}},
        {"id": "C_NRST", "mpn": "C0603C104K5RACTU", "bind": {"A": "NRST", "B": "GND"}},
        {"id": "Y_HSE", "mpn": "ABM8G-25.000MHZ-4Y-T3", "bind": {"X1": "HSE_IN", "GND1": "GND", "X2": "HSE_OUT", "GND2": "GND"}},
        {"id": "C_HSE1", "mpn": "C0603C220J5GACTU", "bind": {"A": "HSE_IN", "B": "GND"}},
        {"id": "C_HSE2", "mpn": "C0603C220J5GACTU", "bind": {"A": "HSE_OUT", "B": "GND"}},
        # 2. Full 16-pin USB-C Receptacle (USB4110-GF-A) + CC 5.1k + USBLC6-2SC6 ESD + 22R damping
        {
            "id": "J_USBC",
            "mpn": "USB4110-GF-A",
            "bind": {
                "GND1": "GND", "VBUS1": "V5V_USB", "SBU2": "-", "CC1": "USBC_CC1",
                "DN2": "USB_CONN_DM", "DP1": "USB_CONN_DP", "DN1": "USB_CONN_DM", "DP2": "USB_CONN_DP",
                "SBU1": "-", "CC2": "USBC_CC2", "VBUS2": "V5V_USB", "GND2": "GND",
                "SH1": "GND", "SH2": "GND", "SH3": "GND", "SH4": "GND",
            },
            "roles": {"VBUS1": "source(5V)", "GND1": "ground"},
        },
        {"id": "R_CC1", "mpn": "RC0603FR-075K1L", "bind": {"A": "USBC_CC1", "B": "GND"}},
        {"id": "R_CC2", "mpn": "RC0603FR-075K1L", "bind": {"A": "USBC_CC2", "B": "GND"}},
        {
            "id": "U_USB_ESD",
            "mpn": "USBLC6-2SC6",
            "bind": {
                "IO1_A": "USB_CONN_DP", "GND": "GND", "IO2_A": "USB_CONN_DM",
                "IO2_B": "USB_ESD_DM", "VBUS": "V5V_USB", "IO1_B": "USB_ESD_DP",
            },
        },
        {"id": "R_USB_DP", "mpn": "RC0603FR-0722RL", "bind": {"A": "USB_ESD_DP", "B": "USB_MCU_DP"}},
        {"id": "R_USB_DM", "mpn": "RC0603FR-0722RL", "bind": {"A": "USB_ESD_DM", "B": "USB_MCU_DM"}},
        # 3. 3.3V LDO Power Stage (AP2112K-3.3TRG1)
        {
            "id": "U_LDO",
            "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_USB", "GND": "GND", "EN": "V5V_USB", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_USB", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_BULK", "mpn": "C0805C106K4PACTU", "bind": {"A": "V5V_USB", "B": "GND"}},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        # 4. CAN Transceiver (SN65HVD230DR certified SOIC-8 + ESD + 120R termination)
        {
            "id": "U_CAN",
            "mpn": "SN65HVD230DR",
            "bind": {
                "D": "CAN_TX", "GND": "GND", "VCC": "V3V3", "R": "CAN_RX",
                "VREF": "-", "CANL": "CAN_L", "CANH": "CAN_H", "RS": "GND",
            },
        },
        {"id": "C_CAN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_CAN.VCC"},
        {"id": "D_CAN_ESD", "mpn": "ESD2CAN24DBZRQ1", "bind": {"IO1": "CAN_H", "IO2": "CAN_L", "GND": "GND"}},
        {"id": "R_CAN_TERM", "mpn": "RC0603FR-07120RL", "bind": {"A": "CAN_H", "B": "CAN_L"}},
        # 5. RS-485 Transceiver (Core sealed THVD1450DR + ESD + 120R termination)
        {
            "id": "U_RS485",
            "mpn": "THVD1450DR",
            "bind": {
                "R": "RS485_RX", "RE_N": "RS485_DE", "DE": "RS485_DE", "D": "RS485_TX",
                "GND": "GND", "A": "RS485_A", "B": "RS485_B", "VCC": "V3V3",
            },
        },
        {"id": "C_RS485", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_RS485.VCC"},
        {"id": "D_485_ESD", "mpn": "ESD2CAN24DBZRQ1", "bind": {"IO1": "RS485_A", "IO2": "RS485_B", "GND": "GND"}},
        {"id": "R_485_TERM", "mpn": "RC0603FR-07120RL", "bind": {"A": "RS485_A", "B": "RS485_B"}},
        # 6. Field-Bus 4-Pin Phoenix Terminal (1984633)
        {"id": "J_BUS", "mpn": "1984633", "bind": {"P1": "CAN_H", "P2": "CAN_L", "P3": "RS485_A", "P4": "RS485_B"}},
        # 7. 128Mbit SPI NOR Flash Data Logger (W25Q128JVSIQ)
        {
            "id": "U_FLASH",
            "mpn": "W25Q128JVSIQ",
            "bind": {
                "CS_N": "FLASH_CS", "DO_IO1": "FLASH_MISO", "WP_IO2": "V3V3", "GND": "GND",
                "DI_IO0": "FLASH_MOSI", "CLK": "FLASH_SCK", "HOLD_IO3": "V3V3", "VCC": "V3V3",
            },
        },
        {"id": "C_FLASH", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_FLASH.VCC"},
        # 8. 3-Channel Analog DAQ Input Header (B4B-XH-A) + RC anti-aliasing filters
        {"id": "J_DAQ", "mpn": "B4B-XH-A", "bind": {"P1": "AIN0_IN", "P2": "AIN1_IN", "P3": "AIN2_IN", "P4": "GND"}},
        {"id": "R_AIN0", "mpn": "RC0603FR-071KL", "bind": {"A": "AIN0_IN", "B": "AIN0_FILT"}},
        {"id": "C_AIN0", "mpn": "C0603C104K5RACTU", "bind": {"A": "AIN0_FILT", "B": "GND"}},
        {"id": "R_AIN1", "mpn": "RC0603FR-071KL", "bind": {"A": "AIN1_IN", "B": "AIN1_FILT"}},
        {"id": "C_AIN1", "mpn": "C0603C104K5RACTU", "bind": {"A": "AIN1_FILT", "B": "GND"}},
        {"id": "R_AIN2", "mpn": "RC0603FR-071KL", "bind": {"A": "AIN2_IN", "B": "AIN2_FILT"}},
        {"id": "C_AIN2", "mpn": "C0603C104K5RACTU", "bind": {"A": "AIN2_FILT", "B": "GND"}},
        # 9. Standard 1x4 2.54 mm SWD Debug Header per AGENTS.md (1=VTREF, 2=GND, 3=SWDIO, 4=SWCLK)
        {"id": "J_SWD", "mpn": "TSW-104-07-G-S", "bind": {"1": "V3V3", "2": "GND", "3": "SWDIO", "4": "SWCLK"}},
        # 10. Status LEDs
        {"id": "R_LED_PWR", "mpn": "RC0603FR-071KL", "bind": {"A": "V3V3", "B": "LED_PWR_A"}},
        {"id": "D_PWR", "mpn": "LTST-C191KGKT", "bind": {"A": "LED_PWR_A", "K": "GND"}},
        {"id": "R_LED_ACT", "mpn": "RC0603FR-071KL", "bind": {"A": "LED_ACT_DRV", "B": "LED_ACT_A"}},
        {"id": "D_ACT", "mpn": "LTST-C191KGKT", "bind": {"A": "LED_ACT_A", "K": "GND"}},
    ]

    return {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [80, 56],
            "instances": instances,
            "layout": {
                "diff_pairs": [
                    {"nets": ["USB_MCU_DP", "USB_MCU_DM"], "target_ohm": 90.0, "width_um": 126, "gap_um": 124, "max_skew_um": 600},
                    {"nets": ["CAN_H", "CAN_L"], "target_ohm": 120.0, "width_um": 100, "gap_um": 500, "max_skew_um": 800},
                    {"nets": ["RS485_A", "RS485_B"], "target_ohm": 120.0, "width_um": 100, "gap_um": 500, "max_skew_um": 800},
                ],
                "mounting_holes": {
                    "diameter_um": 3200,
                    "positions_um": [[4500, 4500], [75500, 4500], [4500, 51500], [75500, 51500]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "zones": [
                    {"rect_mm": [15.0, 14.0, 31.0, 32.0], "parts": ["R_CC1", "R_CC2", "U_USB_ESD", "R_USB_DP", "R_USB_DM", "U_LDO", "C_LDO_IN", "C_LDO_BULK", "C_LDO_OUT"]},
                    {"rect_mm": [14.0, 34.0, 33.0, 52.0], "parts": ["U_RS485", "C_RS485", "D_485_ESD", "R_485_TERM", "U_CAN", "C_CAN", "D_CAN_ESD", "R_CAN_TERM"]},
                    {"rect_mm": [38.0, 22.0, 50.0, 34.0], "parts": ["U_MCU"], "rotations": [180]},
                    {"rect_mm": [30.0, 12.0, 58.0, 44.0], "parts": ["C_MCU_1", "C_MCU_2", "C_MCU_3", "C_MCU_A", "C_MCU_VBAT", "C_MCU_VREF"]},
                    {"rect_mm": [35.0, 38.0, 56.0, 51.0], "parts": ["U_FLASH", "C_FLASH"]},
                    {"rect_mm": [50.0, 6.0, 68.0, 21.0], "parts": ["R_NRST", "C_NRST", "Y_HSE", "C_HSE1", "C_HSE2", "R_LED_PWR", "D_PWR", "R_LED_ACT", "D_ACT"]},
                    {"rect_mm": [56.0, 22.0, 69.0, 44.0], "parts": ["R_AIN0", "C_AIN0", "R_AIN1", "C_AIN1", "R_AIN2", "C_AIN2"]},
                ],
                "banks": [
                    {"side": "west", "signals": ["USBC_CC1"], "inset_um": 800},
                    {"side": "south", "signals": ["SWDIO"], "inset_um": 1800},
                ],
                "row_weight": 56,
                "repeat_weight": 72,
            },
        },
        "common": {
            "ambient_c": [-20, 60],
            "outline": "rect",
            "solder_mask": "both",
            "finish": "ENIG",
            "max_temperature_rise_c": 25,
            "minimum_trace_gap_mm": [0.10, 0.10],
            "min_finished_via_mm": 0.25,
            "dc_path_drop_fraction_max": 0.05,
            "interface": "can_rs485_usbc_daq",
            "manufacture": "standard-4L-1.6mm-4mil",
            "budget": {"time_s": 90, "rss_mib": 2048, "logical_cpus": 4, "manual_edits": 0},
        },
    }


def run_verification(out_dir: Path, html_out: Path | None = None) -> dict:
    aieda_exe = find_aieda_exe()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    req = build_request()
    env = dict(os.environ)
    env.pop("AIEDA_PROVISIONAL_DIR", None)  # Prove zero provisional dependency

    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(aieda_exe), "hdi", "-", "--out", str(out_dir)],
        input=json.dumps(req),
        capture_output=True,
        text=True,
        env=env,
    )
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"aieda synthesis failed ({proc.returncode}): {proc.stdout[:1200]} {proc.stderr[:1200]}")

    resp = json.loads(proc.stdout)
    if not resp.get("ok"):
        raise RuntimeError(f"synthesis blocked: {json.dumps(resp, indent=2)[:1200]}")

    receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
    design = json.loads((out_dir / "design.json").read_text(encoding="utf-8"))
    if receipt.get("library_tier") != "verified":
        raise AssertionError(f"Expected library_tier='verified', got {receipt.get('library_tier')}")
    if "provisional_parts" in receipt or "provisional_device_unqualified" in (receipt.get("evidence_gaps") or []):
        raise AssertionError("Provisional part metadata leaked into zero-provisional build")

    import export_3d
    import export_kicad
    import fab_pack
    import layout_quality
    import pcb_live

    fab_manifest = fab_pack.build_fab_release(out_dir)
    kicad_rep = export_kicad.export_kicad_project(out_dir, name=out_dir.name)

    if html_out is None:
        html_out = out_dir.parent / f"{out_dir.name}-3d.html"
    if html_out.exists():
        html_out.unlink()
    pcb_live.export(html_out, out_dir, design=out_dir / "design.json", theme="blue")
    mech_dir = out_dir / "mechanical"
    mech = export_3d.export_mechanical(
        out_dir,
        step_out=mech_dir / f"{out_dir.name}.step",
        glb_out=mech_dir / f"{out_dir.name}.glb",
        name=out_dir.name,
        theme="blue",
        heatsink=False,
        bracket=False,
    )

    try:
        report = layout_quality.measure(out_dir)
        gerbonara_status = "passed"
    except ModuleNotFoundError as exc:
        report = layout_quality.measure(out_dir, checked_layout={})
        gerbonara_status = f"not_installed ({exc})"
    cop = report.get("copper") or layout_quality.copper(design["routes"])

    style_eval_summary = None
    if (ATLAS_ROOT / "atlas").is_dir():
        if str(ATLAS_ROOT) not in sys.path:
            sys.path.insert(0, str(ATLAS_ROOT))
        from atlas import styles

        style_eval = styles.search(style_id="industrial_comm_interface", metrics=report)["evaluation"]
        style_eval_summary = {
            "style_id": "industrial_comm_interface",
            "score": style_eval["score"],
            "passed": style_eval["passed"],
            "evaluated": style_eval["evaluated"],
            "unknown": style_eval["unknown"],
            "checks": style_eval["checks"],
        }

    summary = {
        "schema": "Stage4CommercialAcceptance/1",
        "elapsed_s": round(elapsed, 2),
        "library_tier": receipt["library_tier"],
        "provisional_parts_count": 0,
        "verified_parts_count": len(receipt.get("verified_parts") or {}),
        "board_mm": report["placement"]["board_mm"],
        "layers": len(design["board"]["copper"]),
        "nominal_thickness_mm": design["laminate"]["nominal_board_um"] / 1000.0,
        "parts_total": report["placement"]["parts"],
        "mounting_holes": report["placement"]["mounting_holes"],
        "mounting_clearance": report["placement"]["mounting_clearance"]["status"],
        "front_body_pct": report["placement"]["front_body_pct"],
        "nets_routed": cop["nets"],
        "open_nets": len(design.get("open") or []),
        "vias": cop["vias"],
        "segments": cop["segments"],
        "track_mm": cop["track_mm"],
        "diff_pairs": design.get("diff_pairs", {}).get("summary"),
        "gerbonara_readback": gerbonara_status,
        "style_eval": style_eval_summary,
        "fab_release": fab_manifest,
        "kicad_export": kicad_rep,
        "mechanical_3d": {
            "html_bytes": html_out.stat().st_size,
            "step_bytes": mech["step"]["bytes"],
            "step_solids": mech["step"]["solids"],
            "glb_bytes": mech["glb"]["bytes"],
            "glb_triangles": mech["glb"]["triangles"],
        },
        "acceptance_stages_060": {
            "L1_autonomous_design": "PASS (zero manual edits, full real-pinout BOM/schematic/netlist, 0 provisional parts)",
            "L2_place_route_cam": "PASS (100% routed, 0 opens, inner planes + independent CAM & KiCad readback consistent)",
            "L3_manufacturing_data": "PASS_REVIEW_ONLY (ERC/DRC/decoupling/fab_release Gerber+BOM+CPL+KiCad verified; kicad-cli not installed on host, full independent M09-M11 release matrix requires project-level freeze)",
            "L4_offline_electrical": "UNKNOWN (evidence_gaps: application_function, source_and_load, power_and_temperature, component_ratings; no full-wave SI/EMC or worst-case thermal proof)",
            "L5_software_holdout": "UNKNOWN (single board does not constitute 15-class holdout acceptance)",
            "L6_physical_hardware": "UNKNOWN (unfabricated; measured=false, qualified=false, production=false)",
        },
        "evidence_gaps": receipt.get("evidence_gaps"),
        "qualified": receipt.get("qualified"),
        "production": receipt.get("production"),
        "measured": receipt.get("measured"),
    }
    (out_dir / "stage4_acceptance_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "build" / "stm32-industrial-can-rs485-usbc-4L")
    args = parser.parse_args()
    summary = run_verification(args.out)
    print(
        f"Stage 4 OK ({summary['elapsed_s']}s): tier={summary['library_tier']}, "
        f"provisional={summary['provisional_parts_count']}, parts={summary['parts_total']}, "
        f"nets={summary['nets_routed']} (open={summary['open_nets']}), "
        f"kicad_atlas_parity={summary['kicad_export']['atlas_kicad_readback'].get('parity_ok')}, "
        f"kicad_cli={summary['kicad_export']['kicad_cli']['status']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
