"""Detached HSE counterexample and redesign budgets. No fitted-data elevation."""

from fractions import Fraction as F
from itertools import product
from pathlib import Path
from copy import deepcopy
import argparse
import json
import math

import clock_match_059 as prior

xt, svc, need = prior.xt, prior.svc, prior.need
P0, P1, root = xt.PI0, xt.PI1, xt.root_floor
up, down, q = xt.up, xt.down, xt.q
PF = F(1, 10**12)
MHZ8 = 8_000_000
EXT_SHA = "0c2b1f70d3617e629eaab602d23d9ed560b7bead57776b876c1510257e02c30a"
MU = "GRM1555C1H8R0BA01D"
MU_SOURCE = (
    "https://pim.murata.com/asset/pim4/ceramicCapacitorSMD/"
    "GRM1555C1H8R0BA01-01A-EN_PDF_CERAMICCAPACITORSMD?lastModifiedDatetime=20250813143745"
)
IN13, IN18, OUT12 = "C0805C130F5GACTU", "C0805C180F5GACTU", "C0805C120J5GACTU"
AB, WE = xt.AB, prior.WE
KIT = "830050510"
PROFILES = {k: prior.RESONATORS[k] for k in (AB, WE)} | {
    KIT: dict(esr=40, co=7, cl=18, dl=500, ppm=[30, 50, 5])
}
REFERENCES = {
    KIT: [
        "https://www.we-online.com/components/products/datasheet/830050510.pdf",
        "Rev19 p.2",
    ],
    "kit_catalog": [
        "https://www.we-online.com/en/components/products/DESIGN_KIT_830004",
        "830050510 dimensions",
    ],
    "AN2867": [
        "https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf",
        "Rev25 pp.13-16,29",
    ],
    "exact_AB": ["https://abracon.com/parametric/crystals/" + AB, "D2Y"],
}


def root_up(x):
    return root(x) + F(1, 10**36)


def omega(hz, hi=False):
    return 2 * (P1 if hi else P0) * hz


def motional(r, b, hi):
    need(min(r, b) > 0 and 2 * r * b < 1, "invalid motional high root")
    rad = 1 - 4 * (r * b) ** 2
    return 2 * r * b * b / (1 + (root(rad) if hi else root_up(rad)))


def witness(
    hz, cl0, cl, co, r, cm_ff, rf, diff_pp, cin_floor, supply, esr, limit, window
):
    """One fixed BVD model at nominal f, then bracket its root for the mounted CL interval."""
    need(
        0 < cl[0] <= cl[1]
        and min(hz, cl0, co, r, cm_ff, rf, diff_pp, cin_floor, supply, esr, limit) > 0,
        "witness domain",
    )
    need(type(window) is int and 1 <= window <= 500, "ppm search domain")
    w0, w1 = omega(hz), omega(hz, True)
    cm = cm_ff * F(1, 10**15)
    bl, bh = w0 * (cl0 + co) * PF, w1 * (cl0 + co) * PF
    gl, gh = motional(r, bl, False), motional(r, bh, True)
    ll = ((1 - r * gh) / bh + 1 / (w1 * cm)) / w1
    lh = ((1 - r * gl) / bl + 1 / (w0 * cm)) / w0

    def x(w, ind):
        return w * ind - 1 / (w * cm)

    for ppm in range(1, window + 1):
        wl = w0 * (1 - F(ppm, 10**6))
        wh = w1 * (1 + F(ppm, 10**6))
        # At the low-frequency bracket bound the decreasing branch residual from below.
        a = x(w1 * (1 - F(ppm, 10**6)), lh)
        b = x(w0 * (1 + F(ppm, 10**6)), ll)
        if x(wl, ll) <= r:
            break
        if (
            a / (r * r + a * a) > w1 * (1 - F(ppm, 10**6)) * (co + cl[1]) * PF
            and b / (r * r + b * b) < w0 * (1 + F(ppm, 10**6)) * (co + cl[0]) * PF
        ):
            break
    else:
        raise ValueError("unbracketed BVD resonance")
    need(x(wl, ll) > r, "wrong BVD branch")
    g0 = motional(r, wl * (co + cl[0]) * PF, False)
    g1 = motional(r, wh * (co + cl[1]) * PF, True)
    esr_at_load = g1 / (g0 * g0 + (wl * cl[0] * PF) ** 2)
    esr_approx = r * (1 + co / cl[0]) ** 2
    power_low = g0 * diff_pp**2 * 10**6 / 8
    power_high = g1 * diff_pp**2 * 10**6 / 8
    pp = diff_pp * root_up(1 + ((g1 + 1 / rf) / (wl * cin_floor * PF)) ** 2)
    # Voltage-only information permits distinct forced periodic states. No claim about MCU stability.
    need(max(esr_at_load, esr_approx, r) <= esr, "ESR outside rating")
    need(pp <= supply, "pin limit too small for witness")
    need(
        power_low > limit and power_high / 4 < limit,
        "opposite sides of drive limit not shown",
    )
    return dict(
        motional_r_ohm=float(r),
        cm_ff=float(cm_ff),
        c0_pf=float(co),
        lm_mh=[down(ll * 1000), up(lh * 1000)],
        rf_ohm=float(rf),
        rated_pf=float(cl0),
        evaluated_pf=[down(cl[0]), up(cl[1])],
        resonance_abs_ppm_up=ppm,
        exact_loaded_esr_ohm_up=up(esr_at_load),
        approx_esr_ohm_up=up(esr_approx),
        cin_pf_floor=float(cin_floor),
        sinusoidal_differential_vpp=float(diff_pp),
        each_pin_vpp_up=up(pp),
        power_uw=[down(power_low), up(power_high)],
        half_swing_power_uw_up=up(power_high / 4),
        limit_uw=float(limit),
        conclusion="VOLTAGE_ONLY_DATA_INSUFFICIENT",
        actual_oscillation=None,
    )


def output_bound(part, cl):
    # All entries interpreted as bounds on the simple BVD branch, not measured.
    h = xt.bound(dict(part, hz=MHZ8), dict(gmin_ms=10), float(cl))
    need(q(float(cl)) == cl, "inexact external load")
    return h


def coeff(h, z):
    """Power coefficient in microwatts per OSC_OUT Vpp squared, z=Cout/Cin."""
    rho = h["r"] * h["g"]
    need(z >= 0 and 0 < rho < F(1, 2), "power domain")
    lam = z / (1 + z)
    h2 = 1 / (1 - lam / (4 * (1 - rho)))
    a = (1 + z) ** 2
    b = h["k"] * h2**2
    need(a >= b > 0, "fundamental coefficient")
    return h["g"] * 10**6 * ((a - b) * 2 / P0**2 + b / 4)


def threshold(h, v):
    need(v > 0, "output voltage")

    def margin(z):
        return h["pmax"] - coeff(h, z) * v * v

    if margin(F(0)) <= 0:
        return None
    lo, hi = F(0), F(1)
    while margin(hi) > 0:
        hi *= 2
    for _ in range(48):
        mid = (lo + hi) / 2
        if margin(mid) > 0:
            lo = mid
        else:
            hi = mid
    need(lo > 0 and margin(lo) > 0 >= margin(hi), "ratio inversion")
    return lo


def ratio_upper(delta, cl, mutual):
    # delta=a-b=(CL-m)(1/z-z). For negative delta the upper bound uses minimum CL-m.
    need(cl > mutual >= 0, "mutual domain")
    y = delta / (2 * (cl if delta >= 0 else cl - mutual))
    return root_up(1 + y * y) - y


def startup(part, span, diff, m_hi, r_min, gm_min, threshold):
    """Recover sufficient small-signal intervals from separate concavity, in SI units."""
    lo, hi = span
    need(
        hi >= lo > m_hi >= 0
        and diff[0] <= diff[1]
        and min(r_min, gm_min, threshold) > 0,
        "gain domain",
    )
    dmin = F(0) if diff[0] <= 0 <= diff[1] else min(map(abs, diff))
    dmax = max(map(abs, diff))
    tmin = 2 * (lo - m_hi) + root(4 * (lo - m_hi) ** 2 + dmin**2)
    tmax = 2 * hi + root_up(4 * hi**2 + dmax**2)
    co = q(part["co"]) * PF
    scale = q(part["esr"]) * threshold
    eps = F(sum(part["ppm"]), 10**6)
    x0 = omega(MHZ8 * (1 - eps)) ** 2
    x1 = omega(MHZ8 * (1 + eps), True) ** 2
    need(0 < x0 <= x1 and co > 0 and scale > 0, "gain data")
    bounds = []
    for x, cl, k, t in product(
        [x0, x1], set([lo * PF, hi * PF]), [F(0), 1 / r_min], [tmin * PF, tmax * PF]
    ):
        # N-scale*|det|² = -A g²+B g-C at m=m_max and Co=Co_max.
        m = m_hi * PF
        A = k + scale * (k * k + x * (co + m) ** 2)
        B = x * (cl - m) * t * (1 + 2 * scale * k)
        C = k * x * t * t + scale * ((x * (co + cl) * t) ** 2 + x * (k * t) ** 2)
        g0 = gm_min / 1000
        if (B - A * g0) * g0 - C <= 0:
            return dict(covers_gmin=False, through_ms=None, certifies_startup=False)
        gmax = (B + root(B * B - 4 * A * C)) / (2 * A)
        bounds.append(gmax)
    upper = F(math.ceil(min(bounds) * 10**10) - 1, 10**7)
    need(upper > gm_min, "gain precision")
    return dict(
        covers_gmin=True,
        through_ms=float(upper),
        total_leg_pf=[down(tmin), up(tmax)],
        corners=len(bounds),
        certifies_startup=False,
    )


def screen(part, span, cap_in, cap_out, v, extra, mutual, rf, gm, ratio):
    lo, hi = span
    need(hi >= lo > mutual >= 0 and extra >= 0, "load domain")
    # extra is a conditional total differential budget for all additional uncertainty.
    d0 = cap_in[1] - cap_out[2] - extra
    d1 = cap_in[2] - cap_out[1] + extra
    z = ratio_upper(d0, hi if d0 >= 0 else lo, mutual)
    h = output_bound(part, hi)
    p = coeff(h, z) * v * v
    z0 = threshold(h, v)
    required = None
    spare = None
    if z0 is not None:
        required = (hi if z0 <= 1 else lo - mutual) * (1 / z0 - z0)
        spare = cap_in[1] - cap_out[2] - required
    # Only an inverse nominal condition, neither a board extraction nor a geometry claim.
    nominal = q(part["cl"])
    a, b = cap_in[0], cap_out[0]
    common = nominal - (a + b) / 2 + root(nominal**2 + (a - b) ** 2 / 4)
    return dict(
        projected_cl_pf=[down(lo), up(hi)],
        required_nominal_common_per_leg_pf_at_zero_mutual=[
            down(common),
            up(common + F(1, 10**36)),
        ],
        trial_difference_pf=[down(d0), up(d1)],
        max_b_over_a_up=up(z),
        single_output_vpp_down=down(root(h["pmax"] / coeff(h, z))),
        symmetric_vpp_down=down(root(h["pmax"] / coeff(h, F(1)))),
        previous_dual_pin_vpp_down=xt.symmetric_limit(h),
        symmetric_pressure_uw_up=up(coeff(h, F(1)) * v * v),
        stress_uw_up=up(p),
        headroom_uw_down=down(h["pmax"] - p),
        ratio_ceiling_down=None if z0 is None else down(z0),
        minimum_difference_pf_up=None if required is None else up(required),
        extra_differential_pf_down=None if spare is None else down(spare),
        small_signal=startup(part, span, (d0, d1), mutual, rf, gm, ratio),
        drive_proven=False,
        mounted_startup=None,
    )


def inventory(lib):
    ext = lib / "timing" / "shunts.json"
    need(svc.sha(ext) == EXT_SHA, "unreviewed shunt extension")
    data = svc.read(ext)
    base = lib / "hse" / "parts.json"
    need(svc.sha(base) == data["rated"]["hse_sha256"], "unreviewed HSE library")
    parts = svc.read(base)["parts"] | data["parts"]
    need(parts[AB]["series_sha256"] == xt.PAGES[AB][1], "ABM7 source")
    return parts


def capacitor(name, parts):
    if name == MU:
        return (F(8), F(79, 10), F(81, 10))
    p = parts[name]["parameters"]
    c = q(p["c_f"]) * 10**12
    t = q(p["tolerance_pct"]) / 100
    need(p["dielectric"] == "C0G" and 5 <= c <= 20 and 0 < t < 1, "C0G shunt")
    return c, c * (1 - t), c * (1 + t)


def fixed_center(board, osc, old_shunts):
    # Rectangular catalog envelope stress. Suppress replaced shunts to expose other collisions.
    result = {}
    for side, width, height in [("wide", 12400, 4700), ("tall", 4700, 12400)]:
        overlaps = {}
        for p in board["parts"]:
            if (
                p["id"] == osc["id"]
                or p["id"] in old_shunts
                or p["bottom"] != osc["bottom"]
            ):
                continue
            body = p["package"]["body"]
            need(p["rot"] % 90 == 0, "axial body rotation")
            if p["rot"] % 180:
                body = body[::-1]
            distance = [
                (x + y) / 2 - abs(a - b)
                for x, y, a, b in zip(
                    (width, height), body, osc["at"], p["at"], strict=True
                )
            ]
            if min(distance) > 0:
                overlaps[p["id"]] = min(distance)
        result[side] = dict(envelope_um=[width, height], overlap_escape_um=overlaps)
    return dict(
        catalog=KIT,
        replaced_shunts_excluded=True,
        center_from=osc["id"],
        options=result,
        new_layout_feasible=None,
        assembly_credit=False,
    )


def audit(package, receipt):
    need(type(receipt) is str and len(receipt) == 64, "trusted receipt required")
    current = prior.replay.current_inputs(package, receipt)
    pkt = svc.load(package)
    need(pkt["identity"] == current["identity"], "package changed")
    src = pkt["source"]
    t = src["timing"]
    c = t["contract"]
    bind = c["fitted_proof"]["binding"]
    parts = inventory(svc.LIB)
    gm = q(t["startup_at_rated_load"]["gm_min_ma_v"])
    ratio = q(t["startup_at_rated_load"]["threshold"])
    hw = prior.RESONATORS[AB]
    v = q(bind["rail_v"][1])
    need(
        bind["crystal"] == c["crystal"] == AB
        and bind["controller"] == xt.F072
        and bind["hse_hz"] == MHZ8
        and gm == 10
        and ratio == 5
        and t["evidence"]["device"]["sha256"] == xt.PAGES[xt.F072][1]
        and t["drive"]["esr_max_ohm"] == hw["esr"]
        and t["drive"]["max_uw"] == hw["dl"],
        "source scope changed",
    )
    nets = t["copper"]["nets"]
    board = src["board"]
    osc = svc.one(p for p in board["parts"] if p["mpn"] == AB)
    need(
        set(nets) == set(osc["bind"].values()) and len(set(nets)) == 2, "crystal nodes"
    )
    fitted = {}
    for name, net in zip(t["conditions"]["refs"], nets, strict=True):
        sh = svc.one(p for p in board["parts"] if p["id"] == name)
        need(
            set(sh["bind"].values()) == {net, board["ground"]}
            and sh["mpn"] == t["selected"]["mpn"],
            "shunt binding",
        )
        fitted[net] = dict(ref=name, mpn=sh["mpn"])
    need(len(fitted) == 2, "two shunts")
    mounted = tuple(map(q, t["selected"]["corner_pf"]))
    need(
        current["receipt_pinned"]
        and t["selected"]["mpn"] == bind["shunt"]
        and tuple(map(q, current["conditional_load_pf"])) == mounted,
        "receipt, fitted shunt or projection",
    )
    cl = q(hw["cl"])
    rf = F(200000)
    stress = dict(v=v, extra=F(2), mutual=F(3), rf=rf, gm=gm, ratio=ratio)
    as_built = capacitor(t["selected"]["mpn"], parts)

    def case(part, clspan, a, b):
        return dict(
            crystal=part,
            cin=a,
            cout=b,
            screen=screen(
                PROFILES[part],
                clspan,
                capacitor(a, parts),
                capacitor(b, parts),
                **stress,
            ),
            fitted=False,
            credit=False,
        )

    nominal = (q(prior.RESONATORS[WE]["cl"]),) * 2
    evidence = [
        witness(
            F(MHZ8),
            cl,
            pair,
            q(hw["co"]),
            F(50),
            F(10),
            rf,
            F(16, 5),
            F(5),
            v,
            q(hw["esr"]),
            q(hw["dl"]),
            sum(hw["ppm"]),
        )
        for pair in ((cl, cl), mounted)
    ]
    return dict(
        schema="PierceScope/1",
        status="SCREEN_ONLY",
        identity=pkt["identity"],
        m06=current["oscillator"],
        fitted=dict(
            controller=bind["controller"],
            crystal=AB,
            ref=osc["id"],
            shunts=fitted,
            rail_v=bind["rail_v"],
            rated_equal=t["startup_at_rated_load"],
            drive=t["drive"],
            model=screen(hw, mounted, as_built, as_built, **stress),
            counterexamples=evidence,
        ),
        gain_diagnostic=dict(
            a_pf=30,
            b_pf=30,
            m_pf=3,
            gm_ms=[10, 40],
            negative_resistance_over_rm=[
                round(direct_ratio(MHZ8, 50, 7, 30, 30, 3, 200000, gm), 6)
                for gm in [10, 40]
            ],
            same_as="counterexample at nominal CL",
            credited=False,
        ),
        alternatives=[
            case(WE, nominal, IN13, MU),
            case(WE, nominal, IN18, OUT12),
            case(KIT, (q(PROFILES[KIT]["cl"]),) * 2, IN18, MU),
        ],
        fixed_center=fixed_center(board, osc, t["conditions"]["refs"]),
        assumptions=dict(
            output_pressure_vpp=float(v),
            differential_extra_pf=float(stress["extra"]),
            mutual_ceiling_pf=float(stress["mutual"]),
            feedback_floor_ohm=float(rf),
            nominal_crystal_profiles=PROFILES,
            exclusions=[
                "installed capacitance and PVT",
                "amplifier dynamics, slew and start transient",
                "other modes, harmonic loss, routing, supply and grounding",
                "reroute and manufacturing verification",
            ],
        ),
        sources=REFERENCES
        | {k: prior.SOURCES[k] for k in (xt.F072, AB, WE)}
        | {MU: [MU_SOURCE, "pp2-3,5 July 22 2025"]}
        | {
            k: [parts[k]["source"], parts[k]["source_sha256"]]
            for k in dict.fromkeys((t["selected"]["mpn"], IN13, IN18, OUT12))
        },
        alternative_installed=False,
        selected=None,
        hardware=False,
        acceptance_credit=False,
    )


def direct_ratio(hz, r, co, a, b, m, rf, gms):
    # Complex KCL check independent of the expanded quadratic for the gain certificate.
    w = 2j * math.pi * hz * 1e-12
    bridge = 1 / rf + w * (co + m)
    g = gms * 1e-3
    return (
        -(
            (g + w * (a + b))
            / ((w * a + bridge) * (w * b + bridge) + bridge * (g - bridge))
        ).real
        / r
    )


def numeric_controls():
    spectral = 0
    gain = 0
    for name, part in PROFILES.items():
        cl = part["cl"]
        span = (F(cl),) * 2
        r = part["esr"]
        h = output_bound(part, F(cl))
        cert = startup(part, span, (F(-10), F(10)), F(3), F(200000), F(10), F(5))
        need(cert["covers_gmin"], "gain coverage")
        for co, m, diff in product([0, 2, 7], [0, 1.5, 3], [-10, 0, 8, 10]):
            c = cl - m
            a = c + math.hypot(c, diff / 2) + diff / 2
            b = a - diff
            w = 2 * math.pi * MHZ8
            B = w * (co + cl) * 1e-12
            x = (1 + math.sqrt(1 - 4 * r * r * B * B)) / (2 * B)
            for rf, g in product([2e5, 1e9], [10, 12, cert["through_ms"]]):
                value = direct_ratio(MHZ8, r, co, a, b, m, rf, g)
                need(value > 5, "gain corner")
                gain += 1
            # Independent series current at odd components of a unit-Vpp square output.
            for cm in [1e-14, 1e-10]:
                L = (x + 1 / (w * cm)) / w
                p = 0.0
                for n in range(1, 128, 2):
                    wn = w * n
                    Ym = 1 / (r + 1j * (wn * L - 1 / (wn * cm)))
                    Y = Ym + 1j * wn * (co + m) * 1e-12 + 1 / 200000
                    D = 1j * wn * a * 1e-12 / (Y + 1j * wn * a * 1e-12)
                    p += 2 * abs(D * Ym) ** 2 * r * 1e6 / (math.pi * n) ** 2
                need(p <= float(coeff(h, q(b / a))), "harmonic bound")
                spectral += 1
    return dict(spectral=spectral, gain=gain)


def controls(report):
    def rejects(fn):
        try:
            fn()
        except ValueError:
            return
        raise ValueError("counterexample accepted")

    power = prior.RESONATORS[AB]
    nominal = (F(power["cl"]),) * 2
    args = [
        F(MHZ8),
        nominal[0],
        nominal,
        F(7),
        F(50),
        F(10),
        F(200000),
        F(16, 5),
        F(5),
        F(3399, 1000),
        F(100),
        F(100),
        55,
    ]
    cases = [
        (2, (F(19), F(18))),
        (3, F(0)),
        (4, F(100)),
        (5, F(0)),
        (6, F(0)),
        (7, F(3)),
        (9, F(33, 10)),
        (10, F(95)),
        (11, F(110)),
        (12, 0),
    ]
    for i, val in cases:
        trial = list(args)
        trial[i] = val
        rejects(lambda: witness(*trial))
    fitted = report["fitted"]
    ctrl = report["alternatives"][0]
    altered = deepcopy(report)
    altered["acceptance_credit"] = True
    rejects(lambda: svc.same(report, altered, "credit forged"))
    altered = deepcopy(report)
    altered["fitted"]["counterexamples"][1]["power_uw"][0] = 0
    rejects(lambda: svc.same(report, altered, "PVT forged"))
    altered = deepcopy(report)
    altered["alternatives"][0]["fitted"] = True
    rejects(lambda: svc.same(report, altered, "swap forged"))
    inventory_local = inventory(svc.LIB)
    alt = prior.RESONATORS[WE]
    test = screen(
        alt,
        (F(alt["cl"]),) * 2,
        capacitor(ctrl["cout"], inventory_local),
        capacitor(ctrl["cin"], inventory_local),
        q(fitted["rail_v"][1]),
        F(2),
        F(3),
        F(200000),
        F(10),
        F(5),
    )
    need(
        test["headroom_uw_down"] < 0 < ctrl["screen"]["headroom_uw_down"],
        "reversal sensitivity",
    )
    rejects(lambda: ratio_upper(F(1), F(3), F(3)))
    need(
        direct_ratio(MHZ8, 50, 7, 30, 30, 3, 200000, 40)
        < 5
        < direct_ratio(MHZ8, 50, 7, 30, 30, 3, 200000, 10),
        "gain monotonicity trap",
    )
    return dict(
        **numeric_controls(),
        rejections=len(cases) + 4,
        reversed_uw=test["stress_uw_up"],
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--expect-receipt", required=True)
    ap.add_argument("--self-test", action="store_true")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--verify", type=Path)
    a = ap.parse_args()
    result = audit(a.package, a.expect_receipt)
    if a.self_test:
        print(json.dumps(controls(result), sort_keys=True))
    if a.verify:
        svc.same(result, svc.read(a.verify), "evidence changed")
    if a.out:
        need(
            not a.out.resolve().is_relative_to(a.package.resolve()),
            "package is read-only",
        )
        a.out.write_bytes(
            (
                json.dumps(
                    result,
                    sort_keys=True,
                    ensure_ascii=False,
                    allow_nan=False,
                    indent=2,
                )
                + "\n"
            ).encode()
        )
    print(
        json.dumps(
            dict(
                status=result["status"],
                identity=result["identity"]["revision"],
                m06=result["m06"]["status"],
                acceptance_credit=result["acceptance_credit"],
            )
        )
    )


if __name__ == "__main__":
    main()
