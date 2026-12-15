"""Clock-lattice and independent interval obstructions for the verified F0 board."""

from fractions import Fraction as Q
from math import ceil, floor, gcd
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_service_056 as svc  # noqa:E402
import clock_replay_057 as replay  # noqa:E402

need = svc.need
AHB = (1, 2, 4, 8, 16, 64, 128, 256, 512)
APB = (1, 2, 4, 8, 16)


def out(n):
    return dict(
        ratio=[n.numerator, n.denominator],
        up=ceil(n * 10**6) / 10**6,
        down=floor(n * 10**6) / 10**6,
    )


def scale_tree(f, min_kernel, max_freq, pins):
    """All physically distinct nominal multipliers for one source window.
    Collapse identical PLL outputs at HPRE/PPRE level for I2C1, which clocks
    from SYSCLK itself. This is an optimistic relaxation, not a route choice.
    """
    left, right = f
    paths = {}
    for pre, m in [(1, 1)] + [(p, j) for p in range(1, 17) for j in range(2, 17)]:
        i, j = Q(left, pre), Q(right, pre)
        if m > 1 and not (
            1_000_000 <= i <= j <= 24_000_000
            and 16_000_000 <= i * m <= j * m <= 48_000_000
        ):
            continue
        if j * m > max_freq:
            continue
        if pins == "I2C1":
            div = [(1, 1)]
        else:
            need(pins == "I2C2", "I2C mux")
            div = [(a, b) for a in AHB for b in APB]
        for a, b in div:
            scale = Q(m, pre * a * b)
            if left * scale >= min_kernel and right * scale <= max_freq:
                paths.setdefault(scale, []).append(dict(pre=pre, mul=m, ahb=a, apb=b))
    return paths


def point(clock, scale, target):
    h = clock * scale
    x = Q(h, target)
    n = ceil(x)
    need(
        n >= 1 and h / n <= target and (n == 1 or h / (n - 1) > target),
        "integer ceiling",
    )
    return dict(
        ticks=n,
        exact=x.denominator == 1,
        cycles_required=out(x),
        max_compliant_hz=out(h / n),
    )


def robust(scale, window, target):
    # Even an ideal oracle choosing the period count separately at every
    # static clock cannot beat min f/ceil(f/F). Test every jump from the
    # right; the endpoint f=F*k itself is allowed exactly.
    lo, hi = [scale * z for z in window]
    left, right = ceil(lo / target), ceil(hi / target)
    probes = [lo / left] + [Q(k * target, k + 1) for k in range(left, right)]
    fixed = lo / right
    adaptive = min(probes)
    need(0 < fixed <= adaptive <= target, "lattice order")
    return fixed, adaptive


def quantify(source, window, probe, target, kmin, kmax, pins):
    paths = scale_tree(window, kmin, kmax, pins)
    need(bool(paths), "empty lattice")
    ratings = []
    for mult, trials in sorted(paths.items()):
        fixed, adaptive = robust(mult, window, target)
        witness = point(probe, mult, target)
        ratings.append(
            dict(
                clock_ratio=out(mult),
                examples=trials,
                probe=witness,
                fixed_hz_limit=out(fixed),
                adaptive_hz_limit=out(adaptive),
            )
        )
    need(not any(t["probe"]["exact"] for t in ratings), "witness aligned")

    def best(key):
        return max(ratings, key=lambda r: Q(*r[key]["ratio"]))

    fixed, adaptive = best("fixed_hz_limit"), best("adaptive_hz_limit")
    return dict(
        source=source,
        window_hz=[out(v) for v in window],
        probe_hz=out(probe),
        kernel=pins,
        integer_paths=sum(map(len, paths.values())),
        distinct_rates=len(paths),
        fixed=dict(throughput_hz=fixed["fixed_hz_limit"], example=fixed["examples"][0]),
        adaptive=dict(
            throughput_hz=adaptive["adaptive_hz_limit"], example=adaptive["examples"][0]
        ),
        details=ratings,
    )


def interval(screen, edge, binding, row):
    # Deliberately drop the copper contribution and round loaded delays
    # down to picoseconds. This favors possible near-hits.
    z = screen["clock_tree"]["selected"]
    e = screen["electrical"]
    k = screen["limits"]
    P = Q(10**9, k["bus_hz"])
    fast, slow = edge["rise_30_70_ns"]
    wide = edge["wide_threshold_ns"]
    fall = e["sink"]["assumed_bus_fall_ns"]
    for v, w in [
        (fast, e["limits"]["fast_cross_ns"]),
        (slow, e["rise_ns"]),
        (wide, e["feedback"]["wide_threshold_ns"]),
    ]:
        svc.near(v, w)
    early = z["tick_ns"][0]
    high = ((z["presc"] + 1) * (z["sclh"] + 1) + z["dnf"] + 2) * early
    low = ((z["presc"] + 1) * (z["scll"] + 1) + z["dnf"] + 2) * early
    need(
        z["analog_filter"] is False and fall == 300 and k["bus_hz"] == 400000,
        "synchronizer domain",
    )
    svc.near(high - 600 - wide, z["margins_ns"]["early_high"])
    svc.near(low - 1300 - fall, z["margins_ns"]["early_low"])
    svc.near(high + low + fast, z["an4235_period_ns"][0])
    pull = Q(binding["pull"]["ohm"])
    tol = Q(binding["pull"]["tolerance_pct"], 100)
    tcr = Q(binding["pull"]["tcr_ppm_k"], 10**6)
    drift = 55 * tcr
    a, b = [pull * (1 + i * tol) * (1 + i * drift) for i in [-1, 1]]
    for r, s in zip((a, b), row["r_ohm"], strict=True):
        svc.near(float(r), s)
    v, w = [Q(str(x)) for x in k["rail_v"]]
    leak = Q(k["per_pin_ua"] * e["pins"], 10**6)
    cap = Q(str(binding["stimulus"]["total_pf"])) / 1000

    def timing(r, asym, lo, hi, screen_value):
        need(0 < lo < hi < asym, "threshold domain")
        ratio = (hi - lo) / (2 * asym - hi - lo)
        delay = 2 * r * cap * sum(ratio ** (2 * i + 1) / (2 * i + 1) for i in range(18))
        # Discard a sub-picosecond positive tail and round down. The
        # slow and wide calculations deliberately ignore all trace R.
        delay = Q(floor(delay * 1000), 1000)
        need(0 < delay <= Q(str(screen_value)), "reduced delay")
        return delay

    tr = timing(a, w + a * leak, 3 * v / 10, 7 * v / 10, fast)
    ts = timing(b, v - b * leak, 3 * w / 10, 7 * w / 10, slow)
    tw = timing(b, v - b * leak, 3 * v / 10, 7 * w / 10, wide)
    d = Q(600 + 1300) + Q(str(fall)) + tw
    tmin = d + tr
    # Longest corner includes the two extra synchronizer ticks. The relaxed
    # bound below drops both and the static dispersion, favoring feasibility.
    worst_model = d + ts + Q(str(fall))
    need(worst_model > tmin > P, "fast bound no longer obstructs")
    return dict(
        lower_ns=dict(fast=out(tr), slow=out(ts), wide=out(tw)),
        min_base_ns=out(d),
        min_pin_interval_ns=out(tmin),
        max_pin_hz=out(Q(10**9) / tmin),
        excess_ns=out(tmin - P),
        robust_box_min_longest_ns=out(worst_model),
        robust_box_hz_ceiling=out(Q(10**9) / worst_model),
        origin="early_high+early_low plus AN4235 pulse decomposition. An extra margin policy, not a physical law.",
        unchanged_margins_ns=z["margins_ns"],
    )


def controls(target):
    # Distinguish positive existence at one point, jittering averages and
    # true impossibility over an interval. None supplies installed evidence.
    exact = point(Q(8_000_000), Q(4), target)
    need(exact["exact"] and exact["ticks"] == 80, "crystal center")
    low = point(Q(7_999_999), Q(4), target)
    high = point(Q(8_000_001), Q(4), target)
    need(
        not low["exact"]
        and not high["exact"]
        and [low["ticks"], high["ticks"]] == [80, 81],
        "one-hertz counterexamples",
    )
    # A finite fractional divider can hit the average. At 32,000,004 Hz,
    # 99999 short cycles and one long cycle span exactly 0.25 s.
    f = Q(8_000_001) * 4
    den = Q(f, target).denominator
    short = floor(f / target)
    long_count = (f / target - short) * den
    need(long_count.denominator == 1 and 0 < long_count < den, "fractional cycle")
    total = short * den + int(long_count)
    need(f * den / total == target and f / short > target, "average vs maximum")
    # The modular result is bounded by the numerator. A much larger,
    # unimplemented rational transform can align that one off-center input.
    exact_unbounded = point(Q(8_000_001), Q(32_000_000, 8_000_001), target)
    need(exact_unbounded["exact"], "bounded model")
    # Test the subtle discontinuity at the right endpoint of a rate step.
    equal = robust(Q(4), (Q(7_999_999), Q(8_000_000)), target)
    jump = robust(Q(4), (Q(8_000_000), Q(8_000_001)), target)
    need(equal[1] > jump[1] and jump[1] == Q(32_000_000, 81), "right limit")
    return dict(
        center=exact,
        minus_one_hz=low,
        plus_one_hz=high,
        waveform_average=dict(
            cycles=den,
            extra_tick_cycles=int(long_count),
            mean_hz=target,
            short_hz=out(f / short),
            long_hz=out(f / (short + 1)),
        ),
        outside_numerator_domain=exact_unbounded,
        endpoint_jump_checked=True,
    )


def audit(package, expected_receipt=None, st=None):
    base = Path(package)
    raw = replay.current_inputs(base, expected_receipt)
    books = svc.feedback.catalogs(svc.LIB, Path(st) if st else None)
    packet = svc.load(base)
    binding, row, edge = svc.inspect(packet, books)
    c = packet["source"]["timing"]["contract"]
    k = c["limits"]
    fitted = binding["crystal"]
    selected = c["clock_tree"]["selected"]
    f = Q(fitted["frequency_hz"])
    target = k["bus_hz"]
    ppm = Q(fitted["ppm_pressure"], 10**6)
    need(
        f == 8_000_000
        and target == 400000
        and ppm * f >= 1
        and packet["source"]["timing"]["conditions"]["ambient_c"] == [0, 75]
        and k["pll_in_mhz"] == [1, 24]
        and k["pll_out_mhz"] == [16, 48]
        and k["max_hclk_mhz"] == k["max_apb1_mhz"] == 48
        and books[0]["min_fast_recv_mhz"] == 10,
        "F0 limits",
    )
    a, b = f * (1 - ppm), f * (1 + ppm)
    probe = f + 1
    need(
        a < probe <= b and gcd(int(probe), target) == 1 and target > 16,
        "modular obstruction",
    )
    rows = [
        quantify("HSE", (a, b), probe, target, 10**7, 48_000_000, pins)
        for pins in ("I2C1", "I2C2")
    ]
    # Stress at a single admissible offset, permitting even overlapping
    # prescaler changes that need not be valid over the full temperature set.
    witnesses = []
    for name, rate in [("HSE", probe), ("HSI", probe), ("HSI48", Q(47_999_999))]:
        need(gcd(int(rate), target) == 1, "coprime source")
        paths = scale_tree((rate, rate), 0, 48_000_000, "I2C2")
        # Also includes all I2C1 nominal SYSCLK options via AHB=APB=1, and
        # HSI direct. Relax the erratum, input duties and all analog delays.
        pts = [(mult, point(rate, mult, target)) for mult in paths]
        need(all(not row["exact"] for _, row in pts), "point exception")
        mult, best = max(pts, key=lambda p: Q(*p[1]["max_compliant_hz"]["ratio"]))
        witnesses.append(
            dict(
                source=name,
                stress_hz=int(rate),
                distinct_rates=len(paths),
                paths=sum(map(len, paths.values())),
                max_at_stress=best,
                example=paths[mult][0],
            )
        )
    mul = Q(
        selected["multiplier"], selected["pre"] * selected["ahb"] * selected["apb1"]
    )
    need(
        binding["clock_kernel"] == "PCLK"
        and selected["use_pll"]
        and f * mul == selected["pclk_hz"],
        "current kernel",
    )
    fixed, oracle = robust(mul, (a, b), target)
    result = dict(
        schema="HseLattice/1",
        identity=packet["identity"],
        receipt_pinned=raw["receipt_pinned"],
        st_raw_checked=bool(st),
        sources=books[0]["sources"],
        crystal=fitted,
        model_only=True,
        hardware=raw["hardware"],
        m06=raw["oscillator"],
        m07=raw["service"],
        unchanged_profiles=dict(
            kernel=binding["clock_kernel"],
            peripheral=binding["af"]["unit"],
            nominal_kernel_hz=selected["pclk_hz"],
            fixed_hz_ceiling=out(fixed),
            oracle_hz_ceiling=out(oracle),
        ),
        gate_policy_only=interval(c, edge, binding, row),
        hse_lattice=rows,
        ideal_single_source_witnesses=witnesses,
        counterexamples=controls(target),
        caveats=[
            "Per-cycle ceiling and floor together imply a point. Role and guaranteed minimum are extra requirements.",
            "Fixed equal pin delay in an ideal zero-jitter periodic digital corner, not an assumed measured waveform.",
            "Logic with independent time references, analog phase interpolation, external retiming and average-only limits are not excluded.",
            "No PLL duty, full MCU workload, drive, startup or mounted PVT claim. Clock-tree ceilings are optimistic relaxations.",
        ],
    )
    need(
        packet["identity"]
        == raw["identity"]
        == replay.current_inputs(base, expected_receipt)["identity"],
        "input changed",
    )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt")
    p.add_argument("--st", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--out", type=Path)
    mode.add_argument("--verify", type=Path)
    args = p.parse_args()
    report = audit(args.package, args.expect_receipt, args.st)
    if args.verify:
        svc.same(report, svc.read(args.verify), "clock tree report")
    elif args.out:
        need(
            not args.out.resolve().is_relative_to(args.package.resolve()),
            "package scope",
        )
        with args.out.open("x", encoding="utf8") as f:
            json.dump(report, f, sort_keys=True, allow_nan=False)
    else:
        print(json.dumps(report, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
