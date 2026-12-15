"""Audit the timing envelope of a clock_contract_052 result without invoking Rust."""

import argparse
from copy import deepcopy
from fractions import Fraction
from itertools import product
import math
from pathlib import Path

from clock_contract_052 import bias, branch, divisors, rc, revised_copper
from clock_parts_052 import XTAL, evidence, numeric, pulls, verify
from delivery_042 import AuditError, digest, match, read, require, save


def ratio_witness():
    """A rational superset of CDCE913 nominal ratios, not a programmed configuration."""
    feasible = []
    exact = 0
    for m, out in product(range(1, 512), range(1, 128)):
        # For a fixed pair, only the greatest numerator can be nearest the upper limit.
        # Even relaxing Q, P, R and VCO end-point tolerances cannot solve the conflict.
        nmax = min(4095, 230 * m // 8)
        n = min(nmax, 1_000_000 * m * out // 1_000_055)
        if 10 * m <= out * m <= nmax:
            exact += 1
        if 10 * m <= n:
            feasible.append((Fraction(n, m * out), n, m, out))
    ratio, n, m, p = max(feasible)
    require(
        ratio < 1 and ratio * 1_000_055 <= 1_000_000 and exact > 0,
        "RATIO",
        "fractional upper bound",
    )
    return dict(
        exact_nominal_before_corner=exact,
        exact_nominal_and_upper=0,
        best_reduced_ratio_as_bound=str(ratio),
        witness_n_m_pdiv=[n, m, p],
        lower_nominal_hz=float(400000 * ratio),
        lower_nominal_allowed=False,
        production_setting=False,
        scope="Relaxed superset. 8 MHz in, target 8 MHz out. N/M, 1..127 post-divider, nominal 80..230 MHz VCO. Positive clock error is not removed by a fixed ratio.",
        source="https://www.ti.com/lit/ds/symlink/cdce913.pdf#page=18",
    )


def oscillator(z, a):
    crystal = z["design"]["schematic"]["bom"]["Y1"]
    match(crystal, XTAL, "CLOCK", "installed branch required")
    match(z["ambient_c"], [0, 75], "TEMPERATURE", "screen envelope")
    match(z["anchor"], dict(dielectric_um=180, stray_pf=10), "ANCHOR", "same artwork")
    match(z["bus_pf"], 120, "BUS", "original load")
    # AN2867 3.5.2, isolated input swing referred to the same load model.
    # This is the input-referred voltage at the drive limit, not an applied voltage.
    f = 8_000_000 * (1 + 55e-6)
    esr, cl, c0 = 100.0, 18.0, 7.0
    gain_ohm = 0.025 / (5 * 4 * (math.tau * f * (cl + c0) * 1e-12) ** 2)
    rows = []
    for item in a["trials"]:
        spec = item["mpn"]
        c = float(spec[6:8])
        tol = {"F": 0.01, "J": 0.05}[spec[9]]
        h = z["test"]["face_um"]
        er = z["er"][0]
        area = a["copper"]["projections"][0][1]
        extra = 8.8541878128e-6 * area * er * (1 / h - 1 / 180)
        c_in = c * (1 + tol) * 1.0015 + extra + z["anchor"]["stray_pf"] / 2
        impedance = 1 / (math.tau * 8e6 * c * 1e-12)
        load = item["corner_pf"]
        row = dict(
            mpn=spec,
            cl_corner_pf=load,
            hits_rated=load[0] <= cl <= load[1],
            max_cin_model_pf=c_in,
            initial_series_ohm=impedance,
            ratio_at_initial_resistor_if_matched=5 * gain_ohm / (esr + impedance),
            swing=[],
        )
        for probe in (0, 1):
            total = (c_in + probe) * 1e-12
            cap_vpp = math.sqrt(2 * 100e-6 / esr) / (math.pi * f * total)
            i_stress = math.tau * f * total * 3.399 / (2 * math.sqrt(2))
            limit_current = math.tau * f * total * cap_vpp / (2 * math.sqrt(2))
            numeric(limit_current**2 * esr * 1e6, 100, "drive limit")
            row["swing"].append(
                dict(
                    probe_pf=probe,
                    vpp_limit=cap_vpp,
                    stress_3v399_pp_uw=i_stress * i_stress * esr * 1e6,
                    stress_is_observation=False,
                )
            )
        rows.append(row)
    return dict(
        selected=next(i for i in rows if i["mpn"] == a["current"]["mpn"]),
        sweep=rows,
        matched_gain_at_positive_corner=5 * gain_ohm / esr,
        matched_rext_strict_upper_ohm=gain_ohm - esr,
        c0_pf=c0,
        esr_ohm=esr,
        oscin_vpp=None,
        actual_drive_uw=None,
        drive_verified=False,
        startup_verified=False,
        added_resistor=False,
        scope="AN2867 sections 3.4 and 3.5. Equal capacitors and rated load only for gain. Perfect sine only for swing conversion. Cold start, amplitude, load and pin/PCB stray not measured.",
    )


def envelope(z, a):
    c = a["contract"]
    line = c["electrical"]
    dt = c["clock_tree"]["selected"]
    match(c["positive_ppm"], 55, "PPM", "rated load only")
    # If the nominal output is at least F, any positive source perturbation d
    # transmits at least F*(1+d) through any frequency-independent fixed ratio.
    target = 400000
    d = Fraction(55, 1_000_000)
    fast = target * (1 + d)
    extra = Fraction(1_000_000_000, target) - Fraction(1_000_000_000, fast)
    numeric(dt["fast_hz"], float(fast), "independent upper")
    numeric(c["clock_tree"]["required_extra_delay_ns"], float(extra), "missing delay")
    match(
        c["clock_tree"]["minimum_guaranteed_extra_delay_ns"],
        0,
        "EVIDENCE",
        "zero credited",
    )
    numeric(c["limits"]["nominal_pullup"], pulls(z), "pull value in metadata")
    match(a["bus"]["pull_ohm"], pulls(z), "PULL", "installed pair")
    fall = line["sink"]["assumed_bus_fall_ns"]
    rise = line["rise_ns"]
    ideal_high = 1e9 * dt["high"] / (dt["high"] + dt["low"]) / float(fast)
    ideal_low = 1e9 / float(fast) - ideal_high
    numeric(dt["high_margin_ns"], ideal_high - 600 - rise, "high")
    numeric(dt["low_margin_ns"], ideal_low - 1300 - fall, "low")
    pclk = dt["pclk_hz"] * (1 + float(d))
    window = (dt["trise"] - 1) * 1e9 / pclk
    early = line["feedback"]["zero_leak_to_vih_ns"]
    # Voltage feedback can already be high before the programmed window.
    # This does not assume zero physical sync delay, just no vendor lower bound.
    require(
        early < window and line["feedback"]["synchronizer_delay_ns"] is None,
        "TRISE",
        "no guaranteed extra delay",
    )
    return dict(
        nominal_hz=target,
        rated_fast_hz=float(fast),
        rated_fast_margin_hz=float(target - fast),
        strict_rate_in_fixed_model=False,
        mounted_frequency=None,
        measured=False,
        min_additional_delay_required_ns=float(extra),
        largest_possible_fixed_nominal_hz_if_upper_hard=float(target / (1 + d)),
        correction_max_ppm=float(1_000_000 * (1 / (1 + d) - 1)),
        zero_error_would_be_exact=True,
        example_scl_to_vih_ns=early,
        programmed_window_fast_ns=window,
        rise_ns=rise,
        rise_margin_ns=300 - rise,
        max_rise_for_duty_ns=min(300, ideal_high - 600),
        high_margin_ns=ideal_high - 600 - rise,
        low_margin_ns=ideal_low - 1300 - fall,
        max_load_for_duty_pf=120 * min(300, ideal_high - 600) / rise,
        selected_clock=dt,
        strict_source_bound_only=True,
        independent_target_mode=dict(
            conditional_external_hz=target,
            width_reserve_ns=1e9 / target - 1300 - 600 - rise - fall,
            host_replacement=False,
            transaction_guaranteed=False,
            missing=[
                "external driver and pullups",
                "setup/hold and restart",
                "stretch policy",
                "actual dynamic current and fall",
            ],
        ),
        missing=[
            "minimum feedback delay",
            "first-year aging outside 25±3 °C",
            "actual crystal pull",
            "PLL jitter bound over full SCL periods",
            "measured high and low at both receivers",
        ],
    )


def audit(package, results, library, mutate):
    z = read(results / "alternate.source.json")
    a = read(results / "alternate.json")
    live, areas = revised_copper(package)
    match(z["design"], live, "IDENTITY", "design archive")
    verify(z, a, areas, evidence(library))
    c = a["contract"]
    divisors(z, c, rc(z, c))
    bias(a)
    match(branch(a), live["key"], "CLOCK", "installed candidate")
    report = dict(
        design_key=live["key"],
        receipt_sha256=digest(package / "receipt.json"),
        sources=a["evidence"],
        oscillator=oscillator(z, a),
        bus=envelope(z, a),
        fractional=ratio_witness(),
        qualified=False,
        measured=False,
        rejected={},
    )
    if mutate:
        for name, update in {
            "use_preload": lambda x: x["contract"]["limits"].update(
                nominal_pullup=1000
            ),
            "claim_synchronizer": lambda x: x["contract"]["electrical"][
                "feedback"
            ].update(synchronizer_delay_ns=50),
            "clipped_rate": lambda x: x["contract"]["clock_tree"]["selected"].update(
                fast_hz=400000
            ),
            "ignore_delay": lambda x: x["contract"]["clock_tree"].update(
                required_extra_delay_ns=0.0
            ),
            "hide_low_corner": lambda x: x["contract"]["clock_tree"]["selected"].update(
                low_margin_ns=200
            ),
        }.items():
            bad = deepcopy(a)
            update(bad)
            try:
                envelope(z, bad)
            except AuditError as e:
                report["rejected"][name] = e.code
            else:
                raise AssertionError(name)
    return report


def main():
    opts = argparse.ArgumentParser(description=__doc__)
    opts.add_argument("--package", type=Path, required=True)
    opts.add_argument("--results", type=Path, required=True)
    opts.add_argument("--library", type=Path, default=Path("library"))
    opts.add_argument("--out", type=Path, required=True)
    opts.add_argument("--mutate", action="store_true")
    args = opts.parse_args()
    result = audit(args.package, args.results, args.library, args.mutate)
    save(args.out, result)
    print(
        "MATCH",
        result["design_key"][:12],
        "mutations rejected",
        len(result["rejected"]),
        "fixed-rate upper conflict remains",
    )


if __name__ == "__main__":
    main()
