"""External passive quartz options. Numerical screens cannot update installed proof."""

import argparse
from fractions import Fraction as Q
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path.cwd() / "experiments"))
from clock_feedback_053 import need, read, sha, one  # noqa: E402
from clock_replay_057 import current_inputs, canonical, same, checksum  # noqa: E402
from clock_fitted_055 import audit  # noqa: E402

REF_FILE = HERE / "clock_bypass_refs_058.json"
REF_HASH = "1b90e406526ea82b6a3cafe26eb5c2be63bb3c610fe5fc2f0b2a368426454efe"
TI = "CDCS502PWR"
DIV = "542MILFT"
ECS = "ECS-80-10-30B-CWN-TR"
REN = "5P35021B-000NDGI8"
RAL = "H130SA-8.000-8-50150-EXT2-TR"
# Absolute units. The first-year sum is a stress at rated CL, not a mounted bound.
QUARTZ = {
    ECS: dict(
        active_pins=[1, 3],
        shield_pins=[2, 4],
        kind="fundamental_quartz",
        hz=8000000,
        cl_pf=10,
        c0_max_pf=5,
        esr_max_ohm=100,
        drive_rating_uw=100,
        initial_ppm=10,
        stability_ppm=15,
        aging_ppm=5,
        ambient_c=[-40, 85],
    ),
    RAL: dict(
        active_pins=[1, 2],
        shield_pins=[],
        kind="fundamental_quartz",
        hz=8000000,
        cl_pf=8,
        c0_max_pf=5,
        esr_max_ohm=100,
        drive_rating_uw=500,
        initial_ppm=50,
        stability_ppm=150,
        aging_ppm=2,
        ambient_c=[-40, 150],
    ),
}


def num(v):
    need(type(v) in (float, int, Q), "numeric bound")
    return Q(str(v))


def bounds(v):
    lo, hi = map(num, v)
    need(lo <= hi, "inverted range")
    return lo, hi


def contains(domain, scope):
    a, b = bounds(domain)
    c, d = bounds(scope)
    return a <= c <= d <= b


def plain(v):
    if isinstance(v, Q):
        return float(v)
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    return v


def baseline(src, current):
    proof = audit(src, required=True)
    t = src["timing"]
    b = proof["binding"]
    c = t["contract"]
    need(
        src["mux"]["mpn"]
        == current["controller"]
        == b["controller"]
        == "STM32F072C8T6",
        "unsupported receiver",
    )
    need(
        b["fitted"] is True
        and b["routes_sha256"] == current["identity"]["routes_sha256"],
        "installed routes",
    )
    same(proof["m06"], current["oscillator"], "M06 replay")
    same(proof["m07"], current["service"], "M07 replay")
    need(
        b["hse_hz"] == c["limits"]["hse_hz"] == 8000000 and b["bus_hz"] == 400000,
        "scope",
    )
    need(t["conditions"]["bus_pf"] == 120, "load")
    limits = c["limits"]
    need(
        limits["pll_in_mhz"] == [1, 24]
        and limits["pll_out_mhz"] == [16, 48]
        and limits["pll_duty_pct"] == [40, 60],
        "DS9826 table 45",
    )
    rail = b["rail_v"]
    r = src["regulation"]
    nominal, tol = num(r["rail_v"]), num(r["output_tolerance"])
    need(
        bounds(rail)
        == (nominal * (1 - tol), nominal * (1 + tol))
        == bounds(limits["rail_v"])
        == bounds([3.201, 3.399]),
        "rail target",
    )
    ambient = t["conditions"]["ambient_c"]
    lo, hi = bounds(src["source"]["ambient_c"])
    need(
        bounds(ambient) == (lo, hi + num(src["source"]["max_rise_c"])), "thermal scope"
    )
    tr = c["clock_tree"]["selected"]
    profile = t["conditions"]["i2c"]["profile"]
    need(
        tr["use_pll"] is True
        and tr["pre"] == profile["pre"] == 1
        and tr["multiplier"] == profile["pll_x"]
        and tr["ahb"] == profile["hpre"] == tr["apb1"] == profile["ppre1"] == 1
        and tr["hclk_hz"] == tr["pclk_hz"] == b["hse_hz"] * tr["multiplier"],
        "tree",
    )
    parts = src["board"]["parts"]
    by_id = {p["id"]: p for p in parts}
    need(len(by_id) == len(parts), "duplicate reference")
    mcu = by_id[src["mux"]["controller"]]
    need(mcu["mpn"] == b["controller"], "controller")
    pins = mcu["bind"]
    gnd = src["board"]["ground"]
    rail_name = pins["24"]
    need(
        len({pins[i] for i in ("24", "36", "48")}) == 1
        and all(pins[i] == gnd for i in ("23", "35", "47")),
        "receiver supplies",
    )
    xin, xout = pins["5"], pins["6"]
    need(len({xin, xout, gnd, rail_name}) == 4, "receiver binding")
    y = one(p for p in parts if p["mpn"] == b["crystal"])
    need(
        len(y["bind"]) == 2 and set(y["bind"].values()) == {xin, xout},
        "installed passive",
    )
    refs = t["conditions"]["refs"]
    need(
        len(set(refs)) == len(refs) == 2
        and all(by_id[i]["mpn"] == t["current"]["mpn"] for i in refs),
        "fitted loads",
    )
    for net in (xin, xout):
        cap = one(
            i for i in refs if sorted(by_id[i]["bind"].values()) == sorted([gnd, net])
        )
        hits = sorted(p["id"] for p in parts for v in p["bind"].values() if v == net)
        need(hits == sorted([mcu["id"], y["id"], cap]), "unexpected HSE tap")
    return dict(
        mcu=mcu["id"],
        osc_in=mcu["id"] + ".5",
        osc_out=mcu["id"] + ".6",
        rail=rail_name,
        ground=gnd,
        original_crystal=[y["id"], y["mpn"]],
        remove=[y["id"], *refs],
        rail_target_v=rail,
        ambient_c=ambient,
        hz=b["hse_hz"],
        pll_x=tr["multiplier"],
        gain_strictly_above=t["startup_at_rated_load"]["threshold"],
        locked=src["board"]["locked"],
    )


def pulse_budget(hz, duty, shortfall_ns=0, crossing_error_ns=0, rise_ns=20, fall_ns=20):
    """Conditional lower bound for monotone HSE edges with matched rail references.
    A receiver edge may move independently within +/-E. For any r in [0,1],
    the signed duty constraint w - r*T moves by e_f - (1-r)e_r - r e_next,
    whose worst magnitude is 2E. tW loses up to both entire specified edges.
    """
    fmin, fmax = bounds(hz)
    dl, dh = bounds(duty)
    err, short, rise, fall = map(
        num, (crossing_error_ns, shortfall_ns, rise_ns, fall_ns)
    )
    need(
        fmin > 0 and 0 < dl <= dh < 1 and min(err, short, rise, fall) >= 0,
        "edge domain",
    )
    t = 10**9 / fmax - short
    need(t > 2 * err, "period collapse")
    pulse = min(dl, 1 - dh) * t - rise - fall - 2 * err
    duty_margin = min(dl - Q(2, 5), Q(3, 5) - dh) * t - 2 * err
    return dict(
        min_period_before_crossing_ns=t,
        pulse_floor_ns=pulse,
        pulse_margin_ns=pulse - 15,
        duty_inequality_margin_ns=duty_margin,
        edge_limit_margin_ns=20 - max(rise, fall),
        crossing_limit_signed_ns=min(
            min(dl, 1 - dh) * t - rise - fall - 15, duty_margin + 2 * err
        )
        / 2,
        additional_period_loss_by_pulse_ns=t
        - (15 + rise + fall + 2 * err) / min(dl, 1 - dh),
        conditions_hold=min(pulse - 15, duty_margin, 20 - rise, 20 - fall) >= 0,
    )


def levels(rail, out_hi, out_lo, receiver, series_ohm=0, current_ua=0):
    """Outward corners, common nominal ground. Drop is a declared stress only."""
    lo, hi = bounds(rail)
    need(
        receiver in ("ST", "ICLK") and lo > 0 and min(series_ohm, current_ua) >= 0, "DC"
    )
    vh, vl = (
        (hi * Q(7, 10), lo * Q(3, 10)) if receiver == "ST" else (hi / 2 + 1, lo / 2 - 1)
    )
    drop = num(series_ohm) * num(current_ua) / 10**6
    return dict(
        receiver=receiver,
        high_margin_mv=1000 * (num(out_hi) - vh - drop),
        low_margin_mv=1000 * (vl - num(out_lo) - drop),
        resistor_drop_mv=1000 * drop,
    )


def divider_dc(rail):
    a = levels(rail, 2.9, 0.1, "ICLK")
    b = levels(rail, 2.4, 0.4, "ST")
    return dict(
        driver_to_iclk_at_ti_100ua=a,
        divider_to_st_at_ics_25ma=b,
        st_high_path_with_33ohm_total_current_limit_ua=b["high_margin_mv"] * 1000 / 33,
        static_scope="Common ground. Limit assumes rated logic levels extend to lighter load. 33 ohm at 50 ohm line >1 inch. Not fitted leakage, clamp, transient or output load proof.",
    )


def pins(scope, driver, mul, div):
    need(
        (driver, mul, div) in ((TI, 1, 1), (TI, 4, 1), (TI, 4, 4), (REN, 1, 1)), "mode"
    )
    v, g, osc = scope["rail"], scope["ground"], scope["osc_in"]
    if driver == REN:
        return dict(
            xtal_pins=[5, 4],
            possible_se1_pin=11,
            mode="Blank. No routing or programming assumed.",
            receiver=osc,
        )
    d = dict(
        xtal_pins=[1, 8],
        static={"2": g, "3": g, "4": g, "5": v if mul == 4 else g, "7": v},
        signal_chain=["driver.6"],
        receiver=osc,
        release_if_bypass=scope["osc_out"],
    )
    if div == 4:
        d["divider"] = dict(
            mpn=DIV,
            static={"2": v, "3": g, "4": v, "5": v, "6": v},
            bypass_nf=10,
            vdd_bypass_vias=0,
            unused_output=8,
            termination="Check 33 ohm at output if 50 ohm and >25.4 mm.",
        )
        d["signal_chain"].extend(["divider.1", "divider.7"])
    d["signal_chain"].append(osc)
    return d


def catalogue(scope, q, driver, mul, div):
    """Exclusions bind this option only. No candidate is substituted for the board."""
    need(driver in (REN, TI), "source")
    ti = driver == TI
    wiring = pins(scope, driver, mul, div)
    wiring["quartz_to_driver"] = dict(
        zip(map(str, q["active_pins"]), wiring["xtal_pins"], strict=True)
    )
    wiring["grounded_shields"] = q["shield_pins"]
    rail = scope["rail_target_v"]
    temp = scope["ambient_c"]
    esr_limit = 180 if ti else 100
    nominal_cl = (10, 10) if ti else (6, 10)
    c0_limit = 5 if ti else 7
    hz_domain = (8000000, (27 if mul == 4 else 32) * 1000000 if ti else 40000000)
    ppm = sum(q[k] for k in ("initial_ppm", "stability_ppm", "aging_ppm"))
    need(
        0 <= ppm < 1000000
        and all(
            type(x) is int and x > 0
            for x in (
                q["hz"],
                q["esr_max_ohm"],
                q["c0_max_pf"],
                q["cl_pf"],
                q["drive_rating_uw"],
            )
        ),
        "quartz",
    )
    f = [Q(q["hz"] * (10**6 + i * ppm), 10**6) for i in (-1, 1)]
    f_hse = [v * mul / div for v in f]
    f_pll = [v * scope["pll_x"] for v in f_hse]
    limits = {
        "external_passive_quartz": q["kind"] == "fundamental_quartz",
        "quartz_frequency": q["hz"] == scope["hz"],
        "driver_frequency": contains(hz_domain, [q["hz"]] * 2),
        "crystal_temperature": contains(q["ambient_c"], temp),
        "driver_temperature": contains([-40, 85], temp),
        "driver_supply": contains([3.0, 3.6] if ti else [3.135, 3.465], rail),
        "rated_cl_selection": contains(nominal_cl, [q["cl_pf"]] * 2),
        "shunt": q["c0_max_pf"] <= c0_limit,
        "rated_esr": q["esr_max_ohm"] <= esr_limit,
        "same_nominal_tree": q["hz"] * mul == scope["hz"] * div,
        "receiver_max_hz": f_hse[1] <= 32000000,
        "pll_in": contains([10**6, 24000000], f_hse),
        "pll_out": contains([16000000, 48000000], f_pll),
    }
    if ti:
        limits["ti_min_rating"] = q["drive_rating_uw"] >= 50
    elif q["cl_pf"] == 8:
        limits["conditional_drive_at_8pf"] = q["drive_rating_uw"] >= 100
    if div == 4:
        limits.update(
            divider_supply=contains([3.135, 3.465], rail),
            divider_ambient=contains([-40, 85], temp),
            divider_input=f[1] * mul <= 156000000,
        )
    return dict(
        criteria=limits,
        exclusions=sorted(k for k, ok in limits.items() if not ok),
        stress_ppm=ppm,
        quartz_stress_hz=f,
        hse_stress_hz=f_hse,
        pll_stress_hz=f_pll,
        low_stress_vs_nominal_driver_min_hz=f[0] - hz_domain[0],
        input_margin_ohm=esr_limit - q["esr_max_ohm"],
        drive_headroom_if_exact_8pf_uw=None
        if ti or q["cl_pf"] != 8
        else q["drive_rating_uw"] - 100,
        wiring=wiring,
    )


def service_stress(package, identity, options):
    """Unchanged pullups, counters and equivalent copper. Never a reroute or grant."""
    import clock_service_056 as srv

    packet = srv.load(package)
    same(packet["identity"], identity, "same service package")
    assigned, row, edges = srv.inspect(packet, srv.feedback.catalogs(srv.LIB, None))
    stim = assigned["stimulus"]
    target = stim["bus_hz"]
    t = packet["source"]["timing"]
    wire = edges["wire_ohm"]
    period_ns = 10**9 / target
    required = {}
    for mode, edge in (
        ("an4235", row["edge_ns"][0]),
        ("settled", row["conditional_onset_ns"]),
    ):
        need(0 < edge < period_ns, "unsupported timing range")
        required[mode] = 1e6 * (
            row["min_ticks"] * 1e9 / (row["kernel_hz"] * (period_ns - edge)) - 1
        )
    fitted = row["an4235_hz"][1]
    result = {}
    for name in sorted({x["quartz"] for x in options if not x["exclusions"]}):
        ppm = one(set(o["stress_ppm"] for o in options if o["quartz"] == name))
        m = srv.model(t, stim, wire, assigned["pull"]["ohm"], ppm)
        result[name] = dict(
            pressure_ppm=ppm,
            settled_upper_hz=m["settled_upper_hz"],
            an4235_upper_hz=m["an4235_hz"][1],
            upper_change_hz=m["an4235_hz"][1] - fitted,
            shortfall_hz=m["finite_edge_shortfall_hz"],
        )
    return dict(
        scope="Only rated ppm changes. Existing active controller and pin model, no installed alternative, clock multiplication jitter or new load included.",
        method_sha256=sha(Path(srv.__file__)),
        fixture=stim,
        wire_ohm=wire,
        pull_ohm=assigned["pull"]["ohm"],
        min_ticks=row["min_ticks"],
        kernel_hz=row["kernel_hz"],
        fastest_rise_ns=row["edge_ns"][0],
        settled_onset_ns=row["conditional_onset_ns"],
        theoretical_clock_increase_needed_ppm=required,
        fitted_upper_hz=fitted,
        alternate=result,
    )


def evaluate(scope, quartz, driver, mul, div):
    q = QUARTZ[quartz]
    row = catalogue(scope, q, driver, mul, div)
    ti = driver == TI
    rail = scope["rail_target_v"]
    if div == 4:
        dc = divider_dc(rail)
    elif ti:
        dc = [
            dict(test_ma=ma, **levels(rail, vh, vl, "ST"))
            for ma, vh, vl in ((0.1, 2.9, 0.1), (8, 2.4, 0.5), (12, 2.2, 0.8))
        ]
    else:
        dc = dict(se1_at_15ma=levels(rail, 2.4, 0.4, "ST"))
    # TI 45-55% only applies with an active PLL. 5P35021 is a blank device.
    duty = ([0.45, 0.55] if mul == 4 else None) if ti else [0.4, 0.6]
    missing = [
        "fitted_load_pf",
        "mounted_hz",
        "startup_gain",
        "receiver_10_90_edges",
        "receiver_rails_and_clamps",
        "period_jitter",
        "receiver_threshold_displacement",
        "load_and_leakage",
        "power_and_transients",
        "start_sequence",
        "fresh_layout_and_netlist",
    ]
    if ti:
        missing.extend(["drive_uw", "ti_8mhz_endpoint_with_negative_tolerance"])
    else:
        missing.extend(
            [
                "factory_refout_orderable_profile",
                "exact_8pf_loading" if q["cl_pf"] == 8 else "drive_uw_at_selected_cl",
                "8mhz_driver_limit_interpretation",
            ]
        )
    if duty is None:
        missing.append("duty_under_bypass")
    if div == 4:
        missing.extend(["clock_input_leakage_and_layout", "divider_startup"])
    if scope["locked"]:
        missing.append("frozen_region_intersection")
    return dict(
        quartz=quartz,
        driver=driver,
        multiplier=mul,
        divisor=div,
        eligibility="excluded_for_this_tree" if row["exclusions"] else "needs_evidence",
        unresolved=missing,
        dc=dc,
        conditional_duty=duty,
        conditional_budget=None
        if duty is None
        else pulse_budget(row["hse_stress_hz"], duty),
        **row,
    )


def references(path):
    refs = read(path)
    need(checksum(refs) == REF_HASH, "source list digest")
    return refs


def generate(package, receipt):
    need(type(receipt) is str and len(receipt) == 64, "receipt digest required")
    anchor = current_inputs(package, receipt)
    identity = anchor["identity"]
    src = read(package / "source.json")
    need(sha(package / "source.json") == identity["source_sha256"], "source changed")
    ctx = baseline(src, anchor)
    refs = references(REF_FILE)
    options = [
        evaluate(ctx, q, d, m, k)
        for q in sorted(QUARTZ)
        for d, m, k in ((TI, 1, 1), (TI, 4, 1), (TI, 4, 4), (REN, 1, 1))
    ]
    return plain(
        dict(
            schema="PassiveQuartzBypassScreen/1",
            scope="Same requested passive quartz frequency and unchanged MCU nominal PLL. No proposed part installed, no contract credit.",
            method_sha256=sha(Path(__file__)),
            references=refs,
            identity=identity,
            registry=QUARTZ,
            baseline=dict(
                context=ctx,
                oscillator=anchor["oscillator"],
                service=anchor["service"],
                hardware=anchor["hardware"],
            ),
            assumptions=[
                "Common ground, independently swept supply targets, no dynamic proof.",
                "First year sum of rated ppm at nominal CL. Clock ratios ideal and no jitter in pulse screen.",
                "10-90% monotone edges assumed at ST limits. Pulse budgets apply only to aligned thresholds.",
                "Transfer through fixed clock ratios. No pin-mode or oscillator configuration asserted.",
            ],
            unchanged_bus_stress=service_stress(package, identity, options),
            candidates=options,
        )
    )


def verify(package, receipt, stored):
    report = generate(package, receipt)
    same(report, stored, "bypass replay")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("package", type=Path)
    cli.add_argument(
        "--receipt",
        required=True,
        help="SHA256 from a trusted independent public package receipt",
    )
    cli.add_argument("--verify", type=Path)
    cli.add_argument("--out", type=Path, help="Optional new file, refusing overwrite")
    args = cli.parse_args()
    doc = (
        verify(args.package, args.receipt, read(args.verify))
        if args.verify
        else generate(args.package, args.receipt)
    )
    if args.out:
        with args.out.open("xb") as handle:
            handle.write(canonical(doc) + b"\n")
    else:
        sys.stdout.buffer.write(canonical(doc) + b"\n")


if __name__ == "__main__":
    main()
