"""Read back the header, cable mapping, signal directions and power boundaries.

Use only local project files and published engineering data. No routing executable,
hardware, cable or online service is accessed by this script.
"""

import argparse
import hashlib
import json
import math
import re
from copy import deepcopy
from itertools import product
from pathlib import Path

import delivery_042 as dt
from delivery_042 import AuditError, match, require, unique, read, verified, digest

MCU = "STM32F413ZHJ6"
TRX = "SN65HVD75DR"
ADC = "ADS124S08IPBSR"
SERIES = "CRCW080547R0FKEA"
PULL = "CRCW08054K70FKEA"
HEADERS = {2: "analog", 3: "can485", 4: "can485", 5: "bga", 6: "analog", 9: "bga"}
AFFINE = {
    MCU: ([0.7, 0], [0.3, 0], [1, -0.4], [0, 0.4], 8, 1, [2.7, 3.6]),
    TRX: ([0, 2], [0, 0.8], [0, 2.4], [0, 0.4], 8, 2, [3.0, 3.6]),
    ADC: ([0.7, 0], [0.3, 0], [0.8, 0], [0.2, 0], 1, 1, [2.7, 3.6]),
}
PDF = {
    "tsm": "ec75fbd6cf5e66615ff46a01bd08ae26d760b4fddbc710e7533ecd5e70aef0cc",
    "housing": "9c3ea7005b5b710f73cac545866fd7e37c26005aa1e26b5f7b511fdc16104c9b",
    "contact": "979e855cdbbca9692c5eaff306cb775658cefeb24303ba21f640e210f1021ca9",
}
SUPPORTED = {
    "uart": {"TX", "RX", "DIR", "GND"},
    "spi": {"MOSI", "MISO", "CS_N", "SCLK", "DRDY", "GND"},
}
DRIVE = {
    "controller": {"TX", "DIR", "MOSI", "CS_N", "SCLK"},
    "device": {"RX", "MISO", "DRDY"},
}
MAPPING = {
    ADC: {"11": "SCLK", "9": "CS_N", "10": "MOSI", "12": "MISO", "13": "DRDY"},
    TRX: {"1": "RX", "2": "DIR", "3": "DIR", "4": "TX"},
}
ISSUES = [
    "Cross-vendor nominal dimensional screen only. Pair engagement, connector orientation and crimp quality not physically validated.",
    "No assigned rating for a cross-mated current path. Resistance, insulation and conductor load limits require application data.",
    "No board power exchange. All board supplies and common-ground shift must be verified separately.",
    "Static levels. Internal pull states, independent supply ramp, backfeed, line transients, SI, EMI and timing closure not proven.",
]


def catalogue(book, libs, raw=None):
    match(
        (book["schema"], book["parts"], book["units"]),
        ("HarnessParts/1", {}, "um"),
        "SCHEMA",
        "harness",
    )
    cfg = book["interfaces"]
    for k, h in PDF.items():
        p = book["evidence"][k]
        match(p["sha256"], h, "SOURCE", k)
        if raw:
            require(Path(p["file"]).name == p["file"], "EVIDENCE", "filename")
            match(digest(raw / p["file"]), h, "SOURCE", k)
    c, x, w = cfg["contact"], cfg["housing"], cfg["wire"]
    match(
        (
            c["mpn"],
            c["finish"],
            c["mate_square_um"],
            c["contact_a"],
            c["insulation_od_um"],
            c["gauge_awg"],
            c["allowed_awg"],
        ),
        ("M20-1180042", "gold", 640, 3, [900, 1600], [22, 30], [22, 24, 26, 28, 30]),
        "CONTACT",
        "M20-118",
    )
    match(
        (
            x["series"],
            x["post_length_um"],
            x["pitch_um"],
            x["rated_temp_c"],
            x["contact_a"],
            x["polarized"],
            x["pin1_mark"],
            x["initial_contact_max_mohm"],
        ),
        ("M20-106", [5500, 6300], 2540, [-25, 85], 3, False, "triangle", 20),
        "HOUSING",
        "M20-106",
    )
    match(
        (
            w["mpn"],
            w["maker"],
            w["gauge_awg"],
            w["strands"],
            w["strand_awg"],
            w["dcr_nom_ohm_per_kft"],
            w["dcr_basis_c"],
            w["current_rating_a"],
        ),
        ("3050", "Alpha Wire", 24, 7, 32, 25, 20, None),
        "WIRE",
        "hookup",
    )
    match(
        w["insulation_od_um"],
        [round(25400 * inch, 1) for inch in (0.054, 0.058)],
        "WIRE",
        "OD",
    )
    require(
        w["gauge_awg"] in c["allowed_awg"]
        and inside(w["insulation_od_um"], c["insulation_od_um"]),
        "OD",
        "conductor",
    )
    require(
        cfg["policy"]["transfer_power"] is False
        and cfg["policy"]["physical_tested"] is False
        and cfg["policy"]["mating_qualified"] is False
        and cfg["policy"]["harness_current_limit_a"] is None
        and cfg["policy"]["contact_resistance_max_mohm"] is None,
        "CLAIM",
        "rating",
    )
    match(
        set(cfg["headers"]),
        {f"TSM-1{n:02d}-01-L-SV" for n in HEADERS},
        "CATALOG",
        "TSM",
    )
    for n, group in HEADERS.items():
        mpn = f"TSM-1{n:02d}-01-L-SV"
        h = cfg["headers"][mpn]
        p = libs[group]["parts"][mpn]
        mate = f"M20-106{n:02d}00"
        match(
            (
                h["pins"],
                h["housing"],
                h["book"],
                h["pitch_um"],
                h["post_height_um"],
                h["post_square_in"],
            ),
            (n, mate, group, 2540, 5840, 0.025),
            "HEADER",
            mpn,
        )
        match(
            (p["source"], h["housing_source"], p["rating_sha256"]),
            (h["source"], "https://www.harwin.com/products/" + mate, PDF["tsm"]),
            "SOURCE",
            mpn,
        )
        match(p["parameters"], dict(post_height_um=5840, pitch_um=2540), "POST", mpn)
        match(p["pins"], list(map(str, range(1, n + 1))), "PIN_ORDER", mpn)
        match(
            p["pads_um"],
            [
                [(n + 1 - 2 * i) * 1270, 1460 * (-1) ** i, 1270, 3430]
                for i in range(1, n + 1)
            ],
            "LAND",
            mpn,
        )
    for mpn, want in AFFINE.items():
        logic = cfg["logic"][mpn]
        match(
            tuple(
                logic[k]
                for k in (
                    "vih",
                    "vil",
                    "voh",
                    "vol",
                    "test_ma",
                    "input_leak_ua",
                    "supply_v",
                )
            ),
            want,
            "LOGIC",
            mpn,
        )
        match(
            (logic["input_ceiling"], logic["input_floor"]),
            ([1, 0], [0, 0]),
            "ENVELOPE",
            mpn,
        )
        require(
            logic["source"].startswith("https://")
            and bool(logic["locator"])
            and bool(logic["scope"]),
            "SOURCE",
            mpn,
        )
    m = cfg["logic"][MCU]
    match(
        (m["spi_dividers"], m["hsi_fraction"], m["hsi_temperature_c"], m["hsi_nom_hz"]),
        ([1 << i for i in range(1, 9)], [-0.04, 0.04], [-10, 85], 16000000),
        "OSC",
        MCU,
    )
    a = cfg["logic"][ADC]
    match(
        (a["spi_sclk_max_hz"], a["spi_half_min_ns"], a["spi_mode"]),
        (10_000_000, 40, 1),
        "CLOCK",
        ADC,
    )
    return dict(
        header_pairs=len(HEADERS),
        source_files="PASS" if raw else "UNKNOWN",
        insertion_margin_um=[
            5840 - x["post_length_um"][0],
            x["post_length_um"][1] - 5840,
        ],
        post_minus_nominal_mate_um=0.025 * 25400 - c["mate_square_um"],
        insulation_margin_um=[
            w["insulation_od_um"][0] - 900,
            1600 - w["insulation_od_um"][1],
        ],
        dcr_20c_ohm_per_m=w["dcr_nom_ohm_per_kft"] / 304.8,
        cross_mating="UNKNOWN",
        harness_rating_a=None,
    )


def inside(span, target):
    lo, hi = span
    return (
        all(type(x) in (int, float) and math.isfinite(x) for x in (*span, *target))
        and target[0] <= lo <= hi <= target[1]
    )


def reject(call, label):
    try:
        call()
    except AuditError as e:
        return e.code
    raise RuntimeError("mutation not detected: " + label)


def i2c_lines(rows, logic_v, rate_hz, total_pf):
    """Single-domain analytical open-drain screen. Rows are [Rmin,Rmax] for external pulls."""
    require(
        rows and all(inside(row, [1, 1e7]) for row in rows),
        "PULL",
        "missing or invalid",
    )
    require(
        inside(logic_v, [2.7, 3.6]) and 0 < rate_hz <= 400000 and total_pf > 0,
        "I2C",
        "supply/capacitance/rate",
    )
    low, high = [1 / math.fsum(1 / p[i] for p in rows) for i in range(2)]
    sink = (logic_v[1] - 0.4) / low * 1000
    rise = math.log(7 / 3) * high * total_pf * 0.001
    limit = 1000 if rate_hz <= 100000 else 300
    return dict(
        rise_ns=rise,
        rise_margin_ns=limit - rise,
        sink_ma=sink,
        sink_margin_ma=3 - sink,
        input_cap_margin_pf=400 - total_pf,
        parallel_ohm=[low, high],
        conditional=rise <= limit and sink <= 3 and total_pf <= 400,
        assumptions="30%-70%, 0.4 V at 3 mA, one common pull-up supply, total bus capacitance provided. No physical board or AF validation.",
        source="https://www.ti.com/lit/an/slva689a/slva689a.pdf",
        locator="Table 1. Also NXP UM10204 section 7.1.",
    )


def independent_i2c():
    # Analytical coupons; no claim the UART/SPI examples have an I2C configuration.
    pull = [4700 * 0.99 * 0.99, 4700 * 1.01 * 1.01]
    rows = {
        k: i2c_lines([pull] * n, [3.18, 3.35], rate, cap)
        for k, n, rate, cap in [
            ("single_standard", 1, 100000, 100),
            ("single_fast", 1, 400000, 100),
            ("parallel_fast", 2, 400000, 100),
            ("overloaded", 6, 400000, 100),
            ("large_bus", 1, 100000, 450),
        ]
    }
    match(
        [r["conditional"] for r in rows.values()],
        [True, False, True, False, False],
        "I2C",
        "reference checks",
    )
    rows["no_pullup"] = reject(
        lambda: i2c_lines([], [3.18, 3.35], 100000, 100), "missing pull"
    )
    return rows


def near(actual, want, where):
    require(
        type(actual) in (float, int)
        and math.isclose(actual, want, rel_tol=1e-10, abs_tol=1e-12),
        "NUMBER",
        where,
    )


def keymap(rows, key="id"):
    return unique((item[key], item) for item in rows)


def canonical(obj):
    return hashlib.sha256(
        json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf8")
    ).hexdigest()


def expand(request, materialized, d):
    """Bind independently generated board records to each nested request."""
    source = materialized if materialized else request
    match(
        {k: v for k, v in source.items() if k != "boards"},
        {k: v for k, v in request.items() if k != "boards"},
        "REQUEST",
        "system",
    )
    boards = keymap(source["boards"])
    match(set(boards), set(keymap(request["boards"])), "REQUEST", "board list")
    pending = {}
    for row in request["boards"]:
        key = row["id"]
        original = row["design"]
        resolved = boards[key]
        design = resolved["design"]
        match(
            {k: v for k, v in resolved.items() if k != "design"},
            {k: v for k, v in row.items() if k != "design"},
            "REQUEST",
            key,
        )
        if "solution" in original:
            match(design, original, "REQUEST", key)
            continue
        require(materialized and "solution" in design, "RESOLVED", key)
        pending[key] = dict(
            request_sha256=canonical(original),
            op=original["op"],
            board_key=design["key"],
            status=design["status"],
        )
        board = design["solution"]["board"]
        match(
            (board["size"], len(board["copper"])),
            (original["size_um"], original["layers"]),
            "REQUEST_SIZE",
            key,
        )
        low, high = row["supply"]["source_v"]
        require(
            low >= original["supply_v"] * (1 - original["input_tolerance"]) - 1e-12
            and high
            <= original["supply_v"] * (1 + original["input_tolerance"]) + 1e-12,
            "REQUEST_SUPPLY",
            key,
        )
        if original["op"] == "sensor_interface":
            match(design["inputs"], original["inputs"], "REQUEST_INPUTS", key)
            near(
                design["electrical"]["schedule"]["sclk_hz"],
                original.get("sclk_hz", 1000000),
                key,
            )
        if original["op"] == "can485_design":
            match(
                design["rate_bps"]["rs485"], original["rs485_bps"], "REQUEST_RATE", key
            )
        if original["op"] == "bga_controller":
            match(
                design["selected"]["spi_hz"],
                [original["spi_hz"]] * original["spi"],
                "REQUEST_RATE",
                key,
            )
    match(set(pending), set(d["generation"]), "GENERATION", "board ids")
    for key, record in pending.items():
        match({k: d["generation"][key][k] for k in record}, record, "GENERATION", key)
    return source, set(pending)


def view(card, libs, cfg):
    d = card["design"]
    sc = d["schematic"]
    board = d["solution"]["board"]
    trace = keymap(d["solution"]["routes"], "net")
    match(set(trace), set(sc["nets"]), "ROUTE_SET", card["id"])
    terms = dt.partition(sc["nets"], sc["nc"])
    pcb = keymap(board["parts"])
    match({ref: p["mpn"] for ref, p in pcb.items()}, sc["bom"], "BOARD_BOM", card["id"])
    sites = {}
    coords = {}
    records = {}
    for ref, p in pcb.items():
        pkg = p.get("package") or libs["hdi"][p["mpn"]]
        m = p["mpn"]
        loc = {"at_um": p["at"], "angle": p["rot"], "face": "B" if p["bottom"] else "T"}
        if m in cfg["headers"]:
            h = cfg["headers"][m]
            rec = libs[h["book"]]["parts"][m]
            match([s[0] for s in pkg["sites"]], rec["pins"], "HEADER_ORDER", ref)
            records[ref] = h
        ids = {s[0] for s in pkg["sites"]}
        require(set(p["bind"]) <= ids, "BIND_KEYS", ref)
        for num, fn, role, xy, land in pkg["sites"]:
            key = ref + "." + num
            require(key not in sites, "DUPLICATE", key)
            wh = pkg["lands"][land]["size"]
            sites[key] = dict(
                ref=ref, num=num, fn=fn, role=role, mpn=m, net=p["bind"].get(num)
            )
            if m in cfg["headers"]:
                a, b, w, hg = rec["pads_um"][int(num) - 1]
                match(
                    (fn, xy, wh), ("CONTACT" + num, [a, b], [w, hg]), "HEADER_PIN", key
                )
                pad = dt.absolute(loc, xy, wh)[0]
                post = dt.absolute(loc, [a, 0], wh)[0]
                coords[key] = dict(
                    pad_um=pad, post_um=post, rotation=loc["angle"], bottom=p["bottom"]
                )
            if m in MAPPING:
                book = libs["can485" if m == TRX else "precision"]["parts"][m]
                match(
                    fn, book["functions"][book["pins"].index(num)], "PIN_FUNCTION", key
                )
    match({k: v["net"] for k, v in sites.items()}, terms, "PCB_TERMINALS", card["id"])
    g = board["ground"]
    supply = card["supply"]
    logic = card["logic"]
    high, low = supply["pins"]
    up = logic["pin"]
    vin, rail = terms[high], terms[up]
    require(len({g, rail, vin, None}) == 4 and terms[low] == g, "POLARITY", card["id"])
    a, b, source = [sites[x] for x in [high, low, up]]
    require(
        a["role"] == b["role"] == source["role"] == "source"
        and a["ref"] == b["ref"]
        and a["mpn"] == "TSM-102-01-L-SV"
        and (a["num"], b["num"]) == ("1", "2"),
        "SOURCE",
        high,
    )
    drop = d["recommended_conditions"]["max_drop_fraction"]
    require(0 <= drop <= 0.1, "IR_BUDGET", card["id"])
    if source["mpn"] == "TLV75533PDBVR":
        regulator = source["mpn"]
        match(
            (source["num"], pcb[source["ref"]]["bind"]),
            ("5", {"1": vin, "2": g, "3": vin, "5": rail}),
            "EXTERNAL_POWER",
            up,
        )
        spec = libs["bga"]["parts"][regulator]["limits"]
        match(
            (spec["output_tolerance"], spec["dropout_max_v"]),
            (0.015, 0.238),
            "REGULATOR",
            up,
        )
        envelope = [3.3 * (0.985 - drop), 3.3 * 1.015]
        require(
            supply["source_v"][0] * (1 - drop) >= envelope[1] + 0.238, "DROPOUT", up
        )
    else:
        spec = libs["thermal_parts"]["interfaces"]["buck"]
        regulator = "TPS62172DSGR"
        match(
            (source["mpn"], source["num"], spec["mpn"], spec["psm_initial_pct"]),
            ("74437324022", "2", regulator, [-3.5, 4]),
            "BUCK",
            up,
        )
        feed = pcb[source["ref"]]["bind"]["1"]
        require(feed not in {g, vin, rail, None}, "BUCK_SW", up)
        regs = [p["bind"] for p in pcb.values() if p["mpn"] == regulator]
        match(
            regs,
            [
                {
                    "1": g,
                    "2": vin,
                    "3": vin,
                    "4": g,
                    "5": g,
                    "6": rail,
                    "7": feed,
                    "9": g,
                }
            ],
            "BUCK_PINS",
            up,
        )
        envelope = [3.3 * (0.965 - drop), 3.3 * 1.04]
    require(
        logic["range_v"][0] <= envelope[0] + 1e-12
        and logic["range_v"][1] >= envelope[1] - 1e-12,
        "MISSING_CORNER",
        up,
    )
    require(
        inside(supply["source_v"], supply["accepted_v"])
        and inside(supply["accepted_v"], [4.75, 5.25]),
        "SUPPLY_V",
        high,
    )
    require(inside(logic["range_v"], [2.7, 3.6]), "LOGIC_V", up)
    missing = [
        pin
        for pin, net in terms.items()
        if net and not any(trace[net][k] for k in ("lines", "vias"))
    ]
    require(not missing, "EMPTY_ROUTE", missing[:2])
    return dict(
        id=card["id"],
        design=d,
        pcb=pcb,
        headers=records,
        ports=keymap(card["ports"]),
        coords=coords,
        terms=terms,
        sites=sites,
        rail=rail,
        ground=g,
        vin=vin,
        volts=logic["range_v"],
        power={high, low, up},
        nets=sc["nets"],
        envelope=envelope,
        regulator=regulator,
        drop=drop,
        report=dict(
            id=card["id"],
            key=d["key"],
            input_limits_v=supply["accepted_v"],
            cold_routes_sha256=canonical(d["solution"]["routes"]),
            status=d["status"],
            power_status=d.get("power_status"),
            supply_pins=supply["pins"],
            source_v=supply["source_v"],
            logic_source=up,
            logic_net=rail,
            logic_v=logic["range_v"],
            external_only=True,
        ),
    )


def chip(v, active, role, signal, side, libs):
    pads = [v["sites"][pin] for pin in active]
    chips = {p["ref"] for p in pads}
    where = active[0] if active else v["id"] + "." + signal
    require(len(chips) == 1, "ACTIVE_COUNT", where)
    ref = next(iter(chips))
    m = v["pcb"][ref]["mpn"]
    expected = (
        MCU if side == "controller" else TRX if signal in SUPPORTED["uart"] else ADC
    )
    match(m, expected, "FUNCTION_CHIP", where)
    require(inside(v["volts"], AFFINE[m][-1]), "LOGIC_SUPPLY", where)
    bind = v["pcb"][ref]["bind"]
    if m in MAPPING:
        expected_pins = {k for k, f in MAPPING[m].items() if f == signal}
        match({p["num"] for p in pads}, expected_pins, "ACTIVE_PINS", where)
        require(all(p["role"] == role for p in pads), "SIGNAL_DIRECTION", where)
        for k in ["8"] if m == TRX else ["15", "16"]:
            match(bind[k], v["rail"], "ACTIVE_VDD", where)
        match(bind["5" if m == TRX else "14"], v["ground"], "ACTIVE_GND", where)
        return m, ref, ref
    require(len(pads) == 1, "MCU_SINGLE_PIN", where)
    item = pads[0]
    mux = v["design"]["mux"][item["net"]]
    ball = libs["bga"]["interfaces"]["mcu"]["balls"][item["num"]]
    match(
        (item["fn"], mux["pin"], mux["ball"], mux["role"]),
        (ball["name"], ball["name"], item["num"], item["role"]),
        "MCU_MUX",
        where,
    )
    require(
        ball["gpio"] and not re.match(r"PC1[345]\b", item["fn"]),
        "GPIO_CAPABILITY",
        where,
    )
    for slot, bi in libs["bga"]["interfaces"]["mcu"]["balls"].items():
        if bi["name"] in ("VDD", "VSS"):
            match(
                bind[slot],
                v["rail"] if bi["name"] == "VDD" else v["ground"],
                "MCU_POWER",
                slot,
            )
    if signal in ("DIR", "DRDY"):
        require(
            mux["function"] is None
            and mux["af"] is None
            and mux["role"] == "signal"
            and re.fullmatch("GPIO[0-9]+", item["net"]),
            "GPIO_MODE",
            where,
        )
        return m, ref, None
    fn = mux["function"]
    suffix = {"CS_N": "NSS", "SCLK": "SCK"}.get(signal, signal)
    bus = "USART" if signal in ("TX", "RX") else "SPI"
    require(
        isinstance(fn, str)
        and re.fullmatch(bus + "[12]_" + suffix, fn)
        and fn in ball["af"]
        and mux["af"] == ball["af"][fn]
        and item["role"] == role,
        "MCU_AF",
        where,
    )
    return m, ref, fn.split("_")[0]


def history(v, port, signal, record, libs):
    pin = record["pin"]
    require(
        pin in port["signals"][signal] and pin in v["coords"] and pin not in v["power"],
        "CONTACT_CHOICE",
        pin,
    )
    site = v["sites"][pin]
    c = v["coords"][pin]
    net = site["net"]
    ref = site["ref"]
    h = v["headers"][ref]
    want = dict(
        board=v["id"],
        port=port["id"],
        pin=pin,
        jack=ref,
        mpn=site["mpn"],
        net=net,
        housing=h["housing"],
        positions=h["pins"],
        contact=int(site["num"]),
        pad_um=c["pad_um"],
        rotation=c["rotation"],
        bottom=c["bottom"],
        pin1_pad_um=v["coords"][ref + ".1"]["pad_um"],
    )
    match({k: record.get(k) for k in want}, want, "CONTACT_INFO", pin)
    result = dict(
        **want, post_um=c["post_um"], pin1_post_um=v["coords"][ref + ".1"]["post_um"]
    )
    if signal == "GND":
        require(
            net == v["ground"]
            and site["role"] == "passive"
            and record["role"] == "ground"
            and not record.get("active")
            and not record.get("passives"),
            "GROUND_POLARITY",
            pin,
        )
        return result | dict(role="ground")
    require(net and net not in {v["ground"], v["rail"], v["vin"]}, "SIGNAL_SUPPLY", pin)
    role = "output" if signal in DRIVE[port["role"]] else "input"
    require(
        site["role"] in ("passive", "input" if role == "output" else "output")
        and record["role"] == role,
        "DIRECTION",
        pin,
    )
    active = []
    passive = []
    pull = []
    series = []
    todo = [net]
    seen = set()
    while todo:
        bus = todo.pop()
        for p in v["nets"][bus]:
            if p == pin:
                continue
            s = v["sites"][p]
            m = s["mpn"]
            if m in AFFINE:
                active.append(p)
                continue
            require(m in (PULL, SERIES), "EXTRA_LOAD", p)
            r = s["ref"]
            if r in seen:
                continue
            seen.add(r)
            other = v["pcb"][r]["bind"][{"1": "2", "2": "1"}[s["num"]]]
            require(other and other != bus, "RESISTOR_PATH", p)
            rating = libs["analog" if m == PULL else "precision"]["parts"][m][
                "parameters"
            ]
            ohm = 4700 if m == PULL else 47
            match(
                (rating["r_ohm"], rating["tolerance_pct"], rating["tcr_ppm_per_k"]),
                (ohm, 1, 100),
                "RESISTOR_SPEC",
                p,
            )
            passive.append(
                dict(part=r, mpn=m, ohm=ohm, bias=m == PULL, pullup=other == v["rail"])
            )
            if m == PULL:
                require(other in (v["ground"], v["rail"]), "BIAS_RAIL", p)
                pull.append(other)
            else:
                require(
                    bus == net
                    and not series
                    and other not in (v["ground"], v["rail"], v["vin"]),
                    "SERIES",
                    p,
                )
                series.append(other)
                todo.append(other)
    m, chip_ref, group = chip(v, active, role, signal, port["role"], libs)
    correct = {
        TRX: {"TX": v["rail"], "DIR": v["ground"]},
        ADC: {"SCLK": v["ground"], "MOSI": v["ground"], "CS_N": v["rail"]},
        MCU: {"CS_N": v["rail"]},
    }[m].get(signal)
    match(pull, [] if correct is None else [correct], "BIAS_COUNT_OR_POLARITY", pin)
    match(len(series), int(m == ADC), "SERIES_COUNT", pin)
    if series:
        require(all(v["terms"][p] == series[0] for p in active), "BYPASS", pin)
    match(
        (sorted(record["active"]), record["active_mpn"]),
        (sorted(active), m),
        "ACTIVE",
        pin,
    )
    match(keymap(record["passives"], "part"), keymap(passive, "part"), "PASSIVES", pin)
    return result | dict(
        active=active,
        role=role,
        chip=chip_ref,
        group=group,
        mpn_active=m,
        logic=v["volts"],
        pulls=pull,
        series=series,
        passives=passive,
    )


def bounds(pair, domain):
    return [pair[0] * v + pair[1] for v in domain]


def current(tx, rx, temp=False):
    tol = 0.99 * (0.99 if temp else 1)
    return (
        sum(e["logic"][1] * len(e["pulls"]) / (4700 * tol) for e in [tx, rx])
        + len(rx["active"]) * AFFINE[rx["mpn_active"]][5] * 1e-6
    )


def dc(tx, rx, res, total, temp=False):
    drive = AFFINE[tx["mpn_active"]]
    sink = AFFINE[rx["mpn_active"]]
    i = current(tx, rx, temp)
    series = 47 * 1.01 * (1.01 if temp else 1) * sum(len(e["series"]) for e in [tx, rx])
    dv = i * (res + series) + total * res

    def margin(a, b):
        return min(x - y for x, y in product(a, b)) - dv

    return dict(
        high_margin_v=margin(
            bounds(drive[2], tx["logic"]), bounds(sink[0], rx["logic"])
        ),
        low_margin_v=margin(
            bounds(sink[1], rx["logic"]), bounds(drive[3], tx["logic"])
        ),
        nominal_high_margin_v=margin(bounds(drive[2], [3.3]), bounds(sink[0], [3.3])),
        nominal_low_margin_v=margin(bounds(sink[1], [3.3]), bounds(drive[3], [3.3])),
        input_domain_margin_v=min(0, rx["logic"][0] - tx["logic"][1]),
        load_ma=i * 1e3,
        drive_margin_ma=drive[4] - i * 1e3,
        series_and_wire_ohm=series + res,
        drop_v=dv,
        return_allowance_v=total * res,
    )


def timing(link, clock, host, dev, master, bus, libs):
    rate = link["rate_hz"]
    if link["protocol"] == "uart":
        require(
            rate <= dev["rate_bps"]["rs485"]
            and clock["requested_bps"] == rate
            and clock["baud_error_verified"] is False,
            "SERIAL_BAUD",
            bus,
        )
        return dict(baud=rate, verified=False)
    spec = libs["bga"]["interfaces"]
    ad = dev["electrical"]["schedule"]
    host = host["selected"]
    match(host["clock"], spec["clock"], "CLOCK_PLAN", bus)
    c = host["clock"]
    index = int(bus[-1])
    source = c["source_hz"] * c["n"] / c["m"] / c["p"] / c["ahb"]
    pclk = source / c["apb" + str(3 - index)]
    near(source, host["nominal_hz"], bus)
    old = pclk / c["spi" + str(index) + "_div"]
    near(old, host["spi_hz"][index - 1], bus)
    require(
        rate == old or master.get("allow_prescaler") is True, "PRESCALER_CHANGE", bus
    )
    require(
        rate == ad["sclk_hz"]
        and rate in {pclk / 2**k for k in range(1, 9)}
        and dev["mode"]["spi_mode"] == 1
        and ad["serial_clocks"] == 64,
        "SPI_RATE",
        bus,
    )
    low, high = 0.96 * rate, 1.04 * rate
    require(high <= min(1e7, spec["spi"]["max_hz_by_controller"][bus]), "SCLK", bus)
    remaining = (
        ad["slot_us"] - ad["conversion_max_us"] - ad["host_guard_us"] - 64e6 / low
    )
    ok = dict(
        parent_hz=pclk,
        old_hz=old,
        prescaler=pclk / rate,
        nominal_hz=rate,
        mode=1,
        half_margin_ns=5e8 / high - 40,
        slot_remaining_us=remaining,
    )
    require(remaining >= 0 and ok["half_margin_ns"] >= 0, "SLOT_TIME", bus)
    for k, value in ok.items():
        near(clock[k], value, k)
    match(
        (clock["changed"], clock["sensitivity_hz"]),
        (rate != old, [low, high]),
        "SPI_SENSITIVITY",
        bus,
    )
    return ok | dict(sensitivity_hz=[low, high], verified=False)


def cable(link, candidate, vs, libs, ledger):
    name = link["id"]
    proto = link["protocol"]
    rate = link["rate_hz"]
    length = link["length_mm"]
    match(
        (
            candidate["protocol"],
            candidate["rate_hz"],
            candidate["length_mm"],
            candidate["transfer_power"],
        ),
        (proto, rate, length, False),
        "CABLE",
        name,
    )
    require(
        proto in SUPPORTED
        and 0 < length <= 10000
        and 0 < rate <= 5e7
        and link["a"]["board"] != link["b"]["board"],
        "LINK",
        name,
    )
    wires = keymap(candidate["wires"], "signal")
    match(set(wires), SUPPORTED[proto], "WIRE_SET", name)
    match(candidate["terminals"], 2 * len(wires), "CRIMP_COUNT", name)
    res = 25 * length / 304800
    near(candidate["one_wire_nominal_ohm"], res, name)
    endpoints = {}
    plans = {}
    pins = {}
    housings = {}
    for side in ("a", "b"):
        jack = link[side]
        pid = candidate[side + "_port"]
        v = vs[jack["board"]]
        port = v["ports"][pid]
        require(
            pid in jack["ports"]
            and port["protocol"] == proto
            and inside([rate, rate], port["rate_hz"]),
            "PORT",
            pid,
        )
        match(set(port["signals"]), set(wires), "PORT_SIGNALS", pid)
        require(port["role"] in DRIVE and port["role"] not in plans, "ROLE", pid)
        groups = set()
        chips = set()
        endpoint = {}
        for signal, wire in wires.items():
            end = history(v, port, signal, wire[side], libs)
            endpoint[signal] = end
            slot = (v["id"], end["jack"])
            if slot not in pins:
                pins[slot] = set()
                housings[slot] = dict(
                    board=v["id"],
                    jack=end["jack"],
                    housing=end["housing"],
                    triangle_to_board_pin=1,
                    pin1_pad_um=end["pin1_pad_um"],
                )
            require(end["contact"] not in pins[slot], "DUPLICATE_TERMINAL", end["pin"])
            pins[slot].add(end["contact"])
            for kind, ident in [("jack", end["jack"]), ("port", pid)]:
                match(
                    ledger.setdefault((v["id"], kind, ident), name),
                    name,
                    "CABLE_REUSE",
                    ident,
                )
            if signal != "GND":
                chips.add(end["chip"])
                if end["group"]:
                    groups.add(end["group"])
                for kind, k in [
                    ("net", end["net"]),
                    *[("terminal", p) for p in end["active"]],
                ]:
                    key = (v["id"], kind, k)
                    require(key not in ledger, "ACTIVE_REUSE", k)
                    ledger[key] = name
        require(len(groups) == len(chips) == 1, "BUS_COHERENCE", name)
        endpoints[side] = endpoint
        plans[port["role"]] = (v["design"], port, next(iter(groups)))
    for key, h in housings.items():
        n = vs[key[0]]["headers"][key[1]]["pins"]
        h.update(used=sorted(pins[key]), empty=sorted(set(range(1, n + 1)) - pins[key]))
    match(
        unique(((h["board"], h["jack"]), h) for h in candidate["housings"]),
        housings,
        "HOUSING",
        name,
    )
    fixed = link.get("fixed", [])
    routed = {(endpoints["a"][s]["pin"], endpoints["b"][s]["pin"]) for s in wires}
    require(
        len(set(map(tuple, fixed))) == len(fixed) and set(map(tuple, fixed)) <= routed,
        "MANDATORY_PAIR",
        name,
    )
    master, port, bus = plans["controller"]
    clock = timing(
        link, candidate["clock"], master, plans["device"][0], port, bus, libs
    )
    loads = {}
    rows = []
    issues = []
    for signal in wires:
        a = endpoints["a"][signal]
        b = endpoints["b"][signal]
        if signal == "GND":
            require(wires[signal]["dc"] is None, "GND_DATA", name)
            continue
        tx, rx = (a, b) if a["role"] == "output" else (b, a)
        match((tx["role"], rx["role"]), ("output", "input"), "DRIVE_CONFLICT", signal)
        loads[signal] = (tx, rx)
    total, temp_total = [
        math.fsum(current(*x, t) for x in loads.values()) for t in (False, True)
    ]
    for signal, x in loads.items():
        v = dc(*x, res, total)
        warm = dc(*x, res, temp_total, True)
        for k, value in v.items():
            near(wires[signal]["dc"][k], value, name + "/" + signal + "/" + k)
        for key, issue in (
            ("drive_margin_ma", "driver_load"),
            ("high_margin_v", "high_margin"),
            ("low_margin_v", "low_margin"),
            ("input_domain_margin_v", "input_range"),
        ):
            if v[key] < 0:
                issues.append(signal + "." + issue)
        rows.append(
            dict(
                signal=signal,
                drivers=x[0]["active"],
                receivers=x[1]["active"],
                dc=v,
                resistors_100k_sensitivity=warm,
            )
        )
    match(sorted(candidate["holds"]), sorted(issues), "DC_HOLDS", name)
    return dict(
        id=name,
        signals=rows,
        terminals=2 * len(wires),
        housings=list(housings.values()),
        length_mm=length,
        conductor_mm=len(wires) * length,
        nominal_ohm=res,
        return_ma=total * 1000,
        clock=clock,
        endpoints=endpoints,
        issues=sorted(issues),
    )


def compare(q, d, libs, cfg, materialized=None):
    q, generated = expand(q, materialized, d)
    require(
        q["op"] == "interconnect" and q["detail"] and d["wiring_ok"] is True,
        "INPUT",
        "detailed wired response required",
    )
    require(
        all(d[k] is False for k in ("qualified", "measured", "production")),
        "CLAIM",
        "hardware",
    )
    require(
        2 <= len(q["boards"]) <= 3 and 1 <= len(q["links"]) <= 4, "BOUNDS", "system"
    )
    vs = unique((c["id"], view(c, libs, cfg)) for c in q["boards"])
    links = keymap(q["links"])
    match(
        {row[s]["board"] for row in links.values() for s in ("a", "b")},
        set(vs),
        "DISCONNECTED",
        "boards",
    )
    supplied = keymap(d["boards"])
    harness = keymap(d["cables"])
    match(set(supplied), set(vs), "BOARD_IDS", "input")
    match(set(links), set(harness), "CABLE_IDS", "input")
    match(
        (d["terminal"], d["wire"]),
        (cfg["contact"], cfg["wire"]),
        "MATERIAL",
        "assembly",
    )
    upstream = []
    levels = []
    for key, v in vs.items():
        match(
            {k: supplied[key][k] for k in v["report"]},
            v["report"],
            "BOARD_CONDITIONS",
            key,
        )
        bound = supplied[key]["logic_bound"]
        match(
            (bound["source"], bound["max_drop_fraction"]),
            (v["regulator"], v["drop"]),
            "LOGIC_SOURCE",
            key,
        )
        for index, val in enumerate(v["envelope"]):
            near(bound["conditional_v"][index], val, key)
        if key not in generated:
            upstream.append(dict(board=key, issue="upstream_unreplayed"))
        if v["design"]["ok"] is not True:
            upstream.append(
                dict(board=key, issue="upstream", status=v["design"]["status"])
            )
    ledger = {}
    results = []
    for k, link in links.items():
        row = cable(link, harness[k], vs, libs, ledger)
        if row["issues"]:
            levels.append(dict(link=k, issues=row["issues"]))
        results.append(row)
    match(
        [e for e in d["holds"] if "board" in e], upstream, "UPSTREAM", "blocked board"
    )
    match(
        [
            dict(link=e["link"], issues=sorted(e["issues"]))
            for e in d["holds"]
            if "link" in e
        ],
        levels,
        "BLOCKERS",
        "logic",
    )
    match(len(d["holds"]), len(upstream) + len(levels), "EXTRA_HOLDS", "logic")
    expected = not (upstream or levels) and d["status"] != "search_budget"
    match(d["ok"], expected, "SYSTEM_SIGNOFF", "result")
    if d["status"] != "search_budget":
        match(
            d["status"],
            "conditional_wiring" if expected else "electrical_hold",
            "SYSTEM_STATUS",
            "result",
        )
    selection = [
        dict(
            id=k,
            a=harness[k]["a_port"],
            b=harness[k]["b_port"],
            wires=len(harness[k]["wires"]),
        )
        for k in links
    ]
    match(selection, d["selected"], "SELECTION", "system")
    return dict(
        review="MATCH",
        system_status=d["status"],
        wiring="MATCH",
        qualified=False,
        measured=False,
        boards=[
            v["report"] | dict(pins=len(v["terms"]), upstream=v["design"]["status"])
            for v in vs.values()
        ],
        links=results,
        housings=sum(len(c["housings"]) for c in results),
        conductors=sum(c["terminals"] // 2 for c in results),
        terminals=sum(c["terminals"] for c in results),
        conductor_mm=sum(c["conductor_mm"] for c in results),
        upstream=upstream,
        levels=levels,
        limitations=ISSUES
        + [
            "Thermal sensitivity perturbs series and bias resistor TCR by 100 K only, with the nominal 20 C wire DCR retained.",
            "Checks net/route inventory, terminals, nominal header pad and post coordinates. No independent copper, CAM or design search here.",
        ],
    )


def part_faults(book, libs):
    failures = {}
    for path, value in (
        ("contact.mpn", "M20-11800X2"),
        ("contact.finish", "tin"),
        ("contact.gauge_awg", [26, 30]),
        ("contact.allowed_awg", [26]),
        ("contact.insulation_od_um", [900, 1400]),
        ("wire.gauge_awg", 36),
        ("wire.insulation_od_um", [1370, 1601]),
        ("wire.current_rating_a", 3),
        ("wire.dcr_nom_ohm_per_kft", 2.5),
        ("housing.initial_contact_max_mohm", 2),
        ("housing.post_length_um", [6000, 6300]),
        ("housing.polarized", True),
        ("housing.pin1_mark", "unknown"),
        ("policy.transfer_power", True),
        ("policy.mating_qualified", True),
        ("policy.physical_tested", True),
        ("policy.contact_resistance_max_mohm", 20),
        ("policy.harness_current_limit_a", 4.7),
        (f"logic.{MCU}.spi_dividers", [1, 64]),
        (f"logic.{MCU}.hsi_fraction", [-0.001, 0.001]),
        (f"logic.{TRX}.input_leak_ua", 0),
        (f"logic.{ADC}.spi_mode", 0),
    ):
        bad = deepcopy(book)
        node = bad["interfaces"]
        *parents, key = path.split(".")
        for p in parents:
            node = node[p]
        node[key] = value
        failures[path] = reject(lambda: catalogue(bad, libs), path)
    for m in book["interfaces"]["headers"]:
        for field, value in (
            ("pins", 1),
            ("pitch_um", 1270),
            ("housing", "M20-1060000"),
        ):
            bad = deepcopy(book)
            bad["interfaces"]["headers"][m][field] = value
            failures[m + "." + field] = reject(lambda: catalogue(bad, libs), field)
    for m in AFFINE:
        for k in ("vih", "vil", "voh", "vol", "input_ceiling", "input_floor"):
            bad = deepcopy(book)
            bad["interfaces"]["logic"][m][k] = [1, 12]
            failures[m + "." + k] = reject(lambda: catalogue(bad, libs), k)
    bad = deepcopy(book)
    bad["evidence"]["housing"]["sha256"] = "f" * 64
    failures["digest"] = reject(lambda: catalogue(bad, libs), "digest")
    return failures


def system_faults(q, d, libs, cfg, mat):
    failures = {}

    def check(label, change):
        source, out, material = deepcopy((q, d, mat))
        change(source, out, material)
        failures[label] = reject(
            lambda: compare(source, out, libs, cfg, material), label
        )

    def reply(label, change):
        check(label, lambda s, o, m: change(o))

    def change_input(label, change):
        def mutate(s, o, m):
            change(s)
            if m:
                change(m)

        check(label, mutate)

    def change_board(label, change):
        check(label, lambda s, o, m: change(m if m else s))

    for key in ("qualified", "production", "measured"):
        reply(key, lambda o: o.update({key: True}))
    reply("fictitious_pass", lambda o: o.update(ok=not o["ok"]))
    reply("erase_status", lambda o: o.update(status="certified"))
    if d["holds"]:
        reply("omit_hold", lambda o: o["holds"].pop())
    reply("wrong_wire", lambda o: o["wire"].update(mpn="3051"))
    reply("wrong_terminal", lambda o: o["terminal"].update(mpn="unqualified"))
    reply("loose_pin", lambda o: o["cables"][0]["housings"][0].update(used=[]))
    reply(
        "triangle",
        lambda o: o["cables"][0]["housings"][0].update(triangle_to_board_pin=2),
    )
    reply("short_crimp_count", lambda o: o["cables"][0].update(terminals=1))
    reply(
        "duplicate_wire",
        lambda o: o["cables"][0]["wires"].append(o["cables"][0]["wires"][0]),
    )
    reply(
        "ground_missing",
        lambda o: o["cables"][0]["wires"].remove(
            keymap(o["cables"][0]["wires"], "signal")["GND"]
        ),
    )
    reply("route_digest", lambda o: o["boards"][0].update(cold_routes_sha256="0" * 64))
    reply(
        "nominal_only",
        lambda o: o["boards"][0]["logic_bound"].update(conditional_v=[3.3, 3.3]),
    )
    reply("allow_transfer", lambda o: o["cables"][0].update(transfer_power=True))
    change_input(
        "supply_reversed", lambda s: s["boards"][0]["supply"]["pins"].reverse()
    )
    change_input(
        "overvoltage", lambda s: s["boards"][0]["supply"].update(source_v=[5, 5.6])
    )
    change_input(
        "interval_omitted", lambda s: s["boards"][0]["logic"].update(range_v=[3.3, 3.3])
    )
    change_input("protocol", lambda s: s["links"][0].update(protocol="i2c"))
    if mat and d["generation"]:
        reply(
            "wrong_generation",
            lambda o: next(iter(o["generation"].values())).update(
                request_sha256="0" * 64
            ),
        )
    for index, c in enumerate(d["cables"]):
        name = c["id"]

        def select(o):
            return o["cables"][index]

        def sig(o):
            return next(w for w in select(o)["wires"] if w["signal"] != "GND")

        def ground(o):
            return keymap(select(o)["wires"], "signal")["GND"]

        def reverse(o):
            w, g = sig(o), ground(o)
            w["b"], g["b"] = g["b"], w["b"]

        reply(name + ".swap_ground", reverse)
        reply(name + ".dc", lambda o: sig(o)["dc"].update(high_margin_v=999))
        reply(
            name + ".orientation",
            lambda o: sig(o)["b"].update(
                rotation=(sig(o)["b"]["rotation"] + 180) % 360
            ),
        )
        reply(name + ".cavity", lambda o: sig(o)["b"].update(contact=0))
        reply(
            name + ".position",
            lambda o: (
                sig(o)["a"]["pad_um"].reverse()
                if sig(o)["a"]["pad_um"][0] != sig(o)["a"]["pad_um"][1]
                else sig(o)["a"].update(pad_um=[])
            ),
        )
        reply(name + ".wrong_direction", lambda o: sig(o)["a"].update(role="source"))
        reply(name + ".active", lambda o: sig(o)["b"].update(active=[]))
        reply(name + ".load", lambda o: sig(o)["dc"].update(load_ma=100))
        reply(name + ".voltage", lambda o: sig(o)["dc"].update(input_domain_margin_v=1))
        reply(
            name + ".length", lambda o: select(o).update(length_mm=c["length_mm"] + 1)
        )
        change_input(
            name + ".wrong_fixed",
            lambda s: keymap(s["links"])[name].update(
                fixed=[[sig(d)["a"]["pin"], ground(d)["b"]["pin"]]]
            ),
        )
        item = next(t for t in (sig(d)["a"], sig(d)["b"]) if t["active_mpn"] == MCU)

        def design(s):
            return keymap(s["boards"])[item["board"]]["design"]

        def board(s):
            return design(s)["solution"]["board"]

        def header(s):
            return keymap(board(s)["parts"])[item["jack"]]

        change_board(
            name + ".pin_order", lambda s: header(s)["package"]["sites"].reverse()
        )
        change_board(
            name + ".pin_bind",
            lambda s: header(s)["bind"].update(
                {str(item["contact"]): board(s)["ground"]}
            ),
        )
        change_board(
            name + ".wrong_bom",
            lambda s: design(s)["schematic"]["bom"].update({item["jack"]: "missing"}),
        )
        change_board(
            name + ".mux", lambda s: design(s)["mux"][item["net"]].update(af=17)
        )
        if c["protocol"] == "spi":
            reply(name + ".divider", lambda o: select(o)["clock"].update(prescaler=16))
            reply(
                name + ".slot", lambda o: select(o)["clock"].update(slot_remaining_us=0)
            )
            reply(
                name + ".series",
                lambda o: next(
                    t for t in [sig(o)["a"], sig(o)["b"]] if t["active_mpn"] == ADC
                ).update(passives=[]),
            )
        else:
            reply(
                name + ".baud",
                lambda o: select(o)["clock"].update(baud_error_verified=True),
            )
    return failures


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--book", type=Path, default=Path("library/harness/parts.json"))
    ap.add_argument("--library", type=Path, default=Path("library"))
    ap.add_argument("--vendor", type=Path)
    ap.add_argument("--input", type=Path)
    ap.add_argument("--response", type=Path)
    ap.add_argument("--materialized", type=Path)
    ap.add_argument("--faults", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if bool(args.input) != bool(args.response) or args.materialized and not args.input:
        ap.error(
            "Supply --input and --response together, optionally with --materialized."
        )
    book = verified(args.book)
    names = set(HEADERS.values()) | {"precision", "thermal_parts"}
    libs = {n: verified(args.library / n / "parts.json") for n in sorted(names)}
    libs["hdi"] = verified(args.library / "hdi" / "parts23.json")
    out = dict(
        review="MATCH",
        scope="parts",
        qualified=False,
        measured=False,
        book_sha256=digest(args.book),
        pairing=catalogue(book, libs, args.vendor),
        i2c_reference=independent_i2c(),
    )
    summary = dict(review="MATCH", qualified=False, pairs=len(HEADERS))
    if args.faults:
        out["part_faults"] = part_faults(book, libs)
        summary.update(part_faults=len(out["part_faults"]))
    if args.input:
        q, d = read(args.input), read(args.response)
        mat = read(args.materialized) if args.materialized else None
        cfg = book["interfaces"]
        out.update(
            scope="wiring",
            input_sha256=digest(args.input),
            response_sha256=digest(args.response),
        )
        if mat:
            out.update(materialized_sha256=digest(args.materialized))
        out["system"] = s = compare(q, d, libs, cfg, mat)
        summary.update(
            {
                k: s[k]
                for k in (
                    "system_status",
                    "housings",
                    "conductors",
                    "terminals",
                    "conductor_mm",
                )
            }
        )
        summary.update(
            upstream=len(s["upstream"]),
            logic_holds=sum(len(x["issues"]) for x in s["levels"]),
        )
        if args.faults:
            out["system_faults"] = system_faults(q, d, libs, cfg, mat)
            summary.update(system_faults=len(out["system_faults"]))
    if args.out:
        dt.save(args.out, out)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, OSError, AuditError) as exc:
        print(
            json.dumps(
                {
                    "review": "FAIL",
                    "code": getattr(exc, "code", type(exc).__name__),
                    "at": str(exc),
                },
                ensure_ascii=False,
            )
        )
        raise SystemExit(1)
