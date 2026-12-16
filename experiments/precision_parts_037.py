"""Offline cross-check of the four-channel delta-sigma circuit and data-sheet envelopes.

Independent of Rust topology and budget code. No claim about unbounded device,
board or environmental errors. This tool never interacts with a physical ADC.
"""

import argparse
import math
import subprocess
from collections import Counter
from copy import deepcopy
from itertools import combinations, product
from pathlib import Path

from common_024 import enc, save, sha
from transceivers_033 import BULK, HDI, LDO, checked, parse
from analog_parts_035 import CIN, COUT, C0G, PULL, TWO, SIX, values
from usb_parts_032 import connected, contact_gap, preview, rejects, require

BOOK = Path("library/precision/parts.json")
ADC, REF, SERIES = "ADS124S08IPBSR", "REF7040QDGKR", "CRCW080547R0FKEA"
IMPORTS = {"analog": [TWO, SIX, COUT, CIN, C0G, PULL], "can485": [LDO, BULK]}
PIN_ADC = (
    "AINCOM AIN5 AIN4 AIN3 AIN2 AIN1 AIN0 START/SYNC "
    "CS_N DIN SCLK DOUT/DRDY_N DRDY_N DGND IOVDD DVDD CLK RESET_N "
    "GPIO3/AIN11 GPIO2/AIN10 GPIO1/AIN9 GPIO0/AIN8 REFOUT REFCOM "
    "NC AVDD AVSS AVSS-SW REFN0 REFP0 REFN1/AIN7 REFP1/AIN6"
).split()
PIN_REF = "EN VIN GND GND GND OUTS OUTF GND".split()
PINBOOK = {
    ADC: "663d92a4a90afa2655b41b9504461ff751943f2660f03f9e7abb168a780cdf32",
    REF: "d0bb96955df33cfed7161f1d1344443967ccb077b8b0bac756f039839aa88e84",
}
FILES = {"analog": "AnalogParts/1", "can485": "Can485Parts/1"}
RC_CORNERS = [(0, 25, 75), (0, 200)]


def fields(actual, **want):
    for key, v in want.items():
        require(key in actual and enc(actual[key]) == enc(v), f"{key} expected {v}")


def merge(book, old):
    fields(book, schema="PrecisionParts/1", axes="top_view_x_right_y_up", units="um")
    api = book["interfaces"]
    require(set(book["parts"]) == {ADC, REF, SERIES}, "unexpected local part")
    require(set(api["imports"]) == set(IMPORTS), "unexpected library")
    parts = book["parts"].copy()
    for key, want in IMPORTS.items():
        fields(old[key], schema=FILES[key], axes="top_view_x_right_y_up", units="um")
        got = api["imports"][key]
        require(
            Counter(got) == Counter(want), "missing or duplicate material in " + key
        )
        for name in got:
            require(
                name in old[key]["parts"] and name not in parts, "material substitution"
            )
            parts[name] = old[key]["parts"][name]
    return dict(book, parts=parts)


def verify(book, native=False):
    parts = book["parts"]
    api = book["interfaces"]
    a, r, m = api["adc"], api["reference"], api["mode"]
    fields(
        api["passives"],
        ldo=LDO,
        bulk=BULK,
        bypass=COUT,
        hf=CIN,
        filter=C0G,
        series=SERIES,
        pull=PULL,
    )
    fields(api["headers"], two=TWO, six=SIX)
    fields(
        a,
        mpn=ADC,
        bits=24,
        channels=12,
        analog_pins=[7, 6, 5, 4],
        avdd_v=[2.7, 5.25],
        dvdd_v=[2.7, 3.6],
        clock_hz=4096000,
        clock_tolerance=0.015,
        mod_div=16,
        first_tmod=296,
        delay_tmod=256,
        data_sps=1000,
        spi_hz=1000000,
        offset_uv=120,
        offset_drift_nv_per_k=75,
        gain_ppm=120,
        gain_drift_ppm_per_k=1,
        inl_ppm_fsr=10,
        bias_na_typ=0.5,
        cmrr_db=110,
        psrr_avdd_db=90,
        psrr_dvdd_db=100,
        analog_ua_typ=85,
        ref_buffer_ua_max=60,
        digital_ua_max=300,
        drive_ma=1,
    )
    fields(
        r,
        mpn=REF,
        output_v=4.096,
        initial_ppm=250,
        tcr_ppm_per_k=2,
        box_span_k=165,
        line_ppm_per_v=30,
        load_source_ppm_per_ma=10,
        load_sink_ppm_per_ma=15,
        noise_ppm_pp_typ=0.23,
        noise_ppm_rms_typ=0.35,
        dropout_max_v=0.4,
        iq_max_ma=6.5,
        rated_ma=10,
        enable_ua_max=5,
    )
    fields(
        m,
        type="single_shot",
        pga_bypass=True,
        gain=1,
        external_reference_pair=0,
        refp_buffer=True,
        refn_buffer=False,
        internal_reference=False,
        clock="internal",
        filter="low_latency",
        spi_mode=1,
        spi_clocks_per_channel=64,
        analog_series=PULL,
        status=False,
        crc=False,
        gpio=False,
        idac=False,
        chop=False,
    )
    # Decode SBAS660C Tables 28..31: mux n:AINCOM, 256 tMOD,
    # PGA bypass x1, single shot LL, internal oscillator, external REF0.
    require(
        [int(n, 16) for n in m["input_mux_hex"]] == [i << 4 | 12 for i in range(4)],
        "input mux",
    )
    pga, rate, ref = [int(m[k + "_hex"], 16) for k in ("pga", "datarate", "ref")]
    require(
        (pga >> 5, pga & 31) == (3, 0)
        and (rate >> 4, rate & 15) == (3, 11)
        and ref == 1 << 4,
        "PGA, conversion or reference register",
    )
    fields(
        parts[ADC]["limits"],
        avdd_v=[2.7, 5.25],
        dvdd_v=[2.7, 3.6],
        iovdd_min="DVDD",
        ta_c=[-50, 125],
        adc_input_abs_extra_v=0.05,
        adc_ref_min_v=0.5,
        adc_ref_max="AVDD-AVSS",
        input_current_max_na=None,
        refp0_current_max_ua=None,
        analog_supply_max_ua=None,
        c_avdd_min_nf=330,
        c_dvdd_min_nf=100,
        c_external_ref_nf=100,
        power_on_delay_min_us=2200,
        spi_max_hz=10000000,
    )
    fields(
        parts[REF]["limits"],
        out_esr_mohm=[1, 400],
        load_ma=[-10, 10],
        input_min="VOUT+VDO",
        ta_c=[-40, 125],
        c_out_uf=[1, 100],
        dropout_max_v_at_10ma=0.4,
        ripple_max_uv_pp=None,
    )
    fields(
        parts[LDO]["limits"],
        rated_ma=500,
        dropout_max_v=0.238,
        output_tolerance=0.015,
        c_out_uf=[1, 200],
    )
    # Derive the ordinal pad sequence independently from left, bottom, right, top sides.
    ticks = list(range(-1750, 1751, 500))
    outline = (
        [[-3250, -y, 1400, 320] for y in ticks]
        + [[x, -3250, 320, 1400] for x in ticks]
        + [[3250, y, 1400, 320] for y in ticks]
        + [[-x, 3250, 320, 1400] for x in ticks]
    )
    reference = [
        [s * 2200, s * y, 1400, 450] for s in [-1, 1] for y in range(-975, 976, 650)
    ]
    roles = []
    for i in range(1, 33):
        if i in [14, 24, 27, 28, 29]:
            role = "ground_in"
        elif i in [15, 16, 26, 30]:
            role = "power_in"
        elif i in [12, 13, 23]:
            role = "output"
        elif 19 <= i <= 22:
            role = "io"
        elif i == 25:
            role = "nc"
        else:
            role = "input"
        roles.append(role)
    fields(
        parts[ADC],
        package="PBS (S-PQFP-G32)",
        functions=PIN_ADC,
        roles=roles,
        pads_um=outline,
        body_um=[7100, 7100],
        height_um=1200,
        mask_clearance_um=30,
        source_sha256=PINBOOK[ADC],
    )
    fields(
        parts[ADC]["land_basis"],
        method="engineering_from_leads",
        lead_span_um=[6900, 7100],
        lead_width_um=[170, 230],
        lead_length_um=[400, 700],
        position_diameter_um=80,
        land_domain_um=[2550, 3950],
    )
    fields(
        parts[REF],
        package="DGK0008A",
        functions=PIN_REF,
        roles="input power_in ground_in ground_in ground_in input source(4.096V) ground_in".split(),
        pads_um=reference,
        body_um=[5050, 3100],
        height_um=1100,
        mask_clearance_um=40,
        mask_clearance_max_um=50,
        source_sha256=PINBOOK[REF],
    )
    for pn, ohm in ((SERIES, 47), (PULL, 4700)):
        fields(parts[pn]["parameters"], r_ohm=ohm, tolerance_pct=1, tcr_ppm_per_k=100)
        fields(parts[pn], pads_um=[[-975, 0, 950, 1450], [975, 0, 950, 1450]])
        fields(parts[pn]["limits"], rated_w_70c=0.125, rated_v=150)
    for pn, farad, v in [
        (COUT, 1e-6, 25),
        (CIN, 1e-7, 50),
        (BULK, 4.7e-6, 25),
        (C0G, 1e-8, 50),
    ]:
        fields(parts[pn]["parameters"], c_f=farad, tolerance_pct=5 if pn == C0G else 10)
        fields(parts[pn]["limits"], rated_v=v)
    fields(parts[C0G]["parameters"], dielectric="C0G", tcr_ppm_per_k=30)
    for pn, p in parts.items():
        fields(p, origin="center", npth_um=[])
        n = len(p["pads_um"])
        require(
            n == len(p["roles"]) == len(p["functions"])
            and p["pins"] == [str(i + 1) for i in range(n)],
            pn + " cardinality",
        )
        require(
            p["source"].startswith("https://") and p["locator"] and p["scope"],
            pn + " evidence",
        )
        require(
            min(contact_gap(x, y) for x, y in combinations(p["pads_um"], 2)) >= 150,
            pn + " copper spacing",
        )
        if native:
            preview(p)


def scheduling(a, *, sclk=1_000_000, cs_us=1, host_us=0, clocks=64, power_us=2200):
    require(
        0 < sclk <= 10_000_000 and cs_us >= 0.030 and host_us >= 0 and power_us >= 2200,
        "SPI clock, host wait, CS or power-up",
    )
    require(clocks == 8 * (3 + 1 + 4), "mux command, START and RDATA length")
    t0 = 1e6 / a["clock_hz"]
    slow = t0 / (1 - a["clock_tolerance"])
    conv = (a["delay_tmod"] + a["first_tmod"]) * a["mod_div"] * slow
    # 3 transactions, each 1 setup, 1 hold, 1 high interval.
    bus = clocks * 1e6 / sclk + 9 * cs_us
    left = 1e6 / (4 * 100) - conv - bus - host_us
    require(left >= 0, "100 SPS/channel unschedulable")
    return dict(
        setup_hold_high_us=cs_us,
        bus_us=bus,
        slow_first_data_us=conv,
        host_slack_us=left,
        sps_per_channel=250000 / (conv + bus + host_us),
        min_power_wait_us=2200,
        reset_cmd_wait_us=4096 * slow,
        spi_mode=1,
        adc_dout_valid_before_fall_ns=5e8 / sclk - 30,
        scope="Steady scan at the ADC pins. No host jitter, SPI interconnect, reference startup or output cap validation.",
    )


def filters(book):
    parts = book["parts"]
    a = book["interfaces"]["adc"]
    tmod_min_us = a["mod_div"] * 1e6 / (a["clock_hz"] * (1 + a["clock_tolerance"]))
    rows = []
    for name, delay in [(SERIES, 14), (PULL, 14), (PULL, 256)]:
        corners = []
        for temp, source in product(*RC_CORNERS):
            for r, c in product(
                values(parts[name], "r_ohm", temp), values(parts[C0G], "c_f", temp)
            ):
                tau = (source + r) * c
                corners.append(
                    (
                        tau,
                        1 / (2 * math.pi * tau),
                        2.5e6 * math.exp(-delay * tmod_min_us / (tau * 1e6)),
                    )
                )
        t, f, e = zip(*corners)
        rows.append(
            dict(
                mpn=name,
                delay_tmod=delay,
                count=len(t),
                fc_hz=[min(f), max(f)],
                tau_max_us=max(t) * 1e6,
                residual_max_uv=max(e),
                in_suggested_band=1000 <= min(f) and max(f) <= 10_000,
            )
        )
    require(
        rows[-1]["in_suggested_band"] and rows[-1]["residual_max_uv"] < 1,
        "RC and settling",
    )
    return rows


def error_budget(
    book,
    fc,
    *,
    vin=(4.75, 5.25),
    drop=0.15,
    max_load_ma=0.1,
    esr_mohm=None,
    ripple_pp_mv=0.5,
):
    r = book["interfaces"]["reference"]
    a = book["interfaces"]["adc"]
    adc = book["parts"][ADC]["limits"]
    ref = book["parts"][REF]["limits"]
    require(
        0 <= drop <= 0.15
        and 2.7 <= vin[0] - drop <= vin[1] <= 5.25
        and 0 <= max_load_ma <= r["rated_ma"]
        and 0 <= ripple_pp_mv <= 0.5,
        "supply/load/ripple envelope",
    )
    require(
        esr_mohm is None
        or ref["out_esr_mohm"][0] <= esr_mohm <= ref["out_esr_mohm"][1],
        "unstable ESR range",
    )
    v = r["output_v"]
    vmin = vin[0] - drop
    vmax = vin[1]
    ppm = dict(
        initial=r["initial_ppm"],
        box=r["tcr_ppm_per_k"] * (ref["ta_c"][1] - ref["ta_c"][0]),
        line=max(abs(x - v - 0.5) for x in (vmin, vmax)) * r["line_ppm_per_v"],
        load=max_load_ma * max(r["load_source_ppm_per_ma"], r["load_sink_ppm_per_ma"]),
    )
    ref_rel = sum(ppm.values()) / 1e6
    # No assumption that ripple is symmetric around the average.
    ref_plus = ref_rel + ripple_pp_mv / (v * 1000)
    headroom = vmin - v * (1 + ref_plus) - r["dropout_max_v"]
    require(
        headroom >= 0
        and v * (1 - ref_plus) > 2.5
        and v * (1 - ref_plus) >= adc["adc_ref_min_v"],
        "reference saturates",
    )
    resist = 200 + max(
        x for t in RC_CORNERS[0] for x in values(book["parts"][PULL], "r_ohm", t)
    )
    dt = max(abs(t - 25) for t in RC_CORNERS[0])
    g = (a["gain_ppm"] + a["gain_drift_ppm_per_k"] * dt) * 1e-6
    # The ADC is bipolar. Include both halves when converting full-scale range to volts.
    terms = dict(
        offset_25c=a["offset_uv"],
        offset_drift=dt * a["offset_drift_nv_per_k"] / 1000,
        inl_midrail=2 * v * (1 + ref_plus) * a["inl_ppm_fsr"],
        psrr_avdd=(vmax - vmin) * 1e6 * 10 ** (-a["psrr_avdd_db"] / 20),
        psrr_dvdd=(2 * 0.015 * 3.3 + 0.03 * 3.3)
        * 1e6
        * 10 ** (-a["psrr_dvdd_db"] / 20),
        cmrr=(vmax / 2) * 1e6 * 10 ** (-a["cmrr_db"] / 20),
        bias_typ_inside=resist * a["bias_na_typ"] / 1000,
        rc_settling=fc["residual_max_uv"],
    )
    lsb = 2 * v * 1e6 / 2 ** a["bits"]

    def estimate(relative):
        return (2.5e6 * (g + relative) + (1 + g) * sum(terms.values())) / (
            1 - relative
        ) + lsb / 2

    raw = estimate(ref_rel)
    guarded = estimate(ref_plus)
    residue = (2500 - guarded) * (1 - ref_plus) / (1 + g)
    # First solve for admissible total negative reference excursion.
    relative_cap = (2500 - lsb / 2 - 2.5e6 * g - (1 + g) * sum(terms.values())) / (
        2.5e6 + 2500 - lsb / 2
    )
    return dict(
        input_terms_uv=terms,
        reference_ppm=ppm,
        reference_dc_v=[v * (1 - ref_rel), v * (1 + ref_rel)],
        lsb_uv=lsb,
        adc_gain_ppm=g * 1e6,
        assumed_ref_load_abs_ma=max_load_ma,
        loaded_ref_headroom_mv=headroom * 1000,
        input_resistance_max_ohm=resist,
        conditional_dc_sum_uv=raw,
        with_asymmetric_ripple_uv=guarded,
        remaining_input_uv=residue,
        bias_increment_allowance_na=residue * 1e3 / resist,
        additional_ref_excursion_allowance_mv=(relative_cap - ref_rel) * v * 1000,
        ripple_budget_pp_mv=ripple_pp_mv,
        reference_typ_uv_pp_0p1_10hz=v * r["noise_ppm_pp_typ"],
        reference_typ_uv_rms_10_1000hz=v * r["noise_ppm_rms_typ"],
        adc_typ_uv_rms_at_3v3_int_ref=10,
        adc_typ_uv_pp_at_3v3_int_ref=50,
        guaranteed_max_error_uv=None,
        guaranteed_ripple_pp_mv=None,
        capacitor_esr_mohm=esr_mohm,
        scope="Conditional simultaneous envelope and 0.1 mA load sensitivity by default. INL, bias, gain, drift, line and load regulation extrapolated. Board and noise not included. Typical noise quantities are not peak limits.",
    )


def topology(q, book):
    """Infer roles by MPN and ordinal endpoints; designators and net names are arbitrary."""
    pins = connected(q, book)
    bom = q["bom"]

    def ids(mpn):
        return [id for id, p in bom.items() if p == mpn]

    def nets(id):
        return [pins[id + "." + k] for k in book["parts"][bom[id]]["pins"]]

    def pair(x, y):
        return tuple(sorted([x, y]))

    def check(mpn, edges):
        got = [nets(i) for i in ids(mpn)]
        require(all(all(n) and len(n) == 2 for n in got), mpn + " loose terminal")
        require(
            Counter(pair(*n) for n in got) == Counter(pair(*n) for n in edges),
            mpn + " endpoints",
        )

    require(
        Counter(bom.values())
        == Counter(
            {
                ADC: 1,
                REF: 1,
                LDO: 1,
                TWO: 5,
                SIX: 1,
                PULL: 7,
                SERIES: 5,
                C0G: 4,
                COUT: 3,
                CIN: 2,
                BULK: 3,
            }
        ),
        "material count",
    )
    adc, ref, ldo, spi = [ids(k)[0] for k in (ADC, REF, LDO, SIX)]
    g, *host = nets(spi)
    vin, _, _, _, vio = nets(ldo)
    vref = nets(ref)[6]
    require(nets(ldo) == [vin, g, vin, None, vio], "regulator pin map")
    require(
        nets(ref) == [vin, vin, g, g, g, vref, vref, g], "reference sense or enable"
    )
    a = nets(adc)
    ain = [a[i] for i in [6, 5, 4, 3]]
    sclk, cs, din, dout, drdy = [a[i] for i in [10, 8, 9, 11, 12]]
    require(
        a
        == [
            g,
            None,
            None,
            *reversed(ain),
            g,
            cs,
            din,
            sclk,
            dout,
            drdy,
            g,
            vio,
            vio,
            g,
            vio,
            None,
            None,
            None,
            None,
            None,
            g,
            None,
            vin,
            g,
            g,
            g,
            vref,
            None,
            None,
        ],
        "ADC common mode, rails, reference, clock, GPIO or unused",
    )
    io = [sclk, cs, din, dout, drdy]
    ports = {i: nets(i) for i in ids(TWO)}
    powers = [i for i, n in ports.items() if n == [vin, g]]
    require(
        len(powers) == 1 and all(n[1] == g for n in ports.values()),
        "power and analog header polarity",
    )
    inputs = {n[0]: i for i, n in ports.items() if i != powers[0]}
    flat = [g, vin, vref, vio, *ain, *io, *host, *inputs]
    require(
        None not in flat and len(set(flat)) == 22 and set(flat) == set(q["nets"]),
        "signal bridge or extra net",
    )
    check(SERIES, zip(host, io, strict=True))
    check(C0G, [(x, g) for x in ain])
    check(CIN, [(vin, g), (vref, g)])
    check(COUT, [(vin, g), (vin, g), (vio, g)])
    check(BULK, [(vin, g), (vio, g), (vref, g)])
    branches = []
    for i, n in enumerate(ain):
        match = [r for r in ids(PULL) if n in nets(r)]
        require(len(match) == 1, "analog series")
        key = next((k for k in nets(match[0]) if k in inputs), None)
        require(key is not None, "missing external analog input")
        branches.append(
            dict(
                positive_pin=7 - i,
                connector=inputs[key],
                input_net=key,
                filter_net=n,
                series=match[0],
            )
        )
    require(len({x["connector"] for x in branches}) == 4, "input reuse")
    check(
        PULL,
        [(cs, vio), (sclk, g), (din, g)]
        + [(x["input_net"], x["filter_net"]) for x in branches],
    )
    roles = {
        spi: "passive output output output input input".split(),
        powers[0]: ["source", "source"],
        **{v: ["output", "passive"] for v in inputs.values()},
    }
    return dict(
        ground=g,
        vio=vio,
        vin=vin,
        vref=vref,
        adc=adc,
        reference=ref,
        spi=spi,
        ldo=ldo,
        power=powers[0],
        roles=roles,
        branches=branches,
        pins=len(pins),
        nets=len(flat),
        nc=len(q["nc"]),
        devices=len(bom),
    )


def board_check(q, book, legacy, *, dual_ground=False, paste_um=None):
    n = topology(q, book)
    b = q["board"]
    fields(b, size=[78000, 52000], ground=n["ground"], process="ML23")
    require(
        len(b["copper"]) == 4
        and (
            b["planes"] == {"2": n["ground"], "3": n["ground"]}
            if dual_ground
            else b["planes"] in ({"2": n["ground"]}, {"2": n["ground"], "3": n["vio"]})
        )
        and min(b["line"], b["gap"]) >= 150
        and b["min_finished_um"] >= 250,
        "process or planes",
    )
    deck = {p["id"]: p for p in b["parts"]}
    require(
        len(deck) == len(b["parts"])
        and {k: p["mpn"] for k, p in deck.items()} == q["bom"],
        "BOM and PCB differ",
    )
    term = connected(q, book)
    min_web = math.inf
    for key, item in deck.items():
        name = item["mpn"]
        rec = book["parts"][name]
        old = item.get("package") is None
        require(not old or name == LDO, "unexpected legacy package")
        pkg = legacy[name] if old else item["package"]
        require(
            pkg["height"] >= rec["height_um"]
            and all(a >= v for a, v in zip(pkg["body"], rec["body_um"], strict=True)),
            key + " envelope",
        )
        require(
            Counter(x[0] for x in pkg["sites"]) == Counter(rec["pins"]),
            key + " terminal ordinals",
        )
        expected = {}
        masks = []
        for label, f, role, pos, group in pkg["sites"]:
            i = int(label) - 1
            func = rec["functions"][i]
            target = n["roles"].get(key, rec["roles"])[i]
            target = {
                "ground_in": "ground",
                "power_in": "power",
                "io": "signal",
                "source(3.3V)": "source",
                "source(4.096V)": "source",
            }.get(target, target)
            if old:
                func = {0: "VIN", 4: "V33"}.get(i, func)
                if i == 2:
                    target = "signal"
            net = term[key + "." + label]
            if net is None:
                if target != "nc":
                    target = "unused"
            else:
                expected[label] = net
            require(
                f == func and role == target,
                key + "." + label + " function or direction",
            )
            land = pkg["lands"][group]
            require(
                land["rect"]
                and not land.get("smd")
                and rec["pads_um"][i] == pos + land["size"],
                key + " copper",
            )
            m = 35 if old else rec.get("mask_clearance_um", 30)
            require(
                land["mask"] == [v + 2 * m for v in land["size"]], key + " solder mask"
            )
            require(
                land["paste"]
                == (
                    paste_um[name][i]
                    if paste_um and name in paste_um
                    else [v - (20 if old else 0) for v in land["size"]]
                )
                and not land.get("paste_offsets"),
                key + " paste",
            )
            masks.append(pos + land["mask"])
        min_web = min(
            min_web, min(contact_gap(x, y) for x, y in combinations(masks, 2))
        )
        require(item["bind"] == expected, key + " PCB bind")
    require(min_web >= 80, "mask web")
    n["min_mask_web_um"] = min_web
    return n


def same(x, y, tag):
    require(
        math.isfinite(x) and math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-10),
        "reported " + tag,
    )


def cross_check(src, result):
    """Check reported pin timing and all claims that can be tested without board simulation."""
    fields(src, guaranteed=False, qualified=False, measured=False)
    e = src["electrical"]
    fields(e, guaranteed=False)
    fields(e["reference"], board_ripple_mv_pp=None, ripple_verified=False)
    f = result["rc"][-1]
    fields(e["filter"], resistor=PULL, capacitor=C0G)
    b = result["budget"]
    for label, key in [
        ("noise_mv_pp_typ_0p1_10hz", "reference_typ_uv_pp_0p1_10hz"),
        ("noise_mv_rms_typ_10_1000hz", "reference_typ_uv_rms_10_1000hz"),
    ]:
        same(e["reference"][label] * 1000, b[key], label)
    same(
        e["reference"]["static_ppm"], sum(b["reference_ppm"].values()), "reference ppm"
    )
    same(e["filter"]["tau_max_us"], f["tau_max_us"], "RC slow corner")
    s = result["timing"]
    for label, key in [
        ("conversion_max_us", "slow_first_data_us"),
        ("serial_us", "bus_us"),
        ("max_channel_sps", "sps_per_channel"),
        ("remaining_host_us", "host_slack_us"),
        ("reset_wait_us", "reset_cmd_wait_us"),
        ("read_setup_before_falling_ns", "adc_dout_valid_before_fall_ns"),
    ]:
        same(e["schedule"][label], s[key], label)
    same(e["schedule"]["rc_step_mv"] * 1000, f["residual_max_uv"], "RC settling")
    cost = e["budget"]
    same(cost["remaining_mv"] + cost["conditional_mv"], 2.5, "budget accounting")
    delta = 1000 * cost["conditional_mv"] - b["with_asymmetric_ripple_uv"]
    # Audit adds half a nominal code after decoding. The engine first charges
    # half a code at maximum positive VREF error, then applies the gain envelope.
    ppm = sum(b["reference_ppm"].values()) * 1e-6
    rel = ppm + b["ripple_budget_pp_mv"] / 4096
    gain = 1 + b["adc_gain_ppm"] * 1e-6

    def adjustment(r):
        return b["lsb_uv"] * ((1 + rel) * gain / (1 - r) - 1) / 2

    same(delta, adjustment(rel), "half-code guard")
    same(
        cost["base_mv"] * 1000, b["conditional_dc_sum_uv"] + adjustment(ppm), "baseline"
    )
    same(
        cost["remaining_if_all_leakage_na"],
        (2500 - 1000 * cost["conditional_mv"])
        * (1 - rel)
        / gain
        * 1000
        / b["input_resistance_max_ohm"],
        "leakage allowance",
    )
    return dict(
        engine_conditional_mv=cost["conditional_mv"],
        engine_minus_audit_uv=delta,
        comparison="Auditor uses nominal half LSB after scale correction. Engine guards a worst-case half LSB before scale correction. Analytical difference checked.",
    )


def test_faults(raw, old, book, rc):
    failures = {}

    def tweak(root, path, v):
        keys = path.split("/")
        for k in keys[:-1]:
            root = root[int(k) if k.isdigit() else k]
        k = keys[-1]
        root[int(k) if k.isdigit() else k] = v

    for key, path, v in [
        ("duplicate_import", "interfaces/imports/analog/1", TWO),
        ("other_package", "parts/" + ADC + "/package", "RHB32"),
        ("invented_bias", "parts/" + ADC + "/limits/input_current_max_na", 0.5),
        ("ripple_as_limit", "parts/" + REF + "/limits/ripple_max_uv_pp", 0.94208),
        ("wrong_programming", "interfaces/mode/pga_hex", "00"),
        ("mux_short", "interfaces/mode/input_mux_hex/3", "2C"),
        ("gpio_output", "interfaces/mode/gpio", True),
        ("positive_reference_off", "interfaces/mode/ref_hex", "30"),
        ("different_channel_order", "interfaces/adc/analog_pins/0", 4),
        ("full_scale_span", "interfaces/reference/output_v", 2.5),
        ("wrong_box", "interfaces/reference/box_span_k", 75),
        ("claim_typ_rms_as_pp", "interfaces/reference/noise_ppm_pp_typ", 0.35),
        ("min_delay", "interfaces/adc/delay_tmod", 14),
        ("reference_pin", "parts/" + REF + "/functions/6", "OUTS"),
        ("mirror", "parts/" + ADC + "/pads_um/3/0", 3250),
        ("resistor", "parts/" + SERIES + "/parameters/r_ohm", 47000),
        ("timer", "interfaces/adc/first_tmod", 256),
    ]:
        w = deepcopy(raw)
        tweak(w, path, v)
        failures[key] = rejects(lambda: verify(merge(w, old)))
    for key, kw in [
        ("slow_host", dict(host_us=250)),
        ("missing_wreg", dict(clocks=40)),
        ("too_short_cs", dict(cs_us=0.02)),
        ("too_fast", dict(sclk=11000000)),
        ("early_read", dict(power_us=2100)),
    ]:
        failures[key] = rejects(lambda: scheduling(book["interfaces"]["adc"], **kw))
    for key, kw in [
        ("outside_avdd", dict(vin=(4.75, 5.3))),
        ("reference_headroom", dict(vin=(4.5, 5.25))),
        ("esr_zero", dict(esr_mohm=0)),
        ("overload", dict(max_load_ma=11)),
        ("ripple", dict(ripple_pp_mv=0.51)),
    ]:
        failures[key] = rejects(lambda: error_budget(book, rc, **kw))
    return failures


def deck_faults(q, book, legacy, n, **options):
    failures = {}
    a, u, j = n["adc"], n["reference"], n["spi"]
    for tag, x, y in [
        ("ref_swap", u + ".2", u + ".6"),
        ("source_return", a + ".1", a + ".26"),
        ("reset", a + ".8", a + ".18"),
        ("reference_pair", a + ".29", a + ".30"),
        ("sclk_dout", j + ".2", j + ".5"),
        ("series_jumper", j + ".3", a + ".9"),
        ("gnd_dvdd", a + ".14", a + ".15"),
    ]:
        w = deepcopy(q)
        swap = {x: y, y: x}
        w["nets"] = {k: [swap.get(v, v) for v in seq] for k, seq in w["nets"].items()}
        failures[tag] = rejects(lambda: topology(w, book))
    for tag in [
        "bridge_nc",
        "pin_polarity",
        "rebind",
        "paste",
        "mask",
        "rotation",
        "drill",
        "omit_series",
        "adc_rating",
    ]:
        w = deepcopy(q)
        p = next(p for p in w["board"]["parts"] if p["id"] == a)
        if tag == "bridge_nc":
            w["nc"].remove(a + ".25")
            w["nets"][n["ground"]].append(a + ".25")
        elif tag == "pin_polarity":
            p["package"]["sites"][11][2] = "input"
        elif tag == "rebind":
            p["bind"]["29"] = n["vref"]
        elif tag in ["mask", "paste"]:
            p["package"]["lands"][p["package"]["sites"][0][4]][tag][0] += 10
        elif tag == "rotation":
            p["package"]["sites"][0][3].reverse()
        elif tag == "drill":
            w["board"]["min_finished_um"] = 249
        elif tag == "omit_series":
            w["bom"][n["branches"][0]["series"]] = SERIES
        elif tag == "adc_rating":
            p["mpn"] = "ADS124S06IPBSR"
        failures[tag] = rejects(lambda: board_check(w, book, legacy, **options))
    return failures


def report(path, assembly=None):
    raw = checked(path)
    deps = {k: Path("library") / k / "parts.json" for k in IMPORTS}
    old = {k: checked(p) for k, p in deps.items()}
    book = merge(raw, old)
    verify(book, native=True)
    rows = filters(book)
    result = dict(
        schema="PrecisionAudit/1",
        local_sha256=sha(path),
        import_sha256={k: sha(p) for k, p in deps.items()},
        materials=len(book["parts"]),
        local=len(raw["parts"]),
        timing=scheduling(book["interfaces"]["adc"]),
        rc=rows,
        budget=error_budget(book, rows[-1]),
        sensitivity_10ma=error_budget(book, rows[-1], max_load_ma=10),
        rejected=test_faults(raw, old, book, rows[-1]),
        measured=False,
        qualified=False,
        omitted=[
            "Remote source ground, board potential variation, alias spectrum and coupling.",
            "Bias bound near ground, charge injection, effective capacitance, ESR, host timing and loaded rails.",
            "Reference broadband noise and ripple, hysteresis, aging and actual DC transfer.",
        ],
    )
    if assembly:
        src = parse(assembly.read_bytes())
        q = (
            dict(src["schematic"], board=src["solution"]["board"])
            if "schematic" in src
            else src
        )
        old_hdi = checked(HDI)
        n = board_check(q, book, old_hdi)
        result.update(
            assembly=n,
            assembly_sha256=sha(assembly),
            reported_status=src.get("status"),
            reported_open=src.get("open"),
        )
        result["rejected"].update(deck_faults(q, book, old_hdi, n))
        if "electrical" in src:
            result["engine"] = cross_check(src, result)
            for key in [
                "reference_pass",
                "host_margin",
                "qualified",
                "budget",
                "settling",
            ]:
                v = deepcopy(src)
                e = v["electrical"]
                if key == "reference_pass":
                    e["reference"]["ripple_verified"] = True
                elif key == "host_margin":
                    e["schedule"]["remaining_host_us"] += 100
                elif key == "qualified":
                    v["qualified"] = True
                elif key == "budget":
                    e["budget"]["conditional_mv"] -= 0.1
                elif key == "settling":
                    e["schedule"]["rc_step_mv"] = 0
                result["rejected"][key] = rejects(lambda: cross_check(v, result))
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", type=Path, default=BOOK)
    ap.add_argument("--assembly", type=Path)
    ap.add_argument("--out", type=Path, default=Path("build/s37/catalog/audit.json"))
    opts = ap.parse_args()
    inputs = [
        opts.book,
        opts.assembly,
        HDI,
        *[Path("library") / key / "parts.json" for key in IMPORTS],
    ]
    if opts.out.resolve() in {
        p.resolve() for f in inputs if f for p in [f, f.with_suffix(".sha256")]
    }:
        ap.error("same input and output")
    try:
        result = report(opts.book, opts.assembly)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
        AttributeError,
        subprocess.SubprocessError,
    ) as exc:
        failed = dict(qualified=False, error=type(exc).__name__, message=str(exc))
        save(opts.out, failed)
        print(enc(failed).decode())
        raise SystemExit(2)
    save(opts.out, result)
    print(
        enc(
            dict(
                materials=result["materials"],
                rejected=len(result["rejected"]),
                assembly=result.get("assembly", {}).get("devices"),
                sps_per_channel=result["timing"]["sps_per_channel"],
                conditional_error_uv=result["budget"]["with_asymmetric_ripple_uv"],
                reported_status=result.get("reported_status"),
                qualified=False,
            )
        ).decode()
    )
