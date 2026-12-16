"""Offline replacement screen. A regulator region is conditional on regulation.
No startup, stability, BOM, load guarantee or thermal transfer from a parent board.
"""

from __future__ import annotations

from fractions import Fraction as F
from hashlib import sha256
from itertools import product
from pathlib import Path
import argparse
import json
import math

import mcu_demand_054 as ledger

SOURCES = {
    "LT1117IST#PBF": [
        "https://www.analog.com/media/en/technical-documentation/data-sheets/1117fd.pdf",
        "1117fd pp2-4, 7-8, adjustable only",
    ],
    "TNPW0805": [
        "https://www.vishay.com/docs/31006/tnpw.pdf",
        "31006 pp1-3 0.1% 10 ppm/K BYTA",
    ],
    "TPS7A2033PDBVR": [
        "https://www.ti.com/lit/ds/symlink/tps7a20.pdf",
        "SBVS338H pp5-7",
    ],
    "MSPM0G3507": [
        "https://www.ti.com/lit/ds/symlink/mspm0g3507.pdf",
        "SLASEX6C pp28,34-35",
    ],
    "RA2L1": [
        "https://www.renesas.com/en/document/dst/ra2l1-group-datasheet",
        "R01DS0385EJ0170 pp29-30 table 2.11 notes 1,2,5,8-11",
    ],
    "RA4L1": [
        "https://www.renesas.com/en/document/dst/ra4l1-group-datasheet",
        "R01DS0447EJ0131 pp35,45-46 table 2.10 notes 1-3",
    ],
    "R7FA4M2AD3CFM": [
        "https://www.renesas.com/en/document/dst/ra4m2-group-datasheet",
        "R01DS0367EJ0150 pp8,21,26-27,31-35",
    ],
    "RA4M2_HW": [
        "https://www.renesas.com/en/document/man/ra4m2-group-users-manual-hardware",
        "R01UH0892EJ0150 pp128-130,1616-1617 tables 8.1-2, 47.7 notes 1-3,13",
    ],
}

# E192 candidates by decade. Target values must still pass procurement and BOM.
SERIES = tuple(
    sorted(
        {
            round(100 * 10 ** (i / 192)) * k / 10
            for i in range(192)
            for k in (1, 10, 100)
        }
    )
)
VL, VH = F("1.225"), F("1.270")
ILIM = F("0.000120")
RL, RH = F("0.999") * F("0.99945"), F("1.001") * F("1.00055")
DROP = F("1.4")


def need(ok, label):
    if not ok:
        raise ValueError(label)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def divider_code(ohm):
    need(number(ohm) and 47 <= ohm <= 5000 and ohm in SERIES, "resistor series")
    if ohm < 100:
        r = f"{ohm:.1f}".replace(".", "R")
    elif ohm < 1000:
        r = f"{int(ohm)}R"
    else:
        r = f"{ohm / 1000:.2f}".replace(".", "K")
    return "TNPW0805" + r + "BYTA"


def rated_region(vin, vout, wire, signed=True):
    """Build a float search kernel. Recheck finalists using exact rationals."""
    need(
        all(number(z) for z in (*vin, *vout, wire))
        and 0 <= wire <= 0.2
        and 0 < vout[0] < vout[1] < vin[0] < vin[1] < 10
        and type(signed) is bool,
        "voltage/wire domain",
    )
    il, ih, rl, rh = -float(ILIM) if signed else 0.0, float(ILIM), float(RL), float(RH)
    el, eh = float(VL) + il * wire, float(VH) + ih * wire
    ilow, ihigh = vin
    olow, ohigh = vout

    def score(rt, rb, rf):
        nl, nh = el / (rt * rh + wire), eh / (rt * rl)
        if nl < 0.010:
            return -math.inf
        bl, bh = rb * rl, rb * rh + wire
        al, ah = (
            (0.0, 0.0)
            if rf is None
            else (bl / (bl + rf * rh + wire), bh / (bh + rf * rl))
        )
        lo, hi = el + (nl + il) * bl * (1 - al), eh + (nh + ih) * bh * (1 - ah)
        return min(
            (lo + al * ilow - olow) / (1 + al),
            (ohigh - hi - ah * ihigh) / (1 + ah),
            (ilow - 1.4 - hi - ah * ilow) / (1 - ah),
            (10 - ihigh + lo + al * ihigh) / (1 - al),
        )

    return score


def solve(vin, rt, rb, rf, rs, vref, iadj):
    """Rational star network with an explicitly modelled ADJ sense stub."""
    y = 0 if rf is None else 1 / rf
    e = vref + iadj * rs
    itop = e / rt
    star = (itop + iadj + vin * y) / (1 / rb + y)
    vout = star + e
    ifeed = (vin - star) * y
    need(star / rb == itop + iadj + ifeed and 0 < star < vin, "divider KCL")
    return vout, itop, star, ifeed


def certify(candidate, vin, vout, wire, signed, ext_ma):
    """Recheck each independent tolerance endpoint and corner inequalities."""
    rated_region(vin, vout, wire, signed)
    rt, rb, rf = candidate
    codes = [divider_code(v) if v is not None else None for v in candidate]
    need(
        rt is not None and rb is not None and number(ext_ma) and 0 <= ext_ma <= 800,
        "netlist/current domain",
    )
    w, i0, i1, o0, o1, load = (F(str(z)) for z in (wire, *vin, *vout, ext_ma))
    low_i = -ILIM if signed else F(0)

    def interval(n):
        if n is None:
            return [None]
        x = F(str(n))
        return (x * RL, x * RH + w)

    corners = list(
        product(
            interval(rt), interval(rb), interval(rf), (F(0), w), (VL, VH), (low_i, ILIM)
        )
    )
    bounds = []
    for c in corners:
        out_lo, it, _, _ = solve(i0, *c)
        out_hi, _, _, _ = solve(i1, *c)
        b = (out_hi - out_lo) / (i1 - i0)
        need(0 <= b < 1, "slope")
        bounds.append(
            (
                (out_lo - o0) / (1 + b),
                (o1 - out_hi) / (1 + b),
                (i0 - DROP - out_lo) / (1 - b),
                (10 - i1 + out_hi) / (1 - b),
                it,
            )
        )
    mins = [min(col) for col in zip(*bounds)]
    delta = min(mins[:4])
    d = max(delta, F(0))
    maxima = {}
    out = []
    for c in corners:
        t, r, f, s, e, j = c
        for vi in (i0 - d, i1 + d):
            vo, it, star, iff = solve(vi, *c)
            if delta >= 0:
                need(o0 + d <= vo <= o1 - d and DROP <= vi - vo <= 10, "exact corner")
            adj = star + j * s
            io = load / 1000 + it
            ii = io + j + iff
            out.append(vo)
            preg = io * (vi - vo) + j * (vi - adj)
            pt, pb, pf, ps = it**2 * t, star**2 / r, iff * (vi - star), j * j * s
            need(
                vi * ii - vo * load / 1000 == preg + pt + pb + pf + ps,
                "energy identity",
            )
            for k, x in [
                ("top_a", it),
                ("feed_a", iff),
                ("increment_a", ii - load / 1000),
                ("star_v", star),
                ("top_w", pt),
                ("bottom_w", pb),
                ("feed_w", pf),
            ]:
                maxima[k] = max(x, maxima.get(k, x))
    # Power enclosures use separate voltage, current and conductance maxima.
    # Corner-only power scans would miss interior extrema for a general divider.
    vi, dv = i1 + d, i1 + d - min(out)
    above = maxima["increment_a"]
    up = dv * (load / 1000 + maxima["top_a"]) + vi * ILIM
    total = dv * load / 1000 + vi * above
    rmin = [min(interval(x)) for x in (rt, rb)]
    rup = [
        (VH + ILIM * w) ** 2 / rmin[0],
        maxima["star_v"] ** 2 / rmin[1],
        vi * maxima["feed_a"],
        ILIM**2 * w,
    ]
    condition = (
        delta >= 0
        and mins[4] >= F(".010")
        and load / 1000 + maxima["top_a"] <= F(".800")
    )
    worst = min(
        (value, ci, j)
        for ci, row in enumerate(bounds)
        for j, value in enumerate(row[:4])
    )
    _, ci, j = worst
    c = corners[ci]
    beyond = max(F(0), delta + F("0.000001"))
    vi = i0 - beyond if j in (0, 2) else i1 + beyond
    vo = solve(vi, *c)[0]
    slack = (vo - o0 - beyond, o1 - beyond - vo, vi - vo - DROP, 10 - vi + vo)[j]
    need(slack < 0, "strict counterexample")
    witness = {
        "constraint": ("output_low", "output_high", "headroom_low", "headroom_high")[j],
        "trial_mv": float(1000 * beyond),
        "slack_uv": float(1_000_000 * slack),
        "rt_rb_rf_rs_vref_iadj": [float(z) if z is not None else None for z in c],
        "vin": float(vi),
        "vout": float(vo),
    }
    return {
        "outside_budget_witness": witness,
        "mode": "symmetric_iadj_sensitivity" if signed else "sourcing_iadj_sensitivity",
        "ohm": list(candidate),
        "order_code_syntax_only": codes,
        "wire_each_ohm": wire,
        "conditional_window": condition,
        "balance_checks": len(corners) * 2,
        "budget_each_mv": float(1000 * delta),
        "constraints_mv": {
            k: float(m * 1000)
            for k, m in zip(
                ("output_low", "output_high", "headroom_low", "headroom_high"), mins[:4]
            )
        },
        "regulator_v_at_nonnegative_budget": [float(min(out)), float(max(out))],
        "divider_ma": [float(1000 * mins[4]), float(1000 * maxima["top_a"])],
        "remaining_to_table_limit_ma": float(800 - load - 1000 * maxima["top_a"]),
        "bias_plus_feed_upper_ma": float(1000 * above),
        "regulator_upper_mw": float(1000 * up),
        "top_bottom_feed_sense_upper_mw": [float(x * 1000) for x in rup],
        "power_excluding_load_upper_mw": float(1000 * total),
        "scenario_external_ma": ext_ma,
    }


def search(vin, vout, wire, signed, ext_ma):
    """General bounded E192 search, full denominator count for both classes."""
    score = rated_region(vin, vout, wire, signed)
    tops = [v for v in SERIES if 47 <= v <= 122]
    bottoms = [v for v in SERIES if 47 <= v <= 200]
    feeds = [v for v in SERIES if 330 <= v <= 4500]
    cases = []
    for family, options in [("divider", [None]), ("divider_with_input", feeds)]:
        champion = {}
        n = k = 0
        for top, bottom, feed in product(tops, bottoms, options):
            n += 1
            margin = score(top, bottom, feed)
            if margin >= 0:
                k += 1
            elif "widest" in champion and margin < champion["widest"][1][0]:
                continue
            key = (margin, top, bottom, feed)
            # Most voltage margin and lowest preload at several copper budgets.
            for name, budget in (
                ("widest", None),
                ("min_preload_4mv", 0.004),
                ("min_preload_6mv", 0.006),
                ("min_preload_8mv", 0.008),
            ):
                if budget is not None and margin < budget:
                    continue
                rank = key if budget is None else (top, margin, bottom, feed)
                if name not in champion or rank > champion[name][0]:
                    champion[name] = (rank, key)
        selected = {}
        for name, (_, key) in champion.items():
            trial = certify(key[1:], vin, vout, wire, signed, ext_ma)
            need(abs(trial["budget_each_mv"] - 1000 * key[0]) < 1e-8, "screen drift")
            selected[name] = trial
        cases.append(
            {
                "family": family,
                "tested": n,
                "float_nonnegative_count": k,
                "negative_count": n - k,
                "finalists": selected,
            }
        )
    return {
        "wire_ohm_per_branch": wire,
        "allow_negative_iadj": signed,
        "families": cases,
    }


def clocks(mhz, ppm, multiplier, divisor):
    need(number(mhz) and mhz > 0 and number(ppm) and 0 <= ppm <= 10000, "clock range")
    need(
        number(multiplier)
        and 10 <= multiplier <= 30
        and multiplier * 2 == int(multiplier * 2)
        and type(divisor) is int
        and divisor in (2, 4, 8, 16, 32),
        "clock ratio",
    )
    crystal = [F(str(mhz)) * (1 + s * F(str(ppm)) / 1_000_000) for s in (-1, 1)]
    pll = [v * F(str(multiplier)) for v in crystal]
    iclk = [v / divisor for v in pll]
    issues = []
    if not 8 <= crystal[0] <= crystal[1] <= 24:
        issues.append("MOSC_or_PLL_input")
    if not 100 <= pll[0] <= pll[1] <= 200:
        issues.append("PLL_output")
    if pll != [200, 200]:
        issues.append("ICC_PLL200_condition")
    if iclk[1] > 100:
        issues.append("ICLK_PCLKA_PCLKD_or_half_PCLKB_PCLKC_FCLK")
    return {
        "crystal_mhz": list(map(float, crystal)),
        "multiplier": multiplier,
        "pll_mhz": list(map(float, pll)),
        "divider": divisor,
        "iclk_mhz": list(map(float, iclk)),
        "pclkb_mhz": [float(x / 2) for x in iclk],
        "uncovered": issues,
        "table_formula_nominal_ma": 0.53 * mhz * multiplier / divisor + 12
        if mhz * multiplier == 200
        else None,
        "formula_only_unloaded_ma": None if issues else 0.53 * iclk[-1] + 12,
        "applicable_to_conditional_unloaded_clock_case": not issues,
    }


def inspect(src):
    a = src["supply_audit"]
    need(
        a["part"] == "TPS7A2033PDBVR" and src["mux"]["mpn"] == ledger.F0,
        "baseline type",
    )
    need(
        a["input_connector_v"] == list(ledger.VIN)
        and a["output_spec_v"] == list(ledger.VOUT),
        "supply range",
    )
    x = src["timing"]["contract"]["positive_ppm"]
    need(number(x) and x > 0, "positive crystal sensitivity")
    bom, nets = src["schematic"]["bom"], src["schematic"]["nets"]
    limits = a["regulation"]["limits"]
    need(
        limits["output_tolerance"] == 0.015
        and limits["tolerance_enable_v"] == 1
        and limits["tolerance_caps_uf"] == [1, 1]
        and limits["tolerance_input_v"] == [3.6, 6]
        and limits["tolerance_load_ma"] == [1, 300],
        "regulator sheet",
    )
    matches = [k for k, m in bom.items() if m == a["part"]]
    need(
        len(matches) == 2
        and all(k + ".1" in nets["VIN"] and k + ".3" in nets["VIN"] for k in matches),
        "VIN and enable topology",
    )
    demand = ledger.verify(src)
    ext = [
        k
        for k, r in demand["rails"].items()
        if any(m["scope"] == "external_request" for m in r["branches"].values())
    ]
    need(len(ext) == 1, "one external output")
    rail = demand["rails"][ext[0]]
    amps = sum(
        v["max_ma"]
        for v in rail["branches"].values()
        if v["scope"] == "external_request"
    )
    need(amps == ledger.EXTERNAL, "output demand")
    cases = []
    for row in a["cases"]:
        load = row["external_with_preload_ma"]
        idle = row["ground_stress_ua"] / 1000
        (branch,) = [
            k for k, v in rail["branches"].items() if v["scope"] == "external_request"
        ]
        circuit = row["conditions"]["loads"]
        upstream = [q for q in circuit if q["sink"][0] in {u + ".1" for u in matches}]
        need(
            len(upstream) == len(matches)
            and len({(tuple(q["source"]), q["voltage_v"]) for q in upstream}) == 1,
            "single VIN source and voltage",
        )
        (test,) = [q for q in circuit if q["sink"][0] == branch]
        reg = test["source"][0].split(".")[0]
        (front,) = [q for q in circuit if q["sink"][0] == reg + ".1"]
        need(
            front["voltage_v"] in ledger.VIN
            and test["voltage_v"] == a["source_v"][0]
            and math.isclose(front["amps"] * 1000, load + idle, abs_tol=1e-8),
            "parent KCL",
        )
        corner = front["voltage_v"] * (load + idle) - test["voltage_v"] * load
        need(
            math.isclose(row["external_w"] * 1000, corner, abs_tol=1e-8),
            "pressure consistency",
        )
        cases.append([row["id"], row["core_ma"], row["external_w"] * 1000])
    return {
        "controller": src["mux"]["mpn"],
        "current_pressure_cases_id_mcu_ma_external_mw": cases,
        "output_missing": demand["output_missing"],
        "input_missing": demand["rails"]["VIN"]["missing"],
        "remaining_limits_ma": {k: v["upper_ma"] for k, v in demand["rails"].items()},
        "external_ma": amps,
        "old_arm_including_preload_mw": max(c[2] for c in cases)
        + a["preload"]["max_mw"],
        "old_ground_pressure_ma": idle,
        "old_loaded_ground_max_ua": limits["loaded_ground_max_ua"],
        "ppm_sensitivity": x,
    }


def guide_coverage(cpu, sci, iic, ta, rise):
    """Check against RA4M2 sheet tables 2.12-13. No scaling in temperature."""
    need(
        all(type(v) is str and v for v in (cpu, sci, iic))
        and number(ta)
        and number(rise),
        "guide conditions",
    )
    analog = {75: 7.82, 85: 9.13, 95: 11.08, 105: 14.33}
    components = {
        "analog_ldo_leak": analog.get(ta) if rise == 20 else None,
        "cpu": 5.56 if cpu == "CoreMark_100MHz" else None,
        "serial_pair": 1.87 * 2 / 6 if sci == "synchronous_tx_100MHz" else None,
        "iic": 0.16 / 2 if iic == "controller_tx_50MHz" else None,
    }
    return {
        "conditions": [cpu, sci, iic, ta, rise],
        "table_subset_ma": components,
        "missing": [k for k, v in components.items() if v is None],
    }


def report(src, expected):
    need(
        isinstance(expected, str) and sha256(src).hexdigest() == expected, "source hash"
    )
    baseline = inspect(json.loads(src))
    x = baseline["ppm_sensitivity"]
    results = [
        search(ledger.VIN, (3.201, 3.399), w, s, baseline["external_ma"])
        for w, s in ((0, True), (0.05, True), (0.05, False))
    ]
    return {
        "schema": "ConditionalParts/1",
        "source": expected,
        "sources": SOURCES,
        "baseline": baseline,
        "ra4m2": [
            clocks(8, p, m, d) for p in (x, 0) for m in (25, 24.5) for d in (4, 8)
        ],
        "screens": results,
        "guide_examples": [
            guide_coverage(
                "CoreMark_100MHz",
                "synchronous_tx_100MHz",
                "controller_tx_50MHz",
                75,
                20,
            ),
            guide_coverage("unconstrained", "uart_duplex", "peripheral_rx", 45, 30),
        ],
        "unresolved": [
            "PVT oscillator and pin support",
            "actual MCU IO and analog current",
            "startup, ADJ sense, stability, capacitor ESR and hot leakage",
            "layout and lead resistance bounds, temperature, boot and actual loads",
        ],
        "measured": False,
        "adopted": False,
        "qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expect-sha256", required=True)
    opts = parser.parse_args()
    data = report(opts.source.read_bytes(), opts.expect_sha256)
    opts.output.write_text(
        json.dumps(data, sort_keys=True, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
    )
