"""Fitted-counter exclusion and two distinct passive pulls on a distributed F0 bus.
This is a read-only requirement generator. It does not authorize a fitted change.
"""

from fractions import Fraction as F
from dataclasses import replace
import argparse
import json
from pathlib import Path
import sys

import clock_host_060 as host

j, split, svc, rc = host.j, host.split, host.svc, host.rc
q, up, down, span, need = j.q, j.up, j.down, j.span, j.need
NS_PER_SECOND = 10**9


def period_floor(n, tick, tr, tf):
    need(
        type(n) is int and n > 0 and q(tick) > 0 and min(q(tr), q(tf)) >= 0,
        "period domain",
    )
    total = n * q(tick) + q(tr) + q(tf)
    return dict(
        tr_min_ns_down=down(q(tr)),
        tf_min_ns_down=down(q(tf)),
        period_min_ns_down=down(total),
        excess_ns_down=down(total - j.PERIOD),
        ceiling_hz_up=up(NS_PER_SECOND / total),
        excludes_400k=total > j.PERIOD,
    )


def exclusion(p, z, tick):
    fields = j.fld(z)
    n = (fields["sclh"] + fields["scll"] + 2) * (fields["presc"] + 1) + 2 * (
        fields["dnf"] + 2
    )
    need(
        n * j.RATE == j.HZ == z["pclk_hz"] == p["clock"]["kernel_hz"]
        and z["nominal_hz"] == p["frozen"]["bus_hz"] == j.RATE
        and z["analog_filter"] is False,
        "different count or clock",
    )
    v, w = j.pair(p["rails_v"])
    need(v >= F(27, 10) and w <= F(36, 10), "rail")
    fast = tick[0]
    tf = 20 * v / F(11, 2)
    # UM10204 Rev7 Table11, Fm, no Hs devices (footnote 5).
    total = F(20) + tf
    pressure = 20 + q(p["frozen"]["total_pf"]) / 10
    normal = period_floor(n, fast, 20, tf)
    return dict(
        n=n,
        fastest_tick_ns_down=down(fast),
        digital_min_ns_down=down(n * fast),
        remaining_edges_ns_up=up(j.PERIOD - n * fast),
        compatible_counts_max_fm=(j.PERIOD - total) // fast,
        non_mixed_fast_mode=normal,
        retained_both_edges=period_floor(n, fast, pressure, pressure),
        retained_rise_only_zero_fall=period_floor(n, fast, pressure, 0),
        no_slew_hypothesis=period_floor(n, fast, 0, 0),
    )


class MultiPull(host.Wire):
    # The first eigenfunction selects a constant convex average of the pull rails.
    # Residual forcing in the fast modes is bounded by (w-v) sum g_i.
    def envelope(self, peak):
        self.check()
        need(peak >= 0, "drive")
        eta = (
            self.d * (self.leak + peak + (self.w - self.v) / self.a)
            + self.top * F(3, 8) ** 32
        )
        spread = self.d * (self.top + 2 * self.d * self.leak + eta) / (self.a - self.d)
        return eta, spread

    def wide(self):
        e, s = self.envelope(0)
        a, b, c, d = self.a, self.b, self.c, self.d
        v, w, i = self.v, self.w, self.leak
        z = 3 * v / 10
        # At t=32dc the excess over the initial ceiling is bounded in the entire graph.
        early = z + (self.top - z) * 33 * d / a + 2 * d * i
        first = max(3 * w / 10 + s, early) + e
        lo = rc.log_step(a * c, self.top, first, 7 * v / 10 - e, False)
        hi = 32 * d * c + rc.log_step(
            (b + d) * c, self.low, -2 * d * i - e, 7 * w / 10 + e, True
        )
        late = rc.log_step((b + d) * c, self.low, z - e - s, 7 * w / 10 + e, True)
        # Keep the earlier independent-start comparison. It applies to all
        # separate pulls by moving every rail to the same limiting value.
        old = rc.bounds((v, w), (a, b), c * 1000, d, i * 10**6, z)
        need(0 < lo <= hi and hi >= late, "broad-start comparison")
        return (lo, hi), old

    def line(self, rise, release_max):
        tr = j.pair(span(rise))
        out = j.Line(
            tr,
            tr[1],
            F(0),
            q(up(release_max)),
            (F(32), F(300)),
            F(300),
            (F(32), F(250)),
        )
        out.validate()
        return out


def project(p, row, branches, k, peak, additional):
    original = q(p["pull"]["ohm"])
    v, w = j.pair(p["rails_v"])
    pf = q(p["frozen"]["total_pf"])
    i = q(row["assumed_leak_ua"]) / 10**6
    need(q(k["per_pin_ua"]) * 2 == i * 10**6 and pf == 120 and original > 0, "loads")
    d = q(row["path_ohm_up"]) + q(additional) / 1000
    models = {}
    result = {}
    for key, part in branches.items():
        extra = q(part["ohm"]) if part else None
        need(extra is None or extra > 0, "added pull")
        nom = original if extra is None else original * extra / (original + extra)
        a, b = (
            x * nom / original for x in j.pair(row["fitted"]["resistance_bounds_ohm"])
        )
        required = (w - q(k["vol_v"])) / a + i
        # Every branch can be at a separate point. d covers the full path
        # between any two points, including the new pull.
        dc = required <= q(min(k["peer_iol_ma"], k["mc_iol_ma"])) / 1000
        item = result[key] = dict(
            equivalent_nominal_ohm=span((nom, nom)),
            ohm=span((a, b)),
            path_ohm_up=up(d),
            dc_at_vol_ma_up=up(required * 1000),
            dc_margin_ma_down=down(k["peer_iol_ma"] - required * 1000),
            shunt_clamp_ma_up=up(w * 1000 / a * nom / extra) if extra else 0,
            dc_at_vol_screen=dc,
        )
        if not dc:
            continue
        m = MultiPull(v, w, a, b, pf / 1000, d, i)
        peakband = m.voltage_band(peak)
        broad, previous = m.wide()
        bounded = m.rise(peak)
        current = m.admissible(peak, F(32), F(250))[:2]
        fields = dict(
            independent=m.line(broad, broad[1]),
            bounded=m.line(bounded, broad[1]),
            historic=m.line(previous["arbitrary"], previous["high"][1]),
        )
        earliest = rc.model_interval(previous["arbitrary"])
        old_ok = earliest["covers_32_to_300"] and previous["before_rail"] > 0
        # Noise allowance from UM10204 Table11, reserved independently.
        low = v / 5 - q(k["vol_v"]) - d * (w / a + i)
        high = m.low - 9 * w / 10
        need(low > 0 and high > 0, "DC noise window")

        # Worst DC current into a lower rail during release. Both sources
        # must tolerate reverse current; not a rating for power sequence or faults.
        def reverse(r):
            return up((m.top - v) / r * 10**6)

        ra = a * original / nom
        item.update(
            prehistory_ns_up=up(32 * d * m.c),
            prehistory_peak_ma_up=up(peak * 1000),
            voltage_band_v=span(peakband),
            common_voltage_ceiling_v_up=up(m.top),
            wide_058=earliest,
            wide_058_and_rail=old_ok,
            wide_060_ns=span(broad),
            peak_limited_ns=span(bounded),
            required_active_sink_ua=[int(x * 10**6) for x in current],
            noise_headroom_mv_down=[down(low * 1000), down(high * 1000)],
            backfeed_ceiling_ua=[reverse(ra), reverse(a * extra / nom)]
            if extra
            else [up(i * 10**6)],
            charged_branch_mw_up=up(w * w / a * nom / extra * 1000) if extra else 0,
        )
        models[key] = (m, current, fields, old_ok)
    return result, models


def grade(z, tick, lines):
    a, b = lines
    strict = host.external_bound(z, tick, a, b, 260)
    plain = host.external_bound(z, tick, a, b, 0)
    native = j.status(j.evaluate(z, tick, lines, F(32), F(32)))
    # Required floor and historical broad-start stress both remain active.
    strict_pass = (
        strict["necessary_window"] and min(native["edge_margins_ns_down"].values()) >= 0
    )
    need(strict_pass == native["addressed"]["cross_pressure_in_model"], "role mismatch")
    return dict(
        external260=strict,
        external_off=plain,
        active=native["controller"],
        edge_margins=native["edge_margins_ns_down"],
        addressed_constraints=strict_pass,
    )


def tolerance(z, tick, selected, peak, mode):
    # Sufficient domain for both added signal paths at the same increment.
    # Re-solve the admissible sink interval at each trial; never reuse a
    # fanout current margin for an unexamined network.
    def solve(delta):
        wires = []
        old = []
        lo, hi = F(0), peak
        for m in selected:
            cfg = replace(m, d=m.d + F(delta, 1000))
            wide, prior = cfg.wide()
            to_high = wide[1]
            if mode == "independent":
                if not (
                    rc.model_interval(prior["arbitrary"])["covers_32_to_300"]
                    and prior["before_rail"] > 0
                ):
                    return dict(reason="broad_RC_058", delta_mohm=delta)
                old.append(cfg.line(prior["arbitrary"], prior["high"][1]))
            if mode == "bounded":
                wide = cfg.rise(peak)
            wires.append(cfg.line(wide, to_high))
            if not (F(32) <= wires[-1].rise[0] and wires[-1].wide <= 300):
                return dict(reason="broad_RC_060", delta_mohm=delta)
            x, y, _ = cfg.admissible(peak, F(32), F(250))
            lo, hi = max(lo, x), min(hi, y)
        if lo > hi:
            return dict(reason="driver_range", delta_mohm=delta)
        windows = [
            host.external_bound(z, tick, *lines, 260) for lines in [wires, old] if lines
        ]
        if not all(w["necessary_window"] for w in windows):
            return dict(reason="addressed_timing", delta_mohm=delta)
        return dict(
            reason=None,
            delta_mohm=delta,
            common_sink_ua=[int(i * 10**6) for i in (lo, hi)],
            min_window_ns_down=min(min(w["margins_ns_down"].values()) for w in windows),
        )

    a, b = 0, 1000
    first = solve(a)
    if first["reason"]:
        return dict(baseline_outside_extra_pressure=first)
    high = solve(b)
    if high["reason"] is None:
        return dict(covered=high, stop="search_budget")
    while b > a + 1:
        mid = (a + b) // 2
        if solve(mid)["reason"]:
            b = mid
        else:
            a = mid
    hit, miss = solve(a), solve(b)
    need(not hit["reason"] and miss["reason"], "path boundary")
    return dict(covered=hit, next_outside=miss)


def combine(z, ticks, models, results, peak, exclusions):
    # Evaluate local requirements once per line, not once per whole design.
    stress = ticks["additional_tick"]
    feasible = {}
    for mode in ["independent", "bounded"]:
        valid = []
        tested = 0
        for sa, ma in models[0].items():
            for sb, mb in models[1].items():
                tested += 1
                if mode == "independent" and not (ma[3] and mb[3]):
                    continue
                a, b = ma[2][mode], mb[2][mode]
                if any(w.rise[0] < 32 or w.wide > 300 for w in (a, b)):
                    continue
                outside = host.external_bound(z, stress, a, b, 260)
                if not outside["necessary_window"]:
                    continue
                strict_058 = host.external_bound(
                    z, stress, ma[2]["historic"], mb[2]["historic"], 260
                )
                if mode == "independent" and not strict_058["necessary_window"]:
                    continue
                low = max(ma[1][0], mb[1][0])
                high = min(ma[1][1], mb[1][1])
                if low > high:
                    continue
                # In both modes clock rise and SDA slew must satisfy simultaneous budgets.
                valid.append(
                    dict(
                        scl=sa,
                        sda=sb,
                        extra_clamp_ma_up=up(
                            q(results[0][sa]["shunt_clamp_ma_up"])
                            + q(results[1][sb]["shunt_clamp_ma_up"])
                        ),
                        common_sink_ua=[int(low * 10**6), int(high * 10**6)],
                        min_window_ns_down=min(outside["margins_ns_down"].values()),
                        previous_058_window_ns_down=min(
                            strict_058["margins_ns_down"].values()
                        ),
                    )
                )
        valid.sort(
            key=lambda x: (
                x["extra_clamp_ma_up"],
                -x["min_window_ns_down"],
                x["scl"],
                x["sda"],
            )
        )

        def replay(pair):
            a, b = (models[n][pair[k]] for n, k in enumerate(("scl", "sda")))
            low, high = [F(x, 10**6) for x in pair["common_sink_ua"]]
            waveform = []
            for x in (a, b):
                fall = x[0].decline(peak, low, high)
                need(32 <= fall[0] <= fall[1] <= 250, "fall replay")
                waveform.append(span(fall))
            lines = [x[2][mode] for x in (a, b)]
            check = {k: grade(z, t, lines) for k, t in ticks.items()}
            need(
                all(
                    t["addressed_constraints"] and not t["active"]["contains_400k"]
                    for t in check.values()
                ),
                "pair replay",
            )
            before = grade(z, stress, [a[2]["historic"], b[2]["historic"]])
            if mode == "independent":
                need(before["addressed_constraints"], "prior ceiling")
            return dict(
                **pair,
                conditional_falls_ns=waveform,
                timing=check,
                prior_058=before,
                extra_path_screen=tolerance(z, stress, [a[0], b[0]], peak, mode),
            )

        feasible[mode] = dict(
            dc_pairs=tested,
            addressed_pair_count=len(valid),
            addressed_pairs=valid,
            least_added_current=replay(valid[0]) if valid else None,
            max_margin=replay(max(valid, key=lambda x: x["min_window_ns_down"]))
            if valid
            else None,
        )
    compare = {}
    for key in sorted(set(models[0]).intersection(models[1])):
        left, right = models[0][key], models[1][key]
        compare[key] = {}
        for mode in feasible:
            evaluation = grade(z, stress, [left[2][mode], right[2][mode]])
            compare[key][mode] = dict(
                external260=evaluation["external260"], active=evaluation["active"]
            )
    return dict(
        cases=feasible,
        symmetric_diagnostics=compare,
        active_counter_pairs_needed=0
        if all(t["non_mixed_fast_mode"]["excludes_400k"] for t in exclusions.values())
        else None,
    )


def port(src, lines):
    # No assumption about connector reference, order, pin 1 or a spare supply.
    name = svc.one({x["header"].rsplit(".", 1)[0] for x in lines})
    pcb = svc.one(x for x in src["board"]["parts"] if x["id"] == name)
    header = svc.one(x for x in src["headers"].values() if x["id"] == name)
    sch = src["schematic"]
    need(
        len(lines) == 2
        and all(x["header_mpn"] == pcb["mpn"] == sch["bom"][name] for x in lines),
        "socket identity",
    )
    lands = pcb["package"]["lands"]
    need(
        set(lands) == set(map(str, range(1, len(header["pins"]) + 1)))
        and set(pcb["bind"]) <= set(lands),
        "header terminals",
    )
    linked = {}
    nc = []
    for pin in lands:
        ref = f"{name}.{pin}"
        requested = header["pins"][int(pin) - 1]
        on_board = pcb["bind"].get(pin)
        nets = [
            net for net, refs in sch["nets"].items() for term in refs if term == ref
        ]
        if requested:
            need(
                nets == [requested] and on_board == requested and ref not in sch["nc"],
                "net disagreement",
            )
            linked[ref] = requested
        else:
            need(
                pin not in pcb["bind"] and not nets and sch["nc"].count(ref) == 1,
                "false open circuit",
            )
            nc.append(ref)
    need(all(linked[x["header"]] == x["net"] for x in lines), "signal")
    rail = svc.one({x["pull_to"] for x in lines})
    gnd = src["board"]["ground"]
    ground = [term for term, net in linked.items() if net == gnd]
    need(ground and len(set(x["net"] for x in lines)) == 2 and rail != gnd, "return")
    return dict(
        header=name,
        linked=linked,
        ground=ground,
        nc=nc,
        fitted_rail=rail,
        same_rail_terminals=[term for term, net in linked.items() if net == rail],
        extra_source_verified=False,
    )


def study(package, receipt, extra_mohm=0):
    base = Path(package)
    p = j.release.audit(base, receipt)
    packet = svc.load(base)
    src = packet["source"]
    materials = host.materials(src, p, None, None)
    c = src["timing"]["contract"]
    k = c["limits"]
    z = c["clock_tree"]["selected"]
    spec = p["frozen"]
    need(type(extra_mohm) is int and 0 <= extra_mohm <= 1000, "added diameter")
    need(
        p["identity"] == packet["identity"]
        and spec["bus_hz"] == 400000
        and spec["total_pf"] == 120
        and spec["rise_limit_ns"] == 300
        and spec["role"] is None
        and spec["rate_tolerance"] is None
        and not p["peer_installed"]
        and q(k["vol_v"]) == F(2, 5)
        and k["peer_iol_ma"] == 3
        and k["output_fall_max_ns"] == 250
        and k["mc_iol_ma"] == materials["io_dc_ma"]
        and k["per_pin_ua"] == 10
        and p["host"]["mux"]["config"] == "AF1"
        and p["controller"] == "STM32F072C8T6"
        and p["pull"]["ohm"] == 1800
        and p["pull"]["tolerance_pct"] == 1
        and p["pull"]["tcr_ppm_k"] == 100,
        "F0 branch scope",
    )
    ppm = p["clock"]["ppm_pressure"]
    ticks = dict(
        nominal=j.ticks(ppm, F(0)),
        additional_tick=j.ticks(ppm, q(k["pll_jitter_ps"]) / 1000),
    )
    exclusions = {k: exclusion(p, z, t) for k, t in ticks.items()}
    need(
        all(
            x["retained_rise_only_zero_fall"]["excludes_400k"]
            for x in exclusions.values()
        ),
        "recompute the controller domain",
    )
    peak = 2 * q(materials["io_absolute_ma"]) / 1000
    catalog = split.catalog(p)
    parts = {"none": None, **catalog["cards"], **catalog["auxiliary_parallel_cards"]}
    order = [
        svc.one(x for x in p["lines"] if x["fitted"]["signal"] == s)
        for s in split.NAMES
    ]
    results, models = zip(
        *(project(p, x, parts, k, peak, extra_mohm) for x in order), strict=True
    )
    search = combine(z, ticks, models, results, peak, exclusions)
    need(
        rc.replay.current_inputs(base, receipt)["identity"] == p["identity"],
        "changed design",
    )
    return dict(
        schema="F0-Two-Pull-Window/1",
        status="UNFITTED_CONDITIONS_ONLY",
        identity=p["identity"],
        receipt=receipt,
        frozen=spec,
        baseline=dict(
            m06=p["m06"],
            m07=p["m07"],
            pull=p["pull"],
            pins=[x["fitted"] for x in order],
            counter=j.fld(z),
            pressure_ppm=ppm,
            extra_tick_pressure_ps=k["pll_jitter_ps"],
            kernel_hz=p["clock"]["kernel_hz"],
        ),
        calculations={
            Path(m.__file__).name: svc.sha(Path(m.__file__))
            for m in (sys.modules[__name__], host, split, j, j.release, rc)
        },
        sources=materials,
        port=port(src, [x["fitted"] for x in order]),
        parallel_parts=catalog,
        extra_mohm=extra_mohm,
        rails_v=p["rails_v"],
        ambient_c=p["ambient_c"],
        active_exclusion=exclusions,
        lines=dict(zip(split.NAMES, results, strict=True)),
        search=search,
        conditions=[
            "Single contiguous bus, any finite resistance graph with maximum pair path d. Two static pull supplies selected independently, common ground, no bus splitting.",
            "Total 120 pF per line including peer and extra attachment. The added pull locations must fit diameter d. Leakage and peak are sums of fixed node budgets.",
            "External controller must provide 400 kHz, assigned address, no stretch, full margins at board and peer, valid ACK and data, no spurious retriggering.",
            "Fall sink band on all falling transitions. Bounded rise also requires the listed peak history. No DC IOL or absolute maximum guarantees that profile.",
            "Backfeed, injection, power states, load allocation, heat, branch layout, clock matching, active edges and actual peer remain unverified.",
        ],
    )


def verify(package, receipt, extra_mohm, saved):
    svc.same(saved, study(package, receipt, extra_mohm), "shunt report differs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--expect-receipt", required=True)
    cli.add_argument("--extra-mohm", type=int, default=0)
    options = cli.add_mutually_exclusive_group(required=True)
    options.add_argument("--out", type=Path)
    options.add_argument("--verify", type=Path)
    opts = cli.parse_args()
    if opts.verify:
        verify(
            opts.package, opts.expect_receipt, opts.extra_mohm, svc.read(opts.verify)
        )
        print('{"reproduced":true}')
    else:
        result = study(opts.package, opts.expect_receipt, opts.extra_mohm)
        with opts.out.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, allow_nan=False, sort_keys=True)
        print(
            json.dumps(
                {
                    k: x["addressed_pair_count"]
                    for k, x in result["search"]["cases"].items()
                }
            )
        )
