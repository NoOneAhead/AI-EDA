"""Offline independent analog input and reference review. Run from the project root."""

import argparse
import json
import math
import sys
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
from itertools import combinations, pairwise, product
from pathlib import Path

sys.path.insert(0, str(Path("experiments").resolve()))
import delivery_042 as dt
import precision_parts_037 as orig
from transceivers_033 import physical_pins

BASE = Path("examples/acceptance/precision.json")
RC = Path("library/precision_rc/parts.json")
R0, C0 = "CRCW08054K70FKEA", "C0805C103J5GACTU"
RC_ROWS = [
    (
        "CRCW08051K00FKEA",
        1000,
        "C0805C473J3GACTU",
        47e-9,
        900,
        1450,
        [2200, 1450, 1400],
        21.2766,
    ),
    (
        "CRCW0805470RFKEA",
        470,
        "C1206C104J3GACTU",
        100e-9,
        1500,
        1800,
        [3400, 1800, 1800],
        10,
    ),
]
DATASHEETS = {
    "s08.pdf": orig.PINBOOK[orig.ADC],
    "ref.pdf": orig.PINBOOK[orig.REF],
    "C0805C473J3GACTU.pdf": "e2828b999390e6f3f539986abfe55f135fc7f75b01d8666c5f78a287fe8092f8",
    "C1206C104J3GACTU.pdf": "6b7d595c75367782de3a1f3110eeaf55d7268aa1f84ad69c2e6e19516fd85919",
    "kemet.pdf": "02d179914aeb9585eb2229ba8e18ef9d6b01c77c056de2af295d6950a2a5cc0d",
}
LIMITS = {
    "adc_source": "SBAS660C pp.8-13, 35-36, 94, 98-99. ADC default conditions include internal reference and digital supplies of 3.3 V.",
    "adc_bias": {
        "absolute_na_typ": 0.5,
        "max_na": None,
        "from_rails_min_v": 0.1,
        "pga_bypassed": True,
        "pga_enabled_max_na_other_mode": 2,
        "ground_endpoint_max_na": None,
    },
    "reference_current": {
        "actual_pair": 0,
        "qualified_load_max_ua": None,
        "other_conditions": "REFP1/REFN1 at 2.5 V only: both buffers on +/-15 nA, both off +/-6 uA/V. Positive reference buffer AVDD draw up to 60 uA at 3.3 V is not the reference load.",
    },
    "adc_other": {
        "analog_typ_ua_3v3": 85,
        "digital_max_ua_spi_off_3v3": 300,
        "analog_max_ua_5v": None,
        "inl_at_mid_rail_ppm_fsr": 10,
        "inl_used_common_mode_max_ppm": None,
    },
    "reference_source": "SNAS781G pp.11-12,28-29,32. DGK. Tested at 25 C, VIN 4.596 V, no load, OUTF tied to OUTS, 0.1 uF input and 10 uF output unless stated.",
    "reference": {
        "sense_ma_trial": 4,
        "sense_ma_max": None,
        "output_ma": [-10, 10],
        "iq_max_ma": 6.5,
        "stable_cout_uf": [1, 100],
        "esr_mohm": [1, 400],
        "pp_noise_typ_uv_0p1_to_10hz": 4.096 * 0.23,
        "rms_noise_typ_uv_10_to_1khz": 4.096 * 0.35,
        "pp_ripple_max_mv": None,
        "startup_typ_ms_1uf_to_point1pct": 0.5,
    },
    "capacitor_source": "KEMET C1003_C0G pp.2,4,12. Density B C is package centre to pad centre. IR at 25 C and rated DC for 120 +/-5 s. Nominal values at 1 kHz and 1 Vrms. Not a board leakage maximum.",
}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def close(x, y, reason):
    check(
        isinstance(x, (float, int)) and math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-10),
        reason,
    )


def merged(index):
    data = orig.merge(
        dt.verified(orig.BOOK),
        {k: dt.verified(Path("library") / k / "parts.json") for k in orig.IMPORTS},
    )
    orig.verify(data)
    extra = dt.verified(index)
    check(
        extra["schema"] == "PrecisionFilter/1"
        and extra["units"] == "um"
        and extra["axes"] == data["axes"],
        "RC schema",
    )
    check(not data["parts"].keys() & extra["parts"].keys(), "changed historical record")
    check(
        extra["interfaces"]["pairs"]
        == [dict(series=a, filter=c) for a, _, c, *_ in RC_ROWS],
        "RC pairing",
    )
    check(
        set(extra["parts"]) == {x for a, _, c, *_ in RC_ROWS for x in (a, c)},
        "unknown variant",
    )
    data["parts"].update(extra["parts"])
    return data


def verify_cards(data):
    p = data["parts"]
    for name, ohm, cap, farad, cx, w, dims, ir in RC_ROWS:
        x, y = p[name], p[cap]
        check(
            x["parameters"] == dict(r_ohm=ohm, tolerance_pct=1, tcr_ppm_per_k=100)
            and x["pads_um"] == [[-975, 0, 950, 1450], [975, 0, 950, 1450]]
            and x["limits"] == dict(rated_w_70c=0.125, rated_v=150),
            "CRCW0805",
        )
        check(
            y["parameters"]
            == dict(c_f=farad, tolerance_pct=5, tcr_ppm_per_k=30, dielectric="C0G")
            and y["limits"] == dict(rated_v=25, ta_c=[-55, 125], spec_ir_gohm=ir),
            "C0G conditions",
        )
        check(
            y["source"].endswith("/" + cap)
            and y["source_sha256"] == DATASHEETS[cap + ".pdf"]
            and y["land_sha256"] == DATASHEETS["kemet.pdf"],
            "C0G evidence",
        )
        check(
            y["pads_um"] == [[-cx, 0, 1150, w], [cx, 0, 1150, w]]
            and y["body_um"] + [y["height_um"]] == dims,
            "C0G density B",
        )
    for name, key in [
        (orig.ADC, "input_current_max_na"),
        (orig.ADC, "refp0_current_max_ua"),
        (orig.ADC, "analog_supply_max_ua"),
        (orig.REF, "ripple_max_uv_pp"),
    ]:
        check(p[name]["limits"][key] is None, "fabricated guarantee " + key)


def geometry(data, design):
    s = design["schematic"]
    sol = design["solution"]
    board = sol["board"]
    p = data["parts"]
    bom = s["bom"]
    pins = dt.partition(s["nets"], s["nc"])
    check(
        set(pins) == {f"{ref}.{n}" for ref, mpn in bom.items() for n in p[mpn]["pins"]},
        "netlist coverage",
    )
    ids = set()
    for dev in board["parts"]:
        ref = dev["id"]
        mpn = dev["mpn"]
        check(ref not in ids and bom[ref] == mpn, "BOM identity")
        ids.add(ref)
        check(
            dev["bind"]
            == {n: pins[ref + "." + n] for n in p[mpn]["pins"] if pins[ref + "." + n]},
            "pin binding " + ref,
        )
        if ref in ("U1", "UR") or ref in {f"{c}{k}" for k in range(1, 5) for c in "RC"}:
            pkg = dev["package"]
            expected = p[mpn]
            check(
                pkg["body"] == expected["body_um"]
                and pkg["height"] == expected["height_um"],
                "envelope " + ref,
            )
            coords = []
            for n, _, _, pos, key in pkg["sites"]:
                check(n == str(len(coords) + 1), "pin order")
                coords.append(pos + pkg["lands"][key]["size"])
            check(coords == expected["pads_um"], "installed land " + ref)
    check(ids == set(bom), "BOM coverage")

    def joined(*keys):
        nets = {pins[k] for k in keys}
        check(len(nets) == 1 and None not in nets, "split " + keys[0])
        return next(iter(nets))

    g = joined(
        "JPWR.2",
        "U1.1",
        "U1.27",
        "U1.29",
        "UR.3",
        "UR.4",
        "UR.5",
        "UR.8",
        "CRD.2",
        "CRO.2",
    )
    v = joined("U1.30", "UR.6", "UR.7", "CRO.1", "CRD.1")
    vin = joined("JPWR.1", "U1.26", "UR.1", "UR.2")
    check(len({vin, g, v}) == 3, "reference supply short")
    r, c = bom["R1"], bom["C1"]
    check((r, c) in {(R0, C0)} | {(a, z) for a, _, z, *_ in RC_ROWS}, "RC pair")
    for k in range(1, 5):
        check(bom[f"R{k}"] == r and bom[f"C{k}"] == c, "channel selection")
        joined(f"J{k}.1", f"R{k}.1")
        joined(f"R{k}.2", f"C{k}.1", f"U1.{8 - k}")
        joined(f"J{k}.2", "U1.1", f"C{k}.2")
    expected = dict(
        U1=orig.ADC,
        UR=orig.REF,
        UP=orig.LDO,
        JPWR=orig.TWO,
        JSPI=orig.SIX,
        RP=R0,
        RB2=R0,
        RB4=R0,
    )
    dg = joined("UP.5", "U1.15", "U1.16", "U1.18", "RP.1")
    joined("JPWR.1", "UP.1", "UP.3")
    joined(
        "JPWR.2",
        "UP.2",
        "RB2.2",
        "RB4.2",
        "JSPI.1",
        "U1.8",
        "U1.14",
        "U1.17",
        "U1.24",
        "U1.28",
    )
    for ref, mpn, dest in [
        ("CA", orig.COUT, vin),
        ("CD", orig.COUT, dg),
        ("CBI", orig.BULK, vin),
        ("CBO", orig.BULK, dg),
        ("CRD", orig.CIN, v),
        ("CRO", orig.BULK, v),
        ("CRI", orig.COUT, vin),
        ("CRH", orig.CIN, vin),
    ]:
        expected[ref] = mpn
        check(pins[ref + ".1"] == dest and pins[ref + ".2"] == g, "capacitor " + ref)
    for k in range(1, 5):
        expected.update({f"J{k}": orig.TWO, f"R{k}": r, f"C{k}": c})
    for k, pin in enumerate([11, 9, 10, 12, 13], 2):
        expected[f"RD{k}"] = orig.SERIES
        joined(f"JSPI.{k}", f"RD{k}.1")
        joined(f"RD{k}.2", f"U1.{pin}")
    joined("RD2.2", "RB2.1")
    joined("RD4.2", "RB4.1")
    joined("RD3.2", "RP.2")
    check(bom == expected, "peripheral material")
    check(
        set(s["nc"])
        == {"UP.4", *(f"U1.{k}" for k in (2, 3, 19, 20, 21, 22, 23, 25, 31, 32))}
        and len(s["nets"]) == 22,
        "unused pins and net count",
    )
    check(
        design["mode"] == dict(data["interfaces"]["mode"], analog_series=r),
        "wrong ADC mode",
    )
    return board, sol["routes"], g, v, r, c


def conductors(route, board, term, rho, planes=()):
    """A node is a centreline intersection. Each inner reference plane is ideal and equipotential here."""
    w = board["line"]
    h = board["copper"]

    def need(ok):
        check(ok, "unsupported wire or via")

    need(
        len(h) == 4
        and not route.get("width_um")
        and route["net"] not in board["rules"].get("width_um", {})
    )
    pts = set(term.values())
    lines = []
    edges = {}

    def edge(a, b, res):
        key = tuple(sorted((a, b)))
        need(res > 0 and (key not in edges or math.isclose(edges[key], res)))
        edges[key] = res

    heights = [sum(h[:i]) + h[i] / 2 + sum(board["dielectric"][:i]) for i in range(4)]
    for barrel in route["vias"]:
        d, t = barrel["finished"], barrel["plate"]
        need(
            barrel["drill"] == "through"
            and barrel["first"] == 1
            and barrel["last"] == 4
            and d > 0
            and t > 0
            and not barrel["backdrill"]
            and not barrel["filled"]
            and not barrel["nfp"]
        )
        x, y = barrel["at"]
        for layer in range(1, 5):
            pts.add((x, y, layer))
        for layer in range(1, 4):
            edge(
                (x, y, layer),
                (x, y, layer + 1),
                rho
                * 1e6
                * (heights[layer] - heights[layer - 1])
                / (math.pi * t * (d + t)),
            )
    for (x, y), (u, v), z in route["lines"]:
        need(1 <= z <= 4 and (x, y) != (u, v))
        pts.update(((x, y, z), (u, v, z)))
        lines.append((x, y, u - x, v - y, z))
    for (x, y, a, b, z), (x2, y2, c, d, z2) in combinations(lines, 2):
        det = a * d - b * c
        if det and z == z2:
            s = Fraction((x2 - x) * d - (y2 - y) * c, det)
            t = Fraction((x2 - x) * b - (y2 - y) * a, det)
            if 0 <= s <= 1 and 0 <= t <= 1:
                pts.add((x + s * a, y + s * b, z))
    for x, y, a, b, z in lines:
        along = sorted(
            (u, v, layer)
            for u, v, layer in pts
            if layer == z
            and (u - x) * b == (v - y) * a
            and 0 <= (u - x) * a + (v - y) * b <= a * a + b * b
        )
        for first, last in pairwise(along):
            edge(first, last, rho * 1e6 * math.dist(first, last) / (w * h[z - 1]))
    # For the return diagnostic all inner ground planes are intentionally shorted.
    # This gives access resistance only and excludes sheet resistance and spreading.
    equip = (-1, -1, 0)

    def point(x):
        return equip if x[2] in planes else x

    adj = defaultdict(lambda: defaultdict(float))
    for (a, b), res in edges.items():
        i, j = point(a), point(b)
        if i != j:
            adj[i][j] += 1 / res
            adj[j][i] += 1 / res
    lock = equip if planes else term.get("UR.6", next(iter(term.values())))
    check(
        lock in adj and all(point(x) in adj for x in term.values()),
        "unattached conductor",
    )
    nodes = sorted(set(adj) - {lock})
    a = [
        [sum(adj[x].values()) if x == y else -adj[x].get(y, 0) for y in nodes]
        for x in nodes
    ]
    # Factor once by Cholesky, solve without using any circuit-engine matrix.
    for j in range(len(a)):
        for k in range(j + 1):
            delta = a[j][k] - math.fsum(a[j][u] * a[k][u] for u in range(k))
            if k == j:
                check(delta > a[j][j] * 1e-12, "disconnected reference branch")
                a[j][k] = math.sqrt(delta)
            else:
                a[j][k] = delta / a[k][k]

    def solve(stim):
        rhs = defaultdict(float)
        for k, i in stim.items():
            rhs[term[k]] += i
        if not planes:
            check(abs(math.fsum(rhs.values())) < 1e-12, "unbalanced reference")
        y = []
        for j in range(len(nodes)):
            y.append((rhs[nodes[j]] - sum(a[j][u] * y[u] for u in range(j))) / a[j][j])
        for j in reversed(range(len(nodes))):
            y[j] = (y[j] - sum(a[u][j] * y[u] for u in range(j + 1, len(nodes)))) / a[
                j
            ][j]
        volts = {**dict(zip(nodes, y)), lock: 0}
        res = max(
            abs(
                math.fsum((volts[k] - volts[u]) * v for u, v in adj[k].items()) - rhs[k]
            )
            for k in nodes
        )
        check(res < 1e-10, "electrical residual")
        return {name: volts[point(n)] for name, n in term.items()}, res

    return solve, len(nodes)


def rail_loads(conditions):
    ground = defaultdict(float)
    sink = defaultdict(float)
    sources = defaultdict(float)
    for load in conditions["loads"]:
        a, b = load["source"]
        z, h = load["sink"]
        current = load["amps"]
        check(current > 0, "negative port")
        ground[h] += current
        ground[b] -= current
        sources[a] += current
        sink[z] += current
    check(set(sources) == {"JPWR.1", "UR.7", "UP.5"}, "unknown source")
    close(sink["UR.6"], 4e-3, "OUTS current")
    close(sink["U1.30"], 100e-6, "external reference current")
    close(sources["UR.7"], sink["UR.6"] + sink["U1.30"], "OUTF balance")
    close(sink["UR.2"], 6.5e-3 + sink["U1.30"], "sense included in IQ")
    close(sink["UR.1"], 5e-6, "enable trial")
    close(sink["U1.26"], 145e-6, "analog sensitivity")
    for pin in ("UR.3", "UR.4", "UR.5", "UR.8"):
        close(ground[pin], 6.505e-3 / 4, "reference ground distribution")
    close(sum(ground.values()), 0, "unbalanced ground")
    close(sum(conditions["watts"].values()), 5.25 * sources["JPWR.1"], "source energy")
    return ground


def copper(data, board, routes, g, v, loads):
    mat = dt.verified(Path("library/materials/standard.json"))["materials"]["copper"]
    pins = physical_pins(board, data)
    copper = {k["net"]: k for k in routes}
    signals = {t: net for net, parts in pins.items() for t in parts}
    planes = [int(layer) for layer, net in board["planes"].items() if net == g]
    check(
        planes and v not in board["planes"].values(),
        "requires explicit reference traces and one or more ground planes",
    )

    def trace(temp):
        rho = mat["rho"] * (1 + (temp - 20) * mat["alpha"])
        graph, size = conductors(copper[v], board, pins[v], rho)
        trials = []
        for sense, load in product([0.0, 0.004], [-1e-4, 0, 1e-4]):
            volts, res = graph({"UR.7": sense + load, "UR.6": -sense, "U1.30": -load})
            trials.append(
                dict(
                    sense_ma=sense * 1e3,
                    adc_ma=load * 1e3,
                    positive_adc_minus_sense_uv=1e6 * (volts["U1.30"] - volts["UR.6"]),
                    force_minus_sense_uv=1e6 * volts["UR.7"],
                    kcl_a=res,
                )
            )
        ground, n = conductors(copper[g], board, pins[g], rho, planes)
        actual, err = ground(loads)
        channels = []
        for k in range(1, 5):
            series = []
            total = 0.0
            for a, b in ((f"J{k}.1", f"R{k}.1"), (f"R{k}.2", f"U1.{8 - k}")):
                net = signals[a]
                solve, _ = conductors(copper[net], board, pins[net], rho)
                probe, res = solve({a: 0.001, b: -0.001})
                series.append(1e3 * (probe[a] - probe[b]))
                depth = sum(board["copper"] + board["dielectric"])
                for q1, q2, layer in copper[net]["lines"]:
                    total += (
                        rho
                        * 1e6
                        * math.dist(q1, q2)
                        / (board["line"] * board["copper"][layer - 1])
                    )
                for via in copper[net]["vias"]:
                    total += (
                        rho
                        * 1e6
                        * depth
                        / (math.pi * via["plate"] * (via["finished"] + via["plate"]))
                    )
            check(
                total + 1e-9 >= sum(series), "conductance path longer than copper sum"
            )
            channels.append(
                dict(
                    channel=k,
                    series_ohm=sum(series),
                    total_length_bound_ohm=total,
                    branches_ohm=series,
                    ideal_sheet_input_ground_uv=1e6
                    * (actual[f"J{k}.2"] - actual["U1.1"]),
                )
            )
        tests = []
        for src, dst in [(f"J{k}.2", "U1.1") for k in range(1, 5)] + [
            (f"UR.{k}", "U1.29") for k in [3, 4, 5, 8]
        ]:
            volts, res = ground({src: 0.001, dst: -0.001})
            tests.append(
                dict(
                    inject=src,
                    withdraw=dst,
                    access_uv_per_ma=(volts[src] - volts[dst]) * 1e6,
                    kcl_a=res,
                )
            )
        return dict(
            temperature_c=temp,
            rho=rho,
            positive_unknowns=size,
            reference=trials,
            ground_unknowns=n,
            ground_access=tests,
            channels=channels,
            ground_kcl_a=err,
            ideal_sheet_reference_ground_uv=1e6 * (actual["UR.8"] - actual["U1.29"]),
        )

    return dict(
        level=2,
        scope="Rail centre lines, uniform copper, ideal pads, via annuli. Reference data relative to OUTS only. Return diagnostics short all GND sheets, 1 mA test current only. No allowance for actual plane voltage, pin currents, contact, AC or thermal feedback.",
        ground_planes=planes,
        trial=[trace(temp) for temp in (20, 75)],
    )


def budget(book, src, r, c):
    """Signed endpoint transfer. Device maxima are conditionally projected, never promoted to production limits."""
    parts = book["parts"]
    rr = parts[r]
    cc = parts[c]
    ah = book["interfaces"]["adc"]
    rh = book["interfaces"]["reference"]
    ts = src["ambient_c"][0], src["ambient_c"][1] + 30
    excursion = max(abs(t - 25) for t in ts)

    def corners(item, key):
        p = item["parameters"]
        v = p[key]
        return [
            v
            * (1 + s * p["tolerance_pct"] / 100)
            * (1 + s * excursion * p["tcr_ppm_per_k"] * 1e-6)
            for s in (-1, 1)
        ]

    lo, hi = corners(rr, "r_ohm")
    cmin, cmax = corners(cc, "c_f")
    rmax = hi + src["source_ohm"]
    check(
        lo >= 100 and hi <= 1e4 and cc["parameters"]["dielectric"] == "C0G",
        "application guide",
    )
    tclk = ah["mod_div"] / ah["clock_hz"]
    wait = ah["delay_tmod"] * tclk / (1 + ah["clock_tolerance"])
    use = (
        (ah["first_tmod"] + ah["delay_tmod"]) * tclk / (1 - ah["clock_tolerance"])
        + 64 / ah["spi_hz"]
        + 9e-6
    )
    target = src["max_input_error_mv"] * 1000
    vmin, vmax = src["input_v"]
    ref = rh["output_v"]
    ripple = src["max_reference_pp_mv"]
    vin = src["supply_v"]
    dv = src["input_tolerance"]
    vlow = vin * (1 - dv - 0.03)
    vhigh = vin * (1 + dv)
    logic = src["logic_v"]
    check(2.7 <= vlow and vhigh <= 5.25 and 0 <= vmin < vmax <= ref, "input range")
    adc_clock = 1 / (use * src["channels"])
    check(adc_clock >= src["rate_hz"], "sampling")
    dt_s = rmax * cmax
    settle = 1e6 * (vmax - vmin) * math.exp(-wait / dt_s)
    # Unlike the specification, this is an illustrative leakage extrapolation only.
    ir = cc["limits"].get("spec_ir_gohm")
    total_na = vmax / ir if ir else None
    control = ref + 0.5

    def excursion_ppm(load_ma):
        return sum(
            (
                rh["initial_ppm"],
                rh["tcr_ppm_per_k"] * 165,
                max(abs(vhigh - control), abs(vlow - control)) * rh["line_ppm_per_v"],
                abs(load_ma)
                * max(rh["load_source_ppm_per_ma"], rh["load_sink_ppm_per_ma"]),
            )
        )

    static = excursion_ppm(0.1)
    g = (ah["gain_ppm"] + excursion * ah["gain_drift_ppm_per_k"]) * 1e-6
    er = static * 1e-6 + ripple / (ref * 1e3)
    span = 2 * ref * (1 + er)
    terms = dict(
        offset=ah["offset_uv"] + 0.001 * excursion * ah["offset_drift_nv_per_k"],
        inl_midrail=span * ah["inl_ppm_fsr"],
        quantization=span * 1e6 / (2 ** (ah["bits"] + 1)),
        settling=settle,
        avdd=(vhigh - vlow) * 10 ** (-ah["psrr_avdd_db"] / 20) * 1e6,
        dvdd=logic * 0.06 * 10 ** (-ah["psrr_dvdd_db"] / 20) * 1e6,
        common=vhigh * 0.5 * 10 ** (-ah["cmrr_db"] / 20) * 1e6,
    )

    def envelope(x, reference_ppm=static, leakage_na=0.5, hysteresis_ppm=0):
        deviation = (reference_ppm + hysteresis_ppm) * 1e-6 + ripple / (ref * 1e3)
        dspan = 2 * ref * (deviation - er)
        additive = (
            sum(terms.values())
            + leakage_na * rmax * 1e-3
            + dspan * (ah["inl_ppm_fsr"] + 1e6 / (2 ** (ah["bits"] + 1)))
        )
        diff = [
            (x * 1e6 + e * additive) * (1 + u * g) / (1 + z * deviation) - x * 1e6
            for e, u, z in product((-1, 1), repeat=3)
        ]
        return dict(
            min_uv=min(diff),
            max_uv=max(diff),
            margin_uv=target - max(abs(val) for val in diff),
        )

    rows = []
    for x in sorted(set([vmin, vmax, 0.1])):
        budget = envelope(x)
        max_total = budget["margin_uv"] * (1 - er) / (1 + g) * 1000 / rmax + 0.5
        rows.append(
            dict(
                input_v=x,
                trial=budget,
                positive_bias_typical_domain=0.1 <= x <= vlow - 0.1,
                negative_bias_typical_domain=False,
                total_input_leakage_budget_na=max_total,
                bias_max_na=None,
                guaranteed_error_uv=None,
            )
        )
    scenarios = [
        ("conv_1ma", envelope(vmax, excursion_ppm(1))),
        ("conv_10ma", envelope(vmax, excursion_ppm(10))),
        ("dgk_0_70c_cycle_typ", envelope(vmax, hysteresis_ppm=45)),
        ("dgk_35c_1000h_typ", envelope(vmax, hysteresis_ppm=75)),
        ("absolute_10na_trial", envelope(vmax, leakage_na=10)),
        ("absolute_50na_trial", envelope(vmax, leakage_na=50)),
    ]
    return dict(
        series=r,
        filter=c,
        wait_us=1e6 * wait,
        tau_max_us=1e6 * dt_s,
        corner_hz=[1 / (math.tau * dt_s), 1 / (math.tau * lo * cmin)],
        max_rate_per_channel_hz=adc_clock,
        input_ir_sensitivity_na=total_na,
        estimated_ir_error_uv=total_na * rmax / 1e3 if ir else None,
        additive_uv_without_bias=terms,
        reference_assumed_load_ma=0.1,
        reference_dc_ppm=static,
        reference_ripple_assumed_mv_pp=ripple,
        reference_ripple_max_mv_pp=None,
        reference_dropout_headroom_mv=1e3
        * (vlow - ref * (1 + er) - rh["dropout_max_v"]),
        converter_gain_ppm=g * 1e6,
        limiting_resistance_ohm=rmax,
        endpoint_trials=rows,
        independent_sensitivity=dict(scenarios),
        offset_guide="PGA bypass, .5 nA typical sensitivity at both pins projected beyond the stated voltage limits. Differential return error, conversion noise, unbounded leakage and thermal offsets not included.",
        leakage_scope="Absolute current at AINP against fixed AINCOM only. No guaranteed AINCOM leakage. Capacitor IR extrapolated from 25 C at rated voltage only.",
        drift_scope="One perturbation at a time. DGK hysteresis 25 to 0 to 70 to 25 C and stability at 35 C are separate typical examples. They are not maximum errors.",
    )


def audit(data, source, design, baseline):
    verify_cards(data)
    check({k: source.get(k) for k in baseline} == baseline, "baseline changed")
    check(
        not design["measured"] and not design["guaranteed"] and not design["qualified"],
        "unsupported board claim",
    )
    brd, routes, g, v, r, c = geometry(data, design)
    check(
        brd["size"] == source["size_um"] and len(brd["copper"]) == source["layers"],
        "board size",
    )
    opt = source.get("front_end", dict(series=R0, filter=C0, reference="standard"))
    check((opt["series"], opt["filter"]) == (r, c), "different installed filter")
    kind = opt["reference"]
    check(
        kind in {"standard", "dual_ground", "paired"}
        and brd["planes"] == ({"2": g} if kind == "standard" else {"2": g, "3": g}),
        "reference stack",
    )
    requested = set(design["schematic"]["nets"])
    done = set(t["net"] for t in routes)
    missing = sorted(requested - done)
    check(
        len(done) == len(routes)
        and done <= requested
        and sorted(design["open"]) == missing == sorted(design["solution"]["open"])
        and len(done) == design["connected"],
        "route disclosure",
    )
    terms = budget(data, source, r, c)
    e = design["electrical"]
    check(
        not e["guaranteed"]
        and not e["reference"]["ripple_verified"]
        and e["reference"]["board_ripple_mv_pp"] is None,
        "unsubstantiated precision",
    )
    expected = terms["endpoint_trials"][-1]
    for x, y, label in [
        (e["filter"]["tau_max_us"], terms["tau_max_us"], "charge time"),
        (
            e["budget"]["conditional_mv"] * 1000,
            expected["trial"]["max_uv"],
            "error transfer",
        ),
        (
            e["budget"]["remaining_mv"] * 1000,
            expected["trial"]["margin_uv"],
            "remaining",
        ),
        (
            e["budget"]["remaining_if_all_leakage_na"],
            max(0, expected["total_input_leakage_budget_na"] - 0.5),
            "leakage budget",
        ),
        (e["reference"]["static_ppm"], terms["reference_dc_ppm"], "static reference"),
        (
            e["reference"]["load_ma_assumed"],
            terms["reference_assumed_load_ma"],
            "reference draw",
        ),
        (
            e["reference"]["required_mv_pp"],
            terms["reference_ripple_assumed_mv_pp"],
            "ripple condition",
        ),
        (e["schedule"]["min_delay_us"], terms["wait_us"], "mux settling"),
        (
            e["schedule"]["max_channel_sps"],
            terms["max_rate_per_channel_hz"],
            "scan rate",
        ),
    ]:
        close(x, y, label)
    check(design["geometry_ok"] == (not missing), "geometry closure")
    loads = rail_loads(design["recommended_conditions"])
    field = copper(data, brd, routes, g, v, loads) if not missing else None
    land = data["parts"][c]
    maker = 900 if land["package"] == "0805" else 1500
    return dict(
        key=design["key"],
        source_profile=kind,
        branches=terms,
        open=missing,
        claimed_complete=not missing,
        installed_mpn=[r, c],
        ldo_embedded_package=next(
            item for item in brd["parts"] if item["id"] == "UP"
        ).get("package")
        is not None,
        land_offset_delta_um=abs(land["pads_um"][0][0]) - maker,
        copper=field,
        role_scope="Actual RC and peripheral identity, schematic and binding checked. Copper calculations require complete routes. CAM and fabrication qualification are separate.",
    )


def mutations(data, source, design, baseline):
    def dev(z, ref):
        return next(k for k in z["solution"]["board"]["parts"] if k["id"] == ref)

    def wire(z, net):
        return next(k for k in z["solution"]["routes"] if k["net"] == net)

    tests = [
        ("reduced_source_impedance", 1, lambda z: z.update(source_ohm=1)),
        ("reduced_dynamic_error", 1, lambda z: z.update(max_reference_pp_mv=0.8)),
        (
            "claimed_endpoint_limit",
            0,
            lambda z: z["parts"][orig.ADC]["limits"].update(input_current_max_na=0.5),
        ),
        (
            "other_ref_pair",
            0,
            lambda z: z["parts"][orig.ADC]["limits"].update(refp0_current_max_ua=0.015),
        ),
        (
            "glossed_ripple",
            0,
            lambda z: z["parts"][orig.REF]["limits"].update(ripple_max_uv_pp=500),
        ),
        (
            "legacy_density",
            0,
            lambda z: z["parts"][RC_ROWS[0][2]]["pads_um"][0].__setitem__(0, -1025),
        ),
        (
            "source_ref",
            0,
            lambda z: z["parts"][RC_ROWS[1][2]].update(source_sha256="0" * 64),
        ),
        (
            "assumed_ideal_ir",
            0,
            lambda z: z["parts"][RC_ROWS[0][2]]["limits"].update(spec_ir_gohm=1e9),
        ),
        (
            "silenced_tcr",
            0,
            lambda z: z["parts"][RC_ROWS[0][0]]["parameters"].update(tcr_ppm_per_k=0),
        ),
        ("overclaimed", 2, lambda z: z.update(guaranteed=True)),
        ("refn_on", 2, lambda z: z["mode"].update(refn_buffer=True)),
        ("pga_on", 2, lambda z: z["mode"].update(pga_bypass=False)),
        ("bypass_sense", 2, lambda z: dev(z, "UR")["bind"].update({"6": "VIN"})),
        ("force_open", 2, lambda z: dev(z, "UR")["bind"].pop("7")),
        ("missing_return", 2, lambda z: dev(z, "U1")["bind"].pop("1")),
        ("wrong_reference", 2, lambda z: dev(z, "U1")["bind"].update({"30": "VIN"})),
        ("wrong_return", 2, lambda z: dev(z, "U1")["bind"].update({"29": "V33"})),
        (
            "reference_shift",
            2,
            lambda z: dev(z, "UR")["package"]["sites"][5][3].__setitem__(0, 1700),
        ),
        (
            "different_capacitor",
            2,
            lambda z: dev(z, "C2").update(mpn="C0805C104K5RACTU"),
        ),
        (
            "unsupported_pulse",
            2,
            lambda z: z["electrical"]["reference"].update(ripple_verified=True),
        ),
        (
            "optimistic",
            2,
            lambda z: z["electrical"]["budget"].update(remaining_mv=0.09),
        ),
        (
            "reference_dc",
            2,
            lambda z: z["electrical"]["reference"].update(static_ppm=410),
        ),
        (
            "scheduling",
            2,
            lambda z: z["electrical"]["schedule"].update(min_delay_us=1010),
        ),
        ("unbound_rc", 2, lambda z: z["electrical"]["filter"].update(tau_max_us=22)),
        ("concealed_geometry", 2, lambda z: z.update(geometry_ok=not z["geometry_ok"])),
        ("wire_omitted", 2, lambda z: z["solution"]["routes"].pop()),
        ("missing_load", 2, lambda z: z["recommended_conditions"]["loads"].pop()),
        (
            "excess_power",
            2,
            lambda z: z["recommended_conditions"]["watts"].update({"UR.6": 0.05}),
        ),
        (
            "sense_ignored",
            2,
            lambda z: next(
                q
                for q in z["recommended_conditions"]["loads"]
                if q["sink"][0] == "UR.6"
            ).update(amps=0),
        ),
        (
            "current_doubled",
            2,
            lambda z: next(
                q
                for q in z["recommended_conditions"]["loads"]
                if q["sink"][0] == "UR.2"
            ).update(amps=0.009725),
        ),
    ]
    if not design["open"]:
        tests.extend(
            [
                ("zero_gnd_copper", 2, lambda z: wire(z, "GND").update(lines=[])),
                (
                    "zero_reference_copper",
                    2,
                    lambda z: wire(z, "VREF").update(lines=[]),
                ),
                ("stale_probe", 2, lambda z: dev(z, "UR")["at"].__setitem__(0, 1234)),
                ("unmodeled_neck", 2, lambda z: wire(z, "VREF").update(width_um=77)),
            ]
        )
    result = {}
    for name, i, fn in tests:
        q = deepcopy([data, source, design])
        fn(q[i])
        try:
            audit(*q, baseline)
        except (ValueError, dt.AuditError) as err:
            result[name] = str(err)
        else:
            raise ValueError("undetected " + name)
    return result


def portfolio(data, base, wrapper, request):
    """Bind the selected board to the fixed list of attempted combinations."""
    check(
        wrapper["spec"] == base
        and not any(wrapper[k] for k in ("production", "measured", "qualified")),
        "changed brief",
    )
    a = wrapper["recovery"]
    if request:
        check(
            request["recover"]
            and request.get("precision_conditions", {}) == a["conditions"],
            "changed review conditions",
        )
    check(
        not any(
            a[k]
            for k in (
                "accepted",
                "guaranteed",
                "measured",
                "qualified",
                "ripple_verified",
            )
        ),
        "unsupported conclusion",
    )
    items = a["rows"]
    pairs = [(R0, C0)] + [(r, c) for r, _, c, *_ in RC_ROWS]
    choices = list(product(("standard", "dual_ground", "paired"), pairs))
    check(len(items) == a["tried"] == len(choices), "omitted branch")
    rows = []
    allowed = []
    for k, ((kind, (rs, cf)), row) in enumerate(zip(choices, items)):
        check(
            row["index"] == k
            and row["front_end"] == dict(series=rs, filter=cf, reference=kind),
            "selection order",
        )
        check(
            row["connected"] + len(row["open"]) == 22
            and row["geometry_ok"] == (not row["open"]),
            "missing open nets",
        )
        b = budget(data, base, rs, cf)
        close(
            b["endpoint_trials"][-1]["trial"]["max_uv"],
            1e3 * row["budget"]["conditional_mv"],
            "branch RC budget",
        )
        e = row.get("assessment")
        if row["open"]:
            check(not e and row["status"] == "partial", "incomplete physical result")
        if e:
            check(
                e["board"] == row["key"]
                and not any(
                    e[i]
                    for i in ("guaranteed", "ripple_verified", "measured", "qualified")
                ),
                "unsupported physical result",
            )
            close(
                e["margin_uv"],
                1e3 * (base["max_input_error_mv"] - e["worst_mv"]),
                "reported board budget",
            )
            close(
                e["extra_leak_na"],
                a["conditions"].get("extra_leak_na", 0),
                "leakage condition",
            )
            close(
                e["extra_ref_ppm"],
                a["conditions"].get("extra_ref_ppm", 0),
                "drift condition",
            )
            if row["status"] == "conditional":
                check(
                    e["ok"]
                    and e["margin_uv"] >= 0
                    and (e["pulse_margin_mv"] is None or e["pulse_margin_mv"] >= 0),
                    "failing condition promoted",
                )
                allowed.append((e["worst_mv"], row["length_um"], row["vias"], k))
        rows.append(
            dict(
                index=k,
                status=row["status"],
                key=row["key"],
                open=row["open"],
                upstream_margin_uv=e["margin_uv"] if e else None,
            )
        )
    old = wrapper["design"]
    check(items[0]["key"] == old["key"] == wrapper["key"], "original board")
    result = dict(
        conditions=a["conditions"],
        status=a["status"],
        selected=a.get("selected"),
        rows=rows,
        scope="Each declared filter budget verified. Only baseline and any selected design have full geometry here. Upstream ground and pulse results are not an independent field validation.",
    )
    if not allowed:
        check(
            not a["conditional_screen"]
            and not a.get("candidate")
            and a.get("selected") is None,
            "invented candidate",
        )
        return result, base, old, 0
    win = min(allowed)[-1]
    check(
        a["conditional_screen"]
        and win == a["selected"]
        and a["candidate"]["key"] == a["key"] == items[win]["key"],
        "selection",
    )
    check(a["source"]["front_end"] == items[win]["front_end"], "chosen profile")
    close(a["worst_mv"], min(allowed)[0], "picked score")
    return result, a["source"], a["candidate"], win


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--book", type=Path, default=RC)
    a.add_argument("--design", type=Path, help="Detailed route output")
    a.add_argument(
        "--source", type=Path, help="Route request with optional explicit RC selection"
    )
    a.add_argument("--faults", action="store_true")
    a.add_argument("--cam", type=Path)
    a.add_argument(
        "--vendor",
        type=Path,
        nargs="+",
        help="One or more offline directories containing vendor PDF copies",
    )
    a.add_argument("--out", type=Path, required=True)
    args = a.parse_args()
    check(not args.faults or args.design, "faults require a design")
    check(not args.source or args.design, "unbound input")
    check(not args.cam or args.design, "unbound fabrication")
    book = merged(args.book)
    verify_cards(book)
    base = dt.read(BASE)
    report = dict(
        schema="PrecisionInputEvidence/1",
        status="HOLD",
        measured=False,
        qualified=False,
        limits=LIMITS,
        sources={
            "base": dt.digest(BASE),
            "precision": dt.digest(orig.BOOK),
            "rc": dt.digest(args.book),
        },
        filters=[
            budget(book, base, r, c)
            for r, c in [(R0, C0)] + [(r, c) for r, _, c, *_ in RC_ROWS]
        ],
        unresolved=[
            "ground endpoint and switching charge",
            "external reference current and ripple",
            "actual conversion common mode and bias",
            "capacitor leakage, ESR, DC and onset",
            "ground field, other nets, sensor, assembly and long term drift",
        ],
    )
    if args.vendor:
        for file, digest in DATASHEETS.items():
            choices = [p / file for p in args.vendor if (p / file).is_file()]
            check(
                choices and all(dt.digest(p) == digest for p in choices),
                "missing or altered source " + file,
            )
        report["vendor_sha256"] = DATASHEETS
    if args.design:
        design = dt.read(args.design)
        source = dt.read(args.source) if args.source else None
        report["sources"].update(
            design=dt.digest(args.design), request=dt.digest(args.source or BASE)
        )
        row = None
        if "recovery" in design:
            wrapper = design
            report["portfolio"], source, design, j = portfolio(
                book, base, wrapper, source
            )
            row = wrapper["recovery"]["rows"][j].get("assessment")
            if j:
                report["original"] = audit(book, base, wrapper["design"], base)
        elif "design" in design:
            check(
                source and design["conditions"] == source.get("preview_conditions", {}),
                "preview conditions",
            )
            check(
                not any(
                    design[k] for k in ("measured", "qualified", "ripple_verified")
                ),
                "preview status",
            )
            check(
                design["key"] == design["design"]["key"] == design["screen"]["key"],
                "preview identity",
            )
            row = design["screen"].get("assessment")
            design = design["design"]
        source = source or base
        report["design"] = audit(book, source, design, base)
        if args.cam:
            from cam_022 import verify

            solution = design["solution"]
            lib = dt.read(Path("library/hdi/index.json"))["entries"] | dt.verified(
                Path("library/hdi/parts23.json")
            )
            report["cam"] = verify(args.cam, solution["board"], solution["routes"], lib)
        if row:
            independent = report["design"]["copper"]["trial"][-1]["channels"]
            for calc, reported in zip(independent, row["channels"], strict=True):
                check(calc["channel"] == reported["channel"], "channel mixup")
                close(
                    calc["total_length_bound_ohm"], reported["series_ohm"], "gross path"
                )
        if args.faults:
            report["faults"] = mutations(book, source, design, base)
    dt.save(args.out, report)
    print(
        json.dumps(
            dict(
                status=report["status"],
                faults=len(report.get("faults", {})),
                key=report.get("design", {}).get("key"),
                open=report.get("design", {}).get("open"),
            )
        )
    )


if __name__ == "__main__":
    main()
