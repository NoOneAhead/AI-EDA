"""Offline M02/M08 consistency tests. Synthetic reviews never enter the registry."""

import argparse
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from pathlib import Path

import activation_controls_060 as active
import mcu_io_060 as io
import endpoint_controls_058 as ports

app = active.app
need = app.need


def voltage_tests(ctx):
    m = ctx["mcu"]
    ref = active.fixtures.fixtures(ctx)[m]
    tests = {}

    def check(name, status, *, voltage=None, joint=True, spread=True, rule=None):
        doc = deepcopy(ref)
        if voltage:
            doc["voltage"].update(voltage)
        for key, datum in (("vdda_minus_vdd_mv", joint), ("vdd_spread_mv", spread)):
            if datum is None:
                doc.pop(key)
            elif datum is not True:
                doc[key] = datum
        try:
            result = app.evaluate(ctx, {m: doc})["components"][m]
        except ValueError as exc:
            need(status == "REJECT" and str(exc) == rule, (name, str(exc)))
            tests[name] = dict(status=status, reason=str(exc))
            return
        limits = result["limits"]
        unknown = result.get("inactive_or_unmodeled", [])
        failed = result["violations"]
        need(
            result["status"] == status and (rule is None or rule in failed + unknown),
            (name, result),
        )
        tests[name] = dict(
            status=status,
            failed=failed,
            missing=unknown,
            conflict_mv=limits["supply_interval_consistency_mv"],
        )

    contradiction = "supply_interval_consistency_mv"
    reverse = dict(VDD_1=[3.38, 3.39], VDD_2=[3.38, 3.39], VDDA=[3.21, 3.22])
    separate = dict(VDD_1=[3.21, 3.22], VDD_2=[3.21, 3.22], VDDA=[3.38, 3.39])
    check("reviewed_joint", "PASS")
    check("negative_disjoint", "FAIL", voltage=reverse, rule=contradiction)
    check("positive_disjoint", "FAIL", voltage=separate, rule=contradiction)
    check(
        "negative_without_claim",
        "FAIL",
        voltage=reverse,
        joint=None,
        rule="VDD_1_derived_ordering_mv",
    )
    check("safe_without_claim", "PASS", voltage=separate, joint=None, spread=None)
    check(
        "overlap_without_claim", "UNKNOWN", joint=None, rule="VDD_1_ordering_unproven"
    )
    check(
        "missing_one_joint",
        "UNKNOWN",
        joint={"VDD_1": [0, 1]},
        rule="VDD_2_ordering_unproven",
    )
    check(
        "missing_spread", "UNKNOWN", joint=None, spread=None, rule="vdd_spread_unproven"
    )
    check("zero_spread", "PASS", joint={"VDD_1": [0, 0]}, spread=0)
    check(
        "exact_decimal",
        "PASS",
        voltage=dict(VDDA=[3.3001] * 2, VDD_1=[3.3] * 2, VDD_2=[3.3] * 2),
        joint={"VDD_1": [0.1, 0.1], "VDD_2": [0.1, 0.1]},
        spread=0,
    )
    check(
        "only_shared_analog_impossible",
        "FAIL",
        voltage=dict(VDD_1=[3.25] * 2, VDD_2=[3.252] * 2),
        spread=3,
        rule=contradiction,
    )
    check(
        "joint_versus_spread",
        "FAIL",
        joint={"VDD_1": [0, 0], "VDD_2": [2, 2]},
        rule=contradiction,
    )
    check(
        "spread_disjoint",
        "FAIL",
        voltage=dict(VDD_1=[3.21, 3.22], VDD_2=[3.38, 3.39]),
        joint=None,
        spread=None,
        rule="derived_vdd_spread_mv",
    )
    check(
        "explicit_reversal",
        "FAIL",
        joint={"VDD_1": [-0.0001, 0.32]},
        rule="VDD_1_ordering_mv",
    )
    check(
        "malformed_joint", "REJECT", joint={"VDD_3": [0, 0]}, rule="unknown supply pair"
    )
    check("boolean_joint", "REJECT", joint={"VDD_1": [False, 1]}, rule="ordered range")
    check("reversed_joint", "REJECT", joint={"VDD_2": [2, 1]}, rule="ordered range")

    # Independent exhaustive integer lattice for this small subset. All
    # difference bounds and rail endpoints have integer mV coordinates.
    seen = Counter()
    digital = ("VDD_1", "VDD_2")
    spans = ((0, 0), (0, 2), (1, 2))
    for a, x, y, p, q, s in product(spans, spans, spans, spans, spans, (0, 1)):
        doc = {
            "voltage": {
                k: [(3300 + t) / 1000 for t in v]
                for k, v in zip(("VDDA", *digital), (a, x, y))
            },
            "vdda_minus_vdd_mv": dict(zip(digital, (list(p), list(q)))),
            "vdd_spread_mv": s,
        }
        ref_ok = any(
            p[0] <= i - j <= p[1] and q[0] <= i - k <= q[1] and abs(j - k) <= s
            for i, j, k in product(*(range(u, v + 1) for u, v in (a, x, y)))
        )
        checks = {}
        missing = app.supply_consistency(doc, checks, 50)
        need(not missing and (checks[contradiction] >= 0) == ref_ok, "integer lattice")
        seen["feasible" if ref_ok else "infeasible"] += 1
    return dict(cases=tests, lattice=dict(seen))


def port_tests(binding, trace):
    fake = ports.synthetic(binding)
    tests = {}
    clk = "SWD.SWCLK.in/"
    zero = {
        k: 0
        for k in (
            "current_ma",
            "receiver_leakage_abs_ma",
            "opposing_bias_ma",
            "source_rating_ma",
            "sink_rating_ma",
        )
    }
    inactive = dict(
        activation_cycles=0,
        dynamic_rated_cycles=0,
        inrush_ma=0,
        pulse_rating_ma=0,
        inrush_uj=0,
        pulse_rating_uj=0,
    )

    def probe(name, state, changes, prefix=clk, rule=None, missing=None):
        x = deepcopy(fake)
        for key, val in changes.items():
            x["bands"][prefix + key]["interval"] = (
                val if isinstance(val, list) else [val, val, 0]
            )
        if missing:
            del x["bands"][missing]
        res = io.decide(binding, [x], trace)
        need(
            res["status"] == state
            and (rule is None or prefix + rule in res["pending"] + res["failed"]),
            (name, res["status"], res["pending"], res["failed"]),
        )
        tests[name] = dict(status=state, failed=res["failed"], pending=res["pending"])
        return res

    witness = probe("synthetic", "PASS", {})
    need(
        witness["checks"][clk + "source_charge_ma"]["required_ma"]
        == [0.00294, 0.00306],
        "pF to mA",
    )
    probe("no_capacity", "FAIL", zero, rule="active_driver")
    probe(
        "no_driver_swing",
        "FAIL",
        dict(high_at_driver_v=0.2, high_path_delta_v=3),
        rule="driver_swing_v",
    )
    probe(
        "reversed_driver",
        "FAIL",
        dict(
            low_at_driver_v=3.2,
            high_at_driver_v=0.2,
            low_path_delta_v=-3,
            high_path_delta_v=3,
        ),
        rule="driver_swing_v",
    )
    probe(
        "driver_overlap",
        "UNKNOWN",
        dict(high_at_driver_v=[0.19, 0.21, 0], high_path_delta_v=3),
        rule="driver_swing_v",
    )
    probe(
        "unsupported_gain",
        "UNKNOWN",
        dict(high_at_driver_v=3, high_path_delta_v=0.2),
        rule="passive_path",
    )
    probe(
        "disjoint_transfer", "FAIL", dict(high_path_delta_v=0.3), rule="high_transfer_v"
    )
    probe("missing_driver", "UNKNOWN", {}, missing=clk + "high_at_driver_v")
    probe(
        "known_driver_fail_even_without_rate",
        "FAIL",
        dict(high_at_driver_v=0.2, high_path_delta_v=3),
        rule="driver_swing_v",
        missing="SWD/clock_hz",
    )
    probe("unknown_load", "UNKNOWN", dict(load_pf=0), rule="active_load")
    probe(
        "static_demand_only",
        "UNKNOWN",
        dict(zero, sink_rating_ma=1, source_rating_ma=1),
        rule="clock_current_scope",
    )
    probe(
        "positive_but_inadequate_source",
        "FAIL",
        dict(zero, current_ma=0.002, sink_rating_ma=1, source_rating_ma=0.002),
        rule="source_charge_ma",
    )
    probe(
        "positive_but_inadequate_sink",
        "FAIL",
        dict(zero, current_ma=0.002, sink_rating_ma=0.002, source_rating_ma=1),
        rule="sink_charge_ma",
    )
    probe(
        "uncertain_load_corner",
        "UNKNOWN",
        dict(zero, current_ma=0.003, sink_rating_ma=0.003, source_rating_ma=0.003),
        rule="sink_charge_ma",
    )
    probe(
        "exact_upper",
        "PASS",
        dict(
            zero, current_ma=0.00306, source_rating_ma=0.00306, sink_rating_ma=0.00306
        ),
    )
    probe(
        "outward_error",
        "UNKNOWN",
        dict(
            zero,
            current_ma=0.00306,
            source_rating_ma=0.00306,
            sink_rating_ma=0.00306,
            load_pf=[10, 10, 1e-20],
        ),
        rule="source_charge_ma",
    )
    probe(
        "not_a_data_clock",
        "PASS",
        dict(
            zero, current_ma=0.00001, sink_rating_ma=0.00001, source_rating_ma=0.00001
        ),
        prefix="SWD.SWDIO.in/",
    )
    probe(
        "no_reset_duty",
        "UNKNOWN",
        inactive,
        prefix="NRST/",
        rule="activation_cycles_coverage",
    )
    probe(
        "no_boot_duty",
        "UNKNOWN",
        inactive,
        prefix="BOOT0/",
        rule="activation_cycles_coverage",
    )
    probe(
        "unproven_pulse",
        "UNKNOWN",
        dict(inrush_ma=0, pulse_rating_ma=0),
        prefix="NRST/",
        rule="inrush_ma_coverage",
    )
    probe(
        "underrated_reset",
        "FAIL",
        dict(dynamic_rated_cycles=0),
        prefix="NRST/",
        rule="capacitive_life",
    )
    for unit, signals in binding["ports"].items():
        for signal, wire in signals.items():
            for direction in wire["directions"]:
                prefix = ".".join((unit, signal, direction)) + "/"
                probe(
                    "inactive_" + prefix[:-1],
                    "FAIL",
                    zero,
                    prefix=prefix,
                    rule="active_driver",
                )
    return tests


def review(project, receipt_sha256, erc_sha256, scratch=None):
    actual = active.review(project, receipt_sha256, erc_sha256, scratch=scratch)
    pkg = project / "cold" / "initial" / "package"
    real = io.audit(pkg, receipt_sha256)
    source = actual["actual"]["binding"]
    identity = real["binding"]["identity"]
    for left, right in (
        ("revision", "revision"),
        ("receipt", "receipt_sha256"),
        ("routes", "routes_sha256"),
        ("source", "source_sha256"),
    ):
        need(source[left] == identity[right], "M02/M08 mismatch " + right)
    erc = app.read(project / "audit" / "electrical.json")["m02"]
    req = app.read(pkg.parent / "input.json")
    ctx = app.context(pkg, erc, req["common"])
    need(ctx["binding"] == source, "M02 test scope")
    chips = voltage_tests(ctx)
    # Run historical endpoint controls against the new decision function.
    previous = io.controls(pkg, receipt_sha256)
    tests = port_tests(real["binding"], real["conditional_dc_margins"])
    need(
        real == io.audit(pkg, receipt_sha256)
        and actual["actual"] == app.audit(pkg, erc, req["common"]),
        "test isolation",
    )
    return dict(
        schema="ApplicationConsistencyControls/1",
        identity=identity,
        actual=dict(m02=actual["actual"], m08=io.summary(real)),
        previous=dict(m02=actual["controls"], m08=previous),
        methods=real["methods"],
        synthetic=dict(m02=chips, m08=tests),
        scope="Offline rule controls. Synthetic fixtures never qualify an assembly. No build, hardware operation, product rating or measurement.",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--receipt-sha256", required=True)
    ap.add_argument("--erc-sha256", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = review(
        args.project, args.receipt_sha256, args.erc_sha256, scratch=args.out.parent
    )
    raw = json.dumps(
        result, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2
    )
    need(json.loads(raw) == result, "JSON round trip")
    with args.out.open("x", encoding="utf-8") as f:
        f.write(raw)
    print(
        result["actual"]["m02"]["missing"],
        result["actual"]["m08"]["status"],
        result["previous"]["m08"]["total"],
        result["previous"]["m08"]["individual_omissions"],
    )
    print(result["synthetic"]["m02"]["lattice"])
    for tests in (result["synthetic"]["m02"]["cases"], result["synthetic"]["m08"]):
        print(Counter(case["status"] for case in tests.values()))
