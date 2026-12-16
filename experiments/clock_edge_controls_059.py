"""Stored-result controls and independent switched-current transient references."""

import argparse
from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import json
from math import exp, log
from pathlib import Path
import clock_edge_059 as edge

need = edge.need


def reject(fn, name):
    try:
        fn()
    except ValueError:
        return name
    raise AssertionError(name)


def ln_checks():
    # Independent high-precision Decimal logarithms at range-reduction boundaries.
    with localcontext() as c:
        c.prec = 85
        for k in [1, 2, 3, 5, 7, 10, 17]:
            for sign in [-1, 0, 1]:
                ratio = 2**k + Q(sign, 10**9)
                a, b = edge.transit(Q(1), Q(1), ratio, Q(ratio), Q(1))
                value = (D(ratio.numerator) / D(ratio.denominator)).ln()
                need(
                    D(a.numerator) / D(a.denominator)
                    <= value
                    <= D(b.numerator) / D(b.denominator),
                    "log enclosure",
                )
                need(b - a < Q(1, 10**14), "log tail")
    return 21


def waveform(g, row):
    # Piecewise constant Vd with both switch delays and chatter, through actual
    # resistances. Integrate v'=(V_inf-v)/(R_eq*C) with exact step exponentials.
    total = 0
    for r in [g["rp0"], g["rp1"]]:
        for voltage in [g["lo"], g["hi"]]:
            for leak in [-g["leak"], g["leak"]]:
                for rail in [g["lo"], Q("3.3"), g["hi"]]:
                    for states in [(1,), (0,), (0, 1), (1, 0), (1, 0, 0, 0, 1)]:
                        boost = float(row["ohm"] * g["d"])
                        req = 1 / (1 / float(r) + 1 / boost)
                        tau = req * float(g["cap"]) / 1000
                        v, end = 0.3 * float(rail), 0.7 * float(rail)
                        for k in range(100):
                            high = states[k % len(states)]
                            target = req * (
                                float(voltage) / float(r)
                                + high * float(voltage) / boost
                                + float(leak) / 1000
                            )
                            need(target > end, "nonmonotonic stress")
                            dt = tau * log((target - v) / (target - end))
                            if dt <= 7:
                                elapsed = 7 * k + dt
                                break
                            v = target - (target - v) * exp(-7 / tau)
                        else:
                            raise AssertionError("no crossing")
                        need(
                            row["fastest_rise_ns_down"]
                            <= elapsed
                            <= row["wide_rise_ns_up"],
                            "transient envelope",
                        )
                        total += 1
    return total


def controls(package, receipt, pdf=None):
    report = edge.generate(package, receipt, pdf)
    p = edge.svc.load(package)
    books = edge.svc.feedback.catalogs(edge.svc.LIB, None)
    g, b, row = edge.make_context(p, books)
    cases = {x["ohm"]: x for x in report["trials"]}
    need("stuck-on current" in cases[2200]["blocked"], "excess current undetected")
    need("late net current" in cases[4700]["blocked"], "stalled line undetected")
    need(
        cases[15000]["wide_rise_ns_up"] < 300
        and "early-high" in cases[15000]["blocked"],
        "rise-only bypass",
    )
    need(
        report["chosen_conditional_ohm"]
        == min(k for k, v in cases.items() if not v["blocked"]),
        "E24 choice",
    )
    valid = [v for v in cases.values() if not v["blocked"]]
    need(
        valid
        and report["conditional_rate_miss"]
        and report["verified_rate_hz"] is None,
        "unverified promotion",
    )
    need(
        all(
            20 <= v["fastest_rise_ns_down"] <= v["wide_rise_ns_up"] <= 300
            and min(v["residual_charge_pc_down"].values()) >= 0
            and v["active_max_hz_up"]
            < v["release_only_max_hz_up"]
            < b["stimulus"]["bus_hz"]
            for v in valid
        ),
        "scope",
    )
    transients = sum(waveform(g, a) for a in valid)
    count = ln_checks()
    shortest = g["fbase"] + 20
    # A finite buffer can spend its entire delay range on nine edges. A tenth
    # cannot be supplied at the same cadence without negative output delay.
    span = edge.delay_span(9, shortest, g["period"])
    offsets = [span - i * (shortest - g["period"]) for i in range(10)]
    need(
        offsets[8] == 0
        and offsets[9] < 0
        and all(
            i * shortest + d == span + i * g["period"]
            for i, d in enumerate(offsets[:9])
        ),
        "bounded forwarder",
    )
    tests = [
        reject(lambda: edge.proposal(b, "GND", "TMUX1122DGKR"), "opposite polarity"),
        reject(
            lambda: edge.transit(Q(120), Q(1), Q(2), Q(2), Q(0)),
            "zero terminal current",
        ),
        reject(lambda: edge.delay_span(1, Q(2501), Q(2500)), "empty period"),
        reject(lambda: edge.generate(package, "0" * 64, pdf), "wrong receipt"),
        reject(
            lambda: edge.generate(package, receipt, Path(__file__)), "unverified source"
        ),
    ]
    for key, value in [("sclh", row["min_ticks"]), ("dnf", 0)]:
        m = deepcopy(p)
        m["source"]["timing"]["contract"]["clock_tree"]["selected"][key] = value
        tests.append(reject(lambda: edge.make_context(m, books), "counter " + key))
    m = deepcopy(p)
    m["source"]["timing"]["conditions"]["bus_pf"] = 60
    tests.append(reject(lambda: edge.make_context(m, books), "halve line load"))
    altered = deepcopy(report)
    altered["verified_rate_hz"] = 400000
    tests.append(
        reject(lambda: edge.verify(package, receipt, altered, pdf), "fabricated rate")
    )
    return dict(
        receipt=receipt,
        decimal_checks=count,
        transients=transients,
        conditional=len(valid),
        material_trials=len(cases),
        rejections=tests,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt", required=True)
    p.add_argument("--switch-pdf", type=Path)
    a = p.parse_args()
    print(
        json.dumps(controls(a.package, a.expect_receipt, a.switch_pdf), sort_keys=True)
    )
