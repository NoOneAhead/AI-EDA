"""Offline physical pin, power and assembly checks. Does not use a solver or device."""

import argparse
import csv
import json
import math
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from delivery_042 import (
    verified,
    read,
    save,
    digest,
    require,
    match,
    AuditError,
    unique,
    absolute,
)

FPGA = "LCMXO2-1200HC-4TG100C"
MPNS = {
    "bias": "TNPW04024K70BEED",
    "enable": "TNPW04021K00BEED",
    "near": "C1005X7R1H104K050BB",
    "bulk": "CGA4J1X5R1C106K125AC",
}
# Lattice LCMXO2_1200HC_XXTG100 BSDL 1.03 constant tqfp100 in physical pin order.
BOUNDARY = """
PL2C PL2D PL3A PL3B VCCIO3 GND PL3C PL3D PL4A PL4B VCCIO3 PL5A PL5B PL5C PL5D PL8A PL8B PL8C PL8D PL9A PL9B GND VCCIO3 PL10C PL10D
VCCIO2 PB4C PB4D PB6A PB6B PB6C PB6D GND PB9A PB9B PB11C PB11D PB11A PB11B PB15A PB15B PB18A PB18B GND PB18C VCCIO2 PB18D PB20C PB20D VCC
PR10D PR10C PR9D PR9C VCCIO1 GND PR9B PR9A PR8D PR8C PR8A PR5D PR5C PR5B PR5A PR4D PR4C PR4B PR4A PR3B PR3A GND VCCIO1 PR2B PR2A
PT17D PT17C PT16C GND VCCIO0 PT15D PT15C PT15B PT15A PT12D PT12C PT12B PT12A NC TMS TCK GND VCCIO0 TDI TDO PT10B PT10A PT9B PT9A VCC
""".split()
JTAG = {90: "TMS", 91: "TCK", 94: "TDI", 95: "TDO"}
PORT_ALIAS = {90: "PT11D", 91: "PT11C", 94: "PT10D", 95: "PT10C"}
CONFIG = {
    27: "CSSPIN",
    48: "SN",
    76: "DONE",
    77: "INITN",
    81: "PROGRAMN",
    82: "JTAGENB",
}
ALTERNATE = {
    **JTAG,
    **CONFIG,
    1: "L_GPLLT_IN",
    2: "L_GPLLC_IN",
    31: "MCLK/CCLK",
    32: "SO/SPISO",
    49: "SI/SISPI",
    85: "SDA/PCLKC0_0",
    86: "SCL/PCLKT0_0",
}
for n, suffix, step in [
    (3, "3_2", 1),
    (12, "3_1", 1),
    (20, "3_0", 1),
    (34, "2_0", 1),
    (38, "2_1", 1),
    (63, "1_0", -1),
    (88, "0_1", -1),
]:
    ALTERNATE[n] = "PCLKT" + suffix
    ALTERNATE[n + step] = "PCLKC" + suffix
SOURCES = {
    "data": (
        38834,
        "ds.pdf",
        "091eacf681cd78a6cdd667909e82a91a89065866208906865bc9b70607eff9df",
    ),
    "pinout": (
        39442,
        "pins.csv",
        "51bae3e9db407a10845d068c0d067e33435669ce19578334221ae30b1c0d4e53",
    ),
    "boundary": (
        39412,
        "pins.bsd",
        "e3e9ffa43e7e735546725ea81d53dc14a58f9929d6ecfec943b997112ff136d2",
    ),
    "outline": (
        213,
        "pkg.pdf",
        "9e8224ab72a438ee9916eb582c05bb8f9354ca8021760805eb9b885caf908f0c",
    ),
    "checklist": (
        39095,
        "check.pdf",
        "689fee7b9ffb95e8e4bc13a41631e2f0f226e5548b1e36c812279f82db199143",
    ),
    "configuration": (
        39085,
        "config.pdf",
        "036b1c71689a8c3b978d6cbb1d8da60623f108bc2dde6eb55af0a3760532fd7a",
    ),
}


def fields(row, where, **values):
    for key, value in values.items():
        require(key in row, "MISSING", where + "." + key)
        match(row[key], value, "VALUE", where + "." + key)


def bsdl(path):
    body = re.search(
        r"constant\s+tqfp100\s*:\s*PIN_MAP_STRING\s*:=([^;]+);",
        Path(path).read_text(),
        re.I | re.S,
    )[1]
    data = "".join(re.findall(r'"([^"]*)"', body))
    mapping = {}
    for m in re.finditer(r"([A-Z0-9_]+)\s*:\s*(\([\s,\d]+\)|\d+)", data):
        label, members = m.groups()
        for slot in re.findall(r"\d+", members):
            if slot in mapping:
                raise ValueError("duplicate package pin")
            mapping[slot] = label
    return mapping


def provenance(book, source):
    for tag, (number, name, sha) in SOURCES.items():
        fields(
            book["evidence"][tag],
            tag,
            url=f"https://www.latticesemi.com/view_document?document_id={number}",
            file=name,
            sha256=sha,
        )
        if source:
            match(digest(source / name), sha, "VENDOR_DIGEST", name)
    if not source:
        return dict(raw="UNKNOWN", reference="Embedded BSDL order and CSV functions")
    oracle = bsdl(source / "pins.bsd")
    match(oracle, {str(i): m for i, m in enumerate(BOUNDARY, 1)}, "BSDL", "pin order")
    csv_file = (source / "pins.csv").read_text(encoding="utf8").splitlines()
    start = next(i for i, v in enumerate(csv_file) if v.startswith("PAD,"))
    rows = unique(
        (v["TQFP100"], v)
        for v in csv.DictReader(csv_file[start:])
        if v["TQFP100"] and v["TQFP100"] != "-"
    )
    match(set(rows), set(oracle), "CSV", "pin numbers")
    for k, r in rows.items():
        pin = book["interfaces"]["fpga"]["pins"][k]
        match(
            r["Dual Function"] if int(k) in JTAG else r["Pin/Ball Function"],
            oracle[k],
            "BSDL_CSV",
            k,
        )
        fields(
            pin,
            k,
            name=r["Pin/Ball Function"],
            bank=None if r["Bank"] == "-" else int(r["Bank"]),
            dual=None if r["Dual Function"] == "-" else r["Dual Function"],
        )
    return dict(
        raw="PASS",
        documents=len(SOURCES),
        csv=len(rows),
        boundary=len(oracle),
        jtag_aliases=PORT_ALIAS,
    )


def pad(i):
    # Independent four-edge construction from the chosen span and pitch.
    side, k = divmod(i - 1, 25)
    u = (k - 12) * 500
    return [
        [-7800, -u, 1500, 300],
        [u, -7800, 300, 1500],
        [7800, u, 1500, 300],
        [-u, 7800, 300, 1500],
    ][side]


def model(book, raw=None):
    sources = provenance(book, raw)
    fields(book, "book", schema="FpgaParts/1", units="um", axes="top_view_x_right_y_up")
    api = book["interfaces"]["fpga"]
    fields(
        api,
        "fpga",
        mpn=FPGA,
        package="TQFP100",
        nc=[89],
        jtag={s: i for i, s in JTAG.items()},
    )
    part = book["parts"][FPGA]
    fields(
        part,
        FPGA,
        maker="Lattice Semiconductor",
        package="TQFP100",
        origin="center",
        source=book["evidence"]["data"]["url"],
        source_sha256=SOURCES["data"][2],
        pins=list(map(str, range(1, 101))),
        height_um=1600,
        body_um=[16000, 16000],
        npth_um=[],
        mask_clearance_um=40,
        mask_clearance_max_um=40,
    )
    fields(
        part["parameters"],
        "package",
        pin_count=100,
        span_um=16000,
        mold_body_um=14000,
        pitch_um=500,
        lead_width_um=[170, 220, 270],
        lead_length_um=[450, 600, 750],
        speed_grade=-4,
        lut4=1280,
        commercial=True,
        land_length_um=1500,
        land_width_um=300,
        land_span_um=15600,
    )
    limits = api["limits"]
    match(part["limits"], limits, "LIMITS", FPGA)
    fields(
        limits,
        "device",
        nominal_v=3.3,
        minimum_v=3.135,
        maximum_v=3.465,
        vcc_v=[2.375, 3.6],
        vccio_lvcmos33_v=[3.135, 3.6],
        tj_c=[0, 85],
        ramp_v_per_ms=[0.01, 100],
        vil_max_v=0.8,
        vih_min_v=2.0,
        vol_max_v=0.4,
        voh_min_below_vccio_v=0.4,
        core_blank_typ_ma=3.49,
        core_flash_typ_ma=18.8,
        core_dynamic_max_ma=None,
        core_startup_max_ma=None,
        jtag_max_hz=25000000,
        tck_high_min_ns=20,
        tck_low_min_ns=20,
        tck_setup_min_ns=10,
        tck_hold_min_ns=8,
        io_pull_up_ua=[-309, -26],
        io_pull_down_ua=[30, 305],
        capacitance_pf_25c_1mhz=[3, 5, 9],
        io_drive_ma=[4, 8, 12, 16, 24],
        lut4=1280,
    )
    match(set(api["pins"]), set(part["pins"]), "ORDINAL", "pin inventory")
    assignments = {}
    ground = []
    supply = {}
    gpio = {i: [] for i in range(4)}
    io = {i: [] for i in range(4)}
    open_only = []
    clocks = []
    expected = []
    defaults = []
    for i, name in enumerate(BOUNDARY, 1):
        n = str(i)
        name = PORT_ALIAS.get(i, name)
        bank = None
        mode = "reserved_open"
        role = "io"
        if name == "GND":
            mode, role = "ground", "ground_in"
            ground.append(i)
            assignments[n] = "GND"
        elif name.startswith("VCC"):
            mode, role = "supply", "power_in"
            if name != "VCC":
                bank = int(name[-1])
            supply.setdefault(name, []).append(i)
            assignments[n] = "V33"
        elif name == "NC":
            mode = role = "nc"
        else:
            bank = "TRBL".index(name[1])
            io[bank].append(i)
            if i in JTAG or i in CONFIG:
                mode = "jtag" if i in JTAG else "configuration"
                role = "io" if i in (27, 76, 77) else "output" if i == 95 else "input"
                assignments[n] = ALTERNATE[i]
                defaults.append(
                    dict(
                        pin=i,
                        signal=ALTERNATE[i],
                        rail="GND" if i == 91 else "V33",
                        ohm=1000 if i == 82 else 4700,
                    )
                )
            elif ALTERNATE.get(i, "").startswith("PCLKT"):
                mode, role = "clock", "input"
                clocks.append(i)
            elif i not in ALTERNATE:
                mode = "gpio"
                gpio[bank].append(i)
            else:
                open_only.append(i)
        fields(
            api["pins"][n],
            n,
            name=name,
            bank=bank,
            dual=ALTERNATE.get(i),
            mode=mode,
            role=role,
        )
        expected.append((name, role, pad(i)))
    match(
        list(zip(part["functions"], part["roles"], part["pads_um"], strict=True)),
        expected,
        "ORDINAL",
        "Record",
    )
    fields(
        api,
        "interfaces",
        required=assignments,
        ground=ground,
        supplies=supply,
        reserved_open=open_only,
        clock=clocks,
        defaults=defaults,
    )
    match(set(api["banks"]), set("0123"), "BANKS", "inventory")
    for bank in range(4):
        group = f"VCCIO{bank}"
        fields(
            api["banks"][str(bank)],
            group,
            vccio=group,
            supply_pins=supply[group],
            io_pins=io[bank],
            gpio_pool=gpio[bank],
            voltage_v=3.3,
        )
    caps = unique((v["domain"], v) for v in api["decoupling"])
    match(set(caps), set(supply), "DECOUPLING", "domains")
    for group, terms in supply.items():
        fields(
            caps[group],
            group,
            pins=terms,
            rail="V33",
            return_net="GND",
            near_pin_nf=100,
            bulk_uf=10,
            bulk_count=2 if group == "VCC" else 1,
            high_load_bulk_count=2,
        )
    # Geometric proposal. Component tolerances and solder process remain unknown.
    geometry = dict(
        pad_gap_um=500 - 300,
        nominal_mask_bridge_um=500 - 300 - 2 * 40,
        toe_um=7800 + 750 - 8000,
        heel_min_um=8000 - 750 - (7800 - 750),
        side_margin_min_um=(300 - 270) // 2,
        land_approval="UNKNOWN",
    )
    return dict(
        source_files=sources,
        package_pins=len(BOUNDARY),
        vcc=supply,
        gnd=ground,
        forced_nc=[89],
        physical_io=[len(g) for g in io.values()],
        allocatable=[len(g) for g in gpio.values()],
        pclkt=clocks,
        default_pulls=len(defaults),
        geometry=geometry,
        limits=limits,
    )


def component_books(book):
    cards = {FPGA: book["parts"][FPGA]}
    for slug, names in [
        ("ddr", list(MPNS.values())),
        (
            "bga",
            [
                "TSM-102-01-L-SV",
                "TSM-103-01-L-SV",
                "TSM-105-01-L-SV",
                "TSM-109-01-L-SV",
            ],
        ),
        ("analog", ["TSM-106-01-L-SV"]),
        ("can485", ["TSM-104-01-L-SV"]),
    ]:
        parent = verified(Path("library") / slug / "parts.json")
        cards.update({mpn: parent["parts"][mpn] for mpn in names})
    for role, value in [("bias", 4700), ("enable", 1000)]:
        card = cards[MPNS[role]]
        fields(
            card["parameters"], role, r_ohm=value, tolerance_pct=0.1, tcr_ppm_per_k=25
        )
        fields(card["limits"], role, rated_w_70c=0.13, rated_v=75)
    for role, v, cap in [("near", 50, 1e-7), ("bulk", 16, 1e-5)]:
        card = cards[MPNS[role]]
        fields(card["parameters"], role, c_f=cap, tolerance_pct=10)
        fields(card["limits"], role, rated_v=v, effective_f=None)
    return cards


def conditions(query, api, cards):
    fields(query, "request", op="fpga_carrier", supply_v=3.3)
    lim = api["limits"]
    tol = query["input_tolerance"]
    require(math.isfinite(tol) and 0 <= tol <= 0.05, "SUPPLY", "input tolerance")
    v0 = 3.3 * (1 - tol)
    v1 = 3.3 * (1 + tol)
    require(
        v0 + 1e-12 >= lim["minimum_v"] and v1 <= lim["maximum_v"] + 1e-12,
        "SUPPLY",
        "source only",
    )
    require(
        0 < query["clock_hz"] and math.isfinite(query["clock_hz"]),
        "FREQUENCY",
        "reference",
    )
    rate = query["jtag_hz"]
    require(0 < rate <= lim["jtag_max_hz"], "TCK", "clock rate")
    half = 5e8 / rate

    def corners(key):
        par = cards[MPNS[key]]["parameters"]
        dt = max(abs(t - 25) for t in lim["tj_c"])
        a, b = par["tolerance_pct"] / 100, par["tcr_ppm_per_k"] * 1e-6 * dt
        return [par["r_ohm"] * (1 + sign * a) * (1 + sign * b) for sign in (-1, 1)]

    low, high = corners("bias")
    en_low, en_high = corners("enable")
    low_leakage = 10.0
    residual = lim["vil_max_v"] * 1e6 / high
    leakage_drop = high * low_leakage * 1e-6
    wrong_pullup = abs(lim["io_pull_up_ua"][0]) * 1e-6 * high
    en_high_estimate = (
        lim["minimum_v"] - en_high * (lim["io_pull_down_ua"][1] + low_leakage) * 1e-6
    )
    # Explicit upper stress on ten external resistors, including external drive contention.
    totals = sum(
        lim["maximum_v"] ** 2 / (en_low if p["signal"] == "JTAGENB" else low)
        for p in api["defaults"]
    )
    return dict(
        rail_v=[v0, v1],
        drop_and_noise_headroom_mv=(v0 - lim["minimum_v"]) * 1e3,
        upper_headroom_mv=(lim["maximum_v"] - v1) * 1e3,
        jtag=dict(
            equal_duty_high_low_ns=half,
            min_high_low_ns=20,
            conditional_margin_ns=half - 20,
            actual_setup_hold="UNKNOWN",
        ),
        tck=dict(
            internal_pull="none per TN-02155 section TCK",
            resistance_ohm=[low, high],
            low_level_proxy_v=leakage_drop,
            assumed_leakage_ua=low_leakage,
            aggregate_positive_limit_ua=residual,
            additional_margin_ua=residual - low_leakage,
            hypothetical_pullup_only_v=wrong_pullup,
            hypothetical_meets_vil=wrong_pullup <= lim["vil_max_v"],
            scope="10 uA is a conditional low-voltage digital input proxy. Host and transient contributors unbounded. 309 uA comparison is counterfactual.",
        ),
        jtagenb=dict(
            resistance_ohm=[en_low, en_high],
            conditional_high_v=en_high_estimate,
            conditional_margin_v=en_high_estimate - lim["vih_min_v"],
            scope="305 uA generic pull-down plus 10 uA assumed leakage. Mode and transient qualification omitted.",
        ),
        resistor_stress_w=totals,
        worst_individual_w=lim["maximum_v"] ** 2 / en_low,
        actual_dynamic_demand="UNKNOWN",
        startup_peak_ma=None,
        assumptions=[
            "Nominal 3.3 V, separate regulator and PCB tolerance budgets.",
            "Resistor interval 0..85 C assumed for screening. No hot rating inference from 70 C data.",
            "Host timing, frequency accuracy, tri-state leakage, shutdown, configuration and power sequencing require separate review.",
        ],
    )


def proposed(query, d, api):
    expected = {"U1": FPGA}
    links = {}

    def connect(ref, mpn, nets):
        require(ref not in expected, "DUPLICATE", ref)
        expected[ref] = mpn
        for pin, net in enumerate(nets, 1):
            links[f"{ref}.{pin}"] = net

    def header(ref, nets):
        connect(ref, f"TSM-1{len(nets):02d}-01-L-SV", nets)

    header("JPWR", ["V33", "GND"])
    header("JTAG", ["V33", "TMS", "TCK", "TDI", "TDO", "GND"])
    header("JCLK", ["CLK", "GND"])
    optional = {}
    header_id = 1
    names = unique((r["name"], r) for r in query["ports"])
    for req, alloc in zip(names.values(), d["allocation"], strict=True):
        bank = str(alloc["bank"])
        require(bank in api["banks"], "BANK", bank)
        # Rust Option<String> uses null for an unconstrained bank.
        # All selected banks and pins still need an explicit pool match.
        if req.get("bank") is not None:
            match(bank, req["bank"], "PORT_BANK", req["name"])
        if "name" in alloc:
            match(alloc["name"], req["name"], "PORT_NAME", req["name"])
        require(
            req["bits"] > 0 and req["bits"] == len(alloc["pins"]), "BITS", req["name"]
        )
        wires = []
        for k, s in enumerate(alloc["pins"]):
            n = int(s)
            require(
                n in api["banks"][bank]["gpio_pool"] and n not in optional,
                "ALLOCATION",
                s,
            )
            net = f"IO_{req['name']}_{k}"
            optional[n] = net
            wires.append(net)
        points = [pad(int(k)) for k in alloc["pins"]]
        match(
            alloc["span_um"],
            sum(max(p[j] for p in points) - min(p[j] for p in points) for j in (0, 1)),
            "PORT_SPAN",
            req["name"],
        )
        while wires:
            count = next(x for x in (8, 5, 4, 3, 2, 1) if len(wires) >= x)
            header(f"J{header_id}", [*wires[:count], "GND"])
            wires = wires[count:]
            header_id += 1
    clock = [k for k in api["clock"] if f"U1.{k}" in d["nets"].get("CLK", [])]
    require(len(clock) == 1, "CLOCK", "one non-configuration single-ended PCLKT")
    match(clock[0], d["clock_pin"], "CLOCK", "reported")
    if query.get("clock_pin") is not None:
        match(clock[0], query["clock_pin"], "LOCKED_CLOCK", "CLK")
    optional[clock[0]] = "CLK"
    for s in api["pins"]:
        links["U1." + s] = api["required"].get(s, optional.get(int(s)))
    for pull in api["defaults"]:
        connect(
            "R" + str(pull["pin"]),
            MPNS["enable" if pull["ohm"] == 1000 else "bias"],
            [pull["signal"], pull["rail"]],
        )
    bulk = 0
    for group in api["decoupling"]:
        for pin in group["pins"]:
            connect("C" + str(pin), MPNS["near"], [group["rail"], group["return_net"]])
        for _ in range(
            group["high_load_bulk_count" if query["high_load"] else "bulk_count"]
        ):
            bulk += 1
            connect(
                "CB" + str(bulk), MPNS["bulk"], [group["rail"], group["return_net"]]
            )
    return expected, links, clock[0], bulk


def assembly(query, d, book, cards):
    from delivery_042 import partition, hdi_card, normal_land

    api = book["interfaces"]["fpga"]
    budget = conditions(query, api, cards)
    expected, links, clock, bulk = proposed(query, d, api)
    require(
        not d.get("measured") and not d.get("qualified") and not d.get("production"),
        "CLAIM",
        "fpga",
    )
    match(d["bom"], expected, "BOM", "functions and component quantities")
    match(partition(d["nets"], d["nc"]), links, "TERMINALS", "schematic")
    result = dict(
        terminal_check="PASS",
        parts=len(expected),
        nets=len(d["nets"]),
        terminals=len(links),
        nc=sum(net is None for net in links.values()),
        clock_pin=clock,
        bulk=bulk,
        budget=budget,
        upstream_status=d.get("status"),
        upstream_ok=d.get("ok"),
        pcb="UNKNOWN",
    )
    if "board" not in d:
        result["schematic"] = links
        return result
    b = d["board"]
    traces = unique((r["net"], r) for r in d["routes"])
    require(set(traces) <= set(d["nets"]), "ROUTE_SET", "unassigned route")
    absent = sorted(set(d["nets"]) - set(traces))
    match(absent, sorted(d["open"]), "OPEN", "route inventory")
    match(len(traces), d["connected"], "CONNECTED", "route inventory")
    match(not absent, d["ok"], "CLAIM", "unrouted")
    result["missing_routes"] = absent
    match(
        (b["size"], len(b["copper"])),
        (query["size_um"], query["layers"]),
        "BOARD",
        "request",
    )
    require(
        b["ground"] == "GND" and "GND" in b["planes"].values(), "GROUND", "ground plane"
    )
    parts = unique((r["id"], r) for r in b["parts"])
    match({r: p["mpn"] for r, p in parts.items()}, expected, "PCB_BOM", "board")
    inventory = {}
    assigned = {}
    locations = {}
    for ref, p in parts.items():
        mpn = p["mpn"]
        card = cards[mpn]
        pkg = p["package"]
        spec = hdi_card(card, pkg, ref, False)
        sites = unique((s, (fn, r, xy, key)) for s, fn, r, xy, key in pkg["sites"])
        match(set(sites), set(spec), "SITES", ref)
        match(pkg["height"], card["height_um"], "HEIGHT", ref)
        match(
            set(p["bind"]),
            {k for k in sites if links[ref + "." + k] is not None},
            "BIND_SET",
            ref,
        )
        inventory[ref] = {"mpn": mpn, "source": card["source"], "pins": {}}
        for s, (fn, role, xy, key) in sites.items():
            label, name, base, orig, want = spec[s]
            land = normal_land(pkg["lands"][key])
            pin = f"{ref}.{s}"
            match((fn, xy, land), (name, orig, normal_land(want)), "PAD", pin)
            net = links[pin]
            match(p["bind"].get(s), net, "BIND", pin)
            if ref == "U1":
                required_role = (
                    ("nc" if base == "nc" else "unused")
                    if net is None
                    else {
                        "io": "signal",
                        "power_in": "power",
                        "ground_in": "ground",
                    }.get(base, base)
                )
                match(role, required_role, "PIN_ROLE", pin)
                assigned[s] = dict(
                    name=fn, bank=api["pins"][s]["bank"], role=role, net=net
                )
            else:
                wanted = {
                    "JPWR": ["source", "source"],
                    "JCLK": ["output", "passive"],
                    "JTAG": [
                        "passive",
                        "output",
                        "output",
                        "output",
                        "input",
                        "passive",
                    ],
                }
                match(
                    role,
                    wanted[ref][int(s) - 1] if ref in wanted else "passive",
                    "PIN_ROLE",
                    pin,
                )
            if "at" in p:
                place = dict(
                    face="B" if p.get("bottom") else "T",
                    angle=p.get("rot", 0),
                    at_um=p["at"],
                )
                locations[pin] = absolute(place, xy, land["size"])[0]
            inventory[ref]["pins"][s] = dict(
                net=net, function=fn, role=role, local_um=xy, at_um=locations.get(pin)
            )
    nearest = {}
    if locations:
        for group in api["decoupling"]:
            for n in group["pins"]:
                nearest[str(n)] = math.dist(locations[f"U1.{n}"], locations[f"C{n}.1"])
                require(nearest[str(n)] <= 4500, "BYPASS_DISTANCE", n)
        for pull in api["defaults"]:
            index = pull["pin"]
            require(
                math.dist(locations[f"U1.{index}"], locations[f"R{index}.1"]) <= 10000,
                "BIAS_DISTANCE",
                index,
            )
    result.update(
        per_pin_cap_center_distance_um=nearest,
        material_inventory=inventory,
        device_pin_trace=assigned,
        pcb="PASS",
    )
    return result


def reject(check, tag):
    try:
        check()
    except AuditError as error:
        return error.code
    raise AssertionError("accepted mutation " + tag)


def card_mutations(book):
    mapping = {}
    for i in range(1, 101):
        copy = deepcopy(book)
        copy["parts"][FPGA]["pads_um"][i - 1][0] += 1
        tag = f"pad_{i}"
        mapping[tag] = reject(lambda: model(copy), tag)
        copy = deepcopy(book)
        source = copy["interfaces"]["fpga"]["pins"][str(i)]
        source["bank"] = 0 if source["bank"] != 0 else 1
        tag = f"bank_{i}"
        mapping[tag] = reject(lambda: model(copy), tag)
    for key in [
        "jtag",
        "clock",
        "supplies",
        "pull",
        "nc",
        "bulk",
        "unsupported_peak",
        "datasheet_footnote",
        "source",
        "reserved",
    ]:
        copy = deepcopy(book)
        fpga = copy["interfaces"]["fpga"]
        if key == "jtag":
            fpga["jtag"]["TDO"] = 94
        elif key == "clock":
            fpga["clock"].append(86)
        elif key == "supplies":
            fpga["supplies"]["VCCIO1"].pop()
        elif key == "pull":
            next(r for r in fpga["defaults"] if r["signal"] == "TCK")["rail"] = "V33"
        elif key == "nc":
            fpga["nc"] = []
        elif key == "bulk":
            fpga["decoupling"][0]["high_load_bulk_count"] = 1
        elif key in ("unsupported_peak", "datasheet_footnote"):
            for row in (fpga["limits"], copy["parts"][FPGA]["limits"]):
                if key == "unsupported_peak":
                    row["core_startup_max_ma"] = 3.49
                else:
                    row["vil_max_v"] = 0.85
        elif key == "source":
            copy["evidence"]["boundary"]["sha256"] = "f" * 64
        elif key == "reserved":
            fpga["reserved_open"].pop()
        mapping[key] = reject(lambda: model(copy), key)
    return Counter(mapping.values())


def assembly_faults(query, data, book, cards):
    q = {}
    for name in (
        "jtag_swap",
        "clock_alias",
        "bias_rail",
        "small_bulk",
        "lost_nc",
        "cap_missing",
        "bank_reuse",
        "supply",
        "tck",
        "unsafe_claim",
        "gpio_swap",
    ):
        d = deepcopy(data)
        req = deepcopy(query)
        nets = d["nets"]

        def swap(a, b):
            for members in nets.values():
                members[:] = [a if p == b else b if p == a else p for p in members]

        if name == "jtag_swap":
            swap("U1.94", "U1.95")
        elif name == "clock_alias":
            pin = next(x for x in nets["CLK"] if x.startswith("U1."))
            nets["CLK"].remove(pin)
            nets["CLK"].append("U1.86")
            d["nc"].remove("U1.86")
            d["nc"].append(pin)
        elif name == "bias_rail":
            nets["GND"].remove("R91.2")
            nets["V33"].append("R91.2")
        elif name == "small_bulk":
            d["bom"]["CB1"] = MPNS["near"]
        elif name == "lost_nc":
            d["nc"].remove("U1.89")
        elif name == "cap_missing":
            d["bom"].pop("C50")
        elif name == "bank_reuse":
            d["allocation"][0]["pins"][0] = 90
        elif name == "supply":
            req["input_tolerance"] = 0.06
        elif name == "tck":
            req["jtag_hz"] = 25000001
        elif name == "unsafe_claim":
            d["measured"] = True
        elif name == "gpio_swap":
            pins = [x for v in d["allocation"] for x in v["pins"]]
            if len(pins) > 1:
                swap("U1." + str(pins[0]), "U1." + str(pins[1]))
            else:
                swap("U1." + str(pins[0]), "U1.90")
        q[name] = reject(lambda: assembly(req, d, book, cards), name)
    if data.get("board"):
        for name in ("slide", "ground", "role", "wrong_part", "paste"):
            d = deepcopy(data)
            u = next(p for p in d["board"]["parts"] if p["id"] == "U1")
            if name == "slide":
                u["package"]["sites"][0][3][1] += 1
            elif name == "ground":
                u["bind"]["6"] = "V33"
            elif name == "role":
                u["package"]["sites"][4][2] = "passive"
            elif name == "wrong_part":
                u["mpn"] = "LCMXO2-1200ZE-1TG100C"
            elif name == "paste":
                u["package"]["lands"]["1"]["paste"][0] += 30
            q[name] = reject(lambda: assembly(query, d, book, cards), name)
    return q


def report(path, raw=None, request=None, assembly_path=None, cam=None, access=None):
    book = verified(path)
    stats = model(book, raw)
    result = dict(
        schema="fpga-physical-audit/1",
        book_sha256=digest(path),
        card=stats,
        mutations=card_mutations(book),
        acceptance="UNKNOWN",
        measured=False,
        qualified=False,
        production=False,
        limits=book["conditions"],
        cam="UNKNOWN",
    )
    if request:
        query = read(request)
        cards = component_books(book)
        result["request_sha256"] = digest(request)
        result["conditions"] = conditions(query, book["interfaces"]["fpga"], cards)
    if assembly_path:
        d = read(assembly_path)
        result["assembly_sha256"] = digest(assembly_path)
        result["assembly"] = assembly(query, d, book, cards)
        result["assembly_faults"] = assembly_faults(query, d, book, cards)
        if d.get("open") or not d.get("ok"):
            result["acceptance"] = "FAIL"
            result["unrouted"] = d.get("open")
            require(not (access or cam), "OPEN", "audit needs complete base copper")
        elif "board" in d:
            from copper_graph_042 import copper_graph

            pcbs = result["assembly"]["material_inventory"]
            for p in d["board"]["parts"]:
                ref = p["id"]
                pcbs[ref]["placement"] = dict(
                    at_um=p["at"],
                    face="B" if p.get("bottom") else "T",
                    angle=p.get("rot", 0),
                )
                for s, fn, role, xy, key in p["package"]["sites"]:
                    land = p["package"]["lands"][key]
                    pin = pcbs[ref]["pins"][s]
                    pin["land"] = land
                    pin["size_um"] = absolute(pcbs[ref]["placement"], xy, land["size"])[
                        1
                    ]
            result["copper"] = copper_graph(d["board"], d["routes"], pcbs)
            state = d
            result["upstream_holds"] = d.get("holds", [])
            if access:
                from probe_revision_043 import audit

                state = read(access)
                if "candidate" in state:
                    review = state
                    require(
                        review["ok"] is True
                        and not review["holds"]
                        and all(
                            review[k] is False
                            for k in ("qualified", "production", "measured")
                        ),
                        "CLAIM",
                        "review",
                    )
                    state = review["candidate"]
                    match(review["board"], state["key"], "KEY", "review")
                    for k in ("nets", "parts", "terminals", "nc"):
                        match(review["assembly"][k], result["assembly"][k], "COUNT", k)
                    if cam:
                        match(
                            digest(cam / "manifest.json"),
                            review["artifact"]["manifest_sha256"],
                            "MANIFEST",
                            "review",
                        )
                    result["review_power_status"] = review["power"]["status"]
                result["access_sha256"] = digest(access)
                result["access"] = audit(state, pcbs, {}, before=d)
            if cam:
                from standalone_delivery_042 import readback

                out = dict(
                    parts=pcbs, counts=dict(nets=len(d["nets"])), board={}, unknown=[]
                )
                readback(out, state, cam, {})
                result.update(
                    {k: out[k] for k in ("readback", "cam", "manifest_sha256", "board")}
                )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", type=Path, default=Path("library/fpga/parts.json"))
    parser.add_argument(
        "--vendor",
        type=Path,
        help="Optional local evidence directory. No online request.",
    )
    parser.add_argument("--request", type=Path)
    parser.add_argument("--assembly", type=Path)
    parser.add_argument(
        "--access",
        type=Path,
        help="Optional power_access revision including board and routes",
    )
    parser.add_argument("--cam", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if (
        args.assembly
        and not args.request
        or (args.cam or args.access)
        and not args.assembly
    ):
        parser.error("Use --request with --assembly and --assembly with --cam")
    result = report(
        args.book, args.vendor, args.request, args.assembly, args.cam, args.access
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    save(args.out, result)
    print(
        json.dumps(
            {k: result[k] for k in ("mutations", "cam", "acceptance")}
            | dict(
                faults=result.get("assembly_faults"),
                terminals=result.get("assembly", {}).get("terminals"),
            )
        )
    )
    if result["acceptance"] == "FAIL":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
