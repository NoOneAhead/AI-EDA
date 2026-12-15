"""Rational sufficient inequalities for the reduced Pierce circuit.
No guaranteed feedback minimum, gm ceiling, or package coupling is inferred.
"""

from argparse import ArgumentParser
from copy import deepcopy
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
import json
from math import ceil, floor, isqrt, tau
from pathlib import Path
from d_clock import check, require
from verify_d import examine

# D-clock/1 is the F072 + ABM7 8 MHz profile. The source reducer verifies the
# 18 pF rated assembly. These are the same crystal limits as in d_clock.
RATED = Q(18)
C0 = Q(7)
TAU_LO = Q("6.2831853071795864769252867665590057683")
TAU_HI = Q("6.2831853071795864769252867665590057684")


def number(v):
    return Q(str(v))


def interval(d):
    """Rational enclosure of the high-reactance zero of the susceptance."""
    (a, b), (c, e) = [
        [number(cap) + number(delta) for cap in d["cap_endpoints_pf"]]
        for delta in d["plate_delta_pf"]
    ]
    require(0 < a <= b and 0 < c <= e, "capacitance endpoints")
    u = number(d["anchor_pf"])
    lo = u + a * c / (a + c)
    hi = u + b * e / (b + e)
    r = number(d["max_esr_ohm"])
    tol = number(d["rated_positive_ppm"]) / 10**6
    require(0 <= tol < 1 and r > 0, "frequency or resistance limits")
    fast = number(d["frequency_hz"]) * (1 + tol)
    slow = number(d["frequency_hz"]) * (1 - tol)
    max_t = (C0 + max(hi, RATED)) / 10**12
    root = 1 - 4 * (TAU_HI * fast * max_t * r) ** 2
    require(root > 0, "resonance overlap")
    root_low = Q(isqrt(floor(root * 10**36)), 10**18)
    require(2 * root_low >= 1, "outside concave power bound")
    exponent = 1 / (2 * root_low)
    # x^p <= 1+p*(x-1) for x>=1, 0<p<=1. Use the reciprocal for
    # the lower-frequency end so every arithmetic operation is rational.
    f0 = slow / (1 + exponent * max(0, hi / RATED - 1))
    f1 = fast * (1 + exponent * max(0, RATED / lo - 1))
    require(2 * TAU_HI * f1 * max_t * r < 1, "loaded branch not separated")
    f0 = 1000 * floor(f0 / 1000)
    f1 = 1000 * ceil(f1 / 1000)
    require(f0 > 0, "positive frequency")
    return dict(
        low=lo,
        high=hi,
        half=max(abs(a - e), abs(b - c)) / 2,
        hz=[f0, f1],
        anchor=u,
        loss=r + number(d["t0_copper_ohm"]),
        minimum_us=1000 * number(d["gm_ma_v"]),
    )


def lower(box, kmax, gmax_us, rf_min):
    require(0 <= kmax <= box["anchor"] and rf_min > 0, "coupling or feedback bounds")
    require(box["loss"] > 0 and gmax_us >= box["minimum_us"] > 0, "gm or loss interval")
    wlo = TAU_LO * box["hz"][0]
    whi = TAU_HI * box["hz"][1]
    t0, t1 = box["low"] - kmax, box["high"]
    require(0 < t0 <= t1, "effective shunts")
    ab0 = 4 * t0**2 / 10**24
    # 2t(t+sqrt(t²+j²)) <= 4t²+j², j=(a-b)/2.
    ab1 = (4 * t1**2 + box["half"] ** 2) / 10**24
    X = 10**12 / (wlo * t0)
    S = whi * (C0 + kmax) / 10**12
    gl = box["minimum_us"] / 10**6 / (whi**2 * ab1)
    gh = number(gmax_us) / 10**6 / (wlo**2 * ab0)

    def solve(g, k):
        norm = g**2 + X**2
        denom = 1 + 2 * (X * S - g * k) + norm * (k * k + S * S)
        require(denom > 0, "feedback pole")
        return (g - k * norm) / (box["loss"] * denom)

    # For any nonnegative target, the inequality is separately concave
    # in g and k after multiplication by the positive denominator. It
    # decreases in X and S. Thus only four vertex checks are necessary.
    r = min(solve(g, k) for g, k in product((gl, gh), (Q(0), Q(1, rf_min))))
    return r if r >= 0 else None


def rounded(r):
    return None if r is None else floor(r * 10**9) / 10**9


def last(start, end, test):
    if not test(start):
        return None
    if test(end):
        return end
    while end - start > 1:
        m = (end + start) // 2
        if test(m):
            start = m
        else:
            end = m
    return start


def independent(d, b, kmax, gmax, rf, minimum):
    """Direct nodal KCL on a subset of the enclosed box."""
    if minimum is None:
        return None
    samples = 0
    smallest = None
    for ci, co, c0, hz, gm, k, feedback in product(
        d["cap_endpoints_pf"],
        d["cap_endpoints_pf"],
        (0.0, float(C0)),
        b["hz"],
        {float(gmax) / 1e6, float(b["minimum_us"]) / 1e6},
        [float(kmax * j / 8) for j in range(9)],
        (0.0, 1 / rf),
    ):
        a = ci + d["plate_delta_pf"][0]
        z = co + d["plate_delta_pf"][1]
        t = d["anchor_pf"] + a * z / (a + z) - k
        extra = t - (a + z) * 0.5 + (t * t + ((a - z) * 0.5) ** 2) ** 0.5
        w = tau * hz
        y = complex(feedback, w * (c0 + k) * 1e-12)
        aa, ab, ba, bb = (
            1j * w * (a + extra) * 1e-12 + y,
            -y,
            gm - y,
            1j * w * (z + extra) * 1e-12 + y,
        )
        det = aa * bb - ab * ba
        vinput = (bb + ab) / det
        voutput = -(aa + ba) / det
        value = -(vinput - voutput).real / float(b["loss"])
        require(value + 1e-10 >= float(minimum), "vertex certificate contradicted")
        smallest = value if smallest is None else min(smallest, value)
        samples += 1
    return dict(points=samples, lowest_sample=smallest)


def sensitivity(d, obs, extra, gm_max_ms, rf_min):
    check(d)
    require(number(d["t0_copper_ohm"]) >= 0, "negative copper loss")
    require(extra >= 0 and rf_min > 0, "nonphysical exposure")
    b = interval(d)
    gm = b["minimum_us"] if gm_max_ms is None else 1000 * gm_max_ms
    # Decimal verification permits <1e-10 pF drift from the independent
    # integral. Enclose this drift before rounding upward in 1e-6 pF.
    peak = max(number(c["levels"][-1]["upper_pf"]) for c in obs["cases"])
    board = Q(ceil((peak + Q(1, 10**10)) * 10**6), 10**6)
    kmax = board + extra
    target = 5
    m = lower(b, kmax, gm, rf_min)

    def good(k, g):
        value = lower(b, k, g, rf_min)
        return value is not None and value > target

    edge = last(0, floor(b["anchor"] * 10**6), lambda i: good(Q(i, 10**6), gm))
    # Bracket the high-gm boundary without assuming an arbitrary silicon
    # ceiling. This is a separate search from the maximum coupling.
    start = ceil(b["minimum_us"])
    end = 2 * start
    for _ in range(60):
        if not good(kmax, end):
            break
        end *= 2
    else:
        raise ValueError("unbracketed gm test")
    g_edge = last(start, end, lambda i: good(kmax, i))
    return dict(
        conditional=True,
        guaranteed=False,
        measured=False,
        load_pf=[floor(b["low"] * 10**9) / 1e9, ceil(b["high"] * 10**9) / 1e9],
        frequency_enclosure_hz=b["hz"],
        copper_and_motional_loss_ohm=float(b["loss"]),
        board_upper_pf=float(board),
        extra_pf=float(extra),
        mutual_upper_pf=float(kmax),
        anchor_pf=float(b["anchor"]),
        gm_ms=[float(b["minimum_us"] / 1000), float(gm / 1000)],
        assumed_feedback_lower_ohm=rf_min,
        ratio_lower_floor=rounded(m),
        strict_ratio_target=target,
        sufficient_in_assumed_box=good(kmax, gm),
        independently_varied_limits=dict(
            total_mutual_pf_at_selected_gm=None if edge is None else edge / 10**6,
            gm_ms_at_selected_mutual=None if g_edge is None else g_edge / 1000,
        ),
        kcl_crosscheck=independent(d, b, kmax, gm, rf_min, m),
        exclusions=[
            "outside named material and geometry cases",
            "package and installed coupling beyond assumed range",
            "silicon gm ceiling or feedback floor guarantee",
            "active loop frequency, nonlinear drive and actual startup",
        ],
    )


def negatives(path, d, obs):
    rejected = []

    def expect(label, fn):
        try:
            fn()
        except ValueError:
            rejected.append(label)
            return
        raise ValueError("accepted invalid " + label)

    anchor = number(d["anchor_pf"])
    rf = 200000
    expect("over_anchor", lambda: sensitivity(d, obs, anchor, None, rf))
    expect("negative_extra", lambda: sensitivity(d, obs, -1, None, rf))
    expect(
        "gm_reversed", lambda: sensitivity(d, obs, Q(0), number(d["gm_ma_v"]) / 2, rf)
    )
    expect("feedback", lambda: sensitivity(d, obs, Q(0), None, 0))
    expect("resonance_overlap", lambda: interval(dict(d, max_esr_ohm=10**12)))
    expect("mismatch_input", lambda: examine(path, d, dict(obs, input_sha256="")))
    expect("mismatch_revision", lambda: examine(path, d, dict(obs, revision="")))
    expect("false_claim", lambda: examine(path, d, dict(obs, guaranteed=True)))
    bad = deepcopy(obs)
    bad["cases"][0]["levels"][-1]["upper_pf"] = 0
    expect("energy", lambda: examine(path, d, bad))
    bad = deepcopy(obs)
    bad["cases"][-1]["levels"].pop()
    expect("grid", lambda: examine(path, d, bad))
    # A very low feedback resistance is physically different from an
    # invalid interval. It must yield an insufficient result, not a PASS.
    require(
        not sensitivity(d, obs, Q(0), None, 1)["sufficient_in_assumed_box"],
        "feedback stress",
    )
    return rejected


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--result", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--extra-pf", type=Q, default=Q(0))
    p.add_argument("--gm-max-ms", type=Q)
    p.add_argument("--feedback-min-ohm", type=int, default=200000)
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    src = a.input.read_bytes()
    data = json.loads(src)
    raw = a.result.read_bytes()
    report = json.loads(raw)
    check(data)
    err = examine(a.input, data, report)
    require(sha256(src).hexdigest() == report["input_sha256"], "input changed")
    result = sensitivity(data, report, a.extra_pf, a.gm_max_ms, a.feedback_min_ohm)
    result.update(
        schema="D-clock/continuous/1",
        revision=data["revision"],
        routes_sha256=data["routes_sha256"],
        input_sha256=report["input_sha256"],
        result_sha256=sha256(raw).hexdigest(),
        continuous_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        verify_sha256=sha256(
            Path(__file__).with_name("verify_d.py").read_bytes()
        ).hexdigest(),
        energy_discrepancy_pf=err,
        trials=report["trials"],
        rejected=negatives(a.input, data, report) if a.mutate else [],
    )
    with a.out.open("x", encoding="utf8", newline="\n") as fh:
        json.dump(result, fh, indent=2, allow_nan=False)
        fh.write("\n")
    print(
        result["revision"],
        result["ratio_lower_floor"],
        result["sufficient_in_assumed_box"],
    )


if __name__ == "__main__":
    main()
