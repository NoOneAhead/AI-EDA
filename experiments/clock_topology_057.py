"""M07 necessary conditions, not admission evidence. Pure offline review."""

import argparse
import itertools
import json
from fractions import Fraction
from pathlib import Path
from math import isfinite, ulp, isclose

from clock_service_056 import audit as assembled
from clock_feedback_053 import read, sha, need, packet

Q = Fraction
SOURCES = {
    "UM10204.pdf": (
        "https://www.nxp.com/docs/en/user-guide/UM10204.pdf",
        "Rev 7.0 table 11 pp44-45",
        "dc91f00f65584e06ef36e26c93bf9d91a95fb3c8a1830a9223e53caf678b36af",
    ),
    "tca9802.pdf": (
        "https://www.ti.com/lit/ds/symlink/tca9802.pdf",
        "SCPS266B pp3-6, 14, 17, 19-20",
        "8497476262890f713559425dd9d94cfae70d5ab977a8c6ec8fed36db4ef84776",
    ),
    "tca9803.pdf": (
        "https://www.ti.com/lit/ds/symlink/tca9803.pdf",
        "SCPS267B pp3-6, 14, 17, 19-20",
        "5fbc80c79629c1a61248883735fb7302069de7fbb34cd19a4cb4bdf8c3a57708",
    ),
    "4311fa.pdf": (
        "https://www.analog.com/media/en/technical-documentation/data-sheets/4311fa.pdf",
        "4311fa pp2-3, 6",
        "fb3fe33554ea8ca8beeac57fabea8bec78dedc1549f0307b6bd41145cb6314fc",
    ),
}
# TI 7.5 tuple: nominal mA, IEXT-I, IEXT-O, IILC (uA).
SPECS = {"TCA9802DGKR": (2.2, 200, 200, 800), "TCA9803DGKR": (3.3, 100, 200, 1000)}


def q(v):
    need(type(v) in (int, float) and isfinite(v), "finite scalar")
    return Q(str(v))


def near(x, y):
    need(isclose(float(x), float(y), abs_tol=1e-8, rel_tol=1e-12), "interval mismatch")


def period_screen(target, lo, hi, error):
    need(
        all(type(i) in (int, float) and isfinite(i) for i in (lo, hi, error)),
        "finite interval",
    )
    a, b, e = map(Q, (lo, hi, error))
    need(0 < a <= b and 0 <= e < a, "period band")
    # [a-e,b+e] subset singleton is equivalent to a=b=target and e=0.
    exact = a - e >= target and b + e <= target
    need(exact == (a == b == target and e == 0), "singleton identity")
    # Optional cross-check against the separate fitted-clock review module.
    from clock_fitted_055 import enclosure

    low, high = enclosure(lo, hi, error)
    need(
        Q(low) <= a - e and Q(high) >= b + e and (low == high == target) == exact,
        "outward enclosure",
    )
    return dict(
        bounds_ns=[lo, hi, error],
        width_ns=float(b - a + 2 * e),
        rounded_outward_ns=[low, high],
        exact_containment=exact,
        ordinary_binary64_subexpression=lo - error >= float(target)
        and hi + error <= float(target),
    )


def witness(period, ppm, rise, fall=Q(0)):
    # Nominal fastest synchronization is fixed at the target. Any nonnegative
    # fixed filter delay further reduces how much fast-clock drift can help.
    edge = rise + fall
    need(Q(0) <= edge < period and ppm >= 0, "edge witness domain")
    fast = period / (1 + ppm / 10**6)
    left = period - fast
    minimum = fast + edge
    fastest = 10**9 / minimum
    required = 10**6 * edge / (period - edge)
    need(
        (fastest >= 10**9 / period) == (edge <= left) == (ppm >= required),
        "inverse bound",
    )
    return dict(
        rise_ns=float(rise),
        fall_ns=float(fall),
        fastest_possible_if_nominal_exact_hz=float(fastest),
        signed_upper_minus_target_hz=float(fastest - 10**9 / period),
        necessary_positive_ppm=float(required),
        slack_ns=float(left - edge),
        rational_slack_ns=str(left - edge),
        ruled_out_in_this_model=left < edge,
    )


def digital(x):
    k = x["counters"]
    m = x["model"]
    ppm = q(x["binding"]["crystal"]["ppm_pressure"])
    demand = x["binding"]["stimulus"]
    target = q(demand["bus_hz"])
    period = 10**9 / target
    n = (1 + k["presc"]) * (k["sclh"] + k["scll"] + 2) + 2 * (k["dnf"] + 2)
    rate = q(demand["hse_hz"]) * k["multiplier"] / (k["pre"] * k["ahb"] * k["apb1"])
    need(
        rate == k["hclk_hz"] == k["pclk_hz"]
        and rate / n == target
        and n == m["min_ticks"]
        and k["analog_filter"] is False,
        "nominal period",
    )
    v0, v1 = map(q, x["assumptions"]["rail_v"])
    need(v0 > 0 and v1 >= v0 and ppm > 0, "pressure")
    ordinary_fall = Q(20) * v0 / Q("5.5")
    fast_threshold = period * ppm / (10**6 + ppm)
    proofs = {
        "zero_edge_hypothetical": witness(period, ppm, Q(0)),
        "any_fast_mode_rise_even_if_zero_fall": witness(period, ppm, Q(20)),
        "ordinary_fast_mode": witness(period, ppm, Q(20), ordinary_fall),
        "fitted_rc_zero_fall": witness(period, ppm, q(m["edge_ns"][0])),
    }
    near(fast_threshold, m["no_slope_remaining_ns"])
    near(
        proofs["fitted_rc_zero_fall"]["fastest_possible_if_nominal_exact_hz"],
        m["an4235_hz"][1],
    )
    near(
        -proofs["fitted_rc_zero_fall"]["signed_upper_minus_target_hz"],
        x["m07"]["finite_edge_shortfall_hz"],
    )
    p = float(period)
    unit = ulp(p)
    checks = [
        period_screen(period, *row)
        for row in [
            (p, p, 0),
            (p, p, 1e-14),
            (p, p, unit),
            (p, p + unit, 0),
            (p, p, 0.1),
            (p + 1, p + 1, 0),
        ]
    ]
    need(
        [j["exact_containment"] for j in checks] == [True] + [False] * 5,
        "nonzero width",
    )
    return dict(
        target_hz=float(target),
        nominal_ns=p,
        ticks=n,
        clock_hz=float(rate),
        positive_ppm=float(ppm),
        maximum_edge_sum_ns=float(fast_threshold),
        necessary_mean_charge_current_ma_at_frozen_load_if_single_node=float(
            q(demand["total_pf"]) * Q("0.4") * v0 / fast_threshold
        ),
        clock_bounds=proofs,
        period_tests=checks,
        ns_ulp=unit,
        native_ppm_only="If the exact fastest nominal count is retained, fixed delays nonnegative, fastest tick limited by the stated ppm and AN4235 adds rise and fall. Any filter already included at nominal minimum. No lower bound on the actual tick is thereby proven.",
        admission_only="The mounted period must fit a singleton after error expansion. A positive-width interval cannot satisfy that predicate even with different counters. Ordinary binary64 addition may round away sub-ULP error. No test interval is written to the registry.",
    )


def external(x):
    # Pin-level cycle family, not a remote controller claim.
    p = 1e9 / x["binding"]["stimulus"]["bus_hz"]
    rise = x["model"]["edge_ns"]
    vlo, vhi = x["assumptions"]["rail_v"]
    fall = [20 * vhi / 5.5, 300.0]
    spare = p - 1300 - 600 - rise[1] - fall[1]
    low = 1300 + spare / 2
    rows = []
    for r, f in itertools.product(rise, fall):
        h = p - low - r - f
        near(h + low + r + f, p)
        rows.append(dict(rise_ns=r, fall_ns=f, high_ns=h))
    return dict(
        low_ns=low,
        min_dwell_margin_ns=spare / 2,
        vertices=rows,
        threshold_family_exists=spare >= 0 and rise[0] >= 20 and rise[1] <= 300,
        controls=[
            "designated external clock, pin-level 30–70% transitions",
            "only SCL HIGH and LOW duration",
            "not an actual controller, address, data-valid, ACK or no-stretch guarantee",
        ],
        delivered_hz=x["scopes"]["externally_clocked"]["guaranteed_hz"],
    )


def split_window(total, slopes_a, slopes_b, edge_min, edge_max):
    # Necessary and sufficient 30–70% RC/CC rise screen under independent
    # lumped corner boxes. Does not screen the buffer delay or protocol.
    need(
        total > 0
        and 0 < edge_min < edge_max
        and all(0 < s[0] <= s[1] for s in (slopes_a, slopes_b)),
        "slope box",
    )
    lo = max(edge_min / slopes_a[0], total - edge_max / slopes_b[1], total - 400, 0.0)
    hi = min(edge_max / slopes_a[1], total - edge_min / slopes_b[0], total)

    def test(a):
        b = total - a
        return (
            a >= 0
            and 0 <= b <= 400
            and all(
                edge_min - 1e-8 <= mass * s <= edge_max + 1e-8
                for mass, corner in ((a, slopes_a), (b, slopes_b))
                for s in corner
            )
        )

    for pos in range(int(total) * 10 + 1):
        c = pos / 10
        need(test(c) == (lo - 1e-9 <= c <= hi + 1e-9), "allocation inversion")
    if lo <= hi:
        need(
            test(lo) and test(hi) and not test(lo - 0.001) and not test(hi + 0.001),
            "allocation endpoint",
        )
        return [[lo, hi], [total - hi, total - lo]]
    return None


def ti_buffer(x, mpn, driver):
    need(driver in ("mcu", "remote"), "B driver")
    rating, allow_in, allow_out, iilc = SPECS[mpn]
    c = x["binding"]
    profile = c["stimulus"]
    va, vb = x["assumptions"]["rail_v"]
    total = profile["total_pf"]
    allowed = profile["rise_limit_ns"]
    need(
        0.8 <= va <= vb <= 3.6
        and 1.65 <= va
        and -40
        <= min(x["assumptions"]["temperature_c"])
        <= max(x["assumptions"]["temperature_c"])
        <= 125,
        "TI PVT",
    )
    leakage = x["assumptions"]["total_leakage_ua"] * 0.001
    need(0 <= 1000 * leakage <= min(allow_in, allow_out), "B leak")
    ic_min = rating * 0.75 - leakage
    ic_max = rating * 1.25 + leakage
    vm = x["assumptions"]["vol_v"]
    pull = x["model"]["r_ohm"][0]
    a_slope = [r / total for r in x["model"]["edge_ns"]]
    b_slope = [0.4 * va / ic_max, 0.4 * vb / ic_min]
    split = split_window(total, a_slope, b_slope, 20, allowed)
    other = "mcu" if driver == "remote" else "remote"
    criteria = x["drivers"]
    i = criteria[driver]
    b_r_pd = 1000 * vm / i
    a_current = 1000 * (vb - vm) / pull + leakage
    b_current_margin = i - ic_max
    if split:
        cap_a = sum(split[0]) / 2
        cap_b = total - cap_a
        a_rise = [a * cap_a for a in a_slope]
        b_rise = [b * cap_b for b in b_slope]
        near(cap_a + cap_b, total)
        example = dict(
            a_pf=cap_a,
            b_pf=cap_b,
            a_ns=a_rise,
            b_ns=b_rise,
            equal_total_pf=cap_a + cap_b,
            min_rise_at_host_ns=(b_rise if driver == "mcu" else a_rise)[0],
        )
    else:
        example = None
    return dict(
        mpn=mpn,
        host_side="B" if driver == "mcu" else "A",
        fitted=False,
        connections=proposal(c, driver),
        i_source_ma=[rating * 0.75, rating * 1.25],
        b_net_ma=[ic_min, ic_max],
        r_ilc_ohm_max=150,
        i_ilc_ua=iilc,
        b_series_room_at_dc_ohm=150 - b_r_pd,
        current_pressure_margin_b_ma=b_current_margin,
        current_pressure_margin_a_ma=min(6, criteria[other]) - a_current,
        total_pf=total,
        conditional_capacitance_window_pf=split,
        example=example,
        compatible_dc_rise_if_resistance_and_leakage_assumptions=bool(
            split
            and b_r_pd < 150
            and b_current_margin >= 0
            and a_current <= min(6, criteria[other])
        ),
        need_for_new_analysis=[
            "A pull copied as a sensitivity only. New routing, capacitance partition and pin leakage need evidence.",
            "B side allows no extra pull or active source. Check IILC contention, RILC including series resistance, enabled drive and external leakage.",
            "TI 7.6 timing uses 1.35 kOhm and 50 pF A, 50 pF B. Do not transfer propagation or fall limits to this total or these pull values.",
            "Split bus no longer fits the unbuffered passive-release proof. Both directions, power-up, bypass, power, protection and every protocol phase still need verification.",
        ],
        manufacturer_guarantees_end_to_end=False,
    )


def proposal(c, driver):
    # A-side pull, B-side internal source. Logical terminal groups only;
    # no changes to routes, selected assembly or design identity.
    pins = {"1": "VCC", "4": "GND", "5": "VCC", "8": "VCC"}
    ports = {"SCL": ("2", "7"), "SDA": ("3", "6")}
    for line in c["lines"]:
        a, b = ports[line["signal"]]
        controller = line["host"]
        peer = line["header"]
        need(line["pull_to"] == "VCC", "power")
        pins[a] = [peer if driver == "mcu" else controller, line["ref"] + ".2"]
        pins[b] = [controller if driver == "mcu" else peer]
    need(len(pins) == 8, "connection count")
    return pins


def ltc(x):
    va, vb = x["assumptions"]["rail_v"]
    need(
        2.7 <= va <= vb <= 5.5
        and -40
        <= min(x["assumptions"]["temperature_c"])
        <= max(x["assumptions"]["temperature_c"])
        <= 85,
        "LTC PVT",
    )
    return dict(
        mpn="LTC4311ISC6#TRPBF",
        fitted=False,
        threshold_v=[0.68, 0.88],
        threshold_to_first_vil_min_v=0.3 * va - 0.88,
        guaranteed_boost_floor_at_1v8_ma=2.5,
        guaranteed_rise_ceiling_at_3v_400pf_ns=300,
        transferred_boost_floor_ma=None,
        transferred_rise_ns=None,
        scope="Boost-current row requires VCC=1.8 V and 0.5 V/us positive slew above threshold. No transfer to fitted conditions. Threshold crossing does not bound the entire pulse. Active boost invalidates purely passive analysis.",
    )


def tests(x, proof):
    from copy import deepcopy

    rejected = []

    def reject(name, fn):
        try:
            fn()
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError(name)

    target = q(proof["nominal_ns"])
    ppm = q(proof["positive_ppm"])
    threshold = target * ppm / (10**6 + ppm)
    for offset in (-1, 0, 1):
        row = witness(target, ppm, threshold + Q(offset, 10**9))
        need(row["ruled_out_in_this_model"] == (offset > 0), "strict crossing")
    for i, values in enumerate(((2501, 2499, 0), (2500, 2500, -1), (2500, 2500, 2500))):
        reject("invalid band " + str(i), lambda: period_screen(target, *values))
    for name, mutation in (
        (
            "extra counter",
            lambda z: z["counters"].update(sclh=z["counters"]["sclh"] + 1),
        ),
        ("quashed residual", lambda z: z["m07"].update(finite_edge_shortfall_hz=0)),
        ("borrowed ppm", lambda z: z["binding"]["crystal"].update(ppm_pressure=1)),
        ("claimed tick", lambda z: z["counters"].update(hclk_hz=1)),
    ):
        bad = deepcopy(x)
        mutation(bad)
        reject(name, lambda: digital(bad))
    bad = deepcopy(x)
    bad["assumptions"]["total_leakage_ua"] = 201
    reject("outside source", lambda: ti_buffer(bad, "TCA9802DGKR", "remote"))
    bad = deepcopy(x)
    bad["assumptions"]["temperature_c"] = [0, 86]
    reject("outside accelerator grade", lambda: ltc(bad))
    bad = deepcopy(x)
    bad["binding"]["lines"][0]["pull_to"] = "VIN"
    reject("pull voltage", lambda: ti_buffer(bad, "TCA9802DGKR", "mcu"))
    bad = deepcopy(x)
    bad["drivers"]["remote"] = 3
    need(
        ti_buffer(bad, "TCA9803DGKR", "remote")["current_pressure_margin_b_ma"] < 0,
        "3mA stress",
    )
    need(split_window(10, [1, 2], [1, 2], 20, 300) is None, "empty split")
    bad["model"]["edge_ns"] = [20, 301]
    need(not external(bad)["threshold_family_exists"], "excessive rise")
    return dict(
        rejected=rejected,
        signed_crossing_cases=3,
        excludes_inadequate_sink=True,
        empty_capacitance_window=True,
        external_overrise_rejected=True,
    )


def check(package, raw=None, mutate=False):
    x = assembled(package)
    d = read(Path(package) / "source.json")
    f = d["timing"]["contract"]
    binding = f["fitted_proof"]["binding"]
    need(
        x["identity"]["board"] == d["key"]
        and x["identity"]["routes_sha256"] == binding["routes_sha256"],
        "same revision",
    )
    need(
        x["m07"]["status"] == "UNKNOWN"
        and x["m07"]["guaranteed_hz"] is None
        and not f["fitted_proof"]["bounds"],
        "unknown branch only",
    )
    x["drivers"] = dict(mcu=f["limits"]["mc_iol_ma"], remote=f["limits"]["peer_iol_ma"])
    if raw is not None:
        for filename, (_, _, expected) in SOURCES.items():
            need(sha(Path(raw) / filename) == expected, "wrong public document")
    baseline = digital(x)
    points = [
        ti_buffer(x, mpn, b) for mpn, b in itertools.product(SPECS, ("mcu", "remote"))
    ]
    controls = tests(x, baseline) if mutate else None
    guard = baseline["maximum_edge_sum_ns"]
    for point in points:
        if point["example"]:
            point["rise_beyond_count_room_ns"] = (
                point["example"]["min_rise_at_host_ns"] - guard
            )
    need(x["identity"] == packet(Path(package))[1], "replaced")
    return dict(
        schema="ClockTopologyProof/1",
        identity=x["identity"],
        m06=x["m06_status"],
        m07=x["m07"],
        remaining=x["unverified"],
        controls=controls,
        failures=x["failures"],
        violations=x["violations"],
        actual=x["binding"],
        drivers_ma=x["drivers"],
        conditions=x["assumptions"],
        frozen=x["scopes"]["original"],
        digital=baseline,
        external_pin_family=external(x),
        buffer_pressures=points,
        accelerator=ltc(x),
        sources={
            k: dict(url=url, locator=loc, sha256=h)
            for k, (url, loc, h) in SOURCES.items()
        },
        public_bytes_checked=raw is not None,
        prior=x["provenance"],
        files={
            s: sha(Path(s))
            for s in [
                "experiments/contract_053.py",
                "src/hdi/clock/proof.rs",
                "src/hdi/clock/proof/admission.rs",
                "experiments/clock_fitted_055.py",
            ]
        },
        method=sha(Path(__file__)),
        installed_changes=0,
        measured=False,
        qualified=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--mutate", action="store_true")
    a = parser.parse_args()
    obj = check(a.package, a.raw, a.mutate)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False, indent=2)
    print(obj["identity"]["revision"][:8], obj["m07"], len(obj["buffer_pressures"]))
