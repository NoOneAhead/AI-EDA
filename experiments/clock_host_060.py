"""Bounded-drive, dual-role audit for a routed F0 open-drain interface."""

from dataclasses import dataclass, replace
from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path
import argparse
import json

import clock_split_060 as split  # noqa:E402
import clock_topology_057 as topology  # noqa:E402

j, rc, svc, need, q = split.j, split.rc, split.svc, split.need, split.q
down, up, span = split.down, split.up, split.span


def exp_minus_one(x, upper):
    # Positive series; every discarded ratio after n=36 is <= x/37.
    need(0 < x < 8, "transition scale")
    term = F(1)
    result = F(0)
    for n in range(1, 37):
        term *= x / n
        result += term
    return result + (term * x / (37 - x) if upper else 0)


@dataclass(frozen=True)
class Wire:
    v: F
    w: F
    a: F
    b: F
    c: F
    d: F
    leak: F

    def check(self):
        need(
            0 < self.v <= self.w
            and 0 < self.d < self.a / 33
            and self.a <= self.b
            and self.c > 0
            and self.leak >= 0,
            "RC domain",
        )

    @property
    def top(self):
        return self.w + (self.b + self.d) * self.leak

    @property
    def low(self):
        return self.v - (self.b + self.d) * self.leak

    def envelope(self, peak):
        # Peak is a SUM of individual, time-invariant driver budgets.
        # The two 10 uA leakage budgets are additional.
        self.check()
        need(peak >= 0, "negative drive budget")
        eta = self.d * (self.leak + peak) + self.top * F(3, 8) ** 32
        spread = self.d * (self.top + eta) / (self.a - self.d)
        return eta, spread

    def rise(self, peak):
        e, s = self.envelope(peak)
        lo = rc.log_step(
            self.a * self.c,
            self.top,
            3 * self.w / 10 + e + s,
            7 * self.v / 10 - e,
            False,
        )
        hi = rc.log_step(
            (self.b + self.d) * self.c,
            self.low,
            3 * self.v / 10 - e - s,
            7 * self.w / 10 + e,
            True,
        )
        need(0 < lo <= hi, "rise domain")
        return lo, hi

    def voltage_band(self, peak):
        e, s = self.envelope(peak)
        return 3 * self.v / 10 - 2 * e - s, 7 * self.w / 10 + 2 * e + s

    def decline(self, peak, lower, upper):
        e, s = self.envelope(peak)
        need(0 < lower <= upper <= peak, "fall current domain")
        m = (1 - self.d / self.a) ** 2
        fast = self.v - (self.b + self.d) * (upper + self.leak) / m
        slow = self.w - self.a * (m * lower - self.leak / m)
        lo = rc.log_step(
            (self.b + self.d) * self.c,
            -fast,
            -7 * self.v / 10 + e + s,
            -3 * self.w / 10 - e,
            False,
        )
        hi = rc.log_step(
            self.a * self.c, -slow, -7 * self.w / 10 - e - s, -3 * self.v / 10 + e, True
        )
        need(0 < lo <= hi, "fall ordering")
        return lo, hi

    def admissible(self, peak, tmin, tmax):
        # Inverse of each logarithmic inequality with directed rounding.
        e, s = self.envelope(peak)
        m = (1 - self.d / self.a) ** 2
        need(
            0 < tmin < tmax and 3 * self.w / 10 + e + s < 7 * self.v / 10 - e,
            "fall target",
        )
        x, y = 3 * self.v / 10 - e, 7 * self.w / 10 + e + s
        ceiling = x - (y - x) / exp_minus_one(tmax / (self.a * self.c), False)
        lower = ((self.w - ceiling) / self.a + self.leak / m) / m
        x, y = 3 * self.w / 10 + e, 7 * self.v / 10 - e - s
        base = x - (y - x) / exp_minus_one(tmin / ((self.b + self.d) * self.c), True)
        upper = min(peak, (self.v - base) * m / (self.b + self.d) - self.leak)
        need(0 < lower <= upper, "no certified sink interval")
        lo = F(ceil(lower * 10**6), 10**6)
        hi = F(floor(upper * 10**6), 10**6)
        actual = self.decline(peak, lo, hi)
        need(tmin <= actual[0] <= actual[1] <= tmax, "inverse replay")
        return lo, hi, actual


def wire(p, row):
    v, w = j.pair(p["rails_v"])
    a, b = j.pair(row["fitted"]["resistance_bounds_ohm"])
    return Wire(
        v,
        w,
        a,
        b,
        q(p["frozen"]["total_pf"]) / 1000,
        q(row["path_ohm_up"]),
        q(row["assumed_leak_ua"]) / 10**6,
    )


def inverse_peak(model, limit):
    # Find an upper allowable peak for the rise-only certificate.
    # Conservative proof range, NOT a permitted operating current.
    def score(ua):
        return model.rise(F(ua, 10**6))[1]

    a, b = 0, 1000
    need(score(a) <= limit, "empty rise-only condition")
    while b < 4_000_000 and score(b) <= limit:
        a, b = b, b * 2
    need(score(b) > limit, "inverse peak cap")
    while a + 1 < b:
        mid = (a + b) // 2
        if score(mid) <= limit:
            a = mid
        else:
            b = mid
    need(score(a) <= limit < score(b), "peak neighbor")
    return dict(
        max_aggregate_ua=a,
        covered_ns_up=up(score(a)),
        next_unproved_ua=b,
        next_ns_up=up(score(b)),
        limit_ns_down=down(limit),
    )


def external_bound(z, tick, scl, sda, guard):
    # No SCLL/SCLH or internal nominal divider is required of a target.
    a, b = tick
    d, m = z["dnf"], z["presc"] + 1
    n = z["sdadel"] * m + d + 4
    setup = (z["scldel"] + 1) * m
    edge = max(sda.wide, sda.fall_wide)
    tmax = b * n
    high_min = q(600)
    fall_budget = 300
    # Keep the previous 300 ns data guard even if slew can be tightened.
    margins = dict(
        tx_hold=(n - 1) * a - fall_budget,
        tx_valid_and_ack=900 - tmax - max(edge, F(300)),
        tx_high_after_release=900 - tmax - sda.to_high,
        programmed_setup=setup * a - 100 - max(edge, F(300)),
        kernel_low=1300 - (d + 4) * b,
        kernel_high=high_min - b,
        apb=F(4 * j.PERIOD, 3) - b,
        erratum_rx_setup=100 - b,
        noise_filter=d * a - 50,
        peer_sda_setup=1300 - 900 - 100,
        strict_clock_cycle=j.PERIOD - 1300 - high_min - scl.wide - fall_budget,
        transition=900 - tmax - guard - max(sda.wide, sda.output[1]),
        scl_rise=300 - scl.wide,
        sda_rise=300 - sda.wide,
    )
    need(z["analog_filter"] is False and guard in (0, 260), "filter role")
    cycle_slack = margins["strict_clock_cycle"]
    return dict(
        guard_ns=guard,
        margins_ns_down={key: down(v) for key, v in margins.items()},
        necessary_window=all(v >= 0 for v in margins.values())
        and min(margins[k] for k in ("kernel_low", "kernel_high", "apb")) > 0,
        external_low_ns_at_cross_thresholds=[1300, down(1300 + cycle_slack)]
        if cycle_slack >= 0
        else None,
        assert_to_70_budget_ns_down=down(900 - tmax - sda.output[1]),
        release_start_delay_budget_ns_down=down(900 - tmax - sda.to_high),
        setup_min_ns=100,
        host_data_and_ack_valid_max_ns=900,
    )


def pressure_line(m, row, p, peak, current, ceiling):
    tr = m.rise(peak)
    tf = m.decline(peak, *current)
    tr = j.pair(span(tr))
    tf = j.pair(span(tf))
    old = j.pressure(row, p, False, (F(32), F(300)), (F(32), F(250)))
    # The zero-release calculation from .60 has independent hypotheses:
    # nonnegative initial state and the same pull and shunt-C domain.
    loaded = j.Line(tr, tr[1], F(0), old.to_high, tf, F(300), tf)
    loaded.validate()
    eta, spread = m.envelope(peak)
    wrong = m.decline(peak, F(8, 1000), F(8, 1000))
    need(
        32 <= tf[0] <= tf[1] <= 250 and 32 <= tr[0] <= tr[1] <= ceiling,
        "transition certificate",
    )
    return (
        loaded,
        old,
        dict(
            fitted=row["fitted"],
            path_ohm_up=up(m.d),
            peak_duration_ns_up=up(32 * m.c * m.d),
            error_mv_up=up(1000 * eta),
            spatial_mv_up=up(1000 * spread),
            valid_voltage_band_v=span(m.voltage_band(peak)),
            rise_ns=span(tr),
            fall_ns=span(tf),
            peak_charge_limit=inverse_peak(m, ceiling),
            one_unjustified_model=dict(
                active_ma=8, fall_ns=span(wrong), violates_st03_floor=wrong[1] < 32
            ),
            independent_release=j.line_report(old),
            dc_sink_at_vol_ma_up=up(1000 * ((m.w - F(2, 5)) / m.a + m.leak)),
            active_conditions=j.line_report(loaded),
            prehistory_voltage_v=[0, up(m.top)],
            minimum_low_noise_mv_down=down(
                1000 * (m.v / 5 - F(2, 5) - m.d * (m.w / m.a + m.leak))
            ),
            minimum_high_noise_mv_down=down(1000 * (m.low - 9 * m.w / 10)),
            static_remote_sink_margin_ma_down=row["static_sink_margin_ma_down"],
        ),
    )


def validate_offer(offer, report):
    # Only evaluates necessary declarations. A self-description is never
    # used as installed supplier data or an acceptance-grade witness.
    port = report["proposed_port"]
    need(set(offer) == set(port), "port fields")
    for key in (
        "total_pf_each",
        "external_hz",
        "external_mode",
        "common_ground",
        "no_stretch",
        "no_extra_pulls",
        "bits",
        "one_byte",
        "steady",
        "ground_shift_mv",
        "vol_v",
        "extra_path_mohm",
    ):
        svc.same(offer[key], port[key], "stimulus " + key)
    for key in (
        "setup_ns",
        "start_ns",
        "stop_ns",
        "restart_ns",
        "free_ns",
        "iol_ma_at_vol",
        "peak_history_ns",
    ):
        need(q(offer[key]) >= q(port[key]), "insufficient " + key)
    for key in (
        "valid_ns",
        "ack_ns",
        "drive_entry_ns",
        "release_delay_ns",
        "peer_peak_ma",
        "peer_leak_ua",
    ):
        need(0 <= q(offer[key]) <= q(port[key]), "excess " + key)
    need(q(offer["iol_ma_at_vol"]) <= q(offer["peer_peak_ma"]), "sink duty and peak")
    for key in ("low_ns", "active_ma", "pull_v", "remote_v"):
        lo, hi = j.pair(offer[key])
        a, b = j.pair(port[key])
        need(
            a <= lo <= hi <= b
            and (key != "active_ma" or hi <= q(offer["peer_peak_ma"])),
            "out-of-range " + key,
        )
    for key in ("active_domain_v",):
        lo, hi = j.pair(offer[key])
        a, b = j.pair(port[key])
        need(lo <= a <= b <= hi, "driver band")
    return dict(scope="conditional_declaration_only", applied=False, qualification=None)


def materials(src, p, st, nxp):
    path = svc.LIB / "mcu_supply_f0" / "parts.json"
    need(
        svc.sha(path) == path.with_suffix(".sha256").read_text().strip(),
        "material digest",
    )
    part = svc.read(path)["interfaces"]["controllers"][p["controller"]]
    svc.same(src["supply_audit"]["source"]["controller"], part, "controller authority")
    meta = svc.feedback.catalogs(svc.LIB, None)[0]
    spec = meta["sources"]
    need(
        spec["f0"]["sha256"] == part["source_sha256"]
        and meta["analog_filter_ns"] == [50, 260]
        and meta["digital_sync_ticks"] == [2, 3]
        and meta["min_fast_recv_mhz"] == 10
        and p["host"]["io"] == ["FT", "FT"]
        and p["host"]["domain"] == "VDD"
        and part["io_absolute_ma"] == 25
        and part["io_source_test_ma"] == 8
        and meta["clocks"][p["host"]["mux"]["unit"]] == p["clock"]["kernel"] == "PCLK",
        "rated point",
    )
    url, _, digest = topology.SOURCES["UM10204.pdf"]
    if st is not None:
        for key, card in spec.items():
            need(svc.sha(Path(st) / (key + ".pdf")) == card["sha256"], "ST raw " + key)
    if nxp is not None:
        need(svc.sha(Path(nxp)) == digest, "NXP raw")
    return dict(
        st=spec,
        nxp=dict(
            url=url, locator="Rev 7.0 Tables 10-11, pp43-45, Figure 38", sha256=digest
        ),
        raw_st_checked=st is not None,
        raw_nxp_checked=nxp is not None,
        supply_sha256=svc.sha(path),
        input_type="FT",
        io_absolute_ma=part["io_absolute_ma"],
        io_dc_ma=part["io_source_test_ma"],
        limits=[
            "DS9826 p51-52 T22 is a stress rating. T54 is static. T55 covers 30 or 50 pF, not 120 pF.",
            "FT extra thresholds in T53 are design simulation. Use the 0.3/0.7 reference for times.",
            "DS9826 p93 covers peripheral timing when configured correctly. It cannot certify the external controller or GPIO waveform.",
            "ES0223 2.11.7 requires peripheral period no larger than transmitter setup. PB10 is AF1 here, not the PB10 AF5 condition in 2.2.1.",
            "RM0091 p639 gives tAF only with analog filtering and a second expanded formula with 260 ns. Keep both. AN4235 p11-12 uses tAF(max) and the loaded SCL period.",
        ],
    )


def extended_wires(models, rows, p, z, ticks, peak, mohm):
    # The contact was counted once in the original release audit.
    need(type(mohm) is int and 0 < mohm <= 1000, "wire stress range")
    scope = [replace(m, d=m.d + F(mohm, 1000)) for m in models]
    ranges = [m.admissible(peak, F(32), F(250)) for m in scope]
    currents = max(x[0] for x in ranges), min(x[1] for x in ranges)
    need(currents[0] <= currents[1], "wire current range")
    result = {}
    lines = []
    for m, row, key in zip(scope, rows, split.NAMES, strict=True):
        trial = dict(row, path_ohm_up=m.d)
        trial["release"] = j.release.bound(
            p["rails_v"],
            row["fitted"]["resistance_bounds_ohm"],
            p["frozen"]["total_pf"],
            m.d,
            row["assumed_leak_ua"],
            F(2, 5),
            ticks[0][0],
            F(300),
        )
        raw = j.pressure(trial, p, False, (F(32), F(300)), (F(32), F(250)))
        rise, fall = (
            j.pair(span(m.rise(peak))),
            j.pair(span(m.decline(peak, *currents))),
        )
        line = j.Line(rise, rise[1], F(0), raw.to_high, fall, F(300), fall)
        line.validate()
        lines.append(line)
        result[key] = dict(
            path_ohm_up=up(m.d),
            history_ns_up=up(32 * m.c * m.d),
            active_domain_v=span(m.voltage_band(peak)),
            edge=j.line_report(line),
        )
    rated = [j.status(j.evaluate(z, tick, lines, F(32), F(32))) for tick in ticks]
    return dict(
        extra_mohm_each=mohm,
        contacts_included=True,
        active_ma=[float(i * 1000) for i in currents],
        wires=result,
        timing=rated,
        covered=all(x["addressed"]["cross_pressure_in_model"] for x in rated),
        controller_covered=all(x["controller"]["passage_in_model"] for x in rated),
        scope="Additional off-board signal resistance stress only, same total capacitance and common ground. No installed counterpart credited.",
    )


def audit(package, receipt, st=None, nxp=None):
    base = Path(package)
    p = j.release.audit(base, receipt)
    prior = j.audit(base, receipt)
    packet = svc.load(base)
    src = packet["source"]
    c = src["timing"]["contract"]
    k = c["limits"]
    z = c["clock_tree"]["selected"]
    checks = materials(src, p, st, nxp)
    need(
        z["analog_filter"] is False
        and k["bus_hz"] == j.RATE
        and k["output_fall_max_ns"] == 250
        and q(k["vol_v"]) == F(2, 5)
        and k["peer_iol_ma"] == 3
        and k["per_pin_ua"] == 10
        and p["frozen"]["role"] is None
        and p["frozen"]["total_pf"] == 120
        and p["frozen"]["rate_tolerance"] is None
        and not p["peer_installed"]
        and p["host"]["mux"]["config"] == "AF1"
        and p["identity"] == prior["identity"] == packet["identity"]
        and svc.digest(p) == prior["edge_calculation_sha256"],
        "scope",
    )
    selected = [
        svc.one(x for x in p["lines"] if x["fitted"]["signal"] == key)
        for key in split.NAMES
    ]
    models = [wire(p, row) for row in selected]
    # Hypothesis for a controller on the opposite end: the same ceiling
    # as the board's absolute I/O limit. No named controller is fitted.
    limit = checks["io_absolute_ma"]
    peak = 2 * q(limit) / 1000
    ranges = [m.admissible(peak, F(32), F(250)) for m in models]
    common = max(x[0] for x in ranges), min(x[1] for x in ranges)
    need(common[0] <= common[1], "common driver interval")
    ticks = (
        j.ticks(p["clock"]["ppm_pressure"], F(0)),
        j.ticks(p["clock"]["ppm_pressure"], q(k["pll_jitter_ps"]) / 1000),
    )
    timing = 640 - (z["sdadel"] * (z["presc"] + 1) + z["dnf"] + 4) * ticks[1][1]
    reports = {}
    lines = []
    history = []
    for idx, (key, row, m) in enumerate(
        zip(split.NAMES, selected, models, strict=True)
    ):
        active, old, data = pressure_line(
            m, row, p, peak, common, min(F(300), timing) if key == "SDA" else F(300)
        )
        data["per_line_sink_ua"] = [int(i * 10**6) for i in ranges[idx][:2]]
        reports[key] = data
        lines.append(active)
        history.append(old)
    # Same-end 30/70 measurement of the existing broad-start model.
    # This row cannot certify timing between two different receivers.
    local = [
        j.Line(u.rise, u.rise[1], u.onset, u.to_high, u.fall, u.fall_wide, u.output)
        for u in history
    ]
    cases = {}
    for label, tick in zip(("clock_only", "additional_tick"), ticks, strict=True):
        # Independent addressed computation excludes controller-only fields.
        baseline = external_bound(z, tick, *history, 260)
        strict = external_bound(z, tick, *lines, 260)
        physical = external_bound(z, tick, *lines, 0)
        native = j.status(j.evaluate(z, tick, lines, F(32), F(32)))
        need(
            strict["necessary_window"]
            == native["addressed"]["cross_pressure_in_model"],
            "dual replay",
        )
        old = j.status(j.evaluate(z, tick, history, F(32), F(32)))
        svc.same(
            old,
            prior["conditional"]["independent_initial"][
                "nominal" if label == "clock_only" else "additional_tick_stress"
            ]["fitted_counter_replay"],
            "old timing",
        )
        need(
            prior["conditional"]["independent_initial"]["scl"]
            == j.line_report(history[0]),
            "old SCL",
        )
        # Active controller lower bound on period even with zero transition time on the falling edge.
        shortest = F(j.HZ, j.RATE) * tick[0]
        no_fall = shortest + lines[0].rise[0]
        need(
            no_fall > j.PERIOD and not native["controller"]["contains_400k"],
            "controller exclusion",
        )
        cases[label] = dict(
            previous=baseline,
            previous_filter_off=external_bound(z, tick, *history, 0),
            same_reference_with_260ns=external_bound(z, tick, *local, 260),
            same_reference_filter_off=external_bound(z, tick, *local, 0),
            target_including_260ns=strict,
            target_filter_off=physical,
            recomputed=native,
            controller_period_zero_fall_lower_ns_down=down(no_fall),
            digital_period_ns_down=down(shortest),
            zero_fall_deficit_ns_down=down(no_fall - j.PERIOD),
        )
    strongest = cases["additional_tick"]["target_including_260ns"]
    need(strongest["necessary_window"], "no common operating window")
    port = dict(
        total_pf_each=p["frozen"]["total_pf"],
        external_hz=k["bus_hz"],
        external_mode="controller",
        common_ground=True,
        ground_shift_mv=0,
        pull_v=p["rails_v"],
        remote_v=p["rails_v"],
        vol_v=k["vol_v"],
        extra_path_mohm=0,
        no_stretch=True,
        no_extra_pulls=True,
        bits=7,
        one_byte=True,
        steady=True,
        setup_ns=100,
        start_ns=600,
        stop_ns=600,
        restart_ns=600,
        free_ns=1300,
        iol_ma_at_vol=k["peer_iol_ma"],
        peak_history_ns=max(v["peak_duration_ns_up"] for v in reports.values()),
        valid_ns=900,
        ack_ns=900,
        peer_leak_ua=k["per_pin_ua"],
        peer_peak_ma=limit,
        drive_entry_ns=strongest["assert_to_70_budget_ns_down"],
        release_delay_ns=strongest["release_start_delay_budget_ns_down"],
        low_ns=strongest["external_low_ns_at_cross_thresholds"],
        active_ma=[float(i * 1000) for i in common],
        active_domain_v=span(
            (
                min(m.voltage_band(peak)[0] for m in models),
                max(m.voltage_band(peak)[1] for m in models),
            )
        ),
    )
    v, w = j.pair(p["rails_v"])
    result = dict(
        schema="OpenDrainEnvelope/1",
        identity=p["identity"],
        public_sha256=p["public_sha256"],
        frozen=p["frozen"],
        supplies=p["rails_v"],
        host=p["host"],
        counterpart=p["counterpart_pressure"],
        rails=prior["power"],
        source=checks,
        clock=p["clock"],
        original_native=prior["native"],
        drive_history=dict(
            per_endpoint_budget_ma=limit,
            combined_ma=float(peak * 1000),
            references="Fixed per pin, plus leakage. A pressure only; no waveform inferred from an absolute rating.",
        ),
        thresholds=dict(
            i2c_low_v=span((3 * v / 10, 3 * w / 10)),
            i2c_high_v=span((7 * v / 10, 7 * w / 10)),
            ft_simulation_vil_v=span(
                (F(475, 1000) * v - F(1, 5), F(475, 1000) * w - F(1, 5))
            ),
            ft_simulation_vih_v=span((v / 2 + F(1, 5), w / 2 + F(1, 5))),
            rev03_floor_ns=32,
            rev7_rise_floor_ns=20,
            rev7_fall_floor_ns_up=up(20 * w / F(11, 2)),
        ),
        cases=cases,
        lines=reports,
        proposed_port=port,
        active_model_conflict=split.continuum(p, k),
        additional_port_stress=extended_wires(models, selected, p, z, ticks, peak, 100),
        baseline_digest=svc.digest(prior),
        m06=p["m06"],
        m07=p["m07"],
        status=prior["status"],
        hardware=p["hardware"],
        peer_installed=p["peer_installed"],
        unverified=p["unverified"],
        limitations=[
            "Prehistory and per-node current caps are extra sufficient conditions. The previous independent-start result is retained.",
            "A reference at each receiver is fixed throughout a transition. Independent references are a separate cross-end stress.",
            "Same connected single-pull RC model and fixed capacitance before and during both transitions. No switched capacitance, moving reference, inductance, simultaneous aggressor or external pullup.",
            "Nonnegative pin voltages, no injection, passive load throughout release, capacitor states up to the reported analytical top. Actual DC and transient current, signal distortion, noise, input sampling and setup evidence needed.",
            "Both transmitting stages must cover the entire declared voltage band at every node traversing it. Static current at 0.4 V is a separate condition.",
            "Current bounds apply to all falling transitions while any point lies inside the active domain. Prior clean low and high levels and stable sampling at both pins are required. Timing does not imply noise margins or absence of recrossings.",
            "Entry and release delays are separate actual-output limits with analog filtering off. The extra 260 ns is tested on the separate transition inequality.",
            "Timing checks require complete start, ACK, turnaround and release conditions at both endpoints. No stretch, buffer ready, no stop/reload. No actual peer, activation or sustained-throughput evidence.",
        ],
    )
    result["declaration_example"] = validate_offer(port, result)
    need(svc.load(base)["identity"] == p["identity"], "package changed")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", required=True, type=Path)
    cli.add_argument("--expect-receipt", required=True)
    cli.add_argument("--st", type=Path)
    cli.add_argument("--nxp", type=Path)
    dest = cli.add_mutually_exclusive_group()
    dest.add_argument("--out", type=Path)
    dest.add_argument("--verify", type=Path)
    args = cli.parse_args()
    result = audit(args.package, args.expect_receipt, args.st, args.nxp)
    if args.verify:
        svc.same(result, svc.read(args.verify), "host conditions drift")
        print("replay verified")
    elif args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as fn:
            print(
                json.dumps(
                    result,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                ),
                file=fn,
            )
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
