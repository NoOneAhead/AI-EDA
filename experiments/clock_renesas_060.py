"""Alternate MOSC + IIC0_A pressure study. No board modification or acceptance credit."""

import argparse
from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_release_059 as ref  # noqa: E402

rc, svc, need, q = ref.rc, ref.svc, ref.need, ref.q
up, down, outer = ref.up, ref.down, rc.outer
NS = 10**9
MCU = "R7FA4M2AD3CFM"
URL = "https://www.renesas.com/en/document/"
SOURCE = {
    "R01UH0892EJ0150": {
        "url": URL + "man/ra4m2-group-users-manual-hardware?language=en&r=25571631",
        "sha256": "d2bcc8dd0eca8d7a05fd89fbdce2233e2f80933e37228c886c875971ae5068f0",
        "pages": [
            50,
            83,
            128,
            129,
            139,
            153,
            159,
            445,
            446,
            985,
            987,
            988,
            990,
            1002,
            1003,
            1020,
            1021,
            1584,
            1589,
            1611,
            1613,
            1614,
            1615,
            1616,
            1617,
            1625,
            1626,
            1648,
        ],
    },
    "R01DS0367EJ0150": {
        "url": URL + "dst/ra4m2-group-datasheet",
        "pages": [8, 18, 19, 23, 24, 25, 26, 27, 35, 58, 60],
    },
    "ordering": "https://www.renesas.com/en/products/ra4m2",
    "GRM1555C1H8R0BA01-01A": "https://pim.murata.com/asset/pim4/ceramicCapacitorSMD/GRM1555C1H8R0BA01-01A-EN_PDF_CERAMICCAPACITORSMD?lastModifiedDatetime=20250813143745",
    "R01AN7202EJ0102": {
        "url": URL
        + "apn/renesas-rx-and-ra-families-design-guide-main-clock-circuits-and-sub-clock-circuits-rev102",
        "pages": [5, 6, 7],
    },
    "NDKX03-00001-002": "https://www.ndk.com/cn/products/upload/lineup/pdf/NDKX03-00001_en.pdf",
    "UKY1C-H2-25AAA-00[37]": "https://ele.kyocera.com/assets/products/crystal-device/specification/CX3225SA08000D0PPTL1_e.pdf",
    "UM10204 rev7 T10/11": "https://www.nxp.com/docs/en/user-guide/UM10204.pdf",
}

# T1.17 LQFP64 column. Use SCI9 as one of the two ports for MD=0 SCI boot.
PINS = {
    "SCL0_A": [1, "P400"],
    "SDA0_A": [2, "P401"],
    "XTAL": [9, "P213"],
    "EXTAL": [10, "P212"],
    "TXD0": [12, "P411"],
    "RXD0": [13, "P410"],
    "RES": [25, None],
    "MD": [26, "P201"],
    "indicator": [29, "P303"],
    "SWCLK": [32, "P300"],
    "SWDIO": [33, "P108"],
    "TXD9": [34, "P109"],
    "RXD9": [35, "P110"],
}
POWER = {
    "VCC": [11, 39, 50],
    "VSS": [8, 40, 51],
    "VBATT": [4],
    "VCL": [5],
    "VSS_USB": [17],
    "VCC_USB": [20],
    "VREFH": [55],
    "AVCC0": [56],
    "AVSS0/VREFL": [57],
    "VREFL0": [58],
    "VREFH0": [59],
}


def ports(pins):
    idx = [p[0] for p in pins.values()]
    nets = [p[1] for p in pins.values() if p[1] is not None]
    need(len(idx) == len(set(idx)) and len(nets) == len(set(nets)), "alias")
    need(not set(idx).intersection(i for v in POWER.values() for i in v), "used supply")
    svc.same(pins, PINS, "not the reviewed LQFP64 pin assignment")
    return dict(
        part=MCU,
        package="PLQP0064KB-C",
        flash_kib=512,
        sram_kib=128,
        pins=pins,
        supply_and_references=POWER,
        boot="MD=1 run, MD=0 SCI/USB at reset release. P109/P110 shared with SCI9 boot. SWD without SWO/JTAG.",
        concurrent_pin_assignment=True,
        order_suffix="#AA0",
        mpn=MCU + "#AA0",
        pack="Bulk (Tray)",
        new_board_verified=False,
    )


def tree(hz, ppm, mul):
    # Sensitivity only. Do not extend Icc(PLL=200 MHz) to unlisted PLL corners.
    x, e, m = q(hz), q(ppm) / 10**6, q(mul)
    need(
        8000000 <= x <= 24000000
        and 0 <= e < 1
        and 10 <= m <= 30
        and (2 * m).denominator == 1,
        "PLL grid",
    )
    f = x * m
    need(100000000 <= f <= 200000000, "PLL nominal out of range")
    lo, hi = x * (1 - e), x * (1 + e)
    return dict(
        multiply=float(m),
        pll_div=1,
        iclk_div=4,
        pclkb_div=8,
        pressure_ppm=float(ppm),
        mosc_pll_input_hz=outer(lo, hi),
        pll_hz=outer(lo * m, hi * m),
        pclkb_hz=outer(lo * m / 8, hi * m / 8),
        iclk_hz=outer(lo * m / 4, hi * m / 4),
        literal_input_range_covered=lo >= 8000000 and hi <= 24000000,
        literal_output_range_covered=lo * m >= 100000000 and hi * m <= 200000000,
        allowed_input_hz_at_nominal_multiplier=outer(
            max(8000000, F(100000000) / m), min(24000000, F(200000000) / m)
        ),
        nominal_icc_formula_max_ma=float(F(53, 100) * f / 4 / 10**6 + 12)
        if f == 200000000
        else None,
        icc_pvt_bound_ma=None,
    )


def pressure_ppm(*terms):
    # Enclose both an additive convention and products with a 25 C reference.
    y = F(1)
    for x in terms:
        need(type(x) is int and 0 <= x < 10**6, "ppm")
        y *= 1 + F(x, 10**6)
    return (y - 1) * 10**6


def sample_load(cl, cap, tol):
    # Series load is monotone in either external cap. Compute the residual
    # for the exact target, not an allowable tolerance on crystal load.
    cl, cap, tol = map(q, (cl, cap, tol))
    need(cap > tol >= 0 and cl > 0, "capacitors")
    low, high = (cap - tol) / 2, (cap + tol) / 2
    return dict(
        part="GRM1555C1H8R0BA01D",
        count=2,
        package="0402",
        measurement_mhz=[0.9, 1.1],
        cap_pf=outer(cap - tol, cap + tol),
        series_pf=outer(low, high),
        extra_load_needed_at_exact_center_pf=outer(cl - high, cl - low),
        exact_center_for_every_part_at_one_fixed_parasitic=tol == 0,
        installed_pf=None,
        allowable_load_band_pf=None,
    )


def resonators(ambient):
    lo, hi = map(q, ambient)
    need(lo <= hi, "ambient")
    rows = []
    # R01AN7202EJ0102, Table 4.1.1. No PVT or part guarantee.
    for part, esr, pd, temp, ppm in [
        ("NX8045GB STD-CSF-4 8.000 MHz", 200, 500, [-10, 70], (20, 30)),
        ("NX8045GB STD-CSF-6 8.000 MHz", 200, 500, [-40, 85], (30, 50)),
        ("CX3225SA08000D0PPTL1", 500, 200, [-40, 85], (50, 100)),
    ]:
        # Pmot(uW) = Imot(mA)^2 * Rmot(ohm). Do not infer current from Voh/Vol.
        rows.append(
            dict(
                part=part,
                cl_pf=8,
                esr_max_ohm=esr,
                power_max_uw=pd,
                power_min_uw=0.01 if part.startswith("CX") else None,
                ambient_c=temp,
                covers_pressure_c=temp[0] <= lo and hi <= temp[1],
                sample_esr_headroom_ohm=750 - esr,
                sample_negative_r_over_esr=3760 / esr,
                allowable_motional_ma_squared_at_esr_max=float(F(pd, esr)),
                initial_temperature_ppm=list(ppm),
                initial_temperature_pressure_ppm=up(pressure_ppm(*ppm)),
                aging_over_range=None,
                actual_motional_ma=None,
                loaded_ppm=None,
                guaranteed_negative_r_ohm=None,
            )
        )
    return dict(
        renesas_sample_only=dict(
            group=1,
            frequency_hz=8000000,
            cl_pf=8,
            capacitors_pf=[8, 8],
            nominal_extra_parallel_load_required_pf=4,
            rd_ohm=0,
            negative_r_ohm=-3760,
            recommended_esr_max_ohm=750,
            voh_v=2.56,
            vol_v=-0.04,
        ),
        load_caps=sample_load(F(8), F(8), F(1, 10)),
        candidates=rows,
    )


def receiver(pclk_hz, ppm, pf, cks=0):
    # Fast mode, no wakeup, SCLE=1, NFE=1, NF=11b. T47.29.
    x = q(pclk_hz)
    need(
        0 < x <= 50000000
        and type(cks) is int
        and 0 <= cks <= 7
        and 0 <= ppm < 10**6
        and pf > 0,
        "receiver",
    )
    t = F(NS) * (2**cks) / x
    a, b = t / (1 + q(ppm) / 10**6), t / (1 - q(ppm) / 10**6)
    worst = {
        "period": 12 * b + 600,
        "high": 6 * b + 300,
        "low": 6 * b + 300,
        "free": 6 * b + 300,
        "start_hold": b + 300,
        "repeat_start_setup": 300,
        "stop_setup": 300,
        "setup": b + 50,
        "hold": 0,
    }
    offered = dict(
        period=2500,
        high=600,
        low=1300,
        free=1300,
        start_hold=600,
        repeat_start_setup=600,
        stop_setup=600,
        setup=100,
        hold=0,
    )
    misses = [k for k, v in worst.items() if v > offered[k]]
    if pf > 400:
        misses.append("cb")
    if 4 * a < 50:
        misses.append("filter_window")
    brl = max(5, floor(100 / a) + 1)
    if brl > 31:
        misses.append("brl")
    return dict(
        pclkb_hz=float(x),
        cks=cks,
        iic_tick_ns=outer(a, b),
        nf_stages=4,
        spike_window_ns=outer(4 * a, 4 * b),
        analog_reference_only_guard_ns_down=down(600 - F(11, 2) * b - 120),
        slave_brl_min=brl,
        required_input_ns_up={k: up(v) for k, v in worst.items()},
        fast_input_ns=offered,
        cb_limit_pf=400,
        failed=misses,
        conditional_window=not misses,
        ack_and_output_verified=False,
    )


def pair_ticks(brh, brl, cks, nf, scle=1):
    need(type(scle) is int and scle == 1, "SCLE=0 only for checking rate")
    need(
        all(type(x) is int for x in (cks, nf, brh, brl))
        and 0 <= cks <= 7
        and 0 <= nf <= 4,
        "clock selector",
    )
    minimum = nf + 1 if nf else 0
    need(minimum <= min(brh, brl) <= max(brh, brl) <= 31, "BRx/NFE")
    # Parent ticks in each *non-edge* term of the four synchronous formulas.
    offset = (2 if cks else 3) + nf
    return (brh + offset) * (1 << cks), (brl + offset) * (1 << cks)


def master(pclk_hz, ppm, rise, fall, goal=400000):
    """Necessary period screen across normal (synchronous) branches.
    Count bound is independent of splitting the two BR fields.
    """
    f, p, period = q(pclk_hz), q(ppm) / 10**6, F(NS) / q(goal)
    a, b = map(q, rise)
    c, d = map(q, fall)
    need(
        0 < f <= 50000000
        and 0 <= p < 1
        and 0 < a <= b
        and 0 < c <= d
        and goal == 400000,
        "master domain",
    )
    t = F(NS) / f
    fast, slow = t / (1 + p), t / (1 - p)
    need(period > b + d, "edge sum")
    nlo = ceil((period - a - c) / fast)
    nhi = floor((period - b - d) / slow)
    # Express even the larger superset allowing any positive integer count.
    min_compatible = ceil((period - b - d) / t)
    max_compatible = floor((period - a - c) / t)

    def witness(n):
        # Prefer a candidate with NF=11b, CKS=0. Check pulse interiors at high f.
        if n <= 0:
            return None
        cfg = None
        for brh in range(5, 32):
            brl = n - 14 - brh
            if not 5 <= brl <= 31:
                continue
            h, low = pair_ticks(brh, brl, 0, 4)
            if h * fast >= 600 and low * fast >= 1300:
                cfg = dict(
                    cks=0,
                    nf=4,
                    brh=brh,
                    brl=brl,
                    non_edge_terms_fast_ns_down=[down(h * fast), down(low * fast)],
                )
                break
        lo, hi = n * fast + a + c, n * slow + b + d
        return dict(
            n=n,
            period_ns=outer(lo, hi),
            rate_hz=outer(NS / hi, NS / lo),
            nominal_edge_sum_needed_ns=float(period - n * t),
            example=cfg,
            period_covers_no_overspeed=lo >= period,
            period_covers_min_service=hi <= period,
        )

    return dict(
        pclkb_nominal_hz=float(f),
        rise_ns=outer(a, b),
        fall_ns=outer(c, d),
        required_ticks_at_min_edge_fast_clock=float((period - a - c) / fast),
        required_ticks_at_max_edge_slow_clock=float((period - b - d) / slow),
        ticks_for_no_overspeed_min=nlo,
        ticks_for_min_service_max=nhi,
        integer_outer_box_overlap=nlo <= nhi,
        first_no_overspeed=witness(nlo),
        last_min_service=witness(nhi),
        nominal_tick_domain_with_edge_tuning=[min_compatible, max_compatible],
        arithmetic_point_examples=[
            w
            for i in range(min_compatible, max_compatible + 1)
            if (w := witness(i)) and w["example"]
        ][:2],
    )


def counterexample(pclk_hz, ohm, pf, goal):
    # One common reference and one lumped capacitor, no other leakage.
    tau = q(ohm) * q(pf) / 1000
    a, b = [rc.log_step(tau, F(1), F(3, 10), F(7, 10), u) for u in [False, True]]
    t = F(NS) / q(pclk_hz)

    def point(fall):
        lo, hi = (F(NS, goal) - b - fall) / t, (F(NS, goal) - a - fall) / t
        below = floor(lo)
        need(
            below > 0 and below < lo <= hi < below + 1,
            "no strict example at this test point",
        )

        def rate(n):
            return outer(NS / (n * t + b + fall), NS / (n * t + a + fall))

        return dict(
            fall_ns=fall,
            necessary_parent_ticks=outer(lo, hi),
            adjacent_counts=[below, below + 1],
            adjacent_hz=[rate(below), rate(below + 1)],
        )

    return dict(
        rise_ns=outer(a, b),
        assumed_falls=[point(100), point(120)],
        condition="Nominal zero leakage, common rail, single RC, assumed falls. Neither fall is established as a particular chip's output.",
    )


def pulls(report, k):
    rows = report["lines"]
    lines = {r["fitted"]["signal"]: r for r in rows}
    need(len(rows) == 2 and set(lines) == {"SCL", "SDA"}, "two fitted lines")
    old = report["pull"]["ohm"]
    spec = report["frozen"]
    pf = q(spec["total_pf"])
    v, w = map(q, report["rails_v"])
    p0 = tuple(map(q, lines["SCL"]["fitted"]["resistance_bounds_ohm"]))
    need(
        all(tuple(map(q, r["fitted"]["resistance_bounds_ohm"])) == p0 for r in rows),
        "different fitted pulls",
    )
    need(
        k["vol_v"] == 0.4
        and k["peer_iol_ma"] == 3
        and all(r["assumed_leak_ua"] == 2 * k["per_pin_ua"] for r in rows),
        "different load assumptions",
    )
    candidates = rc.select_pull(
        dict(pull=report["pull"]),
        (v, w),
        p0,
        pf,
        [
            dict(line=r["fitted"], budget_with_signal_contact_ohm=r["path_ohm_up"])
            for r in rows
        ],
        k,
    )

    def score(c):
        a, b = [r * c["ohm"] / old for r in p0]
        out = {}
        for name, r in lines.items():
            leak = q(r["assumed_leak_ua"]) / 10**6
            path = q(r["path_ohm_up"])
            pull = ref.bound(
                (v, w),
                (a, b),
                pf,
                path,
                r["assumed_leak_ua"],
                q(k["vol_v"]),
                F(40),
                spec["rise_limit_ns"],
            )
            margin_low = 3 * v / 10 - q(k["vol_v"]) - path * (w / a + leak)
            margin_high = v - (b + path) * leak - 7 * w / 10
            out[name] = dict(
                rise_ns=pull["wide_start_independent_thresholds"]["rise_ns"],
                v_il_margin_down=down(margin_low),
                v_ih_margin_down=down(margin_high),
                max_clamped_ma_up=up(1000 * (w / a + leak)),
                # Initial stored charge bound, no active push-pull or injected energy.
                avg_100us_ma_up=up(
                    1000 * (w / a + leak) + pf * (w + 2 * (b + path) * leak) / 100000
                ),
                required_at_vol_ma_up=up(1000 * ((w - q(k["vol_v"])) / a + leak)),
                path_ohm_pressure=r["path_ohm_up"],
                ua_pressure=r["assumed_leak_ua"],
            )
        # T47.5. Use separate middle and low drive conditional screens.
        ok = all(
            x["v_il_margin_down"] >= 0
            and x["v_ih_margin_down"] >= 0
            and x["avg_100us_ma_up"] <= 4
            and x["required_at_vol_ma_up"] <= 3
            and 32 <= x["rise_ns"][0] <= x["rise_ns"][1] <= spec["rise_limit_ns"]
            for x in out.values()
        )
        return dict(
            mpn=c["mpn"],
            ohm=float(c["ohm"]),
            rc058_screen=c["conditional_rc_and_dc"],
            lines=out,
            rc059_screen_and_4ma=ok,
            rc059_screen_and_2ma=ok
            and all(x["avg_100us_ma_up"] <= 2 for x in out.values()),
        )

    evaluated = [score(c) for c in candidates["candidates"]]
    eligible = [c for c in evaluated if c["rc058_screen"] and c["rc059_screen_and_4ma"]]
    # Parallel option for a stricter current window. Both pulls at one Thevenin point only.
    analog = svc.LIB / "analog" / "parts.json"
    shared = []
    for name, part in sorted(svc.read(analog)["parts"].items()):
        par = part.get("parameters", {})
        if not (
            name.startswith("CRCW0805") and name.endswith("FKEA") and "r_ohm" in par
        ):
            continue
        add = q(par["r_ohm"])
        need(
            add > 0
            and part["source"] == candidates["source"]
            and par["tolerance_pct"] == report["pull"]["tolerance_pct"]
            and par["tcr_ppm_per_k"] == report["pull"]["tcr_ppm_k"],
            "parallel family",
        )
        eq = old * add / (old + add)
        check = all(
            rc.model_interval(
                rc.bounds(
                    (v, w),
                    tuple(v0 * eq / old for v0 in p0),
                    pf,
                    q(row["path_ohm_up"]),
                    q(row["assumed_leak_ua"]),
                    3 * v / 10,
                )["arbitrary"]
            )["covers_32_to_300"]
            for row in rows
        )
        shared.append(
            score(
                dict(
                    mpn=[report["pull"]["mpn"], name],
                    ohm=eq,
                    conditional_rc_and_dc=check,
                )
            )
        )
    low = [
        c for c in evaluated + shared if c["rc058_screen"] and c["rc059_screen_and_2ma"]
    ]
    need(eligible, "no joint pull pressure candidate")
    return dict(
        source=candidates["source"],
        locator=candidates["locator"],
        sha256=candidates["sha256"],
        fitted_nominal=svc.one(c for c in evaluated if c["ohm"] == old),
        trial=max(eligible, key=lambda c: c["ohm"]),
        counts=[len(evaluated), len(eligible)],
        trial_ohm=[c["ohm"] for c in eligible],
        parallel_source_sha256=svc.sha(analog),
        parallel_low_screen=max(low, key=lambda x: x["ohm"], default=None),
        parallel_trials=len(shared),
        low_feasible_ohm=[x["ohm"] for x in low],
    )


def grid(hz, ppm, pf, rise, fall):
    # Strictly the direct MOSC -> PLL -> PCLKB -> IIC branch.
    # ICLK and other peripherals are not assumed approved by this screen.
    a, b = map(q, rise)
    c, d = map(q, fall)
    p = q(ppm) / 10**6
    n_clock = 0
    n_pll = 0
    n_raw = 0
    rows = []
    for source_div in (1, 2, 3):
        x = q(hz) / source_div
        if not 8000000 <= x <= 24000000:
            continue
        for half in range(20, 61):
            factor = F(half, 2)
            y = x * factor
            if not 100000000 <= y <= 200000000:
                continue
            n_pll += 1
            for div in (1, 2, 4, 8, 16, 32, 64):
                clk = y / div
                if clk > 50000000:
                    continue
                n_clock += 1
                need_a = ceil((2500 - a - c) * clk * (1 + p) / NS)
                need_b = floor((2500 - b - d) * clk * (1 - p) / NS)
                shifts = []
                for shift in range(8):
                    n_raw += 1
                    status = receiver(clk, ppm, pf, shift)
                    if status["conditional_window"]:
                        shifts.append(shift)
                if shifts:
                    rows.append(
                        dict(
                            multiplier=float(factor),
                            pll_div=source_div,
                            pclk_div=div,
                            pclkb_hz=float(clk),
                            receiver_cks=shifts,
                            absolute_output_covered=y * (1 + p) <= 200000000
                            and y * (1 - p) >= 100000000
                            and clk * (1 + p) <= 50000000,
                            absolute_input_covered=x * (1 - p) >= 8000000
                            and x * (1 + p) <= 24000000,
                            nominal_pll200=y == 200000000,
                            n_min=need_a,
                            n_max=need_b,
                        )
                    )
    return dict(
        pressure_ppm=float(ppm),
        pll_nominal=n_pll,
        pclk_nominal=n_clock,
        iic_reference_choices=n_raw,
        receiver_clock_cases=len(rows),
        receiver_reference_choices=sum(len(x["receiver_cks"]) for x in rows),
        output_only_covered_cases=sum(x["absolute_output_covered"] for x in rows),
        full_clock_covered_cases=sum(
            x["absolute_input_covered"] and x["absolute_output_covered"] for x in rows
        ),
        input_and_parent_ticks_outer_overlap_cases=sum(
            x["n_min"] <= x["n_max"] for x in rows
        ),
        nominal_pll200=[x for x in rows if x["nominal_pll200"]],
        conditional_rows=rows,
    )


def assess(package, receipt):
    package = Path(package)
    report = ref.audit(package, receipt)
    pkt = svc.load(package)
    need(pkt["identity"] == report["identity"], "identity")
    contract = pkt["source"]["timing"]["contract"]
    spec = report["frozen"]
    need(
        (spec["bus_hz"], spec["total_pf"], spec["crystal_hz"], spec["rise_limit_ns"])
        == (400000, 120, 8000000, 300),
        "different interface",
    )
    hz = spec["crystal_hz"]
    pf = spec["total_pf"]
    k = contract["limits"]
    alt = pulls(report, k)
    fitted = contract["crystal"]
    hse = svc.LIB / "hse" / "parts.json"
    params = svc.read(hse)["parts"][fitted]["parameters"]
    need(params["frequency_hz"] == hz, "crystal")
    r = resonators(report["ambient_c"])
    r["original"] = dict(
        mpn=fitted,
        cl_pf=params["load_pf"],
        library_sha256=svc.sha(hse),
        same_nominal_load_as_sample=params["load_pf"]
        == r["renesas_sample_only"]["cl_pf"],
    )
    p = q(report["clock"]["ppm_pressure"])
    preferred = svc.one(
        x
        for x in r["candidates"]
        if x["covers_pressure_c"] and x["part"].startswith("NX8045GB")
    )
    ndk = q(preferred["initial_temperature_pressure_ppm"])
    trial = alt["trial"]
    scl = trial["lines"]["SCL"]["rise_ns"]
    pclk = F(hz * 25, 8)
    supply = report["rails_v"]
    need(2.7 <= supply[0] <= supply[1] <= 3.6, "rail")
    busfall = (20 * q(supply[0]) / q("5.5"), 300)
    need(k["output_fall_max_ns"] == 250, "changed output stage")
    need(0 < p < 10**6 and pclk == 25000000, "time base")
    result = dict(
        schema="RA4M2-conditional/1",
        status="UNFITTED_ALTERNATIVE",
        identity=report["identity"],
        receipt=receipt,
        sources=SOURCE,
        methods={
            Path(m.__file__).name: svc.sha(Path(m.__file__))
            for m in (sys.modules[__name__], ref, rc)
        },
        baseline=dict(
            controller=report["controller"],
            m06=report["m06"],
            m07=report["m07"],
            frozen=spec,
            rails_v=supply,
            ambient_c=report["ambient_c"],
            lines=[x["fitted"] for x in report["lines"]],
        ),
        assignment=ports(PINS),
        resonators=r,
        clocks={
            "same_ppm_pressure": tree(hz, p, 25),
            "alternate_xtal_unaged_pressure": tree(hz, ndk, 25),
            "reduced_unrated_icc": tree(hz, ndk, F(49, 2)),
        },
        pull=alt,
        input_only=[
            receiver(pclk, p, pf),
            receiver(pclk / 2, p, pf),
            receiver(pclk, ndk, pf),
            receiver(F(hz * 49, 16), ndk, pf),
        ],
        sweep=grid(hz, ndk, pf, scl, busfall),
        master=dict(
            period_model="SCLE=1, PCLKB ticks N positive integer for every CKS/NFE/NF. T = N / PCLKB + tr + tf.",
            fitted_pull_comparison=master(
                pclk, p, alt["fitted_nominal"]["lines"]["SCL"]["rise_ns"], busfall
            ),
            bus_window=master(pclk, p, scl, busfall),
            parallel_pressure=master(
                pclk, p, alt["parallel_low_screen"]["lines"]["SCL"]["rise_ns"], busfall
            )
            if alt["parallel_low_screen"]
            else None,
            pll196_unrated_pressure=master(F(hz * 49, 16), ndk, scl, busfall),
            historical_pressure=master(pclk, p, scl, (32, k["output_fall_max_ns"])),
            ndk_unaged_pressure=master(pclk, ndk, scl, busfall),
            point=counterexample(pclk, trial["ohm"], pf, spec["bus_hz"]),
        ),
        unknown=[
            "Replacement parts, order suffix, clock matching, startup/gain, motional current, PCB load, aging and PLL jitter.",
            "PVT clock/ICC applicability, all pins, return, boot strapping, traffic, routing, UART peers and power.",
            "Projected passive line path and leakage, active fall and dynamic thresholds, acknowledgement, trigger, data valid, injection and peer.",
            "Period pressure is not a proof of the fitted frequency and not a demand for minimum payload or a particular role.",
        ],
    )
    need(
        rc.replay.current_inputs(package, receipt)["identity"] == report["identity"],
        "package changed",
    )
    return result


def verify(package, receipt, stored):
    svc.same(stored, assess(package, receipt), "alternate study differs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("package", type=Path)
    cli.add_argument("receipt")
    cli.add_argument("--verify", type=Path)
    args = cli.parse_args()
    if args.verify:
        verify(args.package, args.receipt, svc.read(args.verify))
        print('{"reproduced":true}')
    else:
        print(
            json.dumps(
                assess(args.package, args.receipt), sort_keys=True, allow_nan=False
            )
        )
