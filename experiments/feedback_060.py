"""Static mixed-pressure sample for the split-supply F0 board and its retained routes.

Call after independent approval of the parent audit and of each candidate's
geometry. This module neither launches a solver nor infers operating ratings.
"""

from copy import deepcopy
from hashlib import sha256
from json import dumps
from math import fsum
from pathlib import Path

import numpy as np
import mcu_supply_f0 as f0
from sheet_review.components import terminal_matrix
from strap_dc_060 import digest, load, need, one, resistance
from feedback_power_060 import audit, near, number

SAMPLE = "io_hse_32_stress"
CARD = "3cb87e0dfdcc436b950737ea485042280565d74b0761d0d4afbd1df9df9693e3"
TEMP = 75
DROP = 0.4


def curve(d):
    def axis(t, scale):
        x, y, u, v = scale
        return u + (t - x) * (v - u) / (y - x)

    points = [
        [axis(x, d["x_axis"]), axis(y, d["y_axis"]) * 0.001] for x, y in d["points"]
    ]
    need(
        len(points) >= 2
        and all(
            0 < a < x and 0 <= b <= y for (a, b), (x, y) in zip(points, points[1:])
        ),
        "LED curve",
    )
    return points


def branches(doc, loads, ground_ua):
    b, s, p = doc["board"], doc["schematic"], doc["supply_audit"]
    parts = {x["id"]: x for x in b["parts"]}
    nets = s["nets"]
    net = {t: name for name, pins in nets.items() for t in pins}
    mounted = {
        k + "." + pin: name for k, x in parts.items() for pin, name in x["bind"].items()
    }
    need(
        len(mounted) == sum(map(len, nets.values()))
        and mounted == net
        and len(parts) == len(b["parts"])
        and {k: x["mpn"] for k, x in parts.items()} == s["bom"]
        and not any(x["bottom"] for x in parts.values())
        and sorted(x["net"] for x in doc["routes"]) == sorted(nets),
        "board/schematic/route mismatch",
    )
    book, _ = load(
        Path(f0.__file__).resolve().parent.parent / "library/indicator/conditions.json",
        CARD,
    )
    groups = p["supply_groups"]
    uid = groups["controller"]
    need(
        s["bom"][uid] == f0.F0
        and b["ground"] == "GND"
        and book["common"]["test_temp_c"] == 25,
        "feedback evidence family",
    )
    rows = {}

    def add(k, kind, **fields):
        key = tuple(k)
        need(
            key not in rows and net[key[1]] == b["ground"],
            "duplicate branch or polarity",
        )
        rows[key] = dict(kind=kind, **fields)

    def resistor(key, power):
        part = parts[key]
        need(
            part["package"]["kind"] in ("R0805", "0805")
            and part["package"]["body"] == [2200, 1400]
            and net[key + ".1"] == power,
            "resistor model",
        )
        return resistance(part["mpn"])[0]

    def wire(a, z):
        name = net[a]
        need(
            name == net[z] and a != z and name not in b["planes"].values(),
            "signal wire",
        )
        terms, m = terminal_matrix(doc, name, TEMP, [])
        need(set(terms) == set(nets[name]), "wire endpoints")
        unit = np.eye(len(terms))
        x = (unit[terms.index(a)] - unit[terms.index(z)])[1:]
        # All other terminals carry zero current in this conditional sample.
        val = float(x @ m @ x)
        need(number(val) > 0, "wire resistance")
        return val

    iq = number(ground_ua) * 1e-6
    near(iq, f0.IQ * 0.001, "ground pressure")
    regulators = {}
    for reg, rail in (
        (p["regulator_id"], "VCC"),
        (p["split"]["reg"], p["split"]["net"]),
    ):
        part = parts[reg]
        need(
            part["mpn"] == p["part"] == "TPS7A2033PDBVR"
            and part["bind"] == {"1": "VIN", "2": "GND", "3": "VIN", "5": rail},
            "regulator pins",
        )
        output = [reg + ".5", reg + ".2"]
        regulators[rail] = output
        add(
            [reg + ".1", reg + ".2"],
            "linear",
            output=output,
            ground_a=iq,
            heat=[reg + "." + str(i) for i in (1, 2, 5)],
        )
    for name, (pos, ret) in f0.PAIRS.items():
        pair = groups["pairs"][name]
        need(
            pair == [f0.pin(uid, pos), f0.pin(uid, ret)] and net[pair[0]] == "VCC",
            "bank pins",
        )
        add(pair, "device", at=pair[0])
    add(p["split"]["port"], "external")
    for x in groups["outputs"]:
        feed, pin, end = x["feed_sample"], x["pin"], x["header"]
        need(
            set(nets[x["net"]]) == {pin, end}
            and end.split(".")[0] == x["return"].split(".")[0],
            "CMOS endpoint",
        )
        add(
            [feed, x["return"]],
            "external",
            ohm={pin: wire(pin, end)},
            drop=dict(at=feed, volts=DROP),
        )
    for key, rail in (
        (p["preload"]["id"], "VCC"),
        (p["split"]["preload"], p["split"]["net"]),
    ):
        a = key + ".1"
        add([a, key + ".2"], "series", ohm={a: resistor(key, rail)})
    div = p["contacts"]["boot_divider"]
    upper, lower = div["top"], div["bottom"]
    a, z, mid = upper + ".1", lower + ".2", upper + ".2"
    need(net[mid] == "BOOT0", "open divider")
    add(
        [a, z],
        "series",
        ohm={
            a: resistor(upper, "VCC"),
            z: resistor(lower, "BOOT0"),
            mid: wire(mid, lower + ".1"),
        },
    )
    for a, x in groups["sink_samples"].items():
        pin = x["pin"]
        key = a.split(".")[0]
        other = key + ".2"
        need(a == key + ".1" and net[pin] == x["net"], "sink polarity")
        ohm = {a: resistor(key, "VCC")}
        spec = dict(ohm=ohm, drop=dict(at=pin, volts=DROP))
        if net[other] == net[pin]:
            ohm[other] = wire(other, pin)
        else:
            led = one(
                k
                for k, x in parts.items()
                if x["mpn"] in book["parts"] and k + ".2" in nets[net[other]]
            )
            anode, cathode = led + ".2", led + ".1"
            need(
                set(nets[net[other]]) == {other, anode}
                and set(nets[net[pin]]) == {pin, cathode}
                and {site[0]: site[1] for site in parts[led]["package"]["sites"]}
                == book["package"]["pins"],
                "indicator polarity",
            )
            ohm[other] = wire(other, anode)
            ohm[cathode] = wire(cathode, pin)
            spec["diode"] = dict(
                at=anode,
                va=curve(book["parts"][parts[led]["mpn"]]["if_vf_digitization"]),
            )
        add([a, x["return"]], "series", **spec)

    keys = [tuple(row["sink"]) for row in loads]
    need(
        len(rows) == len(keys)
        and rows.keys() == set(keys)
        and sum("diode" in row for row in rows.values()) == 1,
        "branch coverage",
    )
    for row, key in zip(loads, keys, strict=True):
        rail = net[key[0]]
        feed, ground = row["source"]
        need(
            net[feed] == rail
            and net[ground] == b["ground"]
            and 0 < number(row["amps"]) <= 10,
            "pressure wiring",
        )
        if rail == "VIN":
            near(row["voltage_v"], p["input_connector_v"][1], "input pressure")
            cur = fsum(
                item["amps"] for item in loads if item["source"] == rows[key]["output"]
            )
            near(row["amps"], cur + iq, "input load")
        else:
            need(row["source"] == regulators[rail], "output source")
            near(row["voltage_v"], f0.SLO, "output pressure")
            if rows[key]["kind"] == "external":
                near(
                    row["amps"],
                    0.008 if "drop" in rows[key] else 0.080,
                    "export stress",
                )
    return [dict(sink=t["sink"], **rows[tuple(t["sink"])]) for t in loads]


def request(doc, cases, h):
    """Build a complete rail_audit query with immutable original pressure as initial state."""
    need(type(h) is int and h in (6, 7), "heat boundary")
    raw = one(row for row in doc["supply_audit"]["cases"] if row["id"] == SAMPLE)
    case = one(row["conditions"] for row in cases if row["id"] == SAMPLE)
    need(digest(raw["conditions"]) == digest(case), "modified pressure")
    need(
        case["ambient_c"] == 45
        and case["max_rise_c"] == 30
        and case["max_drop_fraction"] == 0.03,
        "pressure limits",
    )
    models = branches(doc, case["loads"], raw["ground_stress_ua"])
    basis = (
        "Conditional DC feedback. Original io_hse_32_stress currents initialize the solve only. "
        "Retain mixed MCU HSE-bypass, startup, three high IO tests and regulator ground-current sensitivity. "
        "Update resistor and LED currents, regulator input and pad heat at solved terminal voltages. "
        "Export VEXT and three IO loads off-board after driver and signal copper losses. "
        "Fixed output sources and driver drops, Rmin, digitized 25 C LED and 75 C signal copper. "
        "No external VTref, leakage or reset drive. No guaranteed concurrent operating state or transient model."
    )

    cond = dict(
        case,
        heat_model="slices",
        pitch_um=200,
        plane_refinement=1,
        h_w_m2k=h,
        watts={},
        max_iterations=30,
        basis=basis,
    )
    q = dict(
        op="rail_audit",
        board=doc["board"],
        routes=doc["routes"],
        conditions=cond,
        detail=True,
        feedback=models,
    )
    token = sha256(
        dumps(q, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    cond["basis"] += " | request-sha256=" + token
    return deepcopy(q)


def answer(doc, q, v):
    """Verify one model, copper and numeric record. Raises on missing or inconsistent evidence."""
    h = q["conditions"]["h_w_m2k"]
    expected = request(doc, doc["supply_audit"]["cases"], h)
    need(digest(expected) == digest(q), "feedback request binding")
    result = audit(expected, v, doc["key"])
    return dict(
        schema="FeedbackReview/1",
        request=digest(q),
        response=digest(v),
        board=doc["key"],
        routes=digest(doc["routes"]),
        indicator_card=CARD,
        h=h,
        native=result,
        thermal_margin_k=v["thermal_margin_k"],
        qualified=False,
        measured=False,
        adopted=False,
        operating_upper_a=None,
        scope="Conditional static sample with off-board export. Original stress remains separate. No startup, leakage, probe, regulator dynamics or junction guarantee.",
    )


def controls(doc, q, v):
    """In-memory attacks on the assembled request and on the numerical answer."""
    valid = answer(doc, q, v)
    rejects = []

    def test(name, func):
        try:
            func()
        except (ValueError, KeyError, TypeError):
            rejects.append(name)
            return
        raise ValueError("undetected feedback change " + name)

    def change(raw, check, title, keys, value):
        altered = deepcopy(raw)
        node = altered
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value
        test(title, lambda: check(altered))

    rows = q["feedback"]
    led = one(i for i, row in enumerate(rows) if "diode" in row)
    reg = next(i for i, row in enumerate(rows) if row["kind"] == "linear")
    out = next(
        i for i, row in enumerate(rows) if row["kind"] == "external" and "drop" in row
    )
    for name, keys, x in [
        ("curve", ["feedback", led, "diode", "va", 1, 1], 9e-6),
        ("ground", ["feedback", reg, "ground_a"], 0),
        ("drop", ["feedback", out, "drop", "volts"], 0),
        ("pair_order", ["feedback"], rows[::-1]),
        ("stale_copper", ["routes"], []),
        ("injected_heat", ["conditions", "watts"], {"extra": 1e-6}),
        ("thermal_limit", ["conditions", "max_rise_c"], 75),
        ("bool_alias", ["conditions", "plane_refinement"], True),
    ]:
        change(
            q, lambda x: need(digest(x) == valid["request"], "identity"), name, keys, x
        )

    amps = v["feedback"]["amps"]
    for name, keys, x in [
        ("transfer", ["feedback", "target_a", led], 0),
        ("device_order", ["feedback", "amps"], amps[::-1]),
        (
            "omitted_ground",
            ["feedback", "amps", reg],
            amps[reg] - rows[reg]["ground_a"],
        ),
        ("NaN", ["feedback", "external_w"], float("nan")),
        ("io", ["feedback", "amps", out], 0),
        ("energy", ["feedback", "energy_error_w"], 1.1e-8),
        ("loop", ["feedback", "max_loop_v"], 1.1e-6),
        ("change", ["feedback", "max_change_a"], 1.1e-9),
        ("thermal", ["iteration_log", -1, "change_k"], 0.01),
        ("kcl", ["conductors", 0, "kcl_a"], 1e-7),
        (
            "return",
            ["terminals", reg, "return_mv"],
            v["terminals"][reg]["return_mv"] + 1,
        ),
        ("port", ["port_volts", rows[reg]["sink"][0]], 1.0),
        ("qualified", ["qualified"], True),
        ("stale_result", ["basis"], "different"),
    ]:
        change(v, lambda z: audit(q, z, doc["key"]), name, keys, x)
    shifted = deepcopy(v)
    a, b = rows[reg]["heat"][:2]
    heat = shifted["feedback"]["watts"]
    heat[a] += 1e-6
    heat[b] -= 1e-6
    test("same_sum_changed_pad", lambda: audit(q, shifted, doc["key"]))
    wrong = deepcopy(v)
    for rec in (wrong["feedback"], wrong["iteration_log"][-1]["feedback"]):
        rec["input_w"] += 0.01
        rec["external_w"] += 0.01
    test("same_sum_changed_export", lambda: audit(q, wrong, doc["key"]))
    different = deepcopy(q)
    ldo = next(i for i, row in enumerate(rows) if i != reg and row["kind"] == "linear")
    different["conditions"]["loads"][ldo]["voltage_v"] += 0.001
    test("shared_source_voltage", lambda: audit(different, v, doc["key"]))
    need(
        digest(q) == valid["request"] and digest(v) == valid["response"],
        "mutation escaped",
    )
    return rejects
