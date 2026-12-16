"""Offline audit for separately supplied IO. Reuse the linear copper reader only.

The default mode never launches a solver. --exe requests a fresh matrix and
--answer reads a saved rail_envelope answer. F103 retains its original checks.
"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import combinations, product
import json
from math import isfinite
from pathlib import Path
import subprocess

import supply_review_052 as legacy
from supply_review_052 import require, same

F0 = "STM32F072C8T6"
ST = "b01391f094699aeb6a4d952b587c06d13a81a0d300161342efa0534f6695ef08"
TI = "3b7c1495906b88f48223f21a9bba1aad2f1d90a673fc3394aa6b5b5ece52ff53"
# DS9826 Rev 6 Fig. 8, 13, 14 and Tables 21,22,24,29,30,39.
PADS = {
    "VBAT": 1,
    "VDDA": 9,
    "VSSA": 8,
    "VDD_1": 24,
    "VDD_2": 48,
    "VDDIO2": 36,
    "VSS_1": 23,
    "VSS_2": 35,
    "VSS_3": 47,
}
PAIRS = {"VDDA": (9, 8), "VDD_1": (24, 23), "VDD_2": (48, 47), "VDDIO2": (36, 35)}
IO2 = {29, 30, 31, 32, 33, 34, 37, 38}
FLASH = {24: (14.3, 107), 32: (18.6, 136), 48: (27.0, 196)}
NF = {
    "C2012X7R1E475K125AB": 4700,
    "C1005X7R1H103K050BB": 10,
    "C2012X7R2A104K125AA": 100,
    "C2012X7R1E105K125AB": 1000,
}
OHM = {"CRCW08051K80FKEA": 1800, "CRCW08052K20FKEA": 2200}
VLO, VHI = 3.3 * 0.97, 3.3 * 1.03
SLO, SHI = 3.3 * 0.985, 3.3 * 1.015
IQ = 2.00025  # mA, sensitivity, not guaranteed
LOW, HIGH = 0.99 * (1 - 0.0055), 1.01 * (1 + 0.0055)  # 0..75 C, TCR referenced to 20 C


def pin(ref, n):
    return f"{ref}.{n}"


def one(items, what):
    items = list(items)
    require(len(items) == 1, what)
    return items[0]


def references(d):
    p = d["supply_audit"]
    c = p["source"]["controller"]
    g = p["supply_groups"]
    m = d["mux"]["controller"]
    bom = d["schematic"]["bom"]
    require(
        d["mux"]["mpn"] == bom[m] == c["mpn"] == F0 and g["controller"] == m, "MCU BOM"
    )
    require(
        c["source_sha256"] == ST and p["source"]["conditions"]["source_sha256"] == TI,
        "ST/TI revision",
    )
    require(
        c["pins"] == PADS
        and set(c["io2_pads"]) == IO2
        and c["ivdd_absolute_ma"] == c["ivss_absolute_ma"] == 120
        and c["per_supply_absolute_ma"] == 100
        and c["io2_source_absolute_ma"] == 40
        and c["io_total_absolute_ma"] == 80
        and c["io_absolute_ma"] == 25,
        "power and stress card",
    )
    require(
        c["max_pin_difference_mv"] == 50
        and c["max_vdd_over_vdda_absolute_mv"] == 400
        and c["pin_feed_range_v"]["VDDIO2"] == [1.65, 3.6]
        and c["pin_feed_range_v"]["VDDA"] == ["VDD", 3.6],
        "operating versus stress limits",
    )
    require(
        dict(
            zip(
                c["flash_hclk_mhz"],
                zip(c["flash_ma"], c["analog_ua"], strict=True),
                strict=True,
            )
        )
        == FLASH
        and c["stress_hclk_mhz"] == 32
        and c["io_source_test_ma"] == 8
        and c["hse"]["startup_max_ma"] == 8.5
        and c["hse"]["steady_max_ma"] is None,
        "characterization context",
    )
    if "demand" in p:
        from mcu_demand_054 import verify

        verify(d)
    else:
        require(
            g["actual_operating_upper_ma"] is None
            and p["checks"]["actual_active_upper_ma"] is None,
            "legacy source has no operating evidence",
        )
    if "accuracy" in p:
        from mcu_accuracy_055 import verify as verify_rating

        verify_rating(d)
    else:
        require(p["checks"]["full_rating_accuracy"] is None, "legacy rating evidence")
    require(
        p["holds"]
        and p["qualified"] is False
        and not any(d[k] for k in ("measured", "qualified", "production")),
        "unjustified signoff",
    )
    limits = p["regulation"]["limits"]
    require(
        p["part"] == bom[p["regulator_id"]] == "TPS7A2033PDBVR"
        and limits["rated_ma"] == 300
        and limits["tolerance_load_ma"] == [1, 300]
        and limits["tolerance_input_v"] == [3.6, 6]
        and limits["output_tolerance"] == 0.015
        and limits["loaded_ground_max_ua"] is None
        and limits["tolerance_enable_v"] == 1
        and limits["tolerance_caps_uf"] == [1, 1],
        "regulator test conditions",
    )
    require(
        d["source"]["core_ma"] == 10
        and d["source"]["ambient_c"] == [0, 45]
        and d["source"]["max_rise_c"] == 30
        and p["current"]["external_ma"] == 80
        and p["input_connector_v"] == [4.75, 5.25],
        "unsupported load contract",
    )
    for key, expected in [("source_v", [SLO, SHI]), ("output_spec_v", [VLO, VHI])]:
        for a, b in zip(p[key], expected, strict=True):
            same(a, b, key)
    require(d["physical"]["cases"] == p["cases"], "inconsistent physical cases")
    if (p.get("contacts") or {}).get("boot_divider"):
        choice_trace(p["contacts"], bom, d["changes"])
    routes = json.dumps(
        d["routes"], sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    require(
        d["timing"]["parent"] == d["key"]
        and d["timing"]["routes_sha256"] == sha256(routes).hexdigest(),
        "copper revision",
    )
    parts = {item["id"]: item for item in d["board"]["parts"]}
    require(
        len(parts) == len(d["board"]["parts"])
        and {k: v["mpn"] for k, v in parts.items()} == bom,
        "physical BOM",
    )
    nets = d["schematic"]["nets"]
    net = {t: key for key, pads in nets.items() for t in pads}
    require(
        len(net) == sum(map(len, nets.values()))
        and net
        == {
            pin(k, n): name
            for k, part in parts.items()
            for n, name in part["bind"].items()
        },
        "physical binding",
    )
    for k, n in PADS.items():
        require(
            d["terminal_map"][pin(m, k)] == pin(m, n)
            and net[pin(m, n)] == ("GND" if k.startswith("VSS") else "VCC"),
            "supply pad " + k,
        )
    require(
        g["backup"] == pin(m, 1)
        and g["pairs"] == {k: [pin(m, n) for n in a] for k, a in PAIRS.items()},
        "bank pair",
    )
    reg = p["regulator_id"]
    dual = p.get("split")
    regulators = {reg: "VCC"}
    if dual:
        regulators[dual["reg"]] = "VEXT"
        require(dual["local"] == reg and dual["net"] == "VEXT", "external topology")
    bypass = Counter()
    seen = set()
    total = 0
    for pad, lead, *_ in d["bypass"]:
        r, n = pad.split(".")
        require(
            n == "1"
            and r not in seen
            and net[pad] == net[lead]
            and net[pin(r, 2)] == "GND",
            "bypass wiring",
        )
        seen.add(r)
        nf = NF[bom[r]]
        bypass[lead, nf] += 1
        if net[pad] == "VCC":
            total += nf
        if lead == pin(m, 9) and nf == 10:
            require(
                [pin(r, 2), pin(m, 8), 3000] in d["board"]["rules"]["near"],
                "analog return",
            )
    wanted = Counter(
        (pin(m, n), nf)
        for n, seq in [
            (9, [10, 1000]),
            (24, [100]),
            (48, [100, 100, 4700]),
            (36, [100, 4700]),
        ]
        for nf in seq
    )
    for r, name in regulators.items():
        require(
            bom[r] == p["part"]
            and parts[r]["bind"] == {"1": "VIN", "2": "GND", "3": "VIN", "5": name}
            and pin(r, 4) in d["schematic"]["nc"],
            "DBV regulator binding",
        )
        wanted.update((pin(r, n), 4700) for n in (1, 5))
    require(bypass == wanted, "per-pin nominal bypass population")
    caps = p["capacitors"]
    require(
        caps["st_nominal"]
        and caps["vdd2_bulk"]
        and caps["vddio2_pair"]
        and caps["effective_actual_uf"] is None
        and caps["esr_actual_mohm"] is None,
        "nominal versus effective capacitance",
    )
    same(caps["total_rail_uf"], total / 1000, "rail capacitance")
    return m, bom, net, regulators


def interfaces(d, m, bom, net):
    g = d["supply_audit"]["supply_groups"]
    headers = {r["id"]: r["pins"] for r in d["headers"].values()}
    signals, outputs, sinks = [], [], {}
    sink_ma = {}
    used = set()

    def sink(pad, no, signal, resistor):
        feed = pin(resistor, 1)
        require(feed not in sinks and net[feed] == "VCC", "duplicate pull")
        sink_ma[feed] = VHI * 1000 / (OHM[bom[resistor]] * LOW)
        sinks[feed] = dict(
            pin=pad,
            net=signal,
            bank="VDDIO2" if no in IO2 else "VDD",
            **{"return": pin(m, 35 if no in IO2 else 23)},
        )

    for block in d["mux"]["selected"]:
        h = block["header"]
        ret = pin(h, headers[h].index("GND") + 1)
        require(net[ret] == "GND", "header ground")
        for function, row in block["assignments"].items():
            n = row["pad"]
            pad = pin(m, n)
            jack = pin(h, row["header_pin"])
            role = row["role"]
            signal = row["net"]
            require(
                pad not in used
                and pad == d["terminal_map"][pin(m, row["pin"])]
                and role == d["roles"][pad]
                and net[pad] == net[jack] == signal
                and (n in IO2) == (row["pin"] in {f"PA{i}" for i in range(8, 16)}),
                "mux bank",
            )
            used.add(pad)
            record = dict(
                unit=block["unit"],
                signal=function,
                pin=pad,
                net=signal,
                header=jack,
                role=role,
                bank="VDDIO2" if n in IO2 else "VDD",
                feed_sample=pin(m, 36 if n in IO2 else 24),
                **{"return": ret},
            )
            signals.append(record)
            if function in ("TX", "SWDIO"):
                require(role in ("output", "io"), "output role")
                outputs.append(record)
            elif role == "open_drain":
                resistor = one(
                    (
                        r
                        for r, v in bom.items()
                        if v in OHM and net[pin(r, 2)] == signal
                    ),
                    "pull resistor",
                )
                sink(pad, n, signal, resistor)
    status = one(
        (p for p in d["schematic"]["nets"]["STATUS_N"] if p.startswith(m + ".")),
        "indicator",
    )
    resistor = one(
        (r for r, v in bom.items() if v in OHM and net[pin(r, 2)] == "LIGHT"),
        "indicator resistor",
    )
    require(
        OHM[bom[resistor]] == 1800
        and status not in used
        and d["roles"][status] == "output",
        "indicator current",
    )
    sink(status, int(status.split(".")[1]), "STATUS_N", resistor)

    def by_pin(items):
        return {r["pin"]: r for r in items}

    require(
        len(used) == len(g["signals"]) == 8
        and len(outputs) == len(g["outputs"]) == 3
        and len(sinks) == 3
        and by_pin(signals) == by_pin(g["signals"])
        and by_pin(outputs) == by_pin(g["outputs"])
        and sinks == g["sink_samples"],
        "bank grouping",
    )
    return outputs, sinks, sink_ma


def upper_ohm(mpn):
    # CRCW0805 4-digit IEC resistance code. The same 1% and 100 ppm/K
    # corner factors as the independent preload check apply to F/K only.
    prefix, suffix = "CRCW0805", "FKEA"
    code = mpn[len(prefix) : -len(suffix)]
    require(
        mpn == prefix + code + suffix
        and len(code) == 4
        and code[2] == "K"
        and (code[:2] + code[-1]).isascii()
        and (code[:2] + code[-1]).isdigit(),
        "BOOT0 upper order code",
    )
    ohm = int(code[:2]) * 1000 + int(code[-1]) * 100
    require(ohm == 10000 or 39000 <= ohm <= 91000, "BOOT0 upper resistance range")
    return ohm


def divider_limits(closed, top_nominal=10000):
    """Independent Thévenin reductions. The node stays between both high sources and the low endpoint."""

    def extreme(side):
        top, bottom, series = (top_nominal * LOW, 1800 * LOW, 330 * LOW)
        top2, bottom2, series2 = (top_nominal * HIGH, 1800 * HIGH, 330 * HIGH + 1.1)
        low, high = VLO - 0.05, VHI + 0.05
        g1, g2 = -0.05, 0.05
        leak = 1e-6
        if not side:
            top, top2 = top2, top
            bottom, bottom2 = bottom2, bottom
            series, series2 = series2, series
            low, high = high, low
            g1, g2 = g2, g1
            leak = -leak
        if not closed:
            series = series2 = float("inf")

        def current(v, r, v1, r1, v2, r2, sink):
            equivalent = 1 / (1 / r1 + 1 / r2)
            thevenin = equivalent * (v1 / r1 + v2 / r2 - sink)
            return 1000 * (v - thevenin) / (r + equivalent)

        upper = 1 / (1 / top + 1 / series)
        voltage = (high * bottom2 + g2 * upper - leak * (-upper * bottom2)) / (
            upper + bottom2
        )
        pull = current(high, top, g1, bottom, low, series2, leak)
        contact = current(high, series, g1, bottom, low, top2, leak)
        ground = -current(g1, bottom, high, top, high, series, -leak)
        return voltage, pull, contact, ground

    voltage, pull, contact, ground = [
        list(x) for x in zip(extreme(False), extreme(True))
    ]
    # For high-value bias, the minimum node can fall below +50 mV.
    # The actual low endpoint at that corner is -50 mV. Monotonicity
    # follows from positive current into the low end even at max ground.
    require(
        VLO - 0.05 > voltage[1] >= voltage[0]
        and (VLO - 0.1) / (top_nominal * HIGH) > 1e-6,
        "nonmonotone divider",
    )
    heat = [
        v[1] ** 2 * r * HIGH * 1e-6
        for v, r in zip((pull, ground, contact), (top_nominal, 1800, 330))
    ]
    return voltage, pull, contact, heat


def contact_window(top_nominal):
    idle = divider_limits(False, top_nominal)[0]
    opened = [VLO - 0.05 - idle[1], VHI + 0.05 - idle[0]]
    return dict(
        nominal_ohm=top_nominal,
        open_v=opened,
        input_floor_margin_v=idle[0],
        contact_floor_margin_v=opened[0] - 3,
        minimum_margin_v=min(idle[0], opened[0] - 3),
        voltage_screen=opened[0] >= 3 and opened[1] <= 12,
        scope="Independent rail and ground endpoints. Static only, omits leakage of the open switch.",
    )


def is_divider_trace(move):
    rows = move.get("candidates")
    return isinstance(rows, list) and any(
        isinstance(row, dict) and "mpn" in row and "contact_open_v" in row
        for row in rows
    )


def choice_trace(k, bom, moves):
    div = k["boot_divider"]
    spec = k["conditions"]["divider_option"]
    if "choices" not in spec:
        require(upper_ohm(bom[div["top"]]) == 10000, "legacy upper resistor")
        return
    expected = spec["choices"] + [spec["top"]]
    require(
        len(set(expected)) == len(expected) and upper_ohm(spec["top"]) == 10000,
        "duplicate or missing reference candidate",
    )
    available = {}
    for mpn in expected:
        nominal = upper_ohm(mpn)
        voltage = divider_limits(False, nominal)[0]
        high, _, current, _ = divider_limits(True, nominal)
        bound = contact_window(nominal)
        ok = (
            bound["voltage_screen"]
            and voltage[0] >= 0
            and voltage[1] < 0.3 * VLO - 0.3
            and high[0] > 0.2 * VHI + 0.95
            and high[1] <= 5.5
            and current[0] >= 1
            and current[1] <= 50
        )
        available[mpn] = (voltage, bound, ok)
    usable = [p for p in expected if available[p][2]]
    best = (
        max(usable, key=lambda x: available[x][1]["minimum_margin_v"])
        if usable
        else spec["top"]
    )
    require(bom[div["top"]] == best, "BOOT0 maximin selection")
    item = one(
        (r for r in moves if is_divider_trace(r)),
        "missing or ambiguous BOOT0 selection",
    )
    rows = item["candidates"]
    require(
        item["selected"] == best
        and len(rows) == len(expected)
        and {r["mpn"] for r in rows} == set(expected),
        "BOOT0 candidate set",
    )
    for row in rows:
        idle, bound, ok = available[row["mpn"]]
        same(row["margin_v"], bound["minimum_margin_v"], "selection margin")
        require(row["static_ok"] is ok, "candidate eligibility")
        for key, values in (("idle_v", idle), ("contact_open_v", bound["open_v"])):
            for x, y in zip(row[key], values, strict=True):
                same(x, y, key)


def divider_check(k, b, bom, net):
    div = k["boot_divider"]
    top, bottom = div["top"], div["bottom"]
    top_r = upper_ohm(bom[top])
    require(
        k["conditions"]["rated_v"] == [3, 12]
        and k["conditions"]["rated_ma"] == [1, 50]
        and bom[bottom] == "CRCW08051K80FKEA"
        and b["bias"] == bottom
        and net[pin(top, 1)] == "VCC"
        and net[pin(top, 2)] == net[pin(bottom, 1)] == "BOOT0"
        and net[pin(bottom, 2)] == "GND"
        and b["rail_pin"] == pin(bottom, 2),
        "boot divider wiring",
    )
    u0, p0, _, w0 = divider_limits(False, top_r)
    u1, p1, s1, w1 = divider_limits(True, top_r)
    for key, values in (
        ("top_ohm", [top_r * LOW, top_r * HIGH]),
        ("bottom_ohm", [1800 * LOW, 1800 * HIGH]),
        ("idle_range_v", u0),
        ("closed_range_v", u1),
        ("switch_ma", s1),
        ("top_idle_ma", p0),
        ("top_closed_ma", p1),
        ("idle_w", w0),
        ("held_w", w1),
    ):
        for a, x in zip(div[key], values, strict=True):
            same(a, x, key)
    same(k["boot_low_v"], u0[1], "boot logic low")
    same(k["boot_high_v"], u1[0], "boot logic high")
    same(div["idle_ma"], p0[1], "idle divider")
    same(div["held_ma"], p1[1] + s1[1], "held divider")
    valid = (
        u0[0] >= 0
        and u1[1] <= 5.5
        and u0[1] < 0.3 * VLO - 0.3
        and u1[0] > 0.2 * VHI + 0.95
        and s1[0] >= 1
        and s1[1] <= 50
    )
    condition = contact_window(top_r)
    if top_r != 10000 or "contact_open_v" in div or "min_margin_v" in div:
        for a, x in zip(div["contact_open_v"], condition["open_v"], strict=True):
            same(a, x, "open-circuit contact voltage")
        same(div["min_margin_v"], condition["minimum_margin_v"], "combined bias margin")
        valid = valid and condition["voltage_screen"]
    require(valid == div["screen"], "divider threshold")
    return div


def supplies(d, m, bom, net, regulators, outputs, sinks, sink_ma):
    p = d["supply_audit"]
    reg = p["regulator_id"]
    split = p.get("split")
    header = d["headers"]["supply"]["id"]
    source = (pin(header, 1), pin(header, 2))
    external = (pin(header, 3), pin(header, 4))
    require(
        net[source[0]] == "VIN"
        and net[source[1]] == "GND"
        and net[external[1]] == "GND"
        and net[external[0]] == ("VEXT" if split else "VCC"),
        "power connector",
    )
    if split:
        require(tuple(split["port"]) == external, "external load")
    bias = [p["preload"]["id"]]
    if split:
        bias.append(split["preload"])
    preload = VHI * 1000 / (2200 * LOW)
    for ref, k in zip(bias, regulators.values(), strict=True):
        require(
            OHM[bom[ref]] == 2200
            and net[pin(ref, 1)] == k
            and net[pin(ref, 2)] == "GND",
            "preload binding",
        )
    same(p["preload"]["max_ma"], preload, "preload upper")
    same(p["preload"]["min_ma"], VLO * 1000 / (2200 * HIGH), "preload lower")
    closures = {}
    keys = p.get("contacts")
    div = None
    if keys:
        if "boot_divider" in keys:
            div = divider_check(
                keys, next(x for x in keys["legs"] if x["net"] == "BOOT0"), bom, net
            )
        require(
            keys["conditions"]["nrst_ohm"] == [25000, 55000] and not keys["qualified"],
            "reset controller",
        )
        legs = {row["net"]: row for row in keys["legs"]}
        n, b = legs["NRST"], legs["BOOT0"]
        v = VHI + 0.05
        for a in (n, b):
            require(
                OHM[bom[a["bias"]]] == (1800 if div and a is b else 2200)
                and bom[a["series"]] == "CRCW0805330RFKEA"
                and bom[a["switch"]] == "B3U-1000P"
                and net[pin(a["series"], 1)] == net[a["contact"]] == a["leg"]
                and net[pin(a["series"], 2)] == a["net"],
                "button series branch",
            )
        closures[n["rail_pin"], n["common"]] = v * 1000 / (2200 * LOW) + 0.001
        closures[pin(m, 48), n["common"]] = v / 25
        if not div:
            closures[b["common"], b["rail_pin"]] = v * 1000 / (2200 * LOW) + 0.001
        else:
            closures[pin(div["top"], 1), b["rail_pin"]] = div["top_closed_ma"][1]
            closures[b["common"], b["rail_pin"]] = div["switch_ma"][1]
        switches = sum(closures.values())
        same(keys["capacity_ma"], switches, "switch total")
        button_feeds = {n["rail_pin"], b["common"]}
        if div:
            button_feeds.add(pin(div["top"], 1))
        button_returns = {n["common"], b["rail_pin"]}
    else:
        switches = 2 * VHI * 1000 / (10000 * LOW)

        def contact(prefix, signal, side):
            return one(
                (
                    term
                    for term, n in net.items()
                    if n == side
                    and bom[term.split(".")[0]].startswith(prefix)
                    and any(
                        x.split(".")[0] == term.split(".")[0]
                        for x in d["schematic"]["nets"][signal]
                    )
                ),
                "contact terminal",
            )

        button_feeds = {contact("CRCW", "NRST", "VCC"), contact("B3U", "BOOT0", "VCC")}
        button_returns = {
            contact("CRCW", "BOOT0", "GND"),
            contact("B3U", "NRST", "GND"),
        }
    same(p["current"]["boot_reset_extra_ma"], switches, "switch stress")
    pulls = sum(sink_ma.values())
    same(p["current"]["indicator_pulls_ma"], pulls, "pull stress")
    total = 120 + 80 + pulls + switches + len(bias) * preload
    same(p["current"]["absolute_hull_plus_external_ma"], total, "stress sum")
    same(p["current"]["remaining_to_rated_ma"], 300 - total, "nameplate reserve")
    feeds = {pin(m, a) for a, _ in PAIRS.values()}
    grounds = {pin(m, b) for _, b in PAIRS.values()}
    headers = {
        pin(h["id"], i)
        for h in d["headers"].values()
        for i in range(1, len(h["pins"]) + 1)
    }
    for name, ma in [("domains", 120), ("declared_domains", 10)]:
        domain = {b["name"]: b for b in p[name]}
        require(len(domain) == len(p[name]), "domain collision")

        def check(k, i, feed, ret, rail="VCC"):
            z = domain.pop(k)
            regref = split["reg"] if rail == "VEXT" else reg
            src = source if rail == "VIN" else (pin(regref, 5), pin(regref, 2))
            require(
                (z["net"], tuple(z["source"])) == (rail, src)
                and len(feed) == len(z["feed"])
                and feed == set(z["feed"])
                and len(ret) == len(z["returns"])
                and ret == set(z["returns"]),
                "power domain " + k,
            )
            same(z["current_a"] * 1000, i, k)

        check("controller", ma, feeds, grounds | {o["return"] for o in outputs})
        check("indicator_pulls", pulls, set(sinks), grounds)
        check(
            "buttons",
            switches,
            button_feeds | (feeds if keys else set()),
            button_returns,
        )
        check("preload", preload, {pin(bias[0], 1)}, {pin(bias[0], 2)})
        check(
            "input",
            ma + pulls + switches + preload + IQ + (0 if split else 80),
            {pin(reg, 1)},
            {pin(reg, 2)},
            "VIN",
        )
        hf = {t for t in headers if net.get(t) == "VCC"}
        hr = {t for t in headers if net.get(t) == "GND"} - {source[1]}
        if split:
            aux = split["reg"]
            check("reference", 0, hf, hr - {external[1]})
            check("external", 80, {external[0]}, {external[1]}, "VEXT")
            check(
                "external_bias", preload, {pin(bias[1], 1)}, {pin(bias[1], 2)}, "VEXT"
            )
            check(
                "input_external", 80 + preload + IQ, {pin(aux, 1)}, {pin(aux, 2)}, "VIN"
            )
        else:
            check("external", 80, hf, hr)
        require(not domain, "unexpected domains")
    return source, external, bias, preload, closures, total


def check(d):
    m, bom, net, regs = references(d)
    p = d["supply_audit"]
    outputs, sinks, sink_ma = interfaces(d, m, bom, net)
    source, external, bias, preload, closures, total = supplies(
        d, m, bom, net, regs, outputs, sinks, sink_ma
    )
    div = (p.get("contacts") or {}).get("boot_divider")
    scenarios = {
        "declared_low": (10, None),
        "declared_high": (10, None),
        "absolute_stress_only": (120, None),
    }
    for mhz, (digital, ua) in FLASH.items():
        scenarios[f"bypass_{mhz}_stress"] = (digital + ua / 1e3, ua / 1e3)
    scenarios["io_hse_32_stress"] = (18.6 + 0.136 + 8.5 + 8 * len(outputs), 0.136)
    if closures:
        scenarios["held_pressure"] = (10, None)
    points = []
    by_net = {v: r for r, v in regs.items()}
    for case in [*p["cases"], p["case_envelope"]]:
        label = case["id"]
        core, analog = scenarios.pop(label)
        held = label == "held_pressure"
        io = 8 if label == "io_hse_32_stress" else 0
        vin = 4.75 if label == "declared_low" else 5.25
        digital = (
            (core - io * len(outputs) - analog) / 3 if analog is not None else core / 4
        )
        expected = defaultdict(float)
        for n, k in PAIRS.values():
            expected[pin(m, n), pin(m, k)] += (
                analog if analog is not None and n == 9 else digital
            )
        if io:
            for o in outputs:
                expected[o["feed_sample"], o["return"]] += io
        for a, x in sinks.items():
            expected[a, x["return"]] += sink_ma[a]
        for r in bias:
            expected[pin(r, 1), pin(r, 2)] += preload
        expected[external] += 80
        if held:
            for edge, ma in closures.items():
                expected[edge] += ma
        elif div:
            expected[pin(div["top"], 1), pin(div["bottom"], 2)] += div["idle_ma"]
        sum_ma = defaultdict(float)
        inflow, outflow = Counter(), Counter()
        for (f, g), ma in expected.items():
            sum_ma[by_net[net[f]]] += ma
            if f.startswith(m + "."):
                inflow[f] += ma
            if g.startswith(m + "."):
                outflow[g] += ma
        power = 0.0
        v = case["conditions"]
        for r in regs:
            expected[pin(r, 1), pin(r, 2)] = sum_ma[r] + IQ
            diss = ((vin - SLO) * sum_ma[r] + vin * IQ) * 0.001
            for n in (1, 2, 5):
                same(v["watts"][pin(r, n)], diss / 3, "regulator contact heat")
            power += diss
        for load in v["loads"]:
            x, y = edge = tuple(load["sink"])
            require(
                net[y] == "GND" and edge in expected,
                "unexpected or duplicate load " + str(edge),
            )
            src = net[x]
            ports = (
                source if src == "VIN" else (pin(by_net[src], 5), pin(by_net[src], 2))
            )
            require(tuple(load["source"]) == ports, "wrong regulator source")
            same(load["amps"] * 1000, expected.pop(edge), "load " + x + " " + y)
            same(load["voltage_v"], vin if src == "VIN" else SLO, "source voltage")
        require(not expected, "missing physical load")
        same(case["load_ma"], sum(sum_ma.values()), "output draw")
        same(case["core_ma"], core, "core sample")
        same(case["regulator_w"], power, "regulator power")
        same(case["local_ma"], sum_ma[p["regulator_id"]], "local draw")
        same(case["ground_stress_ua"], IQ * 1000, "ground current")
        for n, i in inflow.items():
            volts = SHI
            extra = 0.0
            if held and n == pin(m, 48):
                extra = (VHI + 0.05 - SHI) * (VHI + 0.05) / 25
            same(v["watts"][n], 0.001 * (i * volts + extra), "bank heat " + n)
        watts = power + 0.001 * (
            SHI * core
            + VHI * (sum(sink_ma.values()) + len(bias) * preload)
            + (VHI + 0.05)
            * (sum(closures.values()) - (div["held_ma"] if div else 0) if held else 0)
        )
        require(
            all(isfinite(x) and x >= 0 for x in v["watts"].values()), "invalid heat"
        )
        if div:
            heat = div["held_w" if held else "idle_w"]
            series = next(
                x["series"] for x in p["contacts"]["legs"] if x["net"] == "BOOT0"
            )
            for n, h in zip(
                (pin(div["top"], 1), pin(div["bottom"], 2), pin(series, 1)),
                heat,
                strict=True,
            ):
                same(v["watts"].get(n, 0), h, "strap heat " + n)
            watts += sum(heat)
        same(sum(v["watts"].values()), watts, "heat ledger")
        io2 = io * sum(1 for x in outputs if x["bank"] == "VDDIO2")
        points.append(
            dict(
                id=label,
                core_ma=core,
                total_ma=sum(sum_ma.values()),
                ldo_w=power,
                heat_w=watts,
                mcu_source_ma=dict(inflow),
                mcu_return_ma=dict(outflow),
                io2_source_ma=io2,
                stress_margin_ma=dict(
                    sum_in=120 - sum(inflow.values()),
                    sum_out=120 - sum(outflow.values()),
                    max_pin=100 - max([*inflow.values(), *outflow.values()]),
                    io2_source=40 - io2,
                ),
                stress_only=label == "absolute_stress_only",
            )
        )
    require(not scenarios, "missing pressure scenarios")
    return dict(
        points=points,
        boot_contact=contact_window(upper_ohm(bom[div["top"]])) if div else None,
        absolute_hull_plus_external_ma=total,
        active_upper_ma=p["checks"]["actual_active_upper_ma"],
        actual_junction_c=None,
        signal_heat_partition=None,
        scope="ST DS9826 rev6 T21-25,29,30,39. Ground current, HSE startup and IO test currents are separate sensitivities. Absolute ratings do not qualify operating points. T24 370 mW applies at 85 C with valid junction conditions only.",
    )


def corner(coeff, banks, pairs):
    """Signed range of a voltage expression, with each LDO input tracking its output.

    Simultaneously vary source and return over all modeled ports, from zero
    to each group's current limit. The pressure envelope can include impossible
    splits. Record a minimizing assignment to enable independent replay.
    """
    upstream = {}
    gains = {}
    for b in banks:
        name = b["name"]
        a, g = b["source"]
        entries = [
            (coeff[pairs.index((a, p))] + coeff[pairs.index((g, r))], p, r)
            for p, r in product(b["feed"], b["returns"])
        ]
        gains[name] = (min(entries), max(entries))
        if b["net"] == "VIN":
            upstream[name] = b["current_a"]
    extrema = [0.0, 0.0]
    witness = []
    for b in banks:
        if b["net"] == "VIN":
            continue
        via = "input_external" if b["net"] == "VEXT" else "input"
        current = b["current_a"]
        upstream[via] -= current
        for j in (0, 1):
            gain, f, r = gains[b["name"]][j]
            v = float(gain + gains[via][j][0]) * current
            if (v < 0 and j == 0) or (v > 0 and j == 1):
                extrema[j] += v
                if j == 0:
                    witness.append(
                        dict(
                            domain=b["name"],
                            feed=f,
                            ground=r,
                            current_ma=current * 1000,
                            mv=v,
                        )
                    )
    for k, iq in upstream.items():
        same(iq, IQ * 1e-3, "unassigned input current")
        v = float(gains[k][0][0]) * iq
        if v < 0:
            witness.append(dict(domain=k + "_ground", current_ma=iq * 1000, mv=v))
        extrema[0] += min(0, v)
        extrema[1] += max(0, v)
    same(sum(x["mv"] for x in witness), extrema[0], "signed witness")
    return dict(interval_mv=extrema, minimum_witness=witness)


def signed_voltage(d, pairs, rows):
    p = d["supply_audit"]
    m = d["mux"]["controller"]
    reg = p["regulator_id"]

    def coeff(pos, neg):
        a, b = rows[pos], rows[neg]
        return [1000 * float(x - y) for x, y in zip(a, b, strict=True)]

    def relative(i, j):
        return coeff(pin(m, i), pin(m, j))

    channels = {
        f"VDDA_minus_{name}": relative(9, n)
        for name, n in (("VDD_1", 24), ("VDD_2", 48))
    }
    channels["VDD_1_minus_VDD_2"] = relative(24, 48)
    for i, j in combinations((8, 23, 35, 47), 2):
        channels[f"ground_{i}_{j}"] = relative(i, j)
    for name, (plus, minus) in PAIRS.items():
        left = coeff(pin(m, plus), pin(reg, 5))
        right = coeff(pin(m, minus), pin(reg, 2))
        channels["local_" + name] = [x - y for x, y in zip(left, right, strict=True)]
    index = {pair: j for j, pair in enumerate(pairs)}
    require(
        len(index) == len(pairs)
        and all(
            len(v) == len(pairs) and all(map(isfinite, v)) for v in channels.values()
        ),
        "transfer dimensions",
    )
    cases = []
    for c in [*p["cases"], p["case_envelope"]]:
        amp = [0.0] * len(index)
        for load in c["conditions"]["loads"]:
            for src, sink in zip(load["source"], load["sink"], strict=True):
                amp[index[src, sink]] += load["amps"]
        mv = {
            k: sum(a * b for a, b in zip(amp, co, strict=True))
            for k, co in channels.items()
        }
        operating = min(mv["VDDA_minus_VDD_1"], mv["VDDA_minus_VDD_2"])
        cases.append(
            dict(
                id=c["id"],
                terminal_difference_mv=mv,
                VDDA_margin_mv=operating,
                satisfies_T24_in_model=operating >= 0,
                VDD_over_VDDA_absolute_headroom_mv=400 + operating,
                largest_power_pin_difference_mv=abs(mv["VDD_1_minus_VDD_2"]),
                largest_ground_difference_mv=max(
                    abs(v) for k, v in mv.items() if k.startswith("ground_")
                ),
                local_supply_v={
                    k[6:]: [SLO + v * 0.001, SHI + v * 0.001]
                    for k, v in mv.items()
                    if k.startswith("local_")
                },
            )
        )
    bounds = {}
    for key in ("declared_domains", "domains"):
        banks = p[key]
        extrema = {name: corner(co, banks, pairs) for name, co in channels.items()}
        vdda = {k: v for k, v in extrema.items() if k.startswith("VDDA_minus")}
        least = min(x["interval_mv"][0] for x in vdda.values())
        spread = max(
            abs(x)
            for name, v in extrema.items()
            if name.startswith(("ground_", "VDD_1_minus"))
            for x in v["interval_mv"]
        )
        limits = {}
        for k in PAIRS:
            lo, hi = extrema["local_" + k]["interval_mv"]
            low, high = SLO + lo / 1000, SHI + hi / 1000
            limits[k] = dict(
                v=[low, high],
                meets_range_in_model=low >= (1.65 if k == "VDDIO2" else 2.0)
                and high <= 3.6,
            )
        bounds[key] = dict(
            VDDA_to_digital=vdda,
            minimum_VDDA_mv=least,
            largest_same_bank_spread_mv=spread,
            absolute_pin_screen=least >= -400 and spread <= 50,
            local_supplies=limits,
            ordering_proven_in_model=least >= 0,
        )
    return dict(
        cases=cases,
        bounds=bounds,
        cases_with_negative_VDDA_margin=[
            c["id"] for c in cases if c["VDDA_margin_mv"] < 0
        ],
        scope="Direct potential VDDA minus each VDD, not a subtraction of differently grounded local voltages. Table 24 requires nonnegative ordering. The Table 21 +400 mV abuse threshold is separate. VDDIO2 has its own range and cannot precede VDD. Linear DC at fixed copper temperature only. Over-inclusive split witnesses do not establish a reachable workload or mesh accuracy.",
        VDDIO2_sequence=None,
        VDDA_sequence=None,
        VBAT_leakage=None,
        ramp_us_per_v=None,
    )


def positive_transfer(d, pairs, rows, cases, pitch, refine):
    """Sweep only the two common digital pin pairs. Never change total current."""
    audit = d["supply_audit"]
    sample = one(
        (c for c in audit["cases"] if c["id"] == "declared_high"), "declared high"
    )
    point = one((c for c in cases if c["id"] == sample["id"]), "missing signed case")
    bank = one(
        (b for b in audit["declared_domains"] if b["name"] == "controller"),
        "MCU domain",
    )
    pads = audit["supply_groups"]["pairs"]
    require(
        set(pads) == set(PAIRS) and len(set(sum(pads.values(), []))) == 8,
        "distinct active terminal pairs required",
    )
    loads = sample["conditions"]["loads"]
    pair_roles = {tuple(pair): k for k, pair in pads.items()}
    local = {}
    for i, load in enumerate(loads):
        name = pair_roles.get(tuple(load["sink"]))
        if name:
            require(
                name not in local and list(load["source"]) == list(bank["source"]),
                "local pair assignment",
            )
            local[name] = i
    require(local.keys() == pads.keys(), "missing declared current pair")
    initial = {name: 1000 * loads[i]["amps"] for name, i in local.items()}
    total = sum(initial.values())
    require(
        all(isfinite(x) and x > 0 for x in initial.values())
        and abs(total - 10) < 1e-10
        and abs(total - bank["current_a"] * 1000) < 1e-10,
        "positive declared 10 mA",
    )
    a, b = "VDD_1", "VDD_2"
    index = {pair: i for i, pair in enumerate(pairs)}
    require(len(index) == len(pairs), "duplicate current columns")
    fixed = {
        i: load["amps"] * 1000
        for i, load in enumerate(loads)
        if i not in local.values()
    }
    in_scope = {a, b}

    def coefficient(peer, load):
        x, y = rows[pads["VDDA"][0]], rows[pads[peer][0]]
        indices = [index[p] for p in zip(load["source"], load["sink"], strict=True)]
        # Ground RHS orientation is already encoded in the transfer matrix.
        return 1000 * sum(float(x[j] - y[j]) for j in indices)

    def replay(assignment):
        require(
            all(isfinite(i) and i > 0 for i in assignment.values())
            and abs(sum(assignment.values()) - total) < 1e-10
            and all(assignment[k] == initial[k] for k in pads if k not in in_scope),
            "redistribution conservation",
        )
        terms = {**fixed, **{local[k]: v for k, v in assignment.items()}}
        require(len(terms) == len(loads), "missing load in redistribution")
        result = {
            k: sum(terms[i] * coefficient(k, load) for i, load in enumerate(loads))
            for k in (a, b)
        }
        require(all(isfinite(x) for x in result.values()), "nonfinite transfer witness")
        return result

    before = replay(initial)
    ports = {}
    for peer in (a, b):
        # Match the original signed result before attempting the alternate distribution.
        base = point["terminal_difference_mv"]["VDDA_minus_" + peer] * 1000.0
        require(abs(before[peer] - base) < 1e-7, "stale voltage or load")
        slope = coefficient(peer, loads[local[a]]) - coefficient(peer, loads[local[b]])
        crossing = -base / slope if slope != 0 else None
        if crossing is not None and not -initial[a] < crossing < initial[b]:
            crossing = None
        donor, receiver = (b, a) if slope < 0 else (a, b)
        witness = None
        if base < 0:
            witness = dict(shift_ma=0.0, ma=dict(initial), margins_uv=before)
            require(before[peer] < 0, "unstable baseline sign")
        elif crossing is not None:
            # Interior midpoint between exact equality and exhausting one pair.
            shift = (abs(crossing) + initial[donor]) / 2
            example = dict(initial)
            example[donor] -= shift
            example[receiver] += shift
            margins = replay(example)
            require(
                margins[peer] < 0
                and abs(margins[peer] - (base - shift * abs(slope))) < 1e-7,
                "negative witness not reproduced",
            )
            witness = dict(shift_ma=shift, ma=example, margins_uv=margins)
        ports[peer] = dict(
            baseline_uv=base,
            signed_slope_uv_per_ma=slope,
            signed_zero_crossing_ma=crossing,
            critical_shift_ma=0.0
            if base < 0
            else (abs(crossing) if crossing is not None else None),
            donor=donor if slope != 0 else None,
            receiver=receiver if slope != 0 else None,
            witness=witness,
        )
    return dict(
        case=sample["id"],
        pitch_um=pitch,
        refinement=refine,
        initial_ma=initial,
        total_ma=total,
        pairs=pads,
        ports=ports,
        negative_exists=any(v["witness"] is not None for v in ports.values()),
        actual_sharing_known=False,
        scope="A positive signed shift moves paired current from VDD_2 to VDD_1. "
        "The signed zero is reported only inside the open interval. Critical shift is a magnitude toward a negative margin, "
        "zero for an initially negative case. Witness currents are strictly positive and preserve all external loads, "
        "analog and IO2 currents. A linear fixed-temperature sensitivity, not evidence of actual chip sharing or thermal operation.",
    )


def audit(d, answer, *, transfer_hook=None, factors=None):
    if d["mux"]["mpn"] == "STM32F103C8T6":
        return (
            legacy.audit(d, answer)
            if answer
            else dict(
                load_and_materials=legacy.check(d),
                board=d["key"],
                qualified=False,
                measured=False,
            )
        )
    summary = check(d)
    issues = []
    demand = d["supply_audit"].get("demand")
    if summary["active_upper_ma"] is None:
        issues.append("active_current_not_guaranteed")
    if demand is None or any(
        r["scope"] == "ground_plus_enable_all_loads" and r["max_ma"] is None
        for r in demand["rails"]["VIN"]["branches"].values()
    ):
        issues.append("loaded_ground_current_unknown")
    if demand and demand["input_upper_ma"] is None:
        issues.append("input_current_not_guaranteed")
    if d["supply_audit"]["checks"]["full_rating_accuracy"] is not True:
        issues += [
            "effective_C_ESR_unknown",
            "regulator_enable_and_cap_test_conditions",
        ]
    # These require evidence bound to the final package and both matrices.
    # Keep them on the raw DC replay even if the regulator itself is qualified.
    issues += ["ramp_and_sequence_unknown", "package_heat_partition_unknown"]
    result = dict(
        board=d["key"],
        load_and_materials=summary,
        qualified=False,
        measured=False,
        production=False,
        unknown=issues,
        conflicts=[],
        scope="Independent terminal and DC-current audit. Thermal power bookkeeping only. No transient, package junction or hardware validation.",
    )
    if (contact := summary.get("boot_contact")) and not contact["voltage_screen"]:
        result["conflicts"].append(
            dict(id="BOOT0", reason="contact_open_circuit_voltage", evidence=contact)
        )
    for point in summary["points"]:
        if min(point["stress_margin_ma"].values()) < 0:
            result["conflicts"].append(
                dict(
                    id=point["id"],
                    reason="current_stress",
                    absolute_only=point["stress_only"],
                )
            )
    if answer is None:
        issues.append("terminal_potentials_not_solved")
        return result
    require(
        answer["board"] == d["key"] and answer["copper_c"] == 75,
        "copper temperature or board",
    )
    p = d["supply_audit"]
    pairs, rows, residual = legacy.transfer(answer, p["domains"], factors=factors)
    if transfer_hook is not None:
        transfer_hook(pairs, rows, residual)
    result.update(
        residual_a=residual,
        grid_um=answer["pitch_um"],
        refine=answer["plane_refinement"],
    )
    for name in ("domains", "declared_domains"):
        v = legacy.interval(
            p[name], pairs, rows, answer["domains"] if name == "domains" else None
        )
        result[name] = v
        if not v["loaded_screen"] or v["min_preload_ma"] < 1:
            result["conflicts"].append(
                dict(id=name, reason="dc_rail_envelope", margin_mv=v["margin_mv"])
            )
    result["terminal_voltage"] = term = signed_voltage(d, pairs, rows)
    term["declared_transfer"] = positive_transfer(
        d, pairs, rows, term["cases"], answer["pitch_um"], answer["plane_refinement"]
    )
    for c in term["cases"]:
        if not c["satisfies_T24_in_model"]:
            result["conflicts"].append(
                dict(
                    id=c["id"],
                    reason="sample_VDDA_below_VDD",
                    margin_mv=c["VDDA_margin_mv"],
                )
            )
    for k, b in term["bounds"].items():
        if not b["ordering_proven_in_model"]:
            issues.append(k + "_extreme_VDDA_ordering")
        if not b["absolute_pin_screen"] or any(
            not x["meets_range_in_model"] for x in b["local_supplies"].values()
        ):
            result["conflicts"].append(
                dict(id=k, reason="extended_pin_voltage_envelope")
            )
    return result


def faults(d):
    p = d["supply_audit"]
    io = next(i for i, q in enumerate(p["cases"]) if q["id"] == "io_hse_32_stress")
    rows = p["cases"][io]["conditions"]["loads"]
    changed = next(
        i
        for i, row in enumerate(rows)
        if row["sink"][0] in p["supply_groups"]["sink_samples"]
    )
    tests = [
        ("supply_audit.source.controller.ivdd_absolute_ma", 150),
        ("supply_audit.source.controller.pins.VDDIO2", 48),
        ("supply_audit.source.controller.analog_ua.1", 0),
        ("supply_audit.source.controller.max_vdd_over_vdda_absolute_mv", 50),
        ("supply_audit.supply_groups.outputs.0.bank", "unknown"),
        ("supply_audit.capacitors.vddio2_pair", False),
        ("supply_audit.domains.0.current_a", 0.150),
        ("supply_audit.declared_domains.0.returns.0", "missing"),
        ("supply_audit.checks.actual_active_upper_ma", 18.6),
        ("supply_audit.regulation.limits.loaded_ground_max_ua", 2000),
        ("supply_audit.regulation.limits.tolerance_load_ma", [0, 300]),
        ("supply_audit.case_envelope.load_ma", 1),
        (
            f"supply_audit.cases.{io}.conditions.loads.{changed}.sink.1",
            pin(d["mux"]["controller"], 8),
        ),
        (f"supply_audit.cases.{io}.conditions.loads.{changed}.amps", 0),
        (f"supply_audit.cases.{io}.regulator_w", 0),
    ]
    if (p.get("contacts") or {}).get("boot_divider"):
        tests.extend(
            [
                ("supply_audit.contacts.boot_divider.top_ohm.1", 0),
                ("supply_audit.contacts.boot_divider.bottom_ohm.0", 0),
                ("supply_audit.contacts.conditions.rated_v.0", 1),
                ("supply_audit.contacts.boot_divider.idle_ma", 0),
                ("supply_audit.contacts.boot_divider.held_ma", 0),
                ("supply_audit.contacts.boot_divider.idle_w.1", 0),
                ("supply_audit.contacts.boot_divider.closed_range_v.0", 0),
            ]
        )
    if "contact_open_v" in ((p.get("contacts") or {}).get("boot_divider") or {}):
        tests.extend(
            [
                ("supply_audit.contacts.boot_divider.contact_open_v.0", 0),
                ("supply_audit.contacts.boot_divider.min_margin_v", -1),
            ]
        )
    if "choices" in ((p.get("contacts") or {}).get("conditions") or {}).get(
        "divider_option", {}
    ) and (p.get("contacts") or {}).get("boot_divider"):
        n = next(i for i, r in enumerate(d["changes"]) if is_divider_trace(r))
        tests.extend(
            [
                (f"changes.{n}.selected", "unknown"),
                (f"changes.{n}.candidates.0.margin_v", 1234),
            ]
        )
    if "accuracy" in p:
        tests.extend(
            [
                (
                    "supply_audit.checks.full_rating_accuracy",
                    None if p["checks"]["full_rating_accuracy"] is True else True,
                ),
                ("supply_audit.accuracy.schema", "unreviewed"),
            ]
        )
    for path, new in tests:
        x = deepcopy(d)
        obj = x
        parts = path.split(".")
        for name in parts[:-1]:
            obj = obj[int(name)] if isinstance(obj, list) else obj[name]
        key = int(parts[-1]) if isinstance(obj, list) else parts[-1]
        require(obj[key] != new, "ineffective fault")
        obj[key] = new
        x["physical"]["cases"] = deepcopy(x["supply_audit"]["cases"])
        try:
            check(x)
        except (KeyError, ValueError, TypeError):
            continue
        raise ValueError("mutation accepted " + path)
    return [path for path, _ in tests]


def verify_saved(d, answer, path):
    # Rail keys identify the board. Different routes can use the same key.
    # Require the generating request and the paired request/answer hashes.
    request = (path.parent / "request.json").read_bytes()
    receipt = json.loads((path.parent / "report.json").read_bytes())
    require(
        sha256(request).hexdigest() == receipt["request_sha256"]
        and sha256(answer).hexdigest() == receipt["matrix_sha256"],
        "matrix receipt mismatch",
    )
    q = json.loads(request)
    require(
        q["op"] == "rail_envelope"
        and q["board"] == d["board"]
        and q["routes"] == d["routes"]
        and q["domains"] == d["supply_audit"]["domains"]
        and q["copper_c"] == 75
        and q["detail"]
        and q["matrices"],
        "unrelated rail request",
    )
    return sha256(request).hexdigest()


def main():
    a = ArgumentParser()
    a.add_argument("--source", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--pitch", type=int, default=500)
    actions = a.add_mutually_exclusive_group()
    actions.add_argument("--exe", type=Path)
    actions.add_argument("--answer", type=Path)
    opt = a.parse_args()
    raw = opt.source.read_bytes()
    d = json.loads(raw)
    summary = audit(d, None)
    if opt.exe:
        q = dict(
            op="rail_envelope",
            board=d["board"],
            routes=d["routes"],
            domains=d["supply_audit"]["domains"],
            copper_c=75.0,
            max_drop_fraction=0.015,
            pitch_um=opt.pitch,
            plane_refinement=4,
            contact_refine_max=5,
            detail=True,
            matrices=True,
        )
        answer = subprocess.run(
            [str(opt.exe.resolve()), "hdi", "-"],
            input=json.dumps(q).encode(),
            stdout=subprocess.PIPE,
            check=True,
            timeout=240,
        ).stdout
    elif opt.answer:
        answer = opt.answer.read_bytes()
        if d["mux"]["mpn"] == F0:
            request_hash = verify_saved(d, answer, opt.answer)
    else:
        answer = None
    if answer is not None:
        summary = audit(d, json.loads(answer))
        summary["matrix_sha256"] = sha256(answer).hexdigest()
        if d["mux"]["mpn"] == F0:
            summary["request_sha256"] = (
                request_hash
                if opt.answer
                else sha256(json.dumps(q).encode()).hexdigest()
            )
            summary["routes_sha256"] = d["timing"]["routes_sha256"]
    if d["mux"]["mpn"] == F0:
        summary["faults"] = faults(d)
    summary["source_sha256"] = sha256(raw).hexdigest()
    payload = json.dumps(summary, indent=2, allow_nan=False)
    with opt.out.open("x", encoding="utf8") as f:
        f.write(payload + "\n")
    print(
        json.dumps(
            dict(
                board=d["key"],
                matrix=answer is not None,
                conflicts=summary.get("conflicts"),
                qualified=False,
            )
        )
    )


if __name__ == "__main__":
    main()
