"""Offline audit of raw current and voltage terminals, ADC front ends and operating points.

Reconstruct the endpoint table from the connector and ADC convention. Sweep the two
divider candidates independently. All errors apply to a hypothetical DC model only.
"""

import argparse
import json
import math
from copy import deepcopy
from itertools import product
from pathlib import Path

import delivery_042 as dt
import precision_parts_037 as core
from delivery_042 import AuditError, digest, read, match, require, verified
from standalone_delivery_042 import check_package, readback, requested
from copper_graph_042 import copper_graph

INPUT_I, INPUT_V = "loop_4_20ma", "voltage_0_10v"
SHUNT = "TNPW1206120RBEEA"
PAIRS = [
    ("TNPW0402100KBEED", "TNPW040249K9BEED"),
    ("TNPW040243K2BEED", "TNPW040224K9BEED"),
]
CODES = {
    "can485": ("Can485Parts/1", {SHUNT: 120}),
    "ddr": ("DdrParts/1", {PAIRS[0][0]: 100000}),
    "ether": ("EtherParts/1", {PAIRS[0][1]: 49900}),
    "phase": ("PhaseParts/1", dict(zip(PAIRS[1], (43200, 24900), strict=True))),
}
ADC_PDF = "https://www.ti.com/lit/ds/symlink/ads124s08.pdf"
RES_PDF = "https://www.vishay.com/docs/28758/tnpw_e3.pdf"
UNKNOWN = [
    "External excitation only. No galvanic isolation, reverse connection, overvoltage, surge, plug sequencing or ESD test.",
    "ADC absolute bias at 0 V, maximum reference ripple, capacitor ESR under bias, warm-up and transient input errors unknown.",
    "Per-input errors use ideal return, without shared traces, terminal resistance, common-mode displacement or noise.",
    "Input resolution is a code-span calculation. ENOB, interference and anti-alias rejection have not been measured.",
    "Neither the 30 K local rise nor P70 mounting constraints are verified. No film temperature or ageing guarantee.",
    "The ADC land is derived from the lead envelope. No fabrication, mating, hardware, certification or stock evidence.",
]


def card_check(raw, records):
    match(
        (raw["schema"], raw["axes"], raw["units"], raw["parts"]),
        ("SensorParts/1", "top_view_x_right_y_up", "um", {}),
        "SCHEMA",
        "sensor",
    )
    f = raw["interfaces"]["frontend"]
    match(f["shunt"], SHUNT, "SHUNT", "mpn")
    match(
        f["divider_pairs"],
        [dict(top=a, bottom=b) for a, b in PAIRS],
        "DIVIDER",
        "pairs",
    )
    match(f["source"], ADC_PDF, "TIMING", "ADC source")
    require(
        "SBAS660C" in f["locator"] and "Table 29" in f["locator"], "TIMING", "locator"
    )
    pga = int(f["pga_hex"], 16)
    # SBAS660C p76 Table 29. Codes 0 and 7 are not monotonic with delay.
    delays = [14, 25, 64, 256, 1024, 2048, 4096, 1]
    require(
        0 <= pga <= 255
        and pga & 31 == 0
        and delays[pga >> 5] == f["delay_tmod"] == 2048,
        "DELAY",
        "PGA",
    )
    imports = raw["interfaces"]["imports"]
    match(imports, {s: list(m) for s, (_, m) in CODES.items()}, "IMPORTS", "frontend")
    for mpn, r in (pair for _, names in CODES.values() for pair in names.items()):
        p = records[mpn]
        big = mpn == SHUNT
        match(
            (p["maker"], p["package"], p["source"], p["origin"], p["pins"], p["roles"]),
            (
                "Vishay",
                "1206" if big else "0402",
                RES_PDF,
                "center",
                ["1", "2"],
                ["passive"] * 2,
            ),
            "IDENTITY",
            mpn,
        )
        require(
            bool(p["scope"])
            and "28758" in p["locator"]
            and p["identity_basis"] == "manufacturer_order_code",
            "EVIDENCE",
            mpn,
        )
        match(
            p["parameters"],
            dict(r_ohm=r, tolerance_pct=0.1, tcr_ppm_per_k=25),
            "VALUE",
            mpn,
        )
        match(
            p["limits"],
            dict(rated_v=200 if big else 75, rated_w_70c=0.52 if big else 0.13),
            "RATING",
            mpn,
        )
        leg, w, h = (1450, 1150, 1800) if big else (500, 550, 600)
        match(p["pads_um"], [[-leg, 0, w, h], [leg, 0, w, h]], "FOOTPRINT", mpn)
    hdr = records[core.TWO]
    match(
        (hdr["limits"], hdr["pins"], hdr["pads_um"]),
        (
            {"ssw_two_powered_a_per_pin": 4.7},
            ["1", "2"],
            [[1270, -1460, 1270, 3430], [-1270, 1460, 1270, 3430]],
        ),
        "PORT",
        core.TWO,
    )


def load(path):
    raw = verified(path)
    sources = {"sensor": digest(path)}
    paths = {}
    books = {}
    for key in ("precision", "analog", *CODES):
        p = dt.LIB / key / "parts.json"
        b = verified(p)
        sources[key] = digest(p)
        books[key] = b
        if key in CODES:
            match(
                (b["schema"], b["axes"], b["units"]),
                (CODES[key][0], "top_view_x_right_y_up", "um"),
                "SCHEMA",
                key,
            )
    p = core.merge(books["precision"], books)
    core.verify(p)
    cards = p["parts"]
    for key, (_, values) in CODES.items():
        for mpn in values:
            require(mpn not in cards, "DUPLICATE", mpn)
            cards[mpn] = books[key]["parts"][mpn]
    for key, b in books.items():
        for mpn, c in cards.items():
            if b["parts"].get(mpn) is c:
                paths[mpn] = key
    match(set(paths), set(cards), "PROVENANCE", "records")
    card_check(raw, cards)
    return raw, p, sources, paths


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def setup(q, book, f):
    match(q["op"], "sensor_interface", "OP", "request")
    n = len(q["inputs"])
    require(1 <= n <= 4, "COUNT", n)
    for k in (
        "rate_hz",
        "input_tolerance",
        "supply_v",
        "logic_v",
        "max_error_fraction",
        "max_reference_pp_mv",
    ):
        require(finite(q[k]), "NUMERIC", k)
    require(
        0 < q["rate_hz"]
        and 0 <= q["input_tolerance"] < 1
        and 0 < q["max_error_fraction"] < 1
        and 0 <= q["max_reference_pp_mv"] < 4096,
        "LIMIT",
        "request",
    )
    require(
        type(q["min_bits"]) is int and 1 <= q["min_bits"] <= 24, "RESOLUTION", "request"
    )
    match(q["logic_v"], 3.3, "VIO", "logic_v")
    lo, hi = q["ambient_c"]
    require(
        finite(lo) and finite(hi) and -40 <= lo <= hi and hi + 30 <= 85,
        "TEMPERATURE",
        "drift applicability",
    )
    for s in q["inputs"]:
        if s["kind"] == INPUT_I:
            require(
                finite(s["compliance_v"]) and s["compliance_v"] > 0,
                "COMPLIANCE",
                "loop",
            )
        else:
            match(s["kind"], INPUT_V, "INPUT", "kind")
            for key in ("source_ohm", "min_input_ohm"):
                require(finite(s[key]) and s[key] >= 0, "IMPEDANCE", key)
    api = book["interfaces"]
    a, r = api["adc"], api["reference"]
    v = q["supply_v"]
    vlo, vhi = v * (1 - q["input_tolerance"] - 0.03), v * (1 + q["input_tolerance"])
    require(2.7 <= vlo <= vhi <= 5.25, "SUPPLY", "AVDD")
    vref = r["output_v"]
    # The line term covers the complete change from the nominal Vout+0.5 V test input.
    ref_ppm = dict(
        initial=r["initial_ppm"],
        box=r["box_span_k"] * r["tcr_ppm_per_k"],
        line=max(abs(x - vref - 0.5) for x in (vlo, vhi)) * r["line_ppm_per_v"],
        load=max(r["load_sink_ppm_per_ma"], r["load_source_ppm_per_ma"]) * 0.1,
        ripple=q["max_reference_pp_mv"] * 1e3 / vref,
    )
    error = sum(ref_ppm.values()) / 1e6
    vminus, vplus = vref * (1 - error), vref * (1 + error)
    require(
        vlo >= vplus + r["dropout_max_v"]
        and vminus >= 0.5
        and vlo >= 3.3 * 1.015 + 0.238,
        "DROPOUT",
        "reference or logic",
    )
    tmin, tmax = lo, hi + 30
    dt = max(abs(tmin - 25), abs(tmax - 25))
    # Offset + drift, bipolar full-span INL, DC PSRR over both supply windows, CM at half AVDD.
    base_uv = dict(
        offset=a["offset_uv"],
        drift=a["offset_drift_nv_per_k"] * dt / 1000,
        inl=2 * vplus * a["inl_ppm_fsr"],
        avdd=(vhi - vlo) * 1e6 * 10 ** (-a["psrr_avdd_db"] / 20),
        dvdd=0.06 * 3.3 * 1e6 * 10 ** (-a["psrr_dvdd_db"] / 20),
        cmrr=vhi * 0.5e6 * 10 ** (-a["cmrr_db"] / 20),
    )
    # SPI WREG INPMUX, START, RDATA. CS setup/hold/inactive 1us each per transfer.
    sclk = q.get("sclk_hz", a["spi_hz"])
    require(finite(sclk) and 1e4 <= sclk <= 1e7, "SCLK", "sclk_hz")
    bus = 3 * 3e-6 + (24 + 8 + 32) / sclk
    mod = a["clock_hz"] / a["mod_div"]
    slow, fast = [mod * (1 + sign * a["clock_tolerance"]) for sign in (-1, 1)]
    conv = (a["first_tmod"] + f["delay_tmod"]) / slow
    return dict(
        temperature_c=[tmin, tmax],
        rise_assumed_k=30,
        vin_v=[vlo, vhi],
        vref_nom_v=vref,
        ref_load_assumed_ma=0.1,
        ref_ppm=ref_ppm,
        ref_interval_v=[vminus, vplus],
        ref_headroom_v=vlo - vplus - r["dropout_max_v"],
        adc_terms_uv=base_uv,
        gain_error=(a["gain_ppm"] + dt * a["gain_drift_ppm_per_k"]) * 1e-6,
        adc_bias_na_typ=a["bias_na_typ"],
        delay_min_s=f["delay_tmod"] / fast,
        bus_s=bus,
        conversion_s=conv,
        max_sps_each=1 / (n * (conv + bus)),
        host_slack_s=1 / (n * q["rate_hz"]) - conv - bus,
        max_lsb_v=2 * vplus / 2 ** a["bits"],
        linearity_reference="AVDD/2; extrapolated to single ended",
    )


def bounds(device, temps, key):
    x = device["parameters"]
    r = x[key]
    tzero = 20 if device["source"] == RES_PDF else 25
    spread = max(abs(t - tzero) for t in temps) * x["tcr_ppm_per_k"] * 1e-6
    # Endpoint envelope conservatively unions both signs of tolerance and TCR at maximum delta.
    return [
        r * (1 + sign * x["tolerance_pct"] * 0.01) * (1 + sign * spread)
        for sign in (-1, 1)
    ]


def channel(q, inp, op, cards, names):
    """Endpoint sweep for monotone DC networks. Uncertainty signs may differ between parts."""
    t = op["temperature_c"]
    loop = inp["kind"] == INPUT_I
    series = bounds(cards[core.PULL], t, "r_ohm")
    cap = bounds(cards[core.C0G], t, "c_f")
    r = [bounds(cards[m], t, "r_ohm") for m in names]
    nominal = [cards[m]["parameters"]["r_ohm"] for m in names]
    k0 = nominal[0] if loop else nominal[1] / sum(nominal)
    x0, x1 = (0.004, 0.020) if loop else (0, 10)
    corners = []
    stresses = []
    for resist in product(*r):
        if loop:
            (shunt,) = resist
            corners.append((shunt, shunt))
            stresses.append([(x1 * shunt, x1**2 * shunt)])
        else:
            high, low = resist
            for rs in (0, inp["source_ohm"]):
                total = high + low + rs
                corners.append((low / total, low * (high + rs) / total))
                stresses.append(
                    [(v * x1 / total, v * (x1 / total) ** 2) for v in (high, low)]
                )
    calibration, resist = zip(*corners)
    klo, khi = min(calibration), max(calibration)
    vmin, vmax = klo * x0, khi * x1
    power = {}
    for name, stress in zip(names, zip(*stresses, strict=True), strict=True):
        lim = cards[name]["limits"]
        volts, watts = map(max, zip(*stress))
        power[name] = dict(
            max_v=volts,
            max_w=watts,
            v_margin=lim["rated_v"] - volts,
            p70_margin_w=lim["rated_w_70c"] - watts,
            film_temperature_c=None,
        )
    # Conservative independent worst extrema: upper voltage and longest tau need not coincide.
    rlo, rhi = min(resist) + min(series), max(resist) + max(series)
    tau_min, tau_max = rlo * min(cap), rhi * max(cap)
    fc = [1 / (2 * math.pi * x) for x in (tau_max, tau_min)]
    settle = vmax * math.exp(-op["delay_min_s"] / tau_max)
    bias = rhi * op["adc_bias_na_typ"] * 1e-9
    gain = op["gain_error"]
    vref = op["vref_nom_v"]
    vlo, vhi = op["ref_interval_v"]
    scale = (1 + gain) * vref / vlo
    lsb = op["max_lsb_v"]
    static_v = sum(op["adc_terms_uv"].values()) * 1e-6
    # Reconstruct the decoded value at the four outer corners instead of trusting a summary.
    sampled = [
        (
            (x * k + sign * (static_v + bias + settle)) * (1 + sign * gain) * vref / ref
            + sign * vref / (1 << 24)
        )
        / k0
        - x
        for k, x, (sign, ref) in product([klo, khi], [x0, x1], [(-1, vhi), (1, vlo)])
    ]
    dc = max(abs(v) for v in sampled) / (x1 - x0)
    # Also reserve a half-code before gain & reference, and sum independent absolute errors.
    input_allow = (x1 - x0) * k0 * q["max_error_fraction"]
    network = max(abs(klo - k0), abs(khi - k0)) * x1
    adc = vmax * (scale - 1) + (static_v + bias + settle + lsb / 2) * scale
    fraction = (network + adc) / (k0 * (x1 - x0))
    spare = (input_allow - network - adc) / scale
    min_codes = (x1 - x0) * klo / lsb
    input_r = None if loop else sum(min(row) for row in r)
    load = x1 if loop else x1 / input_r
    margins = dict(
        range_v=vlo - vmax,
        below_supply_v=op["vin_v"][0] - vmax,
        error_fraction=q["max_error_fraction"] - fraction,
        header_amps_at_ssw=cards[core.TWO]["limits"]["ssw_two_powered_a_per_pin"]
        - load,
        adc_wait_s=op["host_slack_s"],
        p70_margin_w=min(row["p70_margin_w"] for row in power.values()),
        component_v=min(row["v_margin"] for row in power.values()),
        filter_v=cards[core.C0G]["limits"]["rated_v"] - vmax,
    )
    if loop:
        margins["compliance_v_before_copper"] = inp["compliance_v"] - vmax
    else:
        margins["input_r_ohm"] = input_r - inp["min_input_ohm"]
    return dict(
        kind=inp["kind"],
        candidates=list(names),
        unit="A" if loop else "V",
        nominal_v_per_unit=k0,
        dc_gain=[klo, khi],
        first_stage_v=[vmin, vmax],
        source_impedance_to_adc_ohm=[rlo, rhi],
        min_input_ohm=input_r,
        stress=power,
        start_step_v=vmax,
        charge_tau_max_s=tau_max,
        fc_hz=fc,
        in_adc_1khz_to_10khz_guidance=1e3 <= fc[0] and fc[1] <= 1e4,
        settled_residue_v=settle,
        adc_bias_sensitivity_v=bias,
        nominal_span_v=(x1 - x0) * k0,
        network_error_v=network,
        adc_budget_v=adc,
        span_code_bits_margin_vs_nominal_request=math.log2(min_codes) - q["min_bits"],
        span_codes_low_gain=min_codes,
        decoded_corner_fraction=dc,
        conditional_error_fraction=fraction,
        additional_input_referred_allowance_uv=spare * 1e6,
        additional_leakage_allowance_na=spare * 1e9 / rhi,
        margins=margins,
        feasible=all(v >= 0 for v in margins.values()),
        guaranteed_error=None,
    )


def candidates(q, book, f):
    op = setup(q, book, f)
    rows = []
    for i, s in enumerate(q["inputs"], 1):
        pool = [(SHUNT,)] if s["kind"] == INPUT_I else PAIRS
        choices = [channel(q, s, op, book["parts"], pair) for pair in pool]
        allowed = [v for v in choices if v["feasible"]]
        winner = (
            min(allowed, key=lambda v: v["conditional_error_fraction"])
            if allowed
            else None
        )
        rows.append(
            dict(
                port=f"J{i}",
                pin=8 - i,
                alternatives=choices,
                recommended=winner and winner["candidates"],
            )
        )
    return op, rows


def expected(q, rows):
    """Apply ordinal mapping to the independent connector and pin table."""
    bom = {}
    nets = {}
    roles = {}

    def add(ref, pn, *signals):
        require(ref not in bom, "DUPLICATE", ref)
        bom[ref] = pn
        for i, name in enumerate(signals, 1):
            nets[f"{ref}.{i}"] = name

    g, vin, logic, ref = "GND", "VIN", "V33", "VREF"
    add("JPWR", core.TWO, vin, g)
    roles["JPWR"] = ("source", "source")
    add("UP", core.LDO, vin, g, vin, None, logic)
    add("UR", core.REF, vin, vin, g, g, g, ref, ref, g)
    serial = ["SCLK", "CS_N", "DIN", "DOUT", "DRDY"]
    add("JSPI", core.SIX, g, *(s + "_H" for s in serial))
    roles["JSPI"] = ("passive", "output", "output", "output", "input", "input")
    for i, name in enumerate(serial, 2):
        add(f"RD{i}", core.SERIES, name + "_H", name)
        if name in ("SCLK", "DIN"):
            add(f"RB{i}", core.PULL, name, g)
    add("RP", core.PULL, logic, "CS_N")
    for name, pn, rail in [
        ("CA", core.COUT, vin),
        ("CD", core.COUT, logic),
        ("CBI", core.BULK, vin),
        ("CBO", core.BULK, logic),
        ("CRI", core.COUT, vin),
        ("CRH", core.CIN, vin),
        ("CRO", core.BULK, ref),
        ("CRD", core.CIN, ref),
    ]:
        add(name, pn, rail, g)
    analog = [None] * 4
    for i, (s, rc) in enumerate(zip(q["inputs"], rows, strict=True), 1):
        raw, mid, ain = f"RAW{i}", f"IN{i}", f"AIN{i}"
        analog[i - 1] = ain
        mpns = rc["recommended"]
        require(bool(mpns), "NO_FEASIBLE_CHOICE", i)
        loop = s["kind"] == INPUT_I
        add(f"J{i}", core.TWO, mid if loop else raw, g)
        roles[f"J{i}"] = ("source", "passive")
        add(f"R{i}", core.PULL, mid, ain)
        add(f"C{i}", core.C0G, ain, g)
        if loop:
            add(f"XS{i}", mpns[0], mid, g)
        else:
            add(f"XT{i}", mpns[0], raw, mid)
            add(f"XB{i}", mpns[1], mid, g)
    add(
        "U1",
        core.ADC,
        g,
        None,
        None,
        *reversed(analog),
        g,
        "CS_N",
        "DIN",
        "SCLK",
        "DOUT",
        "DRDY",
        g,
        logic,
        logic,
        g,
        logic,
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
        ref,
        None,
        None,
    )
    return bom, nets, roles


def close(x, y, name):
    require(
        finite(x) and math.isclose(x, y, abs_tol=2e-12, rel_tol=2e-10), "NUMBER", name
    )


def compare(q, d, op, rows, book, f):
    for k in ("qualified", "guaranteed", "measured"):
        require(d[k] is False, "CLAIM", k)
    require(
        d.get("production", False) is False
        and d.get("acceptance", "unknown") == "unknown",
        "CLAIM",
        "acceptance",
    )
    match(d["inputs"], q["inputs"], "INPUTS", "channels")
    match(d["stage"], q.get("stage", "route"), "STAGE", "request")
    match(len(d["frontend"]), len(rows), "COUNT", "frontend")
    active = []
    for i, (obs, expected_row) in enumerate(zip(d["frontend"], rows, strict=True), 1):
        match(obs["index"], i, "INDEX", i)
        match(len(obs["evaluated"]), len(expected_row["alternatives"]), "CANDIDATES", i)
        best = None
        for opt, rc in zip(obs["evaluated"], expected_row["alternatives"], strict=True):
            loop = rc["kind"] == INPUT_I
            names = [opt["shunt"]] if loop else [opt["top"], opt["bottom"]]
            match((opt["kind"], names), (rc["kind"], rc["candidates"]), "CANDIDATE", i)
            for label, key, factor in [
                ("max_error_fraction", "conditional_error_fraction", 1),
                ("frontend_error_mv", "network_error_v", 1e3),
                ("adc_error_mv", "adc_budget_v", 1e3),
                ("rc_step_mv", "settled_residue_v", 1e3),
                ("nominal_v_per_unit", "nominal_v_per_unit", 1),
            ]:
                close(opt[label], rc[key] * factor, label)
            for v, w in zip(opt["first_stage_v"], rc["first_stage_v"], strict=True):
                close(v, w, "first_stage_v")
            for v, w in zip(opt["gain_range"], rc["dc_gain"], strict=True):
                close(v, w, "gain_range")
            close(opt["filter"]["tau_max_us"], rc["charge_tau_max_s"] * 1e6, "tau_max")
            close(opt["filter"]["corner_hz"][0], rc["fc_hz"][0], "fc_min")
            if "r_source_min_ohm" in opt:
                close(opt["filter"]["corner_hz"][1], rc["fc_hz"][1], "fc_max")
                close(
                    opt["span_codes_low_gain"], rc["span_codes_low_gain"], "min_codes"
                )
            # The old generic ADC model allows a 0-ohm source for its fast corner.
            require(
                opt["filter"]["corner_hz"][1] + 1e-7 >= rc["fc_hz"][1],
                "BANDWIDTH",
                "fc upper",
            )
            require(
                opt["feasible"] is rc["feasible"]
                and bool(opt["failures"]) != rc["feasible"],
                "SCREEN",
                i,
            )
            if names == expected_row["recommended"]:
                best = opt
        match(obs["selected"], best, "SELECTION", i)
        if best:
            active.append(best)
    if len(active) < len(rows):
        require(
            d["ok"] is False
            and d["status"] == "sensor_constraints"
            and not d.get("solution"),
            "CLAIM",
            "infeasible",
        )
        return False
    mode = dict(book["interfaces"]["mode"], pga_hex=f["pga_hex"])
    match(d["mode"], mode, "MODE", "converter")
    match(d["frontend_source"], f, "PROVENANCE", "front-end")
    close(
        d["input_error"]["worst_fraction"],
        max(x["max_error_fraction"] for x in active),
        "worst",
    )
    close(d["input_error"]["limit_fraction"], q["max_error_fraction"], "limit")
    close(d["rate_hz"], q["rate_hz"], "request rate")
    close(
        d["reference"]["required_mv_pp"], q["max_reference_pp_mv"], "reference ripple"
    )
    for k, v in [
        ("conversion_max_us", 1e6 * op["conversion_s"]),
        ("min_delay_us", op["delay_min_s"] * 1e6),
        ("serial_us", 1e6 * op["bus_s"]),
        ("max_channel_sps", op["max_sps_each"]),
        ("remaining_host_us", op["host_slack_s"] * 1e6),
    ]:
        close(d["electrical"]["schedule"][k], v, k)
    match(d["reference"], d["electrical"]["reference"], "REFERENCE", "summary")
    require(
        d["reference"]["ripple_verified"] is False
        and d["reference"]["board_ripple_mv_pp"] is None
        and d["electrical"]["guaranteed"] is False
        and d["input_error"]["guaranteed"] is False,
        "CLAIM",
        "error terms",
    )
    for i, sel in enumerate(active, 1):
        current = sel["kind"] == INPUT_I
        pos, neg = (f"XS{i}", f"XS{i}") if current else (f"XT{i}", f"XB{i}")
        rail = d["recommended_conditions"]
        loads = [p for p in rail["loads"] if p["source"][0] == f"J{i}.1"]
        match(len(loads), 1, "LOAD", i)
        probe = loads[0]
        match(
            (probe["source"], probe["sink"]),
            ([f"J{i}.1", f"J{i}.2"], [pos + ".1", neg + ".2"]),
            "RETURN",
            i,
        )
        close(probe["voltage_v"], 2.4 if current else 10, "voltage")
        rc = next(
            x
            for x in rows[i - 1]["alternatives"]
            if x["candidates"] == rows[i - 1]["recommended"]
        )
        close(probe["amps"], 0.02 if current else 10 / rc["min_input_ohm"], "load")
        for pin, name, term in zip(
            ([pos] if current else [pos, neg]),
            rc["candidates"],
            (["shunt"] if current else ["top", "bottom"]),
            strict=True,
        ):
            heat = sel[term + "_max_w"]
            require(
                rc["stress"][name]["max_w"] - 1e-12
                <= heat
                <= book["parts"][name]["limits"]["rated_w_70c"],
                "POWER",
                pin,
            )
            for contact in (1, 2):
                close(rail["watts"][pin + "." + str(contact)], heat / 2, "power split")
    return True


def bind(q, d, book, rows, out):
    s = d["schematic"]
    bom, mapping, roles = expected(q, rows)
    match(s["bom"], bom, "BOM", "materials")
    match(dt.partition(s["nets"], s["nc"]), mapping, "TERMINALS", "schematic")
    require(
        d["parts"] == len(bom) and d["nets"] == len(s["nets"]), "COUNT", "nets or parts"
    )
    raw = d["request"]["board"]
    state = d.get("solution")
    board = state["board"] if state else raw
    match(
        (board["size"], len(board["copper"])),
        (q["size_um"], q["layers"]),
        "BOARD",
        "request",
    )
    require(
        board["process"] == "ML23"
        and board["ground"] == "GND"
        and board["planes"]["2"] == "GND"
        and board["min_finished_um"] >= 250
        and min(board["gap"], board["line"]) >= 150
        and len(board["copper"]) == 4
        and len(board["dielectric"]) == 3,
        "RULES",
        "board",
    )
    parts = requested(raw, board)
    match({k: p["mpn"] for k, p in parts.items()}, bom, "BOM", "PCB")
    hdi = dt.LIB / "hdi/parts23.json"
    lib = verified(hdi)
    out["hdi"] = dict(file=hdi.as_posix(), sha256=digest(hdi))
    out["board"] = dict(
        size_um=board["size"], layers=q["layers"], planes=board["planes"]
    )
    out["parts"] = {}
    for ref, p in parts.items():
        name = p["mpn"]
        card = book["parts"][name]
        ext = not p.get("package")
        match(ext, name == core.LDO, "SOURCE", ref)
        pkg = lib[name] if ext else p["package"]
        # For an unplaced package check local pads with the identity transform only.
        item = check_package(
            out, p if state else dict(p, rot=0, bottom=False, at=[0, 0]), card, pkg, ext
        )
        if not state:
            del item["placement"]
            for pin in item["pins"].values():
                del pin["at_um"]
        for ord, pin in item["pins"].items():
            key = ref + "." + ord
            match(pin["net"], mapping[key], "ASSIGNMENT", key)
            if ref in roles:
                match(pin["role"], roles[ref][int(ord) - 1], "DIRECTION", key)
        out["parts"][ref] = item
    out["counts"] = dict(
        parts=len(bom),
        terminals=len(mapping),
        nc=len(s["nc"]),
        nets=len(s["nets"]),
        mpns=len(set(bom.values())),
    )
    out["topology"] = "PASS"
    if state and "routes" in state:
        seen = dt.unique((t["net"], t) for t in state["routes"])
        missing = set(s["nets"]) - set(seen)
        require(set(seen) <= set(s["nets"]), "ROUTE", "foreign")
        match(set(state.get("open", [])), missing, "ROUTE", "solution")
        match(set(d.get("open", [])), missing, "ROUTE", "summary")
        out["open"] = sorted(missing)
        if missing:
            require(not d["ok"], "CLAIM", "open nets")
            out["geometry"] = "FAIL"
        else:
            out["copper"] = copper_graph(board, state["routes"], out["parts"])
            out["geometry"] = "PASS"
    return lib


def rejected(fn, label):
    try:
        fn()
    except AuditError as e:
        return e.code
    raise RuntimeError(f"undetected mutation {label}")


def card_tests(raw, book):
    bad = {}
    for k, v in [
        ("delay_tmod", 1024),
        ("pga_hex", "A8"),
        ("shunt", PAIRS[0][0]),
        ("source", "unsourced"),
    ]:
        clone = deepcopy(raw)
        clone["interfaces"]["frontend"][k] = v
        bad[k] = rejected(lambda: card_check(clone, book["parts"]), k)
    for mpn in [SHUNT, *PAIRS[0], *PAIRS[1]]:
        for k, v in [
            ("parameters", "r_ohm"),
            ("parameters", "tolerance_pct"),
            ("parameters", "tcr_ppm_per_k"),
            ("limits", "rated_w_70c"),
            ("limits", "rated_v"),
            ("pads_um", 0),
        ]:
            cards = deepcopy(book["parts"])
            if k == "pads_um":
                cards[mpn][k][v][0] += 1
            else:
                cards[mpn][k][v] *= 2
            key = f"{mpn}.{k}.{v}"
            bad[key] = rejected(lambda: card_check(raw, cards), key)
    return bad


def adverse(q, book, f):
    """Re-evaluate altered specifications; do not actually energize a connector."""
    stress = {}
    loop = dict(kind=INPUT_I, compliance_v=4)
    volt = dict(kind=INPUT_V, min_input_ohm=50000, source_ohm=100)
    # Fixed perturbation controls keep these tests independent of the caller's margins.
    base = dict(
        q,
        inputs=[loop, volt],
        rate_hz=20,
        supply_v=5,
        input_tolerance=0.05,
        ambient_c=[0, 45],
        sclk_hz=1000000,
        max_error_fraction=0.01,
        max_reference_pp_mv=1,
    )
    for name, probe in [
        ("low_compliance", dict(base, inputs=[dict(loop, compliance_v=0.5)])),
        (
            "high_input_resistance",
            dict(base, inputs=[dict(volt, min_input_ohm=200000)]),
        ),
        ("voltage_source", dict(base, inputs=[dict(volt, source_ohm=50000)])),
        ("rate", dict(base, rate_hz=200)),
        ("accuracy", dict(base, max_error_fraction=1e-6)),
        ("short_wait", dict(base, inputs=[volt])),
    ]:
        _, rows = candidates(
            probe, book, f if name != "short_wait" else dict(f, delay_tmod=256)
        )
        fails = [
            {k: v for k, v in rc["margins"].items() if v < 0}
            for r in rows
            if r["recommended"] is None
            for rc in r["alternatives"]
        ]
        require(fails and all(fails), "INJECTION", name)
        stress[name] = fails
    for name, change in [
        ("rail", dict(input_tolerance=0.1)),
        ("bits", dict(min_bits=25)),
        ("excess_temperature", dict(ambient_c=[0, 60])),
    ]:
        stress[name] = rejected(lambda: setup(dict(q, **change), book, f), name)
    r = book["parts"][SHUNT]
    w = 24**2 / r["parameters"]["r_ohm"]
    require(w > r["limits"]["rated_w_70c"], "INJECTION", "miswire")
    stress["miswire_24v_to_loop"] = dict(
        ideal_resistor_only_w=w,
        p70_w=r["limits"]["rated_w_70c"],
        status="FAIL",
        scope="No fault test or energy protection design.",
    )
    return stress


def assembly_tests(q, d, op, rows, book, f):
    faults = {}
    for k in [
        "sense_tie",
        "mux_swap",
        "spi_swap",
        "power_polarity",
        "absent_nc",
        "mode",
        "part",
        "false_ripple",
        "shifted_error",
        "load_return",
        "heat",
        "pad",
        "port_role",
        "pin_owner",
    ]:
        c = deepcopy(d)
        s = c["schematic"]

        def swap(a, b):
            for pins in [*s["nets"].values(), s["nc"]]:
                pins[:] = [a if t == b else b if t == a else t for t in pins]

        if k == "sense_tie":
            swap("UR.6", "UR.2")
        elif k == "mux_swap":
            swap("U1.7", "U1.6")
        elif k == "spi_swap":
            swap("U1.10", "U1.12")
        elif k == "power_polarity":
            swap("JPWR.1", "JPWR.2")
        elif k == "absent_nc":
            s["nc"].remove("U1.25")
        elif k == "mode":
            c["mode"]["pga_hex"] = "60"
        elif k == "part":
            ref = next(k for k in s["bom"] if k.startswith("X"))
            s["bom"][ref] = core.PULL
        elif k == "false_ripple":
            c["reference"]["ripple_verified"] = True
        elif k == "shifted_error":
            c["frontend"][0]["evaluated"][0]["max_error_fraction"] *= 0.1
        elif k == "load_return":
            c["recommended_conditions"]["loads"][-1]["sink"][1] = "U1.1"
        elif k == "heat":
            watts = c["recommended_conditions"]["watts"]
            watts[next(x for x in watts if x.startswith("X"))] = 0
        else:
            part = next(x for x in c["request"]["board"]["parts"] if x["id"] == "J1")
            if k == "pad":
                part["package"]["sites"][0][3][0] += 10
            elif k == "port_role":
                part["package"]["sites"][0][2] = "input"
            else:
                part["bind"]["1"] = "GND"

        def mutated():
            compare(q, c, op, rows, book, f)
            bind(q, c, book, rows, dict(unknown=[]))

        faults[k] = rejected(mutated, k)
    return faults


def board_budget(d, op, rows):
    """Do not infer board voltages from single-resistor catalog estimates.

    Use the actual separate rail solution as an input. Reconcile every load,
    reintegrate divider copper and independently decode gain and reference.
    """
    s = d["board_screen"]
    require(
        not s["qualified"] and not s.get("measured") and not s.get("mesh_qualified"),
        "CLAIM",
        "board",
    )
    if s.get("converged") is not True:
        require(not d["ok"] and not s["ok"], "CLAIM", "no convergence")
        return dict(status="FAIL", reason=s["status"])
    rail = d["recommended_conditions"]
    b = d["solution"]["board"]
    volts = s.get("port_volts")
    match(rail["max_rise_c"], op["rise_assumed_k"], "RISE", "test limit")
    close(rail["ambient_c"], op["temperature_c"][1] - op["rise_assumed_k"], "ambient")
    close(rail["max_drop_fraction"], 0.03, "supply budget")
    match(rail["pitch_um"], s["pitch_um"], "MESH", "pitch")
    drops = []

    def check_uv(value, target, label):
        require(finite(value) and abs(value - target) < 2e-6, "POTENTIAL", label)

    for load, item in zip(rail["loads"], s["terminals"], strict=True):
        src, sink = load["source"], load["sink"]
        match((src, sink), (item["source"], item["sink"]), "LOOP", "ports")
        if volts:
            check_uv(
                (volts[src[0]] - volts[sink[0]]) * 1e6, item["feed_mv"] * 1000, "feed"
            )
            check_uv(
                (volts[sink[1]] - volts[src[1]]) * 1e6,
                item["return_mv"] * 1000,
                "return",
            )
        drop = item["feed_mv"] + item["return_mv"]
        close(item["actual_v"], load["voltage_v"] - drop / 1000, "terminal voltage")
        # Voltage is signed. The +/- allowance is symmetric even when
        # common-return current reverses the reference offset.
        margin = load["voltage_v"] * 1000 * rail["max_drop_fraction"] - abs(drop)
        close(item["drop_margin_mv"], margin, "terminal margin")
        drops.append(margin)
    if volts:
        sense = volts["U1.30"] - volts["UR.6"]
        ret = volts["U1.29"] - math.fsum(volts[f"UR.{k}"] for k in (3, 4, 5, 8)) / 4
        check_uv((sense - ret) * 1e6, s["ref_offset_uv"], "reference")
    routes = {r["net"]: r for r in d["solution"]["routes"]}
    details = []
    nominal = op["vref_nom_v"]
    vneg = op["ref_interval_v"][0] - abs(s["ref_offset_uv"]) * 1e-6
    require(vneg > 0, "REFERENCE", "collapse")
    factor = nominal * (1 + op["gain_error"]) / vneg
    ok = s["rail_ok"]
    if ok:
        require(
            min(drops) >= 0 and s["max_rise_k"] <= rail["max_rise_c"], "CLAIM", "rail"
        )
    for i, (obs, row) in enumerate(zip(s["channels"], rows, strict=True), 1):
        match(i, obs["index"], "CHANNEL", "board")
        rc = next(
            x for x in row["alternatives"] if x["candidates"] == row["recommended"]
        )
        loop = rc["kind"] == INPUT_I
        terminal = next(t for t in s["terminals"] if t["source"][0] == f"J{i}.1")
        for field in ("feed", "return"):
            close(terminal[field + "_mv"] * 1000, obs[field + "_uv"], field)
        if volts:
            bottom = ("XS" if loop else "XB") + str(i)
            check_uv(
                1e6 * (volts[bottom + ".2"] - volts["U1.1"]),
                obs["local_ground_offset_uv"],
                "reference ground",
            )
        swing = abs(obs["feed_uv"]) + abs(obs["return_uv"])
        local = abs(obs["local_ground_offset_uv"])
        if loop:
            margin = rc["margins"]["compliance_v_before_copper"] - swing * 1e-6
            close(obs["burden_remaining_v"], margin, "compliance")
            require(
                obs["divider_inventory_uv"] == 0 and obs["pickup_error_uv"] >= local,
                "LOOP",
                "shunt pickup",
            )
            if volts:
                local += abs(volts[f"R{i}.1"] - volts[f"XS{i}.1"]) * 1e6
                check_uv(local, obs["pickup_error_uv"], "current pickup")
        else:
            margin = None
            run = routes[f"IN{i}"]
            length = sum(b["copper"] + b["dielectric"])
            rho = 1.724e-8 * (1 + 0.00393 * (op["temperature_c"][1] - 20))

            def squares(index, line):
                u, v, layer = line
                width = run.get("width_um", {}).get(
                    str(index),
                    b.get("rules", {}).get("width_um", {}).get(run["net"], b["line"]),
                )
                return math.dist(u, v) / (width * b["copper"][layer - 1])

            conductor = math.fsum(
                squares(k, line) for k, line in enumerate(run["lines"])
            )
            barrels = math.fsum(
                length / (math.pi * ((v["tool"] / 2) ** 2 - (v["finished"] / 2) ** 2))
                for v in run["vias"]
            )
            uv = (conductor + barrels) * rho * 1e12 * 10 / rc["min_input_ohm"]
            check_uv(uv, obs["divider_inventory_uv"], "inventory")
            check_uv(
                local + 2 * uv + swing * rc["dc_gain"][1],
                obs["pickup_error_uv"],
                "divider pickup",
            )
        additive = (
            sum(op["adc_terms_uv"].values()) * 1e-6
            + rc["settled_residue_v"]
            + rc["adc_bias_sensitivity_v"]
            + op["max_lsb_v"] / 2
            + obs["pickup_error_uv"] * 1e-6
        )
        error = (
            rc["network_error_v"]
            + rc["first_stage_v"][1] * (factor - 1)
            + additive * factor
        ) / rc["nominal_span_v"]
        close(obs["error_fraction"], error, "decoded board error")
        fits = error <= d["input_error"]["limit_fraction"] and (
            margin is None or margin >= 0
        )
        match(fits, obs["ok"], "CLAIM", row["port"])
        ok = ok and fits
        details.append(
            dict(port=row["port"], error_fraction=error, burden_remaining_v=margin)
        )
    worst = max(z["error_fraction"] for z in details)
    close(worst, s["worst_fraction"], "worst board channel")
    close(
        d["input_error"]["limit_fraction"] - worst,
        s["error_margin_fraction"],
        "board margin",
    )
    match((ok, ok), (s["ok"], d["ok"]), "CLAIM", "board margin")
    return dict(
        status="PASS" if ok else "FAIL",
        channels=details,
        terminal_pairs=len(drops),
        minimum_drop_margin_mv=min(drops),
        worst_fraction=worst,
        port_differences="PASS" if volts else "UNKNOWN",
        scope="Reconcile rail results and conductor inventory. No independent field or thermal solution.",
    )


def board_tests(d, op, rows):
    mutations = {}
    for name in (
        "terminal",
        "identity",
        "pickup",
        "thermal_claim",
        "board_error",
        "reference",
        "port",
        "divider",
    ):
        clone = deepcopy(d)
        s = clone["board_screen"]
        if name == "terminal":
            s["terminals"][0]["actual_v"] += 0.01
        elif name == "identity":
            s["terminals"][-1]["sink"].reverse()
        elif name == "pickup":
            s["channels"][0]["pickup_error_uv"] += 100
        elif name == "thermal_claim":
            s["mesh_qualified"] = True
        elif name == "board_error":
            s["worst_fraction"] *= 0.9
        elif name == "reference":
            s["ref_offset_uv"] += 200
        elif name == "port":
            if not s.get("port_volts"):
                continue
            s["port_volts"]["U1.1"] += 0.01
        else:
            index = next(
                (j for j, inp in enumerate(d["inputs"]) if inp["kind"] == INPUT_V), None
            )
            if index is None:
                continue
            s["channels"][index]["divider_inventory_uv"] += 100
        mutations[name] = rejected(lambda: board_budget(clone, op, rows), name)
    return mutations


def verify(request, book_path, assembly_path=None, cam=None):
    raw, book, sources, paths = load(book_path)
    f = raw["interfaces"]["frontend"]
    q = read(request)
    op, rows = candidates(q, book, f)
    passed = all(row["recommended"] for row in rows)
    report = dict(
        schema="sensor-audit/1",
        request_sha256=digest(request),
        books=sources,
        unknown=UNKNOWN.copy(),
        binding="UNKNOWN",
        topology="UNKNOWN",
        geometry="UNKNOWN",
        cam="UNKNOWN",
        conditional="PASS" if passed else "FAIL",
        acceptance="UNKNOWN" if passed else "FAIL",
        measured=False,
        qualified=False,
        production=False,
        conditions=op,
        inputs=rows,
        card_mutations=card_tests(raw, book),
        adverse=adverse(q, book, f),
    )
    if assembly_path:
        d = read(assembly_path)
        report["assembly_sha256"] = digest(assembly_path)
        ok = compare(q, d, op, rows, book, f)
        report["original"] = {
            k: d.get(k)
            for k in (
                "stage",
                "status",
                "ok",
                "open",
                "error_status",
                "power_status",
                "dft_missing",
            )
        }
        if not ok:
            require(cam is None, "CAM", "failed sensor constraints")
            return report
        lib = bind(q, d, book, rows, report)
        report["binding"] = "PASS"
        report["assembly_faults"] = assembly_tests(q, d, op, rows, book, f)
        bom = d["schematic"]["bom"]
        report["evidence"] = {}
        for name in sorted(set(bom.values())):
            item = book["parts"][name]
            report["evidence"][name] = dict(
                library=paths[name],
                source=item["source"],
                locator=item["locator"],
                scope=item["scope"],
                refs=sorted(k for k, p in bom.items() if name == p),
                limits=item.get("limits"),
                parameters=item.get("parameters"),
            )
        if not d["ok"] or report["geometry"] == "FAIL":
            report["acceptance"] = "FAIL"
        if report["geometry"] == "PASS" and d["solution"].get("dft"):
            from probe_revision_043 import audit

            state = dict(d["solution"], key=d["key"])
            report["access"] = audit(state, report["parts"], lib, metadata=state["dft"])
        if "board_screen" in d:
            report["board_budget"] = board_budget(d, op, rows)
            if d["board_screen"].get("converged"):
                report["board_faults"] = board_tests(d, op, rows)
        if cam:
            require(report["geometry"] == "PASS", "CAM", "missing routes")
            state = d["solution"]
            readback(report, dict(state, key=state.get("key") or d["key"]), cam, lib)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", type=Path, default=Path("library/sensor/parts.json"))
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--assembly", type=Path)
    parser.add_argument("--cam", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    if a.cam and not a.assembly:
        parser.error("--cam requires --assembly")
    if not __debug__:
        parser.error("optimized mode unsupported")
    try:
        report = verify(a.request, a.book, a.assembly, a.cam)
    except AuditError as e:
        report = dict(
            schema="sensor-audit/1",
            acceptance="FAIL",
            code=e.code,
            where=e.location,
            qualified=False,
            measured=False,
        )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    dt.save(a.out, report)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "acceptance",
                    "conditional",
                    "counts",
                    "binding",
                    "topology",
                    "geometry",
                    "open",
                    "cam",
                    "code",
                    "where",
                )
                if k in report
            }
        )
    )
    if report["acceptance"] == "FAIL":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
