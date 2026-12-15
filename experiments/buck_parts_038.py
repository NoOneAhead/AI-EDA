"""Independent offline review of synchronous buck parts, divider envelopes and routed terminals."""

import argparse
from collections import Counter
from copy import deepcopy
from itertools import product
import math
from pathlib import Path
import re
import subprocess

from common_024 import EXE, enc, save, sha
from transceivers_033 import checked, parse
from usb_parts_032 import require, rejects

LIB = Path("library")
CARDS = LIB / "power/devices"
BOOK = LIB / "buck/parts.json"
REG = "LMR51420XFDDCR"
HEAD = "TSW-102-07-G-D"
BOOT, HF = "GRM188R71E104KA01D", "GRM188R71H104KA93D"
CI, CO = "GRM32ER71H475KA88L", "GRM32ER71E226KE15L"
# L, IRP40K, typical Isat10%, cold DCR maximum, load and divider candidates
CONFIG = {
    5.0: (
        "74437349100",
        1e-5,
        4.05,
        5.6,
        0.069,
        1.0,
        [[100000, 13700], [95300, 13000], [97600, 13300]],
    ),
    3.3: (
        "74437349082",
        8.2e-6,
        4.35,
        6,
        0.063,
        0.8,
        [[100000, 22100], [96500, 21500], [100000, 22300]],
    ),
}
IND = [row[0] for row in CONFIG.values()]


def resistor(r):
    s = (str(r // 1000) + "K" + str((r // 100) % 10)) if r != 100000 else "100K"
    return "TNPW0603" + s + "BYEA"


RES = {resistor(r): r for c in CONFIG.values() for pair in c[-1] for r in pair}
NAMES = [REG, HEAD, BOOT, HF, CI, CO, *IND, *sorted(RES)]


def fields(got, **values):
    for key, x in values.items():
        require(key in got and got[key] == x, f"{key} expected {x}")


def same(x, y, key):
    require(math.isfinite(x) and math.isclose(x, y, rel_tol=1e-10, abs_tol=1e-11), key)


def local_cards(device_dir):
    paths = {}
    for name in NAMES:
        file = name + ".json"
        if name == HEAD:
            paths[name] = LIB / file
        elif name in [BOOT, HF, CI, IND[0]]:
            paths[name] = CARDS / file
        else:
            paths[name] = device_dir / file
    return {k: checked(p) for k, p in paths.items()}, {
        k: sha(p) for k, p in paths.items()
    }


def standard_sites(name):
    if name == REG:
        return [[-1350, y, 1100, 600] for y in (950, 0, -950)] + [
            [1350, y, 1100, 600] for y in (-950, 0, 950)
        ]
    if name == HEAD:
        return [[x, y, 1800, 1800] for x in (-1270, 1270) for y in (1270, -1270)]
    if name in IND:
        site = [2725, 2950, 3500]
    elif name in RES:
        site = [800, 900, 1000]
    elif name in (CI, CO):
        site = [1550, 1300, 2800]
    else:
        site = [750, 800, 950]
    return [[s * site[0], 0, *site[1:]] for s in (-1, 1)]


def validate(book, parts, native=False):
    fields(
        book,
        schema="BuckParts/1",
        regulator=REG,
        headers={"power": HEAD},
        input_hf=HF,
        boot=BOOT,
        input_bulk=CI,
        output_bulk=CO,
        input_qty=2,
        output_qty=2,
        upper_ohm_range=[90000, 100000],
    )
    require(
        Counter(book["resistors"]) == Counter(RES.keys()) and set(parts) == set(NAMES),
        "parts pool",
    )
    require(
        [x["v"] for x in book["recommendations"]] == list(CONFIG), "recommendations"
    )
    for row in book["recommendations"]:
        m, inductance, irp, sat, dcr, _, pairs = CONFIG[row["v"]]
        fields(
            row,
            inductor=m,
            l_h=inductance,
            upper_ohm=pairs[0][0],
            lower_ohm=pairs[0][1],
            allowed_pairs_ohm=pairs,
        )
        fields(parts[m], route_keepout_um=[2500, 3500])
        fields(
            parts[m]["parameters"],
            l_h=inductance,
            tolerance=0.2,
            irp_40k_a=irp,
            isat_typ_a=sat,
            drop_fraction=0.1,
            dcr_max_ohm=dcr,
            reference_c=20,
            core_w=None,
        )
    for k, d in parts.items():
        fields(d, format=1, mpn=k)
        require(
            d["sources"] and any(x.startswith("https://") for x in d["sources"]),
            k + " sources",
        )
        pinmap = [(x["number"], x["name"], x["role"]) for x in d["pins"]]
        if k == HEAD:
            names, roles = "P1 P2 P3 P4", "passive " * 4
        elif k == REG:
            names, roles = (
                "GND SW VIN FB EN CB",
                "ground_in output power_in input input passive",
            )
        else:
            names, roles = "A B", "passive passive"
        require(
            pinmap
            == list(
                zip(
                    range(1, len(names.split()) + 1),
                    names.split(),
                    roles.split(),
                    strict=True,
                )
            ),
            k + " pins",
        )
        if native:
            p = parse(
                subprocess.check_output([EXE, "footprint", d["geometry"]], timeout=20)
            )
            sites = standard_sites(k)
            require(len(p["pads"]) == len(sites), "footprint count")
            for i, (pad, site) in enumerate(zip(p["pads"], sites, strict=True), 1):
                fields(
                    pad,
                    number=i,
                    copper=[site],
                    shape="circle" if k == HEAD else "rect",
                    drill=1020 if k == HEAD else 0,
                )
        if k in RES:
            fields(
                d["parameters"],
                r_ohm=RES[k],
                tolerance=0.001,
                tcr_ppm_per_k=10,
                rated_w=0.21,
                rated_v=100,
                reference_c=20,
            )
            fields(d, identity_basis="manufacturer_order_code")
    for k, value, rating in [
        (BOOT, 1e-7, 25),
        (HF, 1e-7, 50),
        (CI, 4.7e-6, 50),
        (CO, 22e-6, 25),
    ]:
        fields(
            parts[k]["parameters"],
            cap_f=value,
            rated_v=rating,
            tolerance=0.1,
            dielectric="X7R",
            effective_f=None,
        )
    fields(
        parts[REG],
        supply_mv=[4500, 36000],
        source_sha256="8cc7e8bc4ef9adbaaebf47d6059a847796b004ad3cd82ce99102a0fa590693ea",
    )
    fields(
        parts[REG]["parameters"],
        mode="FPWM",
        hz=500000,
        hz_min=450000,
        hz_max=560000,
        feedback_v=[0.591, 0.609],
        vfb_v=0.6,
        rated_a=2,
        fb_bias_max_na=50,
        fb_bias_test_v=1.2,
        peak_limit_a=[2.7, 3.5, 5.1],
        valley_limit_a=[1.7, 2.5, 3.4],
        high_ohm=0.12,
        low_ohm=0.07,
        iq_a=None,
        gate_nc=None,
        rise_ns=None,
        fall_ns=None,
    )


def envelope(rt, rb, *, bias_na=0, product_terms=True):
    # Independent errors of both resistors and both TCR signs, common temperature.
    samples = []
    for t, ta, tb, ca, cb, vfb, b in product(
        (0, 20, 75), (-1, 1), (-1, 1), (-1, 1), (-1, 1), (0.591, 0.609), (-1, 1)
    ):

        def scaled(r, tol, tc):
            p = 0.001 * tol
            q = 10e-6 * tc * (t - 20)
            return r * (1 + p + q + (p * q if product_terms else 0))

        top, bot = scaled(rt, ta, ca), scaled(rb, tb, cb)
        samples.append(vfb * (1 + top / bot) + b * bias_na * 1e-9 * top)
    return min(samples), max(samples)


def feedback(v):
    result = []
    for rt, rb in CONFIG[v][-1]:
        lo, hi = envelope(rt, rb)
        low_bias, high_bias = envelope(rt, rb, bias_na=50)
        result.append(
            dict(
                top=resistor(rt),
                bottom=resistor(rb),
                nominal_v=0.6 * (1 + rt / rb),
                v=[lo, hi],
                bias_sensitivity_v=[low_bias, high_bias],
                max_error=max(abs(x / v - 1) for x in (lo, hi)),
                residual_drop_mv=(low_bias - 0.97 * v) * 1000,
                positive_margin_mv=(1.03 * v - high_bias) * 1000,
            )
        )
    return sorted(result, key=lambda x: x["max_error"])


def ripple_sensitivity(v):
    # Estimate at nominal VOUT for comparison with the TI continuous mode equations.
    # Bias-induced inductance reduction is a sensitivity, not an asserted maximum.
    _, inductance, _, sat, dcr, load, _ = CONFIG[v]
    rows = []
    for bias in (1, 0.9):
        low = inductance * 0.8 * bias
        delta = v * (1 - v / 18) / (low * 450000)
        rms = math.hypot(load, delta / math.sqrt(12))
        esr = 0.005
        cmin = delta / (8 * 450000 * (0.05 - delta * esr))
        rows.append(
            dict(
                relative_bias_factor=bias,
                l_floor_h=low,
                delta_i_pp_a=delta,
                max_peak_a=load + delta / 2,
                ten_pct_valley_a=0.1 * load - delta / 2,
                ratio_to_rated=delta / 2,
                peak_limit_margin_a=2.7 - load - delta / 2,
                typ_isat_over_upper_limit_a=sat - 5.1,
                irms_a=rms,
                dcr_loss_w_at_20c_max_r=rms * rms * dcr,
                assumed_parallel_esr_ohm=esr,
                required_pair_effective_f_at_50mv=cmin,
                nominal_ripple_mv=1000 * delta * (esr + 1 / (8 * 450000 * 44e-6)),
            )
        )
    return rows


def winner(row):
    v = row["voltage_v"]
    require(v in CONFIG, "unexpected output")
    ind, _, _, _, _, rated, pairs = CONFIG[v]
    fields(
        row,
        regulator=REG,
        inductor=ind,
        rated_a=rated,
        input_hf=HF,
        input_caps=[CI, CI],
        boot=BOOT,
        output_caps=[CO, CO],
    )
    ref = feedback(v)[0]
    fields(row, top=ref["top"], bottom=ref["bottom"])
    d = row["divider"]
    require(len(d["options"]) == len(pairs), "hidden candidate")
    for (rt, rb), opt in zip(pairs, d["options"], strict=True):
        fields(opt, top=resistor(rt), bottom=resistor(rb), ohm=[rt, rb])
        same(opt["nominal_v"], 0.6 * (1 + rt / rb), "nominal error")
        lo, hi = opt["sensitivity_v"]
        # The original analytic selector used additive tolerance plus drift. Report
        # which model is present and independently preserve the product corners.
        spread = 1.001 * 1.00055 - 1
        guarded = (
            0.591 * (1 + rt * (1 - spread) / (rb * (1 + spread))),
            0.609 * (1 + rt * (1 + spread) / (rb * (1 - spread))),
        )
        guards = [envelope(rt, rb), guarded]
        require(
            any(abs(lo - a) + abs(hi - b) < 1e-10 for a, b in guards), "divider bounds"
        )
        same(
            opt["max_error"], max(abs(lo / v - 1), abs(hi / v - 1)), "corner accounting"
        )
    require(
        d["selected"] == min(d["options"], key=lambda x: x["max_error"]),
        "divider not best",
    )
    fields(d["selected"], top=ref["top"], bottom=ref["bottom"])
    same(
        row["ccm_peak_screen_a"],
        ripple_sensitivity(v)[0]["max_peak_a"],
        "peak estimate",
    )
    return [
        round(1e6 * (x - y), 6)
        for x, y in zip(d["selected"]["sensitivity_v"], ref["v"])
    ]


def rotate(x, y, deg):
    require(deg in (0, 90, 180, 270), "angle")
    return [(x, y), (-y, x), (-x, -y), (y, -x)][deg // 90]


def separation(point, a, b):
    x, y = point
    u, v = a
    dx, dy = b[0] - u, b[1] - v
    z = max(0, min(1, ((x - u) * dx + (y - v) * dy) / max(dx * dx + dy * dy, 1)))
    return math.hypot(x - u - z * dx, y - v - z * dy)


def zone(center, angle):
    rx, ry = map(abs, rotate(1250, 1750, angle))
    x, y = center
    rect = list(product((x - rx, x + rx), (y - ry, y + ry)))

    def delta(a, b, radius):
        # Segment vs box intersection in the two parameter slabs. If separated
        # the closest pair has an endpoint on the segment or a box vertex.
        low, high = 0.0, 1.0
        for q, z, u, r in zip(a, b, center, [rx, ry]):
            if q == z:
                if abs(q - u) > r:
                    break
            else:
                t, tmax = sorted(((u - r - q) / (z - q), (u + r - q) / (z - q)))
                low = max(low, t)
                high = min(high, tmax)
                if low > high:
                    break
        else:
            return -radius
        end = [
            math.hypot(max(0, abs(u - x) - rx), max(0, abs(v - y) - ry))
            for u, v in (a, b)
        ]
        return min(*end, *(separation(p, a, b) for p in rect)) - radius

    return delta


def audit_geometry(src, parts):
    g = src["geometry"]
    require(
        g["ok"] and src["geometry_ok"] and src["revision"] == g["revision"],
        "unresolved or stale geometry",
    )
    text = g["request"]["text"]
    ir = g["ir"]
    fields(ir, size_um=[70000, 48000], layers=4, nets=10, pins=60)
    decl = re.findall(r'^(\w+)\s*=\s*device\("([^"]+)"\)', text, re.M)
    mpn = dict(decl)
    pos = {id: (at, angle) for id, _, _, at, angle, _ in ir["parts"]}
    require(
        len(decl) == len(mpn) == len(ir["parts"]) == len(pos) == 23
        and set(pos) == set(mpn),
        "assembly or declaration mismatch",
    )
    pads = {
        pin: [net, loc, layer, size, hole, bore]
        for pin, net, loc, layer, size, hole, bore in ir["pads"]
    }
    require(len(pads) == len(ir["pads"]) == ir["pins"], "pad count")
    expect = Counter({REG: 2, HEAD: 3, CI: 4, CO: 4, HF: 2, BOOT: 2})
    for v in CONFIG:
        sel = feedback(v)[0]
        expect.update([sel["top"], sel["bottom"], CONFIG[v][0]])
    require(Counter(mpn.values()) == expect, "assembly material substitution")
    keep = {}
    for id, pkg, value, at, angle, face in ir["parts"]:
        name = mpn[id]
        d = parts[name]
        require(
            pkg == d["package"]
            and value == d["parameters"].get("value", name)
            and face == 1,
            id + " value or package",
        )
        for i, (x, y, w, h) in enumerate(standard_sites(name), 1):
            dx, dy = rotate(x, y, angle)
            size = list(map(abs, rotate(w, h, angle)))
            term = id + "." + str(i)
            require(
                term in pads
                and pads[term][1:]
                == [
                    [at[0] + dx, at[1] + dy],
                    1,
                    size,
                    name == HEAD,
                    1020 if name == HEAD else 0,
                ],
                term + " placement, drill or size",
            )
        if name in IND:
            dist = zone(at, angle)
            track = min(dist(a, b, w / 2) for _, _, a, b, w in ir["tracks"])
            drill = min(
                dist(e["at"], e["at"], e["tool"] / 2)
                for group in ir["drills"].values()
                for e in group
            )
            require(min(track, drill) > 0, "inductor restricted area")
            keep[id] = dict(track_clearance_um=track, tool_clearance_um=drill)
    require(
        min(x[4] for x in ir["tracks"]) >= 150
        and min(x["bore"] for group in ir["drills"].values() for x in group) >= 250,
        "process threshold",
    )

    def nodes(id):
        return [pads[f"{id}.{k + 1}"][0] for k in range(len(parts[mpn[id]]["pins"]))]

    def refs(pn):
        return [k for k in mpn if mpn[k] == pn]

    def unique(options):
        require(len(options) == 1, "missing or ambiguous component")
        return options[0]

    def pair(pn, node, last):
        return unique([id for id in refs(pn) if nodes(id) == [node, last]])

    def distance(a, b):
        return math.dist(pads[a][1], pads[b][1]) / 1000

    supplies = {(nodes(i)[0], nodes(i)[2]) for i in refs(REG)}
    require(len(supplies) == 1, "regulator rails")
    ground, vin = next(iter(supplies))
    require(
        all(nodes(i) == [vin, ground] for n in (CI, HF) for i in refs(n)),
        "input decoupling",
    )

    def header(rail):
        return unique(
            [id for id in refs(HEAD) if nodes(id) == [rail, ground, rail, ground]]
        )

    power = header(vin)
    nets = [ground, vin]
    branches = []
    for v in CONFIG:
        ind = unique(refs(CONFIG[v][0]))
        sw, out = nodes(ind)
        u = unique([i for i in refs(REG) if nodes(i)[1] == sw])
        gnd, _, supply, fb, en, cb = nodes(u)
        require((gnd, supply, en) == (ground, vin, vin), "enable or regulator power")
        boot = pair(BOOT, cb, sw)
        header_out = header(out)
        selected = feedback(v)[0]
        top = pair(selected["top"], out, fb)
        lower = pair(selected["bottom"], fb, ground)
        capacitors = [k for k in refs(CO) if nodes(k) == [out, ground]]
        require(len(capacitors) == 2, "output decoupling")
        nets.extend([sw, out, fb, cb])
        branches.append(
            dict(
                voltage_v=v,
                regulator=u,
                header=header_out,
                inductor=ind,
                top=top,
                bottom=lower,
                nearest_input_hf_mm=min(distance(u + ".3", h + ".1") for h in refs(HF)),
                two_nearest_input_bulk_mm=sorted(
                    distance(u + ".3", h + ".1") for h in refs(CI)
                )[:2],
                l_to_caps_mm=sorted(distance(ind + ".2", h + ".1") for h in capacitors),
                cb_to_boot_mm=distance(u + ".6", boot + ".1"),
                fb_to_resistors_mm=[
                    distance(u + ".4", top + ".2"),
                    distance(u + ".4", lower + ".1"),
                ],
                upper_to_connector_mm=min(
                    distance(top + ".1", header_out + pin) for pin in (".1", ".3")
                ),
            )
        )
    require(len(set(nets)) == 10 and all(nets), "branch short")
    return dict(
        input=power,
        branches=branches,
        keepout=keep,
        parts=len(mpn),
        terminals=len(pads),
        nets=len(set(nets)),
        revision=g["revision"],
        scope="Terminal graph and distances only. Shared VIN caps not assigned by name. Track and drill clearance to inductor rectangles excludes pours. Not a remote sense, continuity, current sharing, CAM or plane proof.",
    )


def audit(src, book, parts, hashes, digest):
    fields(src, measured=False, release=False, qualified=False, book_sha256=digest)
    d = src["design"]
    fields(d, interfaces=book, book_sha256=digest, parts=parts, sha256=hashes)
    require(
        sorted(row["voltage_v"] for row in d["branches"]) == sorted(CONFIG),
        "output voltages",
    )
    result = audit_geometry(src, parts)
    result["engine_minus_product_corner_uv"] = [winner(b) for b in d["branches"]]
    result["voids"] = check_voids(src["geometry"])
    return result


def rect_bounds(points):
    require(len(points) == 4 and all(len(p) == 2 for p in points), "unsupported patch")
    xs, ys = zip(*points)
    require(
        set(map(tuple, points)) == set(product((min(xs), max(xs)), (min(ys), max(ys))))
        and all(
            (x0 == x1) ^ (y0 == y1)
            for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1])
        ),
        "non-rectangular patch",
    )
    return min(xs), min(ys), max(xs), max(ys)


def check_voids(g):
    # Conservative independent verification of the requested copper rectangles.
    # Actual clipped polygon emission is outside this declaration-level check.
    patches = g["request"].get("reinforce", {}).get("patches", [])
    covered = 0
    for patch in patches:
        if patch["layer"] != 1:
            continue
        left, bottom, right, top = rect_bounds(patch["points"])
        holes = [rect_bounds(poly) for poly in patch["voids"]]
        for _, pkg, _, (x, y), angle, _ in g["ir"]["parts"]:
            if pkg != "LHMI":
                continue
            w, h = map(abs, rotate(1250, 1750, angle))
            if left >= x + w or right <= x - w or bottom >= y + h or top <= y - h:
                continue
            require(
                any(
                    xmin <= x - w and b <= y - h and r >= x + w and t >= y + h
                    for xmin, b, r, t in holes
                ),
                "missing inductor pour exclusion",
            )
            covered += 1
    return dict(
        rectangles=len(patches),
        overlapping_zones=covered,
        checked="Requested top side voids only. Verify final polygon artwork separately.",
    )


def book_faults(book, parts):
    errors = {}
    for k, key, v in [
        (REG, "mode", "PFM"),
        (REG, "fb_bias_test_v", 0.6),
        (REG, "feedback_v", [0.6, 0.6]),
        (REG, "iq_a", 0.00004),
        (CO, "effective_f", 22e-6),
        (CI, "rated_v", 25),
        (BOOT, "cap_f", 1e-6),
        (IND[0], "dcr_max_ohm", 0.065),
        (IND[1], "isat_typ_a", 12.2),
        (resistor(96500), "tcr_ppm_per_k", 5),
        (resistor(100000), "tolerance", 0.01),
    ]:
        vparts = deepcopy(parts)
        vparts[k]["parameters"][key] = v
        errors[k + "_" + key] = rejects(lambda: validate(book, vparts))
    for key in [
        "missing_pair",
        "invalid_lower",
        "uncertified_upper",
        "duplicate_pn",
        "wrong_switch_pin",
        "keepout_removed",
    ]:
        w = deepcopy(book)
        d = deepcopy(parts)
        b = w["recommendations"][0]
        if key == "missing_pair":
            b["allowed_pairs_ohm"].pop()
        elif key == "invalid_lower":
            b["allowed_pairs_ohm"][0][1] = 0
        elif key == "uncertified_upper":
            w["upper_ohm_range"][0] = 1
        elif key == "duplicate_pn":
            w["resistors"].append(w["resistors"][0])
        elif key == "wrong_switch_pin":
            d[REG]["pins"][1]["name"] = "CB"
        elif key == "keepout_removed":
            d[IND[1]]["route_keepout_um"] = [0, 0]
        errors[key] = rejects(lambda: validate(w, d))
    return errors


def assembly_faults(src, args, baseline):
    errors = {}
    tags = [
        "missing_contact",
        "regulator_sw",
        "feedback_short",
        "cross_power",
        "header_pair",
        "split_contact",
        "reference_drift",
        "tamper_selection",
        "missing_pair",
        "fake_signoff",
        "inductor_mirror",
        "stale_digest",
        "edge_track",
        "via_under_coil",
        "tiny_trace",
        "wrong_pin_rotation",
    ]
    if baseline["voids"]["overlapping_zones"]:
        tags.append("omit_pour_voids")
    for key in tags:
        w = deepcopy(src)
        d = w["design"]
        b = d["branches"][0]
        div = b["divider"]
        ir = w["geometry"]["ir"]
        row = baseline["branches"][0]
        reg = row["regulator"]
        pad = {p[0]: p for p in ir["pads"]}
        coil = row["inductor"]
        at, angle = next((p[3], p[4]) for p in ir["parts"] if p[0] == coil)
        if key == "missing_contact":
            ir["pads"].remove(pad[row["header"] + ".4"])
        elif key == "regulator_sw":
            pad[reg + ".2"][1] = pad[reg + ".6"][1]
        elif key == "feedback_short":
            pad[reg + ".4"][1] = pad[reg + ".1"][1]
        elif key == "cross_power":
            pad[row["top"] + ".1"][1] = pad[baseline["branches"][1]["top"] + ".1"][1]
        elif key == "header_pair":
            pad[row["header"] + ".3"][1] = pad[row["header"] + ".2"][1]
        elif key == "split_contact":
            pad[baseline["input"] + ".4"][1] = "unexpected"
        elif key == "reference_drift":
            div["options"][0]["sensitivity_v"][1] -= 0.001
        elif key == "tamper_selection":
            div["selected"] = max(div["options"], key=lambda o: o["max_error"])
        elif key == "missing_pair":
            div["options"].pop()
        elif key == "fake_signoff":
            w["qualified"] = True
        elif key == "inductor_mirror":
            pad[coil + ".1"][2] = pad[coil + ".2"][2]
        elif key == "stale_digest":
            d["sha256"][REG] = "0" * 64
        elif key == "edge_track":
            # Copper clips the window even though both endpoints and the centerline are outside.
            a, c = [rotate(x, 1800, angle) for x in [-4200, 4200]]
            ir["tracks"].append(
                [
                    "X",
                    1,
                    [i + j for i, j in zip(at, a)],
                    [i + j for i, j in zip(at, c)],
                    200,
                ]
            )
        elif key == "via_under_coil":
            next(item for group in ir["drills"].values() for item in group)["at"] = at
        elif key == "tiny_trace":
            ir["tracks"][0][4] = 100
        elif key == "wrong_pin_rotation":
            pad[reg + ".1"][4].reverse()
        elif key == "omit_pour_voids":
            for patch in w["geometry"]["request"]["reinforce"]["patches"]:
                patch["voids"] = []
        errors["assembly_" + key] = rejects(lambda: audit(w, *args))
    return errors


def report(bookpath, device_dir, assembly=None):
    book = checked(bookpath)
    parts, hashes = local_cards(device_dir)
    validate(book, parts, native=True)
    summary = dict(
        schema="BuckAudit/1",
        parts=len(parts),
        digests=hashes,
        book_sha256=sha(bookpath),
        branches=[
            dict(v=v, ranked=feedback(v), ripple=ripple_sensitivity(v)) for v in CONFIG
        ],
        rejected=book_faults(book, parts),
        nominal_load_w=sum(v * c[-2] for v, c in CONFIG.items()),
        qualified=False,
        measured=False,
        board_ripple_mv_pp=None,
        guaranteed_accuracy=None,
        verified_efficiency=None,
        assumptions=[
            "Leakage sensitivity at ±50 nA based on VFB=1.2 V only. No guarantee at 0.6 V.",
            "DC divider corners use 20 C as tolerance reference, 0..75 C range. VFB and independent resistor errors only. No load regulation or remote contact model.",
            "18 V input, 450 kHz, L initial minus 20 percent, optional 10 percent additional L reduction, 5 mohm aggregate ESR, nominal 44 uF.",
            "No 20 MHz transfer, effective capacitance, ESL, switch spike, loaded IQ or operating core-loss proof.",
        ],
    )
    summary["nominal_total_loss_budget_w"] = summary["nominal_load_w"] * (1 / 0.8 - 1)
    if assembly:
        src = parse(assembly.read_bytes())
        args = book, parts, hashes, summary["book_sha256"]
        report = audit(src, *args)
        summary.update(
            assembly=report,
            response_sha256=sha(assembly),
            reported_status=src.get("status"),
        )
        summary["rejected"].update(assembly_faults(src, args, report))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--book", type=Path, default=BOOK)
    parser.add_argument("--devices", type=Path, default=CARDS)
    parser.add_argument("--assembly", type=Path)
    parser.add_argument(
        "--out", type=Path, default=Path("build/s38/catalog/buck-audit.json")
    )
    opt = parser.parse_args()
    if (
        opt.out.resolve()
        in (opt.book.resolve(), opt.book.with_suffix(".sha256").resolve())
        or (opt.assembly and opt.assembly.resolve() == opt.out.resolve())
        or any(p.resolve() in opt.out.resolve().parents for p in (LIB, opt.devices))
    ):
        parser.error("output overlaps inputs")
    try:
        result = report(opt.book, opt.devices, opt.assembly)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        error = dict(error=type(exc).__name__, message=str(exc), qualified=False)
        save(opt.out, error)
        print(enc(error).decode())
        raise SystemExit(2)
    save(opt.out, result)
    print(
        enc(
            dict(
                parts=result["parts"],
                rejected=len(result["rejected"]),
                assembly=result.get("assembly", {}).get("parts"),
                reported_status=result.get("reported_status"),
                qualified=False,
            )
        ).decode()
    )
