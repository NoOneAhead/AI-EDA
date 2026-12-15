"""Traceable nominal DFM and DFA, plus separate manufacturing sensitivities."""

import argparse
import json
import math
from copy import deepcopy
from pathlib import Path

from fixture_window_052 import (
    linked,
    nominal,
    rb,
    sha,
    read,
    check,
    WINDOW as FIXTURE_WINDOW,
)

WINDOW = dict(
    FIXTURE_WINDOW, stencil_um=100, stencil_thickness_error_um=10, min_area_ratio=0.66
)


def process(x, w):
    d = x["design"]
    b = d["board"]
    common = x["receipt"]["execution"]["common"]
    fab = x["fab"]
    f = fab["fab"]
    cu = fab["copper"]
    src = x["source"]
    spec = x["process"]
    lib = Path("library/laminate/choices.json").read_bytes()
    book = read(lib)
    profile = src["laminate"]
    check(
        src["stock_provenance"]
        == dict(source=book["source"], scope=book["scope"], sha256=sha(lib))
        and profile in book["choices"]
        and profile["vendor"] == "APTPCB"
        and f["build"]["catalog"] == "APTPCB-4L-" + str(profile["entry"]).zfill(2)
        and b["copper"] == profile["copper_um"] == spec["copper_um"]
        and b["dielectric"] == profile["dielectric_um"] == spec["dielectric_um"]
        and b["through_um"] == profile["through_um"]
        and src["board"] == d["board"]
        and src["routes"] == d["routes"],
        "E_LAMINATE_BINDING",
    )
    check(
        common["solder_mask"] == "both"
        and common["finish"] == "ENIG"
        and spec["sequence"].endswith("mask per drill_table / ENIG")
        and common["outline"] == "rect",
        "E_FINISH",
    )
    check(
        len(b["copper"]) == 4 and b["copper"] == [35] * len(b["copper"]),
        "E_STACK_WEIGHT",
    )
    check(fab["nominal_geometry_ok"] and fab["assembly"]["ok"], "E_ASSEMBLY")
    check(not f["blockers"], "E_PROCESS_BLOCKERS", f["blockers"])
    check(
        cu["min_trace_um"] >= max(127, common["minimum_trace_gap_mm"][0] * 1000)
        and cu["min_copper_clear_um"] + 1e-6
        >= max(127, common["minimum_trace_gap_mm"][1] * 1000)
        and cu["mask_bridge_um"] >= 100
        and cu["min_edge_um"] + 1e-6 >= b["rules"]["edge_um"]
        and cu["mask_foreign_clear_um"] >= 75,
        "E_NOMINAL_FAB",
    )
    n = len(b["copper"])
    fill = cu["copper_fill"]
    paired = []
    for i in range(1, n // 2 + 1):
        j = n + 1 - i
        a, z = fill[i], fill[j]
        check(min(a, z) > 0 and max(a, z) <= 1, "E_FILL")
        paired.append(
            dict(
                layers=[i, j],
                plane_fractions=[a, z],
                absolute_percentage_points=100 * abs(a - z),
                relative_to_larger_pct=100 * abs(a - z) / max(a, z),
            )
        )
    check(
        all(100 * fill[i] > profile["residual_inner_pct_min"] for i in range(2, n)),
        "E_RESIDUAL",
    )
    check(
        all(r["absolute_percentage_points"] <= 15 for r in paired), "E_COPPER_BALANCE"
    )
    # Examine enclosed bare regions BEFORE applying the holes. A minimum-diameter
    # disc with no room inside an isolated cavity warrants additional review.
    import shapely as sh

    cavities = []
    for i in (1, n):
        art = sh.union_all([rb.geometry(c) for c in x["parsed"][f"L{i}"]])
        for island in sh.get_parts(art):
            for ring in island.interiors:
                opening = sh.Polygon(ring).difference(art)
                if not opening.is_empty and opening.buffer(-63.5).is_empty:
                    cavities.append(
                        dict(layer=i, bounds_um=opening.bounds, area_um2=opening.area)
                    )
    aspect_limit = min(spec["policy"]["aspect_milli"] / 1000, 10)
    nominal_thickness = f["build"]["finished_nominal_um"]
    high = nominal_thickness + max(100, nominal_thickness * 0.10)
    delta = w["bore_diameter_um"]
    shift = w["hole_axis_um"] * math.sqrt(2)
    mask_shift = w["mask_axis_um"] * math.sqrt(2)
    check(
        cu["min_tent_clear_um"] >= shift + mask_shift + delta / 2
        and cu["hole_gap_um"] >= spec["policy"]["hole_gap"] + delta + 2 * shift
        and cu["min_drill_foreign_clear_um"] >= shift + delta / 2 + b["gap"],
        "E_DRILL_WINDOW",
    )
    limits = []
    header_fit = []
    pitch = 2540
    for p in x["assembly"]["parts"]:
        if p["header"]:
            # Check grid, pair spacing and numbering against actual artwork.
            check(len(p["pins"]) >= 2 and len(p["pins"]) % 2 == 0, "E_HEADER_FRAME")
            pins = {i["id"]: i["at"] for i in p["pins"]}
            first = pins[p["id"] + ".1"]
            for j in range(len(pins)):
                dx, dy = nominal.oracle.dt.turn(
                    pitch * (j // 2), -pitch * (j % 2), p["rotation"]
                )
                check(
                    pins[p["id"] + "." + str(j + 1)] == [first[0] + dx, first[1] + dy],
                    "E_HEADER_GRID",
                    p["id"],
                )
    for row in spec["drill_table"]:
        h = row["hole"]
        low = h["finished"] - delta
        check(
            low >= max(150, 1000 * common["min_finished_via_mm"])
            and high / low <= aspect_limit,
            "E_HOLE_LIMIT",
            h["at"],
        )
        tool_ring = (h["land"] - h["tool"]) / 2
        retained = tool_ring - shift
        check(
            tool_ring >= 127 and retained >= spec["policy"]["ring"], "E_RING", h["at"]
        )
        limits.append(
            dict(
                at_um=h["at"],
                min_finished_um=low,
                aspect_high=high / low,
                nominal_tool_ring_um=tool_ring,
                shifted_tool_ring_um=retained,
                shifted_max_bore_ring_um=(h["land"] - h["finished"] - delta) / 2
                - shift,
                shifted_enlarged_tool_ring_um=retained - delta / 2,
            )
        )
        if row.get("component_terminal"):
            check(
                h["finished"] == 1020 and row["finish"] == "plated_open", "E_HEADER_PAT"
            )
            header_fit.append(
                dict(
                    pin=row["component_terminal"],
                    nominal_post_diagonal_um=640 * math.sqrt(2),
                    radial_min_hole_to_ref_um=(low - 640 * math.sqrt(2)) / 2,
                    plus_hole_position_um=(low - 640 * math.sqrt(2)) / 2 - shift,
                )
            )
    check(len(header_fit) == fab["copper"]["header_holes"] > 0, "E_HEADER_CENSUS")
    stencil = []
    for i in (1, n):
        for dark, shape, width, height, at, to in x["parsed"][f"Paste{i}"]:
            check(dark and shape == "rect" and to is None, "E_PASTE_SHAPE")
            u, v = (
                width - 2 * w["aperture_edge_error_um"],
                height - 2 * w["aperture_edge_error_um"],
            )
            thickness = w["stencil_um"] + w["stencil_thickness_error_um"]
            check(min(u, v, thickness) > 0, "E_STENCIL_SIZE")
            ar = u * v / (2 * (u + v) * thickness)
            check(ar >= w["min_area_ratio"], "E_STENCIL_RELEASE", at)
            stencil.append(
                dict(
                    at_um=list(at), face=i, minimum_size_um=[u, v], worst_area_ratio=ar
                )
            )
    check(len(stencil) == fab["parts"]["smd_pads"] > 0, "E_STENCIL_COUNT")
    # TSW data give a nominal tail, not a sufficient worst-case post bound.
    # The drill tool and finished-bore tolerances describe different stages.
    gaps = list(f["missing_evidence"])
    if cavities:
        gaps.append("ENCLOSED_SAME_NET_CAVITY")
    if min(row["plus_hole_position_um"] for row in header_fit) < 0:
        gaps.append("HEADER_TOLERANCE_AND_COMPLIANCE")
    if any(row["relative_to_larger_pct"] > 15 for row in paired):
        gaps.append("COPPER_BALANCE_DENOMINATOR")
    if (
        min(row["shifted_enlarged_tool_ring_um"] for row in limits)
        < spec["policy"]["ring"]
    ):
        gaps.append("DRILL_OVERSIZE_VS_FINISHED_BORE")
    return dict(
        stack=profile,
        verified_catalog=f["build"]["catalog"],
        nominal=f["checked_nominal"],
        paired_copper=paired,
        minimum_tent_to_mask_um=cu["min_tent_clear_um"]
        - shift
        - mask_shift
        - delta / 2,
        edge_cu_after_outline_um=cu["min_edge_um"] - w["outline_um"],
        cavities=cavities,
        missing=gaps,
        board_high_um=high,
        aspect_limit=aspect_limit,
        drill_summary={
            k: min(row[k] for row in limits)
            for k in limits[0]
            if k.endswith("_um") and k != "at_um"
        },
        aspect_max=max(row["aspect_high"] for row in limits),
        drills=len(limits),
        pin_fit=header_fit,
        stencil_count=len(stencil),
        worst_stencil=min(stencil, key=lambda r: r["worst_area_ratio"]),
    )


def acceptance_window(x):
    common = x["receipt"]["execution"]["common"]
    b = x["design"]["board"]
    # Keep the original public contract, including electrical and compute terms.
    public = read(Path("examples/acceptance/public.json").read_bytes())
    check(common == public["common"], "E_COMMON")
    req = x["receipt"]["execution"]["brief"]
    projects = [p for p in public["projects"] if p["requirement"] == req["text"]]
    check(len(projects) == 1, "E_REQUIREMENT")
    p = projects[0]
    check(
        req["layers"] == p["layers"] == len(b["copper"])
        and req["size_mm"] == p["size_mm"]
        and b["size"] == [1000 * v for v in p["size_mm"]],
        "E_FROZEN_OUTLINE",
    )
    fab = x["fab"]
    check(
        fab["assembly"]["ok"]
        and fab["parts"]["pins"] == fab["assembly"]["pin_positions"]
        and fab["assembly"]["verified_headers"] > 0
        and fab["parts"]["smd_pads"] + fab["copper"]["header_holes"]
        == fab["parts"]["pins"],
        "E_ASSEMBLY_COUNTS",
    )
    marks = fab["parts"]["marks"]
    headers = 0
    for part in x["assembly"]["parts"]:
        if not part["header"] and not part["polar"]:
            continue
        pins = part["pins"]
        if part["header"]:
            check(
                any(pin["net"] == b["ground"] for pin in pins)
                and marks[part["id"] + ".1"] == "1",
                "E_HEADER_RETURN",
            )
            headers += 1
        else:
            check({marks[pin["id"]] for pin in pins} == {"K", "A"}, "E_LED_POLARITY")
    check(headers == fab["assembly"]["verified_headers"], "E_HEADER_COUNT")
    return dict(
        public_input_sha256=sha(Path("examples/acceptance/public.json").read_bytes()),
        project=p["id"],
        size_um=b["size"],
        layers=len(b["copper"]),
        mask=common["solder_mask"],
        finish=common["finish"],
        connector_pitch_um=2540,
        header_count=headers,
        pad_count=fab["parts"]["pins"],
        nominal_trace_gap_um=[
            fab["copper"]["min_trace_um"],
            fab["copper"]["min_copper_clear_um"],
        ],
        nominal_edge_copper_um=fab["copper"]["min_edge_um"],
        nominal_body_gap_um=fab["parts"]["body_gap_um"],
        nominal_edge_body_um=fab["parts"]["body_edge_um"],
        mask_bridge_um=fab["copper"]["mask_bridge_um"],
        min_opening_to_foreign_copper_um=fab["copper"]["mask_foreign_clear_um"],
        elsewhere=dict(
            ambient_c=common["ambient_c"],
            max_temperature_rise_c=common["max_temperature_rise_c"],
            dc_path_drop_fraction_max=common["dc_path_drop_fraction_max"],
            dft="fixture_window_052",
            budget="cold_052",
        ),
    )


def mutation_suite(x):
    failed = {}

    def reject(label, code, apply=None, w=WINDOW):
        data = deepcopy(x)
        if apply:
            apply(data)
            check(data != x, "E_NO_MUTATION", label)
        try:
            acceptance_window(data)
            process(data, w)
        except ValueError as exc:
            check(str(exc).split()[0] == code, "E_WRONG_DIAGNOSTIC", (label, str(exc)))
            failed[label] = code
            return
        raise ValueError("accepted mutation " + label)

    def missing_reference(y):
        header = next(p for p in y["assembly"]["parts"] if p["header"])
        for pin in header["pins"]:
            if pin["net"] == y["design"]["board"]["ground"]:
                pin["net"] = ""

    def shortened_pitch(y):
        p = next(p for p in y["assembly"]["parts"] if p["header"])
        p["pins"][1]["at"][0] += 1

    def reverse_led(y):
        pin = next(k for k, v in y["fab"]["parts"]["marks"].items() if v == "K")
        y["fab"]["parts"]["marks"][pin] = "A"

    reject(
        "altered_requirement",
        "E_REQUIREMENT",
        lambda y: y["receipt"]["execution"]["brief"].update(text=""),
    )
    reject(
        "weaker_rule",
        "E_COMMON",
        lambda y: y["receipt"]["execution"]["common"].update(min_finished_via_mm=0.20),
    )
    reject(
        "wider_outline",
        "E_FROZEN_OUTLINE",
        lambda y: y["design"]["board"]["size"].reverse(),
    )
    reject(
        "stale_build",
        "E_LAMINATE_BINDING",
        lambda y: y["source"]["stock_provenance"].update(sha256="0" * 64),
    )
    reject(
        "wrong_stack",
        "E_LAMINATE_BINDING",
        lambda y: y["source"]["laminate"].update(entry=0),
    )
    reject(
        "wrong_copper",
        "E_LAMINATE_BINDING",
        lambda y: y["process"].update(copper_um=[70] * 4),
    )
    reject("finish", "E_FINISH", lambda y: y["process"].update(sequence="HASL"))
    reject(
        "mask_dam",
        "E_NOMINAL_FAB",
        lambda y: y["fab"]["copper"].update(mask_bridge_um=99),
    )
    reject(
        "layer_gap",
        "E_NOMINAL_FAB",
        lambda y: y["fab"]["copper"].update(min_copper_clear_um=149),
    )
    reject("stencil_missing", "E_STENCIL_COUNT", lambda y: y["parsed"]["Paste1"].pop())
    reject("stencil_thick", "E_STENCIL_RELEASE", w=dict(WINDOW, stencil_um=250))
    reject(
        "stencil_size", "E_STENCIL_SIZE", w=dict(WINDOW, aperture_edge_error_um=1000)
    )
    reject(
        "hole_diameter",
        "E_HOLE_LIMIT",
        lambda y: next(
            r for r in y["process"]["drill_table"] if not r.get("component_terminal")
        )["hole"].update(finished=250),
    )
    reject(
        "drill_clearance",
        "E_DRILL_WINDOW",
        lambda y: y["fab"]["copper"].update(min_tent_clear_um=100),
    )
    reject(
        "annulus",
        "E_RING",
        lambda y: y["process"]["drill_table"][0]["hole"].update(land=400),
    )
    reject(
        "wrong_header_hole",
        "E_HEADER_PAT",
        lambda y: next(
            r for r in y["process"]["drill_table"] if r.get("component_terminal")
        )["hole"].update(finished=1000),
    )
    reject(
        "imbalance",
        "E_COPPER_BALANCE",
        lambda y: y["fab"]["copper"]["copper_fill"].update({1: 1.0}),
    )
    reject(
        "inner_fill",
        "E_RESIDUAL",
        lambda y: y["fab"]["copper"]["copper_fill"].update({2: 0.60}),
    )
    reject(
        "assembly_count",
        "E_ASSEMBLY_COUNTS",
        lambda y: y["fab"]["assembly"].update(pin_positions=0),
    )
    reject("header_reference", "E_HEADER_RETURN", missing_reference)
    reject("header_pitch", "E_HEADER_GRID", shortened_pitch)
    reject("led_mark", "E_LED_POLARITY", reverse_led)
    return failed


def audit(package, mutate=False):
    x = linked(package)
    contract = acceptance_window(x)
    window = process(x, WINDOW)
    f = x["fab"]["fab"]
    return dict(
        board=x["design"]["key"],
        revision=x["receipt"]["revision"],
        receipt_sha256=x["fab"]["package_sha256"],
        method_sha256=sha(Path(__file__).read_bytes()),
        units="um",
        window_assumptions=WINDOW,
        conditions=contract,
        checks=window,
        nominal_design="PASS"
        if f["checked_nominal"]
        and not f["blockers"]
        and not f["missing_evidence"]
        and not window["cavities"]
        else "UNKNOWN",
        additional_tolerance_screen="UNKNOWN"
        if window["missing"]
        else "within_stated_model",
        unresolved=window["missing"],
        unverified_process=f["unverified"],
        mutations=mutation_suite(x) if mutate else {},
        production="UNKNOWN",
        functional_test="UNKNOWN",
        certification="UNKNOWN",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    report = audit(args.package, args.mutate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(report, fp, ensure_ascii=False, allow_nan=False, indent=2)
        fp.write("\n")
    print(
        report["revision"],
        report["nominal_design"],
        report["additional_tolerance_screen"],
        len(report["mutations"]),
    )
