"""Negative controls for passive clock option screening, no engine jobs."""

import argparse
from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys

import clock_bypass_058 as h


def run(package, receipt):
    original = h.generate(package, receipt)
    src = h.read(package / "source.json")
    baseline = original["baseline"]
    ctx = baseline["context"]
    rows = original["candidates"]
    selected = h.one(v for v in rows if v["quartz"] == h.ECS and v["divisor"] == 4)
    tests = {}

    def test(name, value):
        h.need(value is True and name not in tests, "failed control " + name)
        tests[name] = value

    def reject(name, fn):
        try:
            fn()
        except ValueError:
            test(name, True)
        else:
            test(name, False)

    reject("receipt_anchor", lambda: h.generate(package, "0" * 64))
    reject("unbound", lambda: h.generate(package, None))
    for name, key, val in (
        ("mounted_shift", "eligibility", "PASS"),
        ("regulator_duty", "conditional_duty", [0.5, 0.5]),
        ("drive_typical", "drive_headroom_if_exact_8pf_uw", 50),
        ("identity", "driver", h.REN),
    ):
        fake = deepcopy(original)
        fake["candidates"][rows.index(selected)][key] = val
        reject(name, lambda: h.verify(package, receipt, fake))
    fake = deepcopy(original)
    fake["baseline"]["oscillator"].update(status="PASS", mounted_hz=[ctx["hz"]] * 2)
    reject("substitute_hardware", lambda: h.verify(package, receipt, fake))
    for name, key in (("extra_tap", "5"), ("out_as_input", "6")):
        bad = deepcopy(src)
        parts = bad["board"]["parts"]
        pins = h.one(p for p in parts if p["id"] == ctx["mcu"])["bind"]
        if name == "extra_tap":
            pins["X"] = pins[key]
        else:
            pins[key] = pins["5"]
        reject(name, lambda: h.baseline(bad, h.current_inputs(package, receipt)))
    for label, key, value, ex in [
        ("oscillator_module", "kind", "integrated_xo", "external_passive_quartz"),
        ("under_rated", "drive_rating_uw", 49, "ti_min_rating"),
        ("esr", "esr_max_ohm", 181, "rated_esr"),
        ("c0", "c0_max_pf", 6, "shunt"),
        ("wrong_load", "cl_pf", 8, "rated_cl_selection"),
        ("over_temperature", "ambient_c", [0, 70], "crystal_temperature"),
        ("wrong_frequency", "hz", 16000000, "quartz_frequency"),
    ]:
        altered = dict(h.QUARTZ[h.ECS], **{key: value})
        test(label, ex in h.catalogue(ctx, altered, h.TI, 4, 4)["exclusions"])
    test(
        "ti_50_is_not_ceiling",
        selected["drive_headroom_if_exact_8pf_uw"] is None
        and "drive_uw" in selected["unresolved"],
    )
    reject("wrong_mode", lambda: h.pins(ctx, h.TI, 1, 4))
    straight = h.evaluate(ctx, h.ECS, h.TI, 1, 1)
    direct_x4 = h.evaluate(ctx, h.ECS, h.TI, 4, 1)
    blank = h.evaluate(ctx, h.RAL, h.REN, 1, 1)
    ten = h.evaluate(ctx, h.ECS, h.REN, 1, 1)
    test(
        "bypass_duty_unsupported",
        straight["conditional_duty"] is None and straight["conditional_budget"] is None,
    )
    test(
        "x4_hse",
        {"pll_in", "pll_out", "receiver_max_hz", "same_nominal_tree"}
        <= set(direct_x4["exclusions"]),
    )
    test(
        "blank_no_credit",
        "factory_refout_orderable_profile" in blank["unresolved"]
        and blank["input_margin_ohm"] == 0
        and blank["drive_headroom_if_exact_8pf_uw"] == 400
        and blank["eligibility"] == "needs_evidence",
    )
    test(
        "exact_cl_scope",
        ten["drive_headroom_if_exact_8pf_uw"] is None
        and "drive_uw_at_selected_cl" in ten["unresolved"]
        and "conditional_drive_at_8pf" not in ten["criteria"],
    )
    test(
        "no_current_adoption",
        all(
            v["eligibility"] in ("needs_evidence", "excluded_for_this_tree")
            and v["unresolved"]
            for v in rows
        ),
    )
    test(
        "no_source_credit",
        selected["wiring"]["quartz_to_driver"] == {"1": 1, "3": 8}
        and selected["wiring"]["grounded_shields"] == [2, 4]
        and selected["wiring"]["divider"]["static"]["4"] == ctx["rail"],
    )
    test(
        "nominal_frequency_boundary",
        selected["low_stress_vs_nominal_driver_min_hz"] == -240
        and not selected["exclusions"],
    )
    # Independent exact corner enumeration of the edge-time inequalities.
    fmax = h.num(ctx["hz"]) * Q(100003, 100000)
    t = 10**9 / fmax
    duty = (Q(9, 20), Q(11, 20))
    hz = (Q(99997, 100000) * ctx["hz"], fmax)
    for n, e in enumerate([Q(0), Q(5, 8), Q(17, 5)]):
        raw = []
        for a, b, c, d in product((-e, e), (-e, e), (-e, e), duty):
            period = t + c - a
            pulse = d * t + b - a
            raw.append(
                [
                    min(pulse, period - pulse) - 40,
                    pulse - Q(2, 5) * period,
                    Q(3, 5) * period - pulse,
                ]
            )
        p = h.pulse_budget(hz, duty, crossing_error_ns=e)
        test(
            "exact_edge_extrema_" + str(n),
            p["pulse_floor_ns"] == min(r[0] for r in raw)
            and p["duty_inequality_margin_ns"] == min(min(r[1:]) for r in raw)
            and p["conditions_hold"] == (n == 0),
        )
    for k, a in (
        ("shortfall_ns", 3),
        ("rise_ns", Q(20001, 1000)),
        ("fall_ns", Q(201, 10)),
    ):
        test(k, h.pulse_budget(hz, duty, **{k: a})["conditions_hold"] is False)
    reject("unordered", lambda: h.pulse_budget(hz, duty[::-1]))
    reject("not_finite", lambda: h.pulse_budget(hz, duty, rise_ns=float("nan")))
    reject("bool", lambda: h.pulse_budget(hz, duty, shortfall_ns=True))
    for i in (627, 628):
        m = h.levels(ctx["rail_target_v"], 2.4, 0.4, "ST", 33, i)["high_margin_mv"]
        test("resistor_ua_" + str(i), (m > 0) == (i == 627))
    service = original["unchanged_bus_stress"]
    fastest = Q(service["min_ticks"] * 10**9, 1) / h.num(service["kernel_hz"])
    for name, x in service["alternate"].items():
        period = fastest * 10**6 / (10**6 + x["pressure_ppm"])
        for channel, offset, metric in (
            ("an4235", "fastest_rise_ns", "an4235_upper_hz"),
            ("settled", "settled_onset_ns", "settled_upper_hz"),
        ):
            edge = h.num(service[offset])
            hz = 10**9 / (period + edge)
            goal = h.num(service["fixture"]["bus_hz"])
            inverse = (fastest * goal / (10**9 - edge * goal) - 1) * 10**6
            test(
                name + "_" + channel,
                abs(hz - h.num(x[metric])) < Q(1, 10**8)
                and abs(
                    inverse
                    - h.num(service["theoretical_clock_increase_needed_ppm"][channel])
                )
                < Q(1, 10**8)
                and hz < goal
                and inverse > x["pressure_ppm"],
            )
    return dict(
        identity=original["identity"],
        controls=tests,
        total=len(tests),
        report_sha256=h.checksum(original),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("package", type=Path)
    cli.add_argument("--receipt", required=True)
    args = cli.parse_args()
    sys.stdout.buffer.write(h.canonical(run(args.package, args.receipt)) + b"\n")
