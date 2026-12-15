"""Independent passive RC network bounds for a board-level open-drain release.
Uses grounded capacitance only. No active timing or installed peer credit.
"""

from fractions import Fraction as F
from math import ceil, floor
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_service_056 as svc  # noqa:E402
import clock_replay_057 as replay  # noqa:E402
import m20_pair_055 as pairing  # noqa:E402
import m20_contact_055 as m20  # noqa:E402

need, read, sha = svc.need, svc.read, svc.sha


def q(x):
    need(type(x) in (int, float, str, F), "non-numeric")
    return F(str(x))


def outer(a, b, scale=10**6):
    need(a <= b, "inverted interval")
    return [floor(a * scale) / scale, ceil(b * scale) / scale]


def log_step(tau, asymptote, start, end, upper):
    # ln(A/B)=2 atanh((A-B)/(A+B)), with a geometric remainder.
    need(tau > 0 and start < end < asymptote, "unreachable crossing")
    x = (end - start) / (2 * asymptote - start - end)
    need(0 < x < F(9, 10), "log argument")
    val = x
    acc = F(0)
    for i in range(28):
        acc += val / (2 * i + 1)
        val *= x * x
    if upper:
        acc += val / (57 * (1 - x * x))
    return 2 * tau * acc


def bounds(rails, pulls, pf, wire, leak_ua, initial_max):
    # R and D in ohm, C in pF. tau [ns] = R C / 1000.
    v, w = map(q, rails)
    a, b = map(q, pulls)
    d, L, c, z = q(wire), q(leak_ua) / 10**6, q(pf) / 1000, q(initial_max)
    need(
        0 < v <= w
        and 0 < a <= b
        and c > 0
        and 0 <= z <= 3 * v / 10
        and d >= 0
        and L >= 0,
        "domain",
    )
    ta, tb = a * c, b * c
    lo, hi = 3 * v / 10, 7 * w / 10
    slow, fast = 3 * w / 10, 7 * v / 10
    # Non-monotone envelope. Constant uniform starts are applied to a
    # zero-leak reference circuit. Passive networks are order preserving.
    left = d * v / b
    right = d * (w - z) / a
    e = (b + d) * L

    def late(y):
        return log_step(tb, v - left, F(0), y + left + e, True)

    def early(y):
        return log_step(ta, w, z, y - right - e, False) if y > z + right + e else F(0)

    early_lo, late_lo = early(lo), late(slow)
    early_hi, late_hi = early(fast), late(hi)
    any_lo = max(F(0), early_hi - late_lo)
    any_hi = late_hi - early_lo
    # Monotone trajectory bound with arbitrary distributed load. For the
    # whole edge, any two node potentials differ by at most delta.
    delta = d * (w / a + L)
    need(lo > delta and hi + delta < v, "threshold domain")
    fast_rise = log_step(ta, w + a * L + delta, slow + delta, fast - delta, False)
    slow_rise = log_step(tb, v - b * L - delta, lo - delta, hi + delta, True)
    need(any_lo <= any_hi and fast_rise <= slow_rise, "ordered times")
    # Threshold domain for low-leak rated corner (Volt). The first node
    # cannot exceed VDDmin before the last high threshold settles if this
    # is positive in the monotone case. Nonnegative voltages are required.
    rail_headroom = v - hi - delta
    before_rail = early(min(v, w - (w - z) / 18)) - late_hi
    return dict(
        arbitrary=(any_lo, any_hi),
        monotone=(fast_rise, slow_rise),
        low=(early_lo, late_lo),
        high=(early_hi, late_hi),
        headroom=rail_headroom,
        before_rail=before_rail,
        delta=delta,
    )


def model_interval(pair):
    # Bracket the unrounded, exact values against the stronger 32 ns
    # pressure and the original 20 ns lower bound separately.
    a, b = pair
    return dict(
        rise_ns=outer(a, b),
        margin_300_ns=floor((300 - b) * 10**6) / 10**6,
        covers_20_to_300=20 <= a <= b <= 300,
        covers_32_to_300=32 <= a <= b <= 300,
    )


def allowance(rails, pulls, pf, wire, leak, method, initial, *, for_leak=False):
    # Return bracketing *additional* milliohms. Monotone predicate on D:
    # increasing D worsens both bounds, then exhausts the admissible domain.
    def ok(n):
        try:
            extra = F(n, 1000)
            bnd = bounds(
                rails,
                pulls,
                pf,
                wire if for_leak else wire + extra,
                leak + extra if for_leak else leak,
                initial,
            )
            a, b = bnd[method]
            return 32 <= a <= b <= 300 and (
                method != "arbitrary" or bnd["before_rail"] > 0
            )
        except ValueError:
            return False

    if not ok(0):
        return None
    left, right = 0, 1
    while right < 1_000_000 and ok(right):
        left, right = right, right * 2
    need(not ok(right), "search budget")
    while left + 1 < right:
        mid = (left + right) // 2
        if ok(mid):
            left = mid
        else:
            right = mid
    need(ok(left) and not ok(right), "inverse check")
    if for_leak:
        return dict(covered_extra_na=left, next_unproven_na=right)
    return dict(covered_extra_mohm=left, next_unproven_mohm=right)


def port(rails, pulls, pf, wire, leak, sink, vol):
    v, w = rails
    a, b = pulls
    # Static bound assumes guaranteed sinking at VOL, no displaced reference.
    # The low-spread path is an initial-condition obligation, not a measurement.
    required = (w - vol) / a + leak / 10**6
    settled = vol + wire * (w / a + leak / 10**6)
    need(required <= sink / 1000 and settled < 3 * v / 10, "sink or low")
    broad = bounds(rails, pulls, pf, wire, leak, 3 * v / 10)
    narrow = bounds(rails, pulls, pf, wire, leak, settled)
    return dict(
        aggregate_leak_ua=float(leak),
        sink_ma_at_vol=float(sink),
        sink_required_ma_up=ceil(required * 10**9) / 10**6,
        sink_margin_ma_down=floor((sink - required * 1000) * 10**6) / 10**6,
        settled_start_max_mv_up=ceil(settled * 10**9) / 10**6,
        arbitrary_pre_rail_margin_ns_down=floor(broad["before_rail"] * 10**6) / 10**6,
        monotone_spread_mv_up=ceil(broad["delta"] * 10**9) / 10**6,
        threshold_to_vdd_min_mv_down=floor(broad["headroom"] * 10**9) / 10**6,
        arbitrary_start=model_interval(broad["arbitrary"]),
        settled_start=model_interval(narrow["arbitrary"]),
        monotone=model_interval(broad["monotone"]),
        extra_leak_at_fixed_wire=allowance(
            rails, pulls, pf, wire, leak, "arbitrary", 3 * v / 10, for_leak=True
        ),
        spread_budget={
            method: allowance(rails, pulls, pf, wire, leak, method, 3 * v / 10)
            for method in ["arbitrary", "monotone"]
        },
    )


def pin_groups(books):
    meta, body, mux, _ = books
    pinmap = {v["name"]: v["number"] for v in body["pins"]}
    groups = []
    for g in mux["groups"]["i2c"]:
        pads = [pinmap[name] for name in g["pins"]]
        typ = [
            svc.one(t for t, ids in meta["io_type"].items() if pad in ids)
            for pad in pads
        ]
        need(
            all(t in ("FT", "FTf") for t in typ)
            and all(
                pad not in ids
                for ids in (
                    meta["io_domain"]["VDDIO2"],
                    meta["io_domain"]["power_switch"],
                )
                for pad in pads
            ),
            "open-drain voltage domain",
        )
        groups.append(dict(mux=g, pads=pads, io=typ, domain="VDD"))
    return groups


def envelope(src, binding, row, books):
    t = src["timing"]
    c = t["contract"]
    k = c["limits"]
    rules = binding["stimulus"]
    meta = books[0]
    rails = tuple(map(q, k["rail_v"]))
    conditions = t["conditions"]
    ambient = src["source"]["ambient_c"]
    operating = (q(ambient[0]), q(ambient[1]) + q(src["source"]["max_rise_c"]))
    need(
        operating == tuple(map(q, conditions["ambient_c"]))
        and meta["operating_c"][0]
        <= operating[0]
        <= operating[1]
        <= meta["operating_c"][1]
        and q("2.7") <= rails[0] <= rails[1] <= q("3.6"),
        "temperature or rail",
    )
    groups = pin_groups(books)
    host = svc.one(v for v in groups if v["mux"] == binding["af"])
    need(
        [int(v["host"].split(".")[1]) for v in binding["lines"]] == host["pads"]
        and k["mc_iol_ma"] == 8
        and k["peer_iol_ma"] == 3
        and k["per_pin_ua"] == 10
        and k["vol_v"] == 0.4
        and c["electrical"]["pins"] == 2,
        "rated point",
    )
    need(
        rules["rise_limit_ns"] == 300
        and rules["total_pf"] == c["electrical"]["total_pf"],
        "capacitance",
    )
    fit = pairing.study(src)
    header = fit["passive_bus"]["ref"]
    plug = fit["fit"][header]
    contact = m20.limits(plug["plug"])
    ground = svc.one(
        p for p in src["header_design"]["mating"][header] if p["net"] == "GND"
    )
    need(
        fit["board"] == src["key"]
        and plug["mate"] == contact["mate_candidate"]
        and fit["passive_bus"]["bus_pf"] == rules["total_pf"]
        and src["schematic"]["bom"][header] == plug["plug"]
        and all(
            v["header"].split(".")[0] == header and v["header_mpn"] == plug["plug"]
            for v in binding["lines"]
        ),
        "bus contact",
    )
    # Rebuild the complete pull envelope in rational arithmetic.
    pull = binding["pull"]
    err = q(pull["tolerance_pct"]) / 100
    drift = max(abs(v - 20) for v in operating) * q(pull["tcr_ppm_k"]) / 10**6
    pulls = tuple(q(pull["ohm"]) * (1 + d * err) * (1 + d * drift) for d in (-1, 1))
    for expected, received in zip(pulls, row["r_ohm"], strict=True):
        svc.near(float(expected), received)
    outputs = []
    for line in binding["lines"]:
        # Upward to a micro-ohm handles serialization only. The routing
        # model does not specify manufacturing cross-section variation.
        wire = q(ceil(q(line["wire_ohm"]) * 10**6)) / 10**6
        d = wire + q(contact["conditioned_mohm_max"]) / 1000
        need(wire > 0 and d > wire, "path")
        args = (rails, pulls, q(rules["total_pf"]), d)
        reference = port(
            *args, q(k["per_pin_ua"]) * 2, q(k["peer_iol_ma"]), q(k["vol_v"])
        )
        named = port(*args, q("0.2"), q(8), q(k["vol_v"]))
        outputs.append(
            dict(
                line=line,
                board_path_ohm_up=float(wire),
                budget_with_signal_contact_ohm=float(d),
                anonymous=reference,
                named_profile=named,
            )
        )
    return dict(
        host=host,
        peer_options=groups,
        peer_mpn=meta["id"],
        peer_choice=None,
        peer_installed=False,
        mode="open drain, no internal pulls or extra pullups, no Fm+, no adjacent injection",
        counterpart={
            "mate": plug["mate"],
            "header": header,
            "ground": header + "." + str(ground["pin"]),
            "spec": contact["spec"],
            "sha256": contact["spec_sha256"],
            "conditioned_signal_contact_mohm": contact["conditioned_mohm_max"],
        },
        st=meta["sources"]["f0"],
        st_scope="DS9826 T53 FT/FTf digital input +/-0.1 uA for VSS <= VIN <= VDDIOx, no adjacent injection. T54 8 mA at VOL <= 0.4 V. Static points only.",
        rails_v=k["rail_v"],
        pull_ohm=[float(v) for v in pulls],
        local_pressure_c=conditions["ambient_c"],
        clock_conditions=rules,
        lines=outputs,
        search=select_pull(binding, rails, pulls, rules["total_pf"], outputs, k),
    )


def select_pull(binding, rails, pulls, pf, outputs, limits):
    # Preferred values over the original 0805 family. Restrict this
    # branch to 1.00 ... present kOhm without changing the footprint.
    e24 = "100 110 120 130 150 160 180 200 220 240 270 300 330 360 390 430 470 510 560 620 680 750 820 910"
    e96 = (
        "100 102 105 107 110 113 115 118 121 124 127 130 133 137 140 143 "
        "147 150 154 158 162 165 169 174 178 182 187 191 196 200 205 210 "
        "215 221 226 232 237 243 249 255 261 267 274 280 287 294 301 309 "
        "316 324 332 340 348 357 365 374 383 392 402 412 422 432 442 453 "
        "464 475 487 499 511 523 536 549 562 576 590 604 619 634 649 665 "
        "681 698 715 732 750 768 787 806 825 845 866 887 909 931 953 976"
    )
    series = sorted({10 * int(n) for n in (e24 + " " + e96).split()})
    v, w = rails
    old = binding["pull"]
    initial = 3 * v / 10
    leak = q(limits["per_pin_ua"]) * 2
    sink = q(limits["peer_iol_ma"])
    vol = q(limits["vol_v"])
    candidate = []

    def score(value):
        resistance = [r * value / old["ohm"] for r in pulls]
        a = resistance[0]
        required = (w - vol) / a + leak / 10**6
        mpn = f"CRCW0805{value // 1000}K{value % 1000 // 10:02d}FKEA"
        paths = []
        for row in outputs:
            d = q(row["budget_with_signal_contact_ohm"])
            result = bounds(rails, resistance, pf, d, leak, initial)
            times = model_interval(result["arbitrary"])
            paths.append(
                dict(
                    net=row["line"]["net"],
                    **times,
                    voltage_domain=result["before_rail"] > 0
                    and vol + d * (w / a + leak / 10**6) < initial,
                )
            )
        within = required <= sink / 1000 and all(
            x["voltage_domain"] and x["covers_32_to_300"] for x in paths
        )
        return dict(
            mpn=mpn,
            ohm=value,
            conditional_rc_and_dc=within,
            worst_sink_ma_up=ceil(required * 10**9) / 10**6,
            paths=paths,
        )

    for value in sorted(set(k for k in series if k <= old["ohm"]) | {old["ohm"]}):
        candidate.append(score(value))
    best = next((x for x in reversed(candidate) if x["conditional_rc_and_dc"]), None)
    result = dict(
        candidates=candidate,
        selected_branch=None,
        source=svc.VENDOR,
        sha256=svc.VENDOR_SHA,
        locator="Vishay 20035, 14-Apr-2026 pp.2,3. Series E24/E96 0805 F K EA. Order code derived, availability not checked.",
        rule="Largest nominal resistance in [1 kOhm, fitted] meeting both lines under the anonymous load. No timing or PCB credit.",
    )
    if best:
        need(best == score(best["ohm"]), "recompute selected")
        change = best["ohm"] != old["ohm"]
        delta = 2 * w * (F(old["ohm"], best["ohm"]) - 1) / pulls[0]
        rlo = pulls[0] * best["ohm"] / old["ohm"]
        d_max = max(q(row["budget_with_signal_contact_ohm"]) for row in outputs)
        replacement = [r * best["ohm"] / old["ohm"] for r in pulls]
        result["selected_branch"] = dict(
            extra_wire_at_fixed_leak=allowance(
                rails, replacement, pf, d_max, leak, "arbitrary", initial
            ),
            extra_leak_at_fixed_wire=allowance(
                rails, replacement, pf, d_max, leak, "arbitrary", initial, for_leak=True
            ),
            value=best,
            changes=[
                dict(
                    terminal=row["line"]["ref"],
                    net=row["line"]["net"],
                    old=old["mpn"],
                    new=best["mpn"],
                    between=[row["line"]["pull_to"], row["line"]["net"]],
                )
                for row in outputs
            ]
            if change
            else [],
            maximum_two_pull_demand_increase_ma_up=ceil(delta * 10**9) / 10**6,
            maximum_each_power_mw_up=ceil(w * w / rlo * 10**9) / 10**6,
            status="UNAPPLIED" if change else "UNCHANGED",
            recheck=[
                "supplier ordering, aging and derating",
                "BOM, schematic and manufacturing",
                "power, local grounds and thermal",
                "clock, waveform, timing and full contract",
            ],
        )
    return result


def counterexamples():
    from math import exp, sqrt

    rejected = []

    def reject(tag, *args):
        try:
            bounds(*args)
        except ValueError:
            rejected.append(tag)
        else:
            raise AssertionError(tag)

    rails = [q("3.201"), q("3.399")]
    pulls = [q("1772.199"), q("1827.999")]
    base = [rails, pulls, 120, q(".15"), 20, q(".41")]
    for idx, replacement, key in [
        (0, rails[::-1], "reversed_voltage"),
        (1, pulls[::-1], "reversed_pull"),
        (1, [0, 1800], "zero_pull"),
        (2, 0, "empty_load"),
        (3, -1, "negative_path"),
        (4, -1, "negative_leak"),
        (5, 1, "not_low"),
        (4, 1000, "cannot_charge"),
    ]:
        args = base.copy()
        args[idx] = replacement
        reject(key, *args)
    need(
        bounds(rails, pulls, 120, q(".15"), 20, 3 * rails[0] / 10)["arbitrary"][1]
        > 300,
        "arbitrary initial condition is not guaranteed by broad assumptions",
    )
    need(
        bounds(rails, pulls, 120, q(".15"), q(".2"), 3 * rails[0] / 10)["arbitrary"][1]
        < 300,
        "specified low-leak pins",
    )
    need(
        bounds(rails, pulls, 180, q(".15"), 20, q(".41"))["monotone"][1] > 300,
        "extra capacitance",
    )
    # Exact linear two-pole step response as an independent numerical check,
    # including endpoints where a capacitor vanishes. No leakage, zero start.
    samples = []
    for d in (0, 0.15, 2, 20):
        for fraction in (0, 0.001, 0.03, 0.25, 0.5, 0.95, 1):
            v, R = 3.3, 1800
            c1, c2 = 0.120 * fraction, 0.120 * (1 - fraction)
            a = R * (c1 + c2) + d * c2
            b = R * d * c1 * c2
            hi = (a + sqrt(a * a - 4 * b)) / 2
            lo = b / hi

            def step(t):
                return 1 - (hi * exp(-t / hi) - (lo * exp(-t / lo) if lo else 0)) / (
                    hi - lo
                )

            def crossing(thr):
                left, right = 0.0, 2000.0
                for _ in range(60):
                    x = (left + right) / 2
                    if step(x) < thr:
                        left = x
                    else:
                        right = x
                return (left + right) / 2

            rise = crossing(0.7) - crossing(0.3)
            cert = bounds([v, v], [R, R], 120, d, 0, 0)
            for k in ("monotone", "arbitrary"):
                left, right = cert[k]
                need(
                    float(left) - 1e-9 <= rise <= float(right) + 1e-9,
                    "two-pole contrast",
                )
            samples.append(rise)
    return dict(
        negative_domains=rejected,
        extra_load_exceeds=True,
        broad_arbitrary_not_certified=True,
        two_pole_cases=len(samples),
        two_pole_range_ns=[round(min(samples), 6), round(max(samples), 6)],
    )


def audit(package, expected_receipt=None, st=None, vendor=None):
    if vendor:
        need(sha(Path(vendor)) == svc.VENDOR_SHA, "pull series supplier")
    base = Path(package)
    ident = replay.current_inputs(base, expected_receipt)
    packet = svc.load(base)
    books = svc.feedback.catalogs(svc.LIB, Path(st) if st else None)
    b, row, _ = svc.inspect(packet, books)
    src = packet["source"]
    report = envelope(src, b, row, books)
    need(
        packet["identity"]
        == ident["identity"]
        == replay.current_inputs(base, expected_receipt)["identity"],
        "source changed during verification",
    )
    return dict(
        schema="PassiveRelease/1",
        identity=packet["identity"],
        receipt_pinned=ident["receipt_pinned"],
        st_raw_checked=bool(st),
        vendor_raw_checked=bool(vendor),
        status="MODEL_ONLY",
        physical_confirmation=False,
        m06=ident["oscillator"],
        m07=ident["service"],
        outstanding=src["signal_check"]["unverified"],
        board=report,
        controls=counterexamples(),
        scope=[
            "Constant pull rail for each edge, common reference, connected positive resistive graph and fixed total shunt C. No inductance or coupling.",
            "All nodes in [0, 0.3*Vmin] initially. Settled branch additionally requires a proved smaller initial upper bound. Monotone branch requires all nodes nondecreasing.",
            "Current envelope per node covers all external leakage and dynamics while released. Static ratings alone do not certify this.",
            "One signal contact allowance, zero return shift. Extra resistance and extra leakage are independent obligations.",
            "No credit for actual peer, pad capacitance guarantee, manufacturing tolerance, chatter, active SCL period or measured performance.",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt")
    parser.add_argument("--st", type=Path)
    parser.add_argument("--vendor", type=Path)
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--out", type=Path)
    files.add_argument("--verify", type=Path)
    a = parser.parse_args()
    data = audit(a.package, a.expect_receipt, a.st, a.vendor)
    if a.verify:
        svc.same(data, read(a.verify), "passive release report")
    elif a.out:
        need(
            not a.out.resolve().is_relative_to(a.package.resolve()), "protected package"
        )
        with a.out.open("x", encoding="utf8") as f:
            json.dump(data, f, allow_nan=False, sort_keys=True)
    else:
        print(json.dumps(data, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
