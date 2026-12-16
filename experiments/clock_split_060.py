"""Independent line-by-line open-drain synthesis. No credit to an unapplied part."""

import argparse
from fractions import Fraction as F
from itertools import product
from math import ceil, floor
import json
from pathlib import Path
import re

import clock_joint_060 as j  # noqa:E402
import clock_tree_058 as tree  # noqa:E402

rc, svc, need, q = j.release.rc, j.svc, j.need, j.q
up, down, span = j.up, j.down, j.span
NAMES = ("SCL", "SDA")


def separation(v, w, a, b, c, d, i):
    """Uniform comparison for one R in [a,b], in units of R*C; C in nF."""
    low = 3 * v / 10
    top = 7 * w / 10
    A, B = v - (b + d) * i, w + (b + d) * i
    eta = d * i + (w + d * i) * F(3, 8) ** 32
    need(
        0 < v <= w and c > 0 and 0 < 33 * d < a <= b and i >= 0 and A > top + eta,
        "comparison domain",
    )
    spread = d * (B + d * i + eta) / (a - d)
    early = low + (B - low) * 33 * d / a + d * i
    # Upper bound to settled 30% at any point, even if another node
    # crossed and fell back early. Extra d*i guards a held driver's release.
    t30 = 32 * d / a + rc.log_step(
        1 + d / a, A, -2 * d * i - eta, 3 * w / 10 + eta, True
    )
    rise = rc.log_step(
        F(1), B, max(3 * w / 10 + spread, early) + eta, 7 * v / 10 - eta, False
    )
    need(early < 7 * v / 10 and 0 < t30 < rise, "no positive separation proved")
    return t30, rise


def continuum(p, k, extra=0):
    """Conservative sink check + arbitrary-distribution envelope, not a silicon limit."""
    v, w = map(q, p["rails_v"])
    d = max(q(row["path_ohm_up"]) for row in p["lines"]) + F(extra, 1000)
    i = q(k["per_pin_ua"]) * 2 / 10**6
    sink = q(k["peer_iol_ma"]) / 1000
    c = q(p["frozen"]["total_pf"]) / 1000
    need(0 < i < sink and 0 <= q(k["vol_v"]) < 3 * v / 10, "sink")
    lo = (w - q(k["vol_v"])) / (sink - i)
    hi = F(3000)
    # For R >= hi at the equal-reference, zero-leak corner the lower
    # coefficient uses d/hi, decreasing the rise bound for every such R.
    # b disappears at i=0; no co-located lumped-C assumption is needed.
    _, slow = separation(v, v, hi, hi, c, d, F(0))
    need(hi * c * slow > p["frozen"]["rise_limit_ns"], "uncertified upper range")
    early, rise = separation(v, w, lo, hi, c, d, i)
    gap = (rise - early) * lo * c
    return dict(
        max_path_ohm_up=up(d),
        domain_ohm=span((lo, hi)),
        excluded_at_or_above_ohm=int(hi),
        rise_at_or_above_ns_down=down(hi * c * slow),
        release_to_30_over_RC_up=up(early),
        rise_over_RC_down=down(rise),
        zero_fall_guard_gap_ns_down=down(gap),
        finite_fall_guard_gap_ns_down=down(gap + 20 + 100 * c),
        original_dual_bound_feasible=gap <= 0,
        scope="Single root, same fixed pull and load per edge. The accepted pressure includes the common-reference, zero-leak corner. No inference on actual switching threshold, active acceleration or average rates.",
    )


def catalog(p):
    directory = svc.LIB
    seed = svc.read(directory / (p["pull"]["mpn"] + ".json"))
    cards = {}

    def read(path):
        digest = svc.sha(path)
        need(path.with_suffix(".sha256").read_text().strip() == digest, "card hash")
        return svc.read(path), digest

    for file in sorted(directory.glob("CRCW0805*FKEA.json")):
        mpn = file.stem
        card, h = read(file)
        model, g = read(directory / "electrical" / file.name)
        code = re.fullmatch(r"CRCW0805(\d{1,3})([RK])(\d{0,2})FKEA", mpn)
        need(code and len("".join(code.groups())) == 4, "CRCW order code")
        value = F(code[1] + "." + (code[3] or "0")) * (1000 if code[2] == "K" else 1)
        s = card["parameters"]["value"]
        ref = F(s.rstrip("Rk")) * (1000 if s.endswith("k") else 1)
        par = model["parameters"]
        need(
            value == ref
            and card["mpn"] == mpn == model["mpn"]
            and card["manufacturer"] == "Vishay"
            and all(card[f] == seed[f] for f in ("geometry", "pins", "package"))
            and par["nominal"] == s
            and par["tolerance"] == 0.01
            and par["rated_w"] == 0.25
            and par["rated_v"] == 150
            and all(
                a["sources"]
                and all(x.startswith(svc.VENDOR + " ") for x in a["sources"])
                for a in (model, card)
            ),
            "card or footprint",
        )
        cards[mpn] = dict(ohm=float(value), sha256=h, model_sha256=g)
    path = directory / "hse" / "parts.json"
    hse, hh = read(path)
    profiles = hse["interfaces"]["bus"]["profiles"]
    for x in profiles:
        card = cards[x["mpn"]]
        need(
            x["catalog_sha256"] == card["sha256"] and card["ohm"] == x["pull_ohm"],
            "bus profile",
        )
    need(cards[p["pull"]["mpn"]]["sha256"] == p["pull"]["sha256"], "fitted digest")
    # Other populated catalog surfaces are available to generate a parallel
    # branch even if they are not individually executable pull profiles.
    analog, ha = read(directory / "analog" / "parts.json")
    f0, hf = read(directory / "mcu_supply_f0" / "parts.json")
    template = f0["parts"][p["pull"]["mpn"]]
    compare = (
        "maker",
        "pins",
        "functions",
        "roles",
        "pads_um",
        "npth_um",
        "body_um",
        "body_max_um",
        "height_um",
        "source",
        "limits",
    )
    need(
        template["source"] == svc.VENDOR
        and template["limits"] == dict(rated_w_70c=0.125, rated_v=150),
        "auxiliary normal rating",
    )
    more = {}
    for part, item in analog["parts"].items():
        match = re.fullmatch(r"CRCW0805(\d{1,2})K(\d{1,2})FKEA", part)
        if not match:
            continue
        r = F(match[1] + "." + match[2]) * 1000
        need(
            len(match[1] + match[2]) == 3
            and all(item[x] == template[x] for x in compare)
            and item["package"] in ("0805", "R0805")
            and item["parameters"] == dict(r_ohm=r, tolerance_pct=1, tcr_ppm_per_k=100),
            "auxiliary 0805",
        )
        if part in cards:
            need(q(cards[part]["ohm"]) == r, "catalog mismatch")
        else:
            more[part] = dict(
                ohm=float(r), origin="analog", article_sha256=svc.digest(item)
            )
    return dict(
        cards=cards,
        auxiliary_parallel_cards=more,
        analog_sha256=ha,
        normal_profile_sha256=hf,
        matched_profile_mpns=[x["mpn"] for x in profiles],
        hse_sha256=hh,
    )


def options(p, k):
    data = catalog(p)
    cards = data["cards"]
    pull = p["pull"]
    old = pull["mpn"]
    bounds = j.pair(p["lines"][0]["fitted"]["resistance_bounds_ohm"])
    rows = [
        dict(line=x["fitted"], budget_with_signal_contact_ohm=x["path_ohm_up"])
        for x in p["lines"]
    ]
    history = rc.select_pull(
        dict(pull=pull),
        j.pair(p["rails_v"]),
        bounds,
        q(p["frozen"]["total_pf"]),
        rows,
        k,
    )
    choices = {(a["mpn"],): q(a["ohm"]) for a in history["candidates"]}
    for mpn, info in cards.items():
        r = q(info["ohm"])
        need(choices.get((mpn,), r) == r, "part conflict")
        choices[mpn,] = r
        # Only a circuit seed, never assumed to fit the old R0805 land.
        choices[old, mpn] = 1 / (1 / q(pull["ohm"]) + 1 / r)
    for mpn, info in data["auxiliary_parallel_cards"].items():
        choices[old, mpn] = 1 / (1 / q(pull["ohm"]) + 1 / q(info["ohm"]))
    data.update(
        source=history["source"],
        source_sha256=history["sha256"],
        locator=history["locator"],
        prior_symmetric=history["selected_branch"],
        prior_sha256=svc.digest(history),
    )
    return data, choices


def grade_line(row, p, k, nom, extra):
    v, w = j.pair(p["rails_v"])
    original = q(p["pull"]["ohm"])
    a, b = (r * nom / original for r in j.pair(row["fitted"]["resistance_bounds_ohm"]))
    pf = q(p["frozen"]["total_pf"])
    d = q(row["path_ohm_up"]) + extra / 1000
    leak = q(row["assumed_leak_ua"])
    i = leak / 10**6
    vol = q(k["vol_v"])
    sink = ((w - vol) / a + i) * 1000
    worst_low = vol + d * (w / a + i)
    worst_high = v - (b + d) * i
    margin = min(q(k["peer_iol_ma"]), q(k["mc_iol_ma"])) - sink
    floor03 = 20 + pf / 10
    demand = w / a * 1000
    need(nom > 0 and extra >= 0 and leak == 2 * q(k["per_pin_ua"]), "line domain")
    score = dict(
        effective_ohm=span((nom, nom)),
        bounds_ohm=span((a, b)),
        path_ohm_up=up(d),
        sink_at_vol_ma_up=up(sink),
        peer_margin_ma_down=down(q(k["peer_iol_ma"]) - sink),
        local_margin_ma_down=down(q(k["mc_iol_ma"]) - sink),
        rail_ma_up=up(demand),
        power_mw_up=up(demand * w),
        low_mv_up=up(worst_low * 1000),
        high_mv_down=down(worst_high * 1000),
    )
    if margin < 0 or worst_low >= 3 * v / 10 or worst_high <= 7 * w / 10:
        return dict(**score, stop="DC"), None
    if b >= 3000:
        _, slow = separation(v, v, F(3000), F(3000), pf / 1000, d, F(0))
        need(slow * b * pf / 1000 > p["frozen"]["rise_limit_ns"], "rise counterexample")
        return dict(
            **score, stop="RISE_CORNER", witness_ns_down=down(slow * b * pf / 1000)
        ), None
    old = rc.bounds((v, w), (a, b), pf, d, leak, 3 * v / 10)
    prev = rc.model_interval(old["arbitrary"])
    valid = prev["covers_32_to_300"] and old["before_rail"] > 0
    tick = j.ticks(p["clock"]["ppm_pressure"], F(0))[0]
    fresh = j.release.bound(
        (v, w), (a, b), pf, d, leak, vol, tick, p["frozen"]["rise_limit_ns"]
    )
    trial = dict(
        row,
        release=fresh,
        path_ohm_up=d,
        fitted=dict(row["fitted"], resistance_bounds_ohm=(a, b)),
    )
    wires = tuple(
        j.pressure(
            trial, p, held, (floor03, F(300)), (floor03, q(k["output_fall_max_ns"]))
        )
        for held in (False, True)
    )
    return dict(
        **score,
        stop=None if valid else "PRIOR_PRESSURE",
        legacy=prev,
        pre_rail_margin_ns_down=down(old["before_rail"]),
        independent=j.line_report(wires[0]),
        short_low=j.line_report(wires[1]),
        clamp_ns_up=fresh["short_low"]["required_hold_ns_up"],
    ), (wires, demand)


def inverse(z, sda):
    """Receiver-only kernel interval at fixed DNF and data counters."""
    d, m = z["dnf"], z["presc"] + 1
    u, t = z["sdadel"] * m, (z["scldel"] + 1) * m
    slew = max(F(300), sda.wide)
    lower = max(F(50, d), F(300, u + d + 3), (100 + slew) / t)
    upper = min(
        F(100),
        F(1300, d + 4),
        (900 - slew) / (u + d + 4),
        (900 - sda.to_high) / (u + d + 4),
        (640 - max(sda.wide, sda.output[1])) / (u + d + 4),
    )
    need(upper <= 100 and upper * (d + 4) < 1300, "kernel boundary")
    return lower, upper


def evaluate(z, ticks, both):
    """Original windows AND the two independent cross sensitivities."""
    receipt = []
    for hold in (False, True):
        lines = tuple(v[hold] for v in both)
        for tick in ticks:
            r = j.evaluate(z, tick, lines, F(32), F(32))
            lo, hi = inverse(z, lines[1])
            rx = min(*r["extra"].values(), *r["window"].values())
            need(
                (lo <= tick[0] and tick[1] <= hi) == (rx >= 0),
                "inverse kernel mismatch",
            )
            # Edge extrema specified by the declaration are equalities.
            # Report the limiting calculated margin, retain all edge checks.
            room = min(
                rx,
                r["cross_room"],
                r["low_room"],
                *(x for key, x in r["edges"].items() if "rise" in key or x < 0),
            )
            hit = r["times"]["an4235_hz"][0] <= j.RATE <= r["times"]["an4235_hz"][1]
            tx = hit and min(*r["margins"].values(), room) >= 0
            receipt.append((room, tx, r["times"]["an4235_hz"][1]))
    return (
        min(a[0] for a in receipt),
        all(a[1] for a in receipt),
        max(a[2] for a in receipt),
    )


def lattice(z, p, k, both, meta):
    e = q(p["clock"]["ppm_pressure"]) / 10**6
    f = q(p["frozen"]["crystal_hz"])
    source = (f * (1 - e), f * (1 + e))
    unit = p["host"]["mux"]["unit"]
    need(
        meta["min_fast_recv_mhz"] == 10
        and unit == "I2C2"
        and k["pll_in_mhz"] == [1, 24]
        and k["pll_out_mhz"] == [16, 48]
        and k["max_hclk_mhz"] == k["max_apb1_mhz"] == 48
        and p["clock"]["kernel"] == "PCLK",
        "clock bins",
    )
    permitted = tree.scale_tree(
        source, meta["min_fast_recv_mhz"] * 10**6, 10**6 * k["max_apb1_mhz"], unit
    )
    # Preserve applied counters; alternatives only explore the clock lattice.
    onset = both[0][1].onset
    rmin = min(x.rise[0] for x in both[0])
    amin = max(inverse(z, x)[0] for x in both[1])
    bmax = min(inverse(z, x)[1] for x in both[1])
    rows = []
    jitter = q(k["pll_jitter_ps"]) / 1000
    for mult, paths in sorted(permitted.items()):
        a, b = 10**9 / (mult * source[1]), 10**9 / (mult * source[0])
        # Zero extra jitter is the more generous condition for retuning.
        floor_n = ceil((j.PERIOD - onset) / a)
        ceiling_n = floor((j.PERIOD - rmin) / a)
        need(ceiling_n < floor_n, "counter conflict")
        n = mult * f / j.RATE
        rows.append(
            dict(
                nominal_hz=span((mult * f, mult * f)),
                paths=len(paths),
                counter_nominal_exact=n.denominator == 1,
                n_min_at_certified_onset=floor_n,
                n_max_zero_fall=ceiling_n,
                n_max_finite_fall=floor((j.PERIOD - rmin - 32) / a),
                target_counter_window=amin <= a and b <= bmax,
                additional_tick_window=amin <= a - jitter and b + jitter <= bmax,
            )
        )
    return dict(
        hse_pressure_hz=span(source),
        clock_divisor_paths=sum(map(len, permitted.values())),
        kernel_bins=len(rows),
        optimistic_counter_intersections=sum(
            x["n_min_at_certified_onset"] <= x["n_max_zero_fall"] for x in rows
        ),
        fixed_target_tick_ns=[up(amin), down(bmax)] if amin <= bmax else None,
        target_only_clock_windows=sum(x["target_counter_window"] for x in rows),
        target_only_clock_windows_with_tick_stress=sum(
            x["additional_tick_window"] for x in rows
        ),
        rows=rows,
        internal_only="Same period obstruction for any positive tick. Direct 8 MHz below the 10 MHz receive floor. The installed I2C2 uses PCLK, no direct HSI selector. PLL or 48 MHz changes require separate rated source and full MCU checks. Preserve HSE.",
        scope="Frequency bins alone. The two count ceilings use the shortest rise, held low and zero jitter. The addressed tick screen is necessary only. No operating mode, peer or pin reassigned.",
    )


def synthesize(p, k, z, meta, extra_mohm):
    data, choices = options(p, k)
    named = set(data["cards"]) | set(data["auxiliary_parallel_cards"])
    baseline = (p["pull"]["mpn"],)
    source = [
        svc.one(x for x in p["lines"] if x["fitted"]["signal"] == key) for key in NAMES
    ]
    ticks = [
        j.ticks(p["clock"]["ppm_pressure"], guard)
        for guard in (F(0), q(k["pll_jitter_ps"]) / 1000)
    ]
    need(
        ticks[1][0] > 0
        and k["pll_jitter_ps"] == 300
        and p["frozen"]["total_pf"] == 120,
        "timing revisions",
    )
    scored = []
    lines = []
    for row in source:
        raw = {}
        scores = {}
        for name, val in sorted(choices.items()):
            score, wire = grade_line(row, p, k, val, F(extra_mohm))
            if wire:
                raw[name] = wire
            scores["||".join(name)] = score
        scored.append(scores)
        lines.append(raw)
    feasible = [
        [name for name in raw if scores["||".join(name)]["stop"] is None]
        for raw, scores in zip(lines, scored, strict=True)
    ]
    old_ma = sum(line[baseline][1] for line in lines)
    old_pair = (baseline, baseline)
    prior = data["prior_symmetric"]
    classes = {
        "single": [],
        "matched_single": [],
        "catalog_single": [],
        "catalog_parallel_seed": [],
    }
    for pair in product(*feasible):
        single = all(len(name) == 1 for name in pair)
        local = all(part in named for name in pair for part in name)
        if not (single or local):
            continue
        both = tuple(line[name][0] for line, name in zip(lines, pair, strict=True))
        ma = sum(line[name][1] for line, name in zip(lines, pair, strict=True))
        room, tx, fastest = evaluate(z, ticks, both)
        tags = ["single"] if single else ["catalog_parallel_seed"]
        if single and local:
            tags.append("catalog_single")
        if single and pair[0] == pair[1]:
            tags.append("matched_single")
        record = (ma, -room, pair, tx, fastest)
        for key in tags:
            classes[key].append(record)

    def resolve(pair):
        return tuple(line[name][0] for line, name in zip(lines, pair, strict=True))

    def witness(pair, branches=False):
        both = resolve(pair)
        room, tx, speed = evaluate(z, ticks, both)
        dc = all(
            scores["||".join(name)]["stop"] is None
            for name, scores in zip(pair, scored, strict=True)
        )
        ma = sum(line[name][1] for line, name in zip(lines, pair, strict=True))
        changes = []
        for name, row in zip(pair, source, strict=True):
            site = row["fitted"]
            changes.append(
                dict(
                    terminal=site["ref"],
                    function=site["signal"],
                    host=site["host"],
                    pin=site["pin"],
                    remote=site["header"],
                    between=[site["pull_to"], site["net"]],
                    route_sha256=site["route_sha256"],
                    original=baseline[0],
                    proposed=list(name),
                    card_backed=all(v in named for v in name),
                    topology="parallel_seed" if len(name) > 1 else "single",
                )
            )
        details = {}
        for hold, tag in enumerate(("independent", "short_low")):
            wires = [v[hold] for v in both]
            for tick, stress in zip(ticks, ("nominal", "additional_tick"), strict=True):
                details[tag + "_" + stress] = j.scenario(z, tick, wires, F(32), F(32))
        need(
            all(
                item["fitted_counter_replay"]["addressed"]["cross_pressure_in_model"]
                for item in details.values()
            )
            == (room >= 0),
            "target replay",
        )
        result = dict(
            proposed=changes,
            applied_change=False,
            unchanged=pair == old_pair,
            current_profile_exists=pair[0] == pair[1]
            and len(pair[0]) == 1
            and pair[0][0] in data["matched_profile_mpns"],
            current_ma_up=up(ma),
            current_increase_ma_up=up(ma - old_ma),
            controller_in_all_pressures=dc and tx,
            controller_fastest_hz_up=up(speed),
            original_distributed_and_dc=dc,
            external_addressed_if_declared=dc and room >= 0,
            minimum_addressed_clock_margin_ns_down=down(room),
            details=details,
        )
        if branches:
            result["proposal"] = dict(
                kind="DERIVED_NOT_INSTALLED",
                board=p["identity"]["board"],
                revision=p["identity"]["revision"],
                material=[
                    dict(
                        mpn=name[0],
                        maker="Vishay",
                        package="R0805",
                        geometry_like=baseline[0],
                        nominal_ohm=int(choices[name]),
                        tolerance_pct=p["pull"]["tolerance_pct"],
                        tcr_ppm_per_k=p["pull"]["tcr_ppm_k"],
                        standard_w_at_70c=0.125,
                        max_v=150,
                        locator=data["locator"],
                        source_sha256=data["source_sha256"],
                    )
                    for name in sorted(set(pair))
                ],
                actions=[
                    dict(
                        operation="replace",
                        reference=m["terminal"],
                        net=m["between"][1],
                        expected=m["original"],
                        requested=m["proposed"][0],
                        route_sha256=m["route_sha256"],
                    )
                    for m in changes
                    if m["proposed"] != [m["original"]]
                ],
            )
            result["clock_ranges"] = lattice(z, p, k, both, meta)
            result["external_path"] = port_budget(
                pair, choices, source, p, k, z, ticks, both, extra_mohm
            )
        return result

    summary = {}
    winners = {}
    for tag, group in classes.items():
        accepted = [r for r in group if r[1] <= 0]
        selection = min(accepted) if accepted else None
        summary[tag] = dict(
            evaluated=len(group),
            addressed=len(accepted),
            controller=sum(r[3] for r in group),
            fastest_controller_hz_up=up(max(r[4] for r in group)) if group else None,
            min_current_pair=[list(x) for x in selection[2]] if selection else None,
        )
        if selection:
            winners[tag] = witness(selection[2], tag == "single")
    current = witness(old_pair)
    if prior:
        prior_pair = ((prior["value"]["mpn"],),) * 2
        current_prior = witness(prior_pair)
    else:
        current_prior = None
    return dict(
        materials=data,
        options_per_line=len(choices),
        prior_surviving_lines={k: len(x) for k, x in zip(NAMES, feasible, strict=True)},
        catalog_cross_product_count=len(data["cards"]) ** 2,
        independent_results=dict(zip(NAMES, scored, strict=True)),
        screens=summary,
        assembled=current,
        prior_symmetric=current_prior,
        joint_branches=winners,
        candidate_order="Lowest total worst-case static pull current, then largest minimum addressed timing margin. Ordered SCL/SDA, retain old RC screen and both initial-state envelopes. Catalogue-only parallel means a co-located electrical seed.",
    )


def port_budget(pair, vals, source, p, k, z, ticks, profiles, extra):
    # Keep the two conductors independent. Common cap and the line budgets
    # refer to pin-to-pin diameter, including the signal contact once.
    def probe(position, mohm):
        row = source[position]
        name = pair[position]
        station = list(profiles)
        score, line = grade_line(row, p, k, vals[name], F(mohm))
        if score["stop"]:
            return dict(extra_mohm=mohm, ok=False, stop=score["stop"])
        station[position] = line[0]
        room, _, _ = evaluate(z, ticks, station)
        return dict(
            extra_mohm=mohm,
            ok=room >= 0,
            room_ns_down=down(room),
            cross_ns_up=score["independent"]["wide_threshold_ns_up"],
            old_rise_ns=score["legacy"]["rise_ns"],
        )

    answer = {}
    for pos, signal in enumerate(NAMES):
        # 1 ohm is the finite search budget, not a manufacturing limit.
        low, high = extra, 1000
        need(probe(pos, low)["ok"], "port seed")
        if probe(pos, high)["ok"]:
            low = high
        else:
            while low + 1 < high:
                mid = (low + high) // 2
                if probe(pos, mid)["ok"]:
                    low = mid
                else:
                    high = mid
        answer[signal] = dict(
            covered=probe(pos, low),
            next_unproved=probe(pos, low + 1) if low < 1000 else None,
        )
    # Verify both returned boundary witnesses together instead of relying
    # on conducting only one extra wire test at a time.
    lines = []
    for key, row, name in zip(NAMES, source, pair, strict=True):
        d = answer[key]["covered"]["extra_mohm"]
        score, u = grade_line(row, p, k, vals[name], F(d))
        need(score["stop"] is None, "joint conductor")
        lines.append(u[0])
    room, _, _ = evaluate(z, ticks, lines)
    need(room >= 0, "joint conductor margin")
    return dict(
        per_line=answer,
        budget_mohm=1000,
        simultaneous_timing_slack_ns_down=down(room),
        scope="Whole-milliohm certificate using conservative path bounds. Next unproved is a model limit, not a physical failure.",
    )


def audit(package, expected_receipt, extra_mohm=0):
    need(type(extra_mohm) is int and 0 <= extra_mohm <= 1000, "wire search domain")
    need(
        isinstance(expected_receipt, str)
        and re.fullmatch(r"[0-9a-f]{64}", expected_receipt),
        "trusted receipt",
    )
    base = Path(package)
    p = j.release.audit(base, expected_receipt)
    packet = svc.load(base)
    src = packet["source"]
    c = src["timing"]["contract"]
    k = c["limits"]
    z = c["clock_tree"]["selected"]
    books = svc.feedback.catalogs(svc.LIB, None)
    meta = books[0]
    rail = j.anchor(src, p)
    need(
        z["pclk_hz"] == j.HZ
        and k["bus_hz"] == j.RATE
        and p["frozen"]["role"] is None
        and p["frozen"]["peer_mpn"] is None
        and not p["peer_installed"]
        and meta["id"] == p["controller"],
        "scope mismatch",
    )
    profile = j.audit(base, expected_receipt)
    svc.same(profile["edge_calculation_sha256"], svc.digest(p), "edge receipt")
    svc.same(profile["identity"], p["identity"], "joint receipt")
    result = synthesize(p, k, z, meta, extra_mohm)
    need(
        packet["identity"] == p["identity"] == svc.load(base)["identity"],
        "changed input",
    )
    return dict(
        schema="SplitPull/1",
        identity=p["identity"],
        original_conditions=p["frozen"],
        contract_sha256=p["contract_sha256"],
        public_sha256=p["public_sha256"],
        joint_sha256=svc.digest(profile),
        original_native=profile["native"],
        power=rail,
        m06=p["m06"],
        m07=p["m07"],
        status=profile["status"],
        hardware=p["hardware"],
        unverified=p["unverified"],
        installed=p["pull"],
        clock=p["clock"],
        pressures=p["scope"],
        source=meta["sources"],
        controller_infeasibility=continuum(p, k, extra_mohm),
        external_port=dict(
            receiving_host=p["host"],
            addressed_mcu=p["controller"],
            applied=False,
            peer_installed=p["peer_installed"],
            peer_mpn=None,
            contact=p["counterpart_pressure"],
            extra_per_signal_mohm=extra_mohm,
            reference_shift_v=0,
            open_drain_only=True,
            additional_pulls=False,
            per_pin_ua=k["per_pin_ua"],
            receiver_iol_ma=k["mc_iol_ma"],
            controller_iol_ma=k["peer_iol_ma"],
            max_vol_v=k["vol_v"],
            common_ground=True,
            independent_rails_v=p["rails_v"],
            ambient_c=p["ambient_c"],
            required_total_pf_per_wire=p["frozen"]["total_pf"],
            clock_hz=k["bus_hz"],
            low_min_ns=1300,
            high_min_ns=600,
            slope_ns=[32, 300],
            output_fall_ns=[32, 250],
            data_setup_min_ns=100,
            data_ack_max_ns=900,
            start_restart_stop_min_ns=600,
            free_min_ns=1300,
            stretch=False,
            bits_address=7,
            missing=[
                "External controller, rated pin voltages, ground shift and injection. No qualified port partner.",
                "Single-byte timely response, no stop-mode or reload, actual waveform at both pins including the contact, edge monotonicity, ACK and hold.",
                "Fixed pull and receiver rails during an edge. Loaded bias at all levels, repeated crossings, active fall and real transient leakage are not guaranteed.",
                "The whole 120 pF includes pads, copper, mating contact, off-board wire and receiver. No mutual capacitance or inductance modeled.",
            ],
        ),
        search=result,
        scope=[
            "Candidate-only ordered assignments. No acceptance credit, no fitted circuit change or claim for a different role.",
            "Catalogue and Vishay order-code ranges are distinct. Check orderability, power derating, actual resistor temperature and tolerances, assembly, re-extracted routes, supply and all contract gates.",
            "Original native and assembled results are retained. Added signal-path budgets are conditional, with no ground or rail drop credit.",
        ],
    )


def verify(package, receipt, extra_mohm, report):
    svc.same(audit(package, receipt, extra_mohm), report, "split pull report")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    parser.add_argument("--extra-mohm", type=int, default=0)
    io = parser.add_mutually_exclusive_group()
    io.add_argument("--out", type=Path)
    io.add_argument("--verify", type=Path)
    a = parser.parse_args()
    if a.verify:
        verify(a.package, a.expect_receipt, a.extra_mohm, svc.read(a.verify))
        print("replay verified")
    else:
        report = audit(a.package, a.expect_receipt, a.extra_mohm)
        txt = (
            json.dumps(
                report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2
            )
            + "\n"
        )
        if a.out:
            with a.out.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(txt)
        else:
            print(txt, end="")
