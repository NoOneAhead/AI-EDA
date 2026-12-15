"""Independent offline check of declared F103 peer signals and redistributed DC plateaus."""

from copy import deepcopy
from pathlib import Path
import argparse
import math

from logic_ports_049 import library, inspect, legacy
from delivery_042 import (
    AuditError,
    read,
    save,
    match,
    require,
    digest,
    partition,
    unique,
)
from harness_parts_044 import near, keymap

# Published C8T6 carrier contract. These are product requirements, not LDO accuracy.
VLOW = 3.3 * 0.97
VHIGH = 3.3 * 1.03
LEADS = {
    "uart1": ("J4", 12, 13, "PA3"),
    "uart2": ("J5", 42, 43, "PB7"),
    "i2c1": ("J3", 45, 46, "PB9"),
}
RMIN = 2200 * 0.99 * (1 - 55e-4)
RMAX = 2200 * 1.01 * (1 + 55e-4)


def check_values(actual, wanted, location):
    match(len(actual), len(wanted), "DIMENSION", location)
    for i, v in enumerate(wanted):
        near(actual[i], v, location)


def uart(peer, report, pin):
    match(report["assumed_peer"], peer, "PEER", pin)
    match(report["pin"], pin, "RX", pin)
    require(
        0 <= peer["rx_vil_v"] < peer["rx_vih_v"] <= peer["rx_ceiling_v"]
        and 0 <= peer["tx_vol_v"] < peer["tx_voh_v"] <= peer["tx_ceiling_v"]
        and peer["rx_load_ma"] >= 0
        and peer["tx_drive_ma"] > 0,
        "PARAMETERS",
        pin,
    )
    # Enumerate both ends of the product interval. PB7 leakage over this entire
    # interval remains unknown. 3 uA is the 5 V test point only.
    forward = [
        min(v - 0.4 - peer["rx_vih_v"] for v in (VLOW, VHIGH)),
        peer["rx_vil_v"] - 0.4,
        peer["rx_ceiling_v"] - VHIGH,
    ]
    reverse = [
        peer["tx_voh_v"] - 0.65 * VHIGH,
        0.35 * VLOW - peer["tx_vol_v"],
        VLOW - peer["tx_ceiling_v"],
    ]
    drive = [
        8 - peer["rx_load_ma"],
        peer["tx_drive_ma"] - (0.003 if pin == "PB7" else 0.001),
    ]
    require(pin != "PB7" or report["conditions"], "FT", pin)
    for key, expected in (
        ("host_to_peer_high_low_range_v", forward),
        ("peer_to_host_high_low_range_v", reverse),
        ("drive_margin_ma", drive),
    ):
        check_values(report[key], expected, pin + " " + key)
    ok = min(forward + reverse + drive) >= 0
    match(report["ok"], ok, "UART_STATUS", pin)
    return dict(
        conditional=ok,
        rx=pin,
        bidirectional_threshold_margin_v=min(forward[:2] + reverse[:2]),
        range_slack_v=min(forward[2], reverse[2]),
        load_margin_ma=min(drive),
        input_leak_guaranteed_over_rail_ua=None if pin == "PB7" else 1,
    )


def od(peer, report, chip):
    match(report["assumed_peer"], peer, "PEER", "I2C")
    match(
        (chip["load_pf"], chip["rise_limit_ns"], chip["pull_ohm"]),
        (120, 300, 2200),
        "TARGET",
        "I2C",
    )
    check_values(chip["r_bounds_ohm"], [RMIN, RMAX], "R4,R5")
    require(peer["total_pf"] > 0 and peer["sink_ma_at_0v4"] >= 0, "PARAMETERS", "I2C")
    c = max(120, peer["total_pf"])

    def transition(level):
        return -math.log1p(-level) * RMAX * c * 1e-3

    rise = transition(0.7) - transition(0.3)
    sink = (VHIGH - 0.4) * 1000 / RMIN
    near(chip["sink_a_at_0v4"], sink / 1000, "I2C sink")
    fields = dict(
        rise_ns=rise,
        rise_margin_ns=300 - rise,
        maximum_pf=300 * c / rise,
        original_total_pf=120,
        screen_total_pf=c,
        sink_margin_ma=peer["sink_ma_at_0v4"] - sink,
        rx_margin_v=peer["rx_ceiling_v"] - VHIGH,
    )
    for k, v in fields.items():
        near(report[k], v, k)
    ok = peer["open_drain"] and peer["local_pullups_only"] and min(fields.values()) >= 0
    match(report["ok"], ok, "OD_STATUS", "I2C")
    return dict(
        **fields,
        conditional=ok,
        sink_ma=sink,
        first_year_hz=chip["first_year_sensitivity_hz"],
        clock_verified=False,
    )


def plateau(cases, orig, allocations, extra_ma, measure, key):
    # Reconstruct the current and heat records by terminal pairs rather than emitted order.
    loads = {tuple(t["sink"]): deepcopy(t) for t in orig["loads"]}
    match(len(loads), len(orig["loads"]), "DUPLICATE", "source")
    supply = loads.pop(("J1.3", "J1.4"))
    near(supply["amps"], 0.08, "external")
    current = sum(allocations.values()) / 1000
    extra = extra_ma / 1000
    main = loads[("U1.1", "U1.2")]
    near(main["voltage_v"], 5.25, "heat input")
    near(supply["voltage_v"], 3.2505, "DC supply")
    delta = current - 0.08 + extra
    main["amps"] += delta
    expected_watts = orig["watts"].copy()
    for pin in ("U1.1", "U1.2", "U1.5"):
        expected_watts[pin] += (5.25 - 3.2505) * delta / 3
    pairs = [
        ("U2.1", "U2.47"),
        ("U2.9", "U2.8"),
        ("U2.24", "U2.23"),
        ("U2.36", "U2.35"),
        ("U2.48", "U2.47"),
    ]
    for pair in pairs:
        loads[pair]["amps"] += extra / len(pairs)
        expected_watts[pair[0]] += extra / len(pairs) * 3.3 * 1.015
    for jack, ma in allocations.items():
        if ma > 0:
            pins = [jack + ".1", jack + ".2"] if jack != "J1" else ["J1.3", "J1.4"]
            loads[tuple(pins)] = dict(
                source=["U1.5", "U1.2"],
                sink=pins,
                voltage_v=3.3 * 0.985,
                amps=ma / 1000,
            )
    c = cases["conditions"]
    for k, v in orig.items():
        if k not in ("loads", "watts", "basis"):
            match(c[k], v, "CONDITIONS", k)
    match(set(expected_watts), set(c["watts"]), "HEAT", "coverage")
    for ref, watts in expected_watts.items():
        near(c["watts"][ref], watts, ref)
    actual = unique((tuple(x["sink"]), x) for x in c["loads"])
    match(set(actual), set(loads), "LOADS", key)
    for pair, expected in loads.items():
        match(actual[pair]["source"], expected["source"], "SOURCE", pair)
        near(actual[pair]["amps"], expected["amps"], pair)
        near(actual[pair]["voltage_v"], expected["voltage_v"], pair)
    downstream = sum(
        t["amps"] for t in loads.values() if t["source"] == ["U1.5", "U1.2"]
    )
    near(downstream, cases["load_a"], key)
    near(main["amps"] - downstream, 0.00004, key)
    z = cases["result"]
    require(z["measured"] is False and z["qualified"] is False, "CLAIM", key)
    check = unique((tuple(t["sink"]), t) for t in z["terminals"])
    match(set(check), set(actual), "RESULTS", key)
    for pair, t in check.items():
        match(t["source"], actual[pair]["source"], "SOURCE", pair)
        drop = t["feed_mv"] + t["return_mv"]
        v = actual[pair]["voltage_v"]
        near(t["actual_v"], v - drop / 1000, pair)
        near(t["drop_margin_mv"], v * 1000 * c["max_drop_fraction"] - drop, pair)
    near(z["thermal_margin_k"], c["max_rise_c"] - z["max_rise_k"], key)
    match(z["board"], measure, "KEY", "DFT")
    rail = min(t["actual_v"] for t in check.values() if t["source"] == ["U1.5", "U1.2"])
    upper = max(
        t["actual_v"] + 3.3 * 0.03
        for t in check.values()
        if t["source"] == ["U1.5", "U1.2"]
    )
    near(cases["rail_margin_v"], min(rail - VLOW, VHIGH - upper), "rail")
    near(
        cases["dropout_margin_v"],
        check[("U1.1", "U1.2")]["actual_v"] - 3.3 * 1.015 - 0.238,
        "dropout",
    )
    if cases["ok"]:
        require(
            z["ok"]
            and z["converged"]
            and min(
                z["thermal_margin_k"], cases["rail_margin_v"], cases["dropout_margin_v"]
            )
            >= 0,
            "POWER",
            key,
        )
    return dict(
        extra_tx_ma=extra_ma,
        external_ma=current * 1000,
        total_ma=downstream * 1000,
        rise_k=z["max_rise_k"],
        min_rail_v=rail,
        max_rail_v=upper,
        margin_v=min(rail - VLOW, VHIGH - upper),
        conditional=cases["ok"],
    )


def review(q, d, books):
    require(
        q["op"] == "mcu_carrier" and q["detail"] and q["stage"] == "review",
        "REQUEST",
        "review only",
    )
    ref = legacy(d, books)
    board = d["design"]
    result = d["port_review"]
    match(q["source"], board["source"], "SOURCE", "carrier")
    match(
        board["recommended_conditions"],
        board["power_cases"][2]["conditions"],
        "ORIGINAL",
        "preserved full load",
    )
    for row in (d, result):
        for key in ("accepted", "measured", "qualified"):
            require(row[key] is False, "CLAIM", key)
    require(result["transient_verified"] is False, "CLAIM", "dynamic")
    match(
        (d["dft_key"], result["dft_key"]),
        (d["review"]["candidate"]["key"],) * 2,
        "KEY",
        "design",
    )
    match(
        d["review"]["candidate"]["board"]["parts"],
        board["solution"]["board"]["parts"],
        "PROBE",
        "F103 port ownership",
    )
    sch = board["schematic"]
    nets = partition(sch["nets"], sch["nc"])
    claims = keymap(q["claims"], "port")
    actual = keymap(result["ports"], "port")
    match(set(claims), set(actual), "CLAIMS", "coverage")
    cases = [{}, {}]
    ports = {}
    extra = 0
    blocked = []
    for name, c in claims.items():
        if name == "supply":
            expected = dict(
                port=name,
                power=["J1.3", "J1.4"],
                header="J1",
                draw_ma=c["draw_ma"],
                pins=[],
                evaluation={"ok": True},
            )
            match(actual[name], expected, "SUPPLY", name)
            match(
                [nets[p] for p in expected["power"]], ["VCC", "GND"], "POLARITY", "J1"
            )
            require(
                set(c) == {"port", "draw_ma"}
                and 0 <= c["draw_ma"][0] <= c["draw_ma"][1] <= 1000,
                "LOAD",
                name,
            )
            for i in [0, 1]:
                cases[i]["J1"] = c["draw_ma"][i]
            ports[name] = dict(conditional=True)
            continue
        require(name in LEADS, "PORT", name, "UNSUPPORTED")
        jack, pin, nextpin, rx = LEADS[name]
        r = actual[name]
        match(
            (r["header"], r["power"], r["draw_ma"]),
            (jack, [jack + ".1", jack + ".2"], c["draw_ma"]),
            "HEADER",
            name,
        )
        match((nets[jack + ".1"], nets[jack + ".2"]), ("VCC", "GND"), "POLARITY", jack)
        match(sch["bom"][jack], "TSW-102-07-G-D", "PITCH", jack)
        require(0 <= c["draw_ma"][0] <= c["draw_ma"][1] <= 1000, "LOAD", name)
        for i in [0, 1]:
            cases[i][jack] = c["draw_ma"][i]
        kind = "i2c" if name == "i2c1" else "uart"
        require(
            kind in c and ("uart" if kind == "i2c" else "i2c") not in c,
            "CONTRACT",
            name,
        )
        pins = keymap(r["pins"], "signal")
        names = ["SCL", "SDA"] if kind == "i2c" else ["TX", "RX"]
        match(set(pins), set(names), "PINS", name)
        for i, (signal, pad) in enumerate(zip(names, [pin, nextpin], strict=True)):
            chip = f"U2.{pad}"
            header = f"{jack}.{i + 3}"
            role = "open_drain" if kind == "i2c" else ("input" if i else "output")
            match(
                pins[signal],
                dict(pin=header, chip=chip, signal=signal, net=nets[chip], role=role),
                "CONTACT",
                signal,
            )
            ends = {chip, header}
            if kind == "i2c":
                resistor = f"R{i + 4}"
                match(
                    (sch["bom"][resistor], nets[resistor + ".1"]),
                    ("CRCW08052K20FKEA", "VCC"),
                    "PULL",
                    signal,
                )
                ends.add(resistor + ".2")
            match(set(sch["nets"][nets[chip]]), ends, "PATH", signal)
        if kind == "i2c":
            ports[name] = od(c[kind], r["evaluation"], board["electrical"]["i2c"])
        else:
            extra += c[kind]["rx_load_ma"]
            ports[name] = uart(c[kind], r["evaluation"], rx)
        if not ports[name]["conditional"]:
            blocked.append(name + ".peer")
    totals = [sum(plateau.values()) for plateau in cases]
    check_values(result["total_ma"], totals, "load")
    near(result["tx_extra_ma"], extra, "TX")
    near(result["external_budget_ma"], 80, "budget")
    near(result["remaining_peak_ma"], 80 - totals[-1], "headroom")
    if totals[-1] > 80 + 1e-10:
        blocked.append("external_current_exceeded")
    power = []
    match(len(result["power_cases"]), 0 if blocked else 2, "STAGES", "DC")
    for i, row in enumerate(result["power_cases"]):
        power.append(
            plateau(
                row, board["recommended_conditions"], cases[i], extra, d["dft_key"], i
            )
        )
        if not row["ok"]:
            blocked.append(f"plateau_{i}.power")
    match(
        (sorted(result["failures"]), result["ok"]),
        (sorted(blocked), not blocked),
        "STATUS",
        "claims",
    )
    return dict(
        review="MATCH",
        legacy=ref,
        ports=ports,
        dc_cases=power,
        conditional=not blocked,
        external_budget_ma=80,
        remaining_ma=80 - totals[-1],
        qualified=False,
        measured=False,
        limits=[
            "PA/PB current screen only. The 5 V FT test current does not bound all operating points.",
            "Known C8 carrier, 3.3 V +/-3% peer target and 80 mA on the external rail. Peer declarations are assumptions.",
            "Two DC plateaus. No independent thermal simulation, dynamic loads, source-sink simultaneous switching or cable loss proof.",
        ],
    )


def faults(q, d, books):
    p = ["port_review"]
    edits = [
        ("dynamic", p + ["transient_verified"], True, "CLAIM"),
        ("accepted", p + ["accepted"], True, "CLAIM"),
        ("key", p + ["dft_key"], "different", "KEY"),
        ("external", p + ["external_budget_ma"], 180, "NUMBER"),
        ("headroom", p + ["remaining_peak_ma"], 200, "NUMBER"),
        ("equivalent", p + ["total_ma", 1], 1200, "NUMBER"),
        ("tx_sum", p + ["tx_extra_ma"], -1, "NUMBER"),
        ("failures", p + ["failures"], ["false"], "STATUS"),
    ]
    for i, port in enumerate(d["port_review"]["ports"]):
        name = port["port"]
        if name == "supply":
            continue
        row = p + ["ports", i]
        ev = row + ["evaluation"]
        edits.extend(
            [
                (name + "_jack", row + ["header"], "J1", "HEADER"),
                (name + "_role", row + ["pins", 0, "role"], "input", "CONTACT"),
                (
                    name + "_swap",
                    row + ["pins", 1, "pin"],
                    port["pins"][0]["pin"],
                    "CONTACT",
                ),
                (name + "_contract", ev + ["assumed_peer", "rx_ceiling_v"], 11, "PEER"),
            ]
        )
        if name == "i2c1":
            edits.extend(
                [
                    ("cap", ev + ["maximum_pf"], 200, "NUMBER"),
                    (
                        "tau_old_coefficient",
                        ev + ["rise_ns"],
                        0.8473 * RMAX * port["evaluation"]["screen_total_pf"] * 0.001,
                        "NUMBER",
                    ),
                    ("i2c_load", ev + ["sink_margin_ma"], 8, "NUMBER"),
                ]
            )
        else:
            edits.extend(
                [
                    (name + "_leak", ev + ["drive_margin_ma", 1], 101, "NUMBER"),
                    (
                        name + "_uart_inv",
                        ev + ["host_to_peer_high_low_range_v", 0],
                        100,
                        "NUMBER",
                    ),
                ]
            )
            if name == "uart2":
                edits.append(("ft", ev + ["conditions"], [], "FT"))
    for i, item in enumerate(d["port_review"]["power_cases"]):
        tag = str(i)
        x = p + ["power_cases", i]
        edits.extend(
            [
                ("thermal" + tag, x + ["conditions", "watts", "U2.1"], 0, "NUMBER"),
                ("ldo" + tag, x + ["conditions", "loads", 0, "amps"], 0, "NUMBER"),
                ("tx" + tag, x + ["conditions", "loads", 1, "amps"], 0, "NUMBER"),
                (
                    "terminal" + tag,
                    x + ["result", "terminals", 1, "feed_mv"],
                    42,
                    "NUMBER",
                ),
                ("margin" + tag, x + ["rail_margin_v"], 1, "NUMBER"),
                ("dropout" + tag, x + ["dropout_margin_v"], 5, "NUMBER"),
                ("exaggerated" + tag, x + ["result", "qualified"], True, "CLAIM"),
            ]
        )
    evidence = {}
    for label, path, value, code in edits:
        trial = deepcopy(d)
        obj = trial
        for field in path[:-1]:
            obj = obj[field]
        require(obj[path[-1]] != value, "NO_MUTATION", label)
        obj[path[-1]] = value
        try:
            review(q, trial, books)
        except AuditError as e:
            match(e.code, code, "WRONG_DIAGNOSTIC", label)
            evidence[label] = code
        else:
            raise AuditError("MISSED", label)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path("library"))
    parser.add_argument("--book", type=Path)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--response", type=Path, required=True)
    parser.add_argument("--mutate", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    book = args.book or args.library / "logic_ports" / "parts.json"
    books = library(args.library, book)
    inspect(books)
    q, d = read(args.input), read(args.response)
    out = review(q, d, books)
    out["digest"] = dict(
        input=digest(args.input), response=digest(args.response), book=digest(book)
    )
    if args.mutate:
        out["rejections"] = faults(q, d, books)
    if args.out:
        save(args.out, out)
    print(
        "MATCH",
        len(out["ports"]),
        "ports",
        len(out["dc_cases"]),
        "DC cases",
        len(out.get("rejections", {})),
        "negative tests",
    )


if __name__ == "__main__":
    main()
