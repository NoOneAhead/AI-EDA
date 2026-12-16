"""Distributed passive I2C release, consistent thresholds and sampling ambiguity.
Run in repository root. Electrical model only, no change to contract status.
"""

import argparse
from fractions import Fraction as F
import json
from math import ceil, floor
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_rc_058 as rc  # noqa:E402
import clock_semantics_057 as semantics  # noqa:E402

svc, need, q = rc.svc, rc.need, rc.q


def up(x):
    return ceil(x * 10**6) / 10**6


def down(x):
    return floor(x * 10**6) / 10**6


def bound(rails, pulls, total_pf, path_ohm, leak_ua, vol, tick_ns, target_ns):
    """Rational inequalities for all finite, connected, singly pulled RC graphs.
    Each node has its own fixed absolute leakage budget. Time profiles are free.
    Both load and references are constant throughout one edge.
    """
    v, w = map(q, rails)
    a, b = map(q, pulls)
    c, d, i, h, tick, goal = (
        q(total_pf) / 1000,
        q(path_ohm),
        q(leak_ua) / 10**6,
        q(vol),
        q(tick_ns),
        q(target_ns),
    )
    low, top = 3 * v / 10, 7 * w / 10
    need(
        0 < v <= w
        and 0 < a <= b
        and c > 0
        and d > 0
        and i >= 0
        and 0 <= h < low
        and tick > 0
        and goal > 0,
        "RC domain",
    )
    delay = (b + d) * c
    drop = (b + d) * i
    A, B = v - drop, w + drop
    n = 32
    t0 = n * d * c
    # T=exp(-C^-1 G t), extended harmonically to zero-C nodes.
    # 0 <= 1 - T1 <= (n+1)d/a for 0 <= t <= n*d*c.
    nu = (n + 1) * d / a
    need(nu < 1, "insufficient scale separation")

    def early(z):
        return z + (B - z) * nu + d * i

    # C-weighted orthogonality to the first (strictly positive) mode
    # forces both signs. Pointwise fast Green diagonal <= d.
    tail = F(3, 8) ** n
    eta = d * i + (w + d * i) * tail
    fast_ceiling = early(low)
    need(fast_ceiling < 7 * v / 10 and A > top + eta, "unseparated thresholds")
    # U is the slowly varying signal. |U-Vnode| <= eta from t0 onwards.
    # U' >= (A-U)/delay, U' <= (B-U)/(a*c) while in this band.
    slow_slope = (A - top - eta) / delay
    # Different observations may have different slow mode amplitudes.
    # Normalise the first eigenvector to max=1. The pull current at its
    # root is <= 1/a, so path drops imply min >= 1 - d/a.
    # |U_i-Vpull| <= w+d*i+drop+eta by substochasticity and comparison.
    spread = d * (B + d * i + eta) / (a - d)
    low_start = max(3 * w / 10 + spread, fast_ceiling) + eta
    lo = rc.log_step(a * c, B, low_start, 7 * v / 10 - eta, False)
    late = rc.log_step(delay, A, low - eta - spread, top + eta, True)

    # First 30% reached early => its reference <= early_bound / 0.3.
    # U(t0) >= -d*i-eta. No assertion of monotonicity before t0.
    def early_high(skew):
        return min(top, 7 * fast_ceiling / 3 + 7 * skew / 10)

    def early_time(skew):
        return t0 + rc.log_step(delay, A, -d * i - eta, early_high(skew) + eta, True)

    def interval(hi):
        need(lo <= hi, "rise interval")
        return dict(
            rise_ns=rc.outer(lo, hi),
            target_margin_ns_down=down(goal - hi),
            covers_target=hi <= goal,
            covers_20_ns=lo >= 20,
            covers_32_ns=lo >= 32,
        )

    same = max(late, early_time(0))
    cross = max(late, early_time(w - v))
    skew = None
    if same <= goal:
        left, right = 0, floor((w - v) * 1000) + 1
        while left + 1 < right:
            mid = (left + right) // 2
            if early_time(F(mid, 1000)) <= goal:
                left = mid
            else:
                right = mid
        skew = left
    # Clamp only one driver for 4*d*C with all initial nodes in [0,w].
    # The free network with that node fixed has lambda_min >= 1/(d*C).
    hold_n = 4
    offset = d * (w / a + i) + w * F(3, 8) ** hold_n
    z = h + offset
    max_hold = (low - d * i - nu * B) / (1 - nu) - offset
    # Static leakage only: differentiate the homogeneous fast tail.
    slope = (A - top) / delay - (B + d * i) * tail / (d * c)
    width = 2 * eta / slow_slope
    held = dict(
        assumed_low_v=float(h),
        required_hold_ns_up=up(hold_n * d * c),
        release_max_v_up=up(z),
        early_max_v_up=up(early(z)),
        strict_clamp_ceiling_v_down=down(max_hold),
        drive_evidence=None,
        no_early_crossing=early(z) < low,
    )
    if early(z) < low:
        held.update(
            independent_thresholds=interval(late),
            static_min_slope_mv_per_ns_down=down(slope * 1000),
            no_static_recross_in_band=slope > 0,
            dynamic_residual_uv_up=up(eta * 10**6),
            fixed_threshold_ambiguity_ps_up=up(width * 1000),
            assumed_sampling_gap_ns_down=down(tick),
            ideal_sampler_no_recross=width < tick,
            joint_sample_uncertainty_budget_ns_down=down(tick - width),
            actual_receiver_evidence=None,
        )
    return dict(
        after_ns_up=up(t0),
        early_ceiling_v_up=up(fast_ceiling),
        slow_spatial_spread_uv_up=up(spread * 10**6),
        early_same_reference_high_threshold_v_up=up(early_high(0)),
        late_rise_ns_up=up(late),
        wide_start_same_reference=interval(same),
        wide_start_independent_thresholds=interval(cross),
        admissible_reference_increase_mv_grid=skew,
        short_low=held,
    )


def audit(package, receipt):
    base = Path(package)
    need(type(receipt) is str and len(receipt) == 64, "trusted receipt required")
    ident = rc.replay.current_inputs(base, receipt)
    pkt = svc.load(base)
    spec = semantics.parse(pkt["request"])
    books = svc.feedback.catalogs(svc.LIB, None)
    b, row, _ = svc.inspect(pkt, books)
    src = pkt["source"]
    prior = rc.envelope(src, b, row, books)
    rules = b["stimulus"]
    for key in ["bus_hz", "total_pf", "rise_limit_ns"]:
        need(spec[key] == rules[key], "changed stimulus")
    need(spec["crystal_hz"] == rules["hse_hz"], "different HSE")
    c = src["timing"]["contract"]
    k = c["limits"]
    choice = c["clock_tree"]["selected"]
    need(c["electrical"]["feedback"]["input_threshold_vdd"] == [0.3, 0.7], "thresholds")
    tick = F(10**9) / (q(row["kernel_hz"]) * (1 + q(row["ppm"]) / 10**6))
    svc.near(float(tick), row["fast_tick_ns"])
    lines = []
    for p in prior["lines"]:
        model = p["anonymous"]
        d = p["budget_with_signal_contact_ohm"]
        proof = bound(
            prior["rails_v"],
            prior["pull_ohm"],
            spec["total_pf"],
            d,
            model["aggregate_leak_ua"],
            k["vol_v"],
            tick,
            spec["rise_limit_ns"],
        )
        lines.append(
            dict(
                fitted=p["line"],
                path_ohm_up=d,
                prior_wide=model["arbitrary_start"],
                assumed_leak_ua=model["aggregate_leak_ua"],
                static_sink_margin_ma_down=model["sink_margin_ma_down"],
                release=proof,
            )
        )
    need(
        pkt["identity"]
        == ident["identity"]
        == rc.replay.current_inputs(base, receipt)["identity"],
        "package changed",
    )
    return dict(
        schema="DistributedRelease/1",
        status="CONDITIONAL_MODEL",
        identity=pkt["identity"],
        frozen=spec,
        contract_sha256=semantics.C0,
        public_sha256=semantics.P0,
        clock=dict(
            kernel=b["clock_kernel"],
            kernel_hz=row["kernel_hz"],
            ppm_pressure=row["ppm"],
            ticks=[row["min_ticks"], row["max_ticks"]],
            dnf=choice["dnf"],
            an4235_hz=choice["an4235_hz"],
            source=ident["signal"]["service"],
        ),
        m06=ident["oscillator"],
        m07=ident["service"],
        unverified=ident["signal"]["unverified"],
        hardware=ident["signal"]["hardware"],
        controller=books[0]["id"],
        host=prior["host"],
        pull=b["pull"],
        rails_v=prior["rails_v"],
        ambient_c=prior["local_pressure_c"],
        counterpart_pressure=prior["counterpart"],
        peer_installed=prior["peer_installed"],
        lines=lines,
        scope=[
            "One fixed pull supply and ground per edge. Arbitrary finite connected passive resistance graph, total shunt C fixed; no mutual C, L or extra drivers.",
            "Absolute per-node leakage budgets fixed throughout the edge. Their sum is the stated pressure. Actual transient ratings and off-board path unproved.",
            "Wide start: all capacitor voltages independently in [0,0.3*Vmin]. First 30% to permanent 70%; repeating thresholds are allowed.",
            "Same reference: one receiver reference chosen independently of pull. Even distinct observation nodes are allowed. Independent thresholds remain separately reported.",
            "Short low: only conditional on one node held in [0,VOL] before release and pre-hold [0,Vmax]. DC drive does not guarantee that waveform.",
            "Sampling: one fixed node and threshold, ideal sampling, conditional tick spacing. No assertion of receiver dynamics, falling edge, active service or clock amplitude.",
        ],
    )


def verify(package, receipt, stored):
    svc.same(audit(package, receipt), stored, "distributed release report")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt", required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--out", type=Path)
    g.add_argument("--verify", type=Path)
    a = p.parse_args()
    if a.verify:
        verify(a.package, a.expect_receipt, svc.read(a.verify))
        return
    data = audit(a.package, a.expect_receipt)
    if a.out:
        need(
            not a.out.resolve().is_relative_to(a.package.resolve()), "protected package"
        )
        with a.out.open("x", encoding="utf8") as f:
            json.dump(data, f, allow_nan=False, sort_keys=True, indent=2)
    else:
        print(json.dumps(data, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
