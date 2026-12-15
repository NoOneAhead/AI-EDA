"""Independent checks for the two-input ADS7866 / STM32F103 acquisition board.
Reads the component cards and actual pad index; no native analysis is called.
"""

import argparse
import math
from copy import deepcopy
from pathlib import Path

import mcu_evidence_048 as mcu
from delivery_042 import (
    AuditError,
    absolute,
    digest,
    match,
    partition,
    read,
    require,
    save,
    unique,
    verified,
)
from harness_parts_044 import near, keymap
from probe_revision_043 import trace_extra
from rmii_parts_049 import json_hash

ADC = "ADS7866IDBVR"
BUFFER = "TLV9002IDR"
REFERENCE = "REF3433IDBVR"
FP = "C0805C103J5GACTU"
DECOUPLE = "C0805C104K5RACTU"
PULL = "CRCW08054K70FKEA"
ANA_HDR = "TSM-102-01-L-SV"
ST = "https://www.st.com/resource/en/datasheet/stm32f103c8.pdf"
RM = "https://www.st.com/resource/en/reference_manual/rm0008-stm32f103xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf"
TI = "https://www.ti.com/lit/ds/symlink/ads7866.pdf"
ADC_SHA = "e08fd243b67ff6fc95b17e4e141e186c18b47c23ebdfdbf79a707960a5a6b89f"
SPI = {"SPI1": ("PA5", "PA6", "PA4", "PA7"), "SPI2": ("PB13", "PB14", "PB12", "PB15")}
GPIO = {
    p: i
    for i, p in enumerate(mcu.PINS[mcu.F103].split(), 1)
    if p.startswith(("PA", "PB", "PC", "PD"))
}
# Per DS5319 Table 5, the two SPI banks use ordinary or FT inputs, respectively.
ALIAS = {"SCLK": "output", "SDATA": "input", "CS1": "output", "CS2": "output"}
ANALOG_BYPASS = [
    [a, b, 5000, 7500]
    for a, b in (
        ("ACI.1", "AUR.4"),
        ("ACO.1", "AUR.6"),
        ("ACB.1", "AUB.8"),
        ("ACD1.1", "AU1.1"),
        ("ACD2.1", "AU2.1"),
    )
]
HOST_DEFAULT = {
    "VCC": "power",
    "GND": "ground",
    "DEBUG_SWCLK": "input",
    "BOOT0": "input",
    "BOOT1": "input",
    "STATUS_N": "output",
    **ALIAS,
}
ANALOG = {
    "AUR": (REFERENCE, "GND GND VIN VIN VREF VREF"),
    "AUB": (BUFFER, "ADC1 ADC1 F1 GND F2 ADC2 ADC2 VREF"),
    "ACI": (DECOUPLE, "VIN GND"),
    "ACO": (mcu.A1, "VREF GND"),
    "ACB": (DECOUPLE, "VREF GND"),
}


def pair(ref, t, mpn):
    return (ref, (mpn, t))


for i in (1, 2):
    ANALOG.update(
        dict(
            [
                pair(f"AU{i}", f"VREF GND ADC{i} SCLK SDATA CS{i}", ADC),
                pair(f"AJ{i}", f"IN{i} GND", ANA_HDR),
                pair(f"ARP{i}", f"VREF CS{i}", PULL),
                pair(f"AC{i}", f"F{i} GND", FP),
                pair(f"ACD{i}", "VREF GND", DECOUPLE),
            ]
        )
    )


def books(folder):
    legacy = verified(folder / "mcu_carrier/parts.json")
    mcu.validate_book(legacy)
    adc = verified(folder / "thermal_parts/parts.json")
    analogue = verified(folder / "analog/parts.json")
    hdi = verified(folder / "hdi/parts23.json")
    parts = {**analogue["parts"], ADC: adc["parts"][ADC]}
    cfg = adc["interfaces"]["adc"]
    match(
        [
            cfg[k]
            for k in (
                "mpn",
                "bits",
                "frame_clocks",
                "min_sclk_hz",
                "max_sclk_hz",
                "acquisition_min_ns",
                "conversion_min_ns",
                "setup_min_ns",
                "enable_max_ns",
                "access_max_ns",
                "hold_min_ns",
                "hold_eoc_min_ns",
                "release_max_ns",
                "quiet_min_ns",
                "cs_high_min_ns",
                "sdata_load_pf_test",
                "edge_ns_test",
            )
        ],
        [
            ADC,
            12,
            16,
            150000,
            3400000,
            643,
            3824,
            55,
            55,
            140,
            10,
            7,
            60,
            10,
            10,
            50,
            5,
        ],
        "ADC_TIME",
        "SLAS465",
    )
    match(
        (parts[ADC]["source"], parts[ADC]["source_sha256"]),
        (TI, ADC_SHA),
        "SOURCE",
        ADC,
    )
    match(
        parts[ADC]["functions"],
        ["REF/VDD", "GND", "VIN", "SCLK", "SDO", "CS_N"],
        "PINOUT",
        ADC,
    )
    match(
        parts[REFERENCE]["functions"],
        ["GND_F", "GND_S", "EN", "IN", "OUT_S", "OUT_F"],
        "PINOUT",
        REFERENCE,
    )
    match(
        parts[BUFFER]["functions"],
        ["OUTA", "INA_N", "INA_P", "VSS", "INB_P", "INB_N", "OUTB", "VDD"],
        "PINOUT",
        BUFFER,
    )
    for mpn, values in {
        ADC: dict(
            tue_lsb=3.5,
            sclk_leak_ua=1,
            cs_leak_ua_max=None,
            sdata_off_leak_ua=1,
            sdata_off_cap_pf=10,
            digital_input_cap_pf=10,
            vil_max_v_at_3v=0.8,
            vih_min_v_at_3v=2,
            voh_below_vdd_at_200ua=0.2,
            vol_max_v_at_200ua=0.2,
            v_digital_max_v=3.6,
            duty_pct=[40, 60],
        ),
        REFERENCE: dict(
            rated_ma=10,
            initial_pct_25c=0.05,
            drift_box_ppm_per_k=6,
            line_ppm_per_v=15,
            source_ppm_per_ma=30,
            iq_max_ua=95,
            output_cap_uf=[0.1, 10],
        ),
        BUFFER: dict(iq_max_ua_per_channel_at_5v5=85, vos_max_mv_at_5v_midrail=2),
    }.items():
        for key, value in values.items():
            match(parts[mpn]["limits"][key], value, "RATING", mpn + "." + key)
    for mpn, values in {
        FP: dict(c_f=1e-8, tolerance_pct=5, tcr_ppm_per_k=30, dielectric="C0G"),
        DECOUPLE: dict(c_f=1e-7, tolerance_pct=10),
        mcu.A1: dict(c_f=1e-6, tolerance_pct=10),
        PULL: dict(r_ohm=4700, tolerance_pct=1, tcr_ppm_per_k=100),
        BUFFER: dict(input_bias_typ_pa=5, gbw_typ_hz=1e6),
    }.items():
        for key, value in values.items():
            match(parts[mpn]["parameters"][key], value, "PASSIVE", mpn + "." + key)
    return parts, analogue["interfaces"]["filter"], hdi


def spi_corner(hz, duty_low, rate=20e3, skew_ns=0.0):
    """Idle high. Fall k launches its bit; rise k samples that bit after t_low."""
    require(
        math.isfinite(hz) and hz > 0 and rate > 0 and 0 < duty_low < 1 and skew_ns >= 0,
        "CLOCK",
        "frequency",
    )
    t = 1e9 / hz
    slot = 1e9 / (2 * rate)
    low, high = duty_low * t, (1 - duty_low) * t
    first = 0.5 * t
    third = first + 2 * t
    end = first + 15 * t
    setup = low - 140 - 5 - skew_ns
    hold = high + min(10, 7) - 5 - skew_ns
    # A final rise may come after CS high under duty skew. SDO is already Hi-Z.
    margins = dict(
        cs_to_fall=first - 55,
        acquire=third - 643,
        convert=end - third - 3824,
        cs_gap=slot - 16 * t - 10,
        next_cs_from_end=slot - end - 60 - 10,
        guard_from_cs_high=slot - 16 * t - 60 - 10,
        master_setup=setup,
        master_hold=hold,
        cycle_at_most=t * -1 + 6700,
    )
    return dict(
        sclk_hz=hz,
        low_fraction=duty_low,
        first_fall_ns=first,
        sample_ns=third,
        last_fall_ns=end,
        valid_sample_last_ns=first + 14 * t + low,
        unused_last_rise_ns=end + low,
        slot_ns=slot,
        margins_ns=margins,
        nominal_margin_ok=150000 <= hz <= 3400000
        and 0.4 <= duty_low <= 0.6
        and rate <= 200000
        and min(margins.values()) >= 0,
        observed_startup=False,
    )


def schedule(which, hz, rate, ppm=105):
    pclk = 40e6 if which == "SPI1" else 20e6
    candidates = []
    for div in (2, 4, 8, 16, 32, 64, 128, 256):
        f = pclk / div
        rows = [
            spi_corner(f * (1 + ppm * direction * 1e-6), duty, rate)
            for direction in (-1, 0, 1)
            for duty in (0.4, 0.5, 0.6)
        ]
        candidates.append(
            dict(
                divider=div,
                sclk_hz=f,
                ok=all(a["nominal_margin_ok"] for a in rows),
                min_setup_ns=min(a["margins_ns"]["master_setup"] for a in rows),
                min_hold_ns=min(a["margins_ns"]["master_hold"] for a in rows),
            )
        )
        if f == hz:
            chosen = rows
    eligible = [k for k in candidates if k["sclk_hz"] == hz]
    require(len(eligible) == 1 and eligible[0]["ok"], "TIMING", which)
    count = 40e6 / 2 / rate
    timer = math.floor(count * (1 - ppm * 1e-6))

    def rates(n):
        return [40e6 * (1 + ppm * exp * 1e-6) / (2 * n) for exp in (-1, 1)]

    return dict(
        controller=which,
        pclk_hz=pclk,
        divider=eligible[0]["divider"],
        sclk_hz=hz,
        config=dict(
            cpol=1,
            cpha=1,
            first_fall_fraction=0.5,
            clock_idle="high",
            sample_edge="rising",
            valid_rises=[4, 15],
            discard=[1, 2, 3, 16],
            data_positions=[12, 1],
            ordering="MSB first",
            gpio_selects=True,
            isolated_selects=True,
        ),
        nominal_count=count,
        nominal_period_rate_hz=rates(count),
        nearest_at_least_count=timer,
        alternative_period_rate_hz=rates(timer),
        tolerance_ppm=ppm,
        choices=candidates,
        corners=chosen,
        master_pin_timing_verified=False,
        host_leakage_guaranteed=False,
        edge_test_ns=5,
        host_30pf_max_ns=8,
        sclk_headroom_to_30pf_assuming_10pf_each=10,
        sdo_headroom_to_50pf_assuming_5pf_host_10pf_inactive=35,
        limitations=[
            "clock duty at selected divider unverified",
            "No PLL jitter, trace delay or receiver shift",
            "Final rise samples a released line. Conversion result excludes it.",
            "Rate range assumes a clocked trigger. Initialization, timing, startup bus ownership and unpowered pins unresolved.",
        ],
    )


def factor(tol, tcr, temperature):
    return [(1 + s * tol / 100) * (1 + s * tcr * temperature * 1e-6) for s in (-1, 1)]


def frontend(a, cards, pool):
    """Compute independent sensitivity for every available RC pair."""
    lo, hi = a["ambient_c"]
    require(-40 <= lo <= hi <= 55, "AMBIENT", "assumed 30 K rise")
    span = a["input_v"][1] - a["input_v"][0]
    require(
        a["channels"] == 2
        and a["min_bits"] <= 12
        and 0 <= a["source_ohm"]
        and span > 0,
        "ANALOG",
        "limits",
    )
    dt = max(abs(lo - 25), abs(hi + 30 - 25))
    curves = []
    for r in pool["resistors"]:
        for c in pool["capacitors"]:
            rp = cards[r["mpn"]]["parameters"]
            cp = cards[c["mpn"]]["parameters"]
            match(
                (
                    rp["r_ohm"],
                    cp["c_f"],
                    rp["tolerance_pct"],
                    rp["tcr_ppm_per_k"],
                    cp["tolerance_pct"],
                    cp["tcr_ppm_per_k"],
                    cp["dielectric"],
                ),
                (r["ohm"], c["farad"], 1, 100, 5, 30, "C0G"),
                "FILTER",
                "component pool",
            )
            poles = [
                (a["source_ohm"] + rp["r_ohm"] * x) * cp["c_f"] * y
                for x, y in zip(factor(1, 100, dt), factor(5, 30, dt), strict=True)
            ]

            def loss(tau, hz):
                return 20 * math.log10(math.hypot(1, math.tau * tau * hz))

            pass_loss = loss(poles[1], a["pass_hz"]) + 20 * math.log10(
                math.hypot(1, a["pass_hz"] / 1e6)
            )
            stop_loss = loss(poles[0], a["stop_hz"])
            curves.append(
                dict(
                    series=r["mpn"],
                    shunt=c["mpn"],
                    tau_s=poles,
                    pass_db=pass_loss,
                    stop_db=stop_loss,
                    margin=min(
                        a["max_loss_db"] - pass_loss, stop_loss - a["min_stop_db"]
                    ),
                )
            )
    selected = max(curves, key=lambda t: t["margin"])
    require(selected["margin"] >= 0, "FILTER", "no feasible RC")
    # 500 ppm initial, box drift across full temperature span, full headroom span and 10 mA load.
    tolerance = (500 + 6 * 165 + 15 * (12 - 3.3) + 30 * 10) * 1e-6
    vref_min, vref_max = [3.3 * (1 + s * tolerance) for s in (-1, 1)]
    r = cards[selected["series"]]["parameters"]["r_ohm"]
    bias = (r + a["source_ohm"]) * 5e-12
    full_lsb = 3.3 / 4096
    conditional = (0.002 + bias + a["input_v"][1] * tolerance) / (1 - tolerance) + (
        3.5 + 0.5
    ) * full_lsb
    require(
        a["input_v"][1] + 0.002 + bias < vref_min
        and a["input_v"][0] > 0.002 + bias
        and conditional <= span * a["max_dc_fraction"],
        "ANALOG",
        "conditional transfer envelope",
    )
    cs_pull_min = 4700 * factor(1, 100, dt)[0]
    pull_ma = 1000 * vref_max / cs_pull_min
    total_ma = 2 * 0.5 + 2 * 0.086 + 0.2 + pull_ma
    return dict(
        filter=selected,
        choices=curves,
        reference_v=[vref_min, vref_max],
        error_v=conditional,
        error_fraction=conditional / span,
        margin_v=span * a["max_dc_fraction"] - conditional,
        lsb_v=full_lsb,
        cap_range_uf=[1.17, 1.43],
        adc_pair_ma_at_other_condition=1.0,
        iq_max_ua=95,
        cs_pull_ma=pull_ma,
        max_load_sensitivity_ma=total_ma,
        load_input_ma=total_ma + 0.095,
        load_margin_to_rating_ma=10 - total_ma,
        switched_12pf_typ_ma_per_channel=1e3 * 12e-12 * a["input_v"][1] * a["rate_hz"],
        guarantee=False,
        notes=[
            "Vref nominal output cap range before bias and aging. ADC demand uses a different clock and sample condition.",
            "Buffer 2 mV at 5 V midrail and 5 pA typical. No guaranteed loaded swing, bias or switched charge recovery.",
        ],
    )


def levels(which, vrange, local_ground_shift=0.0):
    """Ground shift equals GND at ADC minus GND at MCU. Evaluate crossed rail endpoints."""
    from itertools import product

    require(
        which in SPI and len(vrange) == 2 and 2.5 <= vrange[0] <= vrange[1] <= 3.6,
        "LEVEL",
        "supply",
    )
    data = []
    for vdd, ref in product((3.201, 3.399), vrange):
        tx = local_ground_shift
        data.append(
            dict(
                vcc=vdd,
                vref=ref,
                host_high_v=vdd - 0.4 - tx - 2,
                host_low_v=0.8 - (0.4 - tx),
                host_ceiling_v=3.6 - (vdd - tx),
                adc_high_v=ref - 0.2 + tx - 0.65 * vdd,
                adc_low_v=0.35 * vdd - (0.2 + tx),
                adc_ceiling_v=(vdd + 0.3 if which == "SPI1" else 5.5) - (ref + tx),
                sdata_in_standard_leakage_row=which == "SPI1"
                and ref + tx <= vdd
                and tx >= 0,
                cs_if_both_ideal_ua=(ref + tx - vdd)
                / (4700 * factor(1, 100, 55)[0])
                * 1e6,
            )
        )
    bounds = {
        k: min(row[k] for row in data)
        for k in (
            "host_high_v",
            "host_low_v",
            "host_ceiling_v",
            "adc_high_v",
            "adc_low_v",
            "adc_ceiling_v",
        )
    }
    return dict(
        mode="static powered sensitivity",
        points=data,
        worst_margin_v=bounds,
        screen_nonnegative=min(bounds.values()) >= 0,
        standard_pin=which == "SPI1",
        declared_ground_shift_v=local_ground_shift,
        all_inputs_leakage_bounded=False,
        adc_driver_test_ua=200,
        unselected_max_ua=1,
        total_budget_remaining_ua=199,
        tx_cs_low_ma_at_ground=1000 * vrange[1] / (4700 * factor(1, 100, 55)[0]),
        startup_and_backfeed_proved=False,
    )


def identify(bind):
    sigs = unique((v, k) for k, v in bind.items() if v in ALIAS)
    match(set(sigs), set(ALIAS), "PORT", "SPI net roles")
    names = {n: mcu.PINS[mcu.F103].split()[int(k) - 1] for n, k in sigs.items()}
    possible = [
        k
        for k, pads in SPI.items()
        if tuple(names[n] for n in ("SCLK", "SDATA", "CS1")) == pads[:3]
    ]
    require(len(possible) == 1, "MUX", "controller hardware pins")
    which = possible[0]
    require(
        names["CS2"] in GPIO
        and names["CS2"] not in {p for block in SPI.values() for p in block}
        and str(GPIO[SPI[which][3]]) not in bind,
        "MUX",
        "MOSI or select occupied",
    )
    return which, names


def pin_table(devices, names, selected):
    actual = {
        f"{ref}.{num}": net
        for ref, p in devices.items()
        for num, net in p["bind"].items()
    }
    digital = {}
    for ref, mpn in mcu.NEW.items():
        match(devices[ref]["mpn"], mpn, "BOM", ref)
        for idx in range(1, len(mcu.ordinal_names(mpn)) + 1):
            pin = f"{ref}.{idx}"
            digital[pin] = actual.get(pin)
    for net in names:
        pin = f"U2.{GPIO[names[net]]}"
        match(digital[pin], net, "PIN", pin)
        digital[pin] = None
    mux = mcu.pin_contract(digital)
    for net in names:
        pin = f"U2.{GPIO[names[net]]}"
        digital[pin] = net
    analog = {**ANALOG, **{f"AR{i}": (selected, f"IN{i} F{i}") for i in (1, 2)}}
    match(
        set(devices),
        set(mcu.NEW) | set(analog),
        "DEVICES",
        "one VIN port, no separate SPI jack",
    )
    for ref, (mpn, sequence) in analog.items():
        match(devices[ref]["mpn"], mpn, "BOM", ref)
        for idx, net in enumerate(sequence.split(), 1):
            digital[f"{ref}.{idx}"] = net
    match(
        actual,
        {p: n for p, n in digital.items() if n is not None},
        "TERMINAL",
        "physical functions",
    )
    return digital, mux


def desired_role(ref, i, net):
    if ref == "J2" and i == 6:
        return "unused"
    if ref == "U2":
        return (
            "unused"
            if net is None
            else HOST_DEFAULT.get(
                net,
                "input"
                if net.endswith("_RX")
                else "output"
                if net.endswith("_TX")
                else "signal",
            )
        )
    if ref == "U1":
        return ["power", "ground", "input", "nc", "source"][i - 1]
    if ref.startswith("J"):
        return {
            "J1.1": "source",
            "J1.2": "source",
            "J1.3": "power",
            "J1.4": "ground",
            "J2.4": "output",
            "J4.3": "input",
            "J4.4": "output",
            "J5.3": "input",
            "J5.4": "output",
        }.get(f"{ref}.{i}", "passive")
    if ref.startswith("AJ") and i == 1:
        return "output"
    if ref == "AUR":
        return ["ground", "ground", "input", "power", "input", "source"][i - 1]
    if ref == "AUB":
        return "output signal signal ground signal signal output power".split()[i - 1]
    if ref in ("AU1", "AU2"):
        return "power ground input input signal input".split()[i - 1]
    return "passive"


def packages(devices, labels, cards, lib):
    sites = {}
    for ref, p in devices.items():
        mpn = p["mpn"]
        pkg = p.get("package") or lib[mpn]
        through = mpn in (mcu.TSW, mcu.TSW6)
        if ref in mcu.NEW:
            pads = mcu.footprint(mpn)
            mnames = mcu.ordinal_names(mpn)
            match(pkg["body"] + [pkg["height"]], mcu.EXTENT[mpn], "ENVELOPE", ref)
            extension = 60 if mpn in (mcu.K1, mcu.X1, mcu.T1, mcu.A1) else 100
        else:
            record = cards[mpn]
            pads = record["pads_um"]
            if mpn == BUFFER:
                mnames = "OUT1 IN1- IN1+ GND IN2+ IN2- OUT2 V33".split()
                match(
                    pkg["body"] + [pkg["height"]], [6000, 5000, 1750], "ENVELOPE", ref
                )
                extension = 70
            else:
                mnames = record["functions"]
                extension = 2 * record.get("mask_clearance_um", 30)
                match(
                    pkg["body"] + [pkg["height"]],
                    record["body_um"] + [record["height_um"]],
                    "ENVELOPE",
                    ref,
                )
        physical = unique((row[0], row[1:]) for row in pkg["sites"])
        match(set(physical), {str(i + 1) for i in range(len(pads))}, "PADS", ref)
        for i, (fn, (x, y, w, h)) in enumerate(zip(mnames, pads, strict=True), 1):
            pin = f"{ref}.{i}"
            role = desired_role(ref, i, labels[pin])
            f, t, xy, key = physical[str(i)]
            match((f, t, xy), (fn, role, [x, y]), "SITE", pin)
            land = pkg["lands"][key]
            match(
                (land["rect"], land["size"], land["mask"]),
                (not through, [w, h], [w + extension, h + extension]),
                "LAND",
                pin,
            )
            paste = (
                [0, 0] if through else ([w - 20, h - 20] if mpn == BUFFER else [w, h])
            )
            match(land["paste"], paste, "STENCIL", pin)
            match(
                land.get("pth_um") or [0, 0, 0],
                [1060, 1020, 20] if through else [0, 0, 0],
                "HOLE",
                pin,
            )
            require(
                not any(
                    land.get(k)
                    for k in (
                        "extra_copper_um",
                        "vip_um",
                        "paste_offsets",
                        "paste_windows_um",
                        "smd",
                    )
                ),
                "SHAPE",
                pin,
            )
            if p.get("at") is not None:
                require(not p.get("bottom"), "FACE", pin)
                angle = p.get("rot", 0)
                at, size = absolute(
                    dict(at_um=p["at"], face="T", angle=angle), xy, [w, h]
                )
                sites[pin] = dict(at=at, layer=1, size=size, net=labels[pin])
    return sites


def design_record(b, a, resources, sch=None):
    cards, pool, hdi = resources
    fe = frontend(a, cards, pool)
    match(b["size"], a["size_um"], "OUTLINE", "declared size")
    match(
        (b["ground"], b["planes"], len(b["copper"]), len(b["dielectric"])),
        ("GND", {"2": "GND", "3": "VCC"}, 4, 3),
        "STACK",
        "split rail",
    )
    require(
        b["gap"] >= 150
        and b["line"] >= 150
        and b["through_um"][1] == 300
        and b["rules"]["edge_um"] >= 400,
        "RULE",
        "board",
    )
    devices = keymap(b["parts"])
    which, names = identify(devices["U2"]["bind"])
    labels, mux = pin_table(devices, names, fe["filter"]["series"])
    sites = packages(devices, labels, cards, hdi)
    rails = keymap(b["rules"]["power"]["paths"], "net")
    match(set(rails), {"VREF", "VCC", "GND", "VIN"}, "RAILS", "distinct supplies")
    for n, t in rails.items():
        match(
            sorted(t["terminals"]),
            sorted(k for k, v in labels.items() if v == n),
            "RAILS",
            n,
        )
        require(b["rules"]["width_um"][n] >= 250, "RULE", n)
    if sch is not None:
        match(
            {ref: p["mpn"] for ref, p in devices.items()},
            sch["bom"],
            "BOM",
            "schematic",
        )
        match(
            partition(sch["nets"], sch["nc"]),
            labels,
            "NET",
            "full physical terminal census",
        )
        match(set(sch["nets"]), set(labels.values()) - {None}, "NET", "nets")
    result = dict(
        assembly=dict(
            parts=len(devices),
            nets=len(set(labels.values()) - {None}),
            pins=len(labels),
            nc=sum(n is None for n in labels.values()),
            placed_pins=len(sites),
        ),
        buses=mux,
        controller=which,
        spi_pins={
            n: dict(pin=name, terminal=f"U2.{GPIO[name]}", role=ALIAS[n])
            for n, name in names.items()
        },
        frontend=fe,
        levels=levels(which, fe["reference_v"]),
        timing=schedule(which, 2.5e6, a["rate_hz"]),
        legacy_digital=mcu.electrical(False),
        active_rail_ports={net: sorted(t["terminals"]) for net, t in rails.items()},
    )
    return result, sites


def check_timing(contract, row):
    f = row["sclk_hz"]
    t = 1e9 / f
    match(
        (
            contract["clock_idle"],
            contract["capture_edge"],
            contract["valid_rising_edges"],
            contract["ignore_rising_edges"],
            contract["bits_per_frame"],
            contract["schedule"],
        ),
        ("high", "rising", [4, 15], [1, 2, 3, 16], 16, ["CS1", "CS2"]),
        "FRAME",
        "three leading zeros then twelve valid and one floating sample",
    )
    for k, v in dict(
        sclk_hz=f,
        first_fall_ns=t / 2,
        last_fall_ns=15.5 * t,
        cs_low_ns=16 * t,
        next_bit_setup_available_ns=t / 2 - 140,
        hold_available_ns=t / 2 + 7,
        slot_ns=row["slot_ns"],
        acquisition_ns=2.5 * t,
        conversion_ns=13 * t,
        first_margin_ns=t / 2 - 55,
        idle_margin_ns=row["slot_ns"] - 16 * t - 70,
        acquisition_margin_ns=2.5 * t - 643,
        conversion_margin_ns=13 * t - 3824,
        release_max_ns=60,
        quiet_min_ns=10,
    ).items():
        near(contract[k], v, k)


def verify_screen(screen, out):
    """Rebuild the reported scalar bounds from all enumerated timing/rail corners."""
    timing = out["timing"]
    rows = timing["corners"]
    clk = [min(c["sclk_hz"] for c in rows), max(c["sclk_hz"] for c in rows)]
    rates = timing["nominal_period_rate_hz"]
    for k, values in (
        ("sclk_hz", clk),
        ("ideal_divider_rate_hz_per_channel", rates),
    ):
        for i, value in enumerate(values):
            near(screen[k][i], value, k)
    for rail, values in (
        ("VCC", [3.201, 3.399]),
        ("VREF", out["frontend"]["reference_v"]),
    ):
        for i, value in enumerate(values):
            near(screen["endpoints_v"][rail][i], value, rail)
    margin = out["levels"]["worst_margin_v"]
    for field, item in (
        ("out_high", "host_high_v"),
        ("out_low", "host_low_v"),
        ("adc_ceiling", "host_ceiling_v"),
        ("in_high", "adc_high_v"),
        ("in_low", "adc_low_v"),
        ("host_ceiling", "adc_ceiling_v"),
    ):
        near(screen["logic_margin_v"][field], margin[item], field)
    envelope = dict(
        min_setup_before_pcb_ns=min(c["margins_ns"]["master_setup"] for c in rows),
        min_hold_before_pcb_ns=min(c["margins_ns"]["master_hold"] for c in rows),
        inter_frame_spare_ns=5e8 / rates[1] - 16e9 / clk[0] - 70,
        nominal_ticks_per_slot=timing["nominal_count"],
        host_edge_ns_at_test_load=8,
        receiver_test_edge_ns=5,
    )
    for field, value in envelope.items():
        near(screen[field], value, field)
    match(
        screen["nominal_integer_ticks"],
        abs(round(timing["nominal_count"]) - timing["nominal_count"]) < 1e-8,
        "DIVIDER",
        "period",
    )
    match(
        (screen["verified"], screen["edge_covered_by_test"]),
        (False, False),
        "CLAIM",
        "waveform",
    )
    expected = (
        out["levels"]["screen_nonnegative"] and envelope["inter_frame_spare_ns"] >= 0
    )
    match(
        (screen["ok"], screen["status"]),
        (expected, "conditional" if expected else "failed"),
        "SPI_SCREEN",
        "status",
    )
    return envelope


def compare_native(d, a, out, historical):
    require(
        all(d[k] is False for k in ("measured", "qualified", "production")),
        "CLAIM",
        "design",
    )
    match(
        (d["parts"], d["nets"]),
        (out["assembly"]["parts"], out["assembly"]["nets"]),
        "COUNTS",
        "design",
    )
    match(d["adc"], ADC, "ADC", "unsupported alternate branch")
    match(
        d["pin_map"],
        dict(cs_n=6, gnd=2, mandatory_nc=[], sclk=4, sdata=5, vdd=1, vin=3),
        "PINOUT",
        "adc",
    )
    match(d["bypass"], mcu.BYPASS + ANALOG_BYPASS, "BYPASS", "critical decoupling")
    mcu.validate_mux(d["mux"]["selected"], out["buses"])
    port = d["port"]
    native = d["analog"]
    timing = out["timing"]
    fe = out["frontend"]
    match(port["roles"], out["spi_pins"], "MUX", "role projection")
    match(
        (port["unit"], port["divider"], port["hz"], port["mosi"]),
        (out["controller"], timing["divider"], timing["sclk_hz"], "unused"),
        "CLOCK",
        "SPI divisor",
    )
    match(native["bits"], 12, "BITS", "ADC")
    match(native["dc"]["guaranteed"], False, "CLAIM", "conversion accuracy")
    for key, expected in dict(
        load_ma=fe["max_load_sensitivity_ma"],
        input_ma=fe["load_input_ma"],
        pull_ma=fe["cs_pull_ma"],
        buffer_ma=0.172,
        sdata_ma=0.2,
        adc_ma=0.5,
    ).items():
        near(native[key], expected, key)
    for k, expected in (
        ("reference_v", fe["reference_v"]),
        ("capacitance_uf", fe["cap_range_uf"]),
    ):
        for x, y in zip(native[k], expected, strict=True):
            near(x, y, k)
    near(native["dc"]["conditional_v"], fe["error_v"], "analog envelope")
    near(native["dc"]["conditional_fraction"], fe["error_fraction"], "analog fraction")
    f = native["filter"]["selected"]
    match(
        (f["resistor"], f["capacitor"]),
        (fe["filter"]["series"], fe["filter"]["shunt"]),
        "FILTER",
        "selection",
    )
    near(f["pass_loss_db"], fe["filter"]["pass_db"], "passband")
    near(f["stop_loss_db"], fe["filter"]["stop_db"], "stopband")
    check_timing(native["spi"], timing["corners"][4])
    for k, record in zip((1, 7), port["sensitivity"], strict=True):
        check_timing(record, timing["corners"][k])
    i2c = d["electrical"]["i2c"]
    match(
        (i2c["ccr"], i2c["hclk_hz"], i2c["pclk1_hz"], i2c["duty"]),
        (2, 40e6, 20e6, [16, 9]),
        "CLOCK",
        "I2C",
    )
    near(
        i2c["rise_ns"],
        math.log(7 / 3) * 2200 * factor(1, 100, 55)[1] * i2c["load_pf"] * 0.001,
        "I2C RC",
    )
    near(d["electrical"]["hse"]["frequency_fraction"], 105e-6, "crystal tolerance")
    match(a["ambient_c"], native["ambient_c"], "CONDITION", "operating interval")
    if "spi_screen" in d:
        out["checked_spi_envelope"] = verify_screen(d["spi_screen"], out)
    else:
        require(historical, "SPI_SCREEN", "missing native corner envelope")
        out["historical_without_screen"] = True


def wire_paths(state, sites, report):
    from rmii_parts_049 import path, distinct_length

    runs = keymap(state["routes"], "net")
    b = state["board"]
    spans = {}
    for signal, role in report["spi_pins"].items():
        channels = [1, 2] if signal in ("SCLK", "SDATA") else [int(signal[-1])]
        for j in channels:
            target = f"AU{j}." + (
                "4" if signal == "SCLK" else "5" if signal == "SDATA" else "6"
            )
            spans[f"{signal}_{j}"] = path(b, runs, sites, role["terminal"], target)
    if state.get("ok") and not state.get("open"):
        require(all(v is not None for v in spans.values()), "WIRE", "SPI endpoints")
    repeated = {
        r["net"]: sum(math.dist(x, y) for x, y, z in r["lines"])
        - distinct_length(r["lines"])
        for r in runs.values()
    }
    return dict(
        spi_centerline_um=spans,
        reference_sense_to_force_um=path(b, runs, sites, "AUR.5", "AUR.6"),
        reference_ground_pair_um=path(b, runs, sites, "AUR.2", "AUR.1"),
        collinear_duplicate_um={k: v for k, v in repeated.items() if v > 1e-6},
        delay_model=None,
    )


def check_rails(power, answer, front):
    """Check physical source/return ports and arithmetic only, independent of the field solver."""
    conditions = power["conditions"]
    loads = unique((tuple(t["sink"]), t) for t in conditions["loads"])
    if answer:
        rows = unique((tuple(t["sink"]), t) for t in answer["terminals"])
        match(set(rows), set(loads), "PI_PORTS", "solver terminals")
    rails = {
        "VIN": ["J1.1", "J1.2"],
        "VREF": ["AUR.6", "AUR.1"],
        "VCC": ["U1.5", "U1.2"],
    }
    vref = front["reference_v"][0]
    budget = 3.399 / (2200 * factor(1, 100, 55)[0])
    light = 3.399 / (1800 * factor(1, 100, 55)[0])
    core = sum(t["amps"] for sink, t in loads.items() if sink[0].startswith("U2."))
    require(core > 0, "LOAD", "declared current")
    total = core + 0.08 + 2 * budget + light
    target = {
        ("U1.1", "U1.2"): ("VIN", total + 0.00004),
        ("J1.3", "J1.4"): ("VCC", 0.08),
        ("R4.1", "U2.47"): ("VCC", budget),
        ("R5.1", "U2.47"): ("VCC", budget),
        ("R6.1", "U2.47"): ("VCC", light),
        ("AUR.4", "AUR.1"): ("VIN", front["load_input_ma"] * 0.001),
        ("AU1.1", "AU1.2"): ("VREF", 0.0005),
        ("AU2.1", "AU2.2"): ("VREF", 0.0005),
        ("AUB.8", "AUB.4"): ("VREF", 0.000172),
    }
    for supply, ground in ((1, 47), (9, 8), (24, 23), (36, 35), (48, 47)):
        target[f"U2.{supply}", f"U2.{ground}"] = ("VCC", core / 5)
    active = [k for k in loads if k[0] in ("ARP1.1", "ARP2.1")]
    require(len(active) == 1, "LOAD", "exactly one select")
    pull, ret = active[0]
    ch = pull[3]
    require(ret in ("U2.23", "U2.35", "U2.47"), "RETURN", "select load")
    target[pull, ret] = ("VREF", front["cs_pull_ma"] * 0.001)
    target[f"AU{ch}.1", ret] = ("VREF", 0.0002)
    match(set(target), set(loads), "LOAD", "electrical terminal census")
    vin = loads["U1.1", "U1.2"]["voltage_v"]
    require(4.75 <= vin <= 5.25, "VIN", "shared input")
    low = 3.3 * 0.985
    for key, (supply, amps) in target.items():
        t = loads[key]
        match(t["source"], rails[supply], "SOURCE", key)
        near(t["amps"], amps, key)
        v = {"VIN": vin, "VCC": low, "VREF": vref}[supply]
        near(t["voltage_v"], v, key)
        if answer:
            measured = rows[key]
            match(measured["source"], rails[supply], "SOURCE", key)
            near(
                measured["actual_v"],
                v - 0.001 * (measured["feed_mv"] + measured["return_mv"]),
                key,
            )
    reference_input = front["load_input_ma"] * 0.001 * vin
    heat = {
        "AUR": (
            reference_input - front["max_load_sensitivity_ma"] * 0.001 * vref,
            range(1, 7),
        ),
        "AUB": (0.000172 * vref, range(1, 9)),
        "AU1": ((0.0005 + 0.0002 * (ch == "1")) * vref, range(1, 7)),
        "AU2": ((0.0005 + 0.0002 * (ch == "2")) * vref, range(1, 7)),
        "ARP" + ch: (front["cs_pull_ma"] * 0.001 * vref, [1, 2]),
        "U1": ((vin - low) * total + vin * 0.00004, [1, 2, 5]),
        "U2": (3.3 * 1.015 * core, [1, 9, 24, 36, 48]),
        "R4": (3.399 * budget, [1]),
        "R5": (3.399 * budget, [1]),
        "R6": (3.399 * light, [1]),
    }
    watts = {
        f"{ref}.{pin}": value / len(pins)
        for ref, (value, pins) in heat.items()
        for pin in pins
    }
    match(set(conditions["watts"]), set(watts), "HEAT", "allocated pads")
    for name, value in watts.items():
        near(conditions["watts"][name], value, name)
    reference_heat = sum(t for k, t in conditions["watts"].items() if k[0] == "A")
    near(reference_heat, reference_input, "reference energy")
    base = dict(
        vin_v=vin,
        active_channel=int(ch),
        reference_w=reference_heat,
        dc_core_ma=core * 1000,
        logic_ldo_a=total,
        return_pin=ret,
        host_envelope_not_energy_balanced=True,
    )
    if not answer:
        return base
    low_adc = min(rows[f"AU{i}.1", f"AU{i}.2"]["actual_v"] for i in (1, 2))
    low_mcu = min(rows[k]["actual_v"] for k in rows if k[0].startswith("U2."))
    worst = max(
        abs(rows[k]["feed_mv"]) + abs(rows[k]["return_mv"])
        for k, (label, _) in target.items()
        if label == "VREF"
    )
    return dict(
        **base,
        external_a=loads["J1.3", "J1.4"]["amps"],
        worst_pair_mv=worst,
        adc_min_v=low_adc,
        vref_feed_shortfall_v=vref - low_adc,
        active_select=ch,
        vcc_min_v=low_mcu,
        output_v=rows["J1.3", "J1.4"]["actual_v"],
        vcc_margin_to_target_v=min(rows["J1.3", "J1.4"]["actual_v"], low_mcu) - 3.201,
        low_rail_sensitivity_v=(front["error_v"] + 3 * (vref / low_adc - 1)),
        reported_rise_k=answer["max_rise_k"],
        has_absolute_power_guarantee=False,
        scope="Source pin and arithmetic consistency at one supplied solve. Combined high-current and low-voltage screens are not one energy-balanced operating point.",
    )


VENDORS = {
    "DS5319": (ST, "1e54ce18e6c34c5b4a78986f26e245e143748c721009fc9af5953795c30686bc"),
    "RM0008": (RM, "4c1b8ac2729cc1f45a4685eea9e91e6139e24e58804fba21e27201dfcc2ad149"),
    "SLAS465": (TI, ADC_SHA),
}


def check_book(card):
    match(
        (card["schema"], card["units"], card["parts"]),
        ("MixedSPI/1", "um", {}),
        "BOOK",
        "schema",
    )
    tables = card["interfaces"]
    for name, (url, sha) in VENDORS.items():
        p = tables["sources"][name]
        match((p["url"], p["sha256"]), (url, sha), "PDF", name)
        require(p["locator"] and p["revision"], "LOCATOR", name)
    cpu, adc = tables["controller"], tables["receiver"]
    for record, ref in ((cpu, "DS5319"), (adc, "SLAS465")):
        match((record["source"], record["source_sha256"]), VENDORS[ref], "SOURCE", ref)
    for key, expected in dict(
        mpn=mcu.F103,
        spi_hz_max=18e6,
        setup_ns=5,
        hold_ns=5,
        edge_ns_max=8,
        edge_load_pf=30,
        clock_test_hz=36e6,
        clock_test_divider=4,
        clock_test_high_low_ns=[50, 60],
        selected_divider_duty_bound=None,
        vi_ttl_fraction=[0.35, 0.65],
        vo_drop_v=0.4,
        vo_test_ma=8,
        vo_test_outputs=8,
        vo_supply_exclusive_v=[2.7, 3.6],
        standard_floor_v=-0.3,
        ft_floor_v=-0.3,
        standard_ceiling_above_vdd_v=0.3,
        ft_ceiling_v=5.5,
        ft_vdd_gt_v=2,
        standard_leak_max_ua=1,
        ft_leak_at_5v_ua=3,
        ft_leak_other_ua=None,
        input_pf_typ=5,
        spi_dividers=[2, 4, 8, 16, 32, 64, 128, 256],
        duty_fraction=[0.4, 0.6],
    ).items():
        match(cpu[key], expected, "MCU_ROW", key)
    for k, pins in SPI.items():
        b = cpu["banks"][k]
        match(
            (b["pins"], b["pad_ordinals"], b["pclk"], b["ft"]),
            (
                list(pins),
                [GPIO[p] for p in pins],
                "PCLK2" if k == "SPI1" else "PCLK1",
                k == "SPI2",
            ),
            "MUX",
            k,
        )
    for key, expected in dict(
        mpn=ADC,
        book="thermal_parts",
        clock_idle="high",
        cpol=1,
        cpha=1,
        valid_rising_edges=[4, 15],
        ignored_rising_edges=[1, 2, 3, 16],
        valid_word_bit_range=[12, 1],
        first_fall_fraction=0.5,
        duty_fraction=[0.4, 0.6],
    ).items():
        match(adc[key], expected, "ADC_MODE", key)
    p = tables["power_sequence"]
    match(
        (
            p["power_off_drive_allowed"],
            p["power_on_order_proved"],
            p["cold_start_bus_ownership_proved"],
        ),
        (None, False, False),
        "STARTUP",
        "unverified",
    )
    require(bool(tables["unknown"]) and bool(cpu["duty_source"]), "GAP", "limits")
    return tables["sources"]


def bypass_check(d, sites):
    from rmii_parts_049 import path

    sol = d["solution"]
    board = sol["board"]
    tr = keymap(sol["routes"], "net")
    bypass = unique(((x["from"], x["to"]), x) for x in d["links"]["bypass"])
    expected = mcu.BYPASS + ANALOG_BYPASS
    match(set(bypass), {(a, b) for a, b, _, _ in expected}, "BYPASS", "identity")
    evidence = []
    for a, b, radius, limit in expected:
        length = path(board, tr, sites, a, b, True)
        centre = math.dist(sites[a]["at"], sites[b]["at"])
        row = bypass[a, b]
        match((row["radius_um"], row["limit_um"]), (radius, limit), "BYPASS", "bounds")
        near(row["center_um"], centre, "centre distance")
        require(
            length is not None
            and length <= row["upper_um"] + 0.00001
            and row["upper_um"] <= limit
            and centre <= radius,
            "BYPASS",
            "connected top path " + a,
        )
        evidence.append(
            dict(from_pin=a, to_pin=b, centre_um=centre, top_path_um=length)
        )
    osc = {}
    for net, a, b in (("OSCIN", "Y1.1", "U2.5"), ("OSCOUT", "Y1.2", "U2.6")):
        row = keymap(d["links"]["clock"], "net")[net]
        length = path(board, tr, sites, a, b, True)
        require(
            not tr[net]["vias"] and all(z == 1 for _, _, z in tr[net]["lines"]),
            "CRYSTAL",
            net,
        )
        require(
            length is not None
            and length <= row["upper_um"] <= 16000
            and row["limit_um"] == 16000,
            "CRYSTAL",
            net,
        )
        osc[net] = length
    return dict(bypass=evidence, crystal_pin_to_pin_um=osc)


def operating_cases(d, rpt):
    cases = d["mixed_cases"]["cases"]
    groups = unique(((t["channel"], t["corner"]), t) for t in cases)
    match(
        set(groups),
        {(ch, k) for ch in (1, 2) for k in (0, 1)},
        "COVERAGE",
        "two channels and two input endpoints",
    )
    f = rpt["frontend"]
    rows = []
    for (channel, corner), case in groups.items():
        c = case["conditions"]
        active = check_rails(case, None, f)
        match(
            (active["active_channel"], active["return_pin"], case["host_load_count"]),
            (channel, case["return"], 10),
            "SLOT",
            "current",
        )
        near(active["reference_w"], case["analogue_w"], "analog input watts")
        near(active["dc_core_ma"], d["source"]["digital"]["core_ma"], "declared core")
        near(active["vin_v"], d["analog"]["supply_v"][corner], "input voltage")
        near(c["ambient_c"], d["source"]["analog"]["ambient_c"][corner], "ambient")
        rows.append(active)
    limits = d["mixed_cases"]["limits"]
    a = d["source"]["analog"]
    near(
        limits["limit_v"],
        (a["input_v"][1] - a["input_v"][0]) * a["max_dc_fraction"],
        "dc target",
    )
    near(limits["conditional_v"], f["error_v"], "dc envelope")
    match(
        (
            limits["reference_rated_ma"],
            limits["reference_dropout_v"],
            limits["rail_v"],
            limits["output_tolerance"],
        ),
        (10, 0.5, 3.3, 0.03),
        "LIMITS",
        "mixed rails",
    )
    return rows


def probe_power(d, rpt, key, answers):
    fields = d["mixed_cases"]
    lim = fields["limits"]
    rows = []
    front = rpt["frontend"]
    for case, answer in zip(fields["cases"], answers, strict=True):
        cond = case["conditions"]
        row = check_rails(case, answer, front)
        match(answer["board"], key, "CASE_KEY", "post-probe key")
        require(
            not answer["measured"] and not answer["qualified"], "CLAIM", "post-probe"
        )
        for field in ("basis", "pitch_um", "plane_refinement", "heat_model"):
            match(answer[field], cond[field], "CASE_INPUT", field)
        near(
            answer["thermal_margin_k"],
            cond["max_rise_c"] - answer["max_rise_k"],
            "thermal",
        )
        require(answer["converged"], "DIVERGED", key)
        actual = unique((tuple(t["sink"]), t) for t in answer["terminals"])
        for sink, t in actual.items():
            source_v = next(
                load["voltage_v"]
                for load in cond["loads"]
                if tuple(load["sink"]) == sink
            )
            near(
                t["drop_margin_mv"],
                1e3
                * (
                    source_v * cond["max_drop_fraction"] - abs(source_v - t["actual_v"])
                ),
                "terminal",
            )
        vin = actual["AUR.4", "AUR.1"]["actual_v"]
        row.update(
            reference_input_v=vin,
            reference_dropout_margin_v=vin - front["reference_v"][1] - 0.5,
            reference_ma=front["max_load_sensitivity_ma"],
            conditional_remaining_mv=(lim["limit_v"] - front["error_v"]) * 1e3
            - row["worst_pair_mv"],
            force_and_return_mv={
                k[0] + "/" + k[1]: [t["feed_mv"], t["return_mv"]]
                for k, t in actual.items()
                if t["source"][0] == "AUR.6"
            },
            reported_solver_ok=answer["ok"],
            mesh_qualified=answer["mesh_qualified"],
        )
        rows.append(row)
    return rows


def verify_package(v, req, review, path, cam):
    receipt = read(path)
    base = path.parent
    match(
        (receipt["schema"], receipt["engine"]),
        ("ReviewPackage/1", "mixed_capture"),
        "ENGINE",
        "receipt",
    )
    require(
        all(receipt[k] is False for k in ("measured", "qualified", "production")),
        "CLAIM",
        "receipt",
    )
    entries = receipt["entries"]
    required = {
        "source.json",
        "review.json",
        "design.json",
        "request.json",
        "schematic.json",
        "cam/manifest.json",
    }
    require(required.issubset(entries), "ARCHIVE", "missing receipt entries")
    for child, sha in entries.items():
        p = (base / child).resolve()
        require(
            p.is_relative_to(base.resolve()) and p.is_file(),
            "ARCHIVE",
            "invalid filename",
        )
        match(digest(p), sha, "ARCHIVE", child)
    match(
        receipt["revision"],
        json_hash(
            [
                entries[k]
                for k in (
                    "request.json",
                    "design.json",
                    "schematic.json",
                    "cam/manifest.json",
                )
            ]
        ),
        "ARCHIVE",
        "revision",
    )
    match(read(base / "request.json"), req, "REQUEST", "archive")
    match(receipt["brief_digest"], json_hash(req), "REQUEST", "source")
    match(
        receipt["execution_digest"],
        json_hash(receipt["execution"]),
        "REQUEST",
        "execution",
    )
    match(
        receipt["execution"],
        dict(req, detail=True, stage="review"),
        "REQUEST",
        "review stage",
    )
    d = v["design"]
    match(read(base / "source.json"), d, "SOURCE", "archive")
    match(read(base / "review.json"), review, "REVIEW", "archive")
    match(v["review"], review, "REVIEW", "summary")
    match(dict(receipt["design_spec"], detail=True), d["source"], "REQUEST", "compiled")
    match(receipt["source_key"], d["key"], "SOURCE", "base key")
    live = read(base / "design.json")
    match(receipt["board"], live["key"], "REVIEW", "live key")
    match(review["board"], live["key"], "REVIEW", "candidate key")
    match(receipt["spi_screen"], d["spi_screen"], "SPI_SCREEN", "receipt")
    for field in ("board", "routes", "key"):
        match(live[field], review["candidate"][field], "REVIEW", field)
    for field in (
        "spi_screen",
        "adc",
        "analog",
        "electrical",
        "bypass",
        "mixed_cases",
        "source",
        "port",
        "pin_map",
    ):
        match(live[field], d[field], "REVIEW", field)
    for field in ("bom", "nets", "nc"):
        match(live["schematic"][field], d["schematic"][field], "SCHEMATIC", field)
    if cam:
        match(cam.resolve(), (base / "cam").resolve(), "CAM", "package path")
    return {
        "revision": receipt["revision"],
        "entries": len(entries),
        "sha256": digest(path),
    }


def audit(
    v, resources, request=None, rv=None, cam=None, historical=False, raw_power=None
):
    bundled = set(v) == {"design", "review"}
    if request is not None and not bundled:
        match(v["source_sha256"], json_hash(request), "REQUEST", "source hash")
        match(v["stage"], request["stage"], "STAGE", "hardware brief")
    d = v["design"]
    if not bundled:
        require(
            all(v[k] is False for k in ("measured", "qualified", "production")),
            "CLAIM",
            "summary",
        )
        match(v["engine"], "mixed_capture", "ENGINE", "brief")
        match(v["spec_sha256"], json_hash(v["spec"]), "REQUEST", "spec hash")
        match(d["source"], dict(v["spec"], detail=True), "REQUEST", "module request")
    require(d["adc"] == ADC, "ADC", "outside ADS7866 profile", "UNSUPPORTED")
    a = d["source"]["analog"]
    digital = d["source"]["digital"]
    match(
        (a["layers"], a["size_um"], digital["board"]["layers"], a["ambient_c"]),
        (4, d["source"]["size_um"], 4, digital["ambient_c"]),
        "STACK",
        "component briefs",
    )
    match(
        (a["supply_v"], a["logic_v"], a["input_tolerance"]),
        (5.0, 3.3, 0.05),
        "RANGE",
        "shared supplies",
    )
    if request is not None:
        match(
            [round(x * 1000) for x in request["size_mm"]],
            a["size_um"],
            "OUTLINE",
            "source",
        )
    rpt, _ = design_record(d["request"]["board"], a, resources, d["schematic"])
    compare_native(d, a, rpt, historical)
    if not bundled and "spi_screen" in d:
        match(
            v["port"],
            dict(
                adc=d["adc"],
                divider=d["port"]["divider"],
                hz=d["port"]["hz"],
                unit=d["port"]["unit"],
                setup_before_pcb_ns=d["spi_screen"]["min_setup_before_pcb_ns"],
                timing=d["spi_screen"]["status"],
            ),
            "PROJECTION",
            "host",
        )
    elif not bundled:
        match(v["port"], d["port"], "PROJECTION", "historical")
    if not bundled:
        match((v["parts"], v["nets"]), (d["parts"], d["nets"]), "COUNTS", "summary")
    if d.get("mixed_cases"):
        rpt["loads"] = operating_cases(d, rpt)
    if d.get("solution"):
        s = d["solution"]
        placed, sites = design_record(s["board"], a, resources, d["schematic"])
        match(placed["spi_pins"], rpt["spi_pins"], "MUX", "physical")
        rpt["assembly"] = placed["assembly"]
        rpt["copper"] = wire_paths(s, sites, rpt)
        match(
            (d["key"], d["open"], d["connected"]),
            (s["key"], s["open"], s["connected"]),
            "ROUTE",
            "identity",
        )
        if s["ok"]:
            require(
                not s["open"] and s["connected"] == d["nets"], "ROUTE", "completeness"
            )
            rpt["local_paths"] = bypass_check(d, sites)
        if "terminals" in d and d["terminals"]:
            match(
                d["terminals"]["schematic_sha256"],
                json_hash([d["schematic"][k] for k in ("bom", "nets", "nc")]),
                "BINDING",
                "assembly",
            )
        rpt["geometry_status"] = dict(
            ok=s["ok"], key=s["key"], open=s["open"], connected=s["connected"]
        )
    if rv:
        require(
            not rv.get("measured")
            and not rv.get("qualified")
            and not rv.get("production"),
            "CLAIM",
            "review",
        )
        candidate = rv if raw_power else rv.get("candidate")
        if candidate:
            rpt["retention"] = trace_extra(d["solution"], candidate)
            rpt["probe_copper"] = wire_paths(candidate, sites, rpt)
            if raw_power:
                rpt["probe_power"] = probe_power(d, rpt, candidate["key"], raw_power)
            elif not candidate["open"]:
                checks = rv["power"]["cases"]
                match(
                    [c["index"] for c in checks], list(range(4)), "COVERAGE", "review"
                )
                rpt["probe_power"] = probe_power(
                    d, rpt, candidate["key"], [c["solved"] for c in checks]
                )
                for row, reported in zip(rpt["probe_power"], checks, strict=True):
                    near(reported["rise_k"], row["reported_rise_k"], "case rise")
                    for label in (
                        "reference_input_v",
                        "reference_dropout_margin_v",
                        "reference_ma",
                        "worst_pair_mv",
                        "conditional_remaining_mv",
                    ):
                        near(reported["combined"][label], row[label], label)
        else:
            require(False, "CANDIDATE", "review requires detail=true")
        rpt["native_review_ok"] = rv.get("ok")
    if cam:
        from cam_022 import verify

        state = candidate if rv else d["solution"]
        rpt["cam"] = verify(cam, state["board"], state["routes"], resources[2])
        match(rpt["cam"]["status"], "consistent", "CAM", "readback")
    rpt.update(
        qualified=False,
        measured=False,
        production=False,
        engineering_status="conditional" if d["ok"] else "incomplete",
        holds=[
            "Only declared rail envelopes, no full 40 MHz host or ADC current limits",
            "No powered-off GPIO or SDO contention evidence, no simultaneous CS permitted",
            "SCLK edge, total load, clock startup, timer and trace SI not proven",
            "Buffer bias and offset test-point extrapolations, no switched-load response",
            "Reference and ground coupling, installed capacitance, drift and noise not bounded",
            "Embedded TLV9002 land geometry reused. Legacy HDI body envelope, mask and stencil need review.",
            "Fixture, unpowered leakage, backfeed, assembly and measured performance unresolved",
        ],
    )
    return rpt


def fault_suite(book, v, resources, historical=False, rv=None, raw_power=None):
    rejected = {}

    def exercise(label, fn, code):
        try:
            fn()
        except AuditError as ex:
            match(ex.code, code, "DIAGNOSTIC", label)
            rejected[label] = code
            return
        raise AuditError("ACCEPTED_MUTATION", label)

    def alter(obj, fn, edits):
        for tag, keys, value, expected in edits:
            sample = deepcopy(obj)
            row = sample
            for k in keys[:-1]:
                row = row[k]
            require(row[keys[-1]] != value, "NO_CHANGE", tag)
            row[keys[-1]] = value
            exercise(tag, lambda: fn(sample), expected)

    alter(
        book["interfaces"],
        lambda t: check_book(dict(book, interfaces=t)),
        [
            ("host_datasheet", ["sources", "DS5319", "sha256"], "0" * 64, "PDF"),
            ("manual", ["sources", "RM0008", "sha256"], "0" * 64, "PDF"),
            ("foreign_clock", ["controller", "clock_test_hz"], 40e6, "MCU_ROW"),
            ("typ_as_bound", ["controller", "ft_leak_other_ua"], 3, "MCU_ROW"),
            ("setup", ["controller", "setup_ns"], 0, "MCU_ROW"),
            ("hold", ["controller", "hold_ns"], 0, "MCU_ROW"),
            (
                "unverified_duty",
                ["controller", "selected_divider_duty_bound"],
                [0.4, 0.6],
                "MCU_ROW",
            ),
            ("ft_swap", ["controller", "banks", "SPI1", "ft"], True, "MUX"),
            ("pad_swap", ["controller", "banks", "SPI2", "pad_ordinals", 1], 16, "MUX"),
            ("adc_model", ["receiver", "mpn"], "AD7476ABRMZ", "ADC_MODE"),
            ("mode0", ["receiver", "cpol"], 0, "ADC_MODE"),
            ("wrong_capture", ["receiver", "cpha"], 0, "ADC_MODE"),
            ("floating_lsb", ["receiver", "valid_rising_edges", 1], 16, "ADC_MODE"),
            (
                "startup_inferred",
                ["power_sequence", "power_on_order_proved"],
                True,
                "STARTUP",
            ),
        ],
    )
    for unit in SPI:
        exercise(unit + ".overspeed", lambda: schedule(unit, 5e6, 20000), "TIMING")
        exercise(unit + ".rate", lambda: schedule(unit, 2.5e6, 100000), "TIMING")
        exercise(
            unit + ".non_binary_divider", lambda: schedule(unit, 2e6, 20000), "TIMING"
        )
    require(
        not spi_corner(2.5e6 * 1.000105, 0.4, skew_ns=15.0)["nominal_margin_ok"],
        "BOUND",
        "extra flight time",
    )
    require(
        not levels("SPI1", [3.293, 3.307], 0.2)["screen_nonnegative"],
        "BOUND",
        "supply difference",
    )
    if v is None:
        return rejected
    d = v["design"]

    def changed(q):
        return audit(dict(v, design=q), resources, historical=historical)

    pos = {p["id"]: i for i, p in enumerate(d["request"]["board"]["parts"])}

    def part(n):
        return ["request", "board", "parts", pos[n]]

    edits = [
        ("wrong_adc", ["adc"], "AD7476ABRMZ", "ADC"),
        ("old_mapping", ["pin_map", "cs_n"], 3, "PINOUT"),
        ("old_mode", ["analog", "spi", "capture_edge"], "falling", "FRAME"),
        ("last_rise", ["analog", "spi", "valid_rising_edges", 1], 16, "FRAME"),
        ("cs_collision", ["analog", "spi", "schedule", 1], "CS1", "FRAME"),
        ("sclk_limit", ["analog", "spi", "sclk_hz"], 3.4e6, "NUMBER"),
        ("tolerances", ["analog", "dc", "conditional_v"], 0, "NUMBER"),
        ("measured", ["measured"], True, "CLAIM"),
        ("adc_claim", ["analog", "dc", "guaranteed"], True, "CLAIM"),
        ("clock_stale", ["electrical", "hse", "frequency_fraction"], 0, "NUMBER"),
        ("invalid_isink", ["electrical", "i2c", "ccr"], 1, "CLOCK"),
        ("swapped_polarity", part("AUR") + ["bind", "1"], "VREF", "TERMINAL"),
        ("vcc_vref", part("AU1") + ["bind", "1"], "VCC", "TERMINAL"),
        ("missing_return", part("ACD2") + ["bind", "2"], "VIN", "TERMINAL"),
        ("wrong_receiver", part("AU1") + ["bind", "5"], "CS1", "TERMINAL"),
        ("short_select", part("AU2") + ["bind", "6"], "CS1", "TERMINAL"),
        ("short_signal", part("AU1") + ["bind", "3"], "ADC2", "TERMINAL"),
        ("wrong_pull", part("ARP1") + ["mpn"], "CRCW080510K0FKEA", "BOM"),
        ("stale_bom", ["schematic", "bom", "AU1"], "AD7476ABRMZ", "BOM"),
        ("adc_lead", part("AU1") + ["package", "sites", 0, 3, 0], 1300, "SITE"),
        ("stencil", part("ACD2") + ["package", "lands", "1", "paste", 0], 0, "STENCIL"),
        ("sense_force", part("AUR") + ["package", "sites", 4, 1], "OUT_F", "SITE"),
        (
            "wrong_insert",
            part("J1") + ["package", "lands", "1", "pth_um", 1],
            980,
            "HOLE",
        ),
        (
            "plate_clearance",
            part("U1") + ["package", "lands", "1", "mask", 0],
            1100,
            "LAND",
        ),
        ("wrong_passive", part("AR1") + ["mpn"], "CRCW080539K0FKEA", "BOM"),
        ("analog_plane", ["request", "board", "planes", "3"], "VREF", "STACK"),
        (
            "signal_width",
            ["request", "board", "rules", "width_um", "VREF"],
            100,
            "RULE",
        ),
        ("missing_ground_pin", part("U2") + ["bind", "23"], "VREF", "SCHEMATIC"),
    ]
    if d.get("mixed_cases"):
        item = ["mixed_cases", "cases", 0, "conditions"]
        rows = d["mixed_cases"]["cases"][0]["conditions"]["loads"]
        i = next(k for k, r in enumerate(rows) if r["sink"][0] == "ARP1.1")
        j = next(k for k, r in enumerate(rows) if r["sink"][0] == "AUR.4")
        edits.extend(
            [
                ("kelvin_drive", item + ["loads", i, "source", 0], "AUR.5", "SOURCE"),
                ("foreign_ground", item + ["loads", i, "source", 1], "U1.2", "SOURCE"),
                ("reference_iq", item + ["loads", j, "amps"], 0, "NUMBER"),
                ("returns_to_adc", item + ["loads", i, "sink", 1], "AU1.2", "RETURN"),
                ("wrong_heat_channel", item + ["watts", "AU1.1"], 0, "NUMBER"),
                ("power_case", ["mixed_cases", "cases", 0, "return"], "U2.1", "SLOT"),
            ]
        )
    if d.get("solution") and d["solution"]["ok"]:
        idx = next(
            j for j, r in enumerate(d["solution"]["routes"]) if r["net"] == "SDATA"
        )
        edits.extend(
            [
                ("clock_path", ["links", "clock", 0, "limit_um"], 999999, "CRYSTAL"),
                ("bypass_deception", ["links", "bypass", 0, "upper_um"], 0, "BYPASS"),
                ("sdo_open", ["solution", "routes", idx, "lines"], [], "WIRE"),
            ]
        )
    if "spi_screen" in d:
        edits.extend(
            [
                (
                    "test_load_proof",
                    ["spi_screen", "edge_covered_by_test"],
                    True,
                    "CLAIM",
                ),
                (
                    "missing_margin",
                    ["spi_screen", "min_setup_before_pcb_ns"],
                    0,
                    "NUMBER",
                ),
                (
                    "wrong_ceiling",
                    ["spi_screen", "logic_margin_v", "host_ceiling"],
                    3.6,
                    "NUMBER",
                ),
                (
                    "rated_without_drift",
                    ["spi_screen", "sclk_hz", 1],
                    d["port"]["hz"],
                    "NUMBER",
                ),
            ]
        )
    alter(d, changed, edits)
    if rv:
        candidate = rv if raw_power else rv["candidate"]
        if not candidate["open"]:
            check = audit(
                v, resources, rv=rv, historical=historical, raw_power=raw_power
            )
            answers = raw_power or [c["solved"] for c in rv["power"]["cases"]]
            alter(
                answers,
                lambda temp: probe_power(d, check, candidate["key"], temp),
                [
                    ("unprobed", [0, "board"], "0" * 64, "CASE_KEY"),
                    ("reversed_drop", [0, "terminals", 0, "actual_v"], 4.444, "NUMBER"),
                    ("lost_convergence", [0, "converged"], False, "DIVERGED"),
                    ("foreign_ambient", [0, "basis"], "unrelated solve", "CASE_INPUT"),
                ],
            )
    alt = deepcopy(d)
    u = alt["request"]["board"]["parts"][pos["U2"]]
    swap = "27" if d["port"]["unit"] == "SPI1" else "16"
    old = next(i for i, n in u["bind"].items() if n == "SDATA")
    u["bind"][swap] = u["bind"].pop(old)
    exercise("incompatible_bank", lambda: changed(alt), "MUX")
    return rejected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--library", type=Path, default=Path("library"))
    p.add_argument("--book", type=Path)
    p.add_argument("--design", type=Path)
    p.add_argument("--request", type=Path)
    p.add_argument("--review", type=Path)
    p.add_argument("--receipt", type=Path)
    p.add_argument("--cam", type=Path)
    p.add_argument("--control", type=Path)
    p.add_argument(
        "--vendor", type=Path, nargs=3, metavar=("DS5319", "RM0008", "SLAS465")
    )
    p.add_argument("--mutate", action="store_true")
    p.add_argument(
        "--historical", action="store_true", help="explicit pre-spi_screen control"
    )
    p.add_argument(
        "--raw-power",
        nargs=4,
        type=Path,
        help="four rail_audit outputs, in order. With this option --review expects a raw power_access result.",
    )
    p.add_argument("--out", type=Path)
    opt = p.parse_args()
    if any([opt.request, opt.review, opt.cam]) and opt.design is None:
        p.error("missing --design")
    if opt.raw_power and opt.review is None:
        p.error("--raw-power requires --review")
    if opt.receipt and (
        not opt.request or not opt.review or opt.raw_power or opt.historical
    ):
        p.error(
            "--receipt requires --request, --design and --review for a current review package"
        )
    card_path = opt.book or opt.library / "mixed_spi/parts.json"
    card = verified(card_path)
    resources = books(opt.library)
    report = dict(
        scope="ADC-specific offline electrical and assembly checks",
        book_sha256=digest(card_path),
        sources=check_book(card),
        vendor_files_verified=False,
        measured=False,
        production=False,
        qualified=False,
    )
    if opt.vendor:
        for k, f in zip(VENDORS, opt.vendor, strict=True):
            match(digest(f), VENDORS[k][1], "PDF", k)
        report["vendor_files_verified"] = True
    v = read(opt.design) if opt.design else None
    rv = read(opt.review) if opt.review else None
    raw_power = [read(f) for f in opt.raw_power] if opt.raw_power else None
    if v is not None:
        req = read(opt.request) if opt.request else None
        if set(v) == {"design", "review"} or opt.receipt:
            require(opt.receipt is not None, "ARCHIVE", "supply --receipt for package")
            report["package"] = verify_package(v, req, rv, opt.receipt, opt.cam)
        report["input_hashes"] = {
            k: digest(x)
            for k, x in [
                ("request", opt.request),
                ("design", opt.design),
                ("review", opt.review),
            ]
            if x
        }
        if opt.raw_power:
            report["raw_power_hashes"] = [digest(f) for f in opt.raw_power]
        report["verification"] = audit(
            v, resources, req, rv, opt.cam, opt.historical, raw_power
        )
    if opt.control:
        old = read(opt.control)
        require(old["design"]["adc"] != ADC, "CONTROL", "expected alternate device")
        try:
            audit(old, resources)
        except AuditError as exc:
            match((exc.code, exc.status), ("ADC", "UNSUPPORTED"), "CONTROL", "scope")
            report["alternate_control"] = dict(
                mpn=old["design"]["adc"], status=exc.status, hash=digest(opt.control)
            )
        else:
            raise AuditError("CONTROL", "crossed limits")
    if opt.mutate:
        report["rejections"] = fault_suite(
            card, v, resources, opt.historical, rv, raw_power
        )
    if opt.out:
        save(opt.out, report)
    print(
        "MATCH",
        report.get("verification", {}).get("assembly", "catalogue"),
        len(report.get("rejections", {})),
        "injections rejected. Conditional screening only.",
    )


if __name__ == "__main__":
    main()
