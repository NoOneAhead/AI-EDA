"""Independent conditional power/drive trade-off for an external quartz amplifier."""

from cmath import phase
from fractions import Fraction as Q
from math import ceil, degrees, isqrt, pi
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_bypass_058 as by  # noqa: E402
import clock_replay_057 as rp  # noqa: E402
import clock_service_056 as svc  # noqa: E402
import xtal_envelope_057 as cards  # noqa: E402

need, num = svc.need, by.num
TI = "SN74LVC1GX04DBVR"
REF = dict(
    url="https://www.ti.com/lit/ds/symlink/sn74lvc1gx04.pdf",
    locator="SCES581D pp.3-7,9-13 and ordering addendum",
    sha256="a709148739c730c957ec01e2739f3d5cbf0de1c48605473af78d21b0459d049f",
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
R = tuple(i * j for i in (100, 1000, 10000) for j in E24)
RF = 2200000
CI = 7  # pF, typical only, 3.3 V and 25 C at rail bias
V = Q("3.3")
X = Q("5.5")
F = 8_000_000
D = Q("0.99") * (1 - Q(55, 10000))
U = Q("1.01") * (1 + Q(55, 10000))


def up(x):
    return ceil(x * 10**6) / 10**6


def sq_rational(x, n):
    """Upper decimal, exact rounding for rational square roots."""
    need(x >= 0 and type(x) is Q, "rational radicand")
    k = isqrt(int(x * n * n))
    return Q(k + int(Q(k * k, n * n) < x), n)


def sq_up(x):
    return float(sq_rational(x, 10**6))


def budget(x, y, ri, rs):
    """Dissipative passive island. Each active side is separated by a resistor.
    Voltage extremes are upstream requirements, not generated waveform claims.
    """
    x, y, ri, rs = map(num, (x, y, ri, rs))
    need(min(x, y, ri, rs) > 0, "unprotected or invalid port")
    return (x * x / ri + y * y / rs) / 16


def bypass_leak_w(ci_pf, slew_v_ns, r):
    ci, s, r = map(num, (ci_pf, slew_v_ns, r))
    need(ci >= 0 and s >= 0 and r > 0, "bypass branch")
    return r * (ci * s / 1000) ** 2 / 4


def slope_limit(v, hz):
    """Minimum mean square V/ns for two 25-75% traversals, <=10 ns/V."""
    v, hz = map(num, (v, hz))
    need(min(v, hz) > 0, "slew domain")
    return v * hz / 10**10


def ceiling(p, x, y, v, rf, hz):
    """Universal restriction for all positive resistor pairs meeting budget().
    Volt, watt, ohm, hertz. Inputs to X1 beyond its capacitor are excluded here.
    """
    p, x, y, v, rf, hz = map(num, (p, x, y, v, rf, hz))
    need(min(p, x, rf, v) > 0 and v <= y, "slope domain")
    slope2 = slope_limit(v, hz)
    # u=1/Ri, t=1/Rs. AM-GM on x²u + y²(t+1/Rf) <= 16P+y²/Rf.
    # RF admittance at X1 only tightens the AC norm of (I_C + X1/RF).
    b = v * (16 * p + y * y / rf) / (8 * y)
    d = v / (2 * rf)
    imax = b / x + d
    cap2 = imax**2 * 10**6 / slope2
    # If an independent X1 span guarantee is supplied, what is the largest
    # span which this necessary inequality would still allow at typical CI?
    iminsq = CI * CI * slope2 / 10**6
    need(iminsq > d * d, "RF dominates input")
    threshold = (b * d + b * sq_rational(iminsq, 10**12)) / (iminsq - d * d)
    need(threshold > 0 and (b / threshold + d) ** 2 <= iminsq, "threshold rounding")
    return dict(
        max_input_cap_pf_up=sq_up(cap2),
        max_input_current_ma_up=up(1000 * imax),
        min_slew_rms_squared_v2_ns2=slope2,
        cap_limit_squared_pf2=[cap2.numerator, cap2.denominator],
        typical_cap_excluded=CI**2 > cap2,
        needed_x1_span_upper_bound_v_up=up(threshold),
    )


def choose(p, x, y, rf, factor):
    """Keep the E24 example with greatest u(t+1/Rf), ties by smaller Ri.
    It minimises the penalty for driving the input capacitive branch in this bound.
    """
    need(factor in (1, 4), "window factor")
    best = None
    count = 0
    for i in R:
        for s in R:
            power = budget(x, y, i * D, s * D) * factor
            if power > p:
                continue
            count += 1
            key = ((1 / (s * D) + 1 / rf) / (i * D), -i, -s)
            if best is None or key > best[0]:
                best = (key, i, s, power)
    need(best is not None, "no E24 pair")
    key, i, s, power = best
    rms2 = 4 * (p - power) / ((i + s) * U) * 10**6
    return dict(
        e24_pairs=len(R) ** 2,
        power_feasible_pairs=count,
        ri_ohm=i,
        rs_ohm=s,
        rf_ohm=RF,
        steady_uw_up=up(power * 10**6 / factor),
        empty_start_window_uw_up=up(power * 4 * 10**6 / factor),
        common_cb_pf_slew_v_ns_floor=(
            isqrt(int(rms2 * 10**12)) / 10**6 if factor == 1 else None
        ),
    )


def single(p, x, y, rf, factor, required_rms_ua=0):
    """Figure 5 connectivity, no Ri. Remaining budget for unknown injection.
    Covers all extra current at X1 not part of the passive island or Rf.
    """
    need(
        factor in (1, 4) and min(p, x, y, rf) > 0 and required_rms_ua >= 0,
        "one-port domain",
    )
    u = x / 2 if factor == 1 else x
    for s in R:
        watts = y * y * (1 / (s * D) + 1 / rf) * factor / 16
        if watts + u * required_rms_ua / 10**6 <= p:
            cap = (p - watts) / u
            return dict(
                ri_ohm=0,
                conditional_required_current_ua=required_rms_ua,
                rs_ohm=s,
                rf_ohm=RF,
                protected_ports_uw_up=up(watts * 10**6),
                extra_x1_rms_ua_floor=int(cap * 10**12) / 10**6,
                available_current_from_vendor_ua=None,
            )
    raise ValueError("no single E24")


def inverse(ri, rs, rf, ci, ca, cb, hz, c0, cl, esr, m):
    """Analytic loaded-gain inversion. Reference only, not an oscillator proof.
    I=1 A enters QA, leaves QB. X2=-A*X1 and X1 is loaded by Ci and Rf.
    """
    need(
        min(rs, rf, ci, ca, cb, hz, cl, esr, m) > 0 and min(ri, c0) >= 0,
        "phasor values",
    )
    z = 2j * pi * hz * 1e-12
    target = -m * esr + 1 / (z * (c0 + cl))
    # Z_m = 1/(Y_amp + j*w*C0) with the motional branch removed.
    y = 1 / target - z * c0
    d = 1 + ri * (z * ci + 1 / rf)
    e = ri / rf
    a = z * ca * d + z * ci + 1 / rf
    b = z * ca * e + 1 / rf
    h = z * cb + 1 / rs
    A = (a * h - y * (a + d * h)) / (y * (b + e * h + 1 / rs) - b * h)
    return A, target


def nodal(ri, rs, rf, ci, ca, cb, hz, c0, A):
    """Independent forward check by complex nodal elimination, C0 retained."""
    z = 2j * pi * hz * 1e-12
    a, b = 1 / ri if ri else 0, 1 / rs
    M = [
        [a + z * (ca + c0), -z * c0, -a, 1],
        [-z * c0, b + z * (cb + c0), A * b, -1],
        [-a, 0, a + z * ci + (1 + A) / rf, 0],
    ]
    if not ri:
        M[0] = [z * (ca + c0 + ci) + (1 + A) / rf, -z * c0, 0, 1]
        M[2] = [-1, 0, 1, 0]
    for k in range(3):
        pivot = max(range(k, 3), key=lambda i: abs(M[i][k]))
        M[pivot], M[k] = M[k], M[pivot]
        need(abs(M[k][k]) > 1e-15, "singular port")
        M[k] = [v / M[k][k] for v in M[k]]
        for j in range(3):
            if j != k:
                M[j] = [v - M[j][k] * w for v, w in zip(M[j], M[k])]
    return M[0][-1] - M[1][-1]


def gain_example(quartz, trial):
    # Test admittances, not a claim about fitted C12/C13 or PCB parasitics.
    ca, cb = 3.3, 18
    args = (trial["ri_ohm"], trial["rs_ohm"], RF, CI, ca, cb, F, quartz["co"])
    rows = []
    for m in (1, 6):
        A, target = inverse(*args, quartz["cl"], quartz["esr"], m)
        zm = nodal(*args, A)
        err = abs(zm - target)
        need(err < 1e-7, "inverse/nodal mismatch")
        rows.append(
            dict(
                esr_multiple=m,
                required_gain=round(abs(A), 8),
                required_phase_deg=round(degrees(phase(A)), 8),
                target_ohm=[round(target.real, 8), round(target.imag, 8)],
                numerical_residual_below_ohm=1e-7,
            )
        )
    return dict(
        qa_shunt_pf=ca,
        qb_shunt_pf=cb,
        ci_pf=CI,
        c0_pf=quartz["co"],
        cl_pf=quartz["cl"],
        esr_ohm=quartz["esr"],
        hz=F,
        points=rows,
    )


def evaluate(quartz, rail):
    lo, y = by.bounds(rail)
    need(
        0 < lo <= V <= y <= X
        and quartz["hz"] == F
        and min(quartz[k] for k in ("cl", "dl", "esr")) > 0,
        "domain",
    )
    p = num(quartz["dl"]) / 10**6
    rf = RF * D
    rows = {}
    for factor, name in [(1, "periodic"), (4, "empty_start")]:
        trial = choose(p, X, y, rf, factor)
        direct = single(p, X, y, rf, factor, 5)
        rows[name] = dict(
            example=trial,
            all_positive_R_necessary=ceiling(p / factor, X, y, V, rf, F),
            conditional_gain=gain_example(quartz, trial),
            direct_x1=dict(
                no_extra_injection=single(p, X, y, rf, factor),
                extended_5ua_sensitivity=direct,
                conditional_gain=gain_example(quartz, direct),
            ),
        )
    ppm = sum(map(num, quartz["ppm"]))
    hz = [F * (1 - ppm / 10**6), F * (1 + ppm / 10**6)]
    return dict(
        rating=quartz,
        stress_ppm=ppm,
        rated_load_stress_hz=hz,
        ideal_equal_duty_stress=by.pulse_budget(hz, [Q(1, 2)] * 2),
        installed=False,
        guaranteed_oscillator_hz=None,
        guaranteed_drive_uw=None,
        startup=None,
        **rows,
    )


def sources(ti_pdf):
    refs = by.references(by.REF_FILE)
    info = cards.checked_cards(svc.read(cards.CARD_PATH))
    out = {n: refs[n] for n in ("F072", "RCC", by.RAL)}
    quartz = info["crystals"].copy()
    out.update({n: info["evidence"][n] for n in quartz})
    h = by.QUARTZ[by.RAL]
    quartz[by.RAL] = dict(
        cl=h["cl_pf"],
        co=h["c0_max_pf"],
        esr=h["esr_max_ohm"],
        dl=h["drive_rating_uw"],
        hz=h["hz"],
        ppm=[h["initial_ppm"], h["stability_ppm"], h["aging_ppm"]],
        temperature_c=h["ambient_c"],
        aging_scope="One year pressure, per-year rating",
    )
    need(
        quartz[by.RAL]
        == dict(
            cl=8,
            co=5,
            esr=100,
            dl=500,
            hz=F,
            ppm=[50, 150, 2],
            temperature_c=[-40, 150],
            aging_scope="One year pressure, per-year rating",
        ),
        "H130SA identity",
    )
    if ti_pdf is not None:
        need(svc.sha(ti_pdf) == REF["sha256"], "unreviewed TI reference")
    out[TI] = REF
    out["CRCW0805"] = dict(
        url=svc.VENDOR, sha256=svc.VENDOR_SHA, locator="20035 pp.1-3 F/K"
    )
    return quartz, out


def generate(package, receipt, ti_pdf=None):
    need(type(receipt) is str and len(receipt) == 64, "receipt required")
    base = rp.current_inputs(package, receipt)
    src = svc.read(package / "source.json")
    scope = by.baseline(src, base)
    quartz, refs = sources(ti_pdf)
    need(
        scope["original_crystal"][1] == cards.AB
        and scope["ambient_c"] == [0, 75]
        and scope["pll_x"] == 4
        and scope["hz"] == F
        and scope["gain_strictly_above"] == 5
        and base["hardware"]["measured"] is False,
        "unsupported clock setup",
    )
    rail = scope["rail_target_v"]
    lo, hi = by.bounds(rail)
    need(
        lo >= 3
        and hi <= Q("3.6")
        and all(
            by.contains(q["temperature_c"], scope["ambient_c"]) for q in quartz.values()
        ),
        "scope",
    )
    choices = {name: evaluate(part, rail) for name, part in quartz.items()}
    stress = by.service_stress(
        package,
        base["identity"],
        [
            dict(quartz=name, exclusions=[], stress_ppm=float(result["stress_ppm"]))
            for name, result in choices.items()
        ],
    )
    need(
        svc.sha(package / "source.json") == base["identity"]["source_sha256"]
        and rp.current_inputs(package, receipt) == base,
        "package changed",
    )
    return by.plain(
        dict(
            schema="ClockGuard/1",
            identity=base["identity"],
            scope=scope,
            installed=dict(
                m06=base["oscillator"], m07=base["service"], hardware=base["hardware"]
            ),
            references=refs,
            ti_raw_checked=ti_pdf is not None,
            methods={
                p.name: svc.sha(p)
                for p in map(
                    Path,
                    (__file__, by.__file__, rp.__file__, cards.__file__, svc.__file__),
                )
            },
            proposal=dict(
                driver=TI,
                installed=False,
                hse_mode="external bypass required",
                pins={
                    "1": "NC",
                    "2": scope["ground"],
                    "3": "X1",
                    "4": "X2",
                    "5": scope["rail"],
                    "6": scope["osc_in"],
                },
                disconnect=scope["osc_out"],
                links=dict(
                    Rf=["X1", "X2"],
                    Ri=["X1", "QA"],
                    Rs=["X2", "QB"],
                    quartz=["QA", "QB"],
                    Ca=["QA", scope["ground"]],
                    Cb=["QB", scope["ground"]],
                ),
                resistor_factors=[D, U],
                searched_resistors_ohm=list(R),
                input_voltage_required_v=[0, X],
                output_voltage_required_v=[0, hi],
                ti_transition_test_v=V,
                ci_typ_pf=CI,
                dc_levels_only_with_X1_at_GND_or_5V5_100ua=by.levels(
                    rail, lo - Q(1, 10), Q(1, 10), "ST"
                ),
                conditions=[
                    "Two nonnegative bounded driver voltages, constant positive resistors, no unguarded energy paths.",
                    "Linear passive RLC island. AC periodic balance or finite zero-energy start average. No peak guarantee.",
                    "Direct X1 merges QA with X1. Its 5 uA input-current extension to all analog operating points is sensitivity only.",
                    "Extra slope restriction assumes purely capacitive X1 with two logic-level traversals <=10 ns/V at 3.3 V and 8 MHz.",
                    "Nominal admittance inverse is a test at fixed C0, CI and assumed reactive tuning, not ST gm margin or a startup proof.",
                    "Bypass pulse stress assumes ideal 50% duty and zero period/crossing error. DC data needs rail input.",
                    "M07 stress holds existing pulls, bus, copper and counters fixed. Rated ppm is not mounted frequency.",
                ],
                needs=[
                    "PVT amplitude and slew, feedthrough bounds, analog X1 admittance",
                    "loaded complex gain, startup and mode selection, sustained amplitude, motional parameters",
                    "Y levels and timing under oscillator bias, actual VDD and receiver load",
                    "new placement, decoupling, clock return, DRC, HSE wiring, system current and thermal checks",
                ],
                conditional_options=choices,
                active_controller_fixed_geometry=stress,
            ),
        )
    )


def verify(package, receipt, stored, ti_pdf=None):
    result = generate(package, receipt, ti_pdf)
    rp.same(result, stored, "clock guard report mismatch")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    parser.add_argument("--driver-pdf", type=Path)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--verify", type=Path)
    opts.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.verify:
        verify(
            args.package, args.expect_receipt, svc.read(args.verify), args.driver_pdf
        )
        return
    report = generate(args.package, args.expect_receipt, args.driver_pdf)
    if not args.out:
        print(rp.canonical(report).decode("utf8"))
    else:
        need(
            not args.out.resolve().is_relative_to(args.package.resolve()),
            "package output",
        )
        with args.out.open("xb") as fp:
            fp.write(rp.canonical(report) + b"\n")


if __name__ == "__main__":
    main()
