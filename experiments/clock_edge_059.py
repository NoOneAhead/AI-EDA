"""Independent unsplit-bus pull-up and causal clock bounds, no timing edits."""

from fractions import Fraction as Q
from math import ceil, floor
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_replay_057 as rp  # noqa:E402
import clock_service_056 as svc  # noqa:E402
import clock_topology_057 as topo  # noqa:E402

need, q = svc.need, topo.q
TI = "TMUX1121DGKR"
REF = dict(
    url="https://www.ti.com/lit/ds/symlink/tmux1122.pdf",
    sha256="5c13a1590ffbe5304ed1bf805fd8c0933eafcdef0e636b6be1296bc1c38e280c",
    locator="TMUX112x SCDS413B pp.3-4,6-8,19-21, Table 8-1 and ordering addendum",
)
E24 = (
    10,
    11,
    12,
    13,
    15,
    16,
    18,
    20,
    22,
    24,
    27,
    30,
    33,
    36,
    39,
    43,
    47,
    51,
    56,
    62,
    68,
    75,
    82,
    91,
)
R = tuple(n * m for m in (100, 1000) for n in E24)


def up(v):
    return ceil(v * 10**6) / 10**6


def down(v):
    return floor(v * 10**6) / 10**6


def ln_unit(v):
    # Exact positive series tail on 1 <= v <= 2.
    need(type(v) is Q and 1 <= v <= 2, "log interval")
    z = (v - 1) / (v + 1)
    y = z * z
    t = z
    s = Q()
    for k in range(1, 32, 2):
        s += 2 * t / k
        t *= y
    return s, s + 2 * t / (33 * (1 - y))


def transit(c_pf, v0, v1, i0, i1):
    """C dv/dt = affine positive current. V, mA, pF -> ns."""
    need(0 < v0 < v1 and 0 < i1 < i0 and c_pf > 0, "transit domain")
    ratio = i0 / i1
    times = 0
    while ratio > 2:
        ratio /= 2
        times += 1
    a, b = ln_unit(ratio)
    u, w = ln_unit(Q(2))
    scale = c_pf * (v1 - v0) / (i0 - i1)
    return scale * (a + times * u), scale * (b + times * w)


def delay_span(n_events, period_min, target_period):
    """Endpoint difference for t_out,j = t_in,j + d_j."""
    need(
        type(n_events) is int and n_events > 1 and min(period_min, target_period) > 0,
        "events",
    )
    return (n_events - 1) * max(Q(0), period_min - target_period)


def make_context(packet, books):
    b, row, e = svc.inspect(packet, books)
    t = packet["source"]["timing"]
    c = t["contract"]
    z = c["clock_tree"]["selected"]
    k = c["limits"]
    s = b["stimulus"]
    need(
        b["mcu"] == books[0]["id"] == "STM32F072C8T6"
        and b["clock_kernel"] == "PCLK"
        and b["af"]["unit"] == "I2C2"
        and all(
            int(x["host"].split(".")[1]) in books[0]["io_type"]["FT"]
            for x in b["lines"]
        ),
        "FT host",
    )
    need(
        s["bus_hz"] == k["bus_hz"] == 400000
        and s["rise_limit_ns"] == 300
        and s["total_pf"] == e["bus_pf"] == 120
        and t["conditions"]["ambient_c"] == [0, 75]
        and k["rail_v"] == [3.201, 3.399]
        and k["vol_v"] == 0.4
        and c["electrical"]["sink"]["assumed_bus_fall_ns"] == 300
        and k["mc_iol_ma"] == 8
        and k["peer_iol_ma"] == 3
        and c["electrical"]["pins"] == 2,
        "profile",
    )
    rail_l, rail_h = map(q, k["rail_v"])
    n = q(b["pull"]["ohm"])
    tol = q(b["pull"]["tolerance_pct"]) / 100
    temp = 55 * q(b["pull"]["tcr_ppm_k"]) / 10**6
    need(n == 1800 and tol == Q(1, 100) and temp == Q(55, 10000), "material")
    d = (1 - tol) * (1 - temp)
    u = (1 + tol) * (1 + temp)
    need([n * d, n * u] == list(map(q, row["r_ohm"])), "pull interval")
    wire = max(q(m["wire_ohm"]) for m in b["lines"])
    period = Q(10**9) / q(s["bus_hz"])
    pins = q(e["total_leakage_ua"])
    need(pins == k["per_pin_ua"] * 2 == 20 and wire > 0, "line")
    h = (z["sclh"] + 1) * (z["presc"] + 1) + z["dnf"] + 2
    low = (z["scll"] + 1) * (z["presc"] + 1) + z["dnf"] + 2
    need(
        z["analog_filter"] is False
        and z["dnf"] == 2
        and h + low == row["min_ticks"] == 80
        and h + low + 2 == row["max_ticks"]
        and row["kernel_hz"] == z["pclk_hz"] == 32_000_000,
        "sync",
    )
    ppm = q(b["crystal"]["ppm_pressure"])
    need(ppm == row["ppm"] and ppm > 0, "rated stress")
    ft = Q(10**9, z["pclk_hz"]) / (1 + ppm / 10**6)
    st = Q(10**9, z["pclk_hz"]) / (1 - ppm / 10**6)
    need(
        h * ft > 600
        and low * ft > 1600
        and period == (h + low) * Q(10**9, z["pclk_hz"]),
        "counts",
    )
    svc.near(float(ft * (h + low)), z["period_no_edge_ns"][0])
    svc.near(float(st * (h + low + 2)), z["period_no_edge_ns"][1])
    return (
        dict(
            lo=rail_l,
            hi=rail_h,
            cap=q(s["total_pf"]),
            vol=q(k["vol_v"]),
            sink=q(min(k["peer_iol_ma"], k["mc_iol_ma"])),
            d=d,
            wire=wire,
            rp0=n * d,
            rp1=n * u + wire,
            leak=(pins + Q("0.05")) / 1000,
            fbase=ft * (h + low),
            slow_base=st * (h + low),
            worst=st * (h + low + 2),
            period=period,
            early_high=h * ft - 600,
            early_low=low * ft - 1600,
            end_ns=q(s["rise_limit_ns"]),
        ),
        b,
        row,
    )


def abstract(g):
    # Conservative Fast-mode minimum; the stronger fall row is separate, since
    # the user manual identifies exceptions for mixed-mode installations.
    fast, slow, worst, period = [
        g[k] for k in ("fbase", "slow_base", "worst", "period")
    ]
    room = period - fast
    need(0 < room < 20 and worst >= slow > period, "stress interval")
    area = Q(2, 5) * g["lo"] * g["cap"]
    rise = Q(20)
    fall = 20 * g["lo"] / Q("5.5")
    return dict(
        fastest_count_room_ns_up=up(room),
        minimum_charge_pc=down(area),
        required_average_ma_if_zero_fall_down=down(area / room),
        available_average_charge_pc_at_300ma_up=up(room * 300),
        zero_slope_at_slow_source_hz_up=up(10**9 / slow),
        zero_slope_at_slow_source_last_sync_hz_up=up(10**9 / worst),
        min_fast_rise_ns=20,
        base_fast_mode_min_fall_ns_down=down(fall),
        compliant_rise_zero_fall_hz_up=up(10**9 / (fast + rise)),
        both_minimum_hz_up=up(10**9 / (fast + rise + fall)),
        needed_delay_range_ns_for_9_edges_down=down(delay_span(9, fast + rise, period)),
        needed_delay_range_ns_for_90_edges_down=down(
            delay_span(90, fast + rise, period)
        ),
        ceiling_scope="AN4235 full-slope model. 300 mA is the most permissive TMUX pulse rating, not a bus or clamp rating.",
        current_basis="Single lumped 120 pF, one receiver rail, no line split, 30 to 70 percent.",
        excludes_only="Self-clocked SCL owners retaining the count profile and finite-delay one-to-one forwarding. No claim about other masters, asynchronous regeneration or authorized role changes.",
    )


def branch(g, nominal):
    need(type(nominal) is int and nominal in R, "E24 interval")
    lo, hi, c = [g[k] for k in ("lo", "hi", "cap")]
    r0, r1, rb = g["rp0"], g["rp1"], g["d"] * nominal
    leak = g["leak"]

    # Arbitrary far end of Rb in [0,VDD]. Includes a switch that stalls or
    # toggles during threshold crossing; excludes unbounded SEL feedthrough.
    def fast(x):
        return (hi - x) * 1000 * (1 / r0 + 1 / rb) + leak

    def slow(x):
        return 1000 * ((lo - x) / r1 - x / rb) - leak

    a, b = lo * 3 / 10, hi * 7 / 10
    a1, b1 = hi * 3 / 10, lo * 7 / 10
    static = fast(g["vol"])
    low = g["vol"] + fast(0) * g["wire"] / 1000
    reasons = []
    if fast(0) > g["sink"]:
        reasons.append("stuck-on current")
    if low >= min(a, Q("0.8")):
        reasons.append("idle-low")
    if slow(b) <= 0:
        reasons.append("late net current")
    answer = dict(
        ohm=nominal,
        at_zero_ma_up=up(fast(0)),
        at_vol_ma_up=up(static),
        low_v_up=up(low),
        late_current_ma_down=down(slow(b)),
        blocked=reasons,
    )
    if reasons:
        return answer
    # Same receiver on each edge, independent rail endpoints for the wide interval.
    tfast = transit(c, a, b1, fast(a), fast(b1))[0]
    tslow = transit(c, a, b, slow(a), slow(b))[1]
    tonset = transit(c, low, a, fast(low), fast(a))[0]
    limit = g["end_ns"]
    high = g["early_high"]
    if tfast < 20:
        reasons.append("min-rise")
    if tslow > limit:
        reasons.append("max-rise")
    if high < tslow:
        reasons.append("early-high")
    if g["fbase"] + tonset < g["period"]:
        reasons.append("minimum period")
    # Additional current through the control path etc. Budget assumes a single
    # traversal, signed disturbance integrated separately in each direction.
    minus = min(limit - tslow, high - tslow) * slow(b)
    plus = (tfast - 20) * fast(b)
    pre = (tonset + g["fbase"] - g["period"]) * fast(a)
    fall_long = fast(a) + c * (b - a) / limit
    fall_short = slow(b) + c * (b1 - a1) / (20 * hi / Q("5.5"))
    if fall_long > fall_short:
        reasons.append("dynamic current")
    answer.update(
        fastest_rise_ns_down=down(tfast),
        wide_rise_ns_up=up(tslow),
        early_high_margin_ns_down=down(high - tslow),
        early_low_margin_ns_down=down(g["early_low"]),
        onset_min_ns_down=down(tonset),
        fall_sufficient_pointwise_ma=[up(fall_long), down(fall_short)],
        worst_rail_branch_ma_up=up(hi * 1000 / rb),
        extra_two_line_steady_mw_up=up(2 * hi**2 * 1000 / rb),
        residual_charge_pc_down=dict(
            removed_during_rise=down(minus),
            added_during_rise=down(plus),
            added_before_low_threshold=down(pre),
        ),
        active_max_hz_up=up(10**9 / (g["fbase"] + tfast)),
        release_only_max_hz_up=up(10**9 / (g["fbase"] + tonset)),
        required_delay_range_9_edges_ns_down=down(
            delay_span(9, g["fbase"] + tfast, g["period"])
        ),
        required_extra_charge_pc_down=down(
            c * (b1 - a) - fast(a) * (g["period"] - g["fbase"])
        ),
    )
    return answer


def ideal(g, nominal):
    # Demonstration model only. An ideal open switch and a threshold at VIH.
    a, b, v, c = Q("0.99"), Q("2.31"), Q("3.3"), g["cap"]
    switch = Q("1.35")
    conductance = Q(1000, 1800)

    def integral(low, h, y):
        return transit(c, low, h, (v - low) * y, (v - h) * y)

    base = integral(a, b, conductance)
    first = integral(a, switch, conductance)
    second = integral(switch, b, conductance + Q(1000, nominal))
    return dict(
        passive_ns_down=down(base[0]),
        ideal_active_ns_up=up(first[1] + second[1]),
        reduction_ns_down=down(base[0] - first[1] - second[1]),
    )


def proposal(assigned, ground, part=TI):
    need(part == TI, "active high selection required")
    rail = svc.one(set(x["pull_to"] for x in assigned["lines"]))
    ports = {"4": ground, "8": rail}
    resistors = []
    need(rail != ground, "common ground")
    for signal, source, drain, select in [
        ("SCL", "1", "2", "7"),
        ("SDA", "5", "6", "3"),
    ]:
        row = svc.one(x for x in assigned["lines"] if x["signal"] == signal)
        transient = f"{signal}_switched"
        ports.update({source: rail, drain: transient, select: row["net"]})
        resistors.append([transient, row["net"]])
    need(len(ports) == 8 and len(set(ports.values())) == 6, "channel alias")
    return dict(
        mpn=part,
        pins=ports,
        added_resistive_connections=resistors,
        bypass_between=[rail, ground],
        required_bypass_uf=[0.1, 10],
        active_high=True,
        fitted=False,
    )


def generate(package, receipt, ti_pdf=None):
    need(type(receipt) is str and len(receipt) == 64, "receipt required")
    base = rp.current_inputs(package, receipt)
    packet = svc.load(package)
    rp.same(packet["identity"], base["identity"], "baseline")
    books = svc.feedback.catalogs(svc.LIB, None)
    g, b, row = make_context(packet, books)
    if ti_pdf is not None:
        need(svc.sha(ti_pdf) == REF["sha256"], "TI reference")
    url, location, digest = topo.SOURCES["UM10204.pdf"]
    trials = [branch(g, v) for v in R]
    feasible = [i for i in trials if not i["blocked"]]
    need(feasible, "no candidate")
    n = feasible[0]["ohm"]
    extra = proposal(b, packet["source"]["board"]["ground"])
    need(
        len(b["lines"]) == 2
        and all(x["pull_to"] == extra["pins"]["8"] for x in b["lines"]),
        "power",
    )
    criteria = abstract(g)
    remaining = {
        k: row["window_margins_ns"][k]
        for k in (
            "raw_low",
            "raw_high",
            "spike",
            "data_setup",
            "data_hold",
            "data_valid",
        )
    }
    need(min(remaining.values()) >= 0, "counter margin drift")
    report = dict(
        schema="SwitchedPull/1",
        baseline=base,
        binding=dict(
            af=b["af"],
            nets=b["lines"],
            stimulus=b["stimulus"],
            pull=b["pull"],
            crystal=b["crystal"],
            assembled_bom_sha256=b["assembled_bom_sha256"],
            counters=packet["source"]["timing"]["contract"]["fitted_proof"]["binding"][
                "counters"
            ],
        ),
        references={
            **books[0]["sources"],
            TI: REF,
            "CRCW0805": dict(
                url=svc.VENDOR, sha256=svc.VENDOR_SHA, locator="20035 F/K"
            ),
            "Fast": dict(url=url, sha256=digest, locator=location),
        },
        methods={
            p.name: svc.sha(p)
            for p in map(Path, (__file__, rp.__file__, svc.__file__, topo.__file__))
        },
        ti_raw_checked=ti_pdf is not None,
        clock=criteria,
        unchanged_count_margins_with_300ns_assumption=remaining,
        clock_stress=dict(
            positive_ppm=row["ppm"],
            kernel_hz=row["kernel_hz"],
            ticks=[row["min_ticks"], row["max_ticks"]],
            arm_ns_down=down(g["fbase"]),
            early_high_allowance_ns_up=up(g["early_high"]),
        ),
        proposal=extra,
        model=dict(
            worst_direct_leak_budget_ua=up(g["leak"] * 1000),
            total_per_line_pf=up(g["cap"]),
            sel_pin_pf_reserved_within_total=2,
            select_low_max_v=0.8,
            select_high_min_v=1.35,
            unknown_drain_voltage_domain_v=[0, up(g["hi"])],
            switch_reference_only=dict(
                on_ohm_max_10ma=9.5,
                transition_ns_max_200ohm_15pf_2v=20,
                charge_pc_typ_1v_1nf=-1.5,
            ),
        ),
        chosen_conditional_ohm=n,
        ideal_3v3_no_leak=ideal(g, n),
        trials=trials,
        screening_only=True,
        conditional_rate_miss=all(
            x["active_max_hz_up"] < b["stimulus"]["bus_hz"] for x in feasible
        ),
        verified_rate_hz=None,
        limitations=[
            "No new routing or approvals. Preserve full 120 pF on each common bus node including select, no partition credit.",
            "Arbitrary drain terminal in its recommended interval. No switch timing, charge, or trigger assumption used for the bounds.",
            "Pointwise direct-line disturbance limited to original +/-20 uA plus 0.05 uA SEL. Missing dynamic feedthrough and recrossing evidence.",
            "Check ground offsets, distributed loading, effective pull path after reroute, switch supply and rail transients.",
            "Fall-current band is sufficient in a lumped model. DC sink at VOL or clamp ratings cannot establish it.",
            "Stable active controller with no extra falling-edge origin. Clock-stress endpoints are conditional, not measured.",
            "Peer compliance, absolute frequency, injection, power-off state, setup/hold and thermal acceptance require separate evidence.",
        ],
    )
    need(rp.current_inputs(package, receipt) == base, "changed package")
    return report


def verify(package, receipt, stored, ti_pdf=None):
    result = generate(package, receipt, ti_pdf)
    rp.same(stored, result, "switched pull replay mismatch")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--expect-receipt", required=True)
    p.add_argument("--switch-pdf", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--verify", type=Path)
    group.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.verify:
        verify(a.package, a.expect_receipt, svc.read(a.verify), a.switch_pdf)
        return
    report = generate(a.package, a.expect_receipt, a.switch_pdf)
    if a.out:
        need(not a.out.resolve().is_relative_to(a.package.resolve()), "package output")
        with a.out.open("xb") as fp:
            fp.write(rp.canonical(report) + b"\n")
    else:
        print(rp.canonical(report).decode("utf8"))


if __name__ == "__main__":
    main()
