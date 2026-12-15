"""Static contact and serial-port limits for a fitted F072 assembly. No firmware or hardware."""

from argparse import ArgumentParser
from copy import deepcopy
from itertools import product
from pathlib import Path
import json
from math import log

from clock_feedback_053 import (
    FAMILY,
    catalogs,
    equal,
    need,
    one,
    packet,
    reconstruction,
    substitution,
    wire,
)

SUPPLY = (3.201, 3.399)
REF = 0.050
PULL = "CRCW08052K20FKEA"
LIMIT = "CRCW0805330RFKEA"
BUTTON = "B3U-1000P"
CAP = "C2012X7R2A104K125AA"


def baud(clock, ppm, rate):
    need(0 <= ppm < 1e6 and rate > 0, "UART range")
    # RM0091 27.5.4–27.5.5 and Tables 107-108. PCLK, 8-N-1, OVER8=0, ONEBIT=0.
    actual_div = clock / rate
    need(16 <= actual_div <= 65535, "BRR range")
    choices = sorted(set([int(actual_div), min(int(actual_div) + 1, 65535)]))
    div = min(choices, key=lambda x: abs(clock / x - rate))
    nominal = clock / div
    quant = abs(nominal / rate - 1)
    tol = 0.0333 if div % 16 else 0.0375
    span = ppm * 1e-6
    # Additional cross term to include clock error on the quantized rate.
    local = quant + span * (1 + quant)
    return dict(
        requested_baud=rate,
        divisor=div,
        local_ppm=ppm,
        quantization_ppm=quant * 1e6,
        nominal_baud=nominal,
        clock_source="PCLK",
        rates=[nominal * (1 - span), nominal * (1 + span)],
        receiver_tolerance_pct=tol * 100,
        peer_plus_line_budget_strictly_less_pct=100 * (tol - local),
        remaining_for_line_if_peer_error_1pct=100 * (tol - local - 0.01),
        wakeup=False,
        peer_validated=False,
    )


def ports(d, rate):
    m = d["mux"]
    chip = m["controller"]
    t = d["timing"]
    profile = t["contract"]["clock_tree"]["selected"]
    need(profile["hclk_hz"] == profile["pclk_hz"] == 32000000, "PCLK")
    ppm = t["contract"]["positive_ppm"]
    groups = []
    need(
        {z["unit"] for z in m["selected"] if z["unit"].startswith("USART")}
        == {"USART1", "USART2"},
        "two UARTs",
    )
    for row in m["selected"]:
        unit = row["unit"]
        if unit not in ["USART1", "USART2", "SWD"]:
            continue
        is_debug = unit == "SWD"
        pads = []
        for key in ("SWDIO", "SWCLK") if is_debug else ("TX", "RX"):
            a = row["assignments"][key]
            net = a["net"]
            need(
                a["role"]
                == {"TX": "output", "RX": "input", "SWDIO": "io", "SWCLK": "input"}[
                    key
                ],
                "pin direction",
            )
            port = f"{row['header']}.{a['header_pin']}"
            need(
                sorted(d["schematic"]["nets"][net])
                == sorted([port, f"{chip}.{a['pad']}"]),
                "receiver conflict",
            )
            head = one(x for x in d["board"]["parts"] if x["id"] == row["header"])
            need(
                head["bind"][str(a["header_pin"])] == net
                and d["board"]["ground"] in head["bind"].values(),
                "connector",
            )
            need(
                a["pin"]
                == {
                    12: "PA2",
                    13: "PA3",
                    30: "PA9",
                    31: "PA10",
                    34: "PA13",
                    37: "PA14",
                    42: "PB6",
                    43: "PB7",
                }[a["pad"]],
                "pad function",
            )
            need(head["mpn"] == d["schematic"]["bom"][head["id"]], "connector BOM")
            ohm = wire(d, net, 75)
            # Assumed reciprocal CMOS levels at a common 8mA test point.
            lo, hi = SUPPLY
            fall = 0.4 + REF + 0.008 * ohm
            rise = lo - 0.4 - REF - 0.008 * ohm
            min_low = 0.3 * lo - fall
            min_high = rise - 0.7 * hi
            pads.append(
                dict(
                    name=key,
                    silicon=a["pin"],
                    connector=port,
                    series_ohm=ohm,
                    host_io_domain="VDDIO2" if a["pad"] in (30, 31, 34, 37) else "VDD",
                    io_kind="TTa"
                    if a["pad"] in (12, 13)
                    else ("FTf" if a["pad"] in (42, 43) else "FT"),
                    supply_validity_sensitivity_v=lo + 0.3 - (hi + REF),
                    reset_internal_bias={"SWDIO": "up", "SWCLK": "down"}.get(key),
                    opposing_bias_sensitivity_ma=1e3 * (hi + REF) / 25000
                    if is_debug
                    else None,
                    direction=a["role"],
                    received_low_max_v=fall,
                    received_high_min_v=rise,
                    low_margin_v=min_low,
                    high_margin_v=min_high,
                    static_levels_possible=min(min_low, min_high) > 0,
                )
            )
        groups.append(
            dict(
                unit=unit,
                terminals=pads,
                clock_model=None if is_debug else baud(profile["pclk_hz"], ppm, rate),
            )
        )
    need(len(groups) == 3, "SWD and UART count")
    return dict(
        interfaces=groups,
        ground_difference_assumed_v=REF,
        peer="Unspecified. Sensitivity uses reciprocal CMOS 0.3/0.7 thresholds, VOL and VDD-VOH <=0.4V at up to 8mA, independent 3.3V +-3% rails. No external bias drivers. The SWD internal bias sensitivity is included in the 8mA connector limit; the equivalent resistor is specified only at the opposite rail.",
        timing="8-N-1, 16x, 3-sample, steady stream, awake. Tables 107-108 may differ for an exact idle frame. The chosen baud is a sensitivity, not a condition from the brief.",
        unresolved=[
            "Peer output and receiver limits, rail quality and absolute ratings are unknown. Static 8mA is a port test, not the operating load of every interface.",
            "ES0223 2.12.8 short low glitch in the latter half of the stop bit can corrupt reception. No channel noise or slew assurance.",
            "ES0223 2.12.2 early transmitter disable and simultaneous system service are unverified.",
            "SWD clock, bias load, startup, level and reset driving conditions require debugger details.",
        ],
        physical_validation=None,
    )


TOL = (0.99 * 0.9945, 1.01 * 1.0055)
UP = "CRCW080510K0FKEA"
DOWN = "CRCW08051K80FKEA"


def resistance(ohms, copper=0.0):
    return (ohms * TOL[0], ohms * TOL[1] + copper)


def interval(samples):
    return [min(samples), max(samples)]


def evaluate(boot, bottom, top=0, extra_leads=0, direct=False):
    """MCU ground fixed at zero. Bound contact and bias taps independently."""
    need(boot or not top, "reset topology")
    powers = (SUPPLY[0] - REF, SUPPLY[1] + REF)
    grounds = (-REF, REF)
    # Series plus contact resistance includes lead allowance of one ohm.
    corners = product(
        resistance(bottom, extra_leads),
        (0.0, 1.1) if direct else resistance(330, 1.1),
        resistance(top, extra_leads) if top else (None,),
        (25000, 55000) if not boot else (None,),
        SUPPLY,
        grounds if boot else powers,
        powers if boot else grounds,
        powers if top else (0,),
        (-1e-6, 1e-6),
    )
    states = {True: [], False: []}
    recover = []
    press = []
    sources = []
    gap = []
    currents = []
    idle_ma = []
    held_ma = []
    upper_held = []
    lower_idle = []
    lower_held = []
    for rp, rs, rt, rint, vdd, sense, supply, vs, leak in corners:
        gp = 1 / rp
        gi = 1 / rint if rint else 0
        gs = 1 / rs if rs else None
        gt = 1 / rt if rt else 0
        # KCL at MCU input. Internal pull on VDD for NRST only.
        current = sense * gp + vdd * gi + vs * gt + leak
        free = current / (gp + gi + gt)
        path_current = (supply * (gp + gi + gt) - current) / (1 + rs * (gp + gi + gt))
        closed = supply - rs * path_current
        sources.append((supply - sense) if boot else (sense - supply))
        gap.append((supply - free) if boot else (free - supply))
        vil = 0.3 * vdd + (-0.3 if boot else 0.07)
        vih = 0.2 * vdd + 0.95 if boot else 0.445 * vdd + 0.398
        vmin, vmax = (0, 5.5) if boot else (-0.3, vdd + 0.3)
        for down, value in [(True, closed), (False, free)]:
            kcl = (value - sense) * gp + (value - vdd) * gi + (value - vs) * gt - leak
            if down:
                kcl -= path_current
            need(abs(kcl) < 1e-14, "KCL")
            logic = value - vih if boot == down else vil - value
            states[down].append((value, logic, min(value - vmin, vmax - value)))
        currents.append(1000 * abs(path_current))
        if boot:
            upper_held.append(1000 * (vs - closed) * gt)
            lower_idle.append(1000 * (free - sense) * gp)
            lower_held.append(1000 * (closed - sense) * gp)
            idle_ma.append(1000 * (vs - free) * gt)
            held_ma.append(1000 * (path_current + (vs - closed) * gt))
        elif closed < vil < vih < free:
            press.append(
                log((free - closed) / (vil - closed)) * 1e-7 / (gp + gi + gs)
                if rs
                else 0.0
            )
            recover.append(log((free - closed) / (free - vih)) * 1e-7 / (gp + gi))

    def limits(samples):
        x, y, z = zip(*samples)
        return dict(
            interval_v=interval(x),
            min_threshold_margin_v=min(y),
            min_operating_margin_v=min(z),
        )

    mc = min(min(y, z) for state in states.values() for _, y, z in state)
    return dict(
        checked_corners=len(currents),
        bias_ohm=bottom,
        added_pullup_ohm=top or None,
        extra_allowance_per_bias_ohm=extra_leads,
        closed=limits(states[True]),
        open=limits(states[False]),
        direct=direct,
        supply_excitation_v=interval(sources),
        open_contact_v=interval(gap),
        supply_voltage_screen=min(sources) >= 3 and max(sources) <= 12,
        contact_voltage_screen=min(gap) >= 3 and max(gap) <= 12,
        contact_ma=interval(currents),
        input_voltage_screen=mc >= 0,
        contact_resistive_current_screen=min(currents) >= 1 and max(currents) <= 50,
        upper_held_ma=interval(upper_held) if boot else None,
        lower_idle_ma=interval(lower_idle) if boot else None,
        lower_held_ma=interval(lower_held) if boot else None,
        supply_idle_ma=interval(idle_ma) if boot else None,
        supply_held_ma=interval(held_ma) if boot else None,
        reset_press_until_vil_us=max(press) * 1e6
        if len(press) == len(currents)
        else None,
        reset_release_until_vih_us=max(recover) * 1e6
        if len(recover) == len(currents)
        else None,
        pulse_after_low_min_ns=None if boot else 300,
    )


def divider_proof(x):
    def power(name, r):
        return (x[name][-1] * 1e-3) ** 2 * r

    rlow = resistance(1800)
    rhigh = resistance(x["added_pullup_ohm"])
    rs = resistance(330)
    top = x["supply_idle_ma"]
    linked = x["upper_held_ma"]
    branch = x["contact_ma"]
    return dict(
        top_ohm=rhigh,
        bottom_ohm=rlow,
        idle_range_v=x["open"]["interval_v"],
        closed_range_v=x["closed"]["interval_v"],
        switch_ma=branch,
        top_closed_ma=linked,
        top_idle_ma=top,
        idle_ma=top[-1],
        held_ma=linked[-1] + branch[-1],
        idle_w=[
            power("supply_idle_ma", rhigh[-1]),
            power("lower_idle_ma", rlow[-1]),
            0.0,
        ],
        held_w=[
            power("upper_held_ma", rhigh[-1]),
            power("lower_held_ma", rlow[-1]),
            power("contact_ma", rs[-1]),
        ],
        screen=x["input_voltage_screen"] and x["contact_resistive_current_screen"],
    )


def cross_divider(info, x):
    r = info["boot_divider"]
    terms = divider_proof(x)
    if "contact_open_v" in r or "min_margin_v" in r or x["added_pullup_ohm"] != 10000:
        terms["contact_open_v"] = x["open_contact_v"]
        terms["min_margin_v"] = min(
            x["open_contact_v"][0] - 3, x["open"]["interval_v"][0]
        )
        terms["screen"] = terms["screen"] and x["contact_voltage_screen"]
    for n, z in terms.items():
        if isinstance(z, (list, tuple)):
            for a, b in zip(z, r[n], strict=True):
                need(abs(a - b) < 1e-10, "divider " + n)
        elif isinstance(z, bool):
            need(r[n] is z, "voltage envelope")
        else:
            equal(z, r[n])
    equal(info["boot_high_v"], r["closed_range_v"][0])
    equal(info["boot_low_v"], r["idle_range_v"][1])
    equal(info["boot_threshold_high_v"], SUPPLY[1] * 0.2 + 0.95)
    equal(info["boot_threshold_low_v"], SUPPLY[0] * 0.3 - 0.3)
    equal(info["boot_closed_max_ma"], r["switch_ma"][1])
    equal(info["initial_ma"], 1e3 * (SUPPLY[1] + 2 * REF) / resistance(330)[0])
    need(
        info["boot_reference"]["input_floor_verified"] is False,
        "unsupported voltage guarantee",
    )
    return terms


def compare_contacts():
    rows = [
        evaluate(True, p, t, 1) for p, t in [(2200, 0), (2200, 10000), (1800, 10000)]
    ]
    need(
        [x["input_voltage_screen"] for x in rows] == [False, False, True],
        "BOOT0 controls",
    )
    return dict(
        counterfactuals=rows,
        reset=evaluate(False, 2200, 0, 1),
        assumption="Not fitted evidence. 1 ohm per bias leg, independent local tap voltages.",
    )


OMRON = "https://omronfs.omron.com/en_US/ecb/products/pdf/en-b3u.pdf"


def direct_contacts(d):
    spec = d["supply_audit"]["source"]["controller"]["contacts"]
    need(
        spec["nrst_ohm"] == [25000, 55000]
        and spec["nrst_low"] == [0.3, 0.07]
        and spec["nrst_high"] == [0.445, 0.398],
        "NRST thresholds",
    )
    need(
        spec["boot_leak_ua"] == 1
        and spec["boot_vil"] == [0.3, -0.3]
        and spec["boot_vih"] == [0.2, 0.95],
        "BOOT thresholds",
    )
    objs = {p["id"]: p for p in d["board"]["parts"]}
    u = objs[d["mux"]["controller"]]
    rail = u["bind"]["24"]
    g = d["board"]["ground"]
    rows = []
    for pin in ("7", "44"):
        boot = pin == "44"
        net = u["bind"][pin]
        terms = d["schematic"]["nets"][net]
        group = []
        for term in terms:
            ref, pad = term.split(".")
            obj = objs[ref]
            need(
                obj["bind"][pad] == net and obj["mpn"] == d["schematic"]["bom"][ref],
                "control terminal",
            )
            group.append(obj)

        def branch(mpn, node):
            part = one(x for x in group if x["mpn"] == mpn)
            need(sorted(part["bind"].values()) == sorted([net, node]), "direct branch")
            return part["id"]

        bias = branch(UP, g if boot else rail)
        sw = branch(BUTTON, rail if boot else g)
        expected = [u["id"], bias, sw]
        if not boot:
            header = one(
                x["header"] for x in d["mux"]["selected"] if x["unit"] == "SWD"
            )
            expected.extend([branch(CAP, g), header])
        need(
            sorted(x["id"] for x in group) == sorted(expected),
            "direct contact topology",
        )
        line = wire(d, net, 75)
        need(line <= 1, "trace allowance")
        rows.append(
            dict(
                pin=pin,
                net=net,
                bias=bias,
                switch=sw,
                path_ohm=line,
                nominal_leads=evaluate(boot, 10000, direct=True),
                bias_copper_pressure=evaluate(boot, 10000, extra_leads=1, direct=True),
            )
        )
    return dict(
        states=rows,
        source=OMRON,
        qualified=False,
        topology="direct",
        scope="No native contact record. Independent analysis on verified direct wiring. 0–1.1 ohm closed contact plus wire. 0–1 ohm per bias trace.",
        unresolved=[
            "No series limiting of 100 nF discharge. No lower bound on impedance or capacitive contact rating.",
            "No lifetime, switch temperature, activation time, supply ramp or boot option evidence.",
        ],
    )


def options(lib):
    cards = json.loads((lib / "analog/parts.json").read_bytes())["parts"]
    out = {UP: 10000}
    for name, item in cards.items():
        r = item.get("parameters", {}).get("r_ohm", 0)
        if not (39000 <= r <= 91000 and name.startswith("CRCW0805")):
            continue
        need(
            item["maker"] == "Vishay"
            and item["package"] == "0805"
            and name == f"CRCW0805{r // 1000:02d}K0FKEA"
            and r % 1000 == 0,
            "order string",
        )
        need(
            item["parameters"]["tolerance_pct"] == 1
            and item["parameters"]["tcr_ppm_per_k"] == 100,
            "bias accuracy",
        )
        out[name] = r
    need(len(out) > 1, "no alternatives")
    return out


def alternatives(m):
    result = []
    for name, value in sorted(m.items(), key=lambda x: x[1]):

        def row_extra(extra):
            v = evaluate(True, 1800, value, extra)
            floor = v["open"]["interval_v"][0]
            load = v["open_contact_v"][0] - 3
            return dict(
                open_v=v["open"]["interval_v"],
                excitation_v=v["supply_excitation_v"],
                gap_v=v["open_contact_v"],
                current_ma=v["contact_ma"],
                full_margin_v=min(floor, load),
                limits=all(
                    v[key]
                    for key in (
                        "supply_voltage_screen",
                        "contact_voltage_screen",
                        "input_voltage_screen",
                        "contact_resistive_current_screen",
                    )
                ),
            )

        result.append(
            dict(
                top=name, bottom=DOWN, nominal_bias=row_extra(0), added_ohm=row_extra(1)
            )
        )
    return dict(
        sweep=result,
        source=OMRON,
        locator="p.1 resistive load 1-50 mA, 3-12 VDC. Minimum applicable load 10 uA at 1 V is reference only.",
        scope="100 mV maximum differential between reference taps. Supply excitation and open-circuit contact voltage are separately reported. No assurance of non-resistive operation.",
        assembly_swap=[
            dict(
                top=t,
                bottom=b,
                idle_v=evaluate(True, b, t, 1)["open"]["interval_v"],
                supply_ma=evaluate(True, b, t, 1)["supply_idle_ma"],
            )
            for t, b in ((10000, 1800), (1800, 10000))
        ],
        boot="RM0091 Table 3 and pp73,78. F072 uses BOOT0 pin on fourth rising SYSCLK after reset. Low selects main flash, high selects system memory for nBOOT1=1 or SRAM for nBOOT1=0. Option, stability and startup transient unknown.",
    )


def contacts(d, choices=None):
    if "contacts" not in d["supply_audit"]:
        return direct_contacts(d)
    choices = choices or {UP: 10000}
    info = d["supply_audit"]["contacts"]
    spec = info["conditions"]
    need(
        spec["bias"] == PULL and spec["series"] == LIMIT and spec["mpn"] == BUTTON,
        "contact BOM",
    )
    need(
        spec["nrst_ohm"] == [25000, 55000]
        and spec["nrst_low"] == [0.3, 0.07]
        and spec["nrst_high"] == [0.445, 0.398],
        "NRST thresholds",
    )
    need(
        spec["boot_vil"] == [0.3, -0.3] and spec["boot_vih"] == [0.2, 0.95],
        "BOOT thresholds",
    )
    need(
        info["signal_allowance_ohm"] == 1
        and info["reference_allowance_mv"] == 50
        and info["extra_assumed_leak_ua"] == 1,
        "contact assumptions",
    )
    need(
        spec["rated_v"] == [3, 12]
        and spec["rated_ma"] == [1, 50]
        and spec["source"] == OMRON,
        "Omron rating",
    )
    need(spec["boot_leak_ua"] == 1, "boot leakage")
    need(
        spec["r_initial_max_ohm"] == 0.1
        and spec["bounce_ms"] == 5
        and spec["rated_ambient_c"] == [-25, 70],
        "switch limits",
    )
    objs = {p["id"]: p for p in d["board"]["parts"]}
    u = objs[d["mux"]["controller"]]
    rail = u["bind"]["24"]
    g = d["board"]["ground"]

    def component(net, mpn):
        p = one(
            x for x in objs.values() if net in x["bind"].values() and x["mpn"] == mpn
        )
        need(d["schematic"]["bom"][p["id"]] == mpn and len(p["bind"]) == 2, "part")
        for pad, v in p["bind"].items():
            need(p["id"] + "." + pad in d["schematic"]["nets"][v], "terminal")
        return p, one(v for v in p["bind"].values() if v != net)

    dc = []
    tol = TOL
    for value, key in [(2200, "bias_range_ohm"), (330, "series_range_ohm")]:
        for k, v in zip(tol, info[key], strict=True):
            equal(value * k, v)
    divider = info.get("boot_divider")
    # Read the topology at physical pins. A missing bias path, new parallel
    # connection or unused debug reset breaks the nodal assumptions.
    for pin in ("7", "44"):
        boot = pin == "44"
        net = u["bind"][pin]
        active = boot and divider is not None
        a, other = component(net, DOWN if active else PULL)
        b, leg = component(net, LIMIT)
        sw, common = component(leg, BUTTON)
        need([other, common] == ([g, rail] if boot else [rail, g]), "control polarity")
        match = one(t for t in info["legs"] if t["net"] == net)
        need(
            [match[k] for k in ("bias", "series", "switch", "leg")]
            == [a["id"], b["id"], sw["id"], leg],
            "control identity",
        )
        allow = {u["id"], a["id"], b["id"]}
        if active:
            upper = objs[divider["top"]]["mpn"]
            c, s = component(net, upper)
            need(upper in choices, "divider rating")
            need(
                s == rail and [divider["bottom"], divider["top"]] == [a["id"], c["id"]],
                "bias tap",
            )
            allow.add(c["id"])
        if not boot:
            c, s = component(net, CAP)
            need(s == g, "reset capacitor")
            allow.add(c["id"])
            debug = one(x["header"] for x in d["mux"]["selected"] if x["unit"] == "SWD")
            allow.add(debug)

        def netset(n, devices):
            pins = d["schematic"]["nets"][n]
            need(
                len(pins) == len(devices)
                and {p.split(".")[0] for p in pins} == devices,
                "contact topology",
            )
            for p in pins:
                obj, pad = p.split(".")
                need(objs[obj]["bind"][pad] == n, "terminal mismatch")

        netset(net, allow)
        netset(leg, {b["id"], sw["id"]})
        route = wire(d, net, 75) + wire(d, leg, 75)
        need(route <= 1, "contact copper above model allowance")
        values = (boot, 1800 if active else 2200, choices[upper] if active else 0)
        normal = evaluate(*values)
        pressure = evaluate(*values, extra_leads=1)
        dc.append(
            dict(
                pin=pin,
                net=net,
                reference=match,
                path_ohm=route,
                nominal_leads=normal,
                bias_copper_pressure=pressure,
            )
        )
    validated = cross_divider(info, dc[1]["nominal_leads"]) if divider else None
    return dict(
        boot_envelope=validated,
        states=dc,
        reference_difference_assumed_v=REF,
        extra_leakage_assumed_ua=1,
        contact_bounce_max_ms=5,
        choices=compare_contacts(),
        scope="Voltage taps at each rail vary independently by 50mV. Limit signal path to 1 ohm plus 0.1 ohm initial switch, then perturb each external bias leg separately by 1 ohm. Copper estimates at 75 C exclude solder and component leads.",
        unresolved=[
            "BOOT0 table 24 minimum input is 0 V. Signed ground shifts need verification.",
            "Switch ambient must not exceed 70 C. No local switch temperature or humidity evidence.",
            "NRST response uses 100 nF nominal, internal pull characterized only at VSS and no active debugger.",
            "No established switch dwell, boot option, bounce, capacitive life or power-up timing.",
        ],
        qualified=False,
    )


def reselect(d, choices):
    info = d["supply_audit"].get("contacts") or {}
    spec = info.get("conditions", {}).get("divider_option", {})
    divider = info.get("boot_divider")
    if not divider or "choices" not in spec:
        return None
    lanes = spec["choices"] + [spec["top"]]
    need(
        set(lanes) == set(choices) and len(lanes) == len(choices),
        "incomplete divider library",
    )
    selected = d["schematic"]["bom"][divider["top"]]
    logs = [
        x
        for x in d["changes"]
        if isinstance(x, dict)
        and isinstance(x.get("candidates"), list)
        and any("contact_open_v" in v for v in x["candidates"])
    ]
    rows = []
    if logs:
        log = one(logs)
        need(log["selected"] == selected, "selected BOM")
        need([r["mpn"] for r in log["candidates"]] == lanes, "candidate ordering")
    for name in lanes:
        v = evaluate(True, 1800, choices[name])
        floor = v["open"]["interval_v"][0]
        margin = min(floor, v["open_contact_v"][0] - 3.0)
        ok = all(
            v[key]
            for key in (
                "supply_voltage_screen",
                "contact_voltage_screen",
                "input_voltage_screen",
                "contact_resistive_current_screen",
            )
        )
        if logs:
            raw = one(x for x in log["candidates"] if x["mpn"] == name)
            need(raw["static_ok"] is ok, "candidate feasibility")
            equal(raw["margin_v"], margin)
            for label, expected in [
                ("idle_v", v["open"]["interval_v"]),
                ("contact_open_v", v["open_contact_v"]),
            ]:
                for x, y in zip(raw[label], expected, strict=True):
                    equal(x, y)
        if ok:
            rows.append((margin, name))
    best = max(rows, key=lambda x: x[0]) if rows else (None, None)
    if logs:
        need(best[1] == selected, "suboptimal divider")
    return dict(
        verified_log=bool(logs),
        tested=len(lanes),
        passed=len(rows),
        best=best[1],
        margin_v=best[0],
        installed=selected,
    )


def grade(contacts, ports):
    # A static failure takes precedence over missing dynamic evidence.
    keys = (
        "supply_voltage_screen",
        "contact_voltage_screen",
        "input_voltage_screen",
        "contact_resistive_current_screen",
    )
    checks = [
        row[case][k]
        for row in contacts["states"]
        for case in ("nominal_leads", "bias_copper_pressure")
        for k in keys
    ]
    if any(x is False for x in checks):
        return "FAIL"
    if (
        contacts["unresolved"]
        or ports["unresolved"]
        or contacts.get("qualified") is not True
        or len(checks) != 16
        or any(x is not True for x in checks)
    ):
        return "UNKNOWN"
    groups = ports["interfaces"]
    if {x["unit"] for x in groups} != {"SWD", "USART1", "USART2"} or len(groups) != 3:
        return "UNKNOWN"
    if any(
        len(x["terminals"]) != 2
        or any(y.get("static_levels_possible") is not True for y in x["terminals"])
        or (
            x["unit"] != "SWD"
            and (x.get("clock_model") or {}).get("peer_validated") is not True
        )
        for x in groups
    ):
        return "UNKNOWN"
    return "PASS"


def check(d, books, rate, choices):
    substitution(d, books)
    reconstruction(d, books)
    need(
        not d["supply_audit"].get("contacts", {}).get("qualified", False),
        "contact qualification",
    )
    sw = contacts(d, choices)
    serial = ports(d, rate)
    return dict(
        contacts=sw,
        ports=serial,
        search=reselect(d, choices),
        qualification=grade(sw, serial),
        measured=False,
        production=False,
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    books = catalogs(args.library, None)
    d, proof = packet(args.package)
    choices = options(args.library)
    out = check(d, books, args.baud, choices)
    out["alternatives"] = alternatives(choices)
    fitted = "contacts" in d["supply_audit"]
    out.update(
        inputs=proof,
        mpn=FAMILY,
        source=books[0]["sources"],
        locators=[
            "DS9826 T14 note 4, T24,53,54,56 and Fig25",
            "RM0091 p54,133,716-719",
            d["supply_audit"]["contacts"]["conditions"]["source"] if fitted else OMRON,
        ],
    )
    if args.mutate:
        failed = {}
        probes = (
            {
                **(
                    {
                        "power": lambda x: x["supply_audit"]["contacts"][
                            "boot_divider"
                        ].update(held_ma=0),
                        "unsafe_idle": lambda x: x["supply_audit"]["contacts"][
                            "boot_divider"
                        ].update(idle_range_v=[-0.05, 0.65]),
                        "heat": lambda x: x["supply_audit"]["contacts"][
                            "boot_divider"
                        ].update(held_w=[0, 0, 0]),
                    }
                    if d["supply_audit"]["contacts"].get("boot_divider")
                    else {}
                ),
                **(
                    {
                        "contact_min": lambda x: x["supply_audit"]["contacts"][
                            "boot_divider"
                        ].update(contact_open_v=[0, 0]),
                        "margin": lambda x: x["supply_audit"]["contacts"][
                            "boot_divider"
                        ].update(min_margin_v=1.0),
                    }
                    if "contact_open_v"
                    in (d["supply_audit"]["contacts"].get("boot_divider") or {})
                    else {}
                ),
                "rating": lambda x: x["supply_audit"]["contacts"]["conditions"].update(
                    rated_v=[1, 12]
                ),
                **(
                    {
                        "partial": lambda x: x["supply_audit"]["contacts"][
                            "conditions"
                        ]["divider_option"]["choices"].pop()
                    }
                    if out.get("search")
                    else {}
                ),
                **(
                    {
                        "rank": lambda x: one(
                            v
                            for v in x["changes"]
                            if any(
                                "contact_open_v" in row
                                for row in v.get("candidates", [])
                            )
                        )["candidates"][0].update(margin_v=1.0)
                    }
                    if (out.get("search") or {}).get("verified_log")
                    else {}
                ),
                "boot_fit": lambda x: x["supply_audit"]["contacts"].update(
                    boot_divider=None
                    if x["supply_audit"]["contacts"].get("boot_divider")
                    else {}
                ),
                "serial_role": lambda x: one(
                    m for m in x["mux"]["selected"] if m["unit"] == "USART1"
                )["assignments"]["TX"].update(role="input"),
                "boot": lambda x: x["supply_audit"]["contacts"]["conditions"].update(
                    boot_vih=[0.3, 0]
                ),
                "reset": lambda x: x["supply_audit"]["contacts"]["conditions"].update(
                    nrst_low=[0.3, 0]
                ),
                "leak": lambda x: x["supply_audit"]["contacts"].update(
                    extra_assumed_leak_ua=0
                ),
                "reference": lambda x: x["supply_audit"]["contacts"].update(
                    reference_allowance_mv=0
                ),
                "uart": lambda x: x["mux"].update(
                    selected=[z for z in x["mux"]["selected"] if z["unit"] != "USART2"]
                ),
                "clock": lambda x: x["timing"]["contract"]["clock_tree"][
                    "selected"
                ].update(pclk_hz=16000000),
                "rated_temperature": lambda x: x["supply_audit"]["contacts"][
                    "conditions"
                ].update(rated_ambient_c=[-40, 85]),
            }
            if fitted
            else {
                "boot": lambda x: x["supply_audit"]["source"]["controller"][
                    "contacts"
                ].update(boot_vih=[0.3, 0]),
                "reset": lambda x: x["supply_audit"]["source"]["controller"][
                    "contacts"
                ].update(nrst_low=[0.3, 0]),
                "leak": lambda x: x["supply_audit"]["source"]["controller"][
                    "contacts"
                ].update(boot_leak_ua=0),
                "bias": lambda x: next(
                    p for p in x["board"]["parts"] if p["mpn"] == UP
                ).update(mpn=PULL),
                "uart": lambda x: x["mux"].update(
                    selected=[z for z in x["mux"]["selected"] if z["unit"] != "USART2"]
                ),
                "clock": lambda x: x["timing"]["contract"]["clock_tree"][
                    "selected"
                ].update(pclk_hz=16000000),
            }
        )
        for name, patch in probes.items():
            z = deepcopy(d)
            patch(z)
            try:
                check(z, books, args.baud, choices)
            except (KeyError, ValueError) as exc:
                failed[name] = str(exc)
            else:
                raise AssertionError(name)
        out["rejected"] = failed
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(out, f, indent=2, allow_nan=False)
        f.write("\n")
    print(proof["revision"], len(out.get("rejected", {})), out["qualification"])


if __name__ == "__main__":
    main()
