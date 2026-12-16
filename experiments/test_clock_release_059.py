"""Adverse cases and closed-form checks. No board solve, no input writes."""

import argparse
from copy import deepcopy
from fractions import Fraction as F
import json
import math
from pathlib import Path
import clock_release_059 as rel

need, svc = rel.need, rel.svc


def first_cross_counterexample():
    # A--B--C, 1/1/118 pF, one pull and a 10 uA sink at A.
    # Initial A and B almost at 30% while C is discharged. This is an
    # intentionally extreme mathematical witness, not an operating point.
    v, w, R, r = map(F, ["3.201", "3.399", "1827.999", "0.07"])
    A = v - R / F(100000)
    lo, hi = 3 * v / 10, 7 * w / 10
    delay = F(1, 10**9)
    eps = F(1, 10**10)
    ca = cb = F(1, 1000)
    c = F(120, 1000)
    # Starting at lo-eps, assume A stays <=lo. 0<=C<=B<=A<=Ainf is
    # invariant. B(t)>=lo-eps-Ainf*t/(r*Cb). Therefore A must cross.
    min_slope = ((A - lo) / R - (eps + A * delay / (r * cb)) / r) / ca
    need(min_slope * delay > eps, "first crossing")
    # M'= (Ainf - Va)/(R*c) <= (Ainf-M)/(R*c) because Va >= M.
    # C reaches hi no earlier than the uniform scalar bound.
    mean = (lo - eps) * (ca + cb) / c
    ratio = (A - mean) / (A - hi)
    # Independent lower log via 1/(1-u^2) >= sum_{k=0}^15 u^(2k).
    x = (ratio - 1) / (ratio + 1)
    need(0 < x < 1, "log")
    t = R * c * 2 * sum(x**k / k for k in range(1, 32, 2))
    need(t - delay > 300, "independent pressure truly can exceed 300 ns")
    return dict(
        early_30_before_ns=float(delay), different_rail_rise_ns_down=rel.down(t - delay)
    )


def recross():
    # Observe a zero-C leaf of the lumped network. A +10 to -10uA
    # jump there at root threshold gives an immediate downward crossing,
    # then a final upward crossing. Only the ideal sampler is monotone.
    a = 3.201
    r, d, c = 1827.999, 0.14, 0.12
    i = 1e-5
    level = 1.5
    left = r * c * math.log1p(d * i / (a + r * i - level))
    right = -r * c * math.log1p(-d * i / (a - r * i - level))
    profile = rel.bound([3.201, 3.399], [1772.199, r], 120, d, 20, 0.4, 31, 300)
    proof = profile["short_low"]
    need(
        left > 0
        and right > 0
        and (left + right) * 1000 < proof["fixed_threshold_ambiguity_ps_up"],
        "recross duration",
    )
    need(
        proof["ideal_sampler_no_recross"] and proof["actual_receiver_evidence"] is None,
        "credit",
    )
    return (left + right) * 1000


def two_nodes():
    # Independent closed-form solution with both capacitors positive.
    # Root starts discharged, remote at/near the low bound and vice versa.
    tested = 0
    for R, rail in [(1772.199, 3.399), (1827.999, 3.201)]:
        d = 0.14
        proof = rel.bound(
            [3.201, 3.399], [1772.199, 1827.999], 120, d, 20, 0.4, 31, 300
        )
        limits = proof["short_low"]["independent_thresholds"]["rise_ns"]
        for load in [0.01, 1, 60, 119, 119.99]:
            x = load / 1000
            y = 0.12 - x
            trace = (1 / R + 1 / d) / x + 1 / (d * y)
            fast = (trace + math.sqrt(trace * trace - 4 / (R * d * x * y))) / 2
            slow = 1 / (R * d * x * y * fast)
            for amp in [-1e-5, 0, 1e-5]:
                vstar = rail + 2 * R * amp
                for v0, v1 in [(0, 0.4), (0.4, 0), (0.4, 0.4)]:
                    probes = []
                    for init, deriv, final in [
                        (v0, ((rail - v0) / R + (v1 - v0) / d + amp) / x, vstar),
                        (v1, ((v0 - v1) / d + amp) / y, vstar + d * amp),
                    ]:
                        delta = final - init
                        b = (deriv - slow * delta) / (fast - slow)

                        def crossing(
                            level, term=b, end=final, start=delta, rate=slow, pole=fast
                        ):
                            low, high = 0, 600
                            for _ in range(64):
                                m = (low + high) / 2
                                if (
                                    end
                                    - (start - term) * math.exp(-m * rate)
                                    - term * math.exp(-m * pole)
                                    < level
                                ):
                                    low = m
                                else:
                                    high = m
                            return high

                        probes.append(crossing)
                    for first in probes:
                        for second in probes:
                            for ref0, ref1 in [
                                (3.201, 3.399),
                                (3.399, 3.201),
                                (3.3, 3.3),
                            ]:
                                t = second(0.7 * ref1) - first(0.3 * ref0)
                                need(limits[0] <= t <= limits[1], "exact response")
                                tested += 1
    return tested


def audit(package, receipt):
    result = rel.audit(package, receipt)
    errors = []

    def reject(label, f):
        try:
            f()
        except (KeyError, ValueError):
            errors.append(label)
        else:
            raise AssertionError(label)

    reject("wrong receipt", lambda: rel.audit(package, "0" * 64))
    reject("missing receipt", lambda: rel.audit(package, None))
    pkg = svc.load(package)
    bad = deepcopy(pkg["request"])
    bad["text"] = bad["text"].replace("120 pF", "60 pF")
    reject("shrunk load", lambda: rel.semantics.parse(bad))

    def check(path, val):
        tamper = deepcopy(result)
        p = tamper
        for key in path[:-1]:
            p = p[key]
        p[path[-1]] = val
        reject(
            str(path), lambda: svc.same(result, tamper, "distributed release report")
        )

    check(["m07", "guaranteed_hz"], 400000)
    check(["m06", "status"], "PASS")
    check(["peer_installed"], True)
    check(["lines", 0, "fitted", "wire_ohm"], 0)
    check(
        ["lines", 0, "release", "wide_start_independent_thresholds", "covers_target"],
        not result["lines"][0]["release"]["wide_start_independent_thresholds"][
            "covers_target"
        ],
    )
    check(["lines", 1, "release", "short_low", "drive_evidence"], "PASS")
    check(["lines", 1, "release", "short_low", "actual_receiver_evidence"], "PASS")
    check(["identity", "routes_sha256"], "0" * 64)
    check(["unverified"], [])

    def solve(**values):
        return rel.bound(
            **(
                dict(
                    rails=[3.201, 3.399],
                    pulls=[1772.199, 1827.999],
                    total_pf=120,
                    path_ohm=0.14,
                    leak_ua=20,
                    vol=0.4,
                    tick_ns=31,
                    target_ns=300,
                )
                | values
            )
        )

    for field, val in [
        ("rails", [3.4, 3.2]),
        ("total_pf", 0),
        ("pulls", [200, 100]),
        ("path_ohm", 0),
        ("leak_ua", -1),
        ("leak_ua", 600),
        ("vol", 1),
        ("tick_ns", True),
    ]:
        reject(field + str(val), lambda k=field, v=val: solve(**{k: v}))
    need(
        not solve(total_pf=180)["wide_start_same_reference"]["covers_target"],
        "inflated C",
    )
    need(
        not solve(tick_ns=0.00001)["short_low"]["ideal_sampler_no_recross"],
        "quick sampler",
    )
    hold = solve(vol=0.9)["short_low"]
    need(
        not hold["no_early_crossing"] and "independent_thresholds" not in hold,
        "inadequate hold",
    )
    need(
        solve(rails=[3.3, 3.3])["wide_start_independent_thresholds"]["covers_target"],
        "single rail",
    )
    return dict(
        rejected=len(errors),
        closed_form_samples=two_nodes(),
        first_cross=first_cross_counterexample(),
        raw_recross_ps=recross(),
        board=result["identity"]["revision"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt", required=True)
    args = p.parse_args()
    print(json.dumps(audit(args.package, args.expect_receipt), sort_keys=True))
