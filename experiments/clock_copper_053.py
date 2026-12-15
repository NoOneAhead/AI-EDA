"""Reconstruct HSE copper from Gerber apertures on the same assembly receipt."""

from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
from shapely import LineString, Point, box, union_all
from cam_022 import parse_gerber, trans
from clock_fitted_055 import audit as fitted_clock
from clock_feedback_053 import FAMILY, edges, equal, need, one, packet, read, sha

# KEMET orderable C0G cases from the recorded source deck.
CAPS = {
    "C0805C120J5GACTU": (12, 0.05),
    "C0805C130J5GACTU": (13, 0.05),
    "C0805C150F5GACTU": (15, 0.01),
    "C0805C150J5GACTU": (15, 0.05),
    "C0805C160J5GACTU": (16, 0.05),
    "C0805C160F5GACTU": (16, 0.01),
    "C0805C180F5GACTU": (18, 0.01),
    "C0805C240F5GACTU": (24, 0.01),
}


def artwork(path):
    receipt = read(path / "receipt.json")
    manifest = read(path / "cam/manifest.json")
    for f in ("L1.gbr", "L2.gbr"):
        need(
            sha(path / "cam" / f) == manifest[f] == receipt["entries"]["cam/" + f],
            "CAM identity",
        )
    top, inner = (list(parse_gerber(path / "cam" / f)) for f in ("L1.gbr", "L2.gbr"))
    need(
        not any(m[0] for m in top) and not inner[0][0] and inner[0][1][0] == "R",
        "layer polarity",
    )
    return Counter(top), inner


def shape(m, n):
    _, (kind, x, y), p, q = m
    if q:
        need(kind == "C", "circular trace")
        return LineString([p, q]).buffer(x / 2, quad_segs=n)
    if kind == "C":
        return Point(p).buffer(x / 2, quad_segs=n)
    need(kind == "R", "rectangular land")
    return box(p[0] - x / 2, p[1] - y / 2, p[0] + x / 2, p[1] + y / 2)


def project(d, top, inner):
    t = d["timing"]
    a = t["copper"]
    board = d["board"]
    u = one(p for p in board["parts"] if p["id"] == d["mux"]["controller"])
    nets = [u["bind"][k] for k in ("5", "6")]
    need(nets == a["nets"] and nets[0] != nets[1], "HSE pin nets")
    need(board["planes"]["2"] == board["ground"], "reference conductor")
    actual = list(a["projections"])
    hse = []
    merged = Counter()
    for i, (name, areas) in enumerate(zip(nets, actual, strict=True)):
        path = one(q for q in d["routes"] if q["net"] == name)
        need(not path["vias"] and not path["probe"] and path["lines"], "HSE topology")
        width = board["rules"]["width_um"].get(name, board["line"])
        marks = []
        for j, (p, q, layer) in enumerate(path["lines"]):
            need(layer == 1 and p != q, "top route")
            w = path.get("width_um", {}).get(str(j), width)
            marks.append((False, ("C", w, w), tuple(p), tuple(q)))
        pins = []
        for part in board["parts"]:
            pkg = part["package"]
            for pad, _, _, local, g in pkg["sites"]:
                if part["bind"].get(pad) != name:
                    continue
                need(
                    not part["bottom"] and not pkg["lands"][g].get("pth_um"),
                    "HSE top pad",
                )
                dims = pkg["lands"][g]["size"]
                if part["rot"] % 180:
                    dims = dims[::-1]
                marks.append((False, ("R", *dims), trans(part, *local), None))
                pins.append(part["id"] + "." + pad)
        need(
            len(pins) == 3 and sorted(pins) == sorted(d["schematic"]["nets"][name]),
            "physical HSE endpoints",
        )
        merged.update(marks)
        need(not (merged - top), "Gerber pads and segments")
        ref = t["conditions"]["refs"][i]
        cap = one(p for p in board["parts"] if p["id"] == ref)
        need(
            cap["bind"] == {"1": name, "2": board["ground"]}
            and cap["mpn"] == d["schematic"]["bom"][ref] == t["current"]["mpn"],
            "fitted capacitor",
        )

        def calc(n):
            # L2 clearances surround all foreign pads. Their isolated dark
            # inner pads are not part of the contiguous ground plate.
            plate = shape(inner[0], n).difference(
                union_all([shape(x, n) for x in inner if x[0]])
            )
            copper = union_all([shape(x, n) for x in marks])
            need(copper.geom_type == "Polygon", "oscillator copper connected")
            return copper.area, copper.intersection(plate).area

        old = calc(96)
        total, over = calc(192)
        a0, a1, change = areas
        error = max(abs(total - a0), abs(over - a1))
        drift = max(abs(total - old[0]), abs(over - old[1]))
        need(error <= 4 and drift <= 4 and 0 <= change <= 1, "projection sensitivity")
        hse.append(
            dict(
                name=name,
                terminals=pins,
                shunt=ref,
                gerber_marks=len(marks),
                area_um2=total,
                overlap_um2=over,
                area_residual_um2=error,
                refinement_um2=drift,
            )
        )
    return hse


def loads(d, art):
    t = d["timing"]
    c = t["conditions"]
    deck = d["laminate"]
    need(c["anchor"] == {"stray_pf": 10, "dielectric_um": 180}, "plate baseline")
    need(c["ambient_c"] == [0, 75], "temperature model")
    er = deck["face_er"]
    gap = deck["face_um"]
    need(
        c["er"] == [er, er]
        and gap == c["test"]["face_um"]
        and c["dielectric_um"] == deck["dielectric_um"][0],
        "stack",
    )
    delta = [8.8541878128e-6 * er * q["overlap_um2"] * (1 / gap - 1 / 180) for q in art]

    def capacitance(x, y):
        return 1 / (1 / (x + delta[0]) + 1 / (y + delta[1])) + 10

    cards = CAPS.copy()
    if d["mux"]["mpn"] == FAMILY:
        cards = {k: v for k, v in cards.items() if 5 <= v[0] <= 20}
    rows = t["trials"]
    need(
        len(rows) == len(cards) and {x["mpn"] for x in rows} == set(cards),
        "HSE candidates",
    )
    ranks = []
    for z in rows:
        name = z["mpn"]
        nominal, tol = cards[name]
        need(
            z["source"]
            == "https://search.kemet.com/component-documentation/download/specsheet/"
            + name,
            "shunt source",
        )
        endpoints = [nominal * (1 + s * tol) * (1 + s * 0.0015) for s in (-1, 1)]
        values = [capacitance(a, b) for a, b in product(endpoints, repeat=2)]
        low, high = min(values), max(values)
        mid = capacitance(nominal, nominal)
        error = max(abs(low - 18), abs(high - 18))
        for x, y in zip(
            [nominal, *endpoints, mid, low, high, error],
            [
                z["cap_pf"],
                *z["cap_corners_pf"],
                z["nominal_pf"],
                *z["corner_pf"],
                z["max_abs_error_pf"],
            ],
            strict=True,
        ):
            equal(x, y)
        need(
            z["pull_ppm"] is None
            and z["mounted_hz"] is None
            and z["hypothetical_hse_hz"] is None,
            "unsupported crystal frequency",
        )
        need(z["bracket"] == (low <= 18 <= high), "load interval")
        ranks.append((error, abs(mid - 18), not z["unchanged"], name))
    choice = min(ranks)[-1]
    need(
        t["current"]["mpn"] == t["selected"]["mpn"] == choice and not t["changed"],
        "installed minimax shunts",
    )
    selected = one(z for z in rows if z["mpn"] == choice)
    for v, w in zip(t["current"]["corner_pf"], selected["corner_pf"], strict=True):
        equal(v, w)
    anchor = [18 + 10 - c for c in reversed(selected["corner_pf"])]
    proof = fitted_clock(d) if d["mux"]["mpn"] == FAMILY else None
    envelope = proof["m06"] if proof else {}
    return dict(
        mpn=choice,
        branches=len(rows),
        face_um=gap,
        relative_permittivity=er,
        estimated_pf=selected["corner_pf"],
        rated_pf=18,
        modeled_range_brackets_rated=selected["bracket"],
        anchor_for_18pf_at_some_corner_pf=anchor,
        assumed_anchor_pf=10,
        plate_change_per_side_pf=delta,
        actual_equivalent_pf=envelope.get("load_pf"),
        actual_hz=envelope.get("mounted_hz"),
        drive_limit_verified=envelope.get("drive_limit_verified"),
        scope="Parallel plate change only, 10 pF equivalent stray assumed at 180 um. Independent 0-75 C component corners. Omits absolute stray, fringing, drive, pin capacitance and motional data. Neither startup nor operating frequency certified.",
    )


def assembly(d):
    """Copper and envelope proximity for the clock group with actual local neighbors."""
    b = d["board"]
    u = one(p for p in b["parts"] if p["id"] == d["mux"]["controller"])
    osc = [u["bind"][k] for k in ("5", "6")]
    clock = {
        p["id"]
        for p in b["parts"]
        if p != u and set(p["bind"].values()).intersection(osc)
    }
    need(len(clock) == 3, "crystal and shunt pair")

    def geom(p):
        pkg = p["package"]
        margin = pkg["court"] + pkg["tolerance"]

        def turn(sz):
            return sz[::-1] if p["rot"] % 180 else sz

        def item(xy, w, h):
            return box(xy[0] - w / 2, xy[1] - h / 2, xy[0] + w / 2, xy[1] + h / 2)

        def feature(key, g, loc):
            land = pkg["lands"][g]
            point = trans(p, *loc)
            if land["rect"]:
                return item(point, *turn(land[key]))
            need(land[key][0] == land[key][1], "round lead")
            return Point(point).buffer(land[key][0] / 2, quad_segs=48)

        w, h = turn(pkg["body"])
        center = trans(p, *pkg.get("body_offset", [0, 0]))
        shapes = dict(
            body=item(center, w, h),
            courtyard=item(center, w + 2 * margin, h + 2 * margin),
        )
        for key in ["size", "mask"]:
            shapes[key] = union_all(
                [feature(key, g, loc) for _, _, _, loc, g in pkg["sites"]]
            )
        return shapes

    shapes = {p["id"]: geom(p) for p in b["parts"] if not p["bottom"]}
    result = {}
    for x in sorted(clock):
        row = {}
        for key, polygon in shapes[x].items():
            distance, other = min(
                (polygon.distance(q[key]), y) for y, q in shapes.items() if y != x
            )
            row[key] = dict(gap_um=distance, neighbor=other)
        need(row["courtyard"]["gap_um"] > 0, "clock package envelopes")
        need(row["size"]["gap_um"] >= b["gap"], "distinct package lands")
        need(row["mask"]["gap_um"] >= 80 and b["process"] == "ML23", "mask bridge")
        result[x] = row
    return result


def oscillator(d):
    chip = d["mux"]["mpn"]
    y = d["timing"]["contract"]["crystal"]
    need(y == "ABM7-8.000MHZ-D2Y-T", "resonator envelope")
    gain = d["timing"]["startup_at_rated_load"]
    drive = d["timing"]["drive"]
    gm = gain["gm_min_ma_v"]
    if chip == FAMILY:
        equal(gm, 10)
    result = []
    for rated, esr in [
        ("vendor_ESR", 100),
        ("only_if_series_resistance_is_Rm", 100 * (1 + 7 / 18) ** 2),
    ]:
        ratio = gm / (4000 * esr * (2 * 3.141592653589793 * 8e6 * 25e-12) ** 2)
        current = (100 / esr) ** 0.5
        if rated == "vendor_ESR":
            equal(gain["gain_ratio"], ratio)
            equal(drive["at_max_esr_rms_limit_ma"], current)
        result.append(
            dict(
                interpretation=rated,
                max_esr_ohm=esr,
                gain_at_rated_load=ratio,
                crystal_current_at_drive_max_ma_rms=current,
            )
        )
    return dict(
        part=y,
        sensitivities=result,
        scope="Equal matched capacitors at 18 pF load. First row uses vendor ESR. Second is conditional on the resistance being only motional. The two interpretations are separate and no actual current or calibrated startup is inferred.",
    )


def pull_bound(d, estimate):
    """Envelope without a guessed motional capacitance, AN2867 rev. 25 eq. 4."""
    lo, hi = estimate["estimated_pf"]
    cl = estimate["rated_pf"]
    need(0 < lo <= hi and cl > 0, "positive load")
    # Let A=Cm/2. The ratio (1+A/(C0+x))/(1+A/(C0+cl))
    # is a convex combination of 1 and (C0+cl)/(C0+x).
    # C0 >= 0 puts that second endpoint between 1 and cl/x.
    ratio = [min(1.0, cl / hi), max(1.0, cl / lo)]
    span = d["timing"]["contract"]["positive_ppm"] * 1e-6
    factors = [ratio[0] * (1 - span), ratio[1] * (1 + span)]
    hz = 8e6
    out = dict(
        source="https://www.st.com/resource/en/application_note/cd00221665.pdf#page=7",
        rated_hz=hz,
        assumed_span_ppm=span * 1e6,
        load_ratio=ratio,
        hse_model_hz=[hz * c for c in factors],
        scope="AN2867 Eq. 4 ratio only. Assumes positive motional capacitance, nonnegative fixed C0, same load convention, resonant steady state and reported parallel-plate estimate. No proof of actual stray, physical frequency, phase or startup.",
    )
    if d["mux"]["mpn"] != FAMILY:
        return out
    z = d["timing"]["contract"]["clock_tree"]["selected"]
    n = z["presc"] + 1
    dnf = z["dnf"]
    low = (z["scll"] + 1) * n
    high = (z["sclh"] + 1) * n
    total = low + high + 2 * (2 + dnf)
    need(
        total == 80 and not z["analog_filter"] and z["pclk_hz"] == 32000000,
        "counter identity",
    )
    line = edges(d)
    case = []
    for guard in (0.0, 0.30):
        # Same installed data delays, no re-optimization under pressure.
        t0 = 1e9 / z["pclk_hz"]
        tick_min = t0 / factors[1] - guard
        tick_max = t0 / factors[0] + guard
        nominal = t0 * total
        onset = line["release_to_input_low_threshold_min_ns"]
        start = line["shifted_references"]["onset_min_ns"]
        hold = (z["sdadel"] * n + dnf + 3) * tick_min - 300
        valid = 900 - (z["sdadel"] * n + dnf + 4) * tick_max - 300
        setup = (z["scldel"] + 1) * n * tick_min - 100 - 300
        a = low * tick_min - 1300
        b = high * tick_min - 600
        edge_low = (low + dnf + 2) * tick_min - 1300 - 300
        edge_high = (high + dnf + 2) * tick_min - 600 - line["wide_threshold_ns"]

        # Determine the minimum anchor that makes the upper-rate inequality
        # sufficient for the entire ratio envelope at the assumed onset.
        def minimum_anchor(delay):
            allowed = nominal / (nominal - delay + guard * total)
            if allowed < 1 + span:
                return None
            required = cl * (1 + span) / allowed
            return estimate["assumed_anchor_pf"] + required - lo

        slow = (total + 2) * tick_max + line["rise_30_70_ns"][1] + 300
        fast = total * tick_min + line["rise_30_70_ns"][0]
        case.append(
            dict(
                stress_per_tick_ns=guard,
                period_per_tick_ns=[tick_min, tick_max],
                no_extra_stretch_model_hz=[1e9 / slow, 1e9 / fast],
                conditional_rising_bound_hz=1e9 / (total * tick_min + onset),
                conditional_shifted_bound_hz=1e9 / (total * tick_min + start),
                sufficient_anchor_pf=minimum_anchor(onset),
                sufficient_shifted_anchor_pf=minimum_anchor(start),
                margins_ns=dict(
                    raw_low=a,
                    raw_high=b,
                    early_low=edge_low,
                    early_high=edge_high,
                    hold=hold,
                    valid=valid,
                    setup=setup,
                    remote=100 - tick_max,
                    filter=dnf * tick_min - 50,
                ),
                stress_is_absolute_period_spec=False,
            )
        )
    return dict(
        out,
        fixed_counter_sensitivity=case,
        installed_period_scope="At assumed 180 um calibration only. Shifted figure varies grounded nodes by 50mV. Minimum anchors are sufficient only for the passive upper rate; re-evaluate all other limits if anchor changes.",
    )


def inspect(d, top, inner):
    copper = project(d, top, inner)
    load = loads(d, copper)
    return dict(
        copper=copper,
        load=load,
        pull_envelope=pull_bound(d, load),
        assembly=assembly(d),
        oscillator=oscillator(d),
        qualified=False,
        measured=False,
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    d, inputs = packet(args.package)
    top, inner = artwork(args.package)
    y = inspect(d, top, inner)
    y["inputs"] = inputs
    if args.mutate:
        rejected = {}
        for label, patch in {
            "anchor": lambda x: x["timing"]["conditions"]["anchor"].update(stray_pf=18),
            "missing": lambda x: x["timing"]["trials"].pop(),
            "fabricated": lambda x: x["timing"]["trials"][0].update(mounted_hz=8000000),
            "plane": lambda x: x["timing"]["copper"]["projections"][0].__setitem__(
                1, 0
            ),
            "identity": lambda x: x["timing"]["conditions"]["refs"].reverse(),
            "width": lambda x: one(
                t for t in x["routes"] if t["net"] == x["timing"]["copper"]["nets"][0]
            ).update(width_um={"0": 999}),
        }.items():
            bad = deepcopy(d)
            patch(bad)
            try:
                inspect(bad, top, inner)
            except (KeyError, ValueError) as error:
                rejected[label] = str(error)
            else:
                raise AssertionError(label)
        y["rejected"] = rejected
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(y, f, indent=2, allow_nan=False)
    print(inputs["revision"], len(y.get("rejected", {})), y["load"]["estimated_pf"])


if __name__ == "__main__":
    main()
