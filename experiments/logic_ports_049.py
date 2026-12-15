"""Rebuild receiver edits and static margins from harness and physical terminal maps."""

import argparse
from collections import defaultdict
from copy import deepcopy
from itertools import product
import math
from pathlib import Path

import delivery_042 as dt
import harness_parts_044 as old
from delivery_042 import match, require, unique, AuditError, verified, read
from harness_parts_044 import keymap, near

GATE = "SN74LVC08ADR"
BYPASS = "C1005X7R1H104K050BB"
BIAS = "CRCW080547K0FKEA"
OLD = "CRCW08054K70FKEA"
SERIES = "CRCW080547R0FKEA"
MCU = "STM32F413ZHJ6"
LEGACY = "STM32F103C8T6"
ADC = "ADS124S08IPBSR"
BUS = "SN65HVD75DR"
R = {BIAS: 47000, OLD: 4700, SERIES: 47}
INPUTS = ((1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11))
# DS11581 Rev 8 pin descriptions. No assumptions for unreviewed balls.
PIN_CLASSES = {
    "K2": ("PA1", "FT"),
    "J3": ("PA4", "TTa"),
    "K3": ("PA5", "TTa"),
    "L3": ("PA6", "FT"),
    "M3": ("PA7", "FT"),
    "D12": ("PA9", "FT"),
    "D11": ("PA10", "FT"),
    "K12": ("PD15", "FTf"),
}
RELEASE = {
    "TX": True,
    "RX": True,
    "CS_N": True,
    "DRDY": True,
    "DIR": False,
    "MISO": False,
    "MOSI": False,
    "SCLK": False,
}
LVC_HASH = "7febe021eed027bf85a6d40341dc755903f59e3c6e8428f7603c308d91fd718e"


def library(root, book):
    files = {
        i: verified(root / i / "parts.json")
        for i in sorted(
            set(old.HEADERS.values())
            | {"phase_control", "ddr", "precision", "thermal_parts", "harness"}
        )
    }
    files["hdi"] = verified(root / "hdi" / "parts23.json")
    files["ports"] = verified(book)
    return files


def inspect(books, pdf=None):
    old.catalogue(books["harness"], books)
    book = books["ports"]
    cfg = book["interfaces"]
    match(
        (
            book["schema"],
            book["units"],
            set(book["parts"]),
            cfg["imports"],
            cfg["bias"],
        ),
        (
            "LogicPorts/1",
            "um",
            {BIAS},
            {"phase_control": [GATE], "ddr": [BYPASS]},
            BIAS,
        ),
        "CATALOG",
        "record links",
    )
    logic = cfg["logic"]
    chip = books["phase_control"]["parts"][GATE]
    offsets = [[-2700, 3810 - 1270 * i, 1550, 600] for i in range(7)] + [
        [2700, -3810 + 1270 * i, 1550, 600] for i in range(7)
    ]
    fn = [
        "A1",
        "B1",
        "Y1",
        "A2",
        "B2",
        "Y2",
        "GND",
        "Y3",
        "A3",
        "B3",
        "Y4",
        "A4",
        "B4",
        "VCC",
    ]
    roles = [
        "input"
        if x[0] in "AB"
        else "output"
        if x[0] == "Y"
        else "ground_in"
        if x == "GND"
        else "power_in"
        for x in fn
    ]
    match(
        (
            chip["functions"],
            chip["roles"],
            chip["parameters"],
            chip["pads_um"],
            chip["mask_clearance_um"],
        ),
        (fn, roles, dict(logic="AND", channels=4), offsets, 50),
        "GATE_MAP",
        GATE,
    )
    match(
        (logic[GATE]["source_sha256"], chip["source_sha256"]),
        (LVC_HASH, LVC_HASH),
        "SOURCE",
        GATE,
    )
    if pdf:
        match(dt.digest(pdf), LVC_HASH, "SOURCE", pdf)
    facts = dict(
        vih=[0, 2],
        vil=[0, 0.8],
        voh=[1, -0.2],
        vol=[0, 0.2],
        test_ma=0.1,
        input_leak_ua=5,
        supply_v=[2.7, 3.6],
        input_ceiling=[0, 5.5],
        input_floor=[0, 0],
        iq_max_ua=10,
        ioff_ma=None,
        delay_max_ns=4.1,
        delay_min_ns=1,
        transition_ns_per_v=8,
        ambient_c=[-40, 85],
        operating_supply_v=[1.65, 3.6],
        delay_supply_v=[3, 3.6],
        delay_cl_pf=50,
        delay_rl_ohm=500,
        delay_input_edge_max_ns=2.5,
        delay_max_prr_hz=10000000,
        cap_input_typ_pf=5,
        cap_input_max_pf=None,
    )
    for k, n in facts.items():
        match(logic[GATE][k], n, "GATE_RATING", k)
    f = logic[LEGACY]
    for k, n in dict(
        vih=[0.65, 0],
        vil=[0.35, 0],
        voh=[1, -0.4],
        vol=[0, 0.4],
        test_ma=8,
        supply_v=[2.7, 3.6],
        supply_endpoints_inclusive=False,
        ft_leak_at_5v_ua=3,
        ft_leak_other_ua=None,
    ).items():
        match(f[k], n, "LEGACY_RATING", k)
    match(
        f["operating_ft_v"],
        dict(
            floor=[0, -0.3],
            ceiling=[0, 5.5],
            pins=["PB6", "PB7", "PB8", "PB9"],
            internal_pulls_disabled=True,
        ),
        "FT",
        "PB6..9",
    )
    match(
        f["operating_standard_v"],
        dict(floor=[0, -0.3], ceiling=[1, 0.3], pins=["PA2", "PA3"]),
        "STD",
        "PA2,3",
    )
    bias = book["parts"][BIAS]
    match(
        (bias["parameters"], bias["limits"], bias["pads_um"]),
        (
            dict(r_ohm=47000, tolerance_pct=1, tcr_ppm_per_k=100),
            dict(rated_w_70c=0.125, rated_v=150),
            [[-975, 0, 950, 1450], [975, 0, 950, 1450]],
        ),
        "BIAS",
        BIAS,
    )
    c = books["ddr"]["parts"][BYPASS]
    match(
        (c["parameters"]["c_f"], c["limits"]["rated_v"], c["pads_um"]),
        (1e-7, 50, [[-400, 0, 400, 600], [400, 0, 400, 600]]),
        "CAP",
        BYPASS,
    )
    balls = books["bga"]["interfaces"]["mcu"]["balls"]
    for b, (name, _) in PIN_CLASSES.items():
        match(balls[b]["name"], name, "BALL", b)
    return {GATE: chip, BYPASS: c, BIAS: bias}


def terminals(pcbs, books):
    pads = {}
    for ref, row in pcbs.items():
        pkg = row.get("package") or books["hdi"][row["mpn"]]
        place = {
            "at_um": row["at"],
            "angle": row["rot"],
            "face": "B" if row["bottom"] else "T",
        }
        slots = set()
        for num, fn, role, xy, index in pkg["sites"]:
            require(num not in slots, "PAD_DUP", ref)
            slots.add(num)
            land = pkg["lands"][index]
            at, size = dt.absolute(place, xy, land["size"])
            pads[ref + "." + num] = dict(
                net=row["bind"].get(num),
                at=at,
                local=xy,
                fn=fn,
                role=role,
                land=land,
                size=size,
                layer=-1 if row["bottom"] else 1,
            )
        require(set(row["bind"]) <= slots, "BIND", ref)
    return pads


def new_package(ref, mpn, pads, cards):
    card = cards[mpn]
    for number, (func, role, (x, y, w, h)) in enumerate(
        zip(card["functions"], card["roles"], card["pads_um"], strict=True), 1
    ):
        pin = f"{ref}.{number}"
        p = pads[pin]
        role = role.removesuffix("_in") if p["net"] is not None else "unused"
        land = p["land"]
        match(
            (p["fn"], p["role"], p["local"], land["size"], land["rect"], land["paste"]),
            (func, role, [x, y], [w, h], True, [w, h]),
            "PAD",
            pin,
        )
        expansion = card.get("mask_clearance_um", 30)
        match(land["mask"], [w + 2 * expansion, h + 2 * expansion], "MASK", pin)


def legacy(c, books):
    a = c.get("design", c)
    s = a["schematic"]
    pcbs = keymap(a["solution"]["board"]["parts"])
    match({k: t["mpn"] for k, t in pcbs.items()}, s["bom"], "BOM", "legacy")
    match(
        (s["bom"]["U2"], s["bom"]["J4"], s["bom"]["J5"]),
        (LEGACY, "TSW-102-07-G-D", "TSW-102-07-G-D"),
        "LEGACY_ID",
        "UART",
    )
    pads = terminals(pcbs, books)
    nets = dt.partition(s["nets"], s["nc"])
    match({k: i["net"] for k, i in pads.items()}, nets, "PCB", "legacy")
    match((pcbs["U1"]["mpn"],pcbs["U1"]["bind"]),("TLV75533PDBVR",{"1":"VIN","2":"GND","3":"VIN","5":"VCC"}),"LEGACY_POWER","U1")
    uarts=keymap([x for x in a["mux"]["selected"] if x.get("header") in ("J4","J5")],"header")
    result = []
    for jack, pin, port, k, instance in [
        ("J4", 12, "PA2", "standard", 2),
        ("J4", 13, "PA3", "standard", 2),
        ("J5", 42, "PB6", "ft", 1),
        ("J5", 43, "PB7", "ft", 1),
    ]:
        match(
            [nets[jack + "." + str(x)] for x in [1, 2]],
            ["VCC", "GND"],
            "POLARITY",
            jack,
        )
        tx = pin in (12, 42)
        key = f"U2.{pin}"
        contact = jack + (".3" if tx else ".4")
        match(set(s["nets"][nets[key]]), {key, contact}, "LEGACY_PATH", contact)
        match(pads[key]["role"], "output" if tx else "input", "LEGACY_ROLE", key)
        require(port in pads[key]["fn"], "LEGACY_PAD", key)
        mux=uarts[jack]
        assignment=mux["assignments"]["TX" if tx else "RX"]
        match((mux["unit"],assignment["pad"],assignment["pin"],assignment["net"],assignment["header_pin"]),(f"USART{instance}",pin,port,nets[key],3 if tx else 4),"LEGACY_MUX",key)
        result.append(
            dict(
                port=port,
                pin=key,
                terminal=contact,
                direction="TX" if tx else "RX",
                instance=instance,
                voltage_class=k,
                net=nets[key],
            )
        )
    # Static transfer from LVC logic to local MCU and back under the candidate input envelope.
    drop=a["recommended_conditions"]["max_drop_fraction"]
    require(0<=drop<0.1,"LEGACY_DROP","U1")
    low, high = 3.3*(.985-drop),3.3*1.015
    return dict(
        reference_only=True,
        assignments=result,
        ft_bias_current_in_rail_ua=None,
        supply_assumption_v=[low, high],
        receiver_high_v=low - 0.2 - 0.65 * high,
        receiver_low_v=0.35 * low - 0.2,
        drive_high_v=low - 0.4 - 2,
        drive_low_v=0.8 - 0.4,
        drive_test_ma=8,
        conditions=[
            "One unconnected TSW double-row UART per jack. No TSM compatibility claim.",
            "USART2 and remapped USART1 need matching configuration. No load or pull-down verification.",
        ],
    )


def channel_data(d):
    expected = {}
    for c in d["cables"]:
        for w in c["wires"]:
            if w["signal"] == "GND":
                continue
            tx, rx = (
                (w["a"], w["b"]) if w["a"]["role"] == "output" else (w["b"], w["a"])
            )
            key = (c["id"], w["signal"])
            require(
                key not in expected
                and rx["role"] == "input"
                and tx["role"] == "output",
                "WIRE",
                key,
            )
            expected[key] = dict(rx=rx, tx=tx, wire=c["one_wire_nominal_ohm"])
    return expected


def topology(row, original, wires, books, cards):
    where = row["id"]
    source = original["design"]
    design = row["design"]
    match(row["source_key"], source["key"], "REVISION", where)
    card = source["schematic"]
    terms = dt.partition(card["nets"], card["nc"])
    expected = card["bom"].copy()
    power = terms[original["logic"]["pin"]]
    ground = source["solution"]["board"]["ground"]
    edited = set()
    new = set()
    groups = defaultdict(dict)
    for g in row["gates"]:
        key = (g["link"], g["signal"])
        require(key in wires, "UNBOUND", key)
        rx = wires[key]["rx"]
        match(
            (rx["board"], rx["active"], rx["active_mpn"], rx["net"], rx["pin"]),
            (where, g["active"], g["chip"], g["net"], g["pin"]),
            "TARGET",
            key,
        )
        require(
            g["net"] not in edited
            and g["external_net"] not in new
            and g["external_net"] not in card["nets"],
            "ALIAS",
            key,
        )
        edited.add(g["net"])
        new.add(g["external_net"])
        match(terms[g["pin"]], g["net"], "HEADER", key)
        terms[g["pin"]] = g["external_net"]
        require(
            g["index"] in (1, 2, 3, 4) and g["index"] not in groups[g["gate"]],
            "GATE_REUSE",
            key,
        )
        groups[g["gate"]][g["index"]] = g
        match(g["pullup"], RELEASE[g["signal"]], "IDLE", key)
        bias = g["bias"]
        rail = power if g["pullup"] else ground
        found = [b["part"] for b in rx["passives"] if b["bias"]]
        series = [b for b in rx["passives"] if not b["bias"]]
        if found and not series:
            match(found, [bias], "EXISTING_BIAS", key)
            match(expected[bias], OLD, "MOVED", key)
            pins = [bias + ".1", bias + ".2"]
            require({terms[t] for t in pins} == {g["net"], rail}, "OLD_PULL", key)
            for t in pins:
                if terms[t] == g["net"]:
                    terms[t] = g["external_net"]
        else:
            require(bias not in expected, "DUPLICATE_BIAS", key)
            expected[bias] = BIAS
            terms[bias + ".1"] = g["external_net"]
            terms[bias + ".2"] = rail
        changed = found if series else []
        match(
            changed,
            [] if g["output_bias"] is None else [g["output_bias"]],
            "POST_BIAS",
            key,
        )
        for ref in changed:
            match(expected[ref], OLD, "OLD_BIAS", ref)
            expected[ref] = BIAS
    sol = design["solution"]
    trial = row["trials"][row["selected"]]
    match(trial["key"], design["key"], "TRIAL", where)
    board = sol["board"]
    before = source["solution"]["board"]
    match(
        {k: v for k, v in board.items() if k != "parts"},
        {k: v for k, v in before.items() if k != "parts"},
        "BOARD",
        where,
    )
    oldpcb = keymap(before["parts"])
    pcb = keymap(board["parts"])
    pads = terminals(pcb, books)
    for ref, t in oldpcb.items():
        for key in t:
            if key not in {"mpn", "bind", "package"}:
                match(t[key], pcb[ref][key], "FROZEN", ref + " " + key)
        if t["mpn"] == expected[ref]:
            match(t.get("package"), pcb[ref].get("package"), "PACKAGE", ref)
    bcaps = [
        ref for ref, p in pcb.items() if p["mpn"] == BYPASS and ref not in expected
    ]
    match(len(bcaps), len(groups), "CAP_COUNT", where)
    bypass = []
    for gate, channels in sorted(groups.items()):
        require(gate not in expected, "DUPLICATE_GATE", gate)
        expected[gate] = GATE
        terms[gate + ".14"] = power
        terms[gate + ".7"] = ground
        for ix, (a, b, y) in enumerate(INPUTS, 1):
            g = channels.get(ix)
            terms[f"{gate}.{a}"] = g["external_net"] if g else ground
            terms[f"{gate}.{b}"] = power if g else ground
            terms[f"{gate}.{y}"] = g["net"] if g else None
        origin = pads[gate + ".14"]["at"]
        cap = min(bcaps, key=lambda c: math.dist(pads[c + ".1"]["at"], origin))
        bcaps.remove(cap)
        expected[cap] = BYPASS
        terms[cap + ".1"] = power
        terms[cap + ".2"] = ground
        bypass.append(sum(abs(a - b) for a, b in zip(pads[cap + ".1"]["at"], origin)))
    schematic = design["schematic"]
    match(schematic["bom"], expected, "MATERIALS", where)
    match({k: v["mpn"] for k, v in pcb.items()}, expected, "PCB_MATERIALS", where)
    match(dt.partition(schematic["nets"], schematic["nc"]), terms, "EDIT", where)
    match({k: v["net"] for k, v in pads.items()}, terms, "PIN_BIND", where)
    for ref, part in expected.items():
        if ref not in oldpcb or oldpcb[ref]["mpn"] != part:
            new_package(ref, part, pads, cards)
    trace = keymap(sol["routes"], "net")
    for n, run in keymap(source["solution"]["routes"], "net").items():
        if n not in edited | {ground, power}:
            match(trace.get(n), run, "RETAINED", n)
    if row["geometry_ok"]:
        match(set(trace), set(schematic["nets"]), "TRACE_SET", where)
        match((sol["ok"], sol["open"], trial["open"]), (True, [], []), "OPEN", where)
    return dict(
        part_count=len(expected),
        pin_count=len(terms),
        net_count=len(schematic["nets"]),
        quads=len(groups),
        edited=sorted(edited),
        added=sorted(new),
        cap_manhattan_um=bypass,
    ), pads


def copper(board, routes, pads):
    """Necessary centreline connectivity, joining intersections and same-plane through vias. No DRC claim."""
    netpads = defaultdict(list)
    n = len(board["copper"])
    stack = sum(board["dielectric"]) + sum(board["copper"])
    for key, p in pads.items():
        if p["net"]:
            netpads[p["net"]].append((*p["at"], p["layer"] if p["layer"] > 0 else n))
    totals = {}
    missing = []
    for tr in routes:
        net = tr["net"]
        parent = {}

        def root(p):
            parent.setdefault(p, p)
            while parent[p] != p:
                parent[p] = parent[parent[p]]
                p = parent[p]
            return p

        def join(a, b):
            parent[root(a)] = root(b)

        planes = {int(k) for k, v in board["planes"].items() if v == net}
        for point in netpads[net]:
            root(point)
        if tr.get("probe"):
            xy, layer = tr["probe"]
            root((*xy, layer))
        length = 0
        resistance = 0
        rho_um = 0.01724 * (1 + 0.00393 * 55)
        for i, (p, q, layer) in enumerate(tr["lines"]):
            require(1 <= layer <= n and p != q, "SEGMENT", net)
            join((*p, layer), (*q, layer))
            length += math.dist(p, q)
            width = tr.get("width_um", {}).get(
                str(i), board["rules"].get("width_um", {}).get(net, board["line"])
            )
            resistance += (
                rho_um * math.dist(p, q) / (width * board["copper"][layer - 1])
            )
        for v in tr["vias"]:
            require(
                v["first"] == 1
                and v["last"] == n
                and v["drill"] == "through"
                and not v["nfp"],
                "VIA",
                net,
            )
            match(v["tool"], v["finished"] + 2 * v["plate"], "PLATING", net)
            resistance += (
                rho_um * stack / (math.pi * v["plate"] * (v["finished"] + v["plate"]))
            )
            for layer in range(1, n + 1):
                join((*v["at"], 1), (*v["at"], layer))
                if layer in planes:
                    join((*v["at"], layer), ("plane", layer))
        if len({root(p) for p in parent}) > 1:
            for p in tuple(parent):
                if p[0] == "plane":
                    continue
                x, y, k = p
                for (a, b), (c, d), layer in tr["lines"]:
                    if (
                        k == layer
                        and min(a, c) <= x <= max(a, c)
                        and min(b, d) <= y <= max(b, d)
                        and (x - a) * (d - b) == (y - b) * (c - a)
                    ):
                        join((x, y, k), (a, b, k))
        if len({root(p) for p in parent}) != 1:
            missing.append(net)
        totals[net] = dict(
            length_um=length,
            vias=len(tr["vias"]),
            sum_series_ohm=None if planes else resistance,
        )
    return totals, missing


def budget(key, wire, g, orig, ratings, temp_k):
    rx, tx = wire["rx"], wire["tx"]
    regimes = [orig[endpoint["board"]]["logic"]["range_v"] for endpoint in (rx, tx)]
    rr, dr = regimes
    hi = max(rr + dr)
    require(min(rr + dr) >= 2.7 and hi <= 3.6, "RANGE", key)

    def ohm(mpn, sign):
        return R[mpn] * (1 + 0.01 * sign) * (1 + sign * temp_k * 1e-4)

    src = tx["passives"]
    load = rx["passives"]
    moved = next((p for p in load if p["part"] == g["bias"]), None)
    bias = moved["mpn"] if moved else BIAS
    tx_bias = sum(1e6 * hi / ohm(u["mpn"], -1) for u in src if u["bias"])
    rx_bias = 1e6 * rr[-1] / ohm(BIAS, -1) if g["output_bias"] else 0.0
    current = 1e6 * hi / ohm(bias, -1) + 5
    tx_total = current + tx_bias
    rx_total = rx_bias + ratings[rx["active_mpn"]]["input_leak_ua"] * len(rx["active"])
    r1 = wire["wire"] + sum(ohm(u["mpn"], 1) for u in src if not u["bias"])
    r2 = sum(ohm(u["mpn"], 1) for u in load if not u["bias"])
    return dict(
        bias=bias,
        rmax=ohm(bias, 1),
        rr=rr,
        dr=dr,
        front=dict(load_ua=tx_total, wire_ua=current, series_ohm=r1),
        local=dict(load_ua=rx_total, bias_ua=rx_bias, series_ohm=r2),
    )


def channel(key, wire, row, ratings, returns, g):
    tx = ratings[wire["tx"]["active_mpn"]]
    rx = ratings[wire["rx"]["active_mpn"]]
    buf = ratings[GATE]
    rr, dr = row["rr"], row["dr"]

    def level(table, key, u):
        factor, offset = table[key]
        return factor * u + offset

    def edge(load, emitter, sink, ranges, dv):
        corners = list(ranges)
        high = min(level(emitter, "voh", s) - level(sink, "vih", r) for s, r in corners)
        low = min(level(sink, "vil", r) - level(emitter, "vol", s) for s, r in corners)
        return load | dict(
            drive_margin_ua=emitter["test_ma"] * 1000 - load["load_ua"],
            high_v=high - dv,
            low_v=low - dv,
            drop_v=dv,
        )

    r1, r2 = row["front"], row["local"]
    front = edge(
        r1, tx, buf, product(dr, rr), returns + r1["series_ohm"] * r1["wire_ua"] * 1e-6
    )
    local = edge(r2, buf, rx, product(rr, rr), r2["series_ohm"] * r2["load_ua"] * 1e-6)
    front["ceiling_v"] = 5.5 - max(rr + dr)
    front["return_v"] = returns
    local["ceiling_v"] = min(level(rx, "input_ceiling", v) - v for v in rr)
    idle_margin = rr[0] - 2 if g["pullup"] else 0.8
    front["idle_v"] = idle_margin - 5e-6 * row["rmax"]
    # Solve directly from the two RC crossings, in ns. No active edge guarantee.
    tau_ns = row["rmax"] * 5e-3

    def crossing(v):
        return -tau_ns * math.log(1 - v / rr[0] if g["pullup"] else v / rr[0])

    front["idle_release_typ_ns_per_v"] = abs(crossing(2) - crossing(0.8)) / 1.2
    ok = front["idle_v"] >= 0 and all(
        m[k] >= 0
        for m in (front, local)
        for k in ["high_v", "low_v", "drive_margin_ua", "ceiling_v"]
    )
    return dict(front=front, local=local, conditional_dc=ok)


def evaluate(wires, gates, orig, ratings, temp_k):
    loads = {k: budget(k, w, gates[k], orig, ratings, temp_k) for k, w in wires.items()}
    results = {}
    for k, w in wires.items():
        returns = sum(
            loads[x]["front"]["wire_ua"] * v["wire"] * 1e-6
            for x, v in wires.items()
            if x[0] == k[0]
        )
        results[k] = channel(k, w, loads[k], ratings, returns, gates[k])
    return results, loads


def exposure(wire, g, load, data, totals, pads):
    rx, tx = wire["rx"], wire["tx"]
    front, local = data["front"], data["local"]

    def resistance(end, keys):
        bid = end["board"]
        names = {pads[bid][net]["net"] for net in keys}
        parts = [totals[bid][n]["sum_series_ohm"] for n in names]
        require(None not in parts, "PLANE", end["pin"])
        return sum(parts)

    r1 = resistance(tx, [tx["pin"], *tx["active"]]) + resistance(rx, [rx["pin"]])
    r2 = resistance(rx, [f"{g['gate']}.{INPUTS[g['index'] - 1][2]}", *rx["active"]])

    def margin(data, r):
        return min(data["high_v"], data["low_v"]) - r * data["load_ua"] * 1e-6

    adverse = front["idle_v"] * 1e6 / load["rmax"]
    # Only valid for an actively disconnected driver with known IOZ. RS485 VO=0 or VCC and /RE=VCC test.
    disabled = 1 if tx["active_mpn"] == BUS else None
    ft = None
    end = next((e for e in [tx, rx] if e["active_mpn"] == MCU), None)
    if end is not None:
        ball = end["active"][0].split(".")[1]
        if ball in PIN_CLASSES:
            port, kind = PIN_CLASSES[ball]
            ft = dict(
                ball=ball, name=port, io=kind, internal_pull_disabled_assumption=True
            )
            if port == "PA10":
                ft["weakest_pull_stress_ua"] = load["rr"][-1] * 1e6 / 14000 + 1
    rr, dr = load["rr"], load["dr"]
    # Repeat release with identified source-side bias loading the same wire.
    branches = [(load["rmax"], rr[0] if g["pullup"] else 0)]
    for passive in tx["passives"]:
        if passive["bias"]:
            branches.append(
                (
                    R[passive["mpn"]] * 1.01 * 1.0055 + front["series_ohm"],
                    dr[0] if passive["pullup"] else 0,
                )
            )
    equivalent = 1 / sum(1 / r for r, _ in branches)
    target = equivalent * sum(v / r for r, v in branches)
    require(target > 2 if g["pullup"] else target < 0.8, "DIVIDER", g["signal"])
    slew = equivalent * 5e-3 * abs(math.log((target - 0.8) / (target - 2))) / 1.2
    return dict(
        stm32_io=ft,
        front_sum_ohm=r1,
        local_sum_ohm=r2,
        front_adjusted_v=margin(front, r1),
        local_adjusted_v=margin(local, r2),
        high_z_leak_room_ua=adverse,
        disabled_test_ua=disabled,
        all_pulls_release_typ_ns_per_v=slew,
        all_pulls_release_risk=slew > 8,
        high_z_remote_driver_limit_ua=None,
        remote_rail_crossing_v=max(0, rr[-1] - dr[0]) if g["pullup"] else 0,
        active_threshold_headroom_v=min(front["high_v"], front["low_v"]),
        cable_return_excluded_from_input_floor_v=front["return_v"],
        slow_release_sensitivity=front["idle_release_typ_ns_per_v"] > 8,
        release_cap_max_pf=5 * 8 / front["idle_release_typ_ns_per_v"],
        old_local_4k7_stress_ua=(rr[-1] / (0.99 * (1 - 0.0055) * 4700) * 1e6 + 1)
        if g["output_bias"]
        else None,
    )


def check_dc(board, bykey, results, views):
    wh = board["id"]
    report = board["electrical"]
    for k in ("timing_verified", "thermal_verified", "rated_dynamic_power"):
        require(report[k] is False, "CLAIM", k)
    channels = unique(((c["link"], c["signal"]), c) for c in report["channels"])
    match(set(channels), set(bykey), "CHANNELS", wh)
    rr = views[wh]["logic"]["range_v"]
    match(report["rail_v"], rr, "VOLTAGE", wh)
    quads = len({g["gate"] for g in bykey.values()})
    match(quads, report["quads"], "CHIPS", wh)
    expected = all(results[k]["conditional_dc"] for k in bykey)
    match(report["conditional_dc"], expected, "DC_STATUS", wh)
    supply = 10 * quads
    remote = 0
    slow = []
    for key, x in channels.items():
        v = results[key]
        match(v["conditional_dc"], x["conditional_dc"], "DC_STATUS", key)
        for leg in ("front", "local"):
            for name, value in v[leg].items():
                near(x[leg][name], value, f"{key} {leg} {name}")
        supply += v["front"]["wire_ua"] + v["local"]["load_ua"]
        remote += v["front"]["load_ua"]
        if v["front"]["idle_release_typ_ns_per_v"] > 8:
            slow.append(key[1])
    match(sorted(report["pull_only_slew_risk"]), sorted(slow), "RELEASE", wh)
    near(report["receiver_static_stress_ma"], supply / 1000, wh)
    near(report["receiver_static_stress_mw"], supply * rr[1] / 1000, wh)
    near(report["remote_driver_load_sum_ma"], remote / 1000, wh)
    return dict(
        receiver_stress_ma=supply / 1000,
        remote_output_sum_ma=remote / 1000,
        pull_release_risk=slow,
    )


def review(q, d, books, cards, materialized=None):
    request = q
    if q["op"] == "system_brief":
        request, materialized = compile_brief(q, d)
    require(request.get("recover") is True, "INPUT", "recover")
    original = old.compare(
        request, d, books, books["harness"]["interfaces"], materialized
    )
    receipt = d["recovery"]
    require(
        all(
            receipt[k] is False
            for k in ("qualified", "measured", "production", "ok", "power_transfer")
        )
        and receipt["upstream_unchanged"] is True,
        "CLAIM",
        "recovery",
    )
    match(receipt["receiver_mpn"], GATE, "BUFFER", "catalog")
    logic = (
        books["ports"]["interfaces"]["logic"] | books["harness"]["interfaces"]["logic"]
    )
    match(receipt["receiver_ratings"], logic[GATE], "RATING", GATE)
    origins = keymap((materialized or request)["boards"])
    variants = keymap(receipt["boards"])
    match(set(origins), set(variants), "BOARDS", "recovery")
    wires = channel_data(d)
    gates = unique(
        ((g["link"], g["signal"]), g) for b in variants.values() for g in b["gates"]
    )
    match(set(wires), set(gates), "COVERAGE", "active channels")
    match(receipt["channels"], len(gates), "GATE_COUNT", "recovery")
    totals, pins, boards = {}, {}, {}
    for name, b in variants.items():
        require(b.get("design") is not None, "MISSING_DESIGN", name, "UNSUPPORTED")
        v, ps = topology(b, origins[name], wires, books, cards)
        pins[name] = ps
        sol = b["design"]["solution"]
        totals[name], opens = copper(sol["board"], sol["routes"], ps)
        if b["geometry_ok"]:
            require(not opens, "DISCONNECTED", f"{name} {opens}")
        v["centerline_open"] = opens
        v["geometry_reported"] = b["geometry_ok"]
        boards[name] = v
    dc, loads = evaluate(wires, gates, origins, logic, 55)
    stress, _ = evaluate(wires, gates, origins, logic, 100)
    for name, b in variants.items():
        bykey = {(g["link"], g["signal"]): g for g in b["gates"]}
        boards[name].update(check_dc(b, bykey, dc, origins))
        boards[name]["local_driver_load_ma"] = (
            sum(
                y["front"]["load_ua"]
                for k, y in dc.items()
                if wires[k]["tx"]["board"] == name
            )
            / 1000
        )
        if b["geometry_ok"]:
            drivers = defaultdict(float)
            for k, y in dc.items():
                tx = wires[k]["tx"]
                if tx["board"] == name:
                    packages = {pin.split(".")[0] for pin in tx["active"]}
                    require(len(packages) == 1, "DRIVERS", k)
                    drivers[packages.pop()] += y["front"]["load_ua"] * 1e-6
            boards[name]["evidence"] = power_case(
                b,
                origins[name],
                boards[name]["receiver_stress_ma"] * 1e-3,
                drivers,
                pins[name],
            )
    complete = all(t["geometry_ok"] for t in variants.values())
    conditional = all(r["conditional_dc"] for r in dc.values())
    match(
        receipt["local_power_screen"],
        all(b.get("evidence", {}).get("local_screen", False) for b in boards.values()),
        "POWER_RESULT",
        "recovery",
    )
    match(
        receipt["status"],
        "dc_failed"
        if not conditional
        else "route_incomplete"
        if not complete
        else "conditional_dc_only",
        "STATUS",
        "recovery",
    )
    match(
        (
            receipt["geometry_ok"],
            receipt["conditional_dc"],
            receipt["static_candidate"],
        ),
        (complete, conditional, complete and conditional),
        "RESULT",
        "recovery",
    )
    channels = []
    for k, v in sorted(dc.items()):
        x = exposure(wires[k], gates[k], loads[k], v, totals, pins) if complete else {}
        channels.append(
            dict(
                link=k[0],
                signal=k[1],
                receiver=wires[k]["rx"]["board"],
                **v,
                stress_100K_min_threshold_v=min(
                    stress[k][edge][level]
                    for edge in ("front", "local")
                    for level in ("high_v", "low_v")
                ),
                exposure=x,
            )
        )
    return dict(
        review="MATCH",
        system_before=original["system_status"],
        upstream=original["upstream"],
        old_levels=original["levels"],
        schematic_terminals=sum(v["pin_count"] for v in boards.values()),
        conditional_dc=conditional,
        geometry_reported=complete,
        boards=boards,
        channels=channels,
        qualified=False,
        production=False,
        measured=False,
        timing_verified=False,
        limitations=[
            "Actively driven static model only. No SI certification, contact model, upstream thermal closure or power-off guarantee.",
            "Vary resistor temperature by 55 and 100 K. Wire DCR is nominal. ADC supply sweep is a sensitivity.",
            "Copper adjustment uses full signal trace and plated barrel sums at 75 C. Ground plane spreading, pads and off-board grounds excluded.",
            "Nominal centerline network uses ideal plane connections. No CAM, plane split, clearance or plane island check.",
            "The power check rebuilds additive loads and heat, then checks exported voltage and margin arithmetic. No independent thermal solve.",
            "Brief checks bind request fingerprints and endpoints. They do not interpret natural language or independently execute board synthesis.",
            "Pull-only release uses typical capacitance with no cable or source capacitance. Driver high-Z leakage and clamp current unresolved.",
            "Fast and slow transitions, power order, negative injection and MCU bias configuration remain conditional.",
        ],
    )


def compile_brief(q, d):
    require(q["detail"] is True and q["recover"] is True, "BRIEF", "detailed recovery")
    match(d["source_sha256"], old.canonical(q), "BRIEF", "source")
    resolved = d["materialized"]
    request = deepcopy(resolved)
    match(
        (request["op"], request["detail"], request["recover"]),
        ("interconnect", True, True),
        "BRIEF",
        "operation",
    )
    names = keymap(q["boards"])
    discovered = keymap(d["discovery"]["boards"], "board")
    match(set(names), set(keymap(request["boards"])), "BRIEF", "boards")
    match(set(names), set(discovered), "BRIEF", "discovery")
    for b in request["boards"]:
        key = b["id"]
        match(
            (discovered[key]["key"], discovered[key]["ports"]),
            (b["design"]["key"], len(b["ports"])),
            "DISCOVERY",
            key,
        )
        b["design"] = d["generation"][key]["request"]
        match(
            (b["design"]["size_um"], b["design"]["layers"]),
            ([round(i * 1000) for i in names[key]["size_mm"]], names[key]["layers"]),
            "BRIEF",
            "size",
        )
    links = keymap(q["links"])
    match(set(links), set(keymap(request["links"])), "BRIEF", "links")
    for link in request["links"]:
        a = links[link["id"]]
        match(
            (
                link["a"]["board"],
                link["b"]["board"],
                link["protocol"],
                link["rate_hz"],
                link["length_mm"],
            ),
            (a["controller"], a["device"], a["protocol"], a["rate_hz"], a["length_mm"]),
            "BRIEF",
            "protocol or endpoints",
        )
        host = keymap(request["boards"])[a["controller"]]["design"]
        if link["protocol"] == "spi" and link["rate_hz"] != host["spi_hz"]:
            require(a.get("allow_prescaler") is True, "CLOCK", a["id"])
    return request, resolved


def power_case(row, before, receiver, drivers, pads):
    """Rebuild extra loads and dissipation. Check solved voltages against reported feed and return."""
    key = row["id"]
    audit = row["review"]
    state = audit["candidate"]
    sol = row["design"]["solution"]
    match(state["base_key"], row["design"]["key"], "BASE", key)
    match(state["key"], audit["board"], "KEY", key)
    match(
        {n: v for n, v in state["board"].items() if n != "probes"},
        {n: v for n, v in sol["board"].items() if n != "probes"},
        "PROBE",
        key,
    )
    match(
        set(keymap(state["routes"], "net")),
        set(keymap(sol["routes"], "net")),
        "ACCESS_NETS",
        key,
    )
    _, opens = copper(state["board"], state["routes"], pads)
    if state["ok"]:
        require(not opens, "ACCESS_OPEN", key)
    require(
        audit["qualified"] is False
        and audit["measured"] is False
        and audit["production"] is False,
        "CLAIM",
        key,
    )
    if audit.get("conditions_issue") or not audit.get("power"):
        return dict(
            local_screen=False,
            reason=audit.get("conditions_issue") or "missing power",
            centerline_missing=opens,
        )
    current = row["electrical"]
    original = before["design"]["recommended_conditions"]
    c = row["design"]["recommended_conditions"]
    match(
        {k: v for k, v in c.items() if k not in ["loads", "watts", "basis"]},
        {k: v for k, v in original.items() if k not in ["loads", "watts", "basis"]},
        "CONDITIONS",
        key,
    )
    match(set(current["local_driver_stress_a"]), set(drivers), "TX", key)
    for ref, amps in drivers.items():
        near(current["local_driver_stress_a"][ref], amps, ref)
    reg = before["logic"]["pin"].split(".")[0]
    feed = [f"{reg}.5", f"{reg}.2"]
    vin = [f"{reg}.1", f"{reg}.2"]
    delta = receiver + sum(drivers.values())
    original_loads = deepcopy(original["loads"])
    expected_watts = original["watts"].copy()
    (upstream,) = [
        x
        for x in original_loads
        if x["sink"] == vin and x["source"] == before["supply"]["pins"]
    ]
    (voltage,) = {x["voltage_v"] for x in original_loads if x["source"] == feed}
    upstream["amps"] += delta
    expected_watts[vin[0]] += (upstream["voltage_v"] - voltage) * delta
    added = {}
    for package, load in drivers.items():
        pairs = {
            tuple(t["sink"])
            for t in original_loads
            if t["source"] == feed
            and all(p.split(".")[0] == package for p in t["sink"])
        }
        require(pairs, "TX_PIN", package)
        for pair in pairs:
            added[pair] = load / len(pairs)
    chips = {g["gate"] for g in row["gates"]}
    for package in chips:
        added[(package + ".14", package + ".7")] = receiver / len(chips)
    for (s, _), load in added.items():
        expected_watts[s] = expected_watts.get(s, 0) + load * voltage
    match(set(c["watts"]), set(expected_watts), "POWER_PINS", key)
    for pin, x in expected_watts.items():
        near(c["watts"][pin], x, pin)
    match(len(c["loads"]), len(original_loads) + len(added), "LOAD_COUNT", key)
    for j, load in enumerate(c["loads"]):
        if j < len(original_loads):
            expected = original_loads[j]
            match(
                (load["source"], load["sink"], load["voltage_v"]),
                (expected["source"], expected["sink"], expected["voltage_v"]),
                "PREVIOUS_LOAD",
                key,
            )
            near(load["amps"], expected["amps"], load["sink"])
        else:
            match(
                (load["source"], load["voltage_v"]),
                (feed, voltage),
                "ADDITIONAL_LOAD",
                key,
            )
            pair = tuple(load["sink"])
            require(pair in added, "ADDITIONAL_PIN", pair)
            near(load["amps"], added.pop(pair), pair)
    near(
        sum(c["watts"].values()) - sum(original["watts"].values()),
        delta * upstream["voltage_v"],
        key + " power balance",
    )
    p = audit["power"]
    match(p["board"], state["key"], "POWER_KEY", key)
    require(p["qualified"] is False and p["measured"] is False, "CLAIM", key)
    match(len(p["terminals"]), len(c["loads"]), "POWER_ROWS", key)
    drop = c["max_drop_fraction"]
    for term, load in zip(p["terminals"], c["loads"], strict=True):
        match(
            (term["source"], term["sink"]),
            (load["source"], load["sink"]),
            "POWER_PORT",
            key,
        )
        dv = term["feed_mv"] + term["return_mv"]
        near(term["actual_v"], load["voltage_v"] - dv / 1000, key)
        near(term["drop_margin_mv"], load["voltage_v"] * drop * 1000 - dv, key)
    near(p["thermal_margin_k"], c["max_rise_c"] - p["max_rise_k"], key)
    if p["ok"]:
        require(
            p["converged"]
            and p["thermal_margin_k"] >= 0
            and min(t["drop_margin_mv"] for t in p["terminals"]) >= 0,
            "STRESS",
            key,
        )
    sensitivity = []
    for gate in row["gates"]:
        gate_pin = gate["gate"] + ".14"
        endpoints = {s.split(".")[0] for s in gate["active"]}
        (source,) = [
            t
            for t in p["terminals"]
            if t["sink"][0] == gate_pin and t["source"] == feed
        ]
        dest = [
            t
            for t in p["terminals"]
            if t["source"] == feed and t["sink"][0].split(".")[0] in endpoints
        ]
        require(dest, "LOCAL_PORT", key)
        high = min(source["feed_mv"] - t["feed_mv"] for t in dest)
        low = min(source["return_mv"] - t["return_mv"] for t in dest)
        sensitivity.append(
            dict(
                signal=gate["signal"],
                link=gate["link"],
                ceiling_mv=high,
                floor_mv=low,
                rail_to_rail_boundary_unresolved=min(high, low) < 0,
            )
        )
    return dict(
        local_screen=p["ok"] and audit["access"]["status"] == "geometry_pass",
        driver_add_a=sum(drivers.values()),
        load_add_a=delta,
        heat_add_w=delta * upstream["voltage_v"],
        rise_k=p["max_rise_k"],
        thermal_margin_k=p["thermal_margin_k"],
        lowest_drop_margin_mv=min(t["drop_margin_mv"] for t in p["terminals"]),
        reported_balance_w=p["balance_w"],
        centerline_missing=opens,
        pad_rail_sensitivity=sensitivity,
    )


def reject_mutations(books, q=None, d=None, materialized=None, carrier=None):
    """Mutate one input at a time, demand a model-specific rejection."""
    tests = {}

    def faults(name, component, check, edits):
        for tag, path, x, error in edits:
            trial = deepcopy(component)
            entry = trial
            for k in path[:-1]:
                entry = entry[k]
            require(entry[path[-1]] != x, "INVALID_TEST", tag)
            entry[path[-1]] = x
            try:
                check(trial)
            except AuditError as e:
                match(e.code, error, "WRONG_DIAG", tag)
                tests[name + "." + tag] = e.code
            else:
                raise AuditError("MISSED", tag)

    g = ["ports", "interfaces", "logic", GATE]
    m = ["ports", "interfaces", "logic", LEGACY]
    r = ["ports", "parts", BIAS]
    source = ["phase_control", "parts", GATE]
    faults(
        "book",
        books,
        inspect,
        [
            ("drive", g + ["test_ma"], 1, "GATE_RATING"),
            ("maximum", g + ["input_ceiling", 1], 6.5, "GATE_RATING"),
            ("typical", g + ["cap_input_max_pf"], 5, "GATE_RATING"),
            ("power_off", g + ["ioff_ma"], 0, "GATE_RATING"),
            ("delay", g + ["delay_max_ns"], 2.7, "GATE_RATING"),
            ("slew", g + ["transition_ns_per_v"], 80, "GATE_RATING"),
            ("adc_io", g + ["input_leak_ua"], 1, "GATE_RATING"),
            ("iq", g + ["iq_max_ua"], 0, "GATE_RATING"),
            ("rail", g + ["supply_v", 0], 1.65, "GATE_RATING"),
            ("pin", source + ["functions", 13], "GND", "GATE_MAP"),
            ("mirror", source + ["pads_um", 0, 1], -3810, "GATE_MAP"),
            ("source", source + ["source_sha256"], "0" * 64, "SOURCE"),
            ("resistance", r + ["parameters", "r_ohm"], 4700, "BIAS"),
            ("power", r + ["limits", "rated_w_70c"], 0.25, "BIAS"),
            ("cap", ["ddr", "parts", BYPASS, "parameters", "c_f"], 1e-9, "CAP"),
            ("legacy_leak", m + ["ft_leak_other_ua"], 1, "LEGACY_RATING"),
            (
                "legacy_tolerance",
                m + ["operating_standard_v", "ceiling"],
                [0, 5.5],
                "STD",
            ),
            (
                "legacy_pull",
                m + ["operating_ft_v", "internal_pulls_disabled"],
                False,
                "FT",
            ),
        ],
    )
    if carrier:
        base = ["design"] if "design" in carrier else []
        faults(
            "carrier",
            carrier,
            lambda c: legacy(c, books),
            [
                ("jack", base + ["schematic", "bom", "J4"], "TSM-104-01-L-SV", "BOM"),
                ("uart", base + ["schematic", "nets", "UART1_TX", 0], "U2.1x", "PCB"),
            ],
        )
    if d:
        cards = inspect(books)
        k = next(
            i for i, b in enumerate(d["recovery"]["boards"]) if b.get("geometry_ok")
        )
        start = ["recovery", "boards", k]
        b = d["recovery"]["boards"][k]
        gate = b["gates"][0]
        value = gate["gate"]
        deck = b["design"]["solution"]
        pin = str(INPUTS[gate["index"] - 1][0])
        part = next(i for i, p in enumerate(deck["board"]["parts"]) if p["id"] == value)
        land = next(
            e[-1]
            for e in deck["board"]["parts"][part]["package"]["sites"]
            if e[0] == pin
        )
        route = next(
            j for j, r in enumerate(deck["routes"]) if r["net"] == gate["external_net"]
        )
        base = start + ["design", "solution"]
        loc = base + ["board", "parts", part]
        segment = start + ["electrical", "channels", 0]
        errors = [
            ("promote", ["recovery", "qualified"], True, "CLAIM"),
            ("hardware", ["recovery", "measured"], True, "CLAIM"),
            ("power", ["recovery", "power_transfer"], True, "CLAIM"),
            ("qualified", ["recovery", "ok"], True, "CLAIM"),
            ("temperature", start + ["electrical", "thermal_verified"], True, "CLAIM"),
            ("timing", start + ["electrical", "timing_verified"], True, "CLAIM"),
            ("dynamic", start + ["electrical", "rated_dynamic_power"], True, "CLAIM"),
            ("board", start + ["source_key"], "forged", "REVISION"),
            (
                "material",
                start + ["design", "schematic", "bom", value],
                BUS,
                "MATERIALS",
            ),
            ("gate", start + ["gates", 0, "pin"], "JX.1", "TARGET"),
            ("channel", start + ["gates", 0, "index"], 5, "GATE_REUSE"),
            ("idle", start + ["gates", 0, "pullup"], not gate["pullup"], "IDLE"),
            ("alias", start + ["gates", 0, "external_net"], gate["net"], "ALIAS"),
            ("logic_input", loc + ["bind", pin], gate["net"], "PIN_BIND"),
            ("power_pin", loc + ["bind", "14"], deck["board"]["ground"], "PIN_BIND"),
            ("polygon", loc + ["package", "lands", land, "size", 0], 1500, "PAD"),
            ("mask", loc + ["package", "lands", land, "mask", 0], 1530, "MASK"),
            ("open", base + ["routes", route, "lines"], [], "DISCONNECTED"),
            ("current", segment + ["local", "load_ua"], 0, "NUMBER"),
            ("front", segment + ["front", "load_ua"], 0, "NUMBER"),
            ("headroom", segment + ["front", "high_v"], 99, "NUMBER"),
            ("permission", segment + ["front", "ceiling_v"], 10, "NUMBER"),
            ("slew", segment + ["front", "idle_release_typ_ns_per_v"], 1, "NUMBER"),
            ("rail", start + ["electrical", "receiver_static_stress_ma"], 0, "NUMBER"),
            (
                "heat",
                start + ["design", "recommended_conditions", "watts", value + ".14"],
                0,
                "NUMBER",
            ),
            ("cap", start + ["review", "power", "max_rise_k"], 0, "NUMBER"),
            ("case", start + ["review", "power", "board"], "wrong", "POWER_KEY"),
            (
                "port",
                start + ["review", "power", "terminals", 0, "return_mv"],
                42,
                "NUMBER",
            ),
            (
                "omit",
                ["recovery", "local_power_screen"],
                not d["recovery"]["local_power_screen"],
                "POWER_RESULT",
            ),
        ]
        if q["op"] == "system_brief":
            errors.append(("brief", ["source_sha256"], "0" * 64, "BRIEF"))
        faults("system", d, lambda x: review(q, x, books, cards, materialized), errors)
    return tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path("library"))
    parser.add_argument("--book", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--response", type=Path)
    parser.add_argument("--materialized", type=Path)
    parser.add_argument("--carrier", type=Path)
    parser.add_argument("--lvc-pdf", type=Path)
    parser.add_argument("--mutate", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if bool(args.input) != bool(args.response) or (
        args.materialized and not args.input
    ):
        parser.error("Supply --input and --response together.")
    book = args.book or args.library / "logic_ports" / "parts.json"
    inputs = dict(
        input=args.input,
        response=args.response,
        materialized=args.materialized,
        carrier=args.carrier,
    )
    files = {k: read(p) if p else None for k, p in inputs.items()}
    books = library(args.library, book)
    cards = inspect(books, args.lvc_pdf)
    out = dict(
        review="MATCH",
        qualified=False,
        measured=False,
        parts=list(cards),
        source_file_verified=bool(args.lvc_pdf),
        digest={k: dt.digest(p) for k, p in (inputs | dict(book=book)).items() if p},
    )
    if args.carrier:
        out["carrier"] = legacy(files["carrier"], books)
    if args.input:
        out["system"] = review(
            files["input"], files["response"], books, cards, files["materialized"]
        )
    if args.mutate:
        out["rejections"] = reject_mutations(
            books,
            files["input"],
            files["response"],
            files["materialized"],
            files["carrier"],
        )
    if args.out:
        dt.save(args.out, out)
    print(
        "MATCH",
        len(out.get("rejections", {})),
        "negative tests",
        len(out.get("system", {}).get("channels", [])),
        "channels, engineering holds retained",
    )


if __name__ == "__main__":
    main()
