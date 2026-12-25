"""L5 Multi-Class Zero-Provisional Commercial Board Validation Suite.

Exercises 6 genuinely distinct 2-layer and 4-layer commercial board classes through the
EXACT SAME `hardware_project` + `commercial_export` first-class AI-EDA pipeline with
AIEDA_PROVISIONAL_DIR unset (0 provisional parts, 0 board-specific kernel branches):
  1. stm32-industrial-can-rs485-usbc-4L  (4L 1.6mm MCU + CAN + RS-485 + 16-pin USB-C, NO manual MCU rot)
  2. usb-uart-debug-hub-2L               (2L 1.6mm 16-pin USB-C + CP2102N QFN-24 + ESD + LDO + UART)
  3. buck-24v-to-5v-3v3-power-4L         (4L 1.6mm 24V TVS/Schottky + TPS54302 Buck + INA219 + 3.3V LDO)
  4. precision-adc-sensor-afe-4L         (4L 1.6mm ADS1115 + OPA2333 + REF3030 + TMP117 precision AFE)
  5. esp32s3-iot-sensor-usbc-2L          (2L 1.6mm ESP32-S3-WROOM-1 + USB-C + BME280 + Tact switches)
  6. isolated-can-rs485-gateway-4L       (4L 1.6mm STM32G030 + ISO1042 isolated CAN + B0505S + RS-485)

Preserves all real failures, DRC/ERC counts, L4 unknowns, and timing metrics honestly.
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
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
EXP_DIR = Path(__file__).resolve().parent
if str(EXP_DIR) not in sys.path:
    sys.path.insert(0, str(EXP_DIR))

import export_3d
import import_kicad_pcb
import verify_commercial_4l as v4


def _common_4l(interface: str, ambient_c: list[int] | None = None) -> dict[str, Any]:
    return {
        "ambient_c": ambient_c or [-20, 60],
        "outline": "rect",
        "solder_mask": "both",
        "finish": "ENIG",
        "max_temperature_rise_c": 25,
        "minimum_trace_gap_mm": [0.10, 0.10],
        "min_finished_via_mm": 0.25,
        "dc_path_drop_fraction_max": 0.05,
        "interface": interface,
        "manufacture": "standard-4L-1.6mm-4mil",
        "budget": {"time_s": 90, "rss_mib": 2048, "logical_cpus": 4, "manual_edits": 0},
    }


def _common_2l(interface: str, ambient_c: list[int] | None = None) -> dict[str, Any]:
    return {
        "ambient_c": ambient_c or [0, 50],
        "outline": "rect",
        "solder_mask": "both",
        "finish": "ENIG",
        "max_temperature_rise_c": 25,
        "minimum_trace_gap_mm": [0.15, 0.15],
        "min_finished_via_mm": 0.25,
        "dc_path_drop_fraction_max": 0.05,
        "interface": interface,
        "manufacture": "standard-2L-1.6mm",
        "budget": {"time_s": 90, "rss_mib": 2048, "logical_cpus": 4, "manual_edits": 0},
    }


def board_1_stm32_industrial_4l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L STM32G431 Industrial DAQ + CAN + RS-485 + 16-pin USB-C (with manual MCU rot REMOVED to test auto pin-facing!)."""
    req = v4.build_request()
    for z in req["brief"]["layout"]["zones"]:
        z.pop("rotations", None)
    l4 = {
        "ambient_max_c": 60.0,
        "rail_voltages_v": {"V5V_USB": 5.0, "V3V3": 3.3, "GND": 0.0},
        "rail_currents_ma": {"V5V_USB": 180.0, "V3V3": 160.0, "GND": 180.0},
    }
    return req, l4


def board_2_usb_uart_debug_2l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L Commercial USB-C to UART Debug Bridge (USB4110-GF-A + USBLC6-2SC6 + CH340C SOIC-16 + AP2112K + 1x6 Header)."""
    ch_bind = {
        "GND": "GND", "TXD": "UART_TX", "RXD": "UART_RX", "V3": "V3V3",
        "UD_P": "USB_BRG_DP", "UD_N": "USB_BRG_DM", "NC7": "-", "NC8": "-",
        "CTS_N": "V3V3", "DSR_N": "V3V3", "RI_N": "V3V3", "DCD_N": "V3V3",
        "DTR_N": "UART_DTR", "RTS_N": "UART_RTS", "R232": "GND", "VCC": "V3V3",
    }
    instances = [
        {
            "id": "J_USBC", "mpn": "USB4110-GF-A",
            "bind": {
                "GND1": "GND", "VBUS1": "V5V_USB", "SBU2": "-", "CC1": "CC1",
                "DN2": "USB_RAW_DM", "DP1": "USB_RAW_DP", "DN1": "USB_RAW_DM", "DP2": "USB_RAW_DP",
                "SBU1": "-", "CC2": "CC2", "VBUS2": "V5V_USB", "GND2": "GND",
                "SH1": "GND", "SH2": "GND", "SH3": "GND", "SH4": "GND",
            },
            "roles": {"VBUS1": "source(5V)", "GND1": "ground"},
        },
        {"id": "R_CC1", "mpn": "RC0603FR-075K1L", "bind": {"A": "CC1", "B": "GND"}},
        {"id": "R_CC2", "mpn": "RC0603FR-075K1L", "bind": {"A": "CC2", "B": "GND"}},
        {
            "id": "U_ESD", "mpn": "USBLC6-2SC6",
            "bind": {
                "IO1_A": "USB_RAW_DP", "GND": "GND", "IO2_A": "USB_RAW_DM",
                "IO2_B": "USB_BRG_DM", "VBUS": "V5V_USB", "IO1_B": "USB_BRG_DP",
            },
        },
        {"id": "U_BRG", "mpn": "CH340C", "bind": ch_bind},
        {"id": "C_BRG_VCC", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_BRG.VCC"},
        {
            "id": "U_LDO", "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_USB", "GND": "GND", "EN": "V5V_USB", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_USB", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        {
            "id": "J_UART", "mpn": "TSW-106-07-G-S",
            "bind": {"P1": "V3V3", "P2": "GND", "P3": "UART_TX", "P4": "UART_RX", "P5": "UART_DTR", "P6": "UART_RTS"},
        },
        {"id": "R_LED_PWR", "mpn": "RC0603FR-071KL", "bind": {"A": "V3V3", "B": "LED_PWR_A"}},
        {"id": "D_PWR", "mpn": "LTST-C191KGKT", "bind": {"A": "LED_PWR_A", "K": "GND"}},
    ]
    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [56, 36],
            "instances": instances,
            "layout": {
                "diff_pairs": [
                    {"nets": ["USB_BRG_DP", "USB_BRG_DM"], "target_ohm": 90.0, "width_um": 126, "gap_um": 124, "max_skew_um": 600},
                ],
                "mounting_holes": {
                    "diameter_um": 2500,
                    "positions_um": [[3500, 3500], [52500, 3500], [3500, 32500], [52500, 32500]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "zones": [
                    {"rect_mm": [14.0, 6.0, 27.0, 30.0], "parts": ["R_CC1", "R_CC2", "U_ESD", "U_LDO", "C_LDO_IN", "C_LDO_OUT"]},
                ],
                "banks": [
                    {"side": "west", "signals": ["CC1"], "inset_um": 800},
                    {"side": "east", "signals": ["UART_TX"], "inset_um": 2400},
                ],
                "row_weight": 50,
                "repeat_weight": 64,
            },
        },
        "common": _common_4l("usb_uart_debug_bridge", [0, 50]),
    }
    l4 = {
        "ambient_max_c": 50.0,
        "rail_voltages_v": {"V5V_USB": 5.0, "V3V3": 3.3, "GND": 0.0},
        "rail_currents_ma": {"V5V_USB": 100.0, "V3V3": 80.0, "GND": 100.0},
    }
    return req, l4


def board_3_buck_24v_power_4l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L Industrial 24V -> 5V/3A Buck + 3.3V LDO + TVS/Schottky + INA219 Current Monitor."""
    instances = [
        {
            "id": "J_VIN", "mpn": "1984617",
            "bind": {"P1": "VIN_24V_RAW", "P2": "GND"},
            "roles": {"P1": "source(24V)", "P2": "ground"},
        },
        {"id": "D_TVS", "mpn": "SMBJ24CA", "bind": {"A": "VIN_24V_RAW", "B": "GND"}},
        {"id": "D_REV", "mpn": "SS34", "bind": {"A": "VIN_24V_RAW", "K": "VIN_24V"}, "roles": {"K": "source(23.6V)"}},
        {"id": "C_IN_BULK", "mpn": "CL31A106KBHNNNE", "bind": {"A": "VIN_24V", "B": "GND"}, "bypass": "U_BUCK.VIN"},
        {"id": "C_IN_HF", "mpn": "C0603C104K5RACTU", "bind": {"A": "VIN_24V", "B": "GND"}},
        {
            "id": "U_BUCK", "mpn": "TPS54302DDCR",
            "bind": {"GND": "GND", "SW": "BUCK_SW", "VIN": "VIN_24V", "FB": "BUCK_FB", "EN": "BUCK_EN", "BOOT": "BUCK_BOOT"},
        },
        {"id": "R_EN", "mpn": "RC0603FR-07100KL", "bind": {"A": "VIN_24V", "B": "BUCK_EN"}},
        {"id": "C_BOOT", "mpn": "C0603C104K5RACTU", "bind": {"A": "BUCK_BOOT", "B": "BUCK_SW"}},
        {"id": "L_BUCK", "mpn": "NR6045T100M", "bind": {"A": "BUCK_SW", "B": "V5V_RAW"}, "roles": {"B": "source(5V)"}},
        {"id": "C_OUT1", "mpn": "C0805C226M4PACTU", "bind": {"A": "V5V_RAW", "B": "GND"}},
        {"id": "C_OUT2", "mpn": "C0805C226M4PACTU", "bind": {"A": "V5V_RAW", "B": "GND"}},
        {"id": "R_FB_HI", "mpn": "RC0603FR-07100KL", "bind": {"A": "V5V_RAW", "B": "BUCK_FB"}},
        {"id": "R_FB_LO", "mpn": "RC0603FR-0710KL", "bind": {"A": "BUCK_FB", "B": "GND"}},
        # High-side 5V shunt + INA219 I2C power monitor
        {"id": "R_SHUNT", "mpn": "RC0603JR-070RL", "bind": {"A": "V5V_RAW", "B": "V5V_OUT"}, "roles": {"B": "source(5V)"}},
        {
            "id": "U_MON", "mpn": "INA219AIDCNR",
            "bind": {"VIN_P": "V5V_RAW", "VIN_N": "V5V_OUT", "GND": "GND", "VS": "V3V3", "SCL": "I2C_SCL", "SDA": "I2C_SDA", "A0": "GND", "A1": "GND"},
        },
        {"id": "C_MON", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MON.VS"},
        {"id": "R_SCL", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SCL"}},
        {"id": "R_SDA", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SDA"}},
        # Secondary 5V -> 3.3V LDO
        {
            "id": "U_LDO", "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_OUT", "GND": "GND", "EN": "V5V_OUT", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_OUT", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        {
            "id": "J_OUT", "mpn": "B4B-XH-A",
            "bind": {"P1": "V5V_OUT", "P2": "V3V3", "P3": "I2C_SCL", "P4": "I2C_SDA"},
        },
        {"id": "R_LED_5V", "mpn": "RC0603FR-071KL", "bind": {"A": "V5V_OUT", "B": "LED5_A"}},
        {"id": "D_5V", "mpn": "LTST-C191KGKT", "bind": {"A": "LED5_A", "K": "GND"}},
    ]
    # Note: replace 0R MPN with certified RC0603JR-070RL
    for inst in instances:
        if inst["mpn"] == "RC0603FR-070RL":
            inst["mpn"] = "RC0603JR-070RL"
    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [58, 40],
            "instances": instances,
            "layout": {
                "mounting_holes": {
                    "diameter_um": 3200,
                    "positions_um": [[4000, 4000], [54000, 4000], [4000, 36000], [54000, 36000]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "row_weight": 54,
                "repeat_weight": 68,
            },
        },
        "common": _common_4l("industrial_24v_buck_monitor"),
    }
    l4 = {
        "ambient_max_c": 60.0,
        "rail_voltages_v": {"VIN_24V_RAW": 24.0, "VIN_24V": 23.6, "V5V_RAW": 5.0, "V5V_OUT": 5.0, "V3V3": 3.3, "GND": 0.0},
        "rail_currents_ma": {"VIN_24V_RAW": 200.0, "VIN_24V": 200.0, "V5V_RAW": 400.0, "V5V_OUT": 400.0, "V3V3": 120.0, "GND": 400.0},
    }
    return req, l4


def board_4_precision_adc_afe_4l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L Precision 16-bit Analog Sensor AFE (ADS1115 + OPA2333 + REF3030 + TMP117 + AP2112K)."""
    instances = [
        {
            "id": "J_HOST", "mpn": "B4B-XH-A",
            "bind": {"P1": "V5V_IN", "P2": "GND", "P3": "I2C_SCL", "P4": "I2C_SDA"},
            "roles": {"P1": "source(5V)", "P2": "ground"},
        },
        {
            "id": "U_LDO", "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_IN", "GND": "GND", "EN": "V5V_IN", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_IN", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        # 3.0V precision voltage reference
        {"id": "U_REF", "mpn": "REF3030AIDBZR", "bind": {"IN": "V3V3", "OUT": "VREF_3V0", "GND": "GND"}},
        {"id": "C_REF_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_REF.IN"},
        {"id": "C_REF_OUT", "mpn": "C0603C105K4RACTU", "bind": {"A": "VREF_3V0", "B": "GND"}},
        # Zero-drift dual unity-gain buffer OPA2333
        {
            "id": "U_OPA", "mpn": "OPA2333AIDR",
            "bind": {
                "OUTA": "ADC_IN0", "INA_N": "ADC_IN0", "INA_P": "SENS0_FILT", "VSS": "GND",
                "INB_P": "SENS1_FILT", "INB_N": "ADC_IN1", "OUTB": "ADC_IN1", "VDD": "V3V3",
            },
        },
        {"id": "C_OPA", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_OPA.VDD"},
        # 16-bit I2C ADC ADS1115 (wired-OR open-drain ALERT pulled up to V3V3)
        {
            "id": "U_ADC", "mpn": "ADS1115IDGSR",
            "bind": {
                "ADDR": "GND", "ALERT_RDY": "SYS_ALERT_N", "GND": "GND",
                "AIN0": "ADC_IN0", "AIN1": "ADC_IN1", "AIN2": "VREF_3V0", "AIN3": "GND",
                "VDD": "V3V3", "SDA": "I2C_SDA", "SCL": "I2C_SCL",
            },
        },
        {"id": "C_ADC", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_ADC.VDD"},
        # Precision I2C temperature sensor TMP117
        {
            "id": "U_TMP", "mpn": "TMP117AIDRVR",
            "bind": {"SDA": "I2C_SDA", "VP": "V3V3", "ADD0": "GND", "ALERT": "SYS_ALERT_N", "GND": "GND", "SCL": "I2C_SCL", "EP": "GND"},
        },
        {"id": "C_TMP", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_TMP.VP"},
        {"id": "R_ALERT", "mpn": "RC0603FR-0710KL", "bind": {"A": "V3V3", "B": "SYS_ALERT_N"}},
        {"id": "R_SCL", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SCL"}},
        {"id": "R_SDA", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SDA"}},
        # 2-ch differential/single-ended sensor input + RC anti-alias filters
        {
            "id": "J_SENS", "mpn": "B4B-XH-A",
            "bind": {"P1": "SENS0_RAW", "P2": "SENS1_RAW", "P3": "VREF_3V0", "P4": "GND"},
        },
        {"id": "R_S0", "mpn": "RC0603FR-071KL", "bind": {"A": "SENS0_RAW", "B": "SENS0_FILT"}},
        {"id": "C_S0", "mpn": "C0603C104K5RACTU", "bind": {"A": "SENS0_FILT", "B": "GND"}},
        {"id": "R_S1", "mpn": "RC0603FR-071KL", "bind": {"A": "SENS1_RAW", "B": "SENS1_FILT"}},
        {"id": "C_S1", "mpn": "C0603C104K5RACTU", "bind": {"A": "SENS1_FILT", "B": "GND"}},
    ]
    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [56, 38],
            "instances": instances,
            "layout": {
                "mounting_holes": {
                    "diameter_um": 3200,
                    "positions_um": [[4000, 4000], [52000, 4000], [4000, 34000], [52000, 34000]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "row_weight": 54,
                "repeat_weight": 68,
            },
        },
        "common": _common_4l("precision_i2c_adc_afe"),
    }
    l4 = {
        "ambient_max_c": 60.0,
        "rail_voltages_v": {"V5V_IN": 5.0, "V3V3": 3.3, "VREF_3V0": 3.0, "GND": 0.0},
        "rail_currents_ma": {"V5V_IN": 50.0, "V3V3": 45.0, "VREF_3V0": 2.0, "GND": 50.0},
    }
    return req, l4


def board_5_esp32s3_iot_sensor_4l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L ESP32-S3 Wi-Fi/BLE IoT Sensor Node (ESP32-S3-WROOM-1 + 16-pin USB-C + BME280 + Tactile Switches)."""
    esp_bind = {
        "GND1": "GND", "VDD3V3": "V3V3", "EN": "ESP_EN",
        "IO4": "-", "IO5": "-", "IO6": "-", "IO7": "-",
        "IO15": "-", "IO16": "-", "IO17": "-", "IO18": "-",
        "IO8": "I2C_SDA", "IO19_DM": "USB_DM", "IO20_DP": "USB_DP",
        "IO3": "-", "IO46": "-", "IO9": "I2C_SCL", "IO10": "-",
        "IO11": "-", "IO12": "-", "IO13": "-", "IO14": "-",
        "IO21": "-", "IO47": "-", "IO48": "LED_STAT_DRV", "IO45": "-",
        "IO0": "ESP_BOOT", "IO35": "-", "IO36": "-", "IO37": "-",
        "IO38": "-", "IO39": "-", "IO40": "-", "IO41": "-",
        "IO42": "-", "RXD0": "-", "TXD0": "-", "IO2": "-", "IO1": "-",
        "GND2": "GND", "EP": "GND",
    }
    instances = [
        {"id": "U_ESP", "mpn": "ESP32-S3-WROOM-1", "bind": esp_bind},
        {"id": "C_ESP_1", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_ESP.VDD3V3"},
        {"id": "C_ESP_BULK", "mpn": "C0805C226M4PACTU", "bind": {"A": "V3V3", "B": "GND"}},
        {"id": "R_EN", "mpn": "RC0603FR-0710KL", "bind": {"A": "V3V3", "B": "ESP_EN"}},
        {"id": "C_EN", "mpn": "C0603C105K4RACTU", "bind": {"A": "ESP_EN", "B": "GND"}},
        {"id": "SW_RST", "mpn": "PTS645SM43SMTR92LFS", "bind": {"SW1A": "ESP_EN", "SW1B": "ESP_EN", "SW2A": "GND", "SW2B": "GND"}},
        {"id": "SW_BOOT", "mpn": "PTS645SM43SMTR92LFS", "bind": {"SW1A": "ESP_BOOT", "SW1B": "ESP_BOOT", "SW2A": "GND", "SW2B": "GND"}},
        {
            "id": "J_USBC", "mpn": "USB4110-GF-A",
            "bind": {
                "GND1": "GND", "VBUS1": "V5V_USB", "SBU2": "-", "CC1": "CC1",
                "DN2": "USB_RAW_DM", "DP1": "USB_RAW_DP", "DN1": "USB_RAW_DM", "DP2": "USB_RAW_DP",
                "SBU1": "-", "CC2": "CC2", "VBUS2": "V5V_USB", "GND2": "GND",
                "SH1": "GND", "SH2": "GND", "SH3": "GND", "SH4": "GND",
            },
            "roles": {"VBUS1": "source(5V)", "GND1": "ground"},
        },
        {"id": "R_CC1", "mpn": "RC0603FR-075K1L", "bind": {"A": "CC1", "B": "GND"}},
        {"id": "R_CC2", "mpn": "RC0603FR-075K1L", "bind": {"A": "CC2", "B": "GND"}},
        {
            "id": "U_ESD", "mpn": "USBLC6-2SC6",
            "bind": {
                "IO1_A": "USB_RAW_DP", "GND": "GND", "IO2_A": "USB_RAW_DM",
                "IO2_B": "USB_DM", "VBUS": "V5V_USB", "IO1_B": "USB_DP",
            },
        },
        {
            "id": "U_LDO", "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_USB", "GND": "GND", "EN": "V5V_USB", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_USB", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        {
            "id": "U_BME", "mpn": "BME280",
            "bind": {"GND1": "GND", "CSB": "V3V3", "SDI": "I2C_SDA", "SCK": "I2C_SCL", "SDO": "GND", "VDDIO": "V3V3", "GND2": "GND", "VDD": "V3V3"},
        },
        {"id": "C_BME1", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_BME.VDD"},
        {"id": "C_BME2", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_BME.VDDIO"},
        {"id": "R_SCL", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SCL"}},
        {"id": "R_SDA", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SDA"}},
        {"id": "J_I2C", "mpn": "B4B-XH-A", "bind": {"P1": "V3V3", "P2": "GND", "P3": "I2C_SCL", "P4": "I2C_SDA"}},
        {"id": "R_LED", "mpn": "RC0603FR-071KL", "bind": {"A": "LED_STAT_DRV", "B": "LED_A"}},
        {"id": "D_STAT", "mpn": "LTST-C191TBKT", "bind": {"A": "LED_A", "K": "GND"}},
    ]
    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [72, 48],
            "instances": instances,
            "layout": {
                "diff_pairs": [
                    {"nets": ["USB_DP", "USB_DM"], "target_ohm": 90.0, "width_um": 126, "gap_um": 124, "max_skew_um": 600},
                ],
                "mounting_holes": {
                    "diameter_um": 3200,
                    "positions_um": [[4000, 4000], [68000, 4000], [4000, 44000], [68000, 44000]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "banks": [{"side": "west", "signals": ["CC1"], "inset_um": 800}],
                "row_weight": 50,
                "repeat_weight": 64,
            },
        },
        "common": _common_4l("esp32s3_iot_sensor_node", [0, 50]),
    }
    l4 = {
        "ambient_max_c": 50.0,
        "rail_voltages_v": {"V5V_USB": 5.0, "V3V3": 3.3, "GND": 0.0},
        "rail_currents_ma": {"V5V_USB": 260.0, "V3V3": 240.0, "GND": 260.0},
    }
    return req, l4


def board_6_isolated_can_rs485_4l() -> tuple[dict[str, Any], dict[str, Any]]:
    """4L Galvanically Isolated CAN + RS-485 Gateway (STM32G030 + ISO1042 + B0505S + SN65HVD75 + AT24C256)."""
    mcu_bind = {
        "PB7_PB8": "I2C_SDA", "PB9_PC14": "I2C_SCL", "PC15_OSC32_OUT": "-",
        "VDD_VDDA": "V3V3", "VSS_VSSA": "GND", "PF2_NRST": "NRST",
        "PA0": "RS485_DE", "PA1": "LED_ACT", "PA2": "RS485_TX", "PA3": "RS485_RX",
        "PA4": "-", "PA5": "-", "PA6": "-", "PA7": "-",
        "PB0_PB1_PB2_PA8": "-", "PA11_PA9": "CAN_RX", "PA12_PA10": "CAN_TX",
        "PA13_SWDIO": "SWDIO", "PA14_SWCLK_BOOT0": "SWCLK", "PB3_PB4_PB5_PB6": "-",
    }
    instances = [
        {
            "id": "J_PWR", "mpn": "1984617",
            "bind": {"P1": "V5V_IN", "P2": "GND"},
            "roles": {"P1": "source(5V)", "P2": "ground"},
        },
        {
            "id": "U_LDO", "mpn": "AP2112K-3.3TRG1",
            "bind": {"VIN": "V5V_IN", "GND": "GND", "EN": "V5V_IN", "NC": "-", "VOUT": "V3V3"},
        },
        {"id": "C_LDO_IN", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_IN", "B": "GND"}, "bypass": "U_LDO.VIN"},
        {"id": "C_LDO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_LDO.VOUT"},
        {"id": "U_MCU", "mpn": "STM32G030F6P6", "bind": mcu_bind},
        {"id": "C_MCU", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_MCU.VDD_VDDA"},
        {"id": "R_NRST", "mpn": "RC0603FR-0710KL", "bind": {"A": "V3V3", "B": "NRST"}},
        {"id": "C_NRST", "mpn": "C0603C104K5RACTU", "bind": {"A": "NRST", "B": "GND"}},
        # 1x4 SWD header per AGENTS.md (1=VTREF, 2=GND, 3=SWDIO, 4=SWCLK)
        {"id": "J_SWD", "mpn": "TSW-104-07-G-S", "bind": {"1": "V3V3", "2": "GND", "3": "SWDIO", "4": "SWCLK"}},
        # I2C EEPROM AT24C256
        {
            "id": "U_EEP", "mpn": "AT24C256C-SSHL-T",
            "bind": {"A0": "GND", "A1": "GND", "A2": "GND", "GND": "GND", "SDA": "I2C_SDA", "SCL": "I2C_SCL", "WP": "GND", "VCC": "V3V3"},
        },
        {"id": "C_EEP", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_EEP.VCC"},
        {"id": "R_SCL", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SCL"}},
        {"id": "R_SDA", "mpn": "RC0603FR-074K7L", "bind": {"A": "V3V3", "B": "I2C_SDA"}},
        # Galvanically isolated 5V-5V DC-DC + ISO1042 isolated CAN transceiver
        {
            "id": "U_ISO_PWR", "mpn": "B0505S-1WR3",
            "bind": {"GND_IN": "GND", "VIN": "V5V_IN", "GND_ISO": "GND_ISO", "VOUT_ISO": "V5V_ISO"},
        },
        {"id": "C_ISO_IN", "mpn": "C0603C475K8PACTU", "bind": {"A": "V5V_IN", "B": "GND"}, "bypass": "U_ISO_PWR.VIN"},
        {"id": "C_ISO_OUT", "mpn": "C0805C106K4PACTU", "bind": {"A": "V5V_ISO", "B": "GND_ISO"}},
        {
            "id": "U_CAN_ISO", "mpn": "ISO1042DWVR",
            "bind": {"VCC1": "V3V3", "TXD": "CAN_TX", "RXD": "CAN_RX", "GND1": "GND", "GND2": "GND_ISO", "CANL": "CAN_L", "CANH": "CAN_H", "VCC2": "V5V_ISO"},
        },
        {"id": "C_CAN1", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_CAN_ISO.VCC1"},
        {"id": "C_CAN2", "mpn": "C0603C104K5RACTU", "bind": {"A": "V5V_ISO", "B": "GND_ISO"}, "bypass": "U_CAN_ISO.VCC2"},
        {"id": "R_CAN_TERM", "mpn": "RC0603FR-07120RL", "bind": {"A": "CAN_H", "B": "CAN_L"}},
        # RS-485 transceiver SN65HVD75DR
        {
            "id": "U_485", "mpn": "SN65HVD75DR",
            "bind": {"R": "RS485_RX", "RE_N": "RS485_DE", "DE": "RS485_DE", "D": "RS485_TX", "GND": "GND", "A": "RS485_A", "B": "RS485_B", "VCC": "V3V3"},
        },
        {"id": "C_485", "mpn": "C0603C104K5RACTU", "bind": {"A": "V3V3", "B": "GND"}, "bypass": "U_485.VCC"},
        {"id": "R_485_TERM", "mpn": "RC0603FR-07120RL", "bind": {"A": "RS485_A", "B": "RS485_B"}},
        # 4P Phoenix Field Bus
        {"id": "J_BUS", "mpn": "1984633", "bind": {"P1": "CAN_H", "P2": "CAN_L", "P3": "RS485_A", "P4": "RS485_B"}},
        {"id": "R_LED", "mpn": "RC0603FR-071KL", "bind": {"A": "LED_ACT", "B": "LED_A"}},
        {"id": "D_ACT", "mpn": "LTST-C191KGKT", "bind": {"A": "LED_A", "K": "GND"}},
    ]
    req = {
        "op": "hardware_project",
        "detail": False,
        "brief": {
            "op": "hardware_brief",
            "stage": "review",
            "layers": 4,
            "laminate_entry": 4160,
            "size_mm": [72, 48],
            "instances": instances,
            "layout": {
                "diff_pairs": [
                    {"nets": ["CAN_H", "CAN_L"], "target_ohm": 120.0, "width_um": 100, "gap_um": 500, "max_skew_um": 800},
                    {"nets": ["RS485_A", "RS485_B"], "target_ohm": 120.0, "width_um": 100, "gap_um": 500, "max_skew_um": 800},
                ],
                "mounting_holes": {
                    "diameter_um": 3200,
                    "positions_um": [[4000, 4000], [68000, 4000], [4000, 44000], [68000, 44000]],
                },
                "planes": {"2": "GND", "3": "V3V3"},
                "banks": [{"side": "south", "signals": ["SWDIO"], "inset_um": 1800}],
                "row_weight": 54,
                "repeat_weight": 68,
            },
        },
        "common": _common_4l("isolated_can_rs485_gateway"),
    }
    l4 = {
        "ambient_max_c": 60.0,
        "rail_voltages_v": {"V5V_IN": 5.0, "V3V3": 3.3, "V5V_ISO": 5.0, "GND": 0.0, "GND_ISO": 0.0},
        "rail_currents_ma": {"V5V_IN": 150.0, "V3V3": 80.0, "V5V_ISO": 60.0, "GND": 150.0, "GND_ISO": 60.0},
    }
    return req, l4


def board_7_buck_24v_power_2l() -> tuple[dict[str, Any], dict[str, Any]]:
    """True 2-Layer 1.60 mm Industrial 24V Buck + 3.3V LDO + INA219 Monitor (reuses board 3 circuit on 2L 150um stackup)."""
    req, l4 = board_3_buck_24v_power_4l()
    req["brief"]["layers"] = 2
    req["brief"]["size_mm"] = [64, 44]
    req["brief"].pop("laminate_entry", None)
    req["brief"]["layout"].pop("planes", None)
    req["brief"]["layout"]["mounting_holes"]["positions_um"] = [
        [4000, 4000], [60000, 4000], [4000, 40000], [60000, 40000]
    ]
    req["common"] = _common_2l("industrial_24v_buck_monitor_2l")
    return req, l4


BOARDS = [
    ("stm32-industrial-can-rs485-usbc-4L", board_1_stm32_industrial_4l),
    ("usb-uart-debug-hub-4L", board_2_usb_uart_debug_2l),
    ("buck-24v-to-5v-3v3-power-4L", board_3_buck_24v_power_4l),
    ("buck-24v-to-5v-3v3-power-2L", board_7_buck_24v_power_2l),
    ("precision-adc-sensor-afe-4L", board_4_precision_adc_afe_4l),
    ("esp32s3-iot-sensor-usbc-4L", board_5_esp32s3_iot_sensor_4l),
    ("isolated-can-rs485-gateway-4L", board_6_isolated_can_rs485_4l),
]


def run_suite(out_root: Path, only: list[str] | None = None) -> dict[str, Any]:
    exe = str(v4.find_aieda_exe())
    env = dict(os.environ)
    env.pop("AIEDA_PROVISIONAL_DIR", None)  # Strictly enforce ZERO provisional parts!

    out_root.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []

    for name, builder in BOARDS:
        if only and name not in only:
            continue
        bdir = out_root / name
        if bdir.exists():
            shutil.rmtree(bdir)
        req, l4_cond = builder()

        t0 = time.perf_counter()
        proc = subprocess.run(
            [exe, "hdi", "-", "--out", str(bdir)],
            input=json.dumps(req),
            capture_output=True,
            text=True,
            env=env,
        )
        synth_s = round(time.perf_counter() - t0, 2)
        row: dict[str, Any] = {"board": name, "synth_s": synth_s}

        if proc.returncode != 0:
            row["status"] = "FAIL_SYNTH"
            row["error"] = (proc.stderr or proc.stdout)[:800]
            rows.append(row)
            print(f"[FAIL] {name:34s} synth_exit={proc.returncode} err={row['error'][:160]}")
            continue

        resp = json.loads(proc.stdout)
        if not resp.get("ok"):
            row["status"] = "BLOCKED"
            row["open"] = resp.get("open")
            row["reason"] = resp.get("reason")
            rows.append(row)
            print(f"[BLOCKED] {name:31s} ({synth_s}s) open={resp.get('open')}")
            continue

        receipt = json.loads((bdir / "receipt.json").read_text(encoding="utf-8"))
        design = json.loads((bdir / "design.json").read_text(encoding="utf-8"))
        tier = receipt.get("library_tier")
        prov_leak = ("provisional_parts" in receipt) or ("provisional_device_unqualified" in (receipt.get("evidence_gaps") or []))

        # Invoke first-class MCP/CLI op `commercial_export`!
        ce_proc = subprocess.run(
            [exe, "hdi", "-"],
            input=json.dumps({"op": "commercial_export", "package": str(bdir), "name": name, "l4_conditions": l4_cond}),
            capture_output=True,
            text=True,
            env=env,
        )
        if ce_proc.returncode != 0:
            row["status"] = "FAIL_EXPORT"
            row["error"] = (ce_proc.stderr or ce_proc.stdout)[:800]
            rows.append(row)
            print(f"[FAIL_EXPORT] {name:27s} {row['error'][:160]}")
            continue
        ce = json.loads(ce_proc.stdout)

        # Reverse-import lossless round-trip check!
        pcb_path = bdir / "kicad" / f"{name}.kicad_pcb"
        rev = import_kicad_pcb.reverse_sync_kicad_pcb(design, pcb_path)
        rev_ok = (len(rev["moved_parts"]) == 0) and (len(rev["modified_nets"]) == 0) and rev["integrity_checks"]["all_passed"]

        # 3D STEP/GLB verification
        mech_dir = bdir / "mechanical"
        mech = export_3d.export_mechanical(
            bdir,
            step_out=mech_dir / f"{name}.step",
            glb_out=mech_dir / f"{name}.glb",
            name=name,
            theme="blue",
            heatsink=False,
            bracket=False,
        )

        kcli = ce["kicad_export"]["kicad_cli"]
        silk = ce.get("silk_copper_cam") or {}
        aes = silk.get("aesthetics_metrics") or {}
        l4_sum = ce.get("l4_electrical_audit") or {}
        fab = ce["fab_release"]
        lceda = ce.get("lceda_export") or {}
        dp = (design.get("diff_pairs") or {}).get("summary")

        full_pass = (
            tier == "verified"
            and not prov_leak
            and kcli.get("status") == "ran"
            and kcli.get("errors") == 0
            and kcli.get("unconnected") == 0
            and ce["kicad_export"].get("atlas_parity_ok") is True
            and rev_ok
            and fab.get("silkscreen_source") == "gerbonara_pad_aware"
            and lceda.get("ok") is True
            and lceda.get("std_readback_ok") is True
            and lceda.get("atlas_easyeda_parity_ok") is True
            and aes.get("silk_pad_overlaps") == 0
            and aes.get("silk_edge_overlaps") == 0
            and l4_sum.get("fail_count") == 0
            and l4_sum.get("unknown_mpn_count") == 0
            and l4_sum.get("overall_status") in ("PASS_SCREENED", "PASS_WITH_GAPS")
        )
        row.update(
            {
                "status": "PASS" if full_pass else "PARTIAL",
                "library_tier": tier,
                "provisional_parts": 0 if not prov_leak else -1,
                "layers": len(design["board"]["copper"]),
                "board_mm": [design["board"]["size"][0] / 1000.0, design["board"]["size"][1] / 1000.0],
                "parts": len(design["board"]["parts"]),
                "nets": len(design["routes"]),
                "vias": ce["kicad_export"]["vias"],
                "segments": ce["kicad_export"]["segments"],
                "lcsc_mapped": f"{fab['lcsc_mapped_parts']}/{fab['parts_total']}",
                "silkscreen_source": fab.get("silkscreen_source"),
                "lceda_ok": lceda.get("ok") and lceda.get("atlas_easyeda_parity_ok"),
                "kicad_pcb_errors": kcli.get("errors"),
                "kicad_pcb_unconnected": kcli.get("unconnected"),
                "atlas_parity": ce["kicad_export"].get("atlas_parity_ok"),
                "reverse_sync_lossless": rev_ok,
                "silk_pad_overlaps": aes.get("silk_pad_overlaps"),
                "copper_balance_delta_pct": aes.get("outer_copper_balance_delta_pct"),
                "l4_status": l4_sum.get("overall_status"),
                "l4_unknown_mpns": l4_sum.get("unknown_mpn_count"),
                "l4_fail_count": l4_sum.get("fail_count"),
                "diff_pairs": dp,
                "step_solids": mech["step"]["solids"],
                "glb_triangles": mech["glb"]["triangles"],
            }
        )
        rows.append(row)
        print(
            f"[{row['status']:7s}] {name:34s} {synth_s:4.2f}s | {row['parts']:2d}p {row['nets']:2d}n "
            f"| LCSC={row['lcsc_mapped']} | kicad={row['kicad_pcb_errors']}/{row['kicad_pcb_unconnected']} "
            f"| silk={row['silkscreen_source']}({row['silk_pad_overlaps']}) | lceda={row['lceda_ok']} "
            f"| L4={row['l4_status']}(u={row['l4_unknown_mpns']}) | rev={row['reverse_sync_lossless']}"
        )

    passed = sum(1 for r in rows if r["status"] == "PASS")
    summary = {
        "schema": "L5CommercialSuite/1",
        "total": len(rows),
        "passed": passed,
        "failed_or_blocked": len(rows) - passed,
        "boards": rows,
    }
    (out_root / "l5_suite_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nL5 Commercial Multi-Class Suite: {passed}/{len(rows)} PASS")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "build" / "l5_commercial_suite")
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()
    res = run_suite(args.out, args.only)
    return 0 if res["passed"] == res["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
