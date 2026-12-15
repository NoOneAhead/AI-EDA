"""Solve contact Thevenin circuits over signed PCB intervals without merging references."""

from copy import deepcopy
from itertools import product
from math import isfinite

from common_024 import sha
from contract_051 import need
from mcu_io_053 import SUPPLY, REF, resistance


def envelope(boot, bias, top, offset):
    low, high = SUPPLY

    def tap(pair, supply):
        need(
            len(pair) == 2
            and all(type(x) in (float, int) and isfinite(x) for x in pair)
            and pair[0] <= 0 <= pair[1],
            "tap interval",
        )
        return (pair[0] + (low if supply else 0), pair[1] + (high if supply else 0))

    bottom, common, added = offset
    items = product(
        resistance(bias, 1),
        resistance(330, 1.1),
        resistance(top, 1) if boot else (25000, 55000),
        SUPPLY,
        tap(bottom, not boot),
        tap(common, boot),
        tap(added, True) if boot else (0,),
        (-1e-6, 1e-6),
    )
    minima = {}
    n = 0
    # A linear passive divider is monotone in each individual resistance
    # with all other variables fixed. Press and release are distinct circuits.
    for rb, rs, ru, vdd, vb, vs, vu, leak in items:
        n += 1
        up = vu if boot else vdd
        rth = rb * ru / (rb + ru)
        idle = vb + (up - vb) * rb / (rb + ru) + leak * rth
        i = (vs - idle) / (rth + rs)
        held = idle + i * rth
        low_level, high_level = (idle, held) if boot else (held, idle)
        vil = 0.3 * vdd + (-0.3 if boot else 0.07)
        vih = 0.2 * vdd + 0.95 if boot else 0.445 * vdd + 0.398
        floor, ceiling = (0.0, 5.5) if boot else (-0.3, vdd + 0.3)
        sign = 1 if boot else -1
        # Convert the two logic and absolute pin inequalities back to
        # additional DC leakage at the input with the source voltages fixed.
        closed = rth * rs / (rth + rs)
        rl, rh = (rth, closed) if boot else (closed, rth)
        bounds = {
            "low_logic_mv": 1000 * (vil - low_level),
            "high_logic_mv": 1000 * (high_level - vih),
            "input_floor_mv": 1000 * (low_level - floor),
            "input_ceiling_mv": 1000 * (ceiling - high_level),
            "source_min_mv": 1000 * (sign * (vs - vb) - 3),
            "source_max_mv": 1000 * (12 - sign * (vs - vb)),
            "gap_min_mv": 1000 * (sign * (vs - idle) - 3),
            "gap_max_mv": 1000 * (12 - sign * (vs - idle)),
            "closed_min_ma": 1000 * sign * i - 1,
            "closed_max_ma": 50 - 1000 * sign * i,
            "extra_pin_sink_ua": 1e6
            * min((low_level - floor) / rl, (high_level - vih) / rh),
            "extra_pin_source_ua": 1e6
            * min((vil - low_level) / rl, (ceiling - high_level) / rh),
        }
        for name, value in bounds.items():
            if name not in minima or minima[name] > value:
                minima[name] = value
        need(abs(vs - held - i * rs) < 1e-12, "contact drop")
    return dict(corners=n, margins=minima, within=min(minima.values()) >= 0)


def verify(envelopes, parts, source, io):
    info = source["supply_audit"]["contacts"]
    spec = info["conditions"]
    need(
        spec["rated_ma"] == [1, 50]
        and spec["rated_v"] == [3, 12]
        and spec["r_initial_max_ohm"] == 0.1
        and spec["boot_leak_ua"] == info["extra_assumed_leak_ua"] == 1,
        "contact conditions",
    )
    need(
        spec["boot_vil"] == [0.3, -0.3]
        and spec["boot_vih"] == [0.2, 0.95]
        and spec["nrst_low"] == [0.3, 0.07]
        and spec["nrst_high"] == [0.445, 0.398]
        and spec["nrst_ohm"] == [25000, 55000],
        "thresholds",
    )
    rows = envelopes["rows"]
    refs = sorted(
        {v[1] for v in source["supply_audit"]["supply_groups"]["pairs"].values()}
    )
    need(len(rows) == len(refs) * len(parts), "contact coverage")
    taps = {(r["pin"], r["reference"]): r for r in rows}
    need(taps.keys() == set(product(parts, refs)), "stale or duplicated tap")
    nets = source["schematic"]["nets"]
    need(
        all(
            row["rail"] == parts[pin] and pin in nets[parts[pin]] and ref in nets["GND"]
            for (pin, ref), row in taps.items()
        ),
        "reference net",
    )
    results = []
    for leg in info["legs"]:
        (state,) = [r for r in io["contacts"]["states"] if r["net"] == leg["net"]]
        need(
            leg == state["reference"] and state["path_ohm"] <= 1,
            "unverified switch leg",
        )
        prior = state["bias_copper_pressure"]
        boot = leg["net"] == "BOOT0"
        bias = prior["bias_ohm"]
        top = prior["added_pullup_ohm"]
        need(
            bias == (1800 if boot else 2200) and bool(top) == boot,
            "unrecognized divider",
        )
        broad = envelope(boot, bias, top, [(-REF, REF)] * 3)
        for metric, want in [
            (
                "low_logic_mv",
                1000 * prior["open" if boot else "closed"]["min_threshold_margin_v"],
            ),
            (
                "high_logic_mv",
                1000 * prior["closed" if boot else "open"]["min_threshold_margin_v"],
            ),
            ("closed_min_ma", prior["contact_ma"][0] - 1),
            ("closed_max_ma", 50 - prior["contact_ma"][1]),
            ("gap_min_mv", 1000 * (prior["open_contact_v"][0] - 3)),
        ]:
            need(
                abs(broad["margins"][metric] - want) < 1e-7,
                "Thevenin / nodal discrepancy",
            )
        for ref, name in product(refs, ("domains", "declared_domains")):

            def volts(pin):
                return [v * 1e-3 for v in taps[pin, ref][name]]

            offsets = [
                volts(leg["rail_pin"]),
                volts(leg["common"]),
                volts(info["boot_divider"]["top"] + ".1") if boot else None,
            ]
            actual = envelope(boot, bias, top, offsets)
            results.append(dict(net=leg["net"], reference=ref, domain=name, **actual))
    need(
        {r["net"] for r in results} == {"BOOT0", "NRST"}
        and len(results) == 4 * len(refs),
        "wrong contact set",
    )
    return results


def assess(source, loads, io):
    need(
        loads["board"] == io["inputs"]["board"] == source["key"]
        and loads["source_sha256"] == io["inputs"]["source_sha256"],
        "unbound contacts",
    )
    info = source["supply_audit"]["contacts"]
    parts = {info["boot_divider"]["top"] + ".1": "VCC"}
    for leg in info["legs"]:
        parts[leg["common"]] = "VCC" if leg["net"] == "BOOT0" else "GND"
        parts[leg["rail_pin"]] = "GND" if leg["net"] == "BOOT0" else "VCC"
    results = []
    need(sorted(x["grid_um"] for x in loads["dc"]) == [400, 500], "missing grid")
    for solution in loads["dc"]:
        need(
            solution["routes_sha256"] == io["inputs"]["routes_sha256"]
            and solution["residual_a"] <= 1e-7
            and solution["copper_c"] == 75,
            "wrong solution",
        )
        for row in verify(solution["bias_return"], parts, source, io):
            results.append(
                dict(
                    pitch_um=solution["grid_um"],
                    matrix_sha256=solution["matrix_sha256"],
                    **row,
                )
            )
    rejected = {}
    for label, change in {
        "drop": lambda rows: rows.pop(),
        "duplicate": lambda rows: rows.__setitem__(1, rows[0]),
        "rail": lambda rows: rows[0].update(rail="OTHER"),
        "reverse": lambda rows: rows[0].update(declared_domains=[2, -2]),
    }.items():
        wrong = deepcopy(loads["dc"][0]["bias_return"])
        change(wrong["rows"])
        try:
            verify(wrong, parts, source, io)
        except ValueError as e:
            rejected[label] = str(e)
        need(label in rejected, "stale bias interval accepted")
    return dict(
        board=source["key"],
        method_sha256=sha(__file__),
        results=results,
        rejected=rejected,
        all_static_within=all(r["within"] for r in results),
        corners=sum(r["corners"] for r in results),
        qualified=False,
        measured=False,
        scope="Static signed contact voltages from two pressure grids. Extra pin leakage is a one-sided sensitivity of pin thresholds and voltage limits only. No release transient, actual loading, contact ageing, debugger or start-up guarantee.",
    )
