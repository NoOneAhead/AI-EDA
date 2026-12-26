"""Offline L4 Electrical, Thermal, Component Derating & Return-Path Auditor.

Computes physics-based engineering checks directly from routed PCB geometry,
laminate stackup, and declared operating conditions:
  a) Copper DC resistance (temperature-corrected resistivity, exact segment
     widths/copper thicknesses, via barrel plating resistance, parallel inner
     plane sheet/spreading resistance) and worst-case DC voltage drop.
  b) IPC-2152 conservative current capacity (I_max @ 10°C and 25°C rise) and
     estimated steady-state trace temperature rise (ΔT °C).
  c) Power IC (LDO / Buck), active IC, and resistor power dissipation &
     worst-case junction temperature (Tj <= 125°C) / 50% resistor derating.
  d) Component voltage, power, and MLCC Class-II (X5R/X7R) DC-bias derating
     against a curated datasheet ratings table (unknown MPNs stay UNKNOWN).
  e) Return-path / solid reference plane continuity screen for differential
     pairs and high-speed / clock nets.
  f) AC PDN decoupling loop inductance (lumped geometric estimate ~0.8 nH/mm +
     ~0.6 nH/via) and high-speed differential-pair layer-transition GND
     stitching-via proximity screen.

Honesty contract:
  - measured = False, qualified = False (offline analytical screening only).
  - Never fabricates passes: missing load currents, unknown MPN ratings, or
    unspecified operating voltages are explicitly reported as "UNKNOWN".
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

# Annealed copper electrical resistivity at 20°C (ohm*m) and linear tempco (1/°C)
RHO_CU_20C = 1.724e-8
ALPHA_CU = 0.00393

# IPC-2152 conservative still-air analytical curve constants (A = area in mil^2)
# I = k * (dT ** 0.44) * (A_mil2 ** 0.725)
IPC2152_K_OUTER = 0.048
IPC2152_K_INNER = 0.024
IPC2152_B = 0.44
IPC2152_C = 0.725

# Package thermal resistance theta_JA (°C/W) on 2s2p / 4-layer industrial PCB
PACKAGE_THETA_JA: dict[str, float] = {
    "SOT23_3": 200.0,
    "SOT23_5": 180.0,
    "SOT23_6": 180.0,
    "DBV0005A": 180.0,
    "DBV0006A": 180.0,
    "DDC0006A": 120.0,
    "SOT223": 65.0,
    "SOT-223": 65.0,
    "SOIC8": 110.0,
    "D0008A": 110.0,
    "SOIC16": 90.0,
    "QFN16": 45.0,
    "VQFN16": 42.0,
    "QFN24": 40.0,
    "QFN32": 38.0,
    "QFN48": 36.0,
    "UFQFPN48": 38.0,
    "LQFP48": 55.0,
    "LQFP64": 48.0,
    "LQFP100": 44.0,
}

# Standard thick-film chip resistor rated power (W) by EIA package
RESISTOR_PACKAGE_POWER_W: dict[str, float] = {
    "R0402": 0.0625,
    "0402": 0.0625,
    "R0603": 0.10,
    "0603": 0.10,
    "R0805": 0.125,
    "0805": 0.125,
    "R1206": 0.25,
    "1206": 0.25,
    "R2512": 1.0,
    "2512": 1.0,
}

# Curated component electrical & thermal ratings from manufacturer datasheets.
# Only certified / explicitly curated MPNs appear here; any MPN absent from this
# table (and without explicit overrides) is honestly audited as "UNKNOWN".
COMPONENT_RATINGS: dict[str, dict[str, Any]] = {
    # --- LDO Linear Regulators ---
    "AP2112K-3.3TRG1": {
        "category": "ldo",
        "package": "SOT23_5",
        "vin_min_v": 2.5,
        "vin_max_v": 6.0,
        "vin_abs_max_v": 6.5,
        "vout_v": 3.3,
        "v_dropout_v": 0.4,
        "iout_max_a": 0.6,
        "iq_ma": 0.055,
        "theta_ja_c_per_w": 180.0,
        "tj_max_c": 125.0,
        "datasheet": "Diodes Inc. DS39724 (AP2112K-3.3)",
    },
    "AMS1117-3.3": {
        "category": "ldo",
        "package": "SOT223",
        "vin_min_v": 4.5,
        "vin_max_v": 12.0,
        "vin_abs_max_v": 15.0,
        "vout_v": 3.3,
        "v_dropout_v": 1.2,
        "iout_max_a": 1.0,
        "iq_ma": 5.0,
        "theta_ja_c_per_w": 65.0,
        "tj_max_c": 125.0,
        "datasheet": "AMS1117-3.3 SOT-223",
    },
    "TLV75533PDBVR": {
        "category": "ldo",
        "package": "SOT23_5",
        "vin_min_v": 1.45,
        "vin_max_v": 5.5,
        "vin_abs_max_v": 6.0,
        "vout_v": 3.3,
        "v_dropout_v": 0.35,
        "iout_max_a": 0.5,
        "iq_ma": 0.025,
        "theta_ja_c_per_w": 180.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SBVS320 (TLV755P)",
    },
    # --- Synchronous Buck Converters ---
    "TPS54302DDCR": {
        "category": "buck",
        "package": "SOT23_6",
        "vin_min_v": 4.5,
        "vin_max_v": 28.0,
        "vin_abs_max_v": 30.0,
        "iout_max_a": 3.0,
        "eta_typ": 0.88,
        "theta_ja_c_per_w": 120.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLVSD88E (TPS54302)",
    },
    "TPS62130ARGTR": {
        "category": "buck",
        "package": "VQFN16",
        "vin_min_v": 3.0,
        "vin_max_v": 17.0,
        "vin_abs_max_v": 20.0,
        "iout_max_a": 3.0,
        "eta_typ": 0.90,
        "theta_ja_c_per_w": 42.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLVSAG7 (TPS62130A)",
    },
    "LMR51420XDDCR": {
        "category": "buck",
        "package": "SOT23_6",
        "vin_min_v": 4.5,
        "vin_max_v": 36.0,
        "vin_abs_max_v": 40.0,
        "iout_max_a": 2.0,
        "eta_typ": 0.88,
        "theta_ja_c_per_w": 120.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SNVSB78 (LMR51420)",
    },
    # --- MCUs & Active ICs ---
    "STM32G431CBU6": {
        "category": "ic",
        "package": "UFQFPN48",
        "vdd_min_v": 1.71,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 38.0,
        "tj_max_c": 125.0,
        "datasheet": "ST DS12589 Rev 6 (STM32G431CB)",
    },
    "STM32F103C8T6": {
        "category": "ic",
        "package": "LQFP48",
        "vdd_min_v": 2.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 55.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS5319 (STM32F103C8)",
    },
    "STM32F405VGT6": {
        "category": "ic",
        "package": "LQFP100",
        "vdd_min_v": 1.8,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 44.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS8626 (STM32F405VG)",
    },
    "ESP32-S3-WROOM-1": {
        "category": "ic",
        "package": "MODULE",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 3.6,
        "theta_ja_c_per_w": 35.0,
        "tj_max_c": 105.0,
        "datasheet": "Espressif ESP32-S3-WROOM-1",
    },
    "SN65HVD230DR": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLOS346P (SN65HVD230)",
    },
    "TCAN332DR": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLLSEQ7 (TCAN332)",
    },
    "THVD1450DR": {
        "category": "ic",
        "package": "D0008A",
        "vdd_min_v": 3.0,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLLSEZ5 (THVD1450)",
    },
    "SN65HVD75DR": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 5.5,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLLSE11 (SN65HVD75)",
    },
    "W25Q128JVSIQ": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 2.7,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "Winbond W25Q128JV Rev I",
    },
    "CP2102N-A02-GQFN24": {
        "category": "ic",
        "package": "QFN24",
        "vdd_min_v": 3.0,
        "vdd_max_v": 5.25,
        "vdd_abs_max_v": 5.8,
        "theta_ja_c_per_w": 40.0,
        "tj_max_c": 125.0,
        "datasheet": "Silicon Labs CP2102N",
    },
    "CH340C": {
        "category": "ic",
        "package": "SOIC16",
        "vdd_min_v": 3.0,
        "vdd_max_v": 5.3,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 90.0,
        "tj_max_c": 125.0,
        "datasheet": "WCH CH340C",
    },
    "LAN8720AI-CP": {
        "category": "ic",
        "package": "QFN24",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 40.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip LAN8720A",
    },
    # --- ESD / Protection / Diodes / LEDs ---
    "USBLC6-2SC6": {
        "category": "esd",
        "package": "SOT23_6",
        "vdd_min_v": 0.0,
        "vdd_max_v": 5.25,
        "vdd_abs_max_v": 6.0,
        "vrwm_v": 5.25,
        "datasheet": "ST DS5100 (USBLC6-2SC6)",
    },
    "ESD2CAN24DBZRQ1": {
        "category": "esd",
        "package": "SOT23_3",
        "vrwm_v": 24.0,
        "v_abs_max_v": 24.0,
        "datasheet": "TI SLVSF16B (ESD2CAN24-Q1)",
    },
    "TPD2E2U06DCKR": {
        "category": "esd",
        "package": "SOT23_3",
        "vrwm_v": 5.5,
        "v_abs_max_v": 5.5,
        "datasheet": "TI SLVSB89 (TPD2E2U06)",
    },
    "SMBJ24CA": {
        "category": "esd",
        "package": "SMB",
        "vrwm_v": 24.0,
        "v_abs_max_v": 24.0,
        "datasheet": "Littelfuse SMBJ24CA",
    },
    "LTST-C191KGKT": {
        "category": "led",
        "package": "LED0603",
        "vf_min_v": 1.8,
        "vf_typ_v": 2.0,
        "if_max_ma": 20.0,
        "vr_max_v": 5.0,
        "datasheet": "Lite-On DS-22-99-0160 (LTST-C191KGKT)",
    },
    # --- Crystals / Connectors ---
    "ABM8G-25.000MHZ-4Y-T3": {
        "category": "crystal",
        "package": "XTAL3225",
        "drive_level_max_uw": 100.0,
        "datasheet": "Abracon ABM8G 25 MHz",
    },
    "ABM8G-12.000MHZ-4Y-T3": {
        "category": "crystal",
        "package": "XTAL3225",
        "drive_level_max_uw": 100.0,
        "datasheet": "Abracon ABM8G 12 MHz",
    },
    "USB4110-GF-A": {
        "category": "connector",
        "package": "USBC_16P_SMD",
        "v_rated_v": 20.0,
        "i_rated_a": 3.0,
        "datasheet": "GCT USB4110-GF-A Rev A3",
    },
    "USB4105-GF-A": {
        "category": "connector",
        "package": "USBC_24P_SMD",
        "v_rated_v": 20.0,
        "i_rated_a": 3.0,
        "datasheet": "GCT USB4105-GF-A",
    },
    "1984633": {
        "category": "connector",
        "package": "PHOENIX_PT_4P",
        "v_rated_v": 200.0,
        "i_rated_a": 17.5,
        "datasheet": "Phoenix Contact PT 1,5/4-3,5-H (1984633)",
    },
    "B4B-XH-A": {
        "category": "connector",
        "package": "JST_XH_4P",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "JST XH Series (B4B-XH-A)",
    },
    "S4B-XH-A": {
        "category": "connector",
        "package": "JST_XH_4P_RA",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "JST XH Series Right-Angle (S4B-XH-A, eXH.pdf)",
    },
    "TSW-104-07-G-S": {
        "category": "connector",
        "package": "TSW1x4",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "Samtec TSW-104-07-G-S",
    },
    # --- MLCC Capacitors ---
    "C0603C104K5RACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "100nF",
        "rated_v": 50.0,
        "dielectric": "X7R",
        "datasheet": "KEMET C1002_X7R (0603 100nF 50V X7R)",
    },
    "C0603C220J5GACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "22pF",
        "rated_v": 50.0,
        "dielectric": "C0G",
        "datasheet": "KEMET C1003_C0G (0603 22pF 50V C0G)",
    },
    "C0805C106K4PACTU": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "10uF",
        "rated_v": 16.0,
        "dielectric": "X5R",
        "datasheet": "KEMET C1006_X5R (0805 10uF 16V X5R)",
    },
    "C0805C226M4PACTU": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "22uF",
        "rated_v": 16.0,
        "dielectric": "X5R",
        "datasheet": "KEMET C1006_X5R (0805 22uF 16V X5R)",
    },
    "C0603C105K4RACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "1uF",
        "rated_v": 16.0,
        "dielectric": "X7R",
        "datasheet": "KEMET C1002_X7R (0603 1uF 16V X7R)",
    },
    "C0603C475K8PACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "4.7uF",
        "rated_v": 10.0,
        "dielectric": "X5R",
        "datasheet": "KEMET C1006_X5R (0603 4.7uF 10V X5R)",
    },
    "CL31A106KBHNNNE": {
        "category": "capacitor",
        "package": "C1206",
        "capacitance": "10uF",
        "rated_v": 50.0,
        "dielectric": "X7R",
        "datasheet": "Samsung CL31A106KBHNNNE (1206 10uF 50V X7R)",
    },
    "C0805C270K5GACTU": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "27pF",
        "rated_v": 50.0,
        "dielectric": "C0G",
        "datasheet": "KEMET C1003_C0G (0805 27pF 50V C0G)",
    },
    "C2012X5R1A106K085AB": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "10uF",
        "rated_v": 10.0,
        "dielectric": "X5R",
        "datasheet": "TDK C2012X5R1A106K085AB (0805 10uF 10V X5R)",
    },
    "C2012X7R1C105K125AA": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "1uF",
        "rated_v": 16.0,
        "dielectric": "X7R",
        "datasheet": "TDK C2012X7R1C105K125AA (0805 1uF 16V X7R)",
    },
    "C2012X7R2A104K125AA": {
        "category": "capacitor",
        "package": "C0805",
        "capacitance": "100nF",
        "rated_v": 100.0,
        "dielectric": "X7R",
        "datasheet": "TDK C2012X7R2A104K125AA (0805 100nF 100V X7R)",
    },
    # --- Thick-Film Resistors ---
    "RC0603FR-0710KL": {
        "category": "resistor",
        "package": "R0603",
        "resistance_ohm": 10000.0,
        "rated_w": 0.10,
        "max_working_v": 50.0,
        "datasheet": "YAGEO RC0603 (10k 1% 0.1W)",
    },
    "RC0603FR-07120RL": {
        "category": "resistor",
        "package": "R0603",
        "resistance_ohm": 120.0,
        "rated_w": 0.10,
        "max_working_v": 50.0,
        "datasheet": "YAGEO RC0603 (120R 1% 0.1W)",
    },
    "RC0603FR-071KL": {
        "category": "resistor",
        "package": "R0603",
        "resistance_ohm": 1000.0,
        "rated_w": 0.10,
        "max_working_v": 50.0,
        "datasheet": "YAGEO RC0603 (1k 1% 0.1W)",
    },
    "RC0603FR-0722RL": {
        "category": "resistor",
        "package": "R0603",
        "resistance_ohm": 22.0,
        "rated_w": 0.10,
        "max_working_v": 50.0,
        "datasheet": "YAGEO RC0603 (22R 1% 0.1W)",
    },
    "RC0603FR-075K1L": {
        "category": "resistor",
        "package": "R0603",
        "resistance_ohm": 5100.0,
        "rated_w": 0.10,
        "max_working_v": 50.0,
        "datasheet": "YAGEO RC0603 (5.1k 1% 0.1W)",
    },
    # --- Additional Certified LDOs & Buck Regulators ---
    "LM1117IMPX-3.3": {
        "category": "ldo",
        "package": "SOT223",
        "vin_min_v": 4.75,
        "vin_max_v": 15.0,
        "vin_abs_max_v": 20.0,
        "vout_v": 3.3,
        "v_dropout_v": 1.2,
        "iout_max_a": 0.8,
        "iq_ma": 5.0,
        "theta_ja_c_per_w": 65.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SNOS412N (LM1117-3.3)",
    },
    "XC6206P332MR": {
        "category": "ldo",
        "package": "SOT23_3",
        "vin_min_v": 3.5,
        "vin_max_v": 6.0,
        "vin_abs_max_v": 6.5,
        "vout_v": 3.3,
        "v_dropout_v": 0.25,
        "iout_max_a": 0.2,
        "iq_ma": 0.001,
        "theta_ja_c_per_w": 200.0,
        "tj_max_c": 125.0,
        "datasheet": "Torex XC6206P332MR",
    },
    "MP2315GJ-Z": {
        "category": "buck",
        "package": "TSOT23_8",
        "vin_min_v": 4.5,
        "vin_max_v": 24.0,
        "vin_abs_max_v": 26.0,
        "iout_max_a": 3.0,
        "eta_typ": 0.90,
        "theta_ja_c_per_w": 105.0,
        "tj_max_c": 125.0,
        "datasheet": "MPS MP2315 Rev 1.0",
    },
    "TPS563201DDCR": {
        "category": "buck",
        "package": "SOT23_6",
        "vin_min_v": 4.5,
        "vin_max_v": 17.0,
        "vin_abs_max_v": 19.0,
        "iout_max_a": 3.0,
        "eta_typ": 0.90,
        "theta_ja_c_per_w": 120.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLVSCY5 (TPS563201)",
    },
    # --- Additional Certified MCUs, Active ICs, Isolators, Sensors & Drivers ---
    "STM32F103C8T6TR": {
        "category": "ic",
        "package": "LQFP48",
        "vdd_min_v": 2.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 55.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS5319 (STM32F103C8T6TR)",
    },
    "STM32F103CBT6": {
        "category": "ic",
        "package": "LQFP48",
        "vdd_min_v": 2.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 55.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS5319 (STM32F103CBT6)",
    },
    "STM32F405RGT6": {
        "category": "ic",
        "package": "LQFP64",
        "vdd_min_v": 1.8,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 48.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS8626 (STM32F405RGT6)",
    },
    "STM32G030F6P6": {
        "category": "ic",
        "package": "TSSOP20",
        "vdd_min_v": 2.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 95.0,
        "tj_max_c": 105.0,
        "datasheet": "ST DS12991 (STM32G030F6P6)",
    },
    "RP2040": {
        "category": "ic",
        "package": "QFN56_EP",
        "vdd_min_v": 1.05,
        "vdd_max_v": 3.63,
        "vdd_abs_max_v": 3.63,
        "theta_ja_c_per_w": 35.0,
        "tj_max_c": 105.0,
        "datasheet": "Raspberry Pi RP2040 Datasheet",
    },
    "ESP32-C3-MINI-1": {
        "category": "ic",
        "package": "ESP32_C3_MINI_1",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 3.6,
        "theta_ja_c_per_w": 40.0,
        "tj_max_c": 105.0,
        "datasheet": "Espressif ESP32-C3-MINI-1",
    },
    "ADS1115IDGSR": {
        "category": "ic",
        "package": "VSSOP10",
        "vdd_min_v": 2.0,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 5.5,
        "theta_ja_c_per_w": 165.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SBAS444D (ADS1115)",
    },
    "ADUM1201ARZ": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 2.7,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "ADI ADuM1201 Rev K",
    },
    "AT24C256C-SSHL-T": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 1.7,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.25,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip AT24C256C",
    },
    "B0505S-1WR3": {
        "category": "ic",
        "package": "SIP4_ISO",
        "vdd_min_v": 4.5,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 9.0,
        "theta_ja_c_per_w": 90.0,
        "tj_max_c": 105.0,
        "datasheet": "Mornsun B0505S-1WR3",
    },
    "BME280": {
        "category": "ic",
        "package": "LGA8_2525",
        "vdd_min_v": 1.71,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.25,
        "theta_ja_c_per_w": 150.0,
        "tj_max_c": 85.0,
        "datasheet": "Bosch BST-BME280-DS002",
    },
    "BQ24074RGTR": {
        "category": "ic",
        "package": "VQFN16_EP",
        "vdd_min_v": 4.35,
        "vdd_max_v": 10.2,
        "vdd_abs_max_v": 28.0,
        "theta_ja_c_per_w": 44.5,
        "tj_max_c": 125.0,
        "datasheet": "TI SLUS810L (BQ24074)",
    },
    "DS3231SN": {
        "category": "ic",
        "package": "SOIC16_WIDE",
        "vdd_min_v": 2.3,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.5,
        "theta_ja_c_per_w": 73.0,
        "tj_max_c": 125.0,
        "datasheet": "ADI DS3231 Rev 10",
    },
    "FT232RL": {
        "category": "ic",
        "package": "SSOP28",
        "vdd_min_v": 1.8,
        "vdd_max_v": 5.25,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 90.0,
        "tj_max_c": 125.0,
        "datasheet": "FTDI DS_FT232R",
    },
    "INA219AIDCNR": {
        "category": "ic",
        "package": "SOT23_8",
        "vdd_min_v": 3.0,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 180.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SBOS448G (INA219)",
    },
    "ISO1042DWVR": {
        "category": "ic",
        "package": "SOIC8_WIDE",
        "vdd_min_v": 1.71,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 112.0,
        "tj_max_c": 150.0,
        "datasheet": "TI SLLSF20 (ISO1042)",
    },
    "LM358DR": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 3.0,
        "vdd_max_v": 32.0,
        "vdd_abs_max_v": 36.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLOS068 (LM358)",
    },
    "MAX3232ESE": {
        "category": "ic",
        "package": "SOIC16",
        "vdd_min_v": 3.0,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 90.0,
        "tj_max_c": 125.0,
        "datasheet": "ADI MAX3232",
    },
    "MCP2515-I_SO": {
        "category": "ic",
        "package": "SOIC18_WIDE",
        "vdd_min_v": 2.7,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 85.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip DS20001801 (MCP2515)",
    },
    "MCP6002T-I_SN": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 1.8,
        "vdd_max_v": 6.0,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip DS21733 (MCP6002)",
    },
    "OPA2333AIDR": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 1.8,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SBOS351 (OPA2333)",
    },
    "REF3030AIDBZR": {
        "category": "ic",
        "package": "SOT23_3",
        "vdd_min_v": 3.05,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 7.0,
        "theta_ja_c_per_w": 200.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SBVS032 (REF3030)",
    },
    "TMP117AIDRVR": {
        "category": "ic",
        "package": "WSON6_EP",
        "vdd_min_v": 1.8,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.0,
        "theta_ja_c_per_w": 118.0,
        "tj_max_c": 150.0,
        "datasheet": "TI SNOSDA8 (TMP117)",
    },
    "TP4056": {
        "category": "ic",
        "package": "ESOP8_EP",
        "vdd_min_v": 4.0,
        "vdd_max_v": 8.0,
        "vdd_abs_max_v": 10.0,
        "theta_ja_c_per_w": 55.0,
        "tj_max_c": 125.0,
        "datasheet": "NanJing Top Power TP4056",
    },
    "UCC27517DBVR": {
        "category": "ic",
        "package": "SOT23_5",
        "vdd_min_v": 4.5,
        "vdd_max_v": 18.0,
        "vdd_abs_max_v": 20.0,
        "theta_ja_c_per_w": 180.0,
        "tj_max_c": 150.0,
        "datasheet": "TI SLUSAY4 (UCC27517)",
    },
    "W25Q64JVSSIQ": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 2.7,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "Winbond W25Q64JV",
    },
    "TL431AIDBZR": {
        "category": "shunt_ref",
        "package": "SOT23_3",
        "vka_max_v": 36.0,
        "ika_max_ma": 100.0,
        "theta_ja_c_per_w": 200.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SLVS543 (TL431A)",
    },
    "PC817X1NSZ0F": {
        "category": "optocoupler",
        "package": "OPTO4_300MIL",
        "vceo_max_v": 80.0,
        "if_max_ma": 50.0,
        "isolation_vrms": 5000.0,
        "datasheet": "Sharp PC817X Series",
    },
    # --- Additional Certified Diodes, ESD, MOSFETs, Inductors & Ferrite Beads ---
    "1N4148WS": {
        "category": "diode",
        "package": "SOD323",
        "vrrm_v": 75.0,
        "if_max_a": 0.15,
        "vf_typ_v": 0.85,
        "datasheet": "Diodes Inc. DS30097 (1N4148WS)",
    },
    "BAT54S": {
        "category": "diode",
        "package": "SOT23_3",
        "vrrm_v": 30.0,
        "if_max_a": 0.20,
        "vf_typ_v": 0.40,
        "datasheet": "Nexperia BAT54S",
    },
    "SS14": {
        "category": "diode",
        "package": "SMA_DO214AC",
        "vrrm_v": 40.0,
        "if_max_a": 1.0,
        "vf_typ_v": 0.50,
        "datasheet": "Vishay SS14",
    },
    "SS34": {
        "category": "diode",
        "package": "SMA_DO214AC",
        "vrrm_v": 40.0,
        "if_max_a": 3.0,
        "vf_typ_v": 0.50,
        "datasheet": "Vishay SS34",
    },
    "PESD5V0S1UL": {
        "category": "esd",
        "package": "SOD882",
        "vrwm_v": 5.0,
        "v_abs_max_v": 5.0,
        "datasheet": "Nexperia PESD5V0S1UL",
    },
    "PRTR5V0U2X": {
        "category": "esd",
        "package": "SOT143B",
        "vdd_min_v": 0.0,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 5.5,
        "vrwm_v": 5.5,
        "datasheet": "Nexperia PRTR5V0U2X",
    },
    "AO3400A": {
        "category": "mosfet",
        "package": "SOT23_3",
        "vds_max_v": 30.0,
        "vgs_max_v": 12.0,
        "id_max_a": 5.7,
        "rds_on_ohm": 0.032,
        "theta_ja_c_per_w": 125.0,
        "tj_max_c": 150.0,
        "datasheet": "Alpha & Omega AO3400A",
    },
    "AO3401A": {
        "category": "mosfet",
        "package": "SOT23_3",
        "vds_max_v": 30.0,
        "vgs_max_v": 12.0,
        "id_max_a": 4.0,
        "rds_on_ohm": 0.050,
        "theta_ja_c_per_w": 125.0,
        "tj_max_c": 150.0,
        "datasheet": "Alpha & Omega AO3401A",
    },
    "SI2302CDS": {
        "category": "mosfet",
        "package": "SOT23_3",
        "vds_max_v": 20.0,
        "vgs_max_v": 8.0,
        "id_max_a": 2.9,
        "rds_on_ohm": 0.060,
        "theta_ja_c_per_w": 175.0,
        "tj_max_c": 150.0,
        "datasheet": "Vishay Si2302CDS",
    },
    "NR4018T2R2M": {
        "category": "inductor",
        "package": "IND4040",
        "inductance_uh": 2.2,
        "i_sat_a": 2.7,
        "i_rms_a": 2.2,
        "dcr_ohm": 0.060,
        "datasheet": "Taiyo Yuden NR4018T2R2M",
    },
    "NR4018T4R7M": {
        "category": "inductor",
        "package": "IND4040",
        "inductance_uh": 4.7,
        "i_sat_a": 2.0,
        "i_rms_a": 1.7,
        "dcr_ohm": 0.090,
        "datasheet": "Taiyo Yuden NR4018T4R7M",
    },
    "NR5040T100M": {
        "category": "inductor",
        "package": "IND5050",
        "inductance_uh": 10.0,
        "i_sat_a": 2.35,
        "i_rms_a": 2.1,
        "dcr_ohm": 0.064,
        "datasheet": "Taiyo Yuden NR5040T100M",
    },
    "NR6045T100M": {
        "category": "inductor",
        "package": "IND6060",
        "inductance_uh": 10.0,
        "i_sat_a": 2.5,
        "i_rms_a": 2.4,
        "dcr_ohm": 0.062,
        "datasheet": "Taiyo Yuden NR6045T100M",
    },
    "BLM18PG121SN1D": {
        "category": "ferrite_bead",
        "package": "FB0603",
        "i_rated_a": 2.0,
        "dcr_ohm": 0.050,
        "datasheet": "Murata BLM18PG121SN1D (120R@100MHz 2A)",
    },
    # --- Additional Certified LEDs, Crystals, Switches & Connectors ---
    "LTST-C191KRKT": {
        "category": "led",
        "package": "LED0603",
        "vf_min_v": 1.8,
        "vf_typ_v": 2.0,
        "if_max_ma": 20.0,
        "vr_max_v": 5.0,
        "datasheet": "Lite-On LTST-C191KRKT (Red)",
    },
    "LTST-C191KSKT": {
        "category": "led",
        "package": "LED0603",
        "vf_min_v": 1.8,
        "vf_typ_v": 2.0,
        "if_max_ma": 20.0,
        "vr_max_v": 5.0,
        "datasheet": "Lite-On LTST-C191KSKT (Yellow)",
    },
    "LTST-C191TBKT": {
        "category": "led",
        "package": "LED0603",
        "vf_min_v": 2.8,
        "vf_typ_v": 3.2,
        "if_max_ma": 20.0,
        "vr_max_v": 5.0,
        "datasheet": "Lite-On LTST-C191TBKT (Blue)",
    },
    "ABM8G-16.000MHZ-4Y-T3": {
        "category": "crystal",
        "package": "XTAL3225",
        "drive_level_max_uw": 100.0,
        "datasheet": "Abracon ABM8G 16 MHz",
    },
    "ABM8G-8.000MHZ-4Y-T3": {
        "category": "crystal",
        "package": "XTAL3225",
        "drive_level_max_uw": 100.0,
        "datasheet": "Abracon ABM8G 8 MHz",
    },
    "ABS07-32.768KHZ-T": {
        "category": "crystal",
        "package": "XTAL3215",
        "drive_level_max_uw": 0.5,
        "datasheet": "Abracon ABS07 32.768 kHz",
    },
    "PTS645SM43SMTR92LFS": {
        "category": "switch",
        "package": "TACT_6X6_SMD",
        "v_rated_v": 12.0,
        "i_rated_a": 0.05,
        "datasheet": "C&K PTS645 Series (12VDC 50mA)",
    },
    "1984617": {
        "category": "connector",
        "package": "PHOENIX_PT_2P",
        "v_rated_v": 200.0,
        "i_rated_a": 17.5,
        "datasheet": "Phoenix Contact PT 1,5/2-3,5-H (1984617)",
    },
    "1984620": {
        "category": "connector",
        "package": "PHOENIX_PT_3P",
        "v_rated_v": 200.0,
        "i_rated_a": 17.5,
        "datasheet": "Phoenix Contact PT 1,5/3-3,5-H (1984620)",
    },
    "1984646": {
        "category": "connector",
        "package": "PHOENIX_PT_5P",
        "v_rated_v": 200.0,
        "i_rated_a": 17.5,
        "datasheet": "Phoenix Contact PT 1,5/5-3,5-H (1984646)",
    },
    "1984659": {
        "category": "connector",
        "package": "PHOENIX_PT_6P",
        "v_rated_v": 200.0,
        "i_rated_a": 17.5,
        "datasheet": "Phoenix Contact PT 1,5/6-3,5-H (1984659)",
    },
    "B2B-XH-A": {
        "category": "connector",
        "package": "JST_XH_2P",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "JST XH Series (B2B-XH-A)",
    },
    "B3B-XH-A": {
        "category": "connector",
        "package": "JST_XH_3P",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "JST XH Series (B3B-XH-A)",
    },
    "B6B-XH-A": {
        "category": "connector",
        "package": "JST_XH_6P",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "JST XH Series (B6B-XH-A)",
    },
    "TSW-102-07-G-S": {
        "category": "connector",
        "package": "TSW1x2",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "Samtec TSW-102-07-G-S",
    },
    "TSW-103-07-G-S": {
        "category": "connector",
        "package": "TSW1x3",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "Samtec TSW-103-07-G-S",
    },
    "TSW-106-07-G-S": {
        "category": "connector",
        "package": "TSW1x6",
        "v_rated_v": 250.0,
        "i_rated_a": 3.0,
        "datasheet": "Samtec TSW-106-07-G-S",
    },
    "DM3AT-SF-PEJM5": {
        "category": "connector",
        "package": "MICROSD_DM3AT",
        "v_rated_v": 125.0,
        "i_rated_a": 0.5,
        "datasheet": "Hirose DM3AT-SF-PEJM5",
    },
    "HR911105A": {
        "category": "connector",
        "package": "RJ45_MAG_14P",
        "v_rated_v": 125.0,
        "i_rated_a": 0.35,
        "isolation_vrms": 1500.0,
        "datasheet": "HanRun HR911105A",
    },
    "PJ-002A": {
        "category": "connector",
        "package": "DC_JACK_PJ002A",
        "v_rated_v": 24.0,
        "i_rated_a": 2.5,
        "datasheet": "CUI Devices PJ-002A",
    },
    # --- Additional Certified MLCC Capacitors ---
    "C0402C104K4RACTU": {
        "category": "capacitor",
        "package": "C0402",
        "capacitance": "100nF",
        "rated_v": 16.0,
        "dielectric": "X7R",
        "datasheet": "KEMET C0402C104K4RACTU (0402 100nF 16V X7R)",
    },
    "C0402C105K8PACTU": {
        "category": "capacitor",
        "package": "C0402",
        "capacitance": "1uF",
        "rated_v": 10.0,
        "dielectric": "X5R",
        "datasheet": "KEMET C0402C105K8PACTU (0402 1uF 10V X5R)",
    },
    "C0603C100J5GACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "10pF",
        "rated_v": 50.0,
        "dielectric": "C0G",
        "datasheet": "KEMET C0603C100J5GACTU (0603 10pF 50V C0G)",
    },
    "C0603C101J5GACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "100pF",
        "rated_v": 50.0,
        "dielectric": "C0G",
        "datasheet": "KEMET C0603C101J5GACTU (0603 100pF 50V C0G)",
    },
    "C0603C102K5RACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "1nF",
        "rated_v": 50.0,
        "dielectric": "X7R",
        "datasheet": "KEMET C0603C102K5RACTU (0603 1nF 50V X7R)",
    },
    "C0603C103K5RACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "10nF",
        "rated_v": 50.0,
        "dielectric": "X7R",
        "datasheet": "KEMET C0603C103K5RACTU (0603 10nF 50V X7R)",
    },
    "C0603C180J5GACTU": {
        "category": "capacitor",
        "package": "C0603",
        "capacitance": "18pF",
        "rated_v": 50.0,
        "dielectric": "C0G",
        "datasheet": "KEMET C0603C180J5GACTU (0603 18pF 50V C0G)",
    },
    "CL05A106MQ5NUNC": {
        "category": "capacitor",
        "package": "C0402",
        "capacitance": "10uF",
        "rated_v": 6.3,
        "dielectric": "X5R",
        "datasheet": "Samsung CL05A106MQ5NUNC (0402 10uF 6.3V X5R)",
    },
    "CL31A226KAHNNNE": {
        "category": "capacitor",
        "package": "C1206",
        "capacitance": "22uF",
        "rated_v": 25.0,
        "dielectric": "X5R",
        "datasheet": "Samsung CL31A226KAHNNNE (1206 22uF 25V X5R)",
    },
    # --- Additional Certified Thick-Film Resistors (YAGEO RC0402 & RC0603) ---
    "RC0402FR-07100KL": {"category": "resistor", "package": "R0402", "resistance_ohm": 100000.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (100k 1% 0.0625W)"},
    "RC0402FR-0710KL": {"category": "resistor", "package": "R0402", "resistance_ohm": 10000.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (10k 1% 0.0625W)"},
    "RC0402FR-071KL": {"category": "resistor", "package": "R0402", "resistance_ohm": 1000.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (1k 1% 0.0625W)"},
    "RC0402FR-0722RL": {"category": "resistor", "package": "R0402", "resistance_ohm": 22.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (22R 1% 0.0625W)"},
    "RC0402FR-074K7L": {"category": "resistor", "package": "R0402", "resistance_ohm": 4700.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (4.7k 1% 0.0625W)"},
    "RC0402FR-075K1L": {"category": "resistor", "package": "R0402", "resistance_ohm": 5100.0, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 (5.1k 1% 0.0625W)"},
    "RC0402JR-070RL": {"category": "resistor", "package": "R0402", "resistance_ohm": 0.05, "rated_w": 0.0625, "max_working_v": 50.0, "datasheet": "YAGEO RC0402 0R Jumper (<=50mR, 1A max)"},
    "RC0603FR-07100KL": {"category": "resistor", "package": "R0603", "resistance_ohm": 100000.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (100k 1% 0.1W)"},
    "RC0603FR-07100RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 100.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (100R 1% 0.1W)"},
    "RC0603FR-0710RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 10.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (10R 1% 0.1W)"},
    "RC0603FR-071ML": {"category": "resistor", "package": "R0603", "resistance_ohm": 1000000.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (1M 1% 0.1W)"},
    "RC0603FR-0722KL": {"category": "resistor", "package": "R0603", "resistance_ohm": 22000.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (22k 1% 0.1W)"},
    "RC0603FR-072K2L": {"category": "resistor", "package": "R0603", "resistance_ohm": 2200.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (2.2k 1% 0.1W)"},
    "RC0603FR-07330RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 330.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (330R 1% 0.1W)"},
    "RC0603FR-07470RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 470.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (470R 1% 0.1W)"},
    "RC0603FR-0747KL": {"category": "resistor", "package": "R0603", "resistance_ohm": 47000.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (47k 1% 0.1W)"},
    "RC0603FR-0747RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 47.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (47R 1% 0.1W)"},
    "RC0603FR-074K7L": {"category": "resistor", "package": "R0603", "resistance_ohm": 4700.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (4.7k 1% 0.1W)"},
    "RC0603FR-0712K1L": {"category": "resistor", "package": "R0603", "resistance_ohm": 12100.0, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 (12.1k 1% 0.1W)"},
    "RC0603JR-070RL": {"category": "resistor", "package": "R0603", "resistance_ohm": 0.05, "rated_w": 0.10, "max_working_v": 75.0, "datasheet": "YAGEO RC0603 0R Jumper (<=50mR, 1A max)"},
    # --- SBC / Linux Compute Certified COTS ICs & Oscillators ---
    "AP2112K-1.8TRG1": {
        "category": "ldo",
        "package": "SOT23_5",
        "vin_min_v": 2.5,
        "vin_max_v": 6.0,
        "vin_abs_max_v": 6.5,
        "vout_v": 1.8,
        "v_dropout_v": 0.4,
        "iout_max_a": 0.6,
        "iq_ma": 0.055,
        "theta_ja_c_per_w": 180.0,
        "tj_max_c": 125.0,
        "datasheet": "Diodes Inc. DS39724 (AP2112K-1.8)",
    },
    "PCF85063AT": {
        "category": "ic",
        "package": "SOIC8",
        "vdd_min_v": 1.8,
        "vdd_max_v": 5.5,
        "vdd_abs_max_v": 6.5,
        "theta_ja_c_per_w": 110.0,
        "tj_max_c": 125.0,
        "datasheet": "NXP PCF85063A Rev 7 (SOIC-8 I2C RTC)",
    },
    "DP83848IVV": {
        "category": "ic",
        "package": "LQFP48",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 55.0,
        "tj_max_c": 125.0,
        "datasheet": "TI SNLS266E (DP83848I LQFP-48 RMII PHY)",
    },
    "USB2514BI-AEZG-TR": {
        "category": "ic",
        "package": "QFN36_EP",
        "vdd_min_v": 3.0,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 36.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip DS00001692C (USB2514B 4-Port USB 2.0 Hub)",
    },
    "DSC1001-50M": {
        "category": "ic",
        "package": "OSC3225",
        "vdd_min_v": 1.8,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 120.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip DS20005529B (DSC1001 50MHz MEMS Oscillator)",
    },
    "DSC1001-54M": {
        "category": "ic",
        "package": "OSC3225",
        "vdd_min_v": 1.8,
        "vdd_max_v": 3.6,
        "vdd_abs_max_v": 4.0,
        "theta_ja_c_per_w": 120.0,
        "tj_max_c": 125.0,
        "datasheet": "Microchip DS20005529B (DSC1001 54MHz MEMS Oscillator)",
    },
}


def copper_resistivity(temp_c: float) -> float:
    """Return annealed copper resistivity in ohm*m at temp_c (°C)."""
    return RHO_CU_20C * (1.0 + ALPHA_CU * (temp_c - 20.0))


def ipc2152_i_max(width_um: float, copper_um: float, delta_t_c: float, *, outer: bool) -> float:
    """Conservative IPC-2152 still-air ampacity (A) for a rectangular copper trace."""
    if width_um <= 0 or copper_um <= 0 or delta_t_c <= 0:
        return 0.0
    a_mil2 = (width_um / 25.4) * (copper_um / 25.4)
    k = IPC2152_K_OUTER if outer else IPC2152_K_INNER
    return k * (delta_t_c ** IPC2152_B) * (a_mil2 ** IPC2152_C)


def ipc2152_delta_t(width_um: float, copper_um: float, current_a: float, *, outer: bool) -> float:
    """Estimated steady-state trace temperature rise (°C) by inverted IPC-2152 curve."""
    if current_a <= 0:
        return 0.0
    if width_um <= 0 or copper_um <= 0:
        return math.inf
    a_mil2 = (width_um / 25.4) * (copper_um / 25.4)
    k = IPC2152_K_OUTER if outer else IPC2152_K_INNER
    denom = k * (a_mil2 ** IPC2152_C)
    return (current_a / denom) ** (1.0 / IPC2152_B)


def via_barrel_area_m2(finished_um: float, plate_um: float) -> float:
    """Cross-sectional copper area (m^2) of a cylindrical plated via barrel."""
    return math.pi * (plate_um * 1e-6) * ((finished_um + plate_um) * 1e-6)


def via_ampacity(finished_um: float, plate_um: float, delta_t_c: float) -> float:
    """Conservative IPC-2152 ampacity (A) of a plated via barrel (inner-layer k)."""
    a_mil2 = (math.pi * plate_um * (finished_um + plate_um)) / (25.4 * 25.4)
    return IPC2152_K_INNER * (delta_t_c ** IPC2152_B) * (a_mil2 ** IPC2152_C)


def _board_thickness_um(design: dict[str, Any], first: int | None = None, last: int | None = None) -> float:
    board = design["board"]
    cu = board.get("copper") or [35, 35]
    diel = board.get("dielectric") or [1530]
    n = len(cu)
    if first is None or last is None or (first <= 1 and last >= n):
        lam = design.get("laminate") or {}
        if isinstance(lam.get("nominal_board_um"), (int, float)) and lam["nominal_board_um"] > 0:
            return float(lam["nominal_board_um"])
        return float(sum(cu) + sum(diel))
    lo = max(1, min(first, last))
    hi = min(n, max(first, last))
    return float(sum(cu[lo - 1 : hi]) + sum(diel[lo - 1 : hi - 1]))


def _segment_width_um(route: dict[str, Any], seg_idx: int, board: dict[str, Any]) -> float:
    net = str(route.get("net") or "")
    rw = route.get("width_um")
    if isinstance(rw, dict):
        val = rw.get(str(seg_idx), rw.get(seg_idx))
        if isinstance(val, (int, float)) and val > 0:
            return float(val)
    elif isinstance(rw, list) and seg_idx < len(rw) and isinstance(rw[seg_idx], (int, float)) and rw[seg_idx] > 0:
        return float(rw[seg_idx])
    elif isinstance(rw, (int, float)) and rw > 0:
        return float(rw)
    for dp in board.get("diff_pairs") or []:
        if net in (dp.get("nets") or []) and isinstance(dp.get("width_um"), (int, float)):
            return float(dp["width_um"])
    rules_w = ((board.get("rules") or {}).get("width_um") or {}).get(net)
    if isinstance(rules_w, (int, float)) and rules_w > 0:
        return float(rules_w)
    return float(board.get("line") or 150)


def _part_pad_coords(part: dict[str, Any], n_layers: int) -> dict[str, tuple[float, float, int, str, str]]:
    """Return pin_id -> (x_um, y_um, layer, pin_name, pin_role) in board coords."""
    ax, ay = float(part["at"][0]), float(part["at"][1])
    rot = int(part.get("rot", 0)) % 360
    bottom = bool(part.get("bottom", False))
    layer = n_layers if bottom else 1
    out: dict[str, tuple[float, float, int, str, str]] = {}
    for site in (part.get("package") or {}).get("sites") or []:
        pid, pname, prole, (u, v), _ = site[0], site[1], site[2], site[3], site[4]
        ux = -float(u) if bottom else float(u)
        vy = float(v)
        for _ in range(rot // 90):
            ux, vy = -vy, ux
        out[str(pid)] = (ax + ux, ay + vy, layer, str(pname), str(prole))
    return out


def _resolve_rail_voltages(
    design: dict[str, Any],
    op: dict[str, Any],
    ratings: dict[str, dict[str, Any]],
) -> tuple[dict[str, float], dict[str, str]]:
    """Resolve known rail voltages strictly from operating_conditions + explicit design declarations."""
    voltages: dict[str, float] = {}
    sources: dict[str, str] = {}
    board = design["board"]
    gnd = board.get("ground")
    if isinstance(gnd, str) and gnd:
        voltages[gnd] = 0.0
        sources[gnd] = "board_ground"

    # 1. Explicit source(XV) roles in design.source.composition
    comp = (design.get("source") or {}).get("composition") or {}
    for inst in comp.get("instances") or []:
        roles = inst.get("roles") or {}
        bind = inst.get("bind") or {}
        for pin_name, role in roles.items():
            m = re.fullmatch(r"source\(\s*([0-9]+(?:\.[0-9]+)?)\s*[Vv]\s*\)", str(role))
            if m and pin_name in bind and bind[pin_name] != "-":
                net = str(bind[pin_name])
                if net not in voltages:
                    voltages[net] = float(m.group(1))
                    sources[net] = f"declared_role:{inst.get('id')}.{pin_name}"

    # 2. Certified regulator fixed output voltage (e.g., AP2112K-3.3 -> VOUT net = 3.3V)
    for part in board.get("parts") or []:
        mpn = str(part.get("mpn") or "")
        spec = ratings.get(mpn)
        if not spec or spec.get("category") != "ldo" or "vout_v" not in spec:
            continue
        bind = part.get("bind") or {}
        for site in (part.get("package") or {}).get("sites") or []:
            pid, pname, prole = str(site[0]), str(site[1]).upper(), str(site[2]).lower()
            if (pname in ("VOUT", "OUT") or prole == "source") and pid in bind:
                net = str(bind[pid])
                if net and net not in voltages:
                    voltages[net] = float(spec["vout_v"])
                    sources[net] = f"regulator_spec:{part['id']}({mpn})"

    # 3. Caller-supplied operating_conditions.rail_voltages_v (highest priority)
    for net, val in (op.get("rail_voltages_v") or {}).items():
        if isinstance(val, (int, float)):
            voltages[str(net)] = float(val)
            sources[str(net)] = "operating_conditions"

    return voltages, sources


def _identify_power_nets(
    design: dict[str, Any],
    rail_voltages: dict[str, float],
    rail_currents_ma: dict[str, float],
) -> list[str]:
    board = design["board"]
    nets: set[str] = set()
    if board.get("ground"):
        nets.add(str(board["ground"]))
    for net in (board.get("planes") or {}).values():
        nets.add(str(net))
    for path in ((board.get("rules") or {}).get("power") or {}).get("paths") or []:
        if path.get("net"):
            nets.add(str(path["net"]))
    for net in rail_voltages:
        nets.add(str(net))
    for net in rail_currents_ma:
        nets.add(str(net))
    for part in board.get("parts") or []:
        bind = part.get("bind") or {}
        for site in (part.get("package") or {}).get("sites") or []:
            pid, pname, prole = str(site[0]), str(site[1]).upper(), str(site[2]).lower()
            if prole in ("power", "power_in", "source", "ground", "ground_in") or re.fullmatch(
                r"VCC|VDD\d*|VDDA|VIN|VOUT|VBUS\d*|VBAT|GND\d*|VSS\d*|VSSA", pname
            ):
                if pid in bind:
                    nets.add(str(bind[pid]))
    return sorted(nets)


def _solve_linear_system(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Solve Ax = b using Gaussian elimination with partial pivoting (zero external deps)."""
    n = len(b)
    if n == 0:
        return []
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-18:
            return None
        if piv != col:
            m[col], m[piv] = m[piv], m[col]
        diag = m[col][col]
        for j in range(col, n + 1):
            m[col][j] /= diag
        for r in range(n):
            if r == col:
                continue
            factor = m[r][col]
            if abs(factor) < 1e-18:
                continue
            for j in range(col, n + 1):
                m[r][j] -= factor * m[col][j]
    return [m[i][n] for i in range(n)]


def _effective_two_terminal_resistance(
    n_nodes: int,
    edges: list[tuple[int, int, float]],
    src_nodes: list[int],
    dst_nodes: list[int],
    *,
    load_groups: list[list[int]] | None = None,
    seg_edge_count: int = 0,
) -> tuple[float | None, list[float]]:
    """Exact Kirchhoff nodal DC resistance & per-segment branch current fractions."""
    seg_fracs = [0.0] * seg_edge_count
    if n_nodes < 2 or not edges or not src_nodes or not dst_nodes:
        return None, seg_fracs
    src_set = set(src_nodes)
    dst_set = [d for d in dst_nodes if d not in src_set]
    if not dst_set:
        return 0.0, seg_fracs

    # Restrict to connected component reachable from src_set
    adj: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for u, v, r in edges:
        if u == v or r <= 0:
            continue
        g = 1.0 / r
        adj[u].append((v, g))
        adj[v].append((u, g))

    visited: set[int] = set(src_set)
    stack = list(src_set)
    while stack:
        cur = stack.pop()
        for nxt, _ in adj[cur]:
            if nxt not in visited:
                visited.add(nxt)
                stack.append(nxt)

    free_nodes = sorted(u for u in visited if u not in src_set)
    active_dst = [d for d in dst_set if d in visited]
    if not free_nodes or not active_dst:
        return None, seg_fracs
    idx = {u: i for i, u in enumerate(free_nodes)}
    nf = len(free_nodes)
    gmat = [[0.0] * nf for _ in range(nf)]
    for u in free_nodes:
        iu = idx[u]
        diag = 0.0
        for v, g in adj[u]:
            diag += g
            if v in idx:
                gmat[iu][idx[v]] -= g
        gmat[iu][iu] += diag

    # Build physically realistic injection scenarios:
    # When multiple active IC load pins share a rail (e.g. SoC + DRAM + PHY + RTC on GND/3V3),
    # distribute total rail current across active load pins (proportional to parallel pins per IC),
    # so tiny auxiliary ICs like an RTC are not injected with the entire board's SoC current, while
    # any shared trunk or single-pin source/load bottleneck still carries 100% of total rail current.
    scenarios: list[list[int]] = []
    if load_groups:
        combined: list[int] = []
        for grp in load_groups:
            for d in grp:
                if d in idx:
                    combined.append(d)
        if combined:
            scenarios.append(combined)
    if not scenarios:
        scenarios = [[d] for d in active_dst]

    worst_r = 0.0
    solved_any = False
    for grp in scenarios:
        rhs = [0.0] * nf
        share = 1.0 / len(grp)
        for d in grp:
            rhs[idx[d]] += share
        sol = _solve_linear_system(gmat, rhs)
        if sol is None:
            continue
        solved_any = True
        v_avg = sum(sol[idx[d]] for d in grp) / len(grp)
        worst_r = max(worst_r, v_avg)
        for ei in range(seg_edge_count):
            u, v, r_seg = edges[ei]
            if r_seg <= 0 or (u not in visited and v not in visited):
                continue
            vu = 0.0 if u in src_set else (sol[idx[u]] if u in idx else 0.0)
            vv = 0.0 if v in src_set else (sol[idx[v]] if v in idx else 0.0)
            frac = abs(vu - vv) / r_seg
            if frac > seg_fracs[ei]:
                seg_fracs[ei] = min(frac, 1.0)
    return (worst_r if solved_any else None), seg_fracs


def _compute_net_dc_network(
    net: str,
    route: dict[str, Any] | None,
    design: dict[str, Any],
    temp_c: float,
    ratings: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute exact copper DC resistance network (traces + vias + parallel plane) for one net."""
    board = design["board"]
    cu = board.get("copper") or [35, 35]
    n_layers = len(cu)
    rho = copper_resistivity(temp_c)

    planes = {int(k): str(v) for k, v in (board.get("planes") or {}).items()}
    plane_layers = sorted(l for l, pname in planes.items() if pname == net)
    plane_sheet_r: float | None = None
    if plane_layers:
        inv_r_sq = sum((cu[pl - 1] * 1e-6) / rho for pl in plane_layers)
        plane_sheet_r = 1.0 / inv_r_sq if inv_r_sq > 0 else None

    # Inner-layer solid copper PowerZones assigned to this net (e.g. L4 multi-rail zones)
    net_zones: list[dict[str, Any]] = []
    for z in board.get("zones") or []:
        if str(z.get("net") or "") == net:
            zl = int(z.get("layer", 0))
            lo = z.get("lo") or [0, 0]
            hi = z.get("hi") or [0, 0]
            if 1 <= zl <= n_layers and hi[0] > lo[0] and hi[1] > lo[1]:
                net_zones.append(
                    {
                        "layer": zl,
                        "lo": (float(lo[0]), float(lo[1])),
                        "hi": (float(hi[0]), float(hi[1])),
                        "sheet_r": rho / (float(cu[zl - 1]) * 1e-6),
                    }
                )
    zone_taps: list[list[tuple[int, float, float, float]]] = [[] for _ in net_zones]

    lines = (route or {}).get("lines") or []
    vias = (route or {}).get("vias") or []

    # Build nodal graph
    node_id: dict[tuple[int, int, int], int] = {}
    coords: list[tuple[int, int, int]] = []

    def get_node(x: float, y: float, layer: int) -> int:
        key = (round(x), round(y), int(layer))
        nid = node_id.get(key)
        if nid is None:
            nid = len(coords)
            node_id[key] = nid
            coords.append(key)
        return nid

    edges: list[tuple[int, int, float]] = []
    total_len_mm = 0.0
    total_seg_r_ohm = 0.0
    min_width_um: float | None = None
    seg_details: list[dict[str, Any]] = []

    for i, seg in enumerate(lines):
        a, b, layer = seg[0], seg[1], int(seg[2])
        length_um = math.hypot(b[0] - a[0], b[1] - a[1])
        if length_um <= 1e-6:
            continue
        w_um = _segment_width_um(route, i, board)
        t_um = float(cu[layer - 1])
        r_seg = rho * (length_um * 1e-6) / ((w_um * 1e-6) * (t_um * 1e-6))
        u = get_node(a[0], a[1], layer)
        v = get_node(b[0], b[1], layer)
        edges.append((u, v, r_seg))
        total_len_mm += length_um * 1e-3
        total_seg_r_ohm += r_seg
        min_width_um = w_um if min_width_um is None else min(min_width_um, w_um)
        seg_details.append(
            {
                "edge": i,
                "layer": layer,
                "outer": layer in (1, n_layers),
                "length_mm": length_um * 1e-3,
                "width_um": w_um,
                "copper_um": t_um,
                "r_ohm": r_seg,
            }
        )

    # Via barrel resistances
    seg_edge_count = len(edges)
    via_r_list: list[float] = []
    plane_taps: list[tuple[int, float, float, float]] = []  # (plane_node, x_um, y_um, r_contact_um)
    for via in vias:
        vx, vy = float(via["at"][0]), float(via["at"][1])
        first = int(via.get("first", 1))
        last = int(via.get("last", n_layers))
        d_fin = float(via.get("finished") or 250.0)
        plate = float(via.get("plate") or 25.0)
        h_um = _board_thickness_um(design, first, last)
        r_via = rho * (h_um * 1e-6) / via_barrel_area_m2(d_fin, plate)
        via_r_list.append(r_via)

        # Connect outer/signal endpoints present at (vx, vy) through via span
        hit_zone_layers: list[int] = []
        r_contact = max(d_fin / 2.0 + plate, 150.0)
        for zi, zn in enumerate(net_zones):
            zl = zn["layer"]
            if (
                first <= zl <= last
                and zn["lo"][0] - r_contact <= vx <= zn["hi"][0] + r_contact
                and zn["lo"][1] - r_contact <= vy <= zn["hi"][1] + r_contact
            ):
                hit_zone_layers.append(zl)
                zone_taps[zi].append((get_node(vx, vy, zl), vx, vy, r_contact))

        span_layers = sorted(
            set([first, last] + [pl for pl in plane_layers if first <= pl <= last] + hit_zone_layers)
        )
        total_span = max(1, last - first)
        for la, lb in zip(span_layers, span_layers[1:]):
            frac = max(0.1, (lb - la) / total_span)
            na = get_node(vx, vy, la)
            nb = get_node(vx, vy, lb)
            edges.append((na, nb, r_via * frac))
        for pl in plane_layers:
            if first <= pl <= last:
                plane_taps.append((get_node(vx, vy, pl), vx, vy, r_contact))

    # Connect PTH component pads on this net to plane & zone layers too
    src_nodes: list[int] = []
    dst_nodes: list[int] = []
    active_load_groups: dict[str, list[int]] = defaultdict(list)
    all_pad_nodes: list[int] = []
    for part in board.get("parts") or []:
        ref = str(part["id"])
        bind = part.get("bind") or {}
        mpn = str(part.get("mpn") or "")
        spec = ratings.get(mpn) or {}
        cat = str(spec.get("category") or "")
        pad_map = _part_pad_coords(part, n_layers)
        lands = (part.get("package") or {}).get("lands") or {}
        sites = (part.get("package") or {}).get("sites") or []
        site_land_code = {str(s[0]): str(s[4]) for s in sites}
        is_major_load_part = (
            cat in ("ic", "ldo", "buck")
            or (cat == "" and (ref.startswith("U_") or len(sites) >= 8))
        )
        for pin_id, bound_net in bind.items():
            if str(bound_net) != net or str(pin_id) not in pad_map:
                continue
            px, py, pl, pname, prole = pad_map[str(pin_id)]
            # Snap pad to existing node on same layer within 150 um (pad center tolerance)
            best_nid = None
            best_d = 150.0
            for nid, (nx, ny, nl) in enumerate(coords):
                if nl == pl:
                    d = math.hypot(nx - px, ny - py)
                    if d < best_d:
                        best_d = d
                        best_nid = nid
            if best_nid is None:
                best_nid = get_node(px, py, pl)
            all_pad_nodes.append(best_nid)

            # PTH pads also tap internal planes & power zones
            land = lands.get(site_land_code.get(str(pin_id), "")) or {}
            pth = land.get("pth_um")
            if pth and (plane_layers or net_zones):
                d_fin = float(pth[1]) if len(pth) > 1 else 900.0
                plate = float(pth[2]) if len(pth) > 2 else 25.0
                h_um = _board_thickness_um(design, 1, n_layers)
                r_pth = rho * (h_um * 1e-6) / via_barrel_area_m2(d_fin, plate)
                r_c = max(d_fin / 2.0 + plate, 400.0)
                for pl_idx in plane_layers:
                    pnode = get_node(px, py, pl_idx)
                    edges.append((best_nid, pnode, r_pth * 0.5))
                    plane_taps.append((pnode, px, py, r_c))
                for zi, zn in enumerate(net_zones):
                    if zn["lo"][0] - r_c <= px <= zn["hi"][0] + r_c and zn["lo"][1] - r_c <= py <= zn["hi"][1] + r_c:
                        znode = get_node(px, py, zn["layer"])
                        edges.append((best_nid, znode, r_pth * 0.5))
                        zone_taps[zi].append((znode, px, py, r_c))

            # Classify source vs load terminal
            pn_up = pname.upper()
            is_src = (
                prole == "source"
                or (cat in ("ldo", "buck") and pn_up in ("VOUT", "OUT", "SW"))
                or (
                    ref.startswith("J_")
                    and ("VBUS" in pn_up or "VIN" in pn_up or "GND" in pn_up or pn_up.startswith("SH"))
                )
            )
            if is_src:
                src_nodes.append(best_nid)
            else:
                dst_nodes.append(best_nid)
                is_sense_pin = pn_up in ("VOS", "FB", "EN", "PG", "SS_TR", "SS", "RESET_N", "WP_IO2", "HOLD_IO3")
                if is_major_load_part and not is_sense_pin:
                    active_load_groups[ref].append(best_nid)

    # Add solid inner plane spreading-resistance mesh connecting plane taps (star to centroid + pairwise)
    if plane_sheet_r is not None and len(plane_taps) >= 2:
        # Use star-equivalent plane centroid node with per-tap spreading resistance:
        # Each tap i connects to plane hub with R_spread_i = (R_sq / (2*pi)) * ln(d_char / r_tap_i)
        # so between any two taps i and j, R_ij = R_spread_i + R_spread_j ≈ (R_sq / pi) * ln(d_ij / r_tap).
        cx = sum(t[1] for t in plane_taps) / len(plane_taps)
        cy = sum(t[2] for t in plane_taps) / len(plane_taps)
        hub = len(coords)
        coords.append((round(cx), round(cy), plane_layers[0]))
        for pnode, tx, ty, r_tap in plane_taps:
            d_hub = max(math.hypot(tx - cx, ty - cy), r_tap * 2.0)
            r_spread = (plane_sheet_r / (2.0 * math.pi)) * math.log(max(d_hub / r_tap, 1.5))
            edges.append((pnode, hub, max(r_spread, 1e-6)))

    # Add solid inner-layer PowerZone spreading-resistance meshes for zones with >=2 taps
    active_zone_layers: list[int] = []
    zone_tap_total = 0
    for zi, taps in enumerate(zone_taps):
        zone_tap_total += len(taps)
        if len(taps) < 2:
            continue
        zn = net_zones[zi]
        active_zone_layers.append(zn["layer"])
        cx = sum(t[1] for t in taps) / len(taps)
        cy = sum(t[2] for t in taps) / len(taps)
        hub = len(coords)
        coords.append((round(cx), round(cy), zn["layer"]))
        for znode, tx, ty, r_tap in taps:
            d_hub = max(math.hypot(tx - cx, ty - cy), r_tap * 2.0)
            r_spread = (zn["sheet_r"] / (2.0 * math.pi)) * math.log(max(d_hub / r_tap, 1.5))
            edges.append((znode, hub, max(r_spread, 1e-6)))

    # Evaluate worst-case effective path resistance & per-segment branch current fractions
    path_r_ohm: float | None = None
    seg_fracs = [1.0] * seg_edge_count
    load_group_list = list(active_load_groups.values())
    if src_nodes and dst_nodes:
        path_r_ohm, solved_fracs = _effective_two_terminal_resistance(
            len(coords),
            edges,
            src_nodes,
            dst_nodes,
            load_groups=load_group_list or None,
            seg_edge_count=seg_edge_count,
        )
        if path_r_ohm is not None and any(f > 1e-6 for f in solved_fracs):
            seg_fracs = solved_fracs
    elif len(all_pad_nodes) >= 2:
        path_r_ohm, solved_fracs = _effective_two_terminal_resistance(
            len(coords),
            edges,
            [all_pad_nodes[0]],
            all_pad_nodes[1:],
            seg_edge_count=seg_edge_count,
        )
        if path_r_ohm is not None and any(f > 1e-6 for f in solved_fracs):
            seg_fracs = solved_fracs
    if path_r_ohm is None:
        # Fallback for synthetic single-trace nets without pad declarations
        if plane_sheet_r is not None and via_r_list:
            path_r_ohm = total_seg_r_ohm + (sum(via_r_list) / len(via_r_list)) * 2.0 + plane_sheet_r
        else:
            path_r_ohm = total_seg_r_ohm + sum(via_r_list)

    for s, frac in zip(seg_details, seg_fracs):
        s["current_frac"] = round(frac, 4)

    return {
        "net": net,
        "has_plane": bool(plane_layers),
        "plane_layers": plane_layers,
        "plane_sheet_r_mohm_per_sq": round(plane_sheet_r * 1e3, 4) if plane_sheet_r is not None else None,
        "has_zone": bool(active_zone_layers),
        "zone_layers": sorted(set(active_zone_layers)),
        "zone_tap_count": zone_tap_total,
        "segment_count": len(seg_details),
        "via_count": len(via_r_list),
        "total_length_mm": round(total_len_mm, 3),
        "min_width_um": round(min_width_um, 1) if min_width_um is not None else None,
        "total_trace_r_ohm": round(total_seg_r_ohm, 5),
        "via_r_each_mohm": round((sum(via_r_list) / len(via_r_list)) * 1e3, 4) if via_r_list else None,
        "worst_case_path_r_ohm": round(path_r_ohm, 5),
        "segments": seg_details,
        "vias_raw": vias,
    }


def _point_to_seg_dist_um(px: float, py: float, a: list[float], b: list[float]) -> float:
    ax, ay, bx, by = float(a[0]), float(a[1]), float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _seg_intersects_rect(a: list[float], b: list[float], rect: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = rect
    ax, ay, bx, by = float(a[0]), float(a[1]), float(b[0]), float(b[1])
    if max(ax, bx) < x0 or min(ax, bx) > x1 or max(ay, by) < y0 or min(ay, by) > y1:
        return False
    # Liang-Barsky clip
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return t0 <= t1


# Lumped geometric AC PDN loop-inductance estimation constants (screening only, not 3D full-wave)
PDN_TRACE_NH_PER_MM = 0.8
PDN_VIA_NH = 0.6


def _build_copper_graph(
    net: str,
    route: dict[str, Any] | None,
    design: dict[str, Any],
) -> dict[str, Any]:
    """Build shortest-path copper graph (traces, vias, solid planes/zones) for one net."""
    board = design["board"]
    n_layers = len(board.get("copper") or [35, 35])
    planes = {int(k): str(v) for k, v in (board.get("planes") or {}).items()}
    plane_layers = sorted(l for l, pn in planes.items() if pn == net)
    net_zones = [
        (
            int(z["layer"]),
            (float(z["lo"][0]), float(z["lo"][1]), float(z["hi"][0]), float(z["hi"][1])),
        )
        for z in (board.get("zones") or [])
        if str(z.get("net") or "") == net
    ]
    lines = (route or {}).get("lines") or []
    vias = (route or {}).get("vias") or []

    node_id: dict[tuple[int, int, int], int] = {}
    coords: list[tuple[int, int, int]] = []
    # Edge entry: (neighbor_nid, trace_mm, plane_mm, via_half_steps)
    # Using half-steps through a central via hub avoids double-counting intermediate plane layers.
    adj: dict[int, list[tuple[int, float, float, int]]] = defaultdict(list)

    def get_node(x: float, y: float, layer: int) -> int:
        key = (round(x), round(y), int(layer))
        nid = node_id.get(key)
        if nid is None:
            nid = len(coords)
            node_id[key] = nid
            coords.append(key)
        return nid

    for seg in lines:
        a, b, layer = seg[0], seg[1], int(seg[2])
        d_mm = math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1])) * 1e-3
        if d_mm <= 1e-6:
            continue
        u = get_node(float(a[0]), float(a[1]), layer)
        v = get_node(float(b[0]), float(b[1]), layer)
        adj[u].append((v, d_mm, 0.0, 0))
        adj[v].append((u, d_mm, 0.0, 0))

    plane_taps: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
    zone_taps: dict[int, list[tuple[int, float, float]]] = defaultdict(list)

    for via in vias:
        vx, vy = float(via["at"][0]), float(via["at"][1])
        first = int(via.get("first", 1))
        last = int(via.get("last", n_layers))
        via_layers = {first, last}
        for pl in plane_layers:
            if first <= pl <= last:
                via_layers.add(pl)
        for zi, (zl, (x0, y0, x1, y1)) in enumerate(net_zones):
            if first <= zl <= last and x0 - 200.0 <= vx <= x1 + 200.0 and y0 - 200.0 <= vy <= y1 + 200.0:
                via_layers.add(zl)
        # Snap any existing trace nodes within 150 um to this via barrel
        existing_hits: list[int] = []
        for nid, (nx, ny, nl) in enumerate(list(coords)):
            if first <= nl <= last and math.hypot(nx - vx, ny - vy) <= 150.0:
                existing_hits.append(nid)
                via_layers.add(nl)
        hub = len(coords)
        coords.append((round(vx), round(vy), -1))
        for nl in sorted(via_layers):
            lnode = get_node(vx, vy, nl)
            adj[lnode].append((hub, 0.0, 0.0, 1))
            adj[hub].append((lnode, 0.0, 0.0, 1))
        for hit in existing_hits:
            adj[hit].append((hub, 0.0, 0.0, 1))
            adj[hub].append((hit, 0.0, 0.0, 1))
        for pl in plane_layers:
            if first <= pl <= last:
                plane_taps[pl].append((get_node(vx, vy, pl), vx, vy))
        for zi, (zl, (x0, y0, x1, y1)) in enumerate(net_zones):
            if first <= zl <= last and x0 - 200.0 <= vx <= x1 + 200.0 and y0 - 200.0 <= vy <= y1 + 200.0:
                zone_taps[zi].append((get_node(vx, vy, zl), vx, vy))

    # Connect plane/zone taps pairwise (Euclidean plane distance)
    for tmap in (plane_taps, zone_taps):
        for tlist in tmap.values():
            nt = len(tlist)
            for i in range(nt):
                ni, xi, yi = tlist[i]
                for j in range(i + 1, nt):
                    nj, xj, yj = tlist[j]
                    d_mm = math.hypot(xi - xj, yi - yj) * 1e-3
                    adj[ni].append((nj, 0.0, d_mm, 0))
                    adj[nj].append((ni, 0.0, d_mm, 0))

    return {
        "net": net,
        "coords": coords,
        "adj": adj,
        "has_plane": bool(plane_layers),
        "has_zone": bool(net_zones),
    }


def _shortest_copper_path(
    graph: dict[str, Any],
    p_start: tuple[float, float, int],
    p_end: tuple[float, float, int],
    *,
    count_plane_as_trace: bool = True,
) -> tuple[float, float, int, bool]:
    """Shortest routed copper path between two (x_um, y_um, layer) pads.

    Returns (trace_mm, plane_mm, via_count, found_routed).
    """
    coords: list[tuple[int, int, int]] = graph["coords"]
    adj = graph["adj"]
    if not coords:
        return 0.0, 0.0, 0, False

    def snap_pad(pt: tuple[float, float, int]) -> tuple[int | None, float]:
        px, py, pl = pt
        best_nid = None
        best_d = 350.0
        for nid, (nx, ny, nl) in enumerate(coords):
            if nl == pl:
                d = math.hypot(nx - px, ny - py)
                if d < best_d:
                    best_d = d
                    best_nid = nid
        return best_nid, best_d * 1e-3

    ns, ds_mm = snap_pad(p_start)
    nt, dt_mm = snap_pad(p_end)
    if ns is None or nt is None:
        return 0.0, 0.0, 0, False
    if ns == nt:
        return round(ds_mm + dt_mm, 4), 0.0, 0, True

    plane_w = PDN_TRACE_NH_PER_MM if count_plane_as_trace else 0.12
    # Heap items: (l_cost_nh, trace_mm, plane_mm, via_half_steps, nid)
    pq: list[tuple[float, float, float, int, int]] = [(0.0, 0.0, 0.0, 0, ns)]
    best_cost: dict[int, float] = {ns: 0.0}
    while pq:
        cost, tr_mm, pl_mm, v_half, u = heapq.heappop(pq)
        if u == nt:
            vias = (v_half + 1) // 2
            return tr_mm + ds_mm + dt_mm, pl_mm, vias, True
        if cost > best_cost.get(u, math.inf) + 1e-9:
            continue
        for v, e_tr, e_pl, e_vh in adj[u]:
            nc = cost + PDN_TRACE_NH_PER_MM * e_tr + plane_w * e_pl + (PDN_VIA_NH * 0.5) * e_vh
            if nc < best_cost.get(v, math.inf) - 1e-9:
                best_cost[v] = nc
                heapq.heappush(pq, (nc, tr_mm + e_tr, pl_mm + e_pl, v_half + e_vh, v))
    return 0.0, 0.0, 0, False


def _audit_pdn_and_stitching(
    design: dict[str, Any],
    routes_by_net: dict[str, dict[str, Any]],
    ratings: dict[str, dict[str, Any]],
    op: dict[str, Any],
) -> dict[str, Any]:
    """Check 6: Lumped AC PDN decoupling loop inductance & diff-pair GND stitching-via screen."""
    board = design["board"]
    parts = board.get("parts") or []
    parts_by_id = {str(p["id"]): p for p in parts}
    n_layers = len(board.get("copper") or [35, 35])
    gnd_net = str(board.get("ground") or "GND")
    planes = {int(k): str(v) for k, v in (board.get("planes") or {}).items()}
    gnd_has_plane = any(v == gnd_net for v in planes.values())

    pass_max_mm = float(op.get("pdn_decap_pass_mm", 6.0))
    advisory_max_mm = float(op.get("pdn_decap_advisory_mm", 12.0))
    stitch_radius_mm = float(op.get("diff_pair_stitch_max_mm", 3.0))

    pad_maps = {str(p["id"]): _part_pad_coords(p, n_layers) for p in parts}

    # Collect all rail-to-GND decoupling capacitors on the board
    decap_list: list[dict[str, Any]] = []
    for p in parts:
        ref = str(p["id"])
        mpn = str(p.get("mpn") or "")
        spec = ratings.get(mpn)
        pkg_k = str((p.get("package") or {}).get("kind") or "").upper()
        is_cap = (spec and spec.get("category") == "capacitor") or bool(re.match(r"^C0\d|^C1\d|^C2\d", pkg_k))
        if not is_cap:
            continue
        bind = p.get("bind") or {}
        nets = {str(v) for v in bind.values()}
        if gnd_net in nets and len(nets) == 2:
            pwr_pin = next((str(k) for k, v in bind.items() if str(v) != gnd_net), None)
            gnd_pin = next((str(k) for k, v in bind.items() if str(v) == gnd_net), None)
            if pwr_pin and gnd_pin and pwr_pin in pad_maps[ref] and gnd_pin in pad_maps[ref]:
                decap_list.append(
                    {
                        "ref": ref,
                        "mpn": mpn,
                        "pwr_pin": pwr_pin,
                        "gnd_pin": gnd_pin,
                        "pwr_net": str(bind[pwr_pin]),
                        "pwr_pad": pad_maps[ref][pwr_pin][:3],
                        "gnd_pad": pad_maps[ref][gnd_pin][:3],
                    }
                )

    # Build target IC power-pin list: prioritize explicit design["bypass"] contracts, then fallback by net & distance
    targets: list[dict[str, Any]] = []
    covered_ic_pins: set[tuple[str, str]] = set()
    for entry in design.get("bypass") or []:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        c_term, u_term = str(entry[0]), str(entry[1])
        if "." not in c_term or "." not in u_term:
            continue
        c_ref, c_pin = c_term.split(".", 1)
        u_ref, u_pin = u_term.split(".", 1)
        if c_ref not in parts_by_id or u_ref not in parts_by_id:
            continue
        if c_pin not in pad_maps[c_ref] or u_pin not in pad_maps[u_ref]:
            continue
        c_bind = parts_by_id[c_ref].get("bind") or {}
        u_bind = parts_by_id[u_ref].get("bind") or {}
        pwr_net = str(u_bind.get(u_pin) or c_bind.get(c_pin) or "")
        if not pwr_net or pwr_net == "-" or pwr_net == gnd_net:
            continue
        c_gnd_pin = next((str(k) for k, v in c_bind.items() if str(k) != c_pin), None)
        covered_ic_pins.add((u_ref, u_pin))
        targets.append(
            {
                "ic_ref": u_ref,
                "ic_pin": u_pin,
                "ic_pin_name": pad_maps[u_ref][u_pin][3],
                "pwr_net": pwr_net,
                "cap_ref": c_ref,
                "cap_pwr_pin": c_pin,
                "cap_gnd_pin": c_gnd_pin,
                "match_source": "bypass_contract",
            }
        )

    # Fallback scan: any active IC power_in pin not already covered by an explicit bypass contract
    for p in parts:
        u_ref = str(p["id"])
        mpn = str(p.get("mpn") or "")
        spec = ratings.get(mpn)
        cat = str((spec or {}).get("category") or "")
        sites = (p.get("package") or {}).get("sites") or []
        is_active_ic = cat in ("ic", "ldo", "buck") or (
            cat == "" and (u_ref.startswith(("U_", "Y_")) or len(sites) >= 8)
        )
        if not is_active_ic:
            continue
        u_bind = p.get("bind") or {}
        for s in sites:
            u_pin, u_name, u_role = str(s[0]), str(s[1]), str(s[2]).lower()
            if u_pin not in u_bind or u_pin not in pad_maps[u_ref]:
                continue
            if (u_ref, u_pin) in covered_ic_pins:
                continue
            pwr_net = str(u_bind[u_pin])
            if pwr_net in ("", "-", gnd_net):
                continue
            is_pwr_in = u_role in ("power", "power_in") or (
                cat in ("ldo", "buck") and u_name.upper() in ("VIN", "PVIN", "PVIN1", "IN")
            )
            if not is_pwr_in:
                continue
            u_pad = pad_maps[u_ref][u_pin][:3]
            cands = [
                (
                    math.hypot(c["pwr_pad"][0] - u_pad[0], c["pwr_pad"][1] - u_pad[1]) * 1e-3,
                    c,
                )
                for c in decap_list
                if c["pwr_net"] == pwr_net
            ]
            cands.sort(key=lambda item: item[0])
            best_cap = cands[0][1] if cands else None
            covered_ic_pins.add((u_ref, u_pin))
            targets.append(
                {
                    "ic_ref": u_ref,
                    "ic_pin": u_pin,
                    "ic_pin_name": u_name,
                    "pwr_net": pwr_net,
                    "cap_ref": best_cap["ref"] if best_cap else None,
                    "cap_pwr_pin": best_cap["pwr_pin"] if best_cap else None,
                    "cap_gnd_pin": best_cap["gnd_pin"] if best_cap else None,
                    "match_source": "net_proximity_fallback" if best_cap else "missing_decoupling",
                }
            )

    # Cache copper graphs per net
    graphs: dict[str, dict[str, Any]] = {}

    def get_graph(net_name: str) -> dict[str, Any]:
        g = graphs.get(net_name)
        if g is None:
            g = _build_copper_graph(net_name, routes_by_net.get(net_name), design)
            graphs[net_name] = g
        return g

    gnd_graph = get_graph(gnd_net)
    gnd_vias = [
        (float(v["at"][0]), float(v["at"][1]))
        for v in (routes_by_net.get(gnd_net) or {}).get("vias") or []
    ]

    pdn_items: list[dict[str, Any]] = []
    pdn_alerts: list[str] = []
    max_power_path_mm = 0.0
    max_l_loop_nh = 0.0

    for t in targets:
        u_ref, u_pin, pwr_net = t["ic_ref"], t["ic_pin"], t["pwr_net"]
        c_ref, c_pwr_pin, c_gnd_pin = t["cap_ref"], t["cap_pwr_pin"], t["cap_gnd_pin"]
        u_pad = pad_maps[u_ref][u_pin][:3]

        if c_ref is None or c_pwr_pin is None:
            alert_msg = f"{u_ref}.{t['ic_pin_name']} ({pwr_net}): missing decoupling capacitor"
            pdn_alerts.append(alert_msg)
            pdn_items.append(
                {
                    "ic_ref": u_ref,
                    "ic_pin": u_pin,
                    "ic_pin_name": t["ic_pin_name"],
                    "net": pwr_net,
                    "cap_ref": None,
                    "match_source": t["match_source"],
                    "pad_distance_mm": None,
                    "power_path_mm": None,
                    "power_vias": None,
                    "gnd_return_trace_mm": None,
                    "gnd_return_vias": None,
                    "loop_path_mm": None,
                    "loop_vias": None,
                    "l_loop_nh": None,
                    "path_basis": "missing_decoupling",
                    "status": "FAIL",
                    "reason": "missing_decoupling_cap",
                }
            )
            continue

        c_pad = pad_maps[c_ref][c_pwr_pin][:3]
        pad_dist_mm = math.hypot(c_pad[0] - u_pad[0], c_pad[1] - u_pad[1]) * 1e-3
        p_tr_mm, p_pl_mm, p_vias, p_found = _shortest_copper_path(
            get_graph(pwr_net), c_pad, u_pad, count_plane_as_trace=True
        )
        if p_found:
            power_path_mm = max(pad_dist_mm, p_tr_mm + p_pl_mm)
            power_vias = p_vias
            path_basis = "routed_copper_with_plane" if p_pl_mm > 1e-4 else "routed_copper"
        else:
            power_path_mm = pad_dist_mm
            power_vias = 0
            path_basis = "euclidean_fallback"

        # Ground return half of the local decoupling loop (cap GND pad -> nearest IC GND pad via GND copper/plane)
        u_gnd_pads = [
            pad_maps[u_ref][str(k)][:3]
            for k, v in (parts_by_id[u_ref].get("bind") or {}).items()
            if str(v) == gnd_net and str(k) in pad_maps[u_ref]
        ]
        g_trace_mm = 0.0
        g_vias = 0
        g_plane_used = False
        if c_gnd_pin and c_gnd_pin in pad_maps[c_ref] and u_gnd_pads:
            cg_pad = pad_maps[c_ref][c_gnd_pin][:3]
            best_g_cost = math.inf
            for ug_pad in u_gnd_pads:
                gt_mm, gp_mm, gv, g_found = _shortest_copper_path(
                    gnd_graph, cg_pad, ug_pad, count_plane_as_trace=False
                )
                if g_found:
                    eff_tr = gt_mm + (0.15 * gp_mm if gp_mm > 1e-4 else 0.0)
                    cost = PDN_TRACE_NH_PER_MM * eff_tr + PDN_VIA_NH * gv
                    if cost < best_g_cost:
                        best_g_cost = cost
                        g_trace_mm = gt_mm
                        g_vias = gv
                        g_plane_used = gp_mm > 1e-4
            if not math.isfinite(best_g_cost):
                # Fallback when GND route graph has no connecting trace (e.g. minimal synthetic fixture)
                direct_g_mm = min(
                    math.hypot(cg_pad[0] - ug[0], cg_pad[1] - ug[1]) * 1e-3 for ug in u_gnd_pads
                )
                if gnd_has_plane and gnd_vias:
                    d_cg = min(math.hypot(cg_pad[0] - vx, cg_pad[1] - vy) * 1e-3 for vx, vy in gnd_vias)
                    d_ug = min(
                        min(math.hypot(ug[0] - vx, ug[1] - vy) * 1e-3 for vx, vy in gnd_vias)
                        for ug in u_gnd_pads
                    )
                    if (d_cg + d_ug + 1.5) < direct_g_mm:
                        g_trace_mm = d_cg + d_ug
                        g_vias = 2
                        g_plane_used = True
                    else:
                        g_trace_mm = direct_g_mm
                else:
                    g_trace_mm = direct_g_mm

        loop_path_mm = power_path_mm + g_trace_mm
        loop_vias = power_vias + g_vias
        l_loop_nh = PDN_TRACE_NH_PER_MM * loop_path_mm + PDN_VIA_NH * loop_vias

        if power_path_mm <= pass_max_mm:
            item_status, reason = "PASS", "within_6mm_pdn_target"
        elif power_path_mm <= advisory_max_mm:
            item_status, reason = "ADVISORY", f"decoupling_path_{power_path_mm:.2f}mm_in_6_to_12mm"
        else:
            item_status, reason = "FAIL", f"decoupling_path_{power_path_mm:.2f}mm_gt_{advisory_max_mm:g}mm"
            pdn_alerts.append(
                f"{c_ref}->{u_ref}.{t['ic_pin_name']} ({pwr_net}): path={power_path_mm:.2f}mm > {advisory_max_mm:g}mm (est L_loop={l_loop_nh:.2f}nH)"
            )

        max_power_path_mm = max(max_power_path_mm, power_path_mm)
        max_l_loop_nh = max(max_l_loop_nh, l_loop_nh)
        pdn_items.append(
            {
                "ic_ref": u_ref,
                "ic_pin": u_pin,
                "ic_pin_name": t["ic_pin_name"],
                "net": pwr_net,
                "cap_ref": c_ref,
                "match_source": t["match_source"],
                "pad_distance_mm": round(pad_dist_mm, 3),
                "power_path_mm": round(power_path_mm, 3),
                "power_vias": power_vias,
                "gnd_return_trace_mm": round(g_trace_mm, 3),
                "gnd_return_vias": g_vias,
                "gnd_plane_return": g_plane_used,
                "loop_path_mm": round(loop_path_mm, 3),
                "loop_vias": loop_vias,
                "l_loop_nh": round(l_loop_nh, 3),
                "path_basis": path_basis,
                "status": item_status,
                "reason": reason,
            }
        )

    pdn_fail_cnt = sum(1 for r in pdn_items if r["status"] == "FAIL")
    pdn_adv_cnt = sum(1 for r in pdn_items if r["status"] == "ADVISORY")
    pdn_pass_cnt = sum(1 for r in pdn_items if r["status"] == "PASS")
    if pdn_fail_cnt > 0:
        pdn_status = "FAIL"
    elif pdn_adv_cnt > 0:
        pdn_status = "ADVISORY"
    elif pdn_items:
        pdn_status = "PASS"
    else:
        pdn_status = "PASS"

    # High-speed differential-pair layer-transition GND stitching-via proximity check
    stitch_rows: list[dict[str, Any]] = []
    seen_dp_nets: set[str] = set()
    max_stitch_mm: float | None = None
    over_limit_transitions = 0

    for dp in board.get("diff_pairs") or []:
        for raw_net in dp.get("nets") or []:
            net = str(raw_net)
            if net in seen_dp_nets:
                continue
            seen_dp_nets.add(net)
            route = routes_by_net.get(net) or {}
            vias = route.get("vias") or []
            for v in vias:
                vx, vy = float(v["at"][0]), float(v["at"][1])
                nearest_mm = (
                    min(math.hypot(vx - gx, vy - gy) * 1e-3 for gx, gy in gnd_vias)
                    if gnd_vias
                    else None
                )
                if nearest_mm is not None:
                    max_stitch_mm = nearest_mm if max_stitch_mm is None else max(max_stitch_mm, nearest_mm)
                within = nearest_mm is not None and nearest_mm <= stitch_radius_mm
                if not within:
                    over_limit_transitions += 1
                stitch_rows.append(
                    {
                        "net": net,
                        "via_at_mm": [round(vx * 1e-3, 3), round(vy * 1e-3, 3)],
                        "nearest_gnd_via_mm": round(nearest_mm, 3) if nearest_mm is not None else None,
                        "limit_mm": stitch_radius_mm,
                        "within_limit": within,
                        "status": "PASS" if within else "ADVISORY",
                    }
                )

    stitch_status = "ADVISORY" if over_limit_transitions > 0 else "PASS"
    if pdn_status == "FAIL":
        check6_status = "FAIL"
    elif pdn_status == "ADVISORY" or stitch_status == "ADVISORY":
        check6_status = "ADVISORY"
    else:
        check6_status = "PASS"

    return {
        "status": check6_status,
        "measured": False,
        "fullwave_simulated": False,
        "model": "Lumped geometric loop-inductance estimate (~0.8 nH/mm copper + ~0.6 nH/via) and 3.0 mm diff-pair GND stitching-via radius screen; NOT a 3D full-wave S-parameter or PDN impedance simulation.",
        "pdn_decoupling": {
            "status": pdn_status,
            "pass_max_mm": pass_max_mm,
            "advisory_max_mm": advisory_max_mm,
            "checked_pins": len(pdn_items),
            "pass_count": pdn_pass_cnt,
            "advisory_count": pdn_adv_cnt,
            "alert_count": len(pdn_alerts),
            "max_power_path_mm": round(max_power_path_mm, 3) if pdn_items else None,
            "max_l_loop_nh": round(max_l_loop_nh, 3) if pdn_items else None,
            "alerts": pdn_alerts,
            "items": pdn_items,
        },
        "diff_pair_stitching": {
            "status": stitch_status,
            "stitch_radius_mm": stitch_radius_mm,
            "gnd_via_count": len(gnd_vias),
            "total_transitions": len(stitch_rows),
            "within_limit_transitions": len(stitch_rows) - over_limit_transitions,
            "over_limit_transitions": over_limit_transitions,
            "max_stitch_dist_mm": round(max_stitch_mm, 3) if max_stitch_mm is not None else None,
            "transitions": stitch_rows,
        },
    }


def audit_design(
    design: dict[str, Any],
    operating_conditions: dict[str, Any] | None = None,
    *,
    design_sha256: str | None = None,
    receipt_verified: bool | None = None,
) -> dict[str, Any]:
    """Run all 6 offline L4 physics, derating, return-path & AC PDN checks on a loaded AI-EDA design dict."""
    op = dict(operating_conditions or {})
    board = design["board"]
    common = (design.get("source") or {}).get("common") or {}
    cu = board.get("copper") or [35, 35]
    n_layers = len(cu)

    # Curated ratings + caller overrides
    ratings = dict(COMPONENT_RATINGS)
    for mpn, spec in (op.get("component_ratings") or {}).items():
        if isinstance(spec, dict):
            ratings[str(mpn)] = dict(spec)

    # Resolve ambient temperature & thresholds
    ambient_max_c: float | None = op.get("ambient_max_c")
    if ambient_max_c is None and isinstance(common.get("ambient_c"), list) and common["ambient_c"]:
        ambient_max_c = float(max(common["ambient_c"]))
    elif ambient_max_c is not None:
        ambient_max_c = float(ambient_max_c)

    dc_drop_max = float(
        op.get("dc_path_drop_fraction_max", common.get("dc_path_drop_fraction_max", 0.05))
    )
    max_temp_rise_c = float(
        op.get("max_temperature_rise_c", common.get("max_temperature_rise_c", 25.0))
    )
    tj_max_default = float(op.get("tj_max_c", 125.0))
    res_derating_max = float(op.get("resistor_power_derating_max", 0.50))
    cap_min_v_ratio = float(op.get("cap_min_voltage_ratio", 1.5))

    rail_currents_ma: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("rail_currents_ma") or {}).items()
        if isinstance(v, (int, float))
    }
    resistor_currents_ma: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("resistor_currents_ma") or {}).items()
        if isinstance(v, (int, float))
    }
    resistor_voltages_v: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("resistor_voltages_v") or {}).items()
        if isinstance(v, (int, float))
    }
    ic_currents_ma: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("ic_currents_ma") or {}).items()
        if isinstance(v, (int, float))
    }
    ic_power_w: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("ic_power_w") or {}).items()
        if isinstance(v, (int, float))
    }
    signal_voltages_v: dict[str, float] = {
        str(k): float(v)
        for k, v in (op.get("signal_voltages_v") or {}).items()
        if isinstance(v, (int, float))
    }

    rail_voltages, rail_voltage_sources = _resolve_rail_voltages(design, op, ratings)
    power_nets = _identify_power_nets(design, rail_voltages, rail_currents_ma)
    routes_by_net = {str(r["net"]): r for r in (design.get("routes") or [])}

    gaps: list[str] = []
    if ambient_max_c is None:
        gaps.append("missing_ambient_max_c")

    # =========================================================================
    # CHECK (a) & (b): Copper DC Resistance / Drop AND IPC-2152 Current Capacity
    # =========================================================================
    dc_rows: list[dict[str, Any]] = []
    ipc_rows: list[dict[str, Any]] = []
    positive_rails = [v for v in rail_voltages.values() if v > 0]
    ref_rail_v = min(positive_rails) if positive_rails else None

    for net in power_nets:
        route = routes_by_net.get(net)
        i_ma = rail_currents_ma.get(net)
        i_a = (i_ma * 1e-3) if i_ma is not None else None
        v_rail = rail_voltages.get(net)

        # Preliminary IPC-2152 bottleneck across all segments & vias of this net
        temp_base = ambient_max_c if ambient_max_c is not None else 25.0
        net_geom = _compute_net_dc_network(net, route, design, temp_base, ratings)

        segs = net_geom["segments"]
        vias_raw = net_geom["vias_raw"]
        worst_seg: dict[str, Any] | None = None
        worst_seg_dt = -1.0
        worst_seg_i_a: float | None = None
        min_i_25c = math.inf
        min_i_10c = math.inf
        # Use Kirchhoff nodal branch current sharing when planes/zones/parallel pins exist;
        # fallback to full rail current when no nodal current split is active.
        active_segs = [s for s in segs if float(s.get("current_frac", 1.0)) > 1e-4] or segs
        for s in active_segs:
            i10 = ipc2152_i_max(s["width_um"], s["copper_um"], 10.0, outer=s["outer"])
            i25 = ipc2152_i_max(s["width_um"], s["copper_um"], max_temp_rise_c, outer=s["outer"])
            frac = float(s.get("current_frac", 1.0))
            if i_a is not None:
                i_branch = i_a * frac
                dt_s = ipc2152_delta_t(s["width_um"], s["copper_um"], i_branch, outer=s["outer"])
                if dt_s > worst_seg_dt:
                    worst_seg_dt = dt_s
                    worst_seg = s
                    worst_seg_i_a = i_branch
                    min_i_10c = i10
                    min_i_25c = i25
            elif i25 < min_i_25c:
                min_i_25c = i25
                min_i_10c = i10
                worst_seg = s

        # Check via ampacity too (single feed via carrying full current when plane present, or worst via)
        via_i10 = None
        via_i25 = None
        if vias_raw:
            v_caps = [
                (
                    via_ampacity(float(v.get("finished") or 250.0), float(v.get("plate") or 25.0), 10.0),
                    via_ampacity(float(v.get("finished") or 250.0), float(v.get("plate") or 25.0), max_temp_rise_c),
                )
                for v in vias_raw
            ]
            via_i10 = min(x[0] for x in v_caps)
            via_i25 = min(x[1] for x in v_caps)

        if worst_seg is not None:
            i_max_10c_a = min_i_10c
            i_max_25c_a = min_i_25c
            dt_trace = worst_seg_dt if (i_a is not None and worst_seg_dt >= 0.0) else None
        elif net_geom["has_plane"] or net_geom["has_zone"]:
            # Purely plane/zone-connected net (no active trace segments)
            pl = (net_geom["plane_layers"] or net_geom["zone_layers"])[0]
            bw_um = float(board["size"][0])
            i_max_10c_a = ipc2152_i_max(bw_um * 0.25, float(cu[pl - 1]), 10.0, outer=False)
            i_max_25c_a = ipc2152_i_max(bw_um * 0.25, float(cu[pl - 1]), max_temp_rise_c, outer=False)
            dt_trace = (
                ipc2152_delta_t(bw_um * 0.25, float(cu[pl - 1]), i_a, outer=False)
                if i_a is not None
                else None
            )
        else:
            i_max_10c_a = None
            i_max_25c_a = None
            dt_trace = None

        if dt_trace is None:
            ipc_status = "UNKNOWN"
            gaps.append(f"missing_load_current:{net}")
        elif dt_trace > max_temp_rise_c:
            ipc_status = "FAIL"
        else:
            ipc_status = "PASS"

        ipc_rows.append(
            {
                "net": net,
                "current_ma": round(i_ma, 3) if i_ma is not None else None,
                "bottleneck_current_ma": round(worst_seg_i_a * 1e3, 3) if worst_seg_i_a is not None else None,
                "bottleneck_layer": worst_seg["layer"] if worst_seg else ((net_geom["plane_layers"] or net_geom["zone_layers"])[0] if (net_geom["has_plane"] or net_geom["has_zone"]) else None),
                "bottleneck_width_um": round(worst_seg["width_um"], 1) if worst_seg else None,
                "bottleneck_copper_um": round(worst_seg["copper_um"], 1) if worst_seg else None,
                "bottleneck_is_outer": worst_seg["outer"] if worst_seg else None,
                "i_max_10c_a": round(i_max_10c_a, 4) if i_max_10c_a is not None else None,
                "i_max_25c_a": round(i_max_25c_a, 4) if i_max_25c_a is not None else None,
                "via_i_max_25c_a": round(via_i25, 4) if via_i25 is not None else None,
                "delta_t_c": round(dt_trace, 3) if dt_trace is not None and math.isfinite(dt_trace) else None,
                "limit_delta_t_c": max_temp_rise_c,
                "status": ipc_status,
            }
        )

        # Re-evaluate copper DC resistance at electro-thermal operating temperature (ambient + ΔT)
        eval_temp_c = temp_base + (min(dt_trace, 200.0) if dt_trace is not None else 0.0)
        net_hot = _compute_net_dc_network(net, route, design, eval_temp_c, ratings)
        r_ohm = net_hot["worst_case_path_r_ohm"]
        v_drop_mv = (r_ohm * i_a * 1e3) if i_a is not None else None
        denom_v = v_rail if (v_rail is not None and v_rail > 0) else ref_rail_v
        drop_pct = ((v_drop_mv / 1e3) / denom_v * 100.0) if (v_drop_mv is not None and denom_v) else None

        if v_drop_mv is None or drop_pct is None:
            dc_status = "UNKNOWN"
        elif (drop_pct / 100.0) > dc_drop_max:
            dc_status = "FAIL"
        else:
            dc_status = "PASS"

        dc_rows.append(
            {
                "net": net,
                "rail_v": v_rail,
                "rail_v_source": rail_voltage_sources.get(net, "unknown"),
                "current_ma": round(i_ma, 3) if i_ma is not None else None,
                "eval_temp_c": round(eval_temp_c, 2),
                "has_plane": net_hot["has_plane"],
                "plane_layers": net_hot["plane_layers"],
                "plane_sheet_r_mohm_per_sq": net_hot["plane_sheet_r_mohm_per_sq"],
                "has_zone": net_hot["has_zone"],
                "zone_layers": net_hot["zone_layers"],
                "zone_tap_count": net_hot["zone_tap_count"],
                "segment_count": net_hot["segment_count"],
                "via_count": net_hot["via_count"],
                "total_length_mm": net_hot["total_length_mm"],
                "min_width_um": net_hot["min_width_um"],
                "total_trace_r_ohm": net_hot["total_trace_r_ohm"],
                "via_r_each_mohm": net_hot["via_r_each_mohm"],
                "r_ohm": r_ohm,
                "v_drop_mv": round(v_drop_mv, 3) if v_drop_mv is not None else None,
                "drop_pct": round(drop_pct, 4) if drop_pct is not None else None,
                "drop_pct_basis_v": denom_v,
                "limit_drop_pct": round(dc_drop_max * 100.0, 2),
                "status": dc_status,
            }
        )

    # =========================================================================
    # Build net-to-parts connectivity map for deterministic circuit inference
    # =========================================================================
    parts = board.get("parts") or []
    parts_by_id = {str(p["id"]): p for p in parts}
    net_members: dict[str, list[tuple[str, str, str]]] = defaultdict(list)  # net -> [(ref, pin_id, pin_name)]
    for p in parts:
        ref = str(p["id"])
        bind = p.get("bind") or {}
        sname = {str(s[0]): str(s[1]) for s in (p.get("package") or {}).get("sites") or []}
        for pid, n in bind.items():
            net_members[str(n)].append((ref, str(pid), sname.get(str(pid), str(pid))))

    # Trace pull-up nets (e.g. NRST pulled up to V3V3 by R_NRST -> max DC voltage = V3V3)
    inferred_signal_v: dict[str, tuple[float, str]] = {}
    for net, val in signal_voltages_v.items():
        inferred_signal_v[net] = (val, "operating_conditions")
    for p in parts:
        ref = str(p["id"])
        spec = ratings.get(str(p.get("mpn") or ""))
        if not spec or spec.get("category") != "resistor":
            continue
        nets_r = list((p.get("bind") or {}).values())
        if len(nets_r) != 2:
            continue
        n0, n1 = str(nets_r[0]), str(nets_r[1])
        if n0 in rail_voltages and rail_voltages[n0] > 0 and n1 not in rail_voltages:
            # Check if n1 connects to a known LED to GND vs digital pull-up
            other_led = [
                parts_by_id[m[0]]
                for m in net_members[n1]
                if m[0] != ref and (ratings.get(str(parts_by_id[m[0]].get("mpn") or "")) or {}).get("category") == "led"
            ]
            if not other_led and n1 not in inferred_signal_v:
                inferred_signal_v[n1] = (rail_voltages[n0], f"pullup_via:{ref}->{n0}")
        elif n1 in rail_voltages and rail_voltages[n1] > 0 and n0 not in rail_voltages:
            other_led = [
                parts_by_id[m[0]]
                for m in net_members[n0]
                if m[0] != ref and (ratings.get(str(parts_by_id[m[0]].get("mpn") or "")) or {}).get("category") == "led"
            ]
            if not other_led and n0 not in inferred_signal_v:
                inferred_signal_v[n0] = (rail_voltages[n1], f"pullup_via:{ref}->{n1}")

    # =========================================================================
    # CHECK (c): Power IC / LDO / Buck / Resistor Dissipation & Junction Temp
    # =========================================================================
    thermal_rows: list[dict[str, Any]] = []
    resistor_power_by_ref: dict[str, dict[str, Any]] = {}

    for p in parts:
        ref = str(p["id"])
        mpn = str(p.get("mpn") or "")
        pkg_kind = str((p.get("package") or {}).get("kind") or "").upper()
        spec = ratings.get(mpn)
        bind = p.get("bind") or {}
        sites = (p.get("package") or {}).get("sites") or []
        pin_to_net = {str(s[1]).upper(): str(bind[str(s[0])]) for s in sites if str(s[0]) in bind}

        if spec and spec.get("category") == "ldo":
            vin_net = pin_to_net.get("VIN") or pin_to_net.get("IN")
            vout_net = pin_to_net.get("VOUT") or pin_to_net.get("OUT")
            v_in = rail_voltages.get(vin_net) if vin_net else None
            v_out = rail_voltages.get(vout_net, spec.get("vout_v")) if vout_net else spec.get("vout_v")
            i_out_ma = ic_currents_ma.get(ref)
            if i_out_ma is None and vout_net:
                i_out_ma = rail_currents_ma.get(vout_net)
            theta_ja = float(spec.get("theta_ja_c_per_w") or PACKAGE_THETA_JA.get(pkg_kind, 180.0))
            tj_limit = min(tj_max_default, float(spec.get("tj_max_c", 125.0)))
            iout_max_a = spec.get("iout_max_a")
            iq_a = float(spec.get("iq_ma", 0.0)) * 1e-3

            if v_in is not None and v_out is not None and i_out_ma is not None and ambient_max_c is not None:
                i_out_a = i_out_ma * 1e-3
                p_diss = max(0.0, v_in - v_out) * i_out_a + v_in * iq_a
                tj_c = ambient_max_c + p_diss * theta_ja
                over_i = (iout_max_a is not None) and (i_out_a > float(iout_max_a))
                dropout_fail = v_in < (v_out + float(spec.get("v_dropout_v", 0.0)))
                status = "FAIL" if (tj_c > tj_limit or over_i or dropout_fail) else "PASS"
                reasons = []
                if tj_c > tj_limit:
                    reasons.append(f"Tj={tj_c:.1f}C > {tj_limit:.1f}C")
                if over_i:
                    reasons.append(f"Iout={i_out_a:.3f}A > {iout_max_a}A")
                if dropout_fail:
                    reasons.append(f"Vin={v_in:.2f}V below dropout threshold")
            else:
                p_diss = None
                tj_c = None
                status = "UNKNOWN"
                reasons = ["missing_load_current_or_voltage_or_ambient"]
                gaps.append(f"missing_ldo_operating_point:{ref}")

            thermal_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "category": "ldo",
                    "package": pkg_kind,
                    "vin_net": vin_net,
                    "vout_net": vout_net,
                    "vin_v": v_in,
                    "vout_v": v_out,
                    "i_load_ma": round(i_out_ma, 3) if i_out_ma is not None else None,
                    "p_diss_w": round(p_diss, 4) if p_diss is not None else None,
                    "theta_ja_c_per_w": theta_ja,
                    "tj_c": round(tj_c, 2) if tj_c is not None else None,
                    "tj_limit_c": tj_limit,
                    "reasons": reasons,
                    "status": status,
                }
            )

        elif spec and spec.get("category") == "buck":
            vin_net = pin_to_net.get("VIN") or pin_to_net.get("PVIN")
            vout_net = op.get("buck_output_net", {}).get(ref) if isinstance(op.get("buck_output_net"), dict) else None
            if not vout_net:
                vout_net = pin_to_net.get("VOUT") or pin_to_net.get("VOS")
            if not vout_net:
                # Topologically trace SW/LX pin through series buck inductor to regulated output rail
                sw_net = pin_to_net.get("SW") or pin_to_net.get("LX") or pin_to_net.get("PH")
                if sw_net:
                    for peer_ref, _, _ in net_members.get(sw_net, []):
                        if peer_ref == ref:
                            continue
                        peer_part = parts_by_id.get(peer_ref)
                        if not peer_part:
                            continue
                        peer_spec = ratings.get(str(peer_part.get("mpn") or ""))
                        if peer_spec and peer_spec.get("category") == "inductor":
                            other_nets = [
                                str(n) for n in (peer_part.get("bind") or {}).values() if str(n) != sw_net
                            ]
                            if len(other_nets) == 1:
                                vout_net = other_nets[0]
                                break
            v_in = rail_voltages.get(vin_net) if vin_net else None
            v_out = rail_voltages.get(vout_net) if vout_net else None
            i_out_ma = ic_currents_ma.get(ref)
            if i_out_ma is None and vout_net:
                i_out_ma = rail_currents_ma.get(vout_net)
            eta = float(spec.get("eta_typ", 0.88))
            theta_ja = float(spec.get("theta_ja_c_per_w") or PACKAGE_THETA_JA.get(pkg_kind, 120.0))
            tj_limit = min(tj_max_default, float(spec.get("tj_max_c", 125.0)))
            iout_max_a = spec.get("iout_max_a")

            if v_out is not None and i_out_ma is not None and ambient_max_c is not None:
                i_out_a = i_out_ma * 1e-3
                p_out = v_out * i_out_a
                p_diss = p_out * (1.0 / eta - 1.0)
                tj_c = ambient_max_c + p_diss * theta_ja
                over_i = (iout_max_a is not None) and (i_out_a > float(iout_max_a))
                status = "FAIL" if (tj_c > tj_limit or over_i) else "PASS"
                reasons = []
                if tj_c > tj_limit:
                    reasons.append(f"Tj={tj_c:.1f}C > {tj_limit:.1f}C")
                if over_i:
                    reasons.append(f"Iout={i_out_a:.3f}A > {iout_max_a}A")
            else:
                p_diss = None
                tj_c = None
                status = "UNKNOWN"
                reasons = ["missing_buck_vout_or_load_current"]
                gaps.append(f"missing_buck_operating_point:{ref}")

            thermal_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "category": "buck",
                    "package": pkg_kind,
                    "vin_v": v_in,
                    "vout_v": v_out,
                    "eta": eta,
                    "i_load_ma": round(i_out_ma, 3) if i_out_ma is not None else None,
                    "p_diss_w": round(p_diss, 4) if p_diss is not None else None,
                    "theta_ja_c_per_w": theta_ja,
                    "tj_c": round(tj_c, 2) if tj_c is not None else None,
                    "tj_limit_c": tj_limit,
                    "reasons": reasons,
                    "status": status,
                }
            )

        elif spec and spec.get("category") == "ic":
            theta_ja = float(spec.get("theta_ja_c_per_w") or PACKAGE_THETA_JA.get(pkg_kind, 110.0))
            tj_limit = min(tj_max_default, float(spec.get("tj_max_c", 125.0)))
            p_diss = ic_power_w.get(ref)
            if p_diss is None and ref in ic_currents_ma:
                # Find supply rail voltage for this IC
                v_ic = None
                for pname, n in pin_to_net.items():
                    if re.fullmatch(r"VCC|VDD\d*|VDDA|VIN", pname) and n in rail_voltages:
                        v_ic = rail_voltages[n]
                        break
                if v_ic is not None:
                    p_diss = v_ic * (ic_currents_ma[ref] * 1e-3)

            if p_diss is not None and ambient_max_c is not None:
                tj_c = ambient_max_c + p_diss * theta_ja
                status = "FAIL" if tj_c > tj_limit else "PASS"
                reasons = [f"Tj={tj_c:.1f}C > {tj_limit:.1f}C"] if tj_c > tj_limit else []
            else:
                tj_c = None
                status = "UNKNOWN"
                reasons = ["missing_ic_power_dissipation"]

            thermal_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "category": "ic",
                    "package": pkg_kind,
                    "p_diss_w": round(p_diss, 4) if p_diss is not None else None,
                    "theta_ja_c_per_w": theta_ja,
                    "tj_c": round(tj_c, 2) if tj_c is not None else None,
                    "tj_limit_c": tj_limit,
                    "reasons": reasons,
                    "status": status,
                }
            )

        elif (spec and spec.get("category") == "resistor") or re.match(r"^R0\d|^R1\d|^R2\d", pkg_kind):
            r_ohm = spec.get("resistance_ohm") if spec else None
            p_rated = spec.get("rated_w") if spec else RESISTOR_PACKAGE_POWER_W.get(pkg_kind)
            p_limit = (p_rated * res_derating_max) if p_rated is not None else None
            p_diss = None
            basis = "unknown"

            if ref in resistor_currents_ma and r_ohm is not None:
                i_a = resistor_currents_ma[ref] * 1e-3
                p_diss = i_a * i_a * float(r_ohm)
                basis = "operating_conditions_current"
            elif ref in resistor_voltages_v and r_ohm is not None:
                vr = resistor_voltages_v[ref]
                p_diss = (vr * vr) / float(r_ohm)
                basis = "operating_conditions_voltage"
            elif r_ohm is not None and len(bind) == 2:
                n0, n1 = [str(v) for v in bind.values()]
                if n0 in rail_voltages and n1 in rail_voltages:
                    vr = abs(rail_voltages[n0] - rail_voltages[n1])
                    p_diss = (vr * vr) / float(r_ohm)
                    basis = f"rail_to_rail:{n0}-{n1}"
                else:
                    # Check series LED limiter (known rail -> R -> LED -> GND)
                    for r_rail, r_mid in ((n0, n1), (n1, n0)):
                        if r_rail in rail_voltages and rail_voltages[r_rail] > 0:
                            others = [m[0] for m in net_members[r_mid] if m[0] != ref]
                            if len(others) == 1:
                                led_part = parts_by_id[others[0]]
                                led_spec = ratings.get(str(led_part.get("mpn") or ""))
                                if led_spec and led_spec.get("category") == "led":
                                    led_nets = set(str(v) for v in (led_part.get("bind") or {}).values())
                                    if board.get("ground") in led_nets:
                                        vf_min = float(led_spec.get("vf_min_v", 1.8))
                                        vr = max(0.0, rail_voltages[r_rail] - vf_min)
                                        p_diss = (vr * vr) / float(r_ohm)
                                        basis = f"series_led:{others[0]}"
                                        break
                        # Check digital pull-up (rail -> R -> IC pin; worst-case active low)
                        if p_diss is None and r_rail in rail_voltages and rail_voltages[r_rail] > 0:
                            if r_mid in inferred_signal_v and inferred_signal_v[r_mid][1].startswith("pullup_via:"):
                                vr = rail_voltages[r_rail]
                                p_diss = (vr * vr) / float(r_ohm)
                                basis = f"worst_case_pullup_short_to_gnd:{r_rail}"
                                break

            if p_diss is not None and p_limit is not None:
                util_pct = (p_diss / p_rated) * 100.0
                r_status = "FAIL" if p_diss > p_limit else "PASS"
            else:
                util_pct = None
                r_status = "UNKNOWN"

            row = {
                "ref": ref,
                "mpn": mpn,
                "category": "resistor",
                "package": pkg_kind,
                "resistance_ohm": r_ohm,
                "p_diss_mw": round(p_diss * 1e3, 4) if p_diss is not None else None,
                "p_rated_mw": round(p_rated * 1e3, 2) if p_rated is not None else None,
                "p_limit_mw": round(p_limit * 1e3, 2) if p_limit is not None else None,
                "utilization_pct": round(util_pct, 2) if util_pct is not None else None,
                "basis": basis,
                "status": r_status,
            }
            resistor_power_by_ref[ref] = row
            if p_diss is not None or ref in resistor_currents_ma or ref in resistor_voltages_v:
                thermal_rows.append(row)

    # =========================================================================
    # CHECK (d): Component Voltage / Power / MLCC DC Bias Derating Audit
    # =========================================================================
    derating_rows: list[dict[str, Any]] = []
    unknown_mpns: set[str] = set()
    dc_bias_advisories: list[str] = []

    for p in parts:
        ref = str(p["id"])
        mpn = str(p.get("mpn") or "")
        pkg_kind = str((p.get("package") or {}).get("kind") or "").upper()
        spec = ratings.get(mpn)
        bind = p.get("bind") or {}
        sites = (p.get("package") or {}).get("sites") or []

        if spec is None:
            unknown_mpns.add(mpn)
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "unknown",
                    "status": "UNKNOWN",
                    "reason": "mpn_not_in_curated_ratings_table",
                }
            )
            continue

        cat = spec.get("category")

        if cat == "capacitor":
            rated_v = float(spec["rated_v"])
            diel = str(spec.get("dielectric") or "UNKNOWN").upper()
            nets_c = [str(v) for v in bind.values()]
            applied_v: float | None = None
            v_basis = "unknown"
            if len(nets_c) == 2:
                v0 = rail_voltages.get(nets_c[0])
                v1 = rail_voltages.get(nets_c[1])
                if v0 is None and nets_c[0] in inferred_signal_v:
                    v0 = inferred_signal_v[nets_c[0]][0]
                    v_basis = inferred_signal_v[nets_c[0]][1]
                if v1 is None and nets_c[1] in inferred_signal_v:
                    v1 = inferred_signal_v[nets_c[1]][0]
                    v_basis = inferred_signal_v[nets_c[1]][1]
                if v0 is not None and v1 is not None:
                    applied_v = abs(v0 - v1)
                    if v_basis == "unknown":
                        v_basis = f"nets:{nets_c[0]}-{nets_c[1]}"

            dc_bias_adv = False
            if applied_v is None:
                c_status = "UNKNOWN"
                ratio = None
                util_pct = None
                reason = "unknown_applied_voltage"
            elif applied_v == 0.0:
                c_status = "PASS"
                ratio = math.inf
                util_pct = 0.0
                reason = "zero_dc_bias"
            else:
                ratio = rated_v / applied_v
                util_pct = (applied_v / rated_v) * 100.0
                high_k = diel in ("X5R", "X7R", "X6S", "Y5V", "Z5U")
                small_mlcc = pkg_kind in ("C0402", "C0603", "C0805", "0402", "0603", "0805")
                if high_k and small_mlcc and util_pct > 50.0:
                    dc_bias_adv = True
                    dc_bias_advisories.append(
                        f"{ref} ({mpn} {pkg_kind} {diel} {rated_v:g}V @ {applied_v:g}V = {util_pct:.1f}%)"
                    )
                if applied_v > rated_v:
                    c_status = "FAIL"
                    reason = f"over_voltage:{applied_v:.2f}V>{rated_v:.2f}V"
                elif ratio < cap_min_v_ratio:
                    c_status = "FAIL"
                    reason = f"insufficient_derating_ratio:{ratio:.2f}x<{cap_min_v_ratio:.2f}x"
                else:
                    c_status = "PASS"
                    reason = "dc_bias_advisory" if dc_bias_adv else "ok"

            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "capacitor",
                    "capacitance": spec.get("capacitance"),
                    "dielectric": diel,
                    "rated_v": rated_v,
                    "applied_v": round(applied_v, 3) if applied_v is not None else None,
                    "voltage_ratio": round(ratio, 2) if (ratio is not None and math.isfinite(ratio)) else None,
                    "utilization_pct": round(util_pct, 2) if util_pct is not None else None,
                    "dc_bias_advisory": dc_bias_adv,
                    "basis": v_basis,
                    "reason": reason,
                    "status": c_status,
                }
            )

        elif cat == "resistor":
            rp = resistor_power_by_ref.get(ref) or {}
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "resistor",
                    "resistance_ohm": spec.get("resistance_ohm"),
                    "rated_w": spec.get("rated_w"),
                    "p_diss_mw": rp.get("p_diss_mw"),
                    "p_limit_mw": rp.get("p_limit_mw"),
                    "utilization_pct": rp.get("utilization_pct"),
                    "basis": rp.get("basis", "unknown"),
                    "status": rp.get("status", "UNKNOWN"),
                }
            )

        elif cat in ("ic", "ldo", "buck", "esd"):
            v_min = spec.get("vin_min_v", spec.get("vdd_min_v"))
            v_max = spec.get("vin_max_v", spec.get("vdd_max_v"))
            v_abs = spec.get("vin_abs_max_v", spec.get("vdd_abs_max_v", spec.get("v_abs_max_v")))
            supply_checks = []
            for s in sites:
                pid, pname, prole = str(s[0]), str(s[1]).upper(), str(s[2]).lower()
                if pid not in bind:
                    continue
                is_supply_in = (
                    (cat in ("ldo", "buck") and pname in ("VIN", "PVIN", "IN"))
                    or (
                        cat == "ic"
                        and (
                            prole in ("power", "power_in")
                            or re.fullmatch(r"VCC\d*|VDD\d*|VDDA|VDDIO|VBAT|VREF_P|VIN|VS|VP|IN", pname)
                        )
                    )
                    or (cat == "esd" and pname in ("VBUS", "VCC", "VDD"))
                )
                if not is_supply_in:
                    continue
                net = str(bind[pid])
                vr = rail_voltages.get(net)
                supply_checks.append((pname, net, vr))

            if not supply_checks:
                # e.g. ESD2CAN24DBZRQ1 (bus protection only, no VCC pin)
                if cat == "esd" and "vrwm_v" in spec:
                    # Check if any bound IO net has known voltage > vrwm
                    io_vs = [
                        (str(bind[str(s[0])]), rail_voltages.get(str(bind[str(s[0])]), signal_voltages_v.get(str(bind[str(s[0])]))))
                        for s in sites
                        if str(s[0]) in bind and str(bind[str(s[0])]) != board.get("ground")
                    ]
                    known_io = [v for _, v in io_vs if v is not None]
                    if not known_io:
                        ic_status, reason = "UNKNOWN", "no_bus_voltage_supplied"
                    elif any(v > float(spec["vrwm_v"]) for v in known_io):
                        ic_status, reason = "FAIL", f"bus_voltage_exceeds_vrwm_{spec['vrwm_v']}V"
                    else:
                        ic_status, reason = "PASS", "within_vrwm"
                else:
                    ic_status, reason = "UNKNOWN", "no_supply_pin_identified"
            else:
                known_vs = [vr for _, _, vr in supply_checks if vr is not None]
                if len(known_vs) < len(supply_checks):
                    ic_status, reason = "UNKNOWN", "missing_supply_rail_voltage"
                elif v_abs is not None and any(vr > float(v_abs) for vr in known_vs):
                    ic_status, reason = "FAIL", f"supply_exceeds_abs_max_{v_abs}V"
                elif v_max is not None and any(vr > float(v_max) for vr in known_vs):
                    ic_status, reason = "FAIL", f"supply_exceeds_recommended_max_{v_max}V"
                elif v_min is not None and any(vr < float(v_min) for vr in known_vs):
                    ic_status, reason = "FAIL", f"supply_below_recommended_min_{v_min}V"
                else:
                    ic_status, reason = "PASS", "within_recommended_operating_range"

            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": cat,
                    "supply_pins": [{"pin": pn, "net": nt, "v": vr} for pn, nt, vr in supply_checks],
                    "recommended_range_v": [v_min, v_max] if (v_min is not None or v_max is not None) else None,
                    "abs_max_v": v_abs,
                    "reason": reason,
                    "status": ic_status,
                }
            )

        elif cat == "led":
            # Check LED forward current when driven by a known series resistor
            led_nets = [str(v) for v in bind.values() if str(v) != board.get("ground")]
            if_ma = None
            l_status = "UNKNOWN"
            reason = "unknown_drive_current"
            if len(led_nets) == 1:
                anode_net = led_nets[0]
                series_res = [
                    m[0]
                    for m in net_members[anode_net]
                    if m[0] != ref and (ratings.get(str(parts_by_id[m[0]].get("mpn") or "")) or {}).get("category") == "resistor"
                ]
                if len(series_res) == 1:
                    r_part = parts_by_id[series_res[0]]
                    r_spec = ratings[str(r_part["mpn"])]
                    r_other = [str(v) for v in (r_part.get("bind") or {}).values() if str(v) != anode_net]
                    if len(r_other) == 1:
                        v_drv = rail_voltages.get(r_other[0])
                        if v_drv is None and r_other[0] in inferred_signal_v:
                            v_drv = inferred_signal_v[r_other[0]][0]
                        if v_drv is not None:
                            if_ma = max(0.0, (v_drv - float(spec["vf_min_v"])) / float(r_spec["resistance_ohm"])) * 1e3
                            if if_ma > float(spec["if_max_ma"]):
                                l_status, reason = "FAIL", f"If={if_ma:.1f}mA>{spec['if_max_ma']}mA"
                            else:
                                l_status, reason = "PASS", "within_if_max"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "led",
                    "est_if_ma": round(if_ma, 3) if if_ma is not None else None,
                    "if_max_ma": spec.get("if_max_ma"),
                    "reason": reason,
                    "status": l_status,
                }
            )

        elif cat == "connector":
            # Check connector rails against rated voltage & current
            conn_nets = sorted(set(str(v) for v in bind.values()))
            max_v = max((rail_voltages[n] for n in conn_nets if n in rail_voltages), default=None)
            max_i_a = max((rail_currents_ma[n] * 1e-3 for n in conn_nets if n in rail_currents_ma), default=None)
            v_ok = max_v is None or max_v <= float(spec["v_rated_v"])
            i_ok = max_i_a is None or max_i_a <= float(spec["i_rated_a"])
            if not v_ok or not i_ok:
                cn_status, reason = "FAIL", "connector_rating_exceeded"
            elif max_v is None and max_i_a is None:
                cn_status, reason = "UNKNOWN", "no_port_voltage_or_current_supplied"
            else:
                cn_status, reason = "PASS", "within_connector_ratings"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "connector",
                    "v_rated_v": spec.get("v_rated_v"),
                    "i_rated_a": spec.get("i_rated_a"),
                    "observed_max_v": max_v,
                    "observed_max_i_a": round(max_i_a, 4) if max_i_a is not None else None,
                    "reason": reason,
                    "status": cn_status,
                }
            )
        elif cat in ("inductor", "ferrite_bead"):
            part_nets = sorted(set(str(v) for v in bind.values()))
            i_lim = float(spec.get("i_rms_a", spec.get("i_sat_a", spec.get("i_rated_a", 0.0))))
            obs_i = max((rail_currents_ma[n] * 1e-3 for n in part_nets if n in rail_currents_ma), default=None)
            if obs_i is None:
                m_status, reason = "UNKNOWN", "no_series_current_supplied"
            elif obs_i > i_lim:
                m_status, reason = "FAIL", f"current_{obs_i:.3f}A_exceeds_rated_{i_lim:.2f}A"
            else:
                m_status, reason = "PASS", "within_current_rating"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": cat,
                    "i_rated_a": i_lim,
                    "observed_max_i_a": round(obs_i, 4) if obs_i is not None else None,
                    "reason": reason,
                    "status": m_status,
                }
            )

        elif cat == "diode":
            part_nets = sorted(set(str(v) for v in bind.values()))
            vrrm = float(spec["vrrm_v"])
            if_max = float(spec["if_max_a"])
            obs_v = max((rail_voltages[n] for n in part_nets if n in rail_voltages), default=None)
            obs_i = max((rail_currents_ma[n] * 1e-3 for n in part_nets if n in rail_currents_ma), default=None)
            if (obs_v is not None and obs_v > vrrm) or (obs_i is not None and obs_i > if_max):
                d_status, reason = "FAIL", "diode_voltage_or_current_exceeded"
            elif obs_v is None and obs_i is None:
                d_status, reason = "UNKNOWN", "no_diode_voltage_or_current_supplied"
            else:
                d_status, reason = "PASS", "within_diode_ratings"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "diode",
                    "vrrm_v": vrrm,
                    "if_max_a": if_max,
                    "observed_max_v": obs_v,
                    "observed_max_i_a": round(obs_i, 4) if obs_i is not None else None,
                    "reason": reason,
                    "status": d_status,
                }
            )

        elif cat == "mosfet":
            part_nets = sorted(set(str(v) for v in bind.values()))
            vds_max = float(spec["vds_max_v"])
            obs_v = max((rail_voltages[n] for n in part_nets if n in rail_voltages), default=None)
            if obs_v is None:
                q_status, reason = "UNKNOWN", "no_mosfet_voltage_supplied"
            elif obs_v > vds_max:
                q_status, reason = "FAIL", f"vds_{obs_v:.2f}V_exceeds_{vds_max:.1f}V"
            else:
                q_status, reason = "PASS", "within_vds_rating"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "mosfet",
                    "vds_max_v": vds_max,
                    "id_max_a": spec.get("id_max_a"),
                    "observed_max_v": obs_v,
                    "reason": reason,
                    "status": q_status,
                }
            )

        elif cat == "switch":
            part_nets = sorted(set(str(v) for v in bind.values()))
            v_rated = float(spec["v_rated_v"])
            obs_vs = [
                rail_voltages[n] if n in rail_voltages else inferred_signal_v[n][0]
                for n in part_nets
                if n in rail_voltages or n in inferred_signal_v
            ]
            obs_v = max(obs_vs, default=None)
            if obs_v is None:
                sw_status, reason = "UNKNOWN", "no_switch_voltage_supplied"
            elif obs_v > v_rated:
                sw_status, reason = "FAIL", f"switch_v_{obs_v:.2f}V_exceeds_{v_rated:.1f}V"
            else:
                sw_status, reason = "PASS", "within_switch_ratings"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": "switch",
                    "v_rated_v": v_rated,
                    "i_rated_a": spec.get("i_rated_a"),
                    "observed_max_v": obs_v,
                    "reason": reason,
                    "status": sw_status,
                }
            )

        elif cat in ("optocoupler", "shunt_ref"):
            part_nets = sorted(set(str(v) for v in bind.values()))
            v_lim = float(spec.get("vceo_max_v", spec.get("vka_max_v", 36.0)))
            obs_v = max((rail_voltages[n] for n in part_nets if n in rail_voltages), default=None)
            if obs_v is None:
                o_status, reason = "UNKNOWN", "no_operating_voltage_supplied"
            elif obs_v > v_lim:
                o_status, reason = "FAIL", f"voltage_{obs_v:.2f}V_exceeds_{v_lim:.1f}V"
            else:
                o_status, reason = "PASS", "within_voltage_rating"
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": cat,
                    "v_max_v": v_lim,
                    "observed_max_v": obs_v,
                    "reason": reason,
                    "status": o_status,
                }
            )

        else:
            derating_rows.append(
                {
                    "ref": ref,
                    "mpn": mpn,
                    "package": pkg_kind,
                    "category": cat,
                    "reason": "passive_timing_check_requires_bench_oscillation_margin",
                    "status": "UNKNOWN",
                }
            )

    if unknown_mpns:
        gaps.append(f"unknown_mpn_ratings:{','.join(sorted(unknown_mpns))}")

    # =========================================================================
    # CHECK (e): Return Path / Solid Reference Plane Continuity Screen
    # =========================================================================
    planes = {int(k): str(v) for k, v in (board.get("planes") or {}).items()}
    diff_pair_nets: set[str] = set()
    for dp in board.get("diff_pairs") or []:
        for n in dp.get("nets") or []:
            diff_pair_nets.add(str(n))

    hs_nets: set[str] = set(diff_pair_nets)
    for net in routes_by_net:
        if net in power_nets:
            continue
        if re.search(
            r"(?:USB_.*D[PM]|CAN_[HL]|RS485_[AB]|ETH|RMII|MDIO|MDC|CLK|SCK|HSE|SWCLK|MIPI|PCIE|PER\d|PET\d|DDR)",
            net,
            re.I,
        ):
            hs_nets.add(net)

    npth_list = board.get("npth") or []
    cutout_rects = [
        (float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1]))
        for lo, hi in (board.get("cutouts") or [])
    ]

    # Collect plane via positions and inter-plane decoupling capacitor positions
    plane_via_pts: dict[str, list[tuple[float, float]]] = {}
    for pnet in set(planes.values()):
        plane_via_pts[pnet] = [
            (float(v["at"][0]), float(v["at"][1]))
            for v in (routes_by_net.get(pnet) or {}).get("vias") or []
        ]
    decap_pair_pts: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    for p in parts:
        mpn = str(p.get("mpn") or "")
        spec = ratings.get(mpn)
        pkg_k = str((p.get("package") or {}).get("kind") or "").upper()
        if (spec and spec.get("category") == "capacitor") or re.match(r"^C0\d|^C1\d|^C2\d", pkg_k):
            cnets = sorted(set(str(v) for v in (p.get("bind") or {}).values()))
            if len(cnets) == 2:
                decap_pair_pts[(cnets[0], cnets[1])].append((float(p["at"][0]), float(p["at"][1])))

    return_path_rows: list[dict[str, Any]] = []
    for net in sorted(hs_nets):
        route = routes_by_net.get(net)
        if not route:
            continue
        lines = route.get("lines") or []
        vias = route.get("vias") or []
        total_mm = 0.0
        unreferenced_mm = 0.0
        void_crossings = 0
        layers_used: set[int] = set()
        ref_planes_used: dict[int, list[str]] = {}
        ref_plane_nets: dict[int, set[str]] = {}

        for seg in lines:
            a, b, layer = seg[0], seg[1], int(seg[2])
            seg_mm = math.hypot(b[0] - a[0], b[1] - a[1]) * 1e-3
            if seg_mm <= 1e-6:
                continue
            total_mm += seg_mm
            layers_used.add(layer)
            adj_planes = [pl for pl in (layer - 1, layer + 1) if pl in planes]
            ref_planes_used[layer] = [f"L{pl}:{planes[pl]}" for pl in adj_planes]
            ref_plane_nets[layer] = {planes[pl] for pl in adj_planes}
            if not adj_planes:
                unreferenced_mm += seg_mm

            # Check crossing over NPTH mounting holes or board cutouts
            for at, dia in npth_list:
                if _point_to_seg_dist_um(float(at[0]), float(at[1]), a, b) < float(dia) * 0.5 + 150.0:
                    void_crossings += 1
            for crect in cutout_rects:
                if _seg_intersects_rect(a, b, crect):
                    void_crossings += 1

        # Check return-path stitching at layer-transition vias:
        # - Same reference net on both sides -> need stitching via of that plane net within 5 mm
        # - Different reference nets (e.g. L2:GND <-> L3:V3V3) -> need decoupling cap bridging the two planes within 8 mm
        stitch_advisories = 0
        if len(layers_used) > 1 and vias:
            layer_list = sorted(layers_used)
            all_ref_nets = set().union(*(ref_plane_nets.get(l, set()) for l in layer_list))
            for v in vias:
                vx, vy = float(v["at"][0]), float(v["at"][1])
                if len(all_ref_nets) == 1:
                    rnet = next(iter(all_ref_nets))
                    nearest = min(
                        (math.hypot(vx - gx, vy - gy) for gx, gy in plane_via_pts.get(rnet, [])),
                        default=math.inf,
                    )
                    if nearest > 5000.0:
                        stitch_advisories += 1
                elif len(all_ref_nets) >= 2:
                    pair = tuple(sorted(all_ref_nets)[:2])
                    nearest = min(
                        (math.hypot(vx - cx, vy - cy) for cx, cy in decap_pair_pts.get(pair, [])),
                        default=math.inf,
                    )
                    if nearest > 8000.0:
                        stitch_advisories += 1

        solid_pct = (100.0 * (total_mm - unreferenced_mm) / total_mm) if total_mm > 0 else 100.0
        if unreferenced_mm > 1e-6 or void_crossings > 0:
            rp_status = "FAIL"
        elif stitch_advisories > 0:
            rp_status = "ADVISORY"
        else:
            rp_status = "PASS"

        return_path_rows.append(
            {
                "net": net,
                "is_diff_pair": net in diff_pair_nets,
                "total_length_mm": round(total_mm, 3),
                "layers_used": sorted(layers_used),
                "adjacent_ref_planes": {f"L{k}": v for k, v in sorted(ref_planes_used.items())},
                "adjacent_solid_plane_pct": round(solid_pct, 2),
                "void_crossings": void_crossings,
                "layer_transitions": len(vias),
                "ref_plane_stitch_advisories": stitch_advisories,
                "status": rp_status,
            }
        )

    # =========================================================================
    # Aggregate Check Verdicts & Summary
    # =========================================================================
    def _agg(rows: list[dict[str, Any]], *, allow_partial_unknown_pass: bool = False) -> str:
        if not rows:
            return "UNKNOWN"
        statuses = {r["status"] for r in rows}
        if "FAIL" in statuses:
            return "FAIL"
        if allow_partial_unknown_pass:
            # For thermal / component derating: if any item is UNKNOWN, keep UNKNOWN unless zero unknown
            if "UNKNOWN" in statuses:
                return "UNKNOWN"
        elif "UNKNOWN" in statuses:
            return "UNKNOWN"
        if "ADVISORY" in statuses:
            return "ADVISORY"
        return "PASS"

    dc_status_all = _agg(dc_rows)
    ipc_status_all = _agg(ipc_rows)

    # Thermal check: regulators (LDO/Buck) MUST have known Tj; IC/resistor items checked too
    reg_rows = [r for r in thermal_rows if r.get("category") in ("ldo", "buck")]
    if any(r["status"] == "FAIL" for r in thermal_rows):
        thermal_status_all = "FAIL"
    elif any(r["status"] == "UNKNOWN" for r in reg_rows):
        thermal_status_all = "UNKNOWN"
    elif any(r["status"] == "PASS" for r in thermal_rows):
        thermal_status_all = "PASS" if all(r["status"] != "UNKNOWN" for r in thermal_rows) else "PASS_PARTIAL_UNKNOWN"
    else:
        thermal_status_all = "UNKNOWN"

    # Component derating check
    if any(r["status"] == "FAIL" for r in derating_rows):
        derating_status_all = "FAIL"
    elif unknown_mpns:
        derating_status_all = "UNKNOWN"
    elif all(r["status"] == "PASS" for r in derating_rows):
        derating_status_all = "PASS"
    else:
        derating_status_all = "PASS_PARTIAL_UNKNOWN"

    rp_status_all = _agg(return_path_rows) if return_path_rows else "PASS"

    # =========================================================================
    # CHECK (f): AC PDN Decoupling Loop Inductance & Diff-Pair GND Stitching
    # =========================================================================
    pdn_stitch_check = _audit_pdn_and_stitching(design, routes_by_net, ratings, op)

    checks = {
        "dc_resistance_and_drop": {
            "status": dc_status_all,
            "limit_drop_pct": round(dc_drop_max * 100.0, 2),
            "nets": dc_rows,
        },
        "ipc2152_ampacity": {
            "status": ipc_status_all,
            "curve": "IPC-2152 conservative still-air analytical (k_outer=0.048, k_inner=0.024, b=0.44, c=0.725)",
            "limit_delta_t_c": max_temp_rise_c,
            "nets": ipc_rows,
        },
        "thermal_dissipation_and_tj": {
            "status": thermal_status_all,
            "ambient_max_c": ambient_max_c,
            "tj_limit_c": tj_max_default,
            "resistor_derating_limit_pct": round(res_derating_max * 100.0, 1),
            "items": thermal_rows,
        },
        "component_derating": {
            "status": derating_status_all,
            "cap_min_voltage_ratio": cap_min_v_ratio,
            "unknown_mpns": sorted(unknown_mpns),
            "mlcc_dc_bias_advisories": dc_bias_advisories,
            "parts": derating_rows,
        },
        "return_path_continuity": {
            "status": rp_status_all,
            "planes": {f"L{k}": v for k, v in sorted(planes.items())},
            "nets": return_path_rows,
        },
        "pdn_decoupling_and_stitching": pdn_stitch_check,
    }

    check_statuses = {k: v["status"] for k, v in checks.items()}
    fail_count = sum(1 for s in check_statuses.values() if s == "FAIL")
    unknown_count = sum(1 for s in check_statuses.values() if s == "UNKNOWN")
    partial_count = sum(1 for s in check_statuses.values() if s == "PASS_PARTIAL_UNKNOWN")
    advisory_count = sum(1 for s in check_statuses.values() if s == "ADVISORY")
    pass_count = sum(1 for s in check_statuses.values() if s == "PASS")

    if fail_count > 0:
        overall_status = "FAIL"
    elif unknown_count > 0:
        overall_status = "UNKNOWN"
    elif partial_count > 0 or advisory_count > 0:
        overall_status = "PASS_WITH_GAPS"
    else:
        overall_status = "PASS_SCREENED"

    # Always preserve honest offline-vs-qualified evidence gaps
    remaining_gaps = sorted(
        set(
            gaps
            + [
                "unmeasured_hardware_bringup",
                "no_3d_fullwave_si_emc_signoff",
                "no_transient_inrush_or_surge_proof",
                "no_thermal_chamber_or_ir_thermography",
            ]
        )
    )

    return {
        "schema": "L4ElectricalAudit/1",
        "measured": False,
        "qualified": False,
        "design_sha256": design_sha256,
        "receipt_verified": receipt_verified,
        "operating_conditions": {
            "ambient_max_c": ambient_max_c,
            "dc_path_drop_fraction_max": dc_drop_max,
            "max_temperature_rise_c": max_temp_rise_c,
            "tj_max_c": tj_max_default,
            "resistor_power_derating_max": res_derating_max,
            "rail_voltages_v": rail_voltages,
            "rail_currents_ma": rail_currents_ma,
        },
        "checks": checks,
        "summary": {
            "overall_status": overall_status,
            "checks_by_status": check_statuses,
            "pass_count": pass_count,
            "partial_count": partial_count,
            "advisory_count": advisory_count,
            "unknown_count": unknown_count,
            "fail_count": fail_count,
            "mlcc_dc_bias_advisory_count": len(dc_bias_advisories),
            "unknown_mpn_count": len(unknown_mpns),
        },
        "remaining_evidence_gaps": remaining_gaps,
        "scope": "Offline physics-based L4 electrical, IPC-2152 ampacity, thermal Tj, component derating, and return-path screening; not a substitute for full-wave SI/EMC simulation or physical hardware qualification.",
    }


def _load_design_and_receipt(source: Path) -> tuple[dict[str, Any], str, bool | None, Path]:
    if source.is_dir():
        design_path = source / "design.json"
        receipt_path = source / "receipt.json"
        base_dir = source
    else:
        design_path = source
        receipt_path = source.parent / "receipt.json"
        base_dir = source.parent
    if not design_path.is_file():
        raise FileNotFoundError(f"Missing design.json at {design_path}")
    raw = design_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    receipt_verified: bool | None = None
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_bytes())
        expected = (receipt.get("entries") or {}).get("design.json")
        if expected:
            if expected != digest:
                raise ValueError(f"Receipt SHA-256 mismatch for design.json ({digest[:12]} != {expected[:12]})")
            receipt_verified = True
    return json.loads(raw), digest, receipt_verified, base_dir


def audit_project(
    source: Path,
    operating_conditions: dict[str, Any] | None = None,
    *,
    out_path: Path | None = None,
    write_output: bool = True,
) -> dict[str, Any]:
    """Load design.json (+ optional receipt.json), run L4 audit, and write l4_electrical_audit.json."""
    design, digest, receipt_ok, base_dir = _load_design_and_receipt(source)
    report = audit_design(
        design,
        operating_conditions=operating_conditions,
        design_sha256=digest,
        receipt_verified=receipt_ok,
    )
    if write_output:
        target = out_path or (base_dir / "l4_electrical_audit.json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _run_self_test() -> dict[str, Any]:
    """Run positive and negative counterexample verification suite."""
    repo_root = Path(__file__).resolve().parent.parent
    stage4_dir = repo_root / "build" / "stm32-industrial-can-rs485-usbc-4L"
    results: dict[str, Any] = {}

    # 1. Positive case: Stage 4 board with explicit industrial operating conditions
    if (stage4_dir / "design.json").is_file():
        design_s4, digest_s4, rec_ok, _ = _load_design_and_receipt(stage4_dir)
        s4_cond = {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V_USB": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V_USB": 180.0, "V3V3": 160.0, "GND": 180.0},
            "ic_currents_ma": {"U_MCU": 45.0, "U_CAN": 35.0, "U_RS485": 35.0, "U_FLASH": 20.0},
            "resistor_voltages_v": {
                "R_CAN_TERM": 2.0,
                "R_485_TERM": 2.0,
                "R_CC1": 1.6,
                "R_CC2": 0.0,
                "R_AIN0": 3.3,
                "R_AIN1": 3.3,
                "R_AIN2": 3.3,
                "R_USB_DP": 0.3,
                "R_USB_DM": 0.3,
                "R_LED_ACT": 1.5,
            },
            "signal_voltages_v": {
                "AIN0_FILT": 3.3,
                "AIN1_FILT": 3.3,
                "AIN2_FILT": 3.3,
                "HSE_IN": 1.8,
                "HSE_OUT": 1.8,
                "CAN_H": 3.5,
                "CAN_L": 1.5,
                "RS485_A": 3.3,
                "RS485_B": 0.0,
            },
        }
        rep_pos = audit_design(design_s4, s4_cond, design_sha256=digest_s4, receipt_verified=rec_ok)
        assert rep_pos["schema"] == "L4ElectricalAudit/1"
        assert rep_pos["measured"] is False and rep_pos["qualified"] is False
        assert rep_pos["checks"]["dc_resistance_and_drop"]["status"] == "PASS", rep_pos["checks"]["dc_resistance_and_drop"]
        assert rep_pos["checks"]["ipc2152_ampacity"]["status"] == "PASS", rep_pos["checks"]["ipc2152_ampacity"]
        assert rep_pos["checks"]["thermal_dissipation_and_tj"]["status"] == "PASS", rep_pos["checks"]["thermal_dissipation_and_tj"]
        assert rep_pos["checks"]["component_derating"]["status"] in ("PASS", "PASS_PARTIAL_UNKNOWN")
        assert rep_pos["checks"]["return_path_continuity"]["status"] in ("PASS", "ADVISORY"), rep_pos["checks"]["return_path_continuity"]
        assert all(
            n["status"] == "PASS"
            for n in rep_pos["checks"]["return_path_continuity"]["nets"]
            if n["is_diff_pair"]
        )
        assert rep_pos["summary"]["fail_count"] == 0
        results["positive_stage4_with_conditions"] = {
            "overall_status": rep_pos["summary"]["overall_status"],
            "checks": rep_pos["summary"]["checks_by_status"],
            "v5v_dc": next(n for n in rep_pos["checks"]["dc_resistance_and_drop"]["nets"] if n["net"] == "V5V_USB"),
            "v3v3_dc": next(n for n in rep_pos["checks"]["dc_resistance_and_drop"]["nets"] if n["net"] == "V3V3"),
            "u_ldo_tj_c": next(i["tj_c"] for i in rep_pos["checks"]["thermal_dissipation_and_tj"]["items"] if i["ref"] == "U_LDO"),
        }

        # 2. Honest UNKNOWN case: Stage 4 board with NO load currents supplied
        rep_unk = audit_design(design_s4, {}, design_sha256=digest_s4, receipt_verified=rec_ok)
        assert rep_unk["checks"]["dc_resistance_and_drop"]["status"] == "UNKNOWN"
        assert rep_unk["checks"]["ipc2152_ampacity"]["status"] == "UNKNOWN"
        assert rep_unk["checks"]["thermal_dissipation_and_tj"]["status"] == "UNKNOWN"
        assert rep_unk["summary"]["overall_status"] == "UNKNOWN"
        results["negative_missing_load_current_honest_unknown"] = {
            "overall_status": rep_unk["summary"]["overall_status"],
            "checks": rep_unk["summary"]["checks_by_status"],
        }

    # Helper synthetic board for targeted negative counterexamples
    def _synth_board() -> dict[str, Any]:
        return {
            "laminate": {"nominal_board_um": 1600},
            "board": {
                "size": [40000, 30000],
                "copper": [35, 18, 18, 35],
                "dielectric": [110, 1274, 110],
                "line": 100,
                "ground": "GND",
                "planes": {"2": "GND", "3": "V3V3"},
                "diff_pairs": [{"nets": ["DP", "DM"], "width_um": 120, "gap_um": 120}],
                "parts": [
                    {
                        "id": "U_LDO",
                        "mpn": "AP2112K-3.3TRG1",
                        "at": [10000, 15000],
                        "rot": 0,
                        "bottom": False,
                        "bind": {"1": "V5V", "2": "GND", "3": "V5V", "5": "V3V3"},
                        "package": {
                            "kind": "SOT23_5",
                            "lands": {"1": {"size": [1272, 508]}},
                            "sites": [
                                ["1", "VIN", "power", [-1175, 950], "1"],
                                ["2", "GND", "ground", [-1175, 0], "1"],
                                ["3", "EN", "input", [-1175, -950], "1"],
                                ["5", "VOUT", "source", [1175, 950], "1"],
                            ],
                        },
                    },
                    {
                        "id": "C1",
                        "mpn": "C0805C106K4PACTU",
                        "at": [15000, 15000],
                        "rot": 0,
                        "bottom": False,
                        "bind": {"1": "V5V", "2": "GND"},
                        "package": {
                            "kind": "C0805",
                            "lands": {"1": {"size": [966, 1332]}},
                            "sites": [
                                ["1", "A", "passive", [-950, 0], "1"],
                                ["2", "B", "passive", [950, 0], "1"],
                            ],
                        },
                    },
                ],
            },
            "routes": [
                {"net": "V5V", "lines": [[[2000, 15000], [10000, 15000], 1]], "vias": []},
                {"net": "V3V3", "lines": [[[11175, 15950], [13000, 15950], 1]], "vias": [{"at": [13000, 15950], "first": 1, "last": 4, "finished": 250, "plate": 25}]},
                {"net": "GND", "lines": [[[8825, 15000], [8000, 15000], 1]], "vias": [{"at": [8000, 15000], "first": 1, "last": 4, "finished": 250, "plate": 25}]},
                {"net": "DP", "lines": [[[20000, 10000], [30000, 10000], 1]], "vias": []},
                {"net": "DM", "lines": [[[20000, 10240], [30000, 10240], 1]], "vias": []},
            ],
        }

    # 3A. Self-contained synthetic positive PASS case (runs even without build/ on disk)
    d_ok = _synth_board()
    rep_syn_pos = audit_design(
        d_ok,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 150.0, "V3V3": 150.0, "GND": 150.0},
        },
    )
    assert rep_syn_pos["measured"] is False and rep_syn_pos["qualified"] is False
    assert rep_syn_pos["summary"]["overall_status"] == "PASS_SCREENED", rep_syn_pos["summary"]
    assert rep_syn_pos["summary"]["fail_count"] == 0 and rep_syn_pos["summary"]["unknown_count"] == 0
    results["positive_synthetic_screened"] = {
        "overall_status": rep_syn_pos["summary"]["overall_status"],
        "checks": rep_syn_pos["summary"]["checks_by_status"],
        "u_ldo_tj_c": next(i["tj_c"] for i in rep_syn_pos["checks"]["thermal_dissipation_and_tj"]["items"] if i["ref"] == "U_LDO"),
    }

    # 3B. Self-contained synthetic missing-load-current -> honest UNKNOWN
    rep_syn_unk = audit_design(d_ok, {"ambient_max_c": 60.0})
    assert rep_syn_unk["checks"]["dc_resistance_and_drop"]["status"] == "UNKNOWN"
    assert rep_syn_unk["checks"]["ipc2152_ampacity"]["status"] == "UNKNOWN"
    assert rep_syn_unk["checks"]["thermal_dissipation_and_tj"]["status"] == "UNKNOWN"
    assert rep_syn_unk["summary"]["overall_status"] == "UNKNOWN"
    results["negative_missing_load_current_unknown"] = {
        "overall_status": rep_syn_unk["summary"]["overall_status"],
        "checks": rep_syn_unk["summary"]["checks_by_status"],
    }

    # 3C. Negative counterexample: Overloaded thin trace -> IPC-2152 FAIL
    d_overload = _synth_board()
    rep_overload = audit_design(
        d_overload,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 1200.0, "V3V3": 100.0, "GND": 1200.0},
        },
    )
    assert rep_overload["checks"]["ipc2152_ampacity"]["status"] == "FAIL"
    v5v_ipc = next(n for n in rep_overload["checks"]["ipc2152_ampacity"]["nets"] if n["net"] == "V5V")
    assert v5v_ipc["status"] == "FAIL" and v5v_ipc["delta_t_c"] > 25.0
    results["negative_overloaded_thin_trace"] = {
        "status": v5v_ipc["status"],
        "delta_t_c": v5v_ipc["delta_t_c"],
        "i_max_25c_a": v5v_ipc["i_max_25c_a"],
    }

    # 4. Negative counterexample: Over-voltage / under-derated capacitor -> Derating FAIL + MLCC DC-bias advisory
    d_overv = _synth_board()
    d_overv["board"]["parts"][1]["mpn"] = "C2012X5R1A106K085AB"  # 10V X5R on 12V rail -> FAIL!
    rep_overv = audit_design(
        d_overv,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 12.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 100.0, "V3V3": 100.0, "GND": 100.0},
        },
    )
    c1_row = next(p for p in rep_overv["checks"]["component_derating"]["parts"] if p["ref"] == "C1")
    assert rep_overv["checks"]["component_derating"]["status"] == "FAIL"
    assert c1_row["status"] == "FAIL" and c1_row["dc_bias_advisory"] is True
    results["negative_overvoltage_cap"] = {
        "status": c1_row["status"],
        "reason": c1_row["reason"],
        "dc_bias_advisory": c1_row["dc_bias_advisory"],
    }

    # 5. Negative counterexample: Overheated LDO -> Tj FAIL (AP2112K SOT23-5 @ 5.5V->3.3V, 450mA, Ta=60C -> Tj=238C)
    d_hot = _synth_board()
    rep_hot = audit_design(
        d_hot,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.5, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 450.0, "V3V3": 450.0, "GND": 450.0},
        },
    )
    ldo_row = next(i for i in rep_hot["checks"]["thermal_dissipation_and_tj"]["items"] if i["ref"] == "U_LDO")
    assert rep_hot["checks"]["thermal_dissipation_and_tj"]["status"] == "FAIL"
    assert ldo_row["status"] == "FAIL" and ldo_row["tj_c"] > 125.0
    results["negative_overheated_ldo"] = {
        "status": ldo_row["status"],
        "p_diss_w": ldo_row["p_diss_w"],
        "tj_c": ldo_row["tj_c"],
    }

    # 6. Negative counterexample: Unknown MPN -> honest UNKNOWN (zero fabricated pass)
    d_unk_mpn = _synth_board()
    d_unk_mpn["board"]["parts"][1]["mpn"] = "MYSTERY-CAP-9999"
    rep_unk_mpn = audit_design(
        d_unk_mpn,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 100.0, "V3V3": 100.0, "GND": 100.0},
        },
    )
    assert "MYSTERY-CAP-9999" in rep_unk_mpn["checks"]["component_derating"]["unknown_mpns"]
    assert rep_unk_mpn["checks"]["component_derating"]["status"] == "UNKNOWN"
    results["negative_unknown_mpn"] = {
        "status": rep_unk_mpn["checks"]["component_derating"]["status"],
        "unknown_mpns": rep_unk_mpn["checks"]["component_derating"]["unknown_mpns"],
    }

    # 7. Negative counterexample: Missing adjacent solid plane under diff pair -> Return Path FAIL
    d_no_plane = _synth_board()
    d_no_plane["board"]["planes"] = {}
    rep_no_plane = audit_design(
        d_no_plane,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 100.0, "V3V3": 100.0, "GND": 100.0},
        },
    )
    assert rep_no_plane["checks"]["return_path_continuity"]["status"] == "FAIL"
    results["negative_missing_ref_plane"] = {
        "status": rep_no_plane["checks"]["return_path_continuity"]["status"],
    }

    # 8. Check 6 positive case: tight bypass loop (<=6mm) + diff-pair transition via with nearby GND stitch (<=3mm)
    d_pdn_ok = _synth_board()
    d_pdn_ok["bypass"] = [["C1.1", "U_LDO.1", 6000, 12000]]
    d_pdn_ok["board"]["parts"][1]["at"] = [11500, 15950]  # C1.1 at (10550, 15950), 1.725 mm from U_LDO.1 (8825, 15950)
    d_pdn_ok["routes"][0]["lines"] = [[[2000, 15950], [8825, 15950], 1], [[8825, 15950], [10550, 15950], 1]]
    d_pdn_ok["routes"][3]["lines"] = [[[20000, 10000], [25000, 10000], 1], [[25000, 10000], [30000, 10000], 4]]
    d_pdn_ok["routes"][3]["vias"] = [{"at": [25000, 10000], "first": 1, "last": 4, "finished": 250, "plate": 25}]
    d_pdn_ok["routes"][2]["vias"].append({"at": [26200, 10000], "first": 1, "last": 4, "finished": 250, "plate": 25})
    rep_pdn_ok = audit_design(
        d_pdn_ok,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 150.0, "V3V3": 150.0, "GND": 150.0},
        },
    )
    c6_ok = rep_pdn_ok["checks"]["pdn_decoupling_and_stitching"]
    assert c6_ok["status"] == "PASS", c6_ok
    assert c6_ok["measured"] is False and c6_ok["fullwave_simulated"] is False
    assert c6_ok["pdn_decoupling"]["max_power_path_mm"] <= 6.0
    assert c6_ok["pdn_decoupling"]["items"][0]["l_loop_nh"] > 0.0
    assert c6_ok["diff_pair_stitching"]["total_transitions"] == 1
    assert c6_ok["diff_pair_stitching"]["over_limit_transitions"] == 0
    assert c6_ok["diff_pair_stitching"]["max_stitch_dist_mm"] <= 3.0
    results["positive_check6_pdn_and_stitching"] = {
        "status": c6_ok["status"],
        "max_power_path_mm": c6_ok["pdn_decoupling"]["max_power_path_mm"],
        "max_l_loop_nh": c6_ok["pdn_decoupling"]["max_l_loop_nh"],
        "max_stitch_dist_mm": c6_ok["diff_pair_stitching"]["max_stitch_dist_mm"],
    }

    # 9. Check 6 negative counterexample A: distant decoupling cap (>12mm) -> FAIL + alert populated
    d_pdn_far = _synth_board()
    d_pdn_far["board"]["parts"][1]["at"] = [26000, 15950]  # ~16.2 mm away from U_LDO.1
    rep_pdn_far = audit_design(
        d_pdn_far,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 150.0, "V3V3": 150.0, "GND": 150.0},
        },
    )
    c6_far = rep_pdn_far["checks"]["pdn_decoupling_and_stitching"]
    assert c6_far["status"] == "FAIL", c6_far
    assert c6_far["pdn_decoupling"]["alert_count"] >= 1 and c6_far["pdn_decoupling"]["max_power_path_mm"] > 12.0
    results["negative_check6_distant_decap"] = {
        "status": c6_far["status"],
        "max_power_path_mm": c6_far["pdn_decoupling"]["max_power_path_mm"],
        "alerts": c6_far["pdn_decoupling"]["alerts"],
    }

    # 10. Check 6 negative counterexample B: missing decoupling cap on IC power rail -> FAIL + alert
    d_pdn_missing = _synth_board()
    d_pdn_missing["board"]["parts"] = [d_pdn_missing["board"]["parts"][0]]  # Remove C1
    rep_pdn_missing = audit_design(
        d_pdn_missing,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 150.0, "V3V3": 150.0, "GND": 150.0},
        },
    )
    c6_miss = rep_pdn_missing["checks"]["pdn_decoupling_and_stitching"]
    assert c6_miss["status"] == "FAIL", c6_miss
    assert c6_miss["pdn_decoupling"]["alert_count"] >= 1
    assert c6_miss["pdn_decoupling"]["items"][0]["reason"] == "missing_decoupling_cap"
    results["negative_check6_missing_decap"] = {
        "status": c6_miss["status"],
        "alerts": c6_miss["pdn_decoupling"]["alerts"],
    }

    # 11. Check 6 negative counterexample C: mid-range decoupling (6..12mm) + distant diff-pair stitch via (>3mm) -> ADVISORY
    d_pdn_adv = _synth_board()
    d_pdn_adv["board"]["parts"][1]["at"] = [18000, 15950]  # ~8.2 mm from U_LDO.1 -> ADVISORY
    d_pdn_adv["routes"][3]["lines"] = [[[20000, 10000], [28000, 10000], 1], [[28000, 10000], [32000, 10000], 4]]
    d_pdn_adv["routes"][3]["vias"] = [{"at": [28000, 10000], "first": 1, "last": 4, "finished": 250, "plate": 25}]
    rep_pdn_adv = audit_design(
        d_pdn_adv,
        {
            "ambient_max_c": 60.0,
            "rail_voltages_v": {"V5V": 5.0, "V3V3": 3.3, "GND": 0.0},
            "rail_currents_ma": {"V5V": 150.0, "V3V3": 150.0, "GND": 150.0},
        },
    )
    c6_adv = rep_pdn_adv["checks"]["pdn_decoupling_and_stitching"]
    assert c6_adv["status"] == "ADVISORY", c6_adv
    assert c6_adv["pdn_decoupling"]["status"] == "ADVISORY"
    assert c6_adv["diff_pair_stitching"]["status"] == "ADVISORY"
    assert c6_adv["diff_pair_stitching"]["over_limit_transitions"] == 1
    assert c6_adv["diff_pair_stitching"]["max_stitch_dist_mm"] > 3.0
    results["negative_check6_advisory_decap_and_stitch"] = {
        "status": c6_adv["status"],
        "pdn_max_mm": c6_adv["pdn_decoupling"]["max_power_path_mm"],
        "stitch_max_mm": c6_adv["diff_pair_stitching"]["max_stitch_dist_mm"],
        "over_limit_transitions": c6_adv["diff_pair_stitching"]["over_limit_transitions"],
    }

    return {"self_test": "PASS", "cases": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline L4 Electrical, Thermal & Component Derating Auditor.")
    parser.add_argument("source", nargs="?", type=Path, help="Project directory or path to design.json")
    parser.add_argument("--conditions", type=Path, default=None, help="Optional JSON file with operating_conditions")
    parser.add_argument("--out", type=Path, default=None, help="Output path for l4_electrical_audit.json")
    parser.add_argument("--no-write", action="store_true", help="Print JSON report to stdout without writing file")
    parser.add_argument("--self-test", action="store_true", help="Run built-in positive & negative verification suite")
    args = parser.parse_args(argv)

    if args.self_test:
        res = _run_self_test()
        print(json.dumps(res, indent=2))
        return 0

    if args.source is None:
        parser.error("Provide a project directory / design.json path, or use --self-test")

    cond = json.loads(args.conditions.read_text(encoding="utf-8")) if args.conditions else None
    report = audit_project(args.source, operating_conditions=cond, out_path=args.out, write_output=not args.no_write)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
