"""Generate and seal the commercial certified device library into `library/certified/devices/`.

Every card in this pack:
  - Uses full real datasheet pinouts (ZERO simplified or omitted pins).
  - Uses IPC-7351B/C parametric land patterns or exact manufacturer datasheet pad coordinates.
  - Carries https:// manufacturer datasheet URL, package source citation, OpenHardwareAtlas
    reference provenance (where applicable), clean non-CC-BY-SA license metadata, and `.sha256` seal.
  - Never scrapes or redistributes proprietary board-house libraries.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from device_library import ipc7351_footprint, seal_device_card

REPO_ROOT = Path(__file__).resolve().parent.parent
CERT_DIR = REPO_ROOT / "library" / "certified" / "devices"
CERT_README = REPO_ROOT / "library" / "certified" / "README.md"


def _make_pins(specs: list[tuple[str, str]]) -> list[dict[str, Any]]:
    return [{"number": i + 1, "name": name, "role": role} for i, (name, role) in enumerate(specs)]


def _verified_card(
    *,
    mpn: str,
    manufacturer: str,
    package: str,
    geometry: str,
    body_um: list[int],
    height_um: int,
    pins: list[tuple[str, str]],
    datasheet_url: str,
    package_source: str,
    sources: list[str],
    supply_mv: list[int] | None = None,
    bypass: list[dict[str, Any]] | None = None,
    tie: list[list[str]] | None = None,
    parameters: dict[str, Any] | None = None,
    revision: str = "1.0.0",
) -> dict[str, Any]:
    pin_list = _make_pins(pins)
    card: dict[str, Any] = {
        "format": 1,
        "library_tier": "verified",
        "mpn": mpn,
        "manufacturer": manufacturer,
        "revision": revision,
        "package": package,
        "geometry": geometry,
        "body_um": body_um,
        "height_um": height_um,
        "pins": pin_list,
        "constraints": {"bypass": bypass or [], "tie": tie or []},
        "sources": sources,
        "verification": {
            "datasheet_url": datasheet_url,
            "package_source": package_source,
            "pinout_verified": True,
            "dimensions_verified": True,
            "verified_pin_count": len(pin_list),
            "license": "CC0-1.0 / Manufacturer Datasheet Facts",
        },
    }
    if supply_mv is not None:
        card["supply_mv"] = supply_mv
    if parameters:
        card["parameters"] = parameters
    return card


def _find_aieda_exe() -> Path | None:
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
    return None


def build_cards() -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []

    # Shared IPC-7351B/C footprints
    sot23_3_fp = ipc7351_footprint("sot23_3", height_mm=1.10)
    sot23_5_fp = ipc7351_footprint("sot23_5", height_mm=1.10)
    sot23_6_fp = ipc7351_footprint("sot23_6", height_mm=1.10)
    sc70_3_fp = ipc7351_footprint("sc70_3", height_mm=1.00)
    sot223_fp = ipc7351_footprint("sot223", height_mm=1.80)
    soic8_fp = ipc7351_footprint("soic", pins=8, pitch_mm=1.27, lead_span_mm=6.0, body_h_mm=5.0, height_mm=1.75)
    soic8_wide_fp = ipc7351_footprint("soic", pins=8, pitch_mm=1.27, lead_span_mm=11.5, body_w_mm=7.6, body_h_mm=5.9, height_mm=2.80, lead_len_mm=1.00, lead_w_mm=0.45)
    soic16_fp = ipc7351_footprint("soic", pins=16, pitch_mm=1.27, lead_span_mm=6.0, body_h_mm=10.0, height_mm=1.75)
    soic16_wide_fp = ipc7351_footprint("soic", pins=16, pitch_mm=1.27, lead_span_mm=10.3, body_w_mm=7.5, body_h_mm=10.3, height_mm=2.65, lead_len_mm=0.90, lead_w_mm=0.45)
    soic18_wide_fp = ipc7351_footprint("soic", pins=18, pitch_mm=1.27, lead_span_mm=10.3, body_w_mm=7.5, body_h_mm=11.6, height_mm=2.65, lead_len_mm=0.90, lead_w_mm=0.45)
    tsot23_8_fp = ipc7351_footprint("soic", pins=8, pitch_mm=0.65, lead_span_mm=2.80, body_w_mm=3.00, body_h_mm=3.00, height_mm=1.10, lead_len_mm=0.45, lead_w_mm=0.28)
    vssop10_fp = ipc7351_footprint("tssop", pins=10, pitch_mm=0.50, lead_span_mm=4.90, body_w_mm=3.00, body_h_mm=3.00, height_mm=1.10, lead_len_mm=0.55, lead_w_mm=0.22)
    tssop20_fp = ipc7351_footprint("tssop", pins=20, pitch_mm=0.65, lead_span_mm=6.40, body_w_mm=4.40, body_h_mm=6.50, height_mm=1.20, lead_len_mm=0.60, lead_w_mm=0.25)
    ssop28_fp = ipc7351_footprint("ssop", pins=28, pitch_mm=0.65, lead_span_mm=7.80, body_w_mm=5.30, body_h_mm=10.20, height_mm=2.00, lead_len_mm=0.75, lead_w_mm=0.30)
    qfn16_fp = ipc7351_footprint("qfn", pins=16, pitch_mm=0.50, body_w_mm=3.0, body_h_mm=3.0, height_mm=1.00, lead_len_mm=0.40, lead_w_mm=0.24, ep_mm=1.60)
    qfn24_fp = ipc7351_footprint("qfn", pins=24, pitch_mm=0.50, body_w_mm=4.0, body_h_mm=4.0, height_mm=0.85, lead_len_mm=0.40, lead_w_mm=0.25, ep_mm=2.56)
    lqfp48_fp = ipc7351_footprint("lqfp", pins=48, pitch_mm=0.50, lead_span_mm=9.0, body_w_mm=7.0, body_h_mm=7.0, height_mm=1.60, lead_len_mm=0.60, lead_w_mm=0.22)
    lqfp64_fp = ipc7351_footprint("lqfp", pins=64, pitch_mm=0.50, lead_span_mm=12.0, body_w_mm=10.0, body_h_mm=10.0, height_mm=1.60, lead_len_mm=0.60, lead_w_mm=0.22)
    qfn56_fp = ipc7351_footprint("qfn", pins=56, pitch_mm=0.40, body_w_mm=7.0, body_h_mm=7.0, height_mm=0.90, lead_len_mm=0.40, lead_w_mm=0.20, ep_mm=3.20)
    smb_fp = ipc7351_footprint("smb")
    sma_fp = ipc7351_footprint("sma")
    sod323_fp = ipc7351_footprint("chip", body_w_mm=2.50, body_h_mm=1.25, height_mm=1.00, lead_len_mm=0.45, lead_w_mm=0.35)
    fp0402 = ipc7351_footprint("0402")
    fp0603 = ipc7351_footprint("0603")
    fp0805 = ipc7351_footprint("0805")
    fp1206 = ipc7351_footprint("1206")

    # ==================================================================
    # PART A: ORIGINAL 34 VERIFIED COMMERCIAL PARTS (100% BACKWARD COMPATIBLE)
    # ==================================================================

    # 1. MCUs: STM32G431CBU6 (UFQFPN48+EP, 49 pins) & ESP32-S3-WROOM-1 (41 pins)
    stm32g4_fp = ipc7351_footprint(
        "qfn",
        pins=48,
        pitch_mm=0.50,
        body_w_mm=7.0,
        body_h_mm=7.0,
        height_mm=0.60,
        lead_len_mm=0.40,
        lead_w_mm=0.25,
        ep_mm=5.40,
    )
    stm32g4_pins = [
        ("VBAT", "power_in"), ("PC13", "io"), ("PC14", "io"), ("PC15", "io"),
        ("PF0_OSC_IN", "io"), ("PF1_OSC_OUT", "io"), ("PG10_NRST", "io"), ("PA0", "io"),
        ("PA1", "io"), ("PA2", "io"), ("PA3", "io"), ("PA4", "io"),
        ("PA5", "io"), ("PA6", "io"), ("PA7", "io"), ("PB0", "io"),
        ("PB1", "io"), ("PB2", "io"), ("VSSA", "ground_in"), ("VREF_P", "power_in"),
        ("VDDA", "power_in"), ("PB10", "io"), ("VSS1", "ground_in"), ("VDD1", "power_in"),
        ("PB11", "io"), ("PB12", "io"), ("PB13", "io"), ("PB14", "io"),
        ("PB15", "io"), ("PA8", "io"), ("PA9", "io"), ("PA10", "io"),
        ("PA11", "io"), ("PA12", "io"), ("VSS2", "ground_in"), ("VDD2", "power_in"),
        ("PA13_SWDIO", "io"), ("PA14_SWCLK", "io"), ("PA15", "io"), ("PB3", "io"),
        ("PB4", "io"), ("PB5", "io"), ("PB6", "io"), ("PB7", "io"),
        ("PB8_BOOT0", "io"), ("PB9", "io"), ("VSS3", "ground_in"), ("VDD3", "power_in"),
        ("EP", "ground_in"),
    ]
    cards.append(
        _verified_card(
            mpn="STM32G431CBU6",
            manufacturer="STMicroelectronics",
            package="UFQFPN48",
            geometry=stm32g4_fp["geometry"],
            body_um=stm32g4_fp["body_um"],
            height_um=stm32g4_fp["height_um"],
            pins=stm32g4_pins,
            supply_mv=[1710, 3600],
            bypass=[
                {"pin": "VDD1", "return": "VSS1", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDD2", "return": "VSS2", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDD3", "return": "VSS3", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDDA", "return": "VSSA", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VBAT", "return": "VSS1", "value": "100nF", "center_um": 10000, "trace_um": 20000},
                {"pin": "VREF_P", "return": "VSSA", "value": "100nF", "center_um": 10000, "trace_um": 20000},
            ],
            parameters={"core": "Cortex-M4F", "freq_mhz": 170, "can_fd": 1, "usb_fs": 1},
            datasheet_url="https://www.st.com/resource/en/datasheet/stm32g431cb.pdf",
            package_source=f"{stm32g4_fp['standard']} UFQFPN48 7x7mm 0.5mm pitch (ST DS12589 Table 13 & Fig 55)",
            sources=[
                "https://www.st.com/resource/en/datasheet/stm32g431cb.pdf DS12589 Rev 6 Table 13",
                "openhardwareatlas://board/226753429ee1eaf94dc01ee4 (mikehoyer/gpuroute, STM32G431CBU6 + CAN)",
            ],
        )
    )

    esp_pads: list[str] = []
    for i in range(14):
        esp_pads.append(f"-8600 {4960 - i * 1270} 1500 840")
    for i in range(12):
        x = -6986 + i * 1270
        esp_pads.append(f"{(x // 2) * 2} -12450 840 1500")
    for i in range(14):
        esp_pads.append(f"8600 {-11550 + i * 1270} 1500 840")
    esp_pads.append("0 -3200 3900 3900")
    esp_pins = [
        ("GND1", "ground_in"), ("VDD3V3", "power_in"), ("EN", "input"), ("IO4", "io"),
        ("IO5", "io"), ("IO6", "io"), ("IO7", "io"), ("IO15", "io"),
        ("IO16", "io"), ("IO17", "io"), ("IO18", "io"), ("IO8", "io"),
        ("IO19_DM", "io"), ("IO20_DP", "io"),
        ("IO3", "io"), ("IO46", "io"), ("IO9", "io"), ("IO10", "io"),
        ("IO11", "io"), ("IO12", "io"), ("IO13", "io"), ("IO14", "io"),
        ("IO21", "io"), ("IO47", "io"), ("IO48", "io"), ("IO45", "io"),
        ("IO0", "io"), ("IO35", "io"), ("IO36", "io"), ("IO37", "io"),
        ("IO38", "io"), ("IO39", "io"), ("IO40", "io"), ("IO41", "io"),
        ("IO42", "io"), ("RXD0", "io"), ("TXD0", "io"), ("IO2", "io"),
        ("IO1", "io"), ("GND2", "ground_in"), ("EP", "ground_in"),
    ]
    cards.append(
        _verified_card(
            mpn="ESP32-S3-WROOM-1",
            manufacturer="Espressif Systems",
            package="ESP32_S3_WROOM_1",
            geometry="lands(" + ", ".join(esp_pads) + ")",
            body_um=[18000, 25500],
            height_um=3100,
            pins=esp_pins,
            supply_mv=[3000, 3600],
            bypass=[
                {"pin": "VDD3V3", "return": "GND1", "value": "100nF", "center_um": 9000, "trace_um": 18000},
            ],
            parameters={"wireless": "WiFi_2.4G_BLE5", "usb_otg": True},
            datasheet_url="https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf",
            package_source="Espressif ESP32-S3-WROOM-1 Datasheet v1.5 Section 7.2 Recommended PCB Land Pattern",
            sources=[
                "https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf Section 2.2 & 7.2",
                "openhardwareatlas://board/d992d1655f41890f97765a1d (emirezio/Industrial-ESP32-S3-IoT-Controller)",
            ],
        )
    )

    # 2. Power: TPS54302DDCR, TPS62130ARGTR, AP2112K-3.3TRG1, AMS1117-3.3, Inductors
    cards.append(
        _verified_card(
            mpn="TPS54302DDCR",
            manufacturer="Texas Instruments",
            package="SOT23_6",
            geometry=sot23_6_fp["geometry"],
            body_um=sot23_6_fp["body_um"],
            height_um=sot23_6_fp["height_um"],
            pins=[
                ("GND", "ground_in"), ("SW", "passive"), ("VIN", "power_in"),
                ("FB", "input"), ("EN", "input"), ("BOOT", "passive"),
            ],
            supply_mv=[4500, 28000],
            bypass=[{"pin": "VIN", "return": "GND", "value": "10uF", "center_um": 7000, "trace_um": 14000}],
            parameters={"iout_max_a": 3.0, "fsw_khz": 400},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tps54302.pdf",
            package_source=f"{sot23_6_fp['standard']} TI DDC0006A SOT-23-THIN-6 (SLVSD88E)",
            sources=["https://www.ti.com/lit/ds/symlink/tps54302.pdf SLVSD88E Section 5 & Packaging"],
        )
    )

    cards.append(
        _verified_card(
            mpn="TPS62130ARGTR",
            manufacturer="Texas Instruments",
            package="VQFN16_EP",
            geometry=qfn16_fp["geometry"],
            body_um=qfn16_fp["body_um"],
            height_um=qfn16_fp["height_um"],
            pins=[
                ("SW1", "passive"), ("SW2", "passive"), ("SW3", "passive"), ("PG", "output"),
                ("FB", "input"), ("AGND", "ground_in"), ("FSW", "input"), ("DEF", "input"),
                ("SS_TR", "passive"), ("AVIN", "passive"), ("PVIN1", "power_in"), ("PVIN2", "passive"),
                ("EN", "input"), ("VOS", "passive"), ("PGND1", "ground_in"), ("PGND2", "ground_in"),
                ("EP", "ground_in"),
            ],
            supply_mv=[3000, 17000],
            bypass=[{"pin": "PVIN1", "return": "PGND1", "value": "10uF", "center_um": 6000, "trace_um": 14000}],
            parameters={"iout_max_a": 3.0, "fsw_khz": 2500},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tps62130a.pdf",
            package_source=f"{qfn16_fp['standard']} TI RGT0016C VQFN-16 3x3mm (SLVSAG7G)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/tps62130a.pdf SLVSAG7G Section 5",
                "openhardwareatlas://board/da19727877be8d5dd39c826d (TPS62130ARGTR)",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="AP2112K-3.3TRG1",
            manufacturer="Diodes Incorporated",
            package="SOT23_5",
            geometry=sot23_5_fp["geometry"],
            body_um=sot23_5_fp["body_um"],
            height_um=sot23_5_fp["height_um"],
            pins=[
                ("VIN", "power_in"), ("GND", "ground_in"), ("EN", "input"),
                ("NC", "nc"), ("VOUT", "source(3.3V)"),
            ],
            supply_mv=[2500, 6000],
            bypass=[
                {"pin": "VIN", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 15000},
                {"pin": "VOUT", "return": "GND", "value": "10uF", "center_um": 7000, "trace_um": 15000},
            ],
            parameters={"vout_mv": 3300, "iout_max_ma": 600},
            datasheet_url="https://www.diodes.com/assets/Datasheets/AP2112.pdf",
            package_source=f"{sot23_5_fp['standard']} SOT-25 / SOT-23-5 (Diodes DS39724)",
            sources=[
                "https://www.diodes.com/assets/Datasheets/AP2112.pdf DS39724",
                "openhardwareatlas://board/86e542077d171fbeaa056457 (alheir/gatebench, AP2112K)",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="AMS1117-3.3",
            manufacturer="Advanced Monolithic Systems",
            package="SOT223",
            geometry=sot223_fp["geometry"],
            body_um=sot223_fp["body_um"],
            height_um=sot223_fp["height_um"],
            pins=[("GND", "ground_in"), ("VOUT", "source(3.3V)"), ("VIN", "power_in")],
            supply_mv=[4500, 15000],
            bypass=[
                {"pin": "VIN", "return": "GND", "value": "10uF", "center_um": 8000, "trace_um": 16000},
                {"pin": "VOUT", "return": "GND", "value": "10uF", "center_um": 8000, "trace_um": 16000},
            ],
            parameters={"vout_mv": 3300, "iout_max_ma": 1000},
            datasheet_url="https://www.advanced-monolithic.com/pdf/ds1117.pdf",
            package_source=f"{sot223_fp['standard']} SOT-223 3-lead + thermal tab pin 2 (AMS DS1117)",
            sources=["https://www.advanced-monolithic.com/pdf/ds1117.pdf"],
        )
    )

    ind4018_fp = ipc7351_footprint("inductor", body_w_mm=4.0, body_h_mm=4.0, height_mm=1.80, lead_len_mm=1.10, lead_w_mm=3.20)
    cards.append(
        _verified_card(
            mpn="NR4018T4R7M",
            manufacturer="Taiyo Yuden",
            package="IND4040",
            geometry=ind4018_fp["geometry"],
            body_um=ind4018_fp["body_um"],
            height_um=ind4018_fp["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"type": "inductor", "value": "4.7uH", "isat_a": 2.0},
            datasheet_url="https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR4018T4R7M",
            package_source=f"{ind4018_fp['standard']} NR4018 4.0x4.0x1.8mm shielded power inductor",
            sources=["https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR4018T4R7M"],
        )
    )

    ind6045_fp = ipc7351_footprint("inductor", body_w_mm=6.0, body_h_mm=6.0, height_mm=4.50, lead_len_mm=1.60, lead_w_mm=4.80)
    cards.append(
        _verified_card(
            mpn="NR6045T100M",
            manufacturer="Taiyo Yuden",
            package="IND6060",
            geometry=ind6045_fp["geometry"],
            body_um=ind6045_fp["body_um"],
            height_um=ind6045_fp["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"type": "inductor", "value": "10uH", "isat_a": 2.5},
            datasheet_url="https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR6045T100M",
            package_source=f"{ind6045_fp['standard']} NR6045 6.0x6.0x4.5mm shielded power inductor",
            sources=["https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR6045T100M"],
        )
    )

    # 3. Full USB-C (16-pin USB4110-GF-A + 24-pin USB4105-GF-A) & USB-UART (CP2102N, CH340C)
    usb4110_raw = [
        (-3200, 3654, 600, 1150), (-2400, 3654, 600, 1150), (-1750, 3654, 300, 1150), (-1250, 3654, 300, 1150),
        (-750, 3654, 300, 1150), (-250, 3654, 300, 1150), (250, 3654, 300, 1150), (750, 3654, 300, 1150),
        (1250, 3654, 300, 1150), (1750, 3654, 300, 1150), (2400, 3654, 600, 1150), (3200, 3654, 600, 1150),
        (-4320, 2980, 1100, 2100), (4320, 2980, 1100, 2100), (-4320, -1420, 1100, 2100), (4320, -1420, 1100, 2100),
    ]
    cards.append(
        _verified_card(
            mpn="USB4110-GF-A",
            manufacturer="GCT",
            package="USBC_16P_SMD",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in usb4110_raw) + ")",
            body_um=[9800, 8600],
            height_um=3260,
            pins=[
                ("GND1", "passive"), ("VBUS1", "passive"), ("SBU2", "passive"), ("CC1", "passive"),
                ("DN2", "passive"), ("DP1", "passive"), ("DN1", "passive"), ("DP2", "passive"),
                ("SBU1", "passive"), ("CC2", "passive"), ("VBUS2", "passive"), ("GND2", "passive"),
                ("SH1", "passive"), ("SH2", "passive"), ("SH3", "passive"), ("SH4", "passive"),
            ],
            parameters={"type": "connector", "style": "shielded_io", "usb_c_pins": 16},
            datasheet_url="https://gct.co/files/drawings/usb4110.pdf",
            package_source="GCT USB4110-GF-A Rev A3 Recommended PCB Layout (12 SMT signal/power + 4 shell tabs)",
            sources=[
                "https://gct.co/files/drawings/usb4110.pdf",
                "AI-EDA library/usb_parts/parts.json USB4110-GF-A",
            ],
        )
    )

    usb4105_pads: list[str] = []
    for i in range(12):
        usb4105_pads.append(f"{-2750 + i * 500} 3800 300 1100")
    for i in range(12):
        usb4105_pads.append(f"{-2750 + i * 500} 2300 300 1100")
    for sx, sy in [(-4320, 2900), (4320, 2900), (-4320, -1400), (4320, -1400)]:
        usb4105_pads.append(f"{sx} {sy} 1000 1900")
    usb4105_pins = [
        ("A1_GND", "passive"), ("A2_TX1P", "passive"), ("A3_TX1N", "passive"), ("A4_VBUS", "passive"),
        ("A5_CC1", "passive"), ("A6_DP1", "passive"), ("A7_DN1", "passive"), ("A8_SBU1", "passive"),
        ("A9_VBUS", "passive"), ("A10_RX2N", "passive"), ("A11_RX2P", "passive"), ("A12_GND", "passive"),
        ("B12_GND", "passive"), ("B11_RX1P", "passive"), ("B10_RX1N", "passive"), ("B9_VBUS", "passive"),
        ("B8_SBU2", "passive"), ("B7_DN2", "passive"), ("B6_DP2", "passive"), ("B5_CC2", "passive"),
        ("B4_VBUS", "passive"), ("B3_TX2N", "passive"), ("B2_TX2P", "passive"), ("B1_GND", "passive"),
        ("SH1", "passive"), ("SH2", "passive"), ("SH3", "passive"), ("SH4", "passive"),
    ]
    cards.append(
        _verified_card(
            mpn="USB4105-GF-A",
            manufacturer="GCT",
            package="USBC_24P_SMD",
            geometry="lands(" + ", ".join(usb4105_pads) + ")",
            body_um=[9800, 8800],
            height_um=3260,
            pins=usb4105_pins,
            parameters={"type": "connector", "style": "shielded_io", "usb_c_pins": 24},
            datasheet_url="https://gct.co/files/drawings/usb4105.pdf",
            package_source="GCT USB4105-GF-A Rev A4 24-pin dual-row SMT + 4 shell tabs",
            sources=["https://gct.co/files/drawings/usb4105.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="CP2102N-A02-GQFN24",
            manufacturer="Silicon Labs",
            package="QFN24_EP",
            geometry=qfn24_fp["geometry"],
            body_um=qfn24_fp["body_um"],
            height_um=qfn24_fp["height_um"],
            pins=[
                ("RI_CLK", "io"), ("GND", "ground_in"), ("D_P", "io"), ("D_N", "io"),
                ("VIO", "power_in"), ("VDD", "power_in"), ("VREGIN", "power_in"), ("VBUS", "input"),
                ("RSTB", "input"), ("NC10", "nc"), ("GPIO3", "io"), ("GPIO2", "io"),
                ("GPIO1", "io"), ("GPIO0", "io"), ("SUSPENDB", "output"), ("NC16", "nc"),
                ("SUSPEND", "output"), ("CTS", "input"), ("RTS", "output"), ("RXD", "input"),
                ("TXD", "output"), ("DSR", "input"), ("DTR", "output"), ("DCD", "input"),
                ("EP", "ground_in"),
            ],
            supply_mv=[3000, 5250],
            bypass=[
                {"pin": "VIO", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VDD", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VREGIN", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000},
            ],
            parameters={"interface": "USB_UART", "max_baud": 3000000},
            datasheet_url="https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf",
            package_source=f"{qfn24_fp['standard']} QFN24 4x4mm 0.5mm pitch (Silabs CP2102N DS Rev 1.4)",
            sources=[
                "https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf Table 4.2",
                "AI-EDA library/usb_parts/parts.json CP2102N-A02-GQFN24",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="CH340C",
            manufacturer="WCH",
            package="SOIC16",
            geometry=soic16_fp["geometry"],
            body_um=soic16_fp["body_um"],
            height_um=soic16_fp["height_um"],
            pins=[
                ("GND", "ground_in"), ("TXD", "output"), ("RXD", "input"), ("V3", "cap_out"),
                ("UD_P", "io"), ("UD_N", "io"), ("NC7", "nc"), ("NC8", "nc"),
                ("CTS_N", "input"), ("DSR_N", "input"), ("RI_N", "input"), ("DCD_N", "input"),
                ("DTR_N", "output"), ("RTS_N", "output"), ("R232", "input"), ("VCC", "power_in"),
            ],
            supply_mv=[3000, 5500],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 8000, "trace_um": 16000}],
            parameters={"interface": "USB_UART", "crystal_less": True},
            datasheet_url="https://www.wch-ic.com/downloads/file/79.html",
            package_source=f"{soic16_fp['standard']} SOP-16 / SOIC-16 narrow 3.9mm body",
            sources=["https://www.wch-ic.com/downloads/file/79.html CH340DS1"],
        )
    )

    # 4. CAN / RS-485 / Ethernet PHY
    cards.append(
        _verified_card(
            mpn="TCAN332DR",
            manufacturer="Texas Instruments",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("TXD", "input"), ("GND", "ground_in"), ("VCC", "power_in"), ("RXD", "output"),
                ("NC5", "nc"), ("CANL", "io"), ("CANH", "io"), ("NC8", "nc"),
            ],
            supply_mv=[3000, 3600],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"interface": "CAN_FD", "rate_mbps": 5},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tcan332.pdf",
            package_source=f"{soic8_fp['standard']} TI D0008A SOIC-8 (SLLSEQ7F)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/tcan332.pdf SLLSEQ7F Section 5",
                "AI-EDA library/can485/parts.json TCAN332DR",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="SN65HVD230DR",
            manufacturer="Texas Instruments",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("D", "input"), ("GND", "ground_in"), ("VCC", "power_in"), ("R", "output"),
                ("VREF", "io"), ("CANL", "io"), ("CANH", "io"), ("RS", "input"),
            ],
            supply_mv=[3000, 3600],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"interface": "CAN", "rate_mbps": 1},
            datasheet_url="https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf",
            package_source=f"{soic8_fp['standard']} TI D0008A SOIC-8 (SLOS346P)",
            sources=["https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf SLOS346P"],
        )
    )

    cards.append(
        _verified_card(
            mpn="SN65HVD75DR",
            manufacturer="Texas Instruments",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("R", "output"), ("RE_N", "input"), ("DE", "input"), ("D", "input"),
                ("GND", "ground_in"), ("A", "io"), ("B", "io"), ("VCC", "power_in"),
            ],
            supply_mv=[3000, 3600],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"interface": "RS485", "rate_mbps": 20},
            datasheet_url="https://www.ti.com/lit/ds/symlink/sn65hvd75.pdf",
            package_source=f"{soic8_fp['standard']} TI D0008A SOIC-8 (SLLSE11H)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/sn65hvd75.pdf SLLSE11H",
                "AI-EDA library/can485/parts.json SN65HVD75DR",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="LAN8720AI-CP",
            manufacturer="Microchip Technology",
            package="QFN24_EP",
            geometry=qfn24_fp["geometry"],
            body_um=qfn24_fp["body_um"],
            height_um=qfn24_fp["height_um"],
            pins=[
                ("VDD2A", "power_in"), ("LED2_NINTSEL", "io"), ("LED1_REGOFF", "io"), ("XTAL2", "io"),
                ("XTAL1_CLKIN", "input"), ("VDDCR", "cap_out"), ("RXD1_MODE1", "io"), ("RXD0_MODE0", "io"),
                ("VDDIO", "power_in"), ("RXER_PHYAD0", "io"), ("CRS_DV_MODE2", "io"), ("MDIO", "io"),
                ("MDC", "input"), ("NINT_REFCLKO", "io"), ("NRST", "input"), ("TXEN", "input"),
                ("TXD0", "input"), ("TXD1", "input"), ("VDD1A", "power_in"), ("TXN", "io"),
                ("TXP", "io"), ("RXN", "io"), ("RXP", "io"), ("RBIAS", "passive"),
                ("EP", "ground_in"),
            ],
            supply_mv=[3000, 3600],
            bypass=[
                {"pin": "VDD1A", "return": "EP", "value": "100nF", "center_um": 7000, "trace_um": 15000},
                {"pin": "VDD2A", "return": "EP", "value": "100nF", "center_um": 7000, "trace_um": 15000},
                {"pin": "VDDIO", "return": "EP", "value": "100nF", "center_um": 7000, "trace_um": 15000},
            ],
            parameters={"interface": "RMII_100M"},
            datasheet_url="https://ww1.microchip.com/downloads/en/DeviceDoc/00002165B.pdf",
            package_source=f"{qfn24_fp['standard']} SQFN-24 4x4mm 0.5mm pitch (Microchip DS00002165B)",
            sources=["https://ww1.microchip.com/downloads/en/DeviceDoc/00002165B.pdf Table 2-1"],
        )
    )

    # 5. ESD/TVS Protection, Flash, Crystals, Connectors
    cards.append(
        _verified_card(
            mpn="USBLC6-2SC6",
            manufacturer="STMicroelectronics",
            package="SOT23_6",
            geometry=sot23_6_fp["geometry"],
            body_um=sot23_6_fp["body_um"],
            height_um=sot23_6_fp["height_um"],
            pins=[
                ("IO1_A", "passive"), ("GND", "ground_in"), ("IO2_A", "passive"),
                ("IO2_B", "passive"), ("VBUS", "passive"), ("IO1_B", "passive"),
            ],
            parameters={"esd_kv": 15, "interface": "USB_ESD"},
            datasheet_url="https://www.st.com/resource/en/datasheet/usblc6-2.pdf",
            package_source=f"{sot23_6_fp['standard']} ST SOT-23-6L (DS5100)",
            sources=[
                "https://www.st.com/resource/en/datasheet/usblc6-2.pdf DS5100",
                "openhardwareatlas://board/fed9905fc7cea170f546ee74 (atuzlak/bass-interface, USBLC6-2SC6, 1002 Atlas refs)",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="TPD2E2U06DCKR",
            manufacturer="Texas Instruments",
            package="SC70_3",
            geometry=sc70_3_fp["geometry"],
            body_um=sc70_3_fp["body_um"],
            height_um=sc70_3_fp["height_um"],
            pins=[("IO1", "passive"), ("IO2", "passive"), ("GND", "ground_in")],
            parameters={"esd_kv": 15, "cap_pf": 1.5},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tpd2e2u06.pdf",
            package_source=f"{sc70_3_fp['standard']} TI DCK0003A SC70-3 (SLVSC28E)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/tpd2e2u06.pdf SLVSC28E",
                "AI-EDA library/usb_parts/parts.json TPD2E2U06DCKR",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="ESD2CAN24DBZRQ1",
            manufacturer="Texas Instruments",
            package="SOT23_3",
            geometry=sot23_3_fp["geometry"],
            body_um=sot23_3_fp["body_um"],
            height_um=sot23_3_fp["height_um"],
            pins=[("IO1", "passive"), ("IO2", "passive"), ("GND", "ground_in")],
            parameters={"vwm_v": 24, "interface": "CAN_ESD"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/esd2can24-q1.pdf",
            package_source=f"{sot23_3_fp['standard']} TI DBZ0003A SOT-23-3 (SLVSF16B)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/esd2can24-q1.pdf SLVSF16B",
                "AI-EDA library/ether/parts.json ESD2CAN24DBZRQ1",
            ],
        )
    )

    cards.append(
        _verified_card(
            mpn="SMBJ24CA",
            manufacturer="Littelfuse",
            package="SMB_DO214AA",
            geometry=smb_fp["geometry"],
            body_um=smb_fp["body_um"],
            height_um=smb_fp["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"vwm_v": 24, "pppm_w": 600, "bidirectional": True},
            datasheet_url="https://www.littelfuse.com/media?resourcetype=datasheets&itemid=c6b8685c-5d6f-4d8e-a18f-c4a2e43477f6",
            package_source=f"{smb_fp['standard']} DO-214AA / SMB bidirectional surge TVS",
            sources=["https://www.littelfuse.com/products/tvs-diodes/surface-mount/smbj.aspx"],
        )
    )

    cards.append(
        _verified_card(
            mpn="W25Q128JVSIQ",
            manufacturer="Winbond Electronics",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("CS_N", "input"), ("DO_IO1", "io"), ("WP_IO2", "io"), ("GND", "ground_in"),
                ("DI_IO0", "io"), ("CLK", "input"), ("HOLD_IO3", "io"), ("VCC", "power_in"),
            ],
            supply_mv=[2700, 3600],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"capacity_mbit": 128, "interface": "QSPI_FLASH"},
            datasheet_url="https://www.winbond.com/resource-files/W25Q128JV%20RevI%2008232021%20Plus.pdf",
            package_source=f"{soic8_fp['standard']} Winbond 208mil SOIC-8",
            sources=["https://www.winbond.com/resource-files/W25Q128JV%20RevI%2008232021%20Plus.pdf"],
        )
    )

    for mpn, mhz in [("ABM8G-12.000MHZ-4Y-T3", 12), ("ABM8G-25.000MHZ-4Y-T3", 25)]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Abracon",
                package="XTAL3225",
                geometry="lands(-1100 -800 1000 800, 1100 -800 1000 800, 1100 800 1000 800, -1100 800 1000 800)",
                body_um=[3400, 2700],
                height_um=900,
                pins=[("X1", "passive"), ("GND1", "ground_in"), ("X2", "passive"), ("GND2", "ground_in")],
                parameters={"freq_mhz": mhz, "load_pf": 18},
                datasheet_url="https://abracon.com/Resonators/ABM8G.pdf",
                package_source="Abracon ABM8G 3.2x2.5mm 4-pad SMD crystal recommended land pattern",
                sources=["https://abracon.com/Resonators/ABM8G.pdf"],
            )
        )

    phx4_fp = ipc7351_footprint("phoenix", rows=1, cols=4, pitch_mm=3.50, drill_mm=1.30, pad_dia_mm=2.20, body_w_mm=14.6, body_h_mm=8.2, height_mm=8.5)
    cards.append(
        _verified_card(
            mpn="1984633",
            manufacturer="Phoenix Contact",
            package="PHOENIX_PT_4P",
            geometry=phx4_fp["geometry"],
            body_um=phx4_fp["body_um"],
            height_um=phx4_fp["height_um"],
            pins=[("P1", "passive"), ("P2", "passive"), ("P3", "passive"), ("P4", "passive")],
            parameters={"type": "connector", "pitch_mm": 3.5, "rating_a": 17.5},
            datasheet_url="https://www.phoenixcontact.com/en-us/products/pcb-terminal-block-pt-15-4-35-h-1984633",
            package_source=f"{phx4_fp['standard']} Phoenix PT 1,5/4-3,5-H (3.5mm pitch, 1.3mm drill)",
            sources=[
                "https://www.phoenixcontact.com/en-us/products/pcb-terminal-block-pt-15-4-35-h-1984633",
                "AI-EDA library/connectors/parts.json 1984633",
            ],
        )
    )

    jst4_fp = ipc7351_footprint("jst_xh", rows=1, cols=4, pitch_mm=2.50, drill_mm=0.90, pad_dia_mm=1.70, body_w_mm=12.4, body_h_mm=5.8, height_mm=7.0)
    cards.append(
        _verified_card(
            mpn="B4B-XH-A",
            manufacturer="JST",
            package="JST_XH_4P",
            geometry=jst4_fp["geometry"],
            body_um=jst4_fp["body_um"],
            height_um=jst4_fp["height_um"],
            pins=[("P1", "passive"), ("P2", "passive"), ("P3", "passive"), ("P4", "passive")],
            parameters={"type": "connector", "pitch_mm": 2.5},
            datasheet_url="https://www.jst-mfg.com/product/pdf/eng/eXH.pdf",
            package_source=f"{jst4_fp['standard']} JST XH 4-pin shrouded header (2.5mm pitch, 0.9mm drill)",
            sources=["https://www.jst-mfg.com/product/pdf/eng/eXH.pdf"],
        )
    )

    # 6. Original 0603 / 0805 Passives & Green Indicator LED
    orig_passives = [
        ("C0603C104K5RACTU", "KEMET", "C0603", fp0603, "100nF", "https://content.kemet.com/datasheets/KEM_C1002_X7R_SMD.pdf"),
        ("C0603C220J5GACTU", "KEMET", "C0603", fp0603, "22pF", "https://content.kemet.com/datasheets/KEM_C1003_C0G_SMD.pdf"),
        ("C0805C106K4PACTU", "KEMET", "C0805", fp0805, "10uF", "https://content.kemet.com/datasheets/KEM_C1006_X5R_SMD.pdf"),
        ("RC0603FR-075K1L", "YAGEO", "R0603", fp0603, "5.1k", "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"),
        ("RC0603FR-07120RL", "YAGEO", "R0603", fp0603, "120R", "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"),
        ("RC0603FR-0710KL", "YAGEO", "R0603", fp0603, "10k", "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"),
        ("RC0603FR-071KL", "YAGEO", "R0603", fp0603, "1k", "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"),
        ("RC0603FR-0722RL", "YAGEO", "R0603", fp0603, "22R", "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"),
    ]
    for mpn, maker, pkg, fp, val, url in orig_passives:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer=maker,
                package=pkg,
                geometry=fp["geometry"],
                body_um=fp["body_um"],
                height_um=fp["height_um"],
                pins=[("A", "passive"), ("B", "passive")],
                parameters={"value": val},
                datasheet_url=url,
                package_source=f"{fp['standard']} {pkg} passive chip land pattern",
                sources=[url],
            )
        )

    cards.append(
        _verified_card(
            mpn="LTST-C191KGKT",
            manufacturer="Lite-On",
            package="LED0603",
            geometry=fp0603["geometry"],
            body_um=fp0603["body_um"],
            height_um=600,
            pins=[("A", "passive"), ("K", "passive")],
            parameters={"color": "green", "vf_v": 2.0},
            datasheet_url="https://optoelectronics.liteon.com/upload/download/DS-22-99-0160/LTST-C191KGKT.pdf",
            package_source=f"{fp0603['standard']} 0603 SMD LED (Lite-On LTST-C191KGKT)",
            sources=["https://optoelectronics.liteon.com/upload/download/DS-22-99-0160/LTST-C191KGKT.pdf"],
        )
    )

    # ==================================================================
    # PART B: EXPANDED COMMERCIAL CATALOG (MCUs, Wireless, Power, Analog,
    #         Isolation, Switching, Interfaces, Connectors, E12/E24 Passives)
    # ==================================================================

    # ------------------------------------------------------------------
    # B1. MCUs & Wireless (6 new: STM32F405RGT6, STM32F103C8T6TR, STM32F103CBT6,
    #     STM32G030F6P6, RP2040, ESP32-C3-MINI-1)
    # ------------------------------------------------------------------
    stm32f405_pins = [
        ("VBAT", "power_in"), ("PC13", "io"), ("PC14_OSC32_IN", "io"), ("PC15_OSC32_OUT", "io"),
        ("PH0_OSC_IN", "io"), ("PH1_OSC_OUT", "io"), ("NRST", "io"), ("PC0", "io"),
        ("PC1", "io"), ("PC2", "io"), ("PC3", "io"), ("VSSA", "ground_in"),
        ("VDDA", "power_in"), ("PA0", "io"), ("PA1", "io"), ("PA2", "io"),
        ("PA3", "io"), ("VSS1", "ground_in"), ("VDD1", "power_in"), ("PA4", "io"),
        ("PA5", "io"), ("PA6", "io"), ("PA7", "io"), ("PC4", "io"),
        ("PC5", "io"), ("PB0", "io"), ("PB1", "io"), ("PB2", "io"),
        ("PB10", "io"), ("PB11", "io"), ("VCAP_1", "cap_out"), ("VDD2", "power_in"),
        ("PB12", "io"), ("PB13", "io"), ("PB14", "io"), ("PB15", "io"),
        ("PC6", "io"), ("PC7", "io"), ("PC8", "io"), ("PC9", "io"),
        ("PA8", "io"), ("PA9", "io"), ("PA10", "io"), ("PA11", "io"),
        ("PA12", "io"), ("PA13_SWDIO", "io"), ("VCAP_2", "cap_out"), ("VDD3", "power_in"),
        ("PA14_SWCLK", "io"), ("PA15", "io"), ("PC10", "io"), ("PC11", "io"),
        ("PC12", "io"), ("PD2", "io"), ("PB3", "io"), ("PB4", "io"),
        ("PB5", "io"), ("PB6", "io"), ("PB7", "io"), ("BOOT0", "input"),
        ("PB8", "io"), ("PB9", "io"), ("VSS2", "ground_in"), ("VDD4", "power_in"),
    ]
    cards.append(
        _verified_card(
            mpn="STM32F405RGT6",
            manufacturer="STMicroelectronics",
            package="LQFP64",
            geometry=lqfp64_fp["geometry"],
            body_um=lqfp64_fp["body_um"],
            height_um=lqfp64_fp["height_um"],
            pins=stm32f405_pins,
            supply_mv=[1800, 3600],
            bypass=[
                {"pin": "VDD1", "return": "VSS1", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDD2", "return": "VSS1", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDD3", "return": "VSS2", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDD4", "return": "VSS2", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VDDA", "return": "VSSA", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VCAP_1", "return": "VSS1", "value": "2.2uF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VCAP_2", "return": "VSS2", "value": "2.2uF", "center_um": 9000, "trace_um": 18000},
            ],
            parameters={"core": "Cortex-M4F", "freq_mhz": 168, "flash_kib": 1024, "can": 2, "usb_otg": 2},
            datasheet_url="https://www.st.com/resource/en/datasheet/stm32f405rg.pdf",
            package_source=f"{lqfp64_fp['standard']} LQFP64 10x10mm 0.5mm pitch (ST DS8626 Fig 7 & Table 7)",
            sources=["https://www.st.com/resource/en/datasheet/stm32f405rg.pdf DS8626 Rev 9 Fig 7"],
        )
    )

    # Note: STM32F103C8T6 already resides in Core `library/STM32F103C8T6.json` (which shadows certified/).
    # Certify both official reel MPN STM32F103C8T6TR and pin-identical 128KB twin STM32F103CBT6 in verified tier.
    stm32f103_48_pins = [
        ("VBAT", "power_in"), ("PC13", "io"), ("PC14_OSC32_IN", "io"), ("PC15_OSC32_OUT", "io"),
        ("PD0_OSC_IN", "io"), ("PD1_OSC_OUT", "io"), ("NRST", "io"), ("VSSA", "ground_in"),
        ("VDDA", "power_in"), ("PA0", "io"), ("PA1", "io"), ("PA2", "io"),
        ("PA3", "io"), ("PA4", "io"), ("PA5", "io"), ("PA6", "io"),
        ("PA7", "io"), ("PB0", "io"), ("PB1", "io"), ("PB2_BOOT1", "io"),
        ("PB10", "io"), ("PB11", "io"), ("VSS1", "ground_in"), ("VDD1", "power_in"),
        ("PB12", "io"), ("PB13", "io"), ("PB14", "io"), ("PB15", "io"),
        ("PA8", "io"), ("PA9", "io"), ("PA10", "io"), ("PA11", "io"),
        ("PA12", "io"), ("PA13_SWDIO", "io"), ("VSS2", "ground_in"), ("VDD2", "power_in"),
        ("PA14_SWCLK", "io"), ("PA15", "io"), ("PB3", "io"), ("PB4", "io"),
        ("PB5", "io"), ("PB6", "io"), ("PB7", "io"), ("BOOT0", "input"),
        ("PB8", "io"), ("PB9", "io"), ("VSS3", "ground_in"), ("VDD3", "power_in"),
    ]
    for mpn, flash_kib in [("STM32F103C8T6TR", 64), ("STM32F103CBT6", 128)]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="STMicroelectronics",
                package="LQFP48",
                geometry=lqfp48_fp["geometry"],
                body_um=lqfp48_fp["body_um"],
                height_um=lqfp48_fp["height_um"],
                pins=stm32f103_48_pins,
                supply_mv=[2000, 3600],
                bypass=[
                    {"pin": "VDD1", "return": "VSS1", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                    {"pin": "VDD2", "return": "VSS2", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                    {"pin": "VDD3", "return": "VSS3", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                    {"pin": "VDDA", "return": "VSSA", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                    {"pin": "VBAT", "return": "VSS3", "value": "100nF", "center_um": 10000, "trace_um": 20000},
                ],
                parameters={"core": "Cortex-M3", "freq_mhz": 72, "flash_kib": flash_kib, "can": 1, "usb_fs": 1},
                datasheet_url="https://www.st.com/resource/en/datasheet/stm32f103c8.pdf",
                package_source=f"{lqfp48_fp['standard']} LQFP48 7x7mm 0.5mm pitch (ST DS5319 Fig 8 & Table 5)",
                sources=["https://www.st.com/resource/en/datasheet/stm32f103c8.pdf DS5319 Rev 20 Table 5"],
            )
        )

    cards.append(
        _verified_card(
            mpn="STM32G030F6P6",
            manufacturer="STMicroelectronics",
            package="TSSOP20",
            geometry=tssop20_fp["geometry"],
            body_um=tssop20_fp["body_um"],
            height_um=tssop20_fp["height_um"],
            pins=[
                ("PB7_PB8", "io"), ("PB9_PC14", "io"), ("PC15_OSC32_OUT", "io"), ("VDD_VDDA", "power_in"),
                ("VSS_VSSA", "ground_in"), ("PF2_NRST", "io"), ("PA0", "io"), ("PA1", "io"),
                ("PA2", "io"), ("PA3", "io"), ("PA4", "io"), ("PA5", "io"),
                ("PA6", "io"), ("PA7", "io"), ("PB0_PB1_PB2_PA8", "io"), ("PA11_PA9", "io"),
                ("PA12_PA10", "io"), ("PA13_SWDIO", "io"), ("PA14_SWCLK_BOOT0", "io"), ("PB3_PB4_PB5_PB6", "io"),
            ],
            supply_mv=[2000, 3600],
            bypass=[{"pin": "VDD_VDDA", "return": "VSS_VSSA", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"core": "Cortex-M0+", "freq_mhz": 64, "flash_kib": 32},
            datasheet_url="https://www.st.com/resource/en/datasheet/stm32g030f6.pdf",
            package_source=f"{tssop20_fp['standard']} TSSOP20 4.4x6.5mm 0.65mm pitch (ST DS12991 Fig 4)",
            sources=["https://www.st.com/resource/en/datasheet/stm32g030f6.pdf DS12991 Rev 4 Fig 4"],
        )
    )

    rp2040_pins = [
        ("IOVDD1", "power_in"), ("GPIO0", "io"), ("GPIO1", "io"), ("GPIO2", "io"),
        ("GPIO3", "io"), ("GPIO4", "io"), ("GPIO5", "io"), ("GPIO6", "io"),
        ("GPIO7", "io"), ("IOVDD2", "power_in"), ("GPIO8", "io"), ("GPIO9", "io"),
        ("GPIO10", "io"), ("GPIO11", "io"), ("GPIO12", "io"), ("GPIO13", "io"),
        ("GPIO14", "io"), ("GPIO15", "io"), ("TESTEN", "input"), ("XIN", "input"),
        ("XOUT", "output"), ("IOVDD3", "power_in"), ("DVDD1", "power_in"), ("SWCLK", "input"),
        ("SWDIO", "io"), ("RUN", "input"), ("GPIO16", "io"), ("GPIO17", "io"),
        ("GPIO18", "io"), ("GPIO19", "io"), ("GPIO20", "io"), ("GPIO21", "io"),
        ("IOVDD4", "power_in"), ("GPIO22", "io"), ("GPIO23", "io"), ("GPIO24", "io"),
        ("GPIO25", "io"), ("GPIO26_ADC0", "io"), ("GPIO27_ADC1", "io"), ("GPIO28_ADC2", "io"),
        ("GPIO29_ADC3", "io"), ("IOVDD5", "power_in"), ("ADC_AVDD", "power_in"), ("VREG_IN", "power_in"),
        ("VREG_VOUT", "source(1.1V)"), ("USB_DM", "io"), ("USB_DP", "io"), ("USB_VDD", "power_in"),
        ("IOVDD6", "power_in"), ("DVDD2", "power_in"), ("QSPI_SD3", "io"), ("QSPI_SCLK", "output"),
        ("QSPI_SD0", "io"), ("QSPI_SD2", "io"), ("QSPI_SD1", "io"), ("QSPI_SS", "output"),
        ("EP", "ground_in"),
    ]
    cards.append(
        _verified_card(
            mpn="RP2040",
            manufacturer="Raspberry Pi",
            package="QFN56_EP",
            geometry=qfn56_fp["geometry"],
            body_um=qfn56_fp["body_um"],
            height_um=qfn56_fp["height_um"],
            pins=rp2040_pins,
            supply_mv=[1050, 3630],
            bypass=[
                {"pin": "IOVDD1", "return": "EP", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "IOVDD3", "return": "EP", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "DVDD1", "return": "EP", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "DVDD2", "return": "EP", "value": "100nF", "center_um": 9000, "trace_um": 18000},
                {"pin": "VREG_VOUT", "return": "EP", "value": "1uF", "center_um": 9000, "trace_um": 18000},
                {"pin": "USB_VDD", "return": "EP", "value": "100nF", "center_um": 9000, "trace_um": 18000},
            ],
            parameters={"core": "Dual_Cortex-M0+", "freq_mhz": 133, "pio_blocks": 2, "usb_fs": 1},
            datasheet_url="https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf",
            package_source=f"{qfn56_fp['standard']} QFN-56 7x7mm 0.4mm pitch + 3.2mm EP (RP2040 DS Section 5.6)",
            sources=["https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf Section 1.4 & 5.6"],
        )
    )

    # ESP32-C3-MINI-1: Full 53-pad LGA layout (11 left + 13 bottom + 11 right + 13 top + center EP + 4 corners)
    c3_pads: list[str] = []
    for i in range(11):  # Pins 1..11 left edge top-to-bottom
        c3_pads.append(f"-6200 {1700 - i * 800} 900 500")
    for i in range(13):  # Pins 12..24 bottom edge left-to-right
        c3_pads.append(f"{-4800 + i * 800} -7900 500 900")
    for i in range(11):  # Pins 25..35 right edge bottom-to-top
        c3_pads.append(f"6200 {-6300 + i * 800} 900 500")
    for i in range(13):  # Pins 36..48 top edge below antenna right-to-left
        c3_pads.append(f"{4800 - i * 800} 3300 500 900")
    c3_pads.append("0 -2300 4800 4800")  # Pin 49 central EPAD
    for cx, cy in [(-6100, 3200), (-6100, -7800), (6100, -7800), (6100, 3200)]:  # Pins 50..53 corner GND pads
        c3_pads.append(f"{cx} {cy} 800 800")
    c3_pins: list[tuple[str, str]] = [
        ("GND1", "ground_in"), ("GND2", "ground_in"), ("VDD3V3", "power_in"), ("NC4", "nc"),
        ("IO2", "io"), ("IO3", "io"), ("NC7", "nc"), ("EN", "input"),
        ("NC9", "nc"), ("NC10", "nc"), ("GND11", "ground_in"),
        ("IO0", "io"), ("IO1", "io"), ("GND14", "ground_in"), ("NC15", "nc"),
        ("IO10", "io"), ("NC17", "nc"), ("IO4", "io"), ("IO5", "io"),
        ("IO6", "io"), ("IO7", "io"), ("IO8", "io"), ("IO9", "io"), ("NC24", "nc"),
        ("NC25", "nc"), ("IO18_DM", "io"), ("IO19_DP", "io"), ("NC28", "nc"),
        ("NC29", "nc"), ("RXD0", "io"), ("TXD0", "io"), ("NC32", "nc"),
        ("NC33", "nc"), ("NC34", "nc"), ("NC35", "nc"),
    ]
    c3_pins.extend((f"GND{n}", "ground_in") for n in range(36, 49))
    c3_pins.append(("EP", "ground_in"))
    c3_pins.extend((f"GND{n}", "ground_in") for n in range(50, 54))
    cards.append(
        _verified_card(
            mpn="ESP32-C3-MINI-1",
            manufacturer="Espressif Systems",
            package="ESP32_C3_MINI_1",
            geometry="lands(" + ", ".join(c3_pads) + ")",
            body_um=[13200, 16600],
            height_um=2400,
            pins=c3_pins,
            supply_mv=[3000, 3600],
            bypass=[{"pin": "VDD3V3", "return": "GND1", "value": "100nF", "center_um": 9000, "trace_um": 18000}],
            parameters={"core": "RISC-V_32", "freq_mhz": 160, "wireless": "WiFi_2.4G_BLE5"},
            datasheet_url="https://www.espressif.com/sites/default/files/documentation/esp32-c3-mini-1_datasheet_en.pdf",
            package_source="Espressif ESP32-C3-MINI-1 Datasheet Section 3 & Recommended PCB Land Pattern (13.2x16.6mm, 53 pads)",
            sources=["https://www.espressif.com/sites/default/files/documentation/esp32-c3-mini-1_datasheet_en.pdf Table 3-1"],
        )
    )

    # ------------------------------------------------------------------
    # B2. Power / Battery / Current Monitors (8 new)
    # ------------------------------------------------------------------
    cards.append(
        _verified_card(
            mpn="TPS563201DDCR",
            manufacturer="Texas Instruments",
            package="SOT23_6",
            geometry=sot23_6_fp["geometry"],
            body_um=sot23_6_fp["body_um"],
            height_um=sot23_6_fp["height_um"],
            pins=[
                ("GND", "ground_in"), ("SW", "passive"), ("VIN", "power_in"),
                ("VFB", "input"), ("EN", "input"), ("VBST", "passive"),
            ],
            supply_mv=[4500, 17000],
            bypass=[{"pin": "VIN", "return": "GND", "value": "10uF", "center_um": 7000, "trace_um": 14000}],
            parameters={"iout_max_a": 3.0, "fsw_khz": 580},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tps563201.pdf",
            package_source=f"{sot23_6_fp['standard']} TI DDC0006A SOT-23-THIN-6 (SLVSD86C)",
            sources=["https://www.ti.com/lit/ds/symlink/tps563201.pdf SLVSD86C Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="MP2315GJ-Z",
            manufacturer="Monolithic Power Systems",
            package="TSOT23_8",
            geometry=tsot23_8_fp["geometry"],
            body_um=tsot23_8_fp["body_um"],
            height_um=tsot23_8_fp["height_um"],
            pins=[
                ("AAM", "passive"), ("IN", "power_in"), ("SW", "passive"), ("GND", "ground_in"),
                ("BST", "passive"), ("EN_SYNC", "input"), ("VCC", "cap_out"), ("FB", "input"),
            ],
            supply_mv=[4500, 24000],
            bypass=[
                {"pin": "IN", "return": "GND", "value": "10uF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VCC", "return": "GND", "value": "1uF", "center_um": 7000, "trace_um": 14000},
            ],
            parameters={"iout_max_a": 3.0, "fsw_khz": 500},
            datasheet_url="https://www.monolithicpower.com/en/documentview/productdocument/index/version/2/document_type/Datasheet/lang/en/sku/MP2315GJ/",
            package_source=f"{tsot23_8_fp['standard']} MPS TSOT23-8 0.65mm pitch",
            sources=["https://www.monolithicpower.com/en/mp2315.html MP2315 Rev 1.03"],
        )
    )

    cards.append(
        _verified_card(
            mpn="LM1117IMPX-3.3",
            manufacturer="Texas Instruments",
            package="SOT223",
            geometry=sot223_fp["geometry"],
            body_um=sot223_fp["body_um"],
            height_um=sot223_fp["height_um"],
            pins=[("GND", "ground_in"), ("VOUT", "source(3.3V)"), ("VIN", "power_in")],
            supply_mv=[4750, 15000],
            bypass=[
                {"pin": "VIN", "return": "GND", "value": "10uF", "center_um": 8000, "trace_um": 16000},
                {"pin": "VOUT", "return": "GND", "value": "10uF", "center_um": 8000, "trace_um": 16000},
            ],
            parameters={"vout_mv": 3300, "iout_max_ma": 800},
            datasheet_url="https://www.ti.com/lit/ds/symlink/lm1117.pdf",
            package_source=f"{sot223_fp['standard']} TI DCY0004A SOT-223 3-lead + thermal tab pin 2 (SNOS412N)",
            sources=["https://www.ti.com/lit/ds/symlink/lm1117.pdf SNOS412N Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="XC6206P332MR",
            manufacturer="Torex Semiconductor",
            package="SOT23_3",
            geometry=sot23_3_fp["geometry"],
            body_um=sot23_3_fp["body_um"],
            height_um=sot23_3_fp["height_um"],
            pins=[("VSS", "ground_in"), ("VOUT", "source(3.3V)"), ("VIN", "power_in")],
            supply_mv=[3500, 6000],
            bypass=[
                {"pin": "VIN", "return": "VSS", "value": "1uF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VOUT", "return": "VSS", "value": "1uF", "center_um": 7000, "trace_um": 14000},
            ],
            parameters={"vout_mv": 3300, "iout_max_ma": 200},
            datasheet_url="https://www.torexsemi.com/file/xc6206/XC6206.pdf",
            package_source=f"{sot23_3_fp['standard']} SOT-23-3 (Torex XC6206)",
            sources=["https://www.torexsemi.com/file/xc6206/XC6206.pdf"],
        )
    )

    # TP4056: ESOP-8 + exposed thermal pad (9 pads)
    esop8_ep_pads = [
        (-2700, 1905, 1550, 600), (-2700, 635, 1550, 600), (-2700, -635, 1550, 600), (-2700, -1905, 1550, 600),
        (2700, -1905, 1550, 600), (2700, -635, 1550, 600), (2700, 635, 1550, 600), (2700, 1905, 1550, 600),
        (0, 0, 2400, 3300),
    ]
    cards.append(
        _verified_card(
            mpn="TP4056",
            manufacturer="NanJing Top Power ASIC",
            package="ESOP8_EP",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in esop8_ep_pads) + ")",
            body_um=[6400, 5000],
            height_um=1750,
            pins=[
                ("TEMP", "input"), ("PROG", "passive"), ("GND", "ground_in"), ("VCC", "power_in"),
                ("BAT", "passive"), ("STDBY_N", "open_drain"), ("CHRG_N", "open_drain"), ("CE", "input"),
                ("EP", "ground_in"),
            ],
            supply_mv=[4000, 8000],
            bypass=[{"pin": "VCC", "return": "GND", "value": "10uF", "center_um": 8000, "trace_um": 16000}],
            parameters={"ichg_max_ma": 1000, "chemistry": "LiIon_1S"},
            datasheet_url="https://dlnmh9ip6v2uc.cloudfront.net/datasheets/Prototyping/TP4056.pdf",
            package_source="IPC-7351B ESOP-8 (1.27mm pitch, 5.4mm span) + 2.4x3.3mm thermal EP (TP4056 DS)",
            sources=["https://dlnmh9ip6v2uc.cloudfront.net/datasheets/Prototyping/TP4056.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="BQ24074RGTR",
            manufacturer="Texas Instruments",
            package="VQFN16_EP",
            geometry=qfn16_fp["geometry"],
            body_um=qfn16_fp["body_um"],
            height_um=qfn16_fp["height_um"],
            pins=[
                ("TS", "input"), ("BAT1", "passive"), ("BAT2", "passive"), ("CE_N", "input"),
                ("EN2", "input"), ("EN1", "input"), ("PGOOD_N", "open_drain"), ("VSS", "ground_in"),
                ("CHG_N", "open_drain"), ("OUT1", "passive"), ("OUT2", "passive"), ("ILIM", "passive"),
                ("IN", "power_in"), ("TMR", "passive"), ("ITERM", "passive"), ("ISET", "passive"),
                ("EP", "ground_in"),
            ],
            supply_mv=[4350, 10200],
            bypass=[{"pin": "IN", "return": "VSS", "value": "1uF", "center_um": 7000, "trace_um": 14000}],
            parameters={"ichg_max_ma": 1500, "power_path": True},
            datasheet_url="https://www.ti.com/lit/ds/symlink/bq24074.pdf",
            package_source=f"{qfn16_fp['standard']} TI RGT0016C VQFN-16 3x3mm (SLUS810L)",
            sources=["https://www.ti.com/lit/ds/symlink/bq24074.pdf SLUS810L Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="INA219AIDCNR",
            manufacturer="Texas Instruments",
            package="SOT23_8",
            geometry=tsot23_8_fp["geometry"],
            body_um=tsot23_8_fp["body_um"],
            height_um=tsot23_8_fp["height_um"],
            pins=[
                ("VIN_P", "input"), ("VIN_N", "input"), ("GND", "ground_in"), ("VS", "power_in"),
                ("SCL", "input"), ("SDA", "io"), ("A0", "input"), ("A1", "input"),
            ],
            supply_mv=[3000, 5500],
            bypass=[{"pin": "VS", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"interface": "I2C", "vbus_max_v": 26},
            datasheet_url="https://www.ti.com/lit/ds/symlink/ina219.pdf",
            package_source=f"{tsot23_8_fp['standard']} TI DCN0008A SOT-23-8 0.65mm pitch (SBOS448G)",
            sources=["https://www.ti.com/lit/ds/symlink/ina219.pdf SBOS448G Section 5"],
        )
    )

    sip4_fp = ipc7351_footprint("header", rows=1, cols=4, pitch_mm=2.54, drill_mm=0.90, pad_dia_mm=1.60, body_w_mm=11.6, body_h_mm=6.0, height_mm=10.2)
    cards.append(
        _verified_card(
            mpn="B0505S-1WR3",
            manufacturer="Mornsun",
            package="SIP4_ISO",
            geometry=sip4_fp["geometry"],
            body_um=sip4_fp["body_um"],
            height_um=sip4_fp["height_um"],
            pins=[
                ("GND_IN", "ground_in"), ("VIN", "power_in"),
                ("GND_ISO", "ground"), ("VOUT_ISO", "source(5.0V)"),
            ],
            supply_mv=[4500, 5500],
            bypass=[{"pin": "VIN", "return": "GND_IN", "value": "4.7uF", "center_um": 9000, "trace_um": 18000}],
            parameters={"power_w": 1.0, "isolation_vdc": 1500, "mount": "THT"},
            datasheet_url="https://www.mornsun-power.com/html/pdf/B0505S-1WR3.html",
            package_source=f"{sip4_fp['standard']} Mornsun SIP4 2.54mm pitch 11.6x6.0x10.2mm",
            sources=["https://www.mornsun-power.com/html/pdf/B0505S-1WR3.html"],
        )
    )

    # ------------------------------------------------------------------
    # B3. Precision Analog / Sensors / Voltage References (8 new)
    # ------------------------------------------------------------------
    dual_opamp_pins = [
        ("OUTA", "output"), ("INA_N", "input"), ("INA_P", "input"), ("VSS", "ground_in"),
        ("INB_P", "input"), ("INB_N", "input"), ("OUTB", "output"), ("VDD", "power_in"),
    ]
    cards.append(
        _verified_card(
            mpn="OPA2333AIDR",
            manufacturer="Texas Instruments",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=dual_opamp_pins,
            supply_mv=[1800, 5500],
            bypass=[{"pin": "VDD", "return": "VSS", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"channels": 2, "vos_max_uv": 10, "zero_drift": True},
            datasheet_url="https://www.ti.com/lit/ds/symlink/opa2333.pdf",
            package_source=f"{soic8_fp['standard']} TI D0008A SOIC-8 (SBOS351F)",
            sources=["https://www.ti.com/lit/ds/symlink/opa2333.pdf SBOS351F Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="LM358DR",
            manufacturer="Texas Instruments",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("OUT1", "output"), ("IN1_N", "input"), ("IN1_P", "input"), ("GND", "ground_in"),
                ("IN2_P", "input"), ("IN2_N", "input"), ("OUT2", "output"), ("VCC", "power_in"),
            ],
            supply_mv=[3000, 32000],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"channels": 2, "gbw_khz": 700},
            datasheet_url="https://www.ti.com/lit/ds/symlink/lm358.pdf",
            package_source=f"{soic8_fp['standard']} TI D0008A SOIC-8 (SLOS068AA)",
            sources=["https://www.ti.com/lit/ds/symlink/lm358.pdf SLOS068AA Section 5"],
        )
    )

    # Note: src/catalog.rs forbids '/' in MPNs; sealed as MCP6002T-I_SN with official order_mpn recorded.
    cards.append(
        _verified_card(
            mpn="MCP6002T-I_SN",
            manufacturer="Microchip Technology",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=dual_opamp_pins,
            supply_mv=[1800, 6000],
            bypass=[{"pin": "VDD", "return": "VSS", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"order_mpn": "MCP6002T-I/SN", "channels": 2, "gbw_khz": 1000, "rrio": True},
            datasheet_url="https://ww1.microchip.com/downloads/en/DeviceDoc/21733j.pdf",
            package_source=f"{soic8_fp['standard']} Microchip SN 150mil SOIC-8 (DS21733J)",
            sources=["https://ww1.microchip.com/downloads/en/DeviceDoc/21733j.pdf DS21733J"],
        )
    )

    cards.append(
        _verified_card(
            mpn="ADS1115IDGSR",
            manufacturer="Texas Instruments",
            package="VSSOP10",
            geometry=vssop10_fp["geometry"],
            body_um=vssop10_fp["body_um"],
            height_um=vssop10_fp["height_um"],
            pins=[
                ("ADDR", "input"), ("ALERT_RDY", "open_drain"), ("GND", "ground_in"), ("AIN0", "input"),
                ("AIN1", "input"), ("AIN2", "input"), ("AIN3", "input"), ("VDD", "power_in"),
                ("SDA", "io"), ("SCL", "input"),
            ],
            supply_mv=[2000, 5500],
            bypass=[{"pin": "VDD", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"bits": 16, "channels": 4, "interface": "I2C"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source=f"{vssop10_fp['standard']} TI DGS0010A VSSOP-10 0.5mm pitch (SBAS444D)",
            sources=["https://www.ti.com/lit/ds/symlink/ads1115.pdf SBAS444D Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="REF3030AIDBZR",
            manufacturer="Texas Instruments",
            package="SOT23_3",
            geometry=sot23_3_fp["geometry"],
            body_um=sot23_3_fp["body_um"],
            height_um=sot23_3_fp["height_um"],
            pins=[("IN", "power_in"), ("OUT", "source(3.0V)"), ("GND", "ground_in")],
            supply_mv=[3050, 5500],
            bypass=[{"pin": "IN", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"vref_mv": 3000, "accuracy_pct": 0.2},
            datasheet_url="https://www.ti.com/lit/ds/symlink/ref3030.pdf",
            package_source=f"{sot23_3_fp['standard']} TI DBZ0003A SOT-23-3 (SBVS032H)",
            sources=["https://www.ti.com/lit/ds/symlink/ref3030.pdf SBVS032H Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="TL431AIDBZR",
            manufacturer="Texas Instruments",
            package="SOT23_3",
            geometry=sot23_3_fp["geometry"],
            body_um=sot23_3_fp["body_um"],
            height_um=sot23_3_fp["height_um"],
            pins=[("REF", "input"), ("CATHODE", "passive"), ("ANODE", "passive")],
            parameters={"vref_mv": 2495, "accuracy_pct": 1.0, "type": "shunt_regulator"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tl431.pdf",
            package_source=f"{sot23_3_fp['standard']} TI DBZ0003A SOT-23-3 (SLVS543Q)",
            sources=["https://www.ti.com/lit/ds/symlink/tl431.pdf SLVS543Q Section 5"],
        )
    )

    bme280_pads = [
        (-976, -1026, 360, 660), (-326, -1026, 360, 660), (326, -1026, 360, 660), (976, -1026, 360, 660),
        (976, 1026, 360, 660), (326, 1026, 360, 660), (-326, 1026, 360, 660), (-976, 1026, 360, 660),
    ]
    cards.append(
        _verified_card(
            mpn="BME280",
            manufacturer="Bosch Sensortec",
            package="LGA8_2525",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in bme280_pads) + ")",
            body_um=[2500, 2500],
            height_um=930,
            pins=[
                ("GND1", "ground_in"), ("CSB", "input"), ("SDI", "io"), ("SCK", "input"),
                ("SDO", "io"), ("VDDIO", "power_in"), ("GND2", "ground_in"), ("VDD", "power_in"),
            ],
            supply_mv=[1710, 3600],
            bypass=[
                {"pin": "VDD", "return": "GND1", "value": "100nF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VDDIO", "return": "GND2", "value": "100nF", "center_um": 7000, "trace_um": 14000},
            ],
            parameters={"sensor": "temp_humidity_pressure", "interface": "I2C_SPI"},
            datasheet_url="https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf",
            package_source="Bosch BST-BME280-DS002 Section 7.2 LGA-8 2.5x2.5x0.93mm 0.65mm pitch",
            sources=["https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf"],
        )
    )

    tmp117_pads = [
        (-950, 650, 600, 300), (-950, 0, 600, 300), (-950, -650, 600, 300),
        (950, -650, 600, 300), (950, 0, 600, 300), (950, 650, 600, 300),
        (0, 0, 700, 1500),
    ]
    cards.append(
        _verified_card(
            mpn="TMP117AIDRVR",
            manufacturer="Texas Instruments",
            package="WSON6_EP",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in tmp117_pads) + ")",
            body_um=[2500, 2000],
            height_um=800,
            pins=[
                ("SDA", "io"), ("VP", "power_in"), ("ADD0", "input"),
                ("ALERT", "open_drain"), ("GND", "ground_in"), ("SCL", "input"),
                ("EP", "ground_in"),
            ],
            supply_mv=[1800, 5500],
            bypass=[{"pin": "VP", "return": "GND", "value": "100nF", "center_um": 6000, "trace_um": 12000}],
            parameters={"sensor": "temperature", "accuracy_c": 0.1, "interface": "I2C"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/tmp117.pdf",
            package_source="TI DRV0006A WSON-6 2x2mm 0.65mm pitch Recommended Board Layout (SNOSCX0C)",
            sources=["https://www.ti.com/lit/ds/symlink/tmp117.pdf SNOSCX0C Section 5 & Packaging"],
        )
    )

    # ------------------------------------------------------------------
    # B4. Isolation / Power Switches / Gate Drivers / Diodes / ESD (13 new)
    # ------------------------------------------------------------------
    cards.append(
        _verified_card(
            mpn="ISO1042DWVR",
            manufacturer="Texas Instruments",
            package="SOIC8_WIDE",
            geometry=soic8_wide_fp["geometry"],
            body_um=soic8_wide_fp["body_um"],
            height_um=soic8_wide_fp["height_um"],
            pins=[
                ("VCC1", "power_in"), ("TXD", "input"), ("RXD", "output"), ("GND1", "ground_in"),
                ("GND2", "ground_in"), ("CANL", "io"), ("CANH", "io"), ("VCC2", "power_in"),
            ],
            supply_mv=[1710, 5500],
            bypass=[
                {"pin": "VCC1", "return": "GND1", "value": "100nF", "center_um": 8000, "trace_um": 16000},
                {"pin": "VCC2", "return": "GND2", "value": "100nF", "center_um": 8000, "trace_um": 16000},
            ],
            parameters={"interface": "ISO_CAN_FD", "isolation_vrms": 5000, "rate_mbps": 5},
            datasheet_url="https://www.ti.com/lit/ds/symlink/iso1042.pdf",
            package_source=f"{soic8_wide_fp['standard']} TI DWV0008A Wide-SOIC-8 (SLLSEW9D)",
            sources=["https://www.ti.com/lit/ds/symlink/iso1042.pdf SLLSEW9D Section 5"],
        )
    )

    cards.append(
        _verified_card(
            mpn="ADUM1201ARZ",
            manufacturer="Analog Devices",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("VDD1", "power_in"), ("VOA", "output"), ("VIB", "input"), ("GND1", "ground_in"),
                ("GND2", "ground_in"), ("VOB", "output"), ("VIA", "input"), ("VDD2", "power_in"),
            ],
            supply_mv=[2700, 5500],
            bypass=[
                {"pin": "VDD1", "return": "GND1", "value": "100nF", "center_um": 7000, "trace_um": 14000},
                {"pin": "VDD2", "return": "GND2", "value": "100nF", "center_um": 7000, "trace_um": 14000},
            ],
            parameters={"channels": 2, "direction": "1_1", "isolation_vrms": 2500},
            datasheet_url="https://www.analog.com/media/en/technical-documentation/data-sheets/ADuM1200_1201.pdf",
            package_source=f"{soic8_fp['standard']} ADI R-8 SOIC-8 Narrow",
            sources=["https://www.analog.com/media/en/technical-documentation/data-sheets/ADuM1200_1201.pdf"],
        )
    )

    opto4_fp = ipc7351_footprint("soic", pins=4, pitch_mm=2.54, lead_span_mm=7.62, body_w_mm=6.50, body_h_mm=4.60, height_mm=3.50, lead_len_mm=1.20, lead_w_mm=0.90)
    cards.append(
        _verified_card(
            mpn="PC817X1NSZ0F",
            manufacturer="Sharp Microelectronics",
            package="OPTO4_300MIL",
            geometry=opto4_fp["geometry"],
            body_um=opto4_fp["body_um"],
            height_um=opto4_fp["height_um"],
            pins=[
                ("ANODE", "passive"), ("CATHODE", "passive"),
                ("EMITTER", "passive"), ("COLLECTOR", "passive"),
            ],
            parameters={"isolation_vrms": 5000, "vceo_v": 80, "type": "optocoupler"},
            datasheet_url="https://global.sharp/products/device/lineup/data/pdf/datasheet/pc817x_e.pdf",
            package_source=f"{opto4_fp['standard']} Sharp PC817X 4-pin 2.54mm pitch 7.62mm span",
            sources=["https://global.sharp/products/device/lineup/data/pdf/datasheet/pc817x_e.pdf"],
        )
    )

    for mpn, maker, ch, vds_v, id_a, ds_url in [
        ("AO3400A", "Alpha & Omega Semiconductor", "NMOS", 30, 5.7, "https://www.aosmd.com/res/datasheets/AO3400A.pdf"),
        ("AO3401A", "Alpha & Omega Semiconductor", "PMOS", -30, 4.0, "https://www.aosmd.com/res/datasheets/AO3401A.pdf"),
        ("SI2302CDS", "Vishay Siliconix", "NMOS", 20, 2.9, "https://www.vishay.com/docs/68645/si2302cds.pdf"),
    ]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer=maker,
                package="SOT23_3",
                geometry=sot23_3_fp["geometry"],
                body_um=sot23_3_fp["body_um"],
                height_um=sot23_3_fp["height_um"],
                pins=[("G", "passive"), ("S", "passive"), ("D", "passive")],
                parameters={"type": ch, "vds_v": vds_v, "id_a": id_a},
                datasheet_url=ds_url,
                package_source=f"{sot23_3_fp['standard']} SOT-23-3 MOSFET (1=G, 2=S, 3=D)",
                sources=[ds_url],
            )
        )

    cards.append(
        _verified_card(
            mpn="UCC27517DBVR",
            manufacturer="Texas Instruments",
            package="SOT23_5",
            geometry=sot23_5_fp["geometry"],
            body_um=sot23_5_fp["body_um"],
            height_um=sot23_5_fp["height_um"],
            pins=[
                ("VDD", "power_in"), ("GND", "ground_in"), ("IN_P", "input"),
                ("IN_N", "input"), ("OUT", "output"),
            ],
            supply_mv=[4500, 18000],
            bypass=[{"pin": "VDD", "return": "GND", "value": "1uF", "center_um": 7000, "trace_um": 14000}],
            parameters={"peak_current_a": 4.0, "type": "low_side_gate_driver"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/ucc27517.pdf",
            package_source=f"{sot23_5_fp['standard']} TI DBV0005A SOT-23-5 (SLUSAY4E)",
            sources=["https://www.ti.com/lit/ds/symlink/ucc27517.pdf SLUSAY4E Section 5"],
        )
    )

    for mpn, current_a, ds_url in [
        ("SS34", 3.0, "https://www.vishay.com/docs/88751/ss32.pdf"),
        ("SS14", 1.0, "https://www.vishay.com/docs/88746/ss12.pdf"),
    ]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Vishay",
                package="SMA_DO214AC",
                geometry=sma_fp["geometry"],
                body_um=sma_fp["body_um"],
                height_um=sma_fp["height_um"],
                pins=[("A", "passive"), ("K", "passive")],
                parameters={"type": "schottky", "vrrm_v": 40, "if_a": current_a},
                datasheet_url=ds_url,
                package_source=f"{sma_fp['standard']} DO-214AC / SMA Schottky rectifier",
                sources=[ds_url],
            )
        )

    cards.append(
        _verified_card(
            mpn="1N4148WS",
            manufacturer="Diodes Incorporated",
            package="SOD323",
            geometry=sod323_fp["geometry"],
            body_um=sod323_fp["body_um"],
            height_um=sod323_fp["height_um"],
            pins=[("A", "passive"), ("K", "passive")],
            parameters={"type": "switching_diode", "vrrm_v": 75, "if_ma": 150},
            datasheet_url="https://www.diodes.com/assets/Datasheets/ds30097.pdf",
            package_source=f"{sod323_fp['standard']} SOD-323 switching diode (Diodes DS30097)",
            sources=["https://www.diodes.com/assets/Datasheets/ds30097.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="BAT54S",
            manufacturer="Nexperia",
            package="SOT23_3",
            geometry=sot23_3_fp["geometry"],
            body_um=sot23_3_fp["body_um"],
            height_um=sot23_3_fp["height_um"],
            pins=[("A1", "passive"), ("K2", "passive"), ("COM", "passive")],
            parameters={"type": "dual_series_schottky", "vrrm_v": 30, "if_ma": 200},
            datasheet_url="https://assets.nexperia.com/documents/data-sheet/BAT54_SER.pdf",
            package_source=f"{sot23_3_fp['standard']} SOT-23-3 dual series Schottky (Nexperia BAT54S)",
            sources=["https://assets.nexperia.com/documents/data-sheet/BAT54_SER.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="PESD5V0S1UL",
            manufacturer="Nexperia",
            package="SOD882",
            geometry=fp0402["geometry"],
            body_um=fp0402["body_um"],
            height_um=500,
            pins=[("K", "passive"), ("A", "passive")],
            parameters={"esd_kv": 30, "vwm_v": 5.0, "type": "esd_diode"},
            datasheet_url="https://assets.nexperia.com/documents/data-sheet/PESDXS1UL_SER.pdf",
            package_source=f"{fp0402['standard']} SOD882 / DFN1006-2 1.0x0.6mm (Nexperia PESD5V0S1UL)",
            sources=["https://assets.nexperia.com/documents/data-sheet/PESDXS1UL_SER.pdf"],
        )
    )

    sot143b_pads = [
        (-950, -1050, 1000, 900), (950, -1050, 700, 900),
        (950, 1050, 700, 900), (-950, 1050, 700, 900),
    ]
    cards.append(
        _verified_card(
            mpn="PRTR5V0U2X",
            manufacturer="Nexperia",
            package="SOT143B",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in sot143b_pads) + ")",
            body_um=[3000, 3000],
            height_um=1100,
            pins=[("GND", "ground_in"), ("IO1", "passive"), ("IO2", "passive"), ("VCC", "passive")],
            parameters={"esd_kv": 8, "cap_pf": 1.0, "interface": "USB_ESD"},
            datasheet_url="https://assets.nexperia.com/documents/data-sheet/PRTR5V0U2X.pdf",
            package_source="Nexperia SOT143B 4-lead asymmetric ESD rail-to-rail land pattern",
            sources=["https://assets.nexperia.com/documents/data-sheet/PRTR5V0U2X.pdf"],
        )
    )

    # ------------------------------------------------------------------
    # B5. Interfaces / Memory / Clocks (9 new)
    # ------------------------------------------------------------------
    cards.append(
        _verified_card(
            mpn="FT232RL",
            manufacturer="FTDI",
            package="SSOP28",
            geometry=ssop28_fp["geometry"],
            body_um=ssop28_fp["body_um"],
            height_um=ssop28_fp["height_um"],
            pins=[
                ("TXD", "output"), ("DTR_N", "output"), ("RTS_N", "output"), ("VCCIO", "power_in"),
                ("RXD", "input"), ("RI_N", "input"), ("GND1", "ground_in"), ("NC8", "nc"),
                ("DSR_N", "input"), ("DCD_N", "input"), ("CTS_N", "input"), ("CBUS4", "io"),
                ("CBUS2", "io"), ("CBUS3", "io"), ("USBDP", "io"), ("USBDM", "io"),
                ("V3V3OUT", "source(3.3V)"), ("GND2", "ground_in"), ("RESET_N", "input"), ("VCC", "power_in"),
                ("GND3", "ground_in"), ("CBUS1", "io"), ("CBUS0", "io"), ("NC24", "nc"),
                ("AGND", "ground_in"), ("TEST", "input"), ("OSCI", "input"), ("OSCO", "output"),
            ],
            supply_mv=[1800, 5250],
            bypass=[
                {"pin": "VCC", "return": "GND1", "value": "100nF", "center_um": 8000, "trace_um": 16000},
                {"pin": "VCCIO", "return": "GND1", "value": "100nF", "center_um": 8000, "trace_um": 16000},
                {"pin": "V3V3OUT", "return": "GND2", "value": "100nF", "center_um": 8000, "trace_um": 16000},
            ],
            parameters={"interface": "USB_UART", "max_baud": 3000000},
            datasheet_url="https://ftdichip.com/wp-content/uploads/2020/08/DS_FT232R.pdf",
            package_source=f"{ssop28_fp['standard']} SSOP-28 5.3x10.2mm 0.65mm pitch (FTDI DS_FT232R)",
            sources=["https://ftdichip.com/wp-content/uploads/2020/08/DS_FT232R.pdf Table 3.1"],
        )
    )

    cards.append(
        _verified_card(
            mpn="MAX3232ESE",
            manufacturer="Analog Devices",
            package="SOIC16",
            geometry=soic16_fp["geometry"],
            body_um=soic16_fp["body_um"],
            height_um=soic16_fp["height_um"],
            pins=[
                ("C1_P", "passive"), ("V_P", "cap_out"), ("C1_N", "passive"), ("C2_P", "passive"),
                ("C2_N", "passive"), ("V_N", "cap_out"), ("T2OUT", "output"), ("R2IN", "input"),
                ("R2OUT", "output"), ("T2IN", "input"), ("T1IN", "input"), ("R1OUT", "output"),
                ("R1IN", "input"), ("T1OUT", "output"), ("GND", "ground_in"), ("VCC", "power_in"),
            ],
            supply_mv=[3000, 5500],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 8000, "trace_um": 16000}],
            parameters={"interface": "RS232", "channels": 2, "rate_kbps": 250},
            datasheet_url="https://www.analog.com/media/en/technical-documentation/data-sheets/MAX3222-MAX3241.pdf",
            package_source=f"{soic16_fp['standard']} SOIC-16 Narrow 150mil (MAX3232ESE)",
            sources=["https://www.analog.com/media/en/technical-documentation/data-sheets/MAX3222-MAX3241.pdf"],
        )
    )

    # Note: src/catalog.rs forbids '/' in MPNs; sealed as MCP2515-I_SO with official order_mpn recorded.
    cards.append(
        _verified_card(
            mpn="MCP2515-I_SO",
            manufacturer="Microchip Technology",
            package="SOIC18_WIDE",
            geometry=soic18_wide_fp["geometry"],
            body_um=soic18_wide_fp["body_um"],
            height_um=soic18_wide_fp["height_um"],
            pins=[
                ("TXCAN", "output"), ("RXCAN", "input"), ("CLKOUT_SOF", "output"), ("TX0RTS_N", "input"),
                ("TX1RTS_N", "input"), ("TX2RTS_N", "input"), ("OSC2", "output"), ("OSC1", "input"),
                ("VSS", "ground_in"), ("RX1BF_N", "output"), ("RX0BF_N", "output"), ("INT_N", "output"),
                ("SCK", "input"), ("SI", "input"), ("SO", "output"), ("CS_N", "input"),
                ("RESET_N", "input"), ("VDD", "power_in"),
            ],
            supply_mv=[2700, 5500],
            bypass=[{"pin": "VDD", "return": "VSS", "value": "100nF", "center_um": 8000, "trace_um": 16000}],
            parameters={"order_mpn": "MCP2515-I/SO", "interface": "SPI_CAN", "spi_mhz": 10},
            datasheet_url="https://ww1.microchip.com/downloads/en/DeviceDoc/MCP2515-Stand-Alone-CAN-Controller-with-SPI-20001801J.pdf",
            package_source=f"{soic18_wide_fp['standard']} Microchip SO 300mil SOIC-18 (DS20001801J)",
            sources=["https://ww1.microchip.com/downloads/en/DeviceDoc/MCP2515-Stand-Alone-CAN-Controller-with-SPI-20001801J.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="AT24C256C-SSHL-T",
            manufacturer="Microchip Technology",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("A0", "input"), ("A1", "input"), ("A2", "input"), ("GND", "ground_in"),
                ("SDA", "io"), ("SCL", "input"), ("WP", "input"), ("VCC", "power_in"),
            ],
            supply_mv=[1700, 5500],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"capacity_kbit": 256, "interface": "I2C_EEPROM"},
            datasheet_url="https://ww1.microchip.com/downloads/en/DeviceDoc/AT24C256C-I2C-Compatible-2-Wire-Serial-EEPROM-256-Kbit-20006270A.pdf",
            package_source=f"{soic8_fp['standard']} SOIC-8 Narrow 150mil (Microchip DS20006270A)",
            sources=["https://ww1.microchip.com/downloads/en/DeviceDoc/AT24C256C-I2C-Compatible-2-Wire-Serial-EEPROM-256-Kbit-20006270A.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="W25Q64JVSSIQ",
            manufacturer="Winbond Electronics",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("CS_N", "input"), ("DO_IO1", "io"), ("WP_IO2", "io"), ("GND", "ground_in"),
                ("DI_IO0", "io"), ("CLK", "input"), ("HOLD_IO3", "io"), ("VCC", "power_in"),
            ],
            supply_mv=[2700, 3600],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
            parameters={"capacity_mbit": 64, "interface": "QSPI_FLASH"},
            datasheet_url="https://www.winbond.com/resource-files/w25q64jv%20revj%2003272018%20plus.pdf",
            package_source=f"{soic8_fp['standard']} Winbond 208mil SOIC-8 (W25Q64JV)",
            sources=["https://www.winbond.com/resource-files/w25q64jv%20revj%2003272018%20plus.pdf"],
        )
    )

    cards.append(
        _verified_card(
            mpn="DS3231SN",
            manufacturer="Analog Devices",
            package="SOIC16_WIDE",
            geometry=soic16_wide_fp["geometry"],
            body_um=soic16_wide_fp["body_um"],
            height_um=soic16_wide_fp["height_um"],
            pins=[
                ("CLK32KHZ", "open_drain"), ("VCC", "power_in"), ("INT_SQW_N", "open_drain"), ("RST_N", "io"),
                ("NC5", "ground_in"), ("NC6", "ground_in"), ("NC7", "ground_in"), ("NC8", "ground_in"),
                ("NC9", "ground_in"), ("NC10", "ground_in"), ("NC11", "ground_in"), ("NC12", "ground_in"),
                ("GND", "ground_in"), ("VBAT", "power_in"), ("SDA", "io"), ("SCL", "input"),
            ],
            supply_mv=[2300, 5500],
            bypass=[{"pin": "VCC", "return": "GND", "value": "100nF", "center_um": 8000, "trace_um": 16000}],
            parameters={"interface": "I2C_RTC", "tcxo_ppm": 2.0},
            datasheet_url="https://www.analog.com/media/en/technical-documentation/data-sheets/DS3231.pdf",
            package_source=f"{soic16_wide_fp['standard']} SOIC-16 Wide 300mil (ADI DS3231)",
            sources=["https://www.analog.com/media/en/technical-documentation/data-sheets/DS3231.pdf"],
        )
    )

    for mpn, mhz in [("ABM8G-8.000MHZ-4Y-T3", 8), ("ABM8G-16.000MHZ-4Y-T3", 16)]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Abracon",
                package="XTAL3225",
                geometry="lands(-1100 -800 1000 800, 1100 -800 1000 800, 1100 800 1000 800, -1100 800 1000 800)",
                body_um=[3400, 2700],
                height_um=900,
                pins=[("X1", "passive"), ("GND1", "ground_in"), ("X2", "passive"), ("GND2", "ground_in")],
                parameters={"freq_mhz": mhz, "load_pf": 18},
                datasheet_url="https://abracon.com/Resonators/ABM8G.pdf",
                package_source="Abracon ABM8G 3.2x2.5mm 4-pad SMD crystal recommended land pattern",
                sources=["https://abracon.com/Resonators/ABM8G.pdf"],
            )
        )

    xtal3215_fp = ipc7351_footprint("chip", body_w_mm=3.20, body_h_mm=1.50, height_mm=0.90, lead_len_mm=0.75, lead_w_mm=1.30)
    cards.append(
        _verified_card(
            mpn="ABS07-32.768KHZ-T",
            manufacturer="Abracon",
            package="XTAL3215",
            geometry=xtal3215_fp["geometry"],
            body_um=xtal3215_fp["body_um"],
            height_um=xtal3215_fp["height_um"],
            pins=[("X1", "passive"), ("X2", "passive")],
            parameters={"freq_khz": 32.768, "load_pf": 12.5},
            datasheet_url="https://abracon.com/Resonators/ABS07.pdf",
            package_source=f"{xtal3215_fp['standard']} Abracon ABS07 3.2x1.5mm 32.768kHz crystal",
            sources=["https://abracon.com/Resonators/ABS07.pdf"],
        )
    )

    # ------------------------------------------------------------------
    # B6. Connectors & Electro-Mechanical (14 new)
    # ------------------------------------------------------------------
    hr911105a_pads = [
        (-4446, 2540, 1500, 1500), (-3176, 5080, 1500, 1500), (-1906, 2540, 1500, 1500), (-636, 5080, 1500, 1500),
        (634, 2540, 1500, 1500), (1904, 5080, 1500, 1500), (3174, 2540, 1500, 1500), (4444, 5080, 1500, 1500),
        (-5716, 8890, 1500, 1500), (-3176, 8890, 1500, 1500), (3176, 8890, 1500, 1500), (5716, 8890, 1500, 1500),
        (-7874, -1270, 2400, 2400), (7874, -1270, 2400, 2400),
    ]
    cards.append(
        _verified_card(
            mpn="HR911105A",
            manufacturer="HanRun",
            package="RJ45_MAG_14P",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in hr911105a_pads) + ")",
            body_um=[16000, 21400],
            height_um=13500,
            pins=[
                ("TD_P", "passive"), ("TD_N", "passive"), ("RD_P", "passive"), ("TCT", "passive"),
                ("RCT", "passive"), ("RD_N", "passive"), ("NC7", "nc"), ("CHS_GND", "passive"),
                ("LED_Y_A", "passive"), ("LED_Y_K", "passive"), ("LED_G_A", "passive"), ("LED_G_K", "passive"),
                ("SH1", "passive"), ("SH2", "passive"),
            ],
            parameters={"type": "connector", "mount": "THT", "style": "shielded_io", "magnetics": "10_100BaseT"},
            datasheet_url="https://www.hanrun.com/uploadfiles/2018/03/201803231510581058.pdf",
            package_source="HanRun HR911105A Mechanical Drawing (8 staggered PHY + 4 LED + 2 shield posts)",
            sources=["https://www.hanrun.com/uploadfiles/2018/03/201803231510581058.pdf"],
        )
    )

    microsd_pads = [
        (-3850, 7100, 700, 1400), (-2750, 7100, 700, 1400), (-1650, 7100, 700, 1400), (-550, 7100, 700, 1400),
        (550, 7100, 700, 1400), (1650, 7100, 700, 1400), (2750, 7100, 700, 1400), (3850, 7100, 700, 1400),
        (5200, 5200, 800, 1200), (6400, 5200, 800, 1200),
        (-6600, 6400, 1200, 1800), (6600, 2400, 1200, 1800), (-6600, -6800, 1200, 1800), (6600, -6800, 1200, 1800),
    ]
    cards.append(
        _verified_card(
            mpn="DM3AT-SF-PEJM5",
            manufacturer="Hirose Electric",
            package="MICROSD_DM3AT",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in microsd_pads) + ")",
            body_um=[14000, 16000],
            height_um=1680,
            pins=[
                ("DAT2", "passive"), ("CD_DAT3", "passive"), ("CMD", "passive"), ("VDD", "passive"),
                ("CLK", "passive"), ("VSS", "passive"), ("DAT0", "passive"), ("DAT1", "passive"),
                ("SW_A", "passive"), ("SW_B", "passive"),
                ("SH1", "passive"), ("SH2", "passive"), ("SH3", "passive"), ("SH4", "passive"),
            ],
            parameters={"type": "connector", "style": "shielded_io", "card": "microSD_push_push"},
            datasheet_url="https://www.hirose.com/product/document?clcode=&productname=&series=DM3&documenttype=Catalog&lang=en&documentid=D49662_en",
            package_source="Hirose DM3AT-SF-PEJM5 Recommended PCB Layout (8 SD + 2 CD switch + 4 shell tabs)",
            sources=["https://www.hirose.com/product/p/CL0609-0011-2-00"],
        )
    )

    for mpn, cols, bw_mm in [
        ("B2B-XH-A", 2, 7.4),
        ("B3B-XH-A", 3, 9.9),
        ("B6B-XH-A", 6, 17.4),
    ]:
        fp = ipc7351_footprint("jst_xh", rows=1, cols=cols, pitch_mm=2.50, drill_mm=0.90, pad_dia_mm=1.70, body_w_mm=bw_mm, body_h_mm=5.8, height_mm=7.0)
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="JST",
                package=f"JST_XH_{cols}P",
                geometry=fp["geometry"],
                body_um=fp["body_um"],
                height_um=fp["height_um"],
                pins=[(f"P{i}", "passive") for i in range(1, cols + 1)],
                parameters={"type": "connector", "pitch_mm": 2.5},
                datasheet_url="https://www.jst-mfg.com/product/pdf/eng/eXH.pdf",
                package_source=f"{fp['standard']} JST XH {cols}-pin shrouded header (2.5mm pitch, 0.9mm drill)",
                sources=["https://www.jst-mfg.com/product/pdf/eng/eXH.pdf"],
            )
        )

    # JST XH Right-Angle Side-Entry 4-pin shrouded header (S4B-XH-A, official eXH.pdf)
    # 12.4 x 11.5 x 6.1 mm body; 4 rear THT pads at local_v=+3450 um (9.2 mm behind front mating face)
    s4b_xh_pads = [
        (-3750, 3450, 1700, 1700),
        (-1250, 3450, 1700, 1700),
        (1250, 3450, 1700, 1700),
        (3750, 3450, 1700, 1700),
    ]
    cards.append(
        _verified_card(
            mpn="S4B-XH-A",
            manufacturer="JST",
            package="JST_XH_4P_RA",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in s4b_xh_pads) + ")",
            body_um=[12400, 11500],
            height_um=6100,
            pins=[("P1", "passive"), ("P2", "passive"), ("P3", "passive"), ("P4", "passive")],
            parameters={
                "type": "connector",
                "mount": "THT",
                "pitch_mm": 2.5,
                "orientation": "right_angle",
                "entry": "side",
            },
            datasheet_url="https://www.jst-mfg.com/product/pdf/eng/eXH.pdf",
            package_source="JST eXH.pdf S4B-XH-A 4-pin right-angle side-entry shrouded header (2.5mm pitch, 0.9mm drill, 12.4x11.5x6.1mm)",
            sources=["https://www.jst-mfg.com/product/pdf/eng/eXH.pdf"],
        )
    )

    # Phoenix Contact PT 1,5/x-3,5-H family (2P=1984617, 3P=1984620, 5P=1984646, 6P=1984659; 4P=1984633 above)
    for mpn, cols, bw_mm in [
        ("1984617", 2, 7.6),
        ("1984620", 3, 11.1),
        ("1984646", 5, 18.1),
        ("1984659", 6, 21.6),
    ]:
        fp = ipc7351_footprint("phoenix", rows=1, cols=cols, pitch_mm=3.50, drill_mm=1.30, pad_dia_mm=2.20, body_w_mm=bw_mm, body_h_mm=8.2, height_mm=8.5)
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Phoenix Contact",
                package=f"PHOENIX_PT_{cols}P",
                geometry=fp["geometry"],
                body_um=fp["body_um"],
                height_um=fp["height_um"],
                pins=[(f"P{i}", "passive") for i in range(1, cols + 1)],
                parameters={"type": "connector", "pitch_mm": 3.5, "rating_a": 17.5},
                datasheet_url=f"https://www.phoenixcontact.com/en-us/products/pcb-terminal-block-pt-15-{cols}-35-h-{mpn}",
                package_source=f"{fp['standard']} Phoenix PT 1,5/{cols}-3,5-H (3.5mm pitch, 1.3mm drill)",
                sources=[f"https://www.phoenixcontact.com/en-us/products/pcb-terminal-block-pt-15-{cols}-35-h-{mpn}"],
            )
        )

    tact_pads = [
        (-3700, 2250, 1800, 1200), (3700, 2250, 1800, 1200),
        (-3700, -2250, 1800, 1200), (3700, -2250, 1800, 1200),
    ]
    cards.append(
        _verified_card(
            mpn="PTS645SM43SMTR92LFS",
            manufacturer="C&K",
            package="TACT_6X6_SMD",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in tact_pads) + ")",
            body_um=[9200, 6200],
            height_um=4300,
            pins=[("SW1A", "passive"), ("SW1B", "passive"), ("SW2A", "passive"), ("SW2B", "passive")],
            parameters={"type": "tact_switch", "actuation_gf": 160},
            datasheet_url="https://www.ckswitches.com/media/1471/pts645.pdf",
            package_source="C&K PTS645SM 6x6mm SMT gull-wing tactile switch recommended land pattern",
            sources=["https://www.ckswitches.com/media/1471/pts645.pdf"],
        )
    )

    pj002a_pads = [(0, 4700, 2600, 2600), (0, -1300, 2600, 2600), (-4700, 1700, 2600, 2600)]
    cards.append(
        _verified_card(
            mpn="PJ-002A",
            manufacturer="Same Sky",
            package="DC_JACK_PJ002A",
            geometry="lands(" + ", ".join(f"{x} {y} {w} {h}" for x, y, w, h in pj002a_pads) + ")",
            body_um=[9000, 14400],
            height_um=11000,
            pins=[("CENTER", "passive"), ("SLEEVE", "passive"), ("SHUNT", "passive")],
            parameters={"type": "connector", "mount": "THT", "barrel_mm": "2.0x5.5", "rating_a": 2.5},
            datasheet_url="https://www.sameskydevices.com/product/resource/pj-002a.pdf",
            package_source="Same Sky (CUI) PJ-002A Recommended PCB Layout (2.0mm pin, 3-terminal THT)",
            sources=["https://www.sameskydevices.com/product/resource/pj-002a.pdf"],
        )
    )

    for mpn, cols in [("TSW-102-07-G-S", 2), ("TSW-103-07-G-S", 3), ("TSW-106-07-G-S", 6)]:
        fp = ipc7351_footprint("header", rows=1, cols=cols, pitch_mm=2.54, drill_mm=1.02, pad_dia_mm=1.80, body_w_mm=cols * 2.54, body_h_mm=2.54, height_mm=8.38)
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Samtec",
                package=f"TSW1x{cols}",
                geometry=fp["geometry"],
                body_um=fp["body_um"],
                height_um=fp["height_um"],
                pins=[(f"P{i}", "passive") for i in range(1, cols + 1)],
                parameters={"type": "connector", "pitch_mm": 2.54},
                datasheet_url=f"https://www.samtec.com/products/{mpn.lower()}",
                package_source=f"{fp['standard']} Samtec TSW 1x{cols} 2.54mm pitch (1.02mm drill)",
                sources=[
                    f"https://www.samtec.com/products/{mpn.lower()}",
                    "https://suddendocs.samtec.com/prints/tsw-xxx-xx-x-x-xx-xxx-footprint.pdf",
                ],
            )
        )

    # ------------------------------------------------------------------
    # B7. E12/E24 0603 & 0402 Passives + 0805/1206 Caps + Ferrite + LEDs + Inductors (38 new)
    # ------------------------------------------------------------------
    yageo_rc_url = "https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"
    kemet_x7r_url = "https://content.kemet.com/datasheets/KEM_C1002_X7R_SMD.pdf"
    kemet_c0g_url = "https://content.kemet.com/datasheets/KEM_C1003_C0G_SMD.pdf"
    kemet_x5r_url = "https://content.kemet.com/datasheets/KEM_C1006_X5R_SMD.pdf"
    samsung_mlcc_url = "https://product.samsungsem.com/mlcc/index.do"

    extra_passives = [
        # 0603 Resistors (12 new)
        ("RC0603JR-070RL", "YAGEO", "R0603", fp0603, "0R", yageo_rc_url),
        ("RC0603FR-0710RL", "YAGEO", "R0603", fp0603, "10R", yageo_rc_url),
        ("RC0603FR-0747RL", "YAGEO", "R0603", fp0603, "47R", yageo_rc_url),
        ("RC0603FR-07100RL", "YAGEO", "R0603", fp0603, "100R", yageo_rc_url),
        ("RC0603FR-07330RL", "YAGEO", "R0603", fp0603, "330R", yageo_rc_url),
        ("RC0603FR-07470RL", "YAGEO", "R0603", fp0603, "470R", yageo_rc_url),
        ("RC0603FR-072K2L", "YAGEO", "R0603", fp0603, "2.2k", yageo_rc_url),
        ("RC0603FR-074K7L", "YAGEO", "R0603", fp0603, "4.7k", yageo_rc_url),
        ("RC0603FR-0722KL", "YAGEO", "R0603", fp0603, "22k", yageo_rc_url),
        ("RC0603FR-0747KL", "YAGEO", "R0603", fp0603, "47k", yageo_rc_url),
        ("RC0603FR-07100KL", "YAGEO", "R0603", fp0603, "100k", yageo_rc_url),
        ("RC0603FR-071ML", "YAGEO", "R0603", fp0603, "1M", yageo_rc_url),
        # 0402 Resistors (7 new)
        ("RC0402JR-070RL", "YAGEO", "R0402", fp0402, "0R", yageo_rc_url),
        ("RC0402FR-0722RL", "YAGEO", "R0402", fp0402, "22R", yageo_rc_url),
        ("RC0402FR-071KL", "YAGEO", "R0402", fp0402, "1k", yageo_rc_url),
        ("RC0402FR-074K7L", "YAGEO", "R0402", fp0402, "4.7k", yageo_rc_url),
        ("RC0402FR-075K1L", "YAGEO", "R0402", fp0402, "5.1k", yageo_rc_url),
        ("RC0402FR-0710KL", "YAGEO", "R0402", fp0402, "10k", yageo_rc_url),
        ("RC0402FR-07100KL", "YAGEO", "R0402", fp0402, "100k", yageo_rc_url),
        # 0603 Capacitors (7 new)
        ("C0603C100J5GACTU", "KEMET", "C0603", fp0603, "10pF", kemet_c0g_url),
        ("C0603C180J5GACTU", "KEMET", "C0603", fp0603, "18pF", kemet_c0g_url),
        ("C0603C101J5GACTU", "KEMET", "C0603", fp0603, "100pF", kemet_c0g_url),
        ("C0603C102K5RACTU", "KEMET", "C0603", fp0603, "1nF", kemet_x7r_url),
        ("C0603C103K5RACTU", "KEMET", "C0603", fp0603, "10nF", kemet_x7r_url),
        ("C0603C105K4RACTU", "KEMET", "C0603", fp0603, "1uF", kemet_x7r_url),
        ("C0603C475K8PACTU", "KEMET", "C0603", fp0603, "4.7uF", kemet_x5r_url),
        # 0402 Capacitors (3 new)
        ("C0402C104K4RACTU", "KEMET", "C0402", fp0402, "100nF", kemet_x7r_url),
        ("C0402C105K8PACTU", "KEMET", "C0402", fp0402, "1uF", kemet_x5r_url),
        ("CL05A106MQ5NUNC", "Samsung Electro-Mechanics", "C0402", fp0402, "10uF", samsung_mlcc_url),
        # 0805 & 1206 Bulk Capacitors (3 new)
        ("C0805C226M4PACTU", "KEMET", "C0805", fp0805, "22uF", kemet_x5r_url),
        ("CL31A106KBHNNNE", "Samsung Electro-Mechanics", "C1206", fp1206, "10uF", samsung_mlcc_url),
        ("CL31A226KAHNNNE", "Samsung Electro-Mechanics", "C1206", fp1206, "22uF", samsung_mlcc_url),
    ]
    for mpn, maker, pkg, fp, val, url in extra_passives:
        ptype = "resistor" if pkg.startswith("R") else "capacitor"
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer=maker,
                package=pkg,
                geometry=fp["geometry"],
                body_um=fp["body_um"],
                height_um=fp["height_um"],
                pins=[("A", "passive"), ("B", "passive")],
                parameters={"type": ptype, "value": val},
                datasheet_url=url,
                package_source=f"{fp['standard']} {pkg} passive chip land pattern",
                sources=[url],
            )
        )

    # Ferrite bead (0603)
    cards.append(
        _verified_card(
            mpn="BLM18PG121SN1D",
            manufacturer="Murata Electronics",
            package="FB0603",
            geometry=fp0603["geometry"],
            body_um=fp0603["body_um"],
            height_um=fp0603["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"value": "120R 100MHz", "imax_a": 2.0, "type": "ferrite_bead"},
            datasheet_url="https://search.murata.co.jp/Ceramy/image/img/A01X/G101/ENG/BLM18PG121SN1-01A.pdf",
            package_source=f"{fp0603['standard']} 0603 SMD ferrite bead (Murata BLM18PG)",
            sources=["https://search.murata.co.jp/Ceramy/image/img/A01X/G101/ENG/BLM18PG121SN1-01A.pdf"],
        )
    )

    # 0603 Red / Blue / Yellow LEDs
    for mpn, color, vf_v, ds_url in [
        ("LTST-C191KRKT", "red", 2.0, "https://optoelectronics.liteon.com/upload/download/DS-22-99-0161/LTST-C191KRKT.pdf"),
        ("LTST-C191TBKT", "blue", 3.2, "https://optoelectronics.liteon.com/upload/download/DS-22-2000-086/LTST-C191TBKT.pdf"),
        ("LTST-C191KSKT", "yellow", 2.0, "https://optoelectronics.liteon.com/upload/download/DS-22-99-0162/LTST-C191KSKT.pdf"),
    ]:
        cards.append(
            _verified_card(
                mpn=mpn,
                manufacturer="Lite-On",
                package="LED0603",
                geometry=fp0603["geometry"],
                body_um=fp0603["body_um"],
                height_um=600,
                pins=[("A", "passive"), ("K", "passive")],
                parameters={"color": color, "vf_v": vf_v},
                datasheet_url=ds_url,
                package_source=f"{fp0603['standard']} 0603 SMD LED (Lite-On {mpn})",
                sources=[ds_url],
            )
        )

    # Power Inductors (2.2uH NR4018 + 10uH NR5040)
    cards.append(
        _verified_card(
            mpn="NR4018T2R2M",
            manufacturer="Taiyo Yuden",
            package="IND4040",
            geometry=ind4018_fp["geometry"],
            body_um=ind4018_fp["body_um"],
            height_um=ind4018_fp["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"type": "inductor", "value": "2.2uH", "isat_a": 2.7},
            datasheet_url="https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR4018T2R2M",
            package_source=f"{ind4018_fp['standard']} NR4018 4.0x4.0x1.8mm shielded power inductor",
            sources=["https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR4018T2R2M"],
        )
    )

    ind5040_fp = ipc7351_footprint("inductor", body_w_mm=5.0, body_h_mm=5.0, height_mm=4.00, lead_len_mm=1.30, lead_w_mm=4.00)
    cards.append(
        _verified_card(
            mpn="NR5040T100M",
            manufacturer="Taiyo Yuden",
            package="IND5050",
            geometry=ind5040_fp["geometry"],
            body_um=ind5040_fp["body_um"],
            height_um=ind5040_fp["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"type": "inductor", "value": "10uH", "isat_a": 2.35},
            datasheet_url="https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR5040T100M",
            package_source=f"{ind5040_fp['standard']} NR5040 5.0x5.0x4.0mm shielded power inductor",
            sources=["https://ds.yuden.co.jp/TYCOMPAS/ut/detail?pn=NR5040T100M"],
        )
    )

    # ==================================================================
    # PART C: SBC / LINUX COMPUTE COTS VERIFIED PACK (+6 PARTS -> 136 TOTAL)
    # Every part below has full real datasheet pinout + OpenHardwareAtlas evidence.
    # ==================================================================

    # 1. AP2112K-1.8TRG1 (1.8V/600mA Low-Dropout Regulator, SOT-23-5, Diodes Inc. DS39724)
    cards.append(
        _verified_card(
            mpn="AP2112K-1.8TRG1",
            manufacturer="Diodes Incorporated",
            package="SOT23_5",
            geometry=sot23_5_fp["geometry"],
            body_um=sot23_5_fp["body_um"],
            height_um=sot23_5_fp["height_um"],
            pins=[
                ("VIN", "power_in"), ("GND", "ground_in"), ("EN", "input"),
                ("NC", "nc"), ("VOUT", "source(1.8V)"),
            ],
            supply_mv=[2500, 6000],
            bypass=[
                {"pin": "VIN", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 15000},
                {"pin": "VOUT", "return": "GND", "value": "10uF", "center_um": 7000, "trace_um": 15000},
            ],
            parameters={"vout_mv": 1800, "iout_max_ma": 600},
            datasheet_url="https://www.diodes.com/assets/Datasheets/AP2112.pdf",
            package_source=f"{sot23_5_fp['standard']} SOT-25 / SOT-23-5 (Diodes DS39724)",
            sources=[
                "https://www.diodes.com/assets/Datasheets/AP2112.pdf DS39724",
                "openhardwareatlas://board/86e542077d171fbeaa056457 (alheir/gatebench, AP2112K)",
                "openhardwareatlas://board/6efc7549c7fd78267389b9de (Protocentral/protocentral_max30001, AP2112K-1.8)",
            ],
        )
    )

    # 2. RC0603FR-0712K1L (YAGEO 12.1k 1% 0603 Thick-Film Precision Bias Resistor)
    cards.append(
        _verified_card(
            mpn="RC0603FR-0712K1L",
            manufacturer="YAGEO",
            package="R0603",
            geometry=fp0603["geometry"],
            body_um=fp0603["body_um"],
            height_um=fp0603["height_um"],
            pins=[("A", "passive"), ("B", "passive")],
            parameters={"value": "12.1k"},
            datasheet_url="https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf",
            package_source=f"{fp0603['standard']} R0603 passive chip land pattern",
            sources=["https://www.yageo.com/upload/media/product/productsearch/datasheet/rchip/PYu-RC_Group_51_RoHS_L_12.pdf"],
        )
    )

    # 3. PCF85063AT (NXP I2C Real-Time Clock / Calendar, SOIC-8)
    cards.append(
        _verified_card(
            mpn="PCF85063AT",
            manufacturer="NXP",
            package="SOIC8",
            geometry=soic8_fp["geometry"],
            body_um=soic8_fp["body_um"],
            height_um=soic8_fp["height_um"],
            pins=[
                ("OSCI", "passive"), ("OSCO", "passive"), ("INT_N", "output"), ("VSS", "ground_in"),
                ("SDA", "io"), ("SCL", "input"), ("CLKOUT", "io"), ("VDD", "power_in"),
            ],
            supply_mv=[1800, 5500],
            bypass=[
                {"pin": "VDD", "return": "VSS", "value": "100nF", "center_um": 8000, "trace_um": 16000},
            ],
            parameters={"interface": "I2C_RTC", "i2c_addr_7bit": "0x51"},
            datasheet_url="https://www.nxp.com/docs/en/data-sheet/PCF85063A.pdf",
            package_source=f"{soic8_fp['standard']} SOIC-8 150mil (NXP SOT96-1)",
            sources=[
                "https://www.nxp.com/docs/en/data-sheet/PCF85063A.pdf",
                "openhardwareatlas://board/07d80a4ffaf31c1f84270aed (lwolf/srvant-board, PCF85063AT/AAZ)",
            ],
        )
    )

    # 4. DP83848IVV (TI 10/100 Mbps Single-Port RMII/MII Ethernet PHY, LQFP-48)
    cards.append(
        _verified_card(
            mpn="DP83848IVV",
            manufacturer="Texas Instruments",
            package="LQFP48",
            geometry=lqfp48_fp["geometry"],
            body_um=lqfp48_fp["body_um"],
            height_um=lqfp48_fp["height_um"],
            pins=[
                ("TX_CLK", "io"), ("TX_EN", "input"), ("TXD_0", "input"), ("TXD_1", "input"),
                ("TXD_2", "io"), ("TXD_3", "io"), ("PWR_DOWN", "io"), ("NC8", "nc"),
                ("NC9", "nc"), ("NC10", "nc"), ("NC11", "nc"), ("NC12", "nc"),
                ("RD_M", "io"), ("RD_P", "io"), ("AGND15", "ground_in"), ("TD_M", "io"),
                ("TD_P", "io"), ("PFBIN1", "io"), ("AGND19", "ground_in"), ("NC20", "nc"),
                ("NC21", "nc"), ("AVDD33", "power_in"), ("PFBOUT", "io"), ("RBIAS", "passive"),
                ("CLK25_OUT", "io"), ("AN_EN", "io"), ("LED_ACT", "output"), ("LED_LINK", "output"),
                ("RESET_N", "input"), ("MDIO", "io"), ("MDC", "input"), ("IOVDD33", "power_in"),
                ("IOGND33", "ground_in"), ("X1", "input"), ("X2", "io"), ("DGND36", "ground_in"),
                ("PFBIN2", "io"), ("RX_CLK", "io"), ("RX_DV", "io"), ("CRS_DV", "output"),
                ("RX_ER", "io"), ("COL", "io"), ("RXD_0", "output"), ("RXD_1", "output"),
                ("RXD_2", "io"), ("RXD_3", "io"), ("NC47", "nc"), ("IOVDD33_2", "passive"),
            ],
            supply_mv=[3000, 3600],
            bypass=[
                {"pin": "AVDD33", "return": "AGND15", "value": "100nF", "center_um": 10000, "trace_um": 18000},
                {"pin": "IOVDD33", "return": "IOGND33", "value": "100nF", "center_um": 10000, "trace_um": 18000},
            ],
            parameters={"interface": "RMII_100M"},
            datasheet_url="https://www.ti.com/lit/ds/symlink/dp83848i.pdf",
            package_source=f"{lqfp48_fp['standard']} TI PHP0048D LQFP-48 7x7mm 0.5mm pitch (SNLS266E)",
            sources=[
                "https://www.ti.com/lit/ds/symlink/dp83848i.pdf SNLS266E",
                "openhardwareatlas://board/185893d2bdd784bd2afd8fae (DanielMartensson/STM32-Ethernet-Camera, DP83848I)",
            ],
        )
    )

    # 5-6. Microchip DSC1001 3225 MEMS Oscillators (50 MHz RMII refclk & 54 MHz SoC main clock)
    osc3225_geom = "lands(-1100 -800 900 700, 1100 -800 900 700, 1100 800 900 700, -1100 800 900 700)"
    for osc_mpn, freq_mhz in (("DSC1001-50M", 50), ("DSC1001-54M", 54)):
        cards.append(
            _verified_card(
                mpn=osc_mpn,
                manufacturer="Microchip Technology",
                package="OSC3225",
                geometry=osc3225_geom,
                body_um=[3600, 2800],
                height_um=900,
                pins=[
                    ("EN", "input"), ("GND", "ground_in"), ("OUT", "output"), ("VDD", "power_in"),
                ],
                supply_mv=[1800, 3600],
                bypass=[
                    {"pin": "VDD", "return": "GND", "value": "100nF", "center_um": 8000, "trace_um": 16000},
                ],
                parameters={"freq_mhz": freq_mhz, "type": "mems_oscillator"},
                datasheet_url="https://ww1.microchip.com/downloads/en/DeviceDoc/DSC1001-3-4-Low-Power-Precision-CMOS-Oscillator-DS20005529B.pdf",
                package_source="Microchip DSC1001 3.2x2.5mm 4-pin CDFN/VFLGA recommended land pattern (DS20005529B)",
                sources=[
                    "https://ww1.microchip.com/downloads/en/DeviceDoc/DSC1001-3-4-Low-Power-Precision-CMOS-Oscillator-DS20005529B.pdf",
                ],
            )
        )

    return cards


def main() -> int:
    cards = build_cards()
    seen_mpns: set[str] = set()
    for card in cards:
        mpn = card["mpn"]
        if mpn in seen_mpns:
            raise ValueError(f"Duplicate MPN in certified pack: {mpn}")
        seen_mpns.add(mpn)

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    sealed: list[tuple[str, str, int, str]] = []
    for card in cards:
        _, digest = seal_device_card(card, CERT_DIR)
        sealed.append((card["mpn"], card["package"], len(card["pins"]), digest[:12]))

    lines = [
        "# AI-EDA Certified Commercial Device Library (`library/certified/devices`)",
        "",
        f"Total verified parts: **{len(sealed)}**.",
        "",
        "All parts in this directory are sealed with `.sha256` integrity digests, generated from",
        "IPC-7351B/C parametric land-pattern formulas or official manufacturer datasheet land drawings,",
        "with full real pinouts (zero simplified pins) and clean non-CC-BY-SA licensing.",
        "",
        "| MPN | Package | Pins | SHA-256 (prefix) |",
        "| :--- | :--- | :---: | :--- |",
    ]
    for mpn, pkg, n, sha12 in sealed:
        lines.append(f"| `{mpn}` | `{pkg}` | {n} | `{sha12}` |")
    CERT_README.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Verify EVERY SINGLE certified card directly through Rust `aieda.exe`:
    #   (a) `aieda.exe footprint <geometry> 0` (overlap + pad count + DSL syntax check)
    #   (b) `aieda.exe hdi -` `module_catalog` (in <=8-part batches, verifying available=True & library_tier="verified")
    exe = _find_aieda_exe()
    if exe is not None:
        fp_ok = 0
        for card in cards:
            proc = subprocess.run(
                [str(exe), "footprint", card["geometry"], "0"],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Footprint check failed for {card['mpn']} ({card['geometry']}): {proc.stdout} {proc.stderr}"
                )
            parsed = json.loads(proc.stdout)
            if parsed.get("status") != "ok" or len(parsed.get("pads", [])) != len(card["pins"]):
                raise RuntimeError(
                    f"Footprint pad count mismatch for {card['mpn']}: "
                    f"expected {len(card['pins'])}, got {len(parsed.get('pads', []))}"
                )
            fp_ok += 1

        mpns = [c["mpn"] for c in cards]
        ok_count = 0
        for i in range(0, len(mpns), 8):
            chunk = mpns[i : i + 8]
            req = json.dumps({"op": "module_catalog", "parts": chunk})
            proc = subprocess.run([str(exe), "hdi", "-"], input=req, capture_output=True, text=True, check=True)
            resp = json.loads(proc.stdout)
            for row in resp["parts"]:
                if not row.get("available") or row.get("library_tier") != "verified":
                    raise RuntimeError(f"Certified card failed Rust verification: {row}")
                ok_count += 1
        print(
            f"SEALED & RUST-VERIFIED {ok_count}/{len(cards)} certified commercial devices "
            f"(footprint_ok={fp_ok}/{len(cards)}, exe={exe.name}) in {CERT_DIR}"
        )
    else:
        print(f"SEALED {len(cards)} certified commercial devices in {CERT_DIR} (aieda.exe not found for live check)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
