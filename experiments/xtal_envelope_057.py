"""Source-bound M06 interval screening, not installed proof or a new gate."""

import argparse
import json
import math
import re
from copy import deepcopy
from fractions import Fraction as R
from pathlib import Path
from hashlib import sha256
from clock_feedback_053 import need, packet, sha, read
from clock_fitted_055 import audit
from xtal_slot_057 import analyze, check_motion

F072 = "STM32F072C8T6"
ALC = "S32K311"
AB = "ABM7-8.000MHZ-D2Y-T"
R12 = "H130B-8.000-12-2030-EXT-TR"
R18 = "AS-8.000-18-EXT-SMD-TR"
RALTRON = "https://www.raltron.com/webproducts/specs/CRYSTAL/"
PAGES = {
    F072: (
        "f0.pdf",
        "b01391f094699aeb6a4d952b587c06d13a81a0d300161342efa0534f6695ef08",
        "https://www.st.com/resource/en/datasheet/stm32f072c8.pdf",
        [1, 68],
    ),
    AB: (
        "ABM7.pdf",
        "315f0b06ceae950f16f99ab592bcb3e478438db5ed367571fbcb0be836f4fcd3",
        "https://abracon.com/Resonators/ABM7.pdf",
        [1, 2],
    ),
    ALC: (
        "S32K3xx.pdf",
        "671598c1f699b14ac1b707d245bd209e913a7a1a6b4c78129abb9acff848ca8d",
        "https://www.nxp.com/docs/en/data-sheet/S32K3xx.pdf",
        [1, 4, 32, 99, 100, 101],
    ),
    R12: (
        "H130B.pdf",
        "e9eee8b8044463933ccb9b930310ee51b7aec7902f99a6f2cf28a5365e067d55",
        RALTRON + R12 + ".pdf",
        [1],
    ),
    R18: (
        "AS.pdf",
        "bddf8a7cf2798f6e7d5bba5cb3efbb9a865220ad3c9eb8dc7fa4ba5611a753a6",
        RALTRON + R18 + ".pdf",
        [1],
    ),
}


def scalar(t, s):
    m = re.findall(s, t)
    need(len(m) == 1, "ambiguous manufacturer cell " + s)
    return float(m[0])


def sources(folder, st):
    import fitz

    evidence = {}
    text = {}
    for tag, (name, h, url, pp) in PAGES.items():
        file = st if tag == F072 else folder / name
        need(sha(file) == h, "datasheet digest " + tag)
        with fitz.open(file) as pdf:
            text[tag] = " ".join(" ".join(pdf[i - 1].get_text().split()) for i in pp)
        evidence[tag] = dict(sha256=h, url=url, pages=pp)
    f = text[F072]
    a = text[ALC]
    b = text[AB]
    need(
        "DS9826 Rev 6" in f
        and "Guaranteed by design" in f
        and "Table 39." in f
        and "Oscillator frequency - 4 8 32 MHz" in f,
        "ST domain",
    )
    need(
        "S32K311" in a
        and "Rev. 14" in a
        and "48-pin LQFP" in a
        and "gmXOSC > 5 * gm_crit" in a
        and "EXTAL pin in crystal oscillator mode (ALC enabled)" in a
        and "8 — 40 MHz" in a
        and "Ambient temperature range: -40 °C to 125 °C" in a,
        "FXOSC domain",
    )
    mcu = {
        F072: dict(
            gmin_ms=scalar(f, r"transconductance Startup (\d+) - - mA/V"),
            gmax_ms=None,
            rf_typ_kohm=scalar(f, r"Feedback resistor - - (\d+) - k"),
            input_vpp_max=None,
            domain_mhz=[4, 32],
            scope="Table 39 startup, not large signal",
        ),
        ALC: dict(
            gmin_ms=scalar(a, r"Amplifier Transconductance ([\d.]+) 14.04"),
            gmax_ms=scalar(a, r"Transconductance 9.7 14.04 ([\d.]+) mA/V"),
            input_vpp_max=scalar(
                a, r"crystal oscillator mode \(ALC enabled\) 0.3 — ([\d.]+) V"
            ),
            domain_mhz=[8, 40],
            scope="Table 45 and Figure 46. ALC enabled, only maximum specified gain condition, EXTAL input only, no firmware or pin assignment.",
        ),
    }
    need(
        "D: -40°C ~ +85°C" in b
        and "2: ± 20 ppm" in b
        and "Y: ± 30 ppm" in b
        and "Aging@25°C±3°C ±5 ppm First year" in b,
        "ABM7 options",
    )
    xtals = {
        AB: dict(
            hz=8000000,
            esr=scalar(b, r"8.000-9.999 (\d+) 10.000"),
            cl=scalar(b, r"\(CL\) (\d+) pF"),
            co=scalar(b, r"\(C0\) (\d+) pF"),
            dl=scalar(b, r"Drive Level 10 (\d+) µW"),
            temperature_c=[-40, 85],
            ppm=[20, 30, 5],
            aging_scope="First year only at 25 +/-3 C",
        )
    }
    for part in [R12, R18]:
        s = text[part]
        need(
            part in s
            and "8.000 MHz" in s
            and "OSCILLATION Fundamental" in s
            and "OPERATING TEMPERATURE RANGE -40°C to +85°C" in s,
            "RALT identity",
        )
        xtals[part] = dict(
            hz=8000000,
            esr=scalar(s, r"SERIES RESISTANCE (\d+) . max"),
            cl=scalar(s, r"LOAD CAPACITANCE (\d+) pF"),
            co=scalar(s, r"SHUNT CAPACITANCE (\d+) pF"),
            dl=scalar(s, r"DRIVE LEVEL (\d+) µW max"),
            temperature_c=[-40, 85],
            ppm=[
                scalar(s, pattern)
                for pattern in (
                    r"TOLERANCE AT 25°C ±(\d+) ppm max",
                    r"OVER TEMPERATURE ±(\d+) ppm max",
                    r"AGING ±(\d+) ppm first year max",
                )
            ],
            aging_scope="First year maximum, no separate test temperature stated",
        )
    return dict(evidence=evidence, devices=mcu, crystals=xtals)


def q(x):
    need(type(x) in (int, float) and math.isfinite(x), "real scalar")
    return R(str(x))


def down(x):
    return float(x * 10**7 // 1) / 10**7


def up(x):
    return -down(-x)


def root_floor(x):
    need(x >= 0, "unreal bound")
    n = 10**36
    return R(math.isqrt(x.numerator * n * n // x.denominator), n)


PI0 = R(3141592653589793238462643, 10**24)
PI1 = PI0 + R(1, 10**24)


def bound(crystal, device, load_hi, *, series=0):
    """Upper f, C0, Rm, load. Single motional RLC only. Nominal-load startup is a separate condition."""
    r, co, pmax, cl, rs = [
        q(z) for z in [crystal["esr"], crystal["co"], crystal["dl"], load_hi, series]
    ]
    need(min(r, pmax, cl) > 0 and co >= 0 and rs >= 0, "resonator domain")
    f = q(crystal["hz"]) * (1 + sum(q(x) for x in crystal["ppm"]) / 10**6)
    need(f > 0, "frequency")
    b = 2 * PI1 * f * (cl + co) / 10**12
    disc = 1 - 4 * (r * b) ** 2
    need(disc > 0, "high-reactance branch required")
    g = 2 * r * b * b / (1 + root_floor(disc))
    need(0 < r * g < R(1, 2), "resistive branch excluded")
    k = 1 / (4 - 3 * r * g)
    gm = q(device["gmin_ms"]) / 1000
    need(gm > 0, "transconductance")
    # Datasheet gmcrit and conservative alternate when the tabulated resistance bounds Rm.
    start = gm / (4 * (r + rs) * b**2)
    return dict(g=g, k=k, f=f, cl=cl, r=r, b=b, pmax=pmax, co=co, start=start)


def power(h, input_vpp, output_vpp=None, cap_ratio=1):
    """q=Cin/Cout, Vpp at oscillator terminals. Peak-to-peak (not peak, RMS or differential)."""
    x, z = q(input_vpp), q(cap_ratio)
    need(x > 0 and z > 0, "pin swing / shunt ratio")
    k, g, pmax = h["k"], h["g"], h["pmax"]
    u = 2 * ((1 + z) * x / PI0) ** 2
    fundamental = g * u * 10**6
    total = None
    if output_vpp is not None:
        y = q(output_vpp)
        need(y > 0, "output swing")
        a = x + y
        u = min(u, 2 * (a / PI0) ** 2)
        fundamental = g * u * 10**6
        total = g * ((1 - k) * u + k * a * a / 4) * 10**6
    return dict(
        in_pp_v=float(x),
        out_pp_v=output_vpp,
        cin_over_cout=cap_ratio,
        fundamental_upper_uw=up(fundamental),
        periodic_upper_uw=None if total is None else up(total),
        sufficient_in_single_mode=None if total is None else total <= pmax,
        residual_uw=None if total is None else down(pmax - total),
    )


def symmetric_limit(h):
    # Common upper limit on both pins, includes periodic harmonics, q=1.
    t = h["g"] * ((1 - h["k"]) * 8 / PI0**2 + h["k"])
    return down(root_floor(h["pmax"] / (10**6 * t)))


def output_limit(h, swing, ratio=1):
    """Sufficient output ceiling, given bounded input. Uses no direct cap on differential fundamental."""
    u = 2 * ((1 + q(ratio)) * q(swing) / PI0) ** 2
    t = (h["pmax"] / (h["g"] * 10**6) - (1 - h["k"]) * u) * 4 / h["k"]
    if t <= 0:
        return None
    n = down(root_floor(t) - q(swing))
    return n if n > 0 else None


def challenge(h, gpair):
    """Separate reconstruction using R+jX, node KCL, and a finite square-wave spectrum."""
    r, b, g = map(float, (h["r"], h["b"], h["g"]))
    x = (1 + math.sqrt(1 - 4 * (r * b) ** 2)) / (2 * b)
    y = 1 / complex(r, x)
    need(abs(y.real - g) < 1e-15 and abs(y.imag + b) < 1e-15, "root replay")
    ylo = 1 / complex(r, 1 / (2 * b) * (1 - math.sqrt(1 - 4 * (r * b) ** 2)))
    need(ylo.real > g and abs(ylo.imag + b) < 1e-12, "low-reactance witness")
    # Consistency of cap ratio bound with independent positive shunt partitions.
    worst = 0.0
    trials = 0
    power_max = 0.0
    w = 2 * math.pi * float(h["f"])
    load_pf_f, c = [float(h[s]) * 1e-12 for s in ("cl", "co")]
    for p in (0, 0.2, 0.75):
        for t in (0.5, 1.0, 1.4, 3.0):
            for rf in (0.0, 1e-6, 5e-6):
                cm = load_pf_f * p
                ci = (1 + t) * (load_pf_f - cm)
                v = -1j * w * ci / (y + rf + 1j * w * (c + cm))
                ratio = abs(v) / (1 + t)
                need(ratio <= 1 + 2e-12, "KCL ratio")
                worst = max(worst, ratio)
                trials += 1
    # Arbitrary positive motional C is a test parameter. Square wave drives differential pp=2 V.
    for cm in (1e-15, 5e-15, 2e-14, 5e-12, 2e-9):
        lm = (x + 1 / (w * cm)) / w
        loss = 0.0
        for n in range(1, 258, 2):
            vn2 = 8 / (math.pi * n) ** 2
            zn = complex(r, n * w * lm - 1 / (n * w * cm))
            loss += vn2 * (1 / zn).real * 10**6
        power_max = max(power_max, loss)
        need(loss <= gpair["periodic_upper_uw"] + 1e-10, "spectral counterexample")
    return dict(
        nodes=trials,
        max_ratio=worst,
        trial_cm_values=5,
        harmonic_orders=129,
        spectral_peak_uw=power_max,
        one_volt_per_pin_bound_uw=gpair["periodic_upper_uw"],
        excluded_low_branch_factor=ylo.real / y.real,
    )


def profile(d, info, *, published_056=False):
    a = audit(d, required=True, published_056=published_056)
    b = a["binding"]
    t = d["timing"]
    # Only the fitted audit above can supply installed M06. The pressure
    # matrix remains conditional even when an independent source is accepted.
    need(
        (b["controller"], b["crystal"], b["hse_hz"]) == (F072, AB, 8000000)
        and b["fitted"],
        "profile",
    )
    need(
        t["evidence"]["device"]["sha256"] == info["evidence"][F072]["sha256"],
        "F0 source mismatch",
    )
    h = info["crystals"][AB]
    z = t["startup_at_rated_load"]
    y = t["drive"]
    need(
        (h["cl"], h["esr"], h["dl"], sum(h["ppm"]))
        == (z["load_pf"], y["esr_max_ohm"], y["max_uw"], t["contract"]["positive_ppm"]),
        "material mismatch",
    )
    need(
        z["gm_min_ma_v"] == info["devices"][F072]["gmin_ms"] and z["threshold"] == 5,
        "startup condition",
    )
    s = bound(h, info["devices"][F072], h["cl"])
    plain = float(s["start"]) * (float(s["f"]) / h["hz"]) ** 2
    need(math.isclose(z["gain_ratio"], plain, rel_tol=1e-12), "nominal gain")
    shunts = b["conditions"]["refs"]
    need(
        len(set(shunts)) == 2
        and all(d["schematic"]["bom"][ref] == b["shunt"] for ref in shunts),
        "shunts",
    )
    (selected,) = [row for row in t["trials"] if row["mpn"] == b["shunt"]]
    need(
        selected["corner_pf"] == t["selected"]["corner_pf"]
        and selected["nominal_pf"] == t["selected"]["load_pf"],
        "candidate drift",
    )
    return dict(
        conditional_stray_pf=selected["nominal_pf"] - selected["cap_pf"] / 2,
        status=a["m06"],
        hardware=a["hardware"],
        controller=b["controller"],
        crystal=b["crystal"],
        shunt=b["shunt"],
        temperature_c=b["conditions"]["ambient_c"],
        rail_v=b["rail_v"],
        hse_hz=b["hse_hz"],
        conditional_load_pf=t["selected"]["corner_pf"],
        st_model=t["evidence"]["oscillator"],
        selected_nominal_gain=plain,
    )


def screen(p, info):
    rows = []
    for device, dev in info["devices"].items():
        for part, crystal in info["crystals"].items():
            actual = part == p["crystal"] and device == p["controller"]
            low, high = crystal["temperature_c"]
            need(
                low <= p["temperature_c"][0] <= p["temperature_c"][1] <= high,
                "temperature",
            )
            need(crystal["hz"] == p["hse_hz"], "different requirement")
            rated = bound(crystal, dev, crystal["cl"])
            # Only on installed pair can we use this conditional layout window. No copying onto swaps.
            h = bound(crystal, dev, p["conditional_load_pf"][1]) if actual else rated
            v = p["rail_v"][1]
            low_mhz, high_mhz = dev["domain_mhz"]
            f_hi = float(h["f"])
            f_lo = 2 * crystal["hz"] - f_hi
            item = dict(
                controller=device,
                crystal=part,
                installed=actual,
                assembly="existing layout model"
                if actual
                else "unrouted rated-load hypothesis only",
                temperature_covered_at_component_level=True,
                component_frequency_pressure_hz=[f_lo, f_hi],
                pressure_within_listed_frequency_limits=low_mhz * 1e6
                <= f_lo
                <= f_hi
                <= high_mhz * 1e6,
                rated_equal_load_gain_at_fast_pressure=down(rated["start"]),
                gain_screen_over_5=rated["start"] > 5,
                conditional_cl_upper_pf=float(h["cl"]),
                conductance_upper_us=up(h["g"] * 10**6),
                harmonic_weight_upper=up(h["k"]),
                simultaneous_pp_v_ceiling_equal_shunts=symmetric_limit(h),
                proof_check=challenge(h, power(h, 1, 1)),
                guaranteed_mounted_frequency_hz=None,
                verified_startup_gain=None,
                guaranteed_drive_uw=None,
                missing=[
                    "mounted_load_and_frequency",
                    "mode_and_shunt_domain",
                    "startup_drive",
                    "harmonics_and_spurious_modes",
                    "error_budget",
                ],
            )
            x = dev["input_vpp_max"]
            if x is None:
                item["missing"].append("both_actual_pin_swings")
                item["equal_pair_nominal_pf_if_same_stray"] = 2 * (
                    crystal["cl"] - p["conditional_stray_pf"]
                )
                item["pressure_only"] = [power(h, v, v), power(h, v + 0.6, v + 0.6)]
            else:
                item["missing"].extend(
                    [
                        "actual_output_swing",
                        "active_mode_domain",
                        "lower_frequency_endpoint",
                    ]
                )
                item["conditional_input_only"] = power(h, x)
                item["sufficient_output_limit_pp_v"] = output_limit(h, x)
                item["pressure_only"] = [power(h, x, v + 0.6, k) for k in (1, 1.5, 2)]
            assert_limit = symmetric_limit(h)
            need(
                power(h, assert_limit, assert_limit)["sufficient_in_single_mode"]
                and not power(h, assert_limit + 1e-5, assert_limit + 1e-5)[
                    "sufficient_in_single_mode"
                ],
                "threshold replay",
            )
            rows.append(item)
    return rows


def mutations(origin, info, reference, sheet, *, published_056=False):
    tests = {}

    def design(edit):
        d = deepcopy(origin)
        edit(d)
        return profile(d, info, published_056=published_056)

    def materials(k, val):
        cards = deepcopy(info)
        cards["crystals"][AB][k] = val
        return profile(origin, cards, published_056=published_056)

    def guard(edit):
        d = deepcopy(reference)
        edit(d)
        need(
            json.dumps(d, sort_keys=True, allow_nan=False)
            == json.dumps(reference, sort_keys=True, allow_nan=False),
            "regeneration mismatch",
        )

    card = info["crystals"][AB]
    mcu = info["devices"][F072]
    b = bound(card, mcu, card["cl"])
    probes = {
        "changed_esr": lambda: materials("esr", card["esr"] / 2),
        "unrated_drive": lambda: materials("dl", card["dl"] * 10),
        "physical_promotion": lambda: design(
            lambda d: d["timing"]["contract"]["fitted_proof"]["m06"].update(
                status="UNKNOWN"
                if reference["profile"]["status"]["status"] == "PASS"
                else "PASS"
            )
        ),
        "temperature_shrink": lambda: design(
            lambda d: d["timing"]["conditions"].update(ambient_c=[25, 25])
        ),
        "imaginary_root": lambda: bound(dict(card, esr=5000), mcu, card["cl"]),
        "nan": lambda: power(b, float("nan")),
        "grounded_output": lambda: power(b, 1, 0),
        "negative_ratio": lambda: power(b, 1, 2, -1),
        "mixed_pair": lambda: guard(lambda d: d["rows"][-1].update(installed=True)),
        "supply_is_amplitude": lambda: guard(
            lambda d: d["rows"][0].update(
                guaranteed_drive_uw=d["rows"][0]["pressure_only"][0][
                    "periodic_upper_uw"
                ]
            )
        ),
        "startup_as_proof": lambda: guard(
            lambda d: d["rows"][0].update(
                verified_startup_gain=d["rows"][0][
                    "rated_equal_load_gain_at_fast_pressure"
                ]
            )
        ),
        "nonzero_delta": lambda: guard(
            lambda d: d["rows"][-1]["pressure_only"][0].update(periodic_upper_uw=0)
        ),
        "altered_motion": lambda: guard(lambda d: d["motion"].update(accepted=True)),
        "copied_copper": lambda: guard(
            lambda d: d["identity"].update(routes_sha256="0" * 64)
        ),
    }
    if reference["motion"]["witness_release_shunts"]:

        def recheck(changed):
            rep = deepcopy(reference["motion"])
            w = rep["witness_release_shunts"]
            changed(w, rep["resonator"])
            check_motion(origin["board"], sheet, AB, rep, "witness_release_shunts")

        probes["original_location"] = lambda: recheck(
            lambda w, y: w.update(offsets_um={y: [0, 0]})
        )
        probes["rotate_only"] = lambda: recheck(
            lambda w, y: w.update(rotation=(w["rotation"] + 180) % 360)
        )
        probes["hide_neighbor"] = lambda: recheck(
            lambda w, y: w.update(body_pairs=w["body_pairs"] - 1)
        )
        probes["zero_motion"] = lambda: recheck(lambda w, y: w.update(max_others_um=0))
    for name, fn in probes.items():
        try:
            fn()
        except (ValueError, KeyError) as e:
            tests[name] = str(e)
        else:
            raise AssertionError(name)
    return tests


def envelope(d, sheet, profile):
    # Necessary placement screen. Take supersets of the Euclidean near constraints.
    board = d["board"]
    items = {s["id"]: s for s in board["parts"]}
    pins = {p["id"]: p["at"] for c in sheet["parts"] for p in c["pins"]}
    need(sheet["board"] == d["key"], "assembly mismatch")
    (y,) = [z for z in items.values() if z["mpn"] == profile["crystal"]]
    sides = [y["id"] + "." + k for k in y["bind"]]
    need(len(sides) == 2 and all(k in pins for k in sides), "resonator pins")
    a, b = (pins[k] for k in sides)
    span = abs(b[0] - a[0]) + abs(b[1] - a[1])
    need(b[0] == a[0] or b[1] == a[1], "non-axial lands")
    anchors = []
    for p, v, m in board["rules"]["near"]:
        if v in sides:
            p, v = v, p
        if p in sides and v not in sides:
            anchors.append((sides.index(p), v, m))
    need(len(set(k for k, _, _ in anchors)) == 2, "near constraints")
    options = {
        AB: (*y["package"]["body"], span, 0),
        R12: (5200, 3400, 3900, 2600),
        R18: (13500, 4900, 9000, 0),
    }

    def check(w, h, x, yoff):
        w, h, x, yoff = map(int, [w, h, x, yoff])
        need(
            all(z % 2 == 0 for z in (w, h, x, yoff)),
            "leave half-micron base for stricter solver",
        )
        xl, yl = w // 2, h // 2
        xu, yu = board["size"][0] - xl, board["size"][1] - yl
        for n, v, limit in anchors:
            ax, ay = pins[v]
            xx = ax + (1 - 2 * n) * x // 2
            yy = ay + (1 - 2 * n) * yoff // 2
            xl = max(xl, xx - limit)
            yl = max(yl, yy - limit)
            xu = min(xu, xx + limit)
            yu = min(yu, yy + limit)
        if xl > xu or yl > yu:
            return None
        # Obstacles are open rectangles. Each covered cell can move to a corner
        # without introducing another overlap, so the extrema suffice.
        xs, ys = {xl, xu}, {yl, yu}
        obstacles = []
        for item in items.values():
            if item is y or item["bottom"] != y["bottom"]:
                continue
            ix, iy = item["at"]
            a, b = item["package"]["body"]
            if item["rot"] % 180:
                a, b = b, a
            left, r = ix - (w + a) / 2, ix + (w + a) / 2
            bot, top = iy - (h + b) / 2, iy + (h + b) / 2
            if xl >= r or xu <= left or yl >= top or yu <= bot:
                continue
            xs.update(t for t in (left, r) if xl <= t <= xu)
            ys.update(t for t in (bot, top) if yl <= t <= yu)
            obstacles.append((left, r, bot, top))
        return min(
            sum(left < i < r and bot < j < top for left, r, bot, top in obstacles)
            for i in xs
            for j in ys
        )

    result = {}
    for key, (w, h, x, s) in options.items():
        counts = []
        for offset in [0] if not s else [s, -s]:
            a, b = x, offset
            for _ in range(4):
                counts.append(check(w, h, a, b))
                w, h, a, b = h, w, -b, a
        result[key] = dict(
            body_max_um=[w, h],
            pin_delta_abs_um=[x, s],
            minimum_body_overlap_counts=counts,
            no_center_even_in_relaxation=0 not in counts,
        )
    need(not result[AB]["no_center_even_in_relaxation"], "lost current center")
    return dict(
        assembly=sheet["board"],
        scope="Other bodies fixed on same face. Continuous center, all orthogonal rotations and both diagonals for 4-terminal option. Null means no center even without body checks. No pad or route feasibility implied.",
        candidates=result,
    )


CARD_SUM = "3332069d3a13fe3a3a0b75b2bd181ba108de545330061fcea6b5b1064a8bc0bf"
CARD_PATH = Path(__file__).with_name("xtal_cards_057.json")


def card_digest(data):
    return sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def checked_cards(data):
    need(card_digest(data) == CARD_SUM, "reviewed card digest")
    for k, (_, checksum, url, pages) in PAGES.items():
        need(
            data["evidence"][k] == dict(url=url, pages=pages, sha256=checksum),
            "source mismatch",
        )
    return data


def run(package, pdfs=None, st=None, mutate=False, *, published_056=False):
    need((pdfs is None) == (st is None), "supply both local PDF sources or neither")
    info = checked_cards(read(CARD_PATH))
    if pdfs is not None:
        checked_cards(sources(pdfs, st))
    d, identity = packet(package)
    p = profile(d, info, published_056=published_056)
    rows = screen(p, info)
    sheet = read(package / "assembly.json")
    slot = envelope(d, sheet, p)
    placement = analyze(d["board"], sheet, p["crystal"], slot["candidates"][R18], R18)
    placement["independent"] = {
        k: check_motion(d["board"], sheet, p["crystal"], placement, k)
        for k in placement
        if k.startswith("witness_")
    }
    out = dict(
        schema="XTALBounds/1",
        method=sha(Path(__file__)),
        slot_method=sha(Path(__file__).with_name("xtal_slot_057.py")),
        identity=identity,
        profile=p,
        source_cards=info,
        cards_digest=CARD_SUM,
        public_bytes_checked=pdfs is not None,
        rows=rows,
        packages=slot,
        motion=placement,
        gate_modified=False,
        measured=False,
        assumption="Single-mode BVD, high-reactance loaded branch, positive passive feedback, linear steady state. Supply swing is stress only. No mounted proof.",
    )
    if mutate:
        out["adversarial"] = mutations(d, info, out, sheet, published_056=published_056)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "pdfs", "st", "out"):
        ap.add_argument("--" + name, required=name in ("package", "out"), type=Path)
    ap.add_argument("--mutate", action="store_true")
    a = ap.parse_args()
    result = run(a.package, a.pdfs, a.st, a.mutate)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2, ensure_ascii=False)
    print(
        result["identity"]["revision"][:8],
        result["profile"]["status"]["status"],
        len(result["rows"]),
        len(result.get("adversarial", {})),
    )
