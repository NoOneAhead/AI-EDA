"""Conditional oscillator guard regressions. No device access or project edits."""

from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from math import pi
from pathlib import Path
import argparse
import json
import clock_guard_059 as g

need = g.need


def reject(fn, tag):
    try:
        fn()
    except ValueError:
        return tag
    raise AssertionError(tag)


def exact():
    # Independently exercise the two power coefficients with arbitrary periodic waveforms.
    checks = 0
    x, y = Q("5.5"), Q("3.399")
    ri, rs = Q(10000), Q(2400)
    cap = g.budget(x, y, ri, rs)
    max_ac = 0
    for seq in product(range(3), repeat=4):
        t = [Q(z, 2) for z in seq]
        t = [u - sum(t) / len(t) for u in t]
        for n in range(-2, 7):
            alpha = Q(n, 4)
            p = (
                sum(alpha * (1 - alpha) * u * u for u in t)
                / len(t)
                * (x * x / ri + y * y / rs)
            )
            need(p <= cap, "AC envelope")
            max_ac = max(max_ac, p)
            checks += 1
    need(max_ac == cap, "AC sharpness")
    # Startup input steps into initially zero-energy passive branches with matched resistance.
    step = (x / (2 * ri)) ** 2 * ri + (y / (2 * rs)) ** 2 * rs
    need(step == 4 * cap > cap, "startup bound")
    # Ignoring bypass feed invalidates a voltage-only limit. A resistor on each side
    # sees the same alternating drive; use separate matched load and bypass on one side.
    r = 3300
    z = 2j * pi * 8e6 * 10e-12 * r
    load = (1 + z) / (2 + z)
    delivered = abs(load) ** 2 / (8 * r)
    no_feed = 1 / (16 * r)
    slew = abs(z) / (r * 10e-12) * 1e-9 / (8**0.5)
    need(
        no_feed < delivered < no_feed + float(g.bypass_leak_w(10, slew, r)),
        "feed bypass",
    )
    # Equality condition of the weighted AM-GM limit, no E24 rounding.
    p = Q(1, 2000)
    f = g.RF * g.D
    u = (16 * p + y * y / f) / (2 * x * x)
    t = (16 * p - y * y / f) / (2 * y * y)
    need(t > 0 and g.budget(x, y, 1 / u, 1 / t) == p, "power equality")
    need(u * (t + 1 / f) == ((16 * p + y * y / f) / (2 * x * y)) ** 2, "sharp product")
    s = g.ceiling(p, x, y, g.V, f, g.F)
    v = Q(*s["cap_limit_squared_pf2"])
    need(v < g.CI**2 and v > Q(3) ** 2, "CI witness")
    need(
        g.ceiling(p, 2, y, g.V, f, g.F)["typical_cap_excluded"] is False,
        "narrow span control",
    )
    need(
        g.ceiling(3 * p, x, y, g.V, f, g.F)["typical_cap_excluded"] is False,
        "higher rating control",
    )
    need(g.sq_rational(Q(9, 4), 1000) == Q(3, 2), "exact root")
    need(g.sq_rational(Q(2), 1000) == Q(1415, 1000), "root enclosure")
    return checks


def controls(package, receipt, pdf=None):
    count = exact()
    live = g.generate(package, receipt, pdf)
    options = live["proposal"]["conditional_options"]
    scope = live["scope"]
    y = g.num(scope["rail_target_v"][1])
    tests = []
    for q, a in options.items():
        need(
            not a["installed"]
            and a["startup"] is None
            and a["guaranteed_drive_uw"] is None
            and a["guaranteed_oscillator_hz"] is None,
            "false installation",
        )
        p = g.num(a["rating"]["dl"]) / 10**6
        for w, factor in [("periodic", 1), ("empty_start", 4)]:
            b = a[w]
            trial = b["example"]
            ri = trial["ri_ohm"]
            rs = trial["rs_ohm"]
            cap = g.budget(g.X, y, ri * g.D, rs * g.D)
            need(cap * factor <= p, "E24 power")
            if factor == 1:
                need(cap * 4 > p, "steady-only counterexample")
                t = g.num(trial["common_cb_pf_slew_v_ns_floor"])
                need(
                    cap + g.bypass_leak_w(t, 1, (ri + rs) * g.U)
                    <= p
                    < cap + g.bypass_leak_w(t + Q(1, 10**6), 1, (ri + rs) * g.U),
                    "feed rounding",
                )
            v = Q(*b["all_positive_R_necessary"]["cap_limit_squared_pf2"])
            need(v < g.CI * g.CI, "condition flipped")
            d = b["direct_x1"]
            for k in ("no_extra_injection", "extended_5ua_sensitivity"):
                z = d[k]
                u = g.X / 2 if factor == 1 else g.X
                need(
                    z["ri_ohm"] == 0 and z["available_current_from_vendor_ua"] is None,
                    "X1 evidence",
                )
                peak = g.num(z["extra_x1_rms_ua_floor"])
                need(peak >= z["conditional_required_current_ua"], "leakage headroom")
                injected = y**2 / (16 * g.D) * (Q(1, z["rs_ohm"]) + Q(1, g.RF)) * factor
                need(
                    injected + u * peak / 10**6
                    <= p
                    < injected + u * (peak / 10**6 + Q(1, 10**12)),
                    "single branch",
                )
            for sr in (trial, d["extended_5ua_sensitivity"]):
                args = (
                    sr["ri_ohm"],
                    sr["rs_ohm"],
                    g.RF,
                    g.CI,
                    3.3,
                    18,
                    g.F,
                    a["rating"]["co"],
                )
                A, target = g.inverse(*args, a["rating"]["cl"], a["rating"]["esr"], 6)
                need(
                    abs(g.nodal(*args, A) - target) < 1e-7
                    and abs(g.nodal(*args, -A) - target) > 1,
                    "feedback polarity",
                )
                need(abs(g.nodal(*args[:-1], 0, A) - target) > 1, "shunt omission")
    tests.append(reject(lambda: g.budget(1, 1, 0, 1), "missing Ri"))
    tests.append(reject(lambda: g.bypass_leak_w(-1, 1, 1), "negative coupling"))
    tests.append(reject(lambda: g.ceiling(1, 1, 1, 2, 1, g.F), "inconsistent rails"))
    tests.append(reject(lambda: g.generate(package, "0" * 64, pdf), "wrong receipt"))
    tests.append(reject(lambda: g.sources(Path(__file__)), "forged data sheet"))
    altered = deepcopy(live)
    altered["proposal"]["conditional_options"][g.by.RAL]["startup"] = True
    tests.append(
        reject(lambda: g.verify(package, receipt, altered, pdf), "invented startup")
    )
    return dict(
        receipt=receipt,
        power_samples=count,
        choices=len(options),
        phasors_checked=8 * len(options),
        negative_controls=tests,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt", required=True)
    p.add_argument("--driver-pdf", type=Path)
    args = p.parse_args()
    print(
        json.dumps(
            controls(args.package, args.expect_receipt, args.driver_pdf), sort_keys=True
        )
    )
