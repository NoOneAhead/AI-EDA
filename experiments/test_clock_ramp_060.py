"""One-capacitor endpoint member of the graph class; independent exponential steps."""

from argparse import ArgumentParser
from copy import deepcopy
from fractions import Fraction as F
from itertools import product
import json
from math import exp, log, sqrt
from pathlib import Path

import clock_ramp_060 as model


def direct(rail, load, ohm, cap, rate, final, lag):
    # All C on the driven pad. One resistor holds pull + route.
    # At every step solve the exact affine circuit with conductance frozen
    # at its left and right endpoints. Positive-x comparison brackets the ramp.
    dt = 0.125
    x = [rail, rail]
    limit = [rail * 0.7, rail * 0.3, 0.4, 0.2]
    times = [[None, None] for _ in limit]
    amp = 0

    def evolve(v, g):
        k = 1 / ohm + g
        y = (rail / ohm - load) / k
        return y + (v - y) * exp(-dt * k / cap)

    def assert_g(t):
        return min(rate * 1e-6 * t, final / 1000)

    end = 800
    for i in range(int(end / dt)):
        a, b = assert_g(i * dt), assert_g((i + 1) * dt)
        amp = max(amp, x[1] * b)
        x = [evolve(x[0], b), evolve(x[1], a)]
        for row, v in zip(times, limit, strict=True):
            if row[0] is None and x[0] <= v:
                row[0] = i * dt
            if row[1] is None and x[1] <= v:
                row[1] = (i + 1) * dt
    model.need(
        x[0] >= 0 and x[1] <= 0.2 and all(None not in z for z in times), "direct low"
    )
    tail_peak = 0
    ticks = int(lag / dt)
    for i in range(ticks):
        a, b = (
            assert_g(end) * (ticks - i) / ticks,
            assert_g(end) * (ticks - i - 1) / ticks,
        )
        tail_peak = max(tail_peak, a * x[1])
        x = [evolve(x[0], a), evolve(x[1], b)]
    model.need(0 < x[0] <= x[1] < 0.4, "turnoff")
    equilibrium = rail - ohm * load

    def up(v, y):
        return cap * ohm * log((equilibrium - y) / (equilibrium - v))

    return dict(
        on_to_70_ns=times[0],
        on_to_30_ns=times[1],
        on_to_04v_ns=times[2],
        on_to_02v_ns=times[3],
        fall_ns=[times[1][0] - times[0][1], times[1][1] - times[0][0]],
        peak_ma=amp * 1000,
        tail_ma=tail_peak * 1000,
        rise=up(0.7 * rail, x[0]) - up(0.3 * rail, x[0]),
        late=up(0.7 * rail, x[0]),
    )


def controls(package, receipt):
    data = model.audit(package, receipt)
    counts = 0
    rejected = 0

    def reject(action):
        nonlocal rejected
        try:
            action()
        except ValueError:
            rejected += 1
            return
        raise AssertionError("missing rejection")

    def compare(result, profile):
        for key in [
            "fall_ns",
            "on_to_70_ns",
            "on_to_30_ns",
            "on_to_04v_ns",
            "on_to_02v_ns",
        ]:
            a, b = result[key]
            model.need(
                profile[key][0] <= a <= b <= profile[key][1],
                f"{key} direct {a, b} outside {profile[key]}",
            )
        model.need(
            result["peak_ma"] <= profile["upper_sink_ma"]
            and result["tail_ma"] <= profile["turnoff_sink_ma_up"],
            "peak current",
        )

    baseline = data["original"]
    for case in data["sweeps"][:2]:
        timing = case["conservative_timing"]
        model.need(
            timing["board_as_target"]["necessary_window"]
            and timing["stronger_turnoff_lag_including_260ns_down"] < 0
            and not timing["controller"]["contains_400k"],
            "roles and separate guards",
        )
        for index, row in enumerate(baseline["fitted"]):
            corridor = case["lines"][row["signal"]]
            future = timing["active_lines"][index]
            for voltage, dc, leak, slope, g in product(
                baseline["rails"],
                row["resistance_bounds_ohm"],
                (-2e-5, 2e-5),
                case["slope_microSiemens_per_ns"],
                case["plateau_milliSiemens"],
            ):
                observed = direct(
                    voltage,
                    leak,
                    dc + baseline["route_ohm_upper"][index],
                    0.12,
                    slope,
                    g,
                    11,
                )
                compare(observed, corridor)
                model.need(
                    future["rise_ns"][0] <= observed["rise"] <= future["rise_ns"][1]
                    and observed["late"] <= future["release_to_high_ns_up"],
                    "release",
                )
                counts += 1
    fixed = data["counterexamples"]
    for shape in fixed["shapes"]:
        slope = shape["slope_microSiemens_per_ns"]
        elapsed = sqrt(0.1e6 / slope) * (sqrt(log(10)) - sqrt(log(10 / 9)))
        a, b = shape["reference"]["ideal_50pf_90_10_ns"]
        model.need(a <= elapsed <= b <= 125, "reference fixture")
        for k, row in enumerate(baseline["fitted"]):
            observed = direct(
                fixed["rail_v"],
                0,
                fixed["ohm"] + baseline["route_ohm_upper"][k],
                0.12,
                slope,
                20,
                11,
            )
            compare(observed, shape["lines"][row["signal"]])
            counts += 1
    safe, quick, extreme = fixed["shapes"]
    model.need(
        not safe["all_below_32"] and quick["all_below_32"] and extreme["all_below_fm"],
        "witness",
    )
    model.need(
        all(x["covers_8ma_ceiling"] for x in quick["lines"].values())
        and not any(x["covers_8ma_ceiling"] for x in extreme["lines"].values()),
        "strict and relaxed",
    )
    # Exact release from a driven capacitor with the entire route in series.
    # Include max negative leakage, and both endpoint voltages.
    guard = data["additional_sda_launch_guard"]
    row = baseline["fitted"][1]
    path = baseline["route_ohm_upper"][1]
    samples = 0
    for lane in (
        "old_pressure",
        "same_reference",
        "narrower_drive_only",
        "hypothetical_receiver",
    ):
        case = guard[lane]
        g = case["max_millisiemens"] / 1000
        limit = case["leak_total_ua"] / 1e6
        off = case["high_offset_mv"] / 1e3
        for v, bound, leak in product(
            baseline["rails"] + [3.3], row["resistance_bounds_ohm"], (-limit, limit)
        ):
            d = path + bound
            high = v - d * leak
            y = high / (1 + g * d)
            duration = 0.12 * d * log((high - y) / (high - 0.7 * v - off))
            model.need(
                y * 1000 >= case["start_min_mv_down"]
                and duration <= case["upper_release_ns"],
                "release floor",
            )
            samples += 1
    model.need(
        guard["hypothetical_receiver"]["extra_guard_margin_ns_down"]
        > 0
        > guard["narrower_drive_only"]["extra_guard_margin_ns_down"],
        "pressure separation",
    )
    # Closed-form scalar comparison applied in both derivative directions.
    for z, b in product(range(1, 100), (-100, 20, 3000)):
        g = z
        y = 7
        c = 100
        exact = b / g + (y - b / g) * exp(-g / c)
        model.need(
            model.step(y, b, g, c, False) <= exact <= model.step(y, b, g, c, True),
            "step",
        )
    m = model.h.Wire(F(33, 10), F(33, 10), F(1800), F(1800), F(12, 100), F(1, 8), F(0))
    reject(lambda: model.crossing(m, (20, 15)))
    reject(lambda: model.crossing(m, (0, 20)))
    reject(lambda: model.crossing(m, (15, 20), steady=(10, 20)))
    reject(lambda: model.crossing(m, (15, 20), hold_ns=-1))
    reject(lambda: model.crossing(m, (15, 20), sub=True))
    reject(lambda: model.crossing(m, (15, 20), peak_ma=26))
    reject(lambda: model.release_bound(m, 19, 0, 0))
    reject(lambda: model.release_bound(m, 20, 1, 0))
    reject(lambda: model.release_bound(m, 20, 0, -1))
    reject(lambda: model.fixture((30, 3000)))
    reject(
        lambda: model.audit(package, ("f" if receipt[0] != "f" else "0") + receipt[1:])
    )
    for path, val in [
        (["status"], "VERIFIED"),
        (["additional_sda_launch_guard", "actual_drive_and_peer_verified"], True),
        (
            [
                "additional_sda_launch_guard",
                "old_pressure",
                "extra_guard_margin_ns_down",
            ],
            0,
        ),
        (["pressure", "installed_model"], "yes"),
        (["pressure", "simultaneous_drivers"], 2),
        (["original", "route_ohm_upper", 0], 0),
        (["original", "conditions", "total_pf"], 50),
        (["original", "conditions", "role"], "target"),
        (["sweeps", 0, "conservative_timing", "controller", "contains_400k"], True),
        (
            [
                "sweeps",
                0,
                "conservative_timing",
                "stronger_turnoff_lag_including_260ns_down",
            ],
            0,
        ),
        (["sweeps", 0, "lines", "SDA", "off_tail_limit_ns_down"], 20),
        (["counterexamples", "shapes", 1, "all_below_32"], False),
        (["references", "st", "f0", "sha256"], "0" * 64),
    ]:
        alt = deepcopy(data)
        node = alt
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = val
        reject(lambda: model.svc.same(alt, data, "false evidence"))
    return dict(
        exponential_paths=counts,
        release_enclosures=samples,
        rejected=rejected,
        fixture_pairs=len(fixed["shapes"]),
    )


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--expect-receipt", required=True)
    args = cli.parse_args()
    print(json.dumps(controls(args.package, args.expect_receipt)))
