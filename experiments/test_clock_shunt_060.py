"""Two-cell direct time domain solution and negative tests for clock_shunt_060."""

from argparse import ArgumentParser
from copy import deepcopy
from fractions import Fraction as F
from itertools import product
import json
from math import exp, log, sqrt
from pathlib import Path

import clock_shunt_060 as sh


def trace(c, r, d, rails, loads, initial):
    # Two capacitors. The two supply roots are physically distinct.
    # Closed-form exponentials from determinant, trace, DC and t=0 derivative.
    g = 1 / d
    x, y = (1 / z for z in r)
    u = rails[0] * x - loads[0]
    v = rails[1] * y - loads[1]
    det = x * y + (x + y) * g
    dc = ((u * (g + y) + v * g) / det, (u * g + v * (g + x)) / det)
    if initial is None:
        return dc
    tr = (x + g) / c[0] + (y + g) / c[1]
    prod = det / (c[0] * c[1])
    fast = (tr + sqrt(tr * tr - 4 * prod)) / 2
    slow = prod / fast

    def node(i):
        y0 = initial[i] - dc[i]
        dy = (
            (rails[i] - initial[i]) / r[i]
            - loads[i]
            + g * (initial[1 - i] - initial[i])
        ) / c[i]
        a = (fast * y0 + dy) / (fast - slow)
        b = y0 - a

        def x(t):
            return dc[i] + a * exp(-slow * t) + b * exp(-fast * t)

        def when(v, rising, first):
            # At most one stationary point. Treat equality at t=0 as a crossing.
            turning = 0
            if a * b < 0:
                turning = max(0, log(-fast * b / (slow * a)) / (fast - slow))

            def past(t):
                return x(t) >= v if rising else x(t) <= v

            if first and (initial[i] >= v if rising else initial[i] <= v):
                return 0
            lo, hi = turning, 2000
            if past(turning):
                lo, hi = 0, turning
            sh.need(not past(lo) and past(hi), "root bracket")
            for _ in range(55):
                mid = (lo + hi) / 2
                if past(mid):
                    hi = mid
                else:
                    lo = mid
            return (lo + hi) / 2

        return when

    return [node(0), node(1)]


def edges(solution, v, w, rising):
    first, last = (0.3, 0.7) if rising else (0.7, 0.3)
    a, b = (v, w) if rising else (w, v)
    early = min(fn(first * a, rising, True) for fn in solution)
    late = max(fn(last * b, rising, False) for fn in solution)
    short = min(fn(last * a, rising, False) for fn in solution) - max(
        fn(first * b, rising, True) for fn in solution
    )
    return short, late - early


def cells(out, scenario):
    v, w = out["rails_v"]
    starts = [(0.0, 0.3 * v), (0.3 * v, 0.0), (0.4, 0.4)]
    n = 0
    for index, key in enumerate(("SCL", "SDA")):
        branch = scenario[key.lower()]
        line = out["lines"][key][branch]
        joined = out["parallel_parts"]
        series = (joined["cards"] | joined["auxiliary_parallel_cards"])[branch]["ohm"]
        r = out["baseline"]["pins"][index]["resistance_bounds_ohm"]
        d = line["path_ohm_up"]
        csum = out["frozen"]["total_pf"] / 1000
        current = scenario["common_sink_ua"]

        def compare(x, bound):
            sh.need(
                bound[0] <= x[0] <= x[1] <= bound[1],
                f"independent analytic solution outside {x} {bound}",
            )

        for part, ra, rb, rails, sign, side in product(
            (0.01, 0.5, 0.99), r, r, [(v, v), (w, w), (v, w), (w, v)], [-1, 1], [0, 1]
        ):
            rs = (ra, rb * series / out["baseline"]["pull"]["ohm"])
            caps = (part * csum, (1 - part) * csum)
            leak = (sign * 1e-5, sign * 1e-5)

            def simulate(initial, loads):
                return trace(caps, rs, d, rails, loads, initial)

            for start in starts:
                span = edges(simulate(start, leak), v, w, True)
                compare(span, line["wide_060_ns"])
                compare(span, line["wide_058"]["rise_ns"])
                if start == (0.4, 0.4):
                    compare(span, line["peak_limited_ns"])
                n += 2
            high = simulate(None, leak)
            for ua in current:
                loads = list(leak)
                loads[side] += ua / 1e6
                decline = edges(simulate(high, loads), v, w, False)
                compare(decline, scenario["conditional_falls_ns"][index])
                n += 2
    return n


def controls(package, receipt):
    result = sh.study(package, receipt)
    check = result["search"]
    branch = check["cases"]["independent"]["least_added_current"]
    count = cells(result, branch)
    need = sh.need
    need(
        check["cases"]["bounded"]["least_added_current"]["extra_clamp_ma_up"] == 0,
        "extra parts not necessary under bounded-drive hypothesis",
    )
    sym = check["symmetric_diagnostics"][branch["scl"]]["independent"]
    need(
        not sym["external260"]["necessary_window"]
        and sym["external260"]["margins_ns_down"]["transition"] < 0,
        "symmetric overstatement",
    )
    f = result["active_exclusion"]["additional_tick"]
    p = result["baseline"]
    # Independent integer/Fraction reconstruction from the fitted fields.
    z = p["counter"]
    n = sum(
        (1 + z[field]) * (1 + z["presc"]) + 2 + z["dnf"] for field in ("scll", "sclh")
    )
    tick = F(10**15, F(str(p["kernel_hz"])) * (10**6 + F(str(p["pressure_ppm"])))) - F(
        F(str(p["extra_tick_pressure_ps"])), 1000
    )
    tf = F(str(result["rails_v"][0])) * 40 / 11
    excess = n * tick + 20 + tf - 2500
    need(
        f["n"] == n
        and excess > 0
        and sh.down(excess) == f["non_mixed_fast_mode"]["excess_ns_down"],
        "period",
    )
    need(
        not sh.period_floor(n - 1, tick, 20, tf)["excludes_400k"],
        "not universal for other counting",
    )
    need(
        not sh.period_floor(n, tick, 20, 0)["excludes_400k"], "do not use for mixed Hs"
    )
    need(not sh.period_floor(n, tick, 0, 0)["excludes_400k"], "digital only")
    need(sh.period_floor(n, tick, 32, 0)["excludes_400k"], "retained original")
    # Distinct roots with different rails can drive a reverse bias even at rest.
    dv = result["rails_v"][1] - result["rails_v"][0]
    current = dv / (
        p["pull"]["ohm"]
        + result["parallel_parts"]["cards"][branch["sda"]]["ohm"]
        + result["lines"]["SDA"][branch["sda"]]["path_ohm_up"]
    )
    need(
        0
        < current * 1e6
        < result["lines"]["SDA"][branch["sda"]]["backfeed_ceiling_ua"][1],
        "backfeed",
    )
    rejected = 0

    def reject(fn):
        nonlocal rejected
        try:
            fn()
        except ValueError:
            rejected += 1
            return
        raise AssertionError("missing rejection")

    reject(lambda: sh.period_floor(True, tick, 20, tf))
    reject(lambda: sh.period_floor(n, -tick, 20, tf))
    reject(lambda: sh.period_floor(n, tick, 20, -tf))
    reject(lambda: sh.MultiPull(*map(F, [3, 4, 1000, 1200, 1, 50, 0])).wide())
    reject(lambda: sh.study(package, ("0" if receipt[0] != "0" else "1") + receipt[1:]))
    src = sh.svc.load(package)["source"]
    skipped = sh.svc.one(result["port"]["nc"])
    src["schematic"]["nets"][result["port"]["fitted_rail"]].append(skipped)
    reject(lambda: sh.port(src, p["pins"]))
    for path, val in [
        (["port", "extra_source_verified"], True),
        (["baseline", "counter", "dnf"], 0),
        (["baseline", "extra_tick_pressure_ps"], 0),
        (["status"], "PASS"),
        (["frozen", "role"], "device"),
        (["frozen", "total_pf"], 100),
        (["rails_v", 0], 3.3),
        (["lines", "SDA", branch["sda"], "path_ohm_up"], 0),
        (
            [
                "active_exclusion",
                "additional_tick",
                "non_mixed_fast_mode",
                "excludes_400k",
            ],
            False,
        ),
        (
            ["search", "cases", "independent", "least_added_current", "sda"],
            branch["scl"],
        ),
        (["search", "cases", "bounded", "least_added_current", "sda"], branch["sda"]),
        (
            [
                "search",
                "cases",
                "independent",
                "least_added_current",
                "common_sink_ua",
                0,
            ],
            1,
        ),
        (["parallel_parts", "analog_sha256"], "x" * 64),
        (["identity"], None),
        (
            [
                "search",
                "cases",
                "independent",
                "least_added_current",
                "extra_path_screen",
                "covered",
                "delta_mohm",
            ],
            1000,
        ),
    ]:
        modified = deepcopy(result)
        node = modified
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = val
        reject(lambda: sh.svc.same(modified, result, "self report"))
    return dict(
        two_cell_extremes=count,
        rejected=rejected,
        zero_edge_and_one_less_count=True,
        example_reverse_ua=round(current * 1e6, 6),
    )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    print(json.dumps(controls(args.package, args.expect_receipt), sort_keys=True))
