"""Reviewed F0 timing replay, separate from conditional distributed-edge pressures."""

import argparse
from dataclasses import dataclass
from fractions import Fraction as F
from math import ceil, floor, lcm
import json
from pathlib import Path

import clock_spatial_060 as spatial

import clock_release_059 as release  # noqa:E402
import clock_target_057 as tgt  # noqa:E402

svc, need, q = release.svc, release.need, release.q
PERIOD = 2500
RATE = 400_000
HZ = 32_000_000
KEYS = "dnf presc sclh scll sdadel scldel".split()


def fld(z):
    r = {k: z[k] for k in KEYS}
    for k, v in r.items():
        need(
            type(v) is int
            and (1 if k == "dnf" else 0) <= v <= (255 if k in ("sclh", "scll") else 15),
            "counter " + k,
        )
    return r


def pair(x):
    need(isinstance(x, (tuple, list)) and len(x) == 2, "interval")
    a, b = map(q, x)
    need(0 <= a <= b, "edge range")
    return a, b


def down(x):
    return floor(x * 10**6) / 10**6


def up(x):
    return ceil(x * 10**6) / 10**6


def span(x):
    return [down(x[0]), up(x[1])]


def ticks(ppm, guard):
    e = q(ppm) / 10**6
    need(0 <= e < 1 and 0 <= q(guard) < 1, "clock pressure")
    return F(10**9, HZ) / (1 + e) - guard, F(10**9, HZ) / (1 - e) + guard


@dataclass(frozen=True)
class Line:
    rise: tuple
    wide: F
    onset: F
    to_high: F
    fall: tuple
    fall_wide: F
    output: tuple

    def validate(self):
        rise = pair(self.rise)
        fall = pair(self.fall)
        pair(self.output)
        need(
            rise[0] > 0
            and 0 <= self.onset
            and self.wide >= rise[1]
            and self.fall_wide >= fall[1]
            and self.to_high >= max(self.onset, rise[1]),
            "inconsistent transition envelopes",
        )


def line_report(line):
    return dict(
        rise_ns=span(line.rise),
        wide_threshold_ns_up=up(line.wide),
        release_to_low_ns_down=down(line.onset),
        release_to_high_ns_up=up(line.to_high),
        fall_ns=span(line.fall),
        wide_fall_ns_up=up(line.fall_wide),
        output_fall_ns=span(line.output),
    )


def pressure(p, proof, held, fall, output):
    # Reconstruct the earliest motion out of the initial low range and
    # latest permanent crossing of the high threshold from full RC margins.
    v, w = map(q, proof["rails_v"])
    a, b = map(q, p["fitted"]["resistance_bounds_ohm"])
    c = q(proof["frozen"]["total_pf"]) / 1000
    d = q(p["path_ohm_up"])
    i = q(p["assumed_leak_ua"]) / 10**6
    t0 = 32 * d * c
    eta = d * i + (w + d * i) * F(3, 8) ** 32
    A, B = v - (b + d) * i, w + (b + d) * i
    release_max = t0 + release.rc.log_step(
        (b + d) * c, A, -2 * d * i - eta, 7 * w / 10 + eta, True
    )
    case = p["release"]
    if held:
        s = case["short_low"]
        need(s["no_early_crossing"], "cannot assert short low")
        z = q(s["early_max_v_up"]) + eta
        onset = (
            t0 + release.rc.log_step(a * c, B, z, 3 * v / 10 - eta, False)
            if z < 3 * v / 10 - eta
            else F(0)
        )
        rise = pair(s["independent_thresholds"]["rise_ns"])
        wide = rise[1]
    else:
        onset = F(0)
        rise = pair(case["wide_start_same_reference"]["rise_ns"])
        wide = pair(case["wide_start_independent_thresholds"]["rise_ns"])[1]
    # Round fixed inputs outwards once before the exact counter search.
    return Line(rise, wide, q(down(onset)), q(up(release_max)), fall, fall[1], output)


def evaluate(registers, tick, lines, edge_floor, output_floor):
    """Only fixed-counter checks. No reprogramming and no guarantee."""
    scl, sda = lines
    for wire in lines:
        wire.validate()
    z = fld(registers)
    a, b = pair(tick)
    need(a > 0, "nonpositive tick")
    d, p = z["dnf"], z["presc"] + 1
    h, low = (z["sclh"] + 1) * p, (z["scll"] + 1) * p
    t, u = (z["scldel"] + 1) * p, z["sdadel"] * p
    n = h + low + 2 * (d + 2)
    need(n * RATE == HZ and low > u + t, "inexact nominal or delay overlap")
    # Preserve original 300 ns launch reserve even under tighter pressures.
    fall = max(F(300), sda.fall_wide, scl.fall_wide)
    slew = max(fall, sda.wide, scl.rise[1])
    valid = b * (u + d + 4) + slew
    primary = dict(
        data_hold=a * (u + d + 3) - fall,
        data_valid=900 - valid,
        data_setup=a * t - 100 - slew,
        raw_high=a * h - 600,
        raw_low=a * low - 1300,
        early_high=a * (h + d + 2) - 600 - scl.wide,
        early_low=a * (low + d + 2) - 1300 - scl.fall_wide,
        spike=a * d - 50,
        passive_cycle=a * n + scl.onset - PERIOD,
    )
    window = dict(
        kernel_low=1300 - b * (d + 4),
        kernel_high=600 - b,
        apb=F(4 * PERIOD, 3) - b,
        remote_setup_vs_tick=100 - b,
        tx_setup_no_stretch=1300 - valid - 100,
        data_delay_hold=primary["data_hold"],
        data_delay_valid=primary["data_valid"],
        programmed_setup=primary["data_setup"],
        spike=primary["spike"],
    )
    extra = dict(
        data_or_ack_from_zero=900 - b * (u + d + 4) - sda.to_high,
        p639_guard=900 - b * (u + d + 4) - 260 - max(sda.wide, sda.output[1]),
        remote_data_setup=1300 - 900 - 100,
    )
    edges = {}
    for name, x in zip(("scl", "sda"), lines, strict=True):
        edges.update(
            {
                name + "_rise_min": x.rise[0] - edge_floor,
                name + "_rise_max": 300 - x.rise[1],
                name + "_fall_min": x.fall[0] - output_floor,
                name + "_fall_max": 300 - x.fall[1],
                name + "_output_min": x.output[0] - output_floor,
                name + "_output_max": 250 - x.output[1],
            }
        )
    ideal = a * n, b * (n + 2)
    wire = ideal[0] + scl.rise[0] + scl.fall[0], ideal[1] + scl.rise[1] + scl.fall[1]

    def ns(i, j):
        return (i * a, j * b)

    times = dict(
        tick_ns=(a, b),
        digital_filter_ns=ns(d, d),
        sync_excluding_slope_each_ns=ns(d + 2, d + 3),
        high_ns=ns(h + d + 2, h + d + 3),
        low_ns=ns(low + d + 2, low + d + 3),
        sdadel_programmed_ns=ns(u, u),
        sdadel_effective_ns=ns(u + 1, u + 1),
        scldel_ns=ns(t, t),
        period_no_edge_ns=ideal,
        an4235_period_ns=wire,
        an4235_hz=(10**9 / wire[1], 10**9 / wire[0]),
    )
    room = PERIOD - 1300 - 600 - scl.rise[1] - scl.fall[1]
    cross_room = PERIOD - 1300 - 600 - scl.wide - scl.fall_wide
    return dict(
        times=times,
        margins=primary,
        window=window,
        extra=extra,
        edges=edges,
        low_room=room,
        cross_room=cross_room,
        valid=valid,
        fastest_by_onset=10**9 / (ideal[0] + scl.onset),
        nominal_ticks=n,
        max_ticks=n + 2,
        zero_fall_upper=10**9 / (ideal[0] + scl.rise[0]),
    )


def status(result):
    times = result["times"]
    core = result["window"]
    ok = (
        all(core[k] > 0 for k in ("kernel_low", "kernel_high", "apb"))
        and min(core.values()) >= 0
    )
    strict = (
        ok and min(result["edges"].values()) >= 0 and min(result["extra"].values()) >= 0
    )
    hits = times["an4235_hz"][0] <= RATE <= times["an4235_hz"][1]

    def visible(xs):
        return {k: down(v) for k, v in xs.items()}

    return dict(
        timing={k: span(v) for k, v in times.items()},
        edge_margins_ns_down=visible(result["edges"]),
        controller=dict(
            margins_ns_down=visible(result["margins"]),
            passage_in_model=strict and hits and min(result["margins"].values()) >= 0,
            nominal_ticks=result["nominal_ticks"],
            max_ticks=result["max_ticks"],
            contains_400k=hits,
            zero_fall_relaxation_hz_up=up(result["zero_fall_upper"]),
            onset_only_upper_hz=up(result["fastest_by_onset"]),
            finite_edge_shortfall_hz_down=down(max(F(0), RATE - times["an4235_hz"][1])),
        ),
        addressed=dict(
            margins_ns_down=visible(core),
            additional_guards_ns_down=visible(result["extra"]),
            data_ack_valid_latest_ns_up=up(result["valid"]),
            cycle_slack_ns_down=down(result["low_room"]),
            cross_slack_ns_down=down(result["cross_room"]),
            allowed_low_ns=[1300, down(1300 + result["low_room"])]
            if result["low_room"] >= 0
            else None,
            window_in_model=strict and result["low_room"] >= 0,
            cross_pressure_in_model=strict and result["cross_room"] >= 0,
        ),
    )


def search(tick, lines):
    """Exhaustive original divider budget in integer units, preserving tie order."""
    scl, sda = lines
    a, b = tick
    fw = max(F(300), scl.fall_wide, sda.fall_wide)
    values = [
        a,
        b,
        fw,
        max(fw, sda.wide, scl.rise[1]),
        scl.wide,
        scl.fall_wide,
        scl.onset,
    ]
    u = lcm(*(t.denominator for t in values))
    af, bf, fall, slew, wide, cross, onset = [int(t * u) for t in values]
    best = None
    count = 0
    if a <= 0 or b > 100:
        return dict(count=0, best=None)
    for d in range(1, 16):
        if (
            d * af < 50 * u
            or (d + 4) * bf >= 1300 * u
            or HZ // RATE * af + onset < PERIOD * u
        ):
            continue
        budget = HZ // RATE - 2 * (d + 2)
        for p in range(1, 17):
            if budget % p:
                continue
            high_low = []
            for h in range(1, budget // p):
                low = budget // p - h
                margin = min(
                    h * p * af - 600 * u,
                    low * p * af - 1300 * u,
                    (h * p + d + 2) * af - 600 * u - wide,
                    (low * p + d + 2) * af - 1300 * u - cross,
                )
                if margin >= 0:
                    high_low.append((h, low, margin))
            if not high_low:
                continue
            for sd in range(16):
                guard = min(
                    (sd * p + d + 3) * af - fall, 900 * u - slew - (sd * p + d + 4) * bf
                )
                if guard < 0:
                    continue
                for sc in range(16):
                    local = min(guard, (sc + 1) * p * af - 100 * u - slew)
                    if local < 0:
                        continue
                    for h, low, margin in high_low:
                        if low <= sd + sc + 1:
                            continue
                        count += 1
                        score = min(local, margin)
                        if best is None or score > best[0]:
                            best = (
                                score,
                                dict(
                                    dnf=d,
                                    presc=p - 1,
                                    sclh=h - 1,
                                    scll=low - 1,
                                    sdadel=sd,
                                    scldel=sc,
                                ),
                            )
    return dict(count=count, best=None if best is None else best[1])


def anchor(src, proof):
    """Verify fitted copper, MCU/pull supply, sources and reviewed card identity."""
    reg = src["regulation"]
    supply = src["supply_audit"]
    nominal, err = q(reg["rail_v"]), q(reg["output_tolerance"])
    rails = pair(proof["rails_v"])
    need(
        reg["output_tolerance"] == 0.03
        and nominal == F(33, 10)
        and rails == (nominal * (1 - err), nominal * (1 + err)),
        "rail specification",
    )
    for got, want in zip(supply["output_spec_v"], rails, strict=True):
        svc.near(got, float(want))
    need(supply["input_connector_v"] == [4.75, 5.25], "input specification")
    t = src["timing"]
    c = t["contract"]
    k = c["limits"]
    f = c["fitted_proof"]
    body = f["binding"]
    need(
        body["fitted"]
        and body["rail_v"] == k["rail_v"] == proof["rails_v"]
        and body["counters"]
        == {key: c["clock_tree"]["selected"][key] for key in svc.fitted.FIELDS}
        and body["conditions"] == t["conditions"]
        and body["board_sha256"] == svc.digest(src["board"])
        and body["routes_sha256"] == svc.digest(src["routes"])
        and proof["host"]["domain"] == "VDD"
        and proof["clock"]["kernel"] == "PCLK"
        and proof["clock"]["kernel_hz"] == HZ
        and proof["frozen"]["bus_hz"] == RATE,
        "source conditions",
    )
    need(
        svc.fitted.digest(svc.fitted.REGISTRY)
        == svc.fitted.APPROVED
        == f["registry_sha256"],
        "approved sources",
    )
    row = svc.fitted.review(svc.read(svc.fitted.REGISTRY), body)
    svc.same(row.get("bounds", {}), f["bounds"], "edge source")
    svc.same(row.get("source"), f["source"], "source provenance")
    control = svc.one(x for x in supply["domains"] if x["name"] == "controller")
    pulls = svc.one(x for x in supply["domains"] if x["name"] == "indicator_pulls")
    rail = control["net"]
    ground = src["board"]["ground"]
    nets = src["schematic"]["nets"]

    def check(pin, name):
        need(pin in nets[name], "wrong physical terminal")
        uid, n = pin.split(".")
        obj = svc.one(it for it in src["board"]["parts"] if it["id"] == uid)
        need(
            obj["bind"][n] == name and src["schematic"]["bom"][uid] == obj["mpn"],
            "supply terminal",
        )

    need(
        pulls["net"] == rail
        and control["source"] == pulls["source"]
        and control["nominal_v"] == pulls["nominal_v"] == reg["rail_v"],
        "power domains",
    )
    out, ret = control["source"]
    check(out, rail)
    check(ret, ground)
    check(proof["counterpart_pressure"]["ground"], ground)
    need(
        out.split(".")[0] == supply["regulator_id"] == ret.split(".")[0]
        and src["schematic"]["bom"][supply["regulator_id"]] == supply["part"],
        "controller regulator",
    )
    ports = []
    for x in proof["lines"]:
        path = x["fitted"]
        terminal = path["ref"] + ".1"
        need(path["pull_to"] == rail and terminal in pulls["feed"], "signal pull")
        check(terminal, rail)
        for probe in (path["ref"] + ".2", path["host"], path["header"]):
            check(probe, path["net"])
        ports.append(
            {
                f: path[f]
                for f in ("host", "header", "net", "signal", "route_sha256", "ref")
            }
        )
    for n in (24, 36, 48):
        pin = src["mux"]["controller"] + "." + str(n)
        need(pin in control["feed"], "VDD feed")
        check(pin, rail)
    return dict(
        scope="regulated rail target only",
        rail=rail,
        return_net=ground,
        regulator=out,
        regulator_mpn=supply["part"],
        rail_v=proof["rails_v"],
        source=control["source"],
        pins=ports,
        ground=proof["counterpart_pressure"]["ground"],
        status=supply["status"],
        qualified=supply["qualified"],
        holds=supply["holds"],
        regulator_conditions_sha256=svc.digest(supply),
        fitted_sha256=svc.digest(body),
        edge_registry_sha256=f["registry_sha256"],
        timing_source_sha256=svc.digest(t["evidence"]),
        timing_card_sha256=body["rated"]["timing_sha256"],
    )


def old_check(z, tick, line):
    """Cross-check the unmodified native rows including all originally emitted delays."""
    x = evaluate(z, tick, (line, line), F(20), F(0))
    choice = search(tick, (line, line))
    need(
        choice["count"] == z["feasible_exact"] and choice["best"] == fld(z),
        "counter search",
    )
    for key, values in x["times"].items():
        for a, b in zip(values, z[key], strict=True):
            svc.near(b, float(a))
    ext = z["external_scl"]
    for key, y in [("margins", z["margins_ns"]), ("window", ext["margins_ns"])]:
        need(x[key].keys() == y.keys(), "margin schema")
        for k, v in x[key].items():
            svc.near(y[k], float(v))
    svc.near(ext["cycle_slack_ns"], float(x["low_room"]))
    svc.near(ext["data_ack_valid_latest_ns"], float(x["valid"]))
    svc.near(z["fast_hz"], float(x["fastest_by_onset"]))
    need(
        z["reaches_400k_with_finite_edges_in_model"]
        == (x["times"]["an4235_hz"][0] <= RATE <= x["times"]["an4235_hz"][1]),
        "native service",
    )
    return dict(
        registers=choice["best"],
        feasible_exact=choice["count"],
        old_edge_model_hz=span(x["times"]["an4235_hz"]),
        matched_times=sorted(x["times"]),
        matched_host=sorted(x["margins"]),
        matched_addressed=sorted(x["window"]),
    )


def scenario(z, tick, lines, edge_floor, fall_floor):
    x = evaluate(z, tick, lines, edge_floor, fall_floor)
    choice = search(tick, lines)
    alternative = choice["best"]
    alt = None
    if alternative and alternative != fld(z):
        alt = status(evaluate(alternative, tick, lines, edge_floor, fall_floor))
    return dict(
        fixed_registers=fld(z),
        fitted_counter_replay=status(x),
        exact_digital_screen=choice,
        candidate_recheck=alt,
        counter_change_applied=False,
    )


def witnessed(t):
    """Read only the reviewed card already matched to actual assembly by anchor().
    Missing spatial/temporal edges remain missing. Never substitute any RC pressure.
    """
    f = t["contract"]["fitted_proof"]
    evidence = {k: svc.fitted.enclosure(*v) for k, v in f["bounds"].items()}
    common = [
        "absolute_tick_ns",
        "rise_ns",
        "fall_ns",
        "output_fall_ns",
        "filter_ns",
        "period_ns",
        "high_ns",
        "low_ns",
        "protocol_margin_ns",
        "peer_iol_ma_at_vol",
        "all_pin_leak_ua",
    ]
    dims = [
        "rise_ns",
        "fall_ns",
        "output_fall_ns",
        "wide_ns",
        "wide_fall_ns",
        "release_ns",
        "release_to_high_ns",
        "recross_margin_ns",
    ]
    fields = common + [p + "_" + k for p in ["scl", "sda"] for k in dims]
    missing = sorted((set(fields) | spatial.required()) - evidence.keys())
    data = dict(
        source=f["source"],
        missing=missing,
        self_clocked=None,
        addressed_evidence=None,
        original_m07=f["m07"],
    )
    if missing:
        return data
    need(f["source"]["scope"] == "installed_pvt_self_clocked", "role")
    approved = spatial.requalify(t, evidence)
    if approved is None:
        data["missing"].append("distributed_edge_context")
        return data
    # Keep the exact binary64 endpoints already rounded outwards by the
    # reviewed-card reader. Do not convert them through shortest decimals.
    bands = {k: tuple(F(v) for v in evidence[k]) for k in fields}
    lines = []
    for name in ["scl", "sda"]:

        def band(k, prefix=name):
            return bands[prefix + "_" + k]

        for key in ["rise_ns", "fall_ns", "output_fall_ns"]:
            x, y = band(key)
            need(bands[key][0] <= x <= y <= bands[key][1], "aggregate mismatch")
        for key in dims:
            pair(band(key))
        lines.append(
            Line(
                band("rise_ns"),
                band("wide_ns")[1],
                band("release_ns")[0],
                band("release_to_high_ns")[1],
                band("fall_ns"),
                band("wide_fall_ns")[1],
                band("output_fall_ns"),
            )
        )
    s = t["contract"]["clock_tree"]["selected"]
    floor_fall = F(20) * q(max(t["contract"]["limits"]["rail_v"])) / q(5.5)
    data["self_clocked"] = status(
        evaluate(s, bands["absolute_tick_ns"], lines, F(20), floor_fall)
    )
    del data["self_clocked"]["addressed"]
    return data


def audit(package, expected_receipt):
    base = Path(package)
    p = release.audit(base, expected_receipt)
    packet = svc.load(base)
    src = packet["source"]
    t = src["timing"]
    tree = t["contract"]["clock_tree"]
    z = tree["selected"]
    rail = anchor(src, p)
    old = svc.feedback.edges(src)
    old_line = Line(
        pair(old["rise_30_70_ns"]),
        q(old["wide_threshold_ns"]),
        q(old["release_to_input_low_threshold_min_ns"]),
        q(old["release_to_input_high_threshold_sensitivity_ns"]),
        pair(old["total_fall_model_ns"]),
        F(300),
        pair([0, old["output_fall_limit_ns"]]),
    )
    ppm = p["clock"]["ppm_pressure"]
    timing = ticks(ppm, F(0))
    check = {
        field: old_check(tree[field], ticks(ppm, guard), old_line)
        for field, guard in [
            ("selected", F(0)),
            ("absolute_tick_sensitivity", F(3, 10)),
        ]
    }
    # Assumed 32 ns ST03 pressure and 300/250 ns limits, not measured slew.
    floor03 = F(20) + q(p["frozen"]["total_pf"]) / 10
    fall = (floor03, F(300))
    output = (floor03, q(old["output_fall_limit_ns"]))
    studied = {}
    for held, label in [(False, "independent_initial"), (True, "short_low")]:
        if held and not all(
            v["release"]["short_low"]["no_early_crossing"] for v in p["lines"]
        ):
            studied[label] = None
            continue
        lines = [
            pressure(
                svc.one(x for x in p["lines"] if x["fitted"]["signal"] == key),
                p,
                held,
                fall,
                output,
            )
            for key in ["SCL", "SDA"]
        ]
        cases = {}
        for case, when in [
            ("nominal", timing),
            ("additional_tick_stress", ticks(ppm, F(3, 10))),
        ]:
            cases[case] = scenario(z, when, lines, floor03, floor03)
        studied[label] = dict(
            scl=line_report(lines[0]), sda=line_report(lines[1]), **cases
        )
    verified = witnessed(t)
    target = tgt.coexist(src)
    role = p["host"]["mux"]
    svc.same(target["resources"][role["unit"]], role, "peripheral mux")
    need(
        packet["identity"]
        == p["identity"]
        == release.rc.replay.current_inputs(base, expected_receipt)["identity"],
        "package change",
    )
    return dict(
        schema="JointClock/1",
        status=p["m07"]["status"],
        identity=p["identity"],
        original_conditions=p["frozen"],
        power=rail,
        chip=p["controller"],
        mux=role,
        edge_calculation_sha256=svc.digest(p),
        arm_clock=p["clock"],
        hardware=p["hardware"],
        release_conditions=p["scope"],
        unverified=p["unverified"],
        crystal=p["m06"],
        native=check,
        reviewed=verified,
        conditional=studied,
        scope=[
            "Boot and HSE, endpoint and supply corner evidence remain separate. No copper or configuration change.",
            "Conditional profiles retain the original 300 ns data guard. ST03 32 ns fall floor and all fall maxima are assumed. Zero-fall relaxation also reported.",
            "Self clocking preserves nominal digital calibration and all timing margins. Exact digital count does not prove loaded 400 kHz.",
            "Addressed mode assumes one compliant external controller, no stretch, 7-bit matched address, 100 ns setup, 900 ns max data/ACK valid, 600 ns start/restart/stop, 1300 ns free. Single byte, timely service, no stop-mode or reload.",
            "Target windows are conditional. The independent-threshold pressure is additional. Never promote one role from the other.",
            "Scenario count is native digital timing feasibility. Every candidate is replayed at the physical limits and none is applied to the board.",
        ],
    )


def verify(package, expected_receipt, stored):
    svc.same(audit(package, expected_receipt), stored, "joint clock report")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--out", type=Path)
    g.add_argument("--verify", type=Path)
    a = parser.parse_args()
    if a.verify:
        verify(a.package, a.expect_receipt, svc.read(a.verify))
    else:
        obj = audit(a.package, a.expect_receipt)
        if a.out:
            need(
                not a.out.resolve().is_relative_to(a.package.resolve()),
                "protected package",
            )
            with a.out.open("x", encoding="utf8") as f:
                json.dump(obj, f, allow_nan=False, sort_keys=True, indent=2)
        else:
            print(json.dumps(obj, allow_nan=False, sort_keys=True))
