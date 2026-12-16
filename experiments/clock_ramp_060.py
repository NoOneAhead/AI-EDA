"""Output conductance envelope for the unchanged F0 net. NOT a signed driver model."""

from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path
import argparse
import json

import clock_host_060 as h

q, need, j, svc, span = h.q, h.need, h.j, h.svc, h.span
up, down = h.up, h.down
G = 10**12
V = 10**9


def step(y, source, conductance, c, upper):
    # Integer enclosure of a scalar affine flow. All time is relative to
    # the onset of the sink. 1/(1+x) <= (1-exp(-x))/x <= 1 for x>0.
    rem = source - conductance * y
    den = c + (conductance if (rem < 0 if upper else rem >= 0) else 0)
    return y - ((-rem) // den) if upper else y + rem // den


def initial(m, hist, delta):
    # At t=-hist a point has reached 0.7*Vmin. No other drivers until t=0.
    x = q(hist) / ((m.b + m.d) * m.c)
    need(0 <= x < 8, "high prehistory")
    return (
        m.low - (m.low - 7 * m.v / 10 + delta) / (1 + h.exp_minus_one(x, False))
        if x
        else 7 * m.v / 10 - delta
    )


def crossing(m, slopes, hold_ns=100, steady=(20, 40), peak_ma=25, sub=4):
    # g_min(t) <= g_driver(t) <= g_max(t) including limiting plateaus.
    # slope in microSiemens/ns. Final conductance in mS. Non-negative pad.
    sl, sh = j.pair(slopes)
    gl, gh = j.pair(steady)
    need(
        10 <= sl <= sh <= 1000
        and 20 <= gl <= gh <= 40
        and 0 < peak_ma <= 25
        and type(sub) is int
        and 1 <= sub <= 32,
        "driver domain",
    )
    jb = q(peak_ma) / 1000
    eta, s = m.envelope(jb)
    delta = eta + s
    x = initial(m, hold_ns, delta)
    need(x > 7 * m.w / 10 + delta, "need more time high")
    # All driven and threshold nodes use the same dominant mode U_driver.
    # U strictly positive by the computed lower comparison flow.
    center_lo = floor(V * x)
    center_hi = ceil(V * (m.top + eta))
    error = ceil(V * eta)
    # Conductance bounds for the pull term and local driver projection.
    mfac = (1 - m.d / m.a) ** 2
    ga = F(1) / (m.b + m.d)
    gb = F(1) / m.a
    pglo = floor(G * ga)
    pghi = ceil(G * gb)
    imin = floor(G * V * (ga * m.v - m.leak / mfac))
    imax = ceil(G * V * (gb * m.w + m.leak / mfac))
    kl = sl * 10**6 * mfac / sub
    kh = sh * 10**6 / mfac / sub
    caplo = floor(gl * 10**9 * mfac)
    caphi = ceil(gh * 10**9 / mfac)
    c = G * m.c * sub
    need(c.denominator == 1, "time quantum")
    c = int(c)
    plateau = ceil(gh * 1000 * sub / sl)
    end = plateau + 64 * sub
    limits = (
        (ceil((7 * m.w / 10 + delta) * V), floor((7 * m.v / 10 - delta) * V)),
        (ceil((3 * m.w / 10 + delta) * V), floor((3 * m.v / 10 - delta) * V)),
        (ceil((F(2, 5) + delta) * V), floor((F(2, 5) - delta) * V)),
        (ceil((F(1, 5) + delta) * V), floor((F(1, 5) - delta) * V)),
    )
    early = [end] * len(limits)
    late = [0] * len(limits)
    peak = 0
    slow = float("inf")
    res_lo, res_hi = 0, 0
    for n in range(end):
        # On each interval freeze the smallest and largest possible conductances.
        low = min(caplo, kl.numerator * n // kl.denominator)
        high = min(caphi, -(-kh.numerator * (n + 1) // kh.denominator))
        a = step(center_lo, imin - high * error, pghi + high, c, False)
        b = step(center_hi, imax + low * error, pglo + low, c, True)
        small, big = min(a, center_lo), max(b, center_hi)
        need(
            error < small <= big and a <= b and pglo + low < c and pghi + high < c,
            "comparison",
        )
        # In case initial Y was not the steady high voltage the upper
        # bound may overrun B. The full physical envelope still applies.
        peak = max(peak, high * (big + error))
        if small <= limits[0][0] and big >= limits[1][1]:
            largest_gap = max(small, limits[1][1])
            slow = min(slow, (pglo + low) * largest_gap - imax - low * error)
        for qn, (e, late_limit) in enumerate(limits):
            if small <= e and early[qn] == end:
                early[qn] = n
            if big >= late_limit:
                late[qn] = n + 1
        center_lo, center_hi = a, b
        if n == end - 1:
            # Constant future brackets. Include both endpoints and asymptotes.
            res_lo = (imin - high * error) // (pghi + high)
            res_hi = -(-(imax + low * error) // (pglo + low))
            peak = max(peak, high * (res_hi + error))
            need(res_lo > error and max(b, res_hi) < limits[-1][1], "persistent low")
    need(
        all(e <= last < end for e, last in zip(early, late, strict=True)),
        "unresolved crossing",
    )
    window = [(F(lo, sub), F(hi, sub)) for lo, hi in zip(early, late, strict=True)]
    fall = window[1][0] - window[0][1], window[1][1] - window[0][0]
    max_ma = F(peak * 1000, G * V)
    slope = F(slow * sub, c * V)
    z = F(1, 5)
    tail = h.rc.log_step(
        m.a * m.c, m.w, z, F(2, 5) - m.d * (m.w - z) / m.a - (m.b + m.d) * m.leak, False
    )
    tail_peak = max(gh * z, 1000 * (m.w / m.a + m.leak))
    return dict(
        turnoff_sink_ma_up=up(tail_peak),
        off_tail_limit_ns_down=down(tail),
        on_to_02v_ns=span(window[3]),
        dwell_before_turnoff_ns_up=up(window[3][1] + 4 * m.c * m.d),
        dominant_fall_slope_mv_ns_down=down(slope * 1000),
        ideal_single_threshold_recross_ns_up=up(2 * delta / slope)
        if slope > 0
        else None,
        upper_sink_ma=up(max_ma),
        amplitude_assumption_closed=max_ma <= peak_ma,
        covers_8ma_ceiling=max_ma <= 8,
        fall_ns=span(fall),
        on_to_70_ns=span(window[0]),
        on_to_30_ns=span(window[1]),
        on_to_04v_ns=span(window[2]),
        full_low_time_ns_up=up(window[2][1] + 4 * m.c * m.d),
        earliest_dominant_high_v_down=down(x),
        end_voltage_v_up=up(F(max(center_hi, res_hi), V) + delta),
        measured_error_mv_up=up(1000 * delta),
        covers_32_to_250=32 <= fall[0] <= fall[1] <= 250,
    )


def fixture(slopes):
    # Abstract unpulled 50 pF discharge, Figure 24 90->10%. Timing compatibility only.
    from math import isqrt

    a, b = (v / 10**6 for v in j.pair(slopes))
    need(0 < a <= b, "slope")

    def when(level, rate, upper):
        val = h.rc.log_step(F(1), F(1), F(0), 1 - level, upper) * F(1, 10) / rate
        # The minimum plateau must not clip the respective bounding ramp.
        need(rate**2 * val <= F(20, 1000) ** 2, "fixture saturation")
        n = isqrt(floor(val * 10**16))
        return F(n + int(upper), 10**8)

    span90_10 = (
        when(F(1, 10), b, False) - when(F(9, 10), a, True),
        when(F(1, 10), a, True) - when(F(9, 10), b, False),
    )
    return dict(
        ideal_50pf_90_10_ns=span(span90_10),
        under_125ns_screen=span90_10[1] <= 125,
        compatible_static_8ma_at_max_ohm=50,
        compatible_static_20ma_vol_v=1.0,
        production_evidence=False,
    )


def replay(p, k, z, offer, rows):
    a, b = j.ticks(p["clock"]["ppm_pressure"], q(k["pll_jitter_ps"]) / 1000)
    tx = b * (z["sdadel"] * (z["presc"] + 1) + z["dnf"] + 4)
    lines = []
    for net, row in zip(("SCL", "SDA"), rows, strict=True):
        cfg = offer[net]
        fall = j.pair(cfg["fall_ns"])
        loaded = j.pressure(row, p, True, fall, fall)
        loaded.validate()
        lines.append(
            j.Line(
                loaded.rise,
                loaded.wide,
                loaded.onset,
                loaded.to_high,
                fall,
                F(300),
                fall,
            )
        )
    rate = j.status(j.evaluate(z, (a, b), lines, F(32), F(32)))
    strict = h.external_bound(z, (a, b), *lines, 260)
    noaf = h.external_bound(z, (a, b), *lines, 0)
    onset = q(offer["SDA"]["on_to_30_ns"][1])
    off = q(offer["SDA"]["off_tail_limit_ns_down"])
    from_off = off + lines[1].to_high
    need(
        rate["addressed"]["cross_pressure_in_model"] == strict["necessary_window"],
        "counter disagreement",
    )
    return dict(
        controller=rate["controller"],
        board_as_target=strict,
        filter_off=noaf,
        active_lines=[j.line_report(x) for x in lines],
        assert_lag_after_tx_and_260ns_down=down(900 - tx - 260 - onset),
        turnoff_lag_after_tx_and_tail_ns_down=down(900 - tx - from_off),
        stronger_turnoff_lag_including_260ns_down=down(900 - tx - 260 - from_off),
        tx_count_delay_ns_up=up(tx),
        minimum_on_ns_up=max(x["dwell_before_turnoff_ns_up"] for x in offer.values()),
        nonincreasing_turnoff_tail_ns_down=min(
            x["off_tail_limit_ns_down"] for x in offer.values()
        ),
    )


def release_bound(m, plateau_max_ms, leak_ua, offset_mv):
    # During self-driven ACK the off state follows a known lower voltage.
    # Only one driver; remote reference offset is a receiver threshold offset.
    g, i, offset = q(plateau_max_ms) / 1000, q(leak_ua) / 10**6, q(offset_mv) / 1000
    need(
        F(20, 1000) <= g <= F(40, 1000)
        and 0 <= i <= m.leak
        and 0 <= offset <= 7 * (m.w - m.v) / 10,
        "release tolerance",
    )
    # Fractional-linear ratio in V for constant offset: endpoints suffice.
    starts = []
    times = []
    for v in (m.v, m.w):
        floor_v = v / (1 + g * (m.b + m.d)) - (1 / g + m.d) * i
        # Initial high is above the entire auxiliary DC lower solution.
        upper = v * (1 + g * m.d) / (1 + g * m.a)
        need(0 < floor_v <= upper < F(2, 5), "precharge")
        delta = m.d * (v - floor_v) / m.b
        starts.append(floor_v)
        # y(t)>=v-2delta - (v-delta-floor_v) exp(-t/bc) - (b+d)i
        t = h.rc.log_step(
            m.b * m.c,
            v - delta,
            floor_v,
            7 * v / 10 + offset + delta + (m.b + m.d) * i,
            True,
        )
        times.append(t)
    return min(starts), max(times)


def extra_guard(m, z, tick):
    time = 900 - 260 - (z["sdadel"] * (z["presc"] + 1) + z["dnf"] + 4) * tick[1]
    need(time > 0, "no launch time")

    def sample(plateau, leak, offset, latency):
        y, t = release_bound(m, plateau, leak, offset)
        need(0 <= q(latency) <= 10, "tail")
        return dict(
            max_millisiemens=float(plateau),
            leak_total_ua=float(leak),
            high_offset_mv=float(offset),
            total_lag_and_tail_ns=float(latency),
            start_min_mv_down=down(y * 1000),
            upper_release_ns=up(t),
            extra_guard_margin_ns_down=down(time - t - q(latency)),
        )

    def bracket(hi, condition):
        if not condition(0):
            return None
        if condition(hi):
            return dict(max_grid=hi, next_outside=None)
        lo = 0
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if condition(mid):
                lo = mid
            else:
                hi = mid
        need(condition(lo) and not condition(hi), "boundary")
        return dict(max_grid=lo, next_outside=hi)

    g0 = F(20, 1000)
    need(
        m.leak < m.v * (m.b + m.d) * g0 * g0 / (1 + g0 * (m.b + m.d)) ** 2,
        "precharge monotonicity",
    )

    # Inverse for one variable at a time. These limits are NOT simultaneous.
    def fits(g, i, d):
        return release_bound(m, g, i, d)[1] + 1 <= time

    return dict(
        guarded_budget_ns_down=down(time),
        old_pressure=sample(40, m.leak * 10**6, 700 * (m.w - m.v), 0),
        same_reference=sample(40, m.leak * 10**6, 0, 0),
        narrower_drive_only=sample(22, m.leak * 10**6, 0, 0),
        hypothetical_receiver=sample(22, 2, 1, 1),
        offset_uv_at_22ms_2ua_1ns=bracket(
            floor(700000 * (m.w - m.v)), lambda n: fits(22, 2, F(n, 1000))
        ),
        leakage_na_at_22ms_1mv_1ns=bracket(
            floor(m.leak * 10**9), lambda n: fits(22, F(n, 1000), 1)
        ),
        plateau_microsiemens_above_20000_at_2ua_1mv_1ns=bracket(
            20000, lambda n: fits(20 + F(n, 1000), 2, 1)
        ),
        actual_drive_and_peer_verified=False,
    )


def audit(package, receipt, st=None):
    p = j.release.audit(Path(package), receipt)
    packet = svc.load(Path(package))
    src = packet["source"]
    c = src["timing"]["contract"]
    z, k = c["clock_tree"]["selected"], c["limits"]
    refs = h.materials(src, p, st, None)
    need(
        packet["identity"] == p["identity"]
        and p["frozen"]["total_pf"] == 120
        and p["pull"]["ohm"] == 1800
        and p["frozen"]["bus_hz"] == 400000
        and p["frozen"]["rise_limit_ns"] == 300
        and p["frozen"]["role"] is None
        and not p["peer_installed"]
        and k["vol_v"] == 0.4
        and k["per_pin_ua"] == 10
        and k["peer_iol_ma"] == 3
        and k["output_fall_max_ns"] == 250
        and z["analog_filter"] is False
        and p["controller"] == "STM32F072C8T6"
        and z["pclk_hz"] == j.HZ
        and p["host"]["mux"]["config"] == "AF1",
        "scope",
    )
    names = ("SCL", "SDA")
    rows = [
        svc.one(r for r in p["lines"] if r["fitted"]["signal"] == name)
        for name in names
    ]
    models = [h.wire(p, r) for r in rows]
    need(
        all(
            m.v / (1 + F(40, 1000) * (m.b + m.d)) > (m.b + m.d) * m.leak
            and m.v >= F(27, 10)
            and m.w <= F(36, 10)
            and m.c == F(12, 100)
            and m.leak == F(20, 10**6)
            for m in models
        ),
        "drive voltage floor",
    )
    # Numerical families are design conditions. No model or speed selection inferred.
    nominal = q(p["pull"]["ohm"])
    mid = sum(j.pair(p["rails_v"])) / 2
    shapes = []
    for rate in (20, 100, 600):
        # Exact nominal values with two real diameter bounds, no credit
        # against the full corner set or the actual unreviewed driver.
        waveforms = {}
        for name, m in zip(names, models, strict=True):
            need(m.a <= nominal <= m.b, "nominal")
            point = h.Wire(mid, mid, nominal, nominal, m.c, m.d, F(0))
            waveforms[name] = crossing(
                point, (rate, rate), hold_ns=1500, steady=(20, 20), sub=8
            )
        shapes.append(
            dict(
                slope_microSiemens_per_ns=rate,
                reference=fixture((rate, rate)),
                lines=waveforms,
                all_below_32=all(x["fall_ns"][1] < 32 for x in waveforms.values()),
                all_below_fm=all(
                    q(x["fall_ns"][1]) < 20 * mid / F(11, 2) for x in waveforms.values()
                ),
            )
        )
    trials = []
    for low, high in ((15, 20), (20, 25), (100, 100), (600, 600)):
        shape = (low, high)
        curves = {
            name: crossing(m, shape) for name, m in zip(names, models, strict=True)
        }
        enclosed = all(x["amplitude_assumption_closed"] for x in curves.values())
        supported = all(
            x["covers_32_to_250"] and x["covers_8ma_ceiling"] for x in curves.values()
        )
        trials.append(
            dict(
                slope_microSiemens_per_ns=list(shape),
                plateau_milliSiemens=[20, 40],
                reference=fixture(shape),
                lines=curves,
                enclosed_peak=enclosed,
                turnoff_sink_ma_up=max(
                    x["turnoff_sink_ma_up"] for x in curves.values()
                ),
                conservative_timing=replay(p, k, z, curves, rows)
                if supported and enclosed
                else None,
            )
        )
    need(
        h.rc.replay.current_inputs(Path(package), receipt)["identity"] == p["identity"],
        "changed inputs",
    )
    return dict(
        schema="F0-Turnaround/1",
        status="CONDITIONAL_ONLY",
        identity=p["identity"],
        receipt=receipt,
        original=dict(
            m06=p["m06"],
            m07=p["m07"],
            conditions=p["frozen"],
            pull=p["pull"],
            rails=p["rails_v"],
            local_c=p["ambient_c"],
            fitted=[x["fitted"] for x in rows],
            route_ohm_upper=[x["path_ohm_up"] for x in rows],
            clock=p["clock"],
        ),
        method_sha256={
            Path(f).name: svc.sha(Path(f))
            for f in (
                __file__,
                h.__file__,
                j.__file__,
                j.release.__file__,
                h.rc.__file__,
            )
        },
        references=refs,
        additional_sda_launch_guard=extra_guard(
            models[1],
            z,
            j.ticks(p["clock"]["ppm_pressure"], q(k["pll_jitter_ps"]) / 1000),
        ),
        counterexamples=dict(
            rail_v=float(mid),
            ohm=float(nominal),
            leak_ua=0,
            step_ns=0.125,
            prior_high_ns=1500,
            plateau_milliSiemens=20,
            shapes=shapes,
        ),
        pressure=dict(
            step_ns=0.25,
            prior_high_ns=100,
            simultaneous_drivers=1,
            instantaneous_history_ceiling_ma=25,
            hold_target_v=0.2,
            tail_voltage_ceiling_v=0.4,
            installed_model=None,
        ),
        sweeps=trials,
        limits=[
            "One continuous driver conductance and pad voltage in the tested envelope. No push-pull. Common ground. No positive injection except listed leakage.",
            "Single driver at a time, switched on from an undriven high. Holds must cover the computed dwell. Falling command latency and turn-off tail must be separately verified.",
            "The 50 pF ideal fall is a scalar consistency test, not characterization at 120 pF. No selection of an actual speed grade or device is inferred.",
            "A repeated-crossing bound assumes one fixed threshold. Receiver filtering, valid bus traffic, peak rating totals and startup are unproved.",
            "The stronger full launch guard is shown even when it fails. No actual peer, independent PVT driver or service guarantee supplied.",
        ],
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--expect-receipt", required=True)
    cli.add_argument("--st", type=Path)
    opt = cli.add_mutually_exclusive_group(required=True)
    opt.add_argument("--out", type=Path)
    opt.add_argument("--verify", type=Path)
    args = cli.parse_args()
    r = audit(args.package, args.expect_receipt, args.st)
    if args.verify:
        svc.same(r, svc.read(args.verify), "ramp report changed")
        print('{"reproduced":true}')
    else:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(r, f, sort_keys=True, allow_nan=False)
        print(
            json.dumps(
                {
                    "conditional_envelopes": sum(
                        x["conservative_timing"] is not None for x in r["sweeps"]
                    )
                }
            )
        )
