"""Independent EP, plane, process and assembly checks on the USB UART QFN28 branch."""

import argparse
from collections import Counter
from copy import deepcopy
from itertools import combinations
from math import hypot, dist, sqrt
from pathlib import Path

from shapely import Point, LineString
import cam_022 as cam
import finish_051
import delivery_042 as dt
from delivery_042 import require, match
import usb_review_046 as base
from probe_revision_043 import trace_extra

SILABS = (
    "https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf#page=35"
)
FACTORY = "https://jlcpcb.com/capabilities/Capabilities"
BRIDGE = "CP2102N-A02-GQFN28"
FINISH = finish_051.FINISH


def record(q, book):
    d = base.usb.deck_check(q, book)
    match(d["issues"], [], "CAD", "source package")
    ref = d["contract"]["bridge"]
    u = dt.unique((p["id"], p) for p in q["board"]["parts"])[ref]
    match(
        (q["bom"][ref], u["mpn"], u["bottom"]),
        (BRIDGE, BRIDGE, False),
        "PROFILE",
        "QFN28",
    )
    land = u["package"]["lands"]["29"]
    role = next(x for x in u["package"]["sites"] if x[0] == "29")
    match(
        (role, u["bind"]["29"]),
        (["29", "GND", "ground", [0, 0], "29"], q["board"]["ground"]),
        "EP",
        "ground",
    )
    artwork = book["parts"][BRIDGE]["ep"]
    match(
        (
            artwork["mask_clearance_min_um"],
            artwork["stencil_thickness_um"],
            artwork["chamfer_um"],
            artwork["paste_square_um"],
            artwork["paste_pitch_um"],
            artwork["source"],
        ),
        (60, 125, 350, 1200, 1500, SILABS),
        "SOURCE",
        "Table 6.2",
    )
    match(
        (
            land["rect"],
            land["size"],
            land["mask"],
            land["paste"],
            sorted(land["paste_offsets"]),
        ),
        (
            True,
            [3350] * 2,
            [3470] * 2,
            [1200] * 2,
            [[x, y] for x in (-750, 750) for y in (-750, 750)],
        ),
        "WINDOW",
        "EP",
    )
    if "chamfer_um" in land:
        cut = artwork["chamfer_um"]
        match(land["chamfer_um"], [-cut, cut], "CHAMFER", "pin 1")
    return u, land


def holes(u, land, policy, deck):
    profile = []
    array = land.get("vip_um", [])
    require(0 < len(array) <= 64, "EP", "VIP array required")
    for item in array:
        require(
            len(item) == 5 and all(type(n) is int for n in item), "VIP", "coordinates"
        )
        x, y, tool, finished, land_diam = item
        require(
            tool >= policy["min_tool"]
            and finished >= max(250, deck["min_finished_um"])
            and tool - finished == 40
            and (land_diam - tool) / 2
            >= policy["ring"] + policy["registration"] + policy["etch"],
            "BARREL",
            "20 um plated wall",
        )
        require(800000 <= policy["aspect_milli"] * finished, "ASPECT", "through barrel")
        # Deliberately use all four chamfers as the placement envelope. The supplier drawing has one.
        edge = (
            min(1675 - max(abs(x), abs(y)), (3000 - abs(x) - abs(y)) / sqrt(2))
            - land_diam / 2
        )
        require(edge >= 0, "CONTAINMENT", "corner cut")
        nearest = min(
            hypot(max(abs(x - sx) - 600, 0), max(abs(y - sy) - 600, 0))
            for sx, sy in land["paste_offsets"]
        )
        profile.append(
            dict(
                at=cam.trans(u, x, y),
                tool_um=tool,
                finished_um=finished,
                diameter_um=land_diam,
                land_clearance_to_edge_um=edge,
                tool_edge_to_stencil_um=nearest - tool / 2,
                bore_edge_to_stencil_um=nearest - finished / 2,
                centre_inside_paste=nearest == 0,
            )
        )
    dt.unique((r["at"], r) for r in profile)
    return profile


def mechanical(tech, profile, ref, legacy):
    match(tech["review_only"], True, "CLAIM", "CAM")
    expected = {r["at"]: r for r in profile}
    actual = dt.unique((tuple(row["hole"]["at"]), row) for row in tech["drill_table"])
    vip = {xy: r for xy, r in actual.items() if "component_terminal" in r}
    match(set(vip), set(expected), "VIP", "all and only fixed holes")
    for xy, row in actual.items():
        h = row["hole"]
        match(
            (h["drill"], h["first"], h["last"], h["plate"], row["depth_um"]),
            ("through", 1, 4, 20, 800),
            "BARREL",
            xy,
        )
        match(
            (h["tool"] - h["finished"], row["annulus_um"]),
            (40, (h["land"] - h["tool"]) / 2),
            "BARREL",
            xy,
        )
        match(
            (h["vip"], h["filled"], h["capped"]),
            (xy in expected,) * 3,
            "VIP_FINISH",
            xy,
        )
        require(
            not h.get("nfp") and not h.get("backdrill"),
            "PROFILE",
            "four-layer through only",
        )
        if xy in expected:
            p = expected[xy]
            match(
                (row["component_terminal"], row["assembly"]),
                (ref + ".29", "filled_capped"),
                "VIP_FINISH",
                xy,
            )
            match(
                (h["tool"], h["finished"], h["land"]),
                (p["tool_um"], p["finished_um"], p["diameter_um"]),
                "BARREL",
                xy,
            )
    valid = (
        tech["mechanical"] == "see mechanical_finish and drill_table"
        and tech.get("mechanical_finish") == FINISH
        and "fill and cap component VIP" in tech["sequence"]
        and "mask per drill_table" in tech["sequence"]
    )
    if valid:
        for xy, row in actual.items():
            match(
                row.get("finish"),
                "filled_capped" if xy in expected else "tented_both_sides",
                "HOLE_FINISH",
                xy,
            )
    if not valid:
        require(
            legacy
            and "mechanical_finish" not in tech
            and tech["mechanical"] == "tented both sides",
            "FINISH_CONFLICT",
            "global mechanical instruction",
        )
    clearance = min(
        dist(a, b) - (actual[a]["hole"]["tool"] + actual[b]["hole"]["tool"]) / 2
        for a, b in combinations(actual, 2)
    )
    require(clearance >= tech["policy"]["hole_gap"], "PAIR", "local hole gap")
    return dict(
        fixed_vips=len(profile),
        ordinary_mechanical=len(actual) - len(profile),
        min_hole_gap_um=clearance,
        global_finish="consistent" if valid else "FAIL_tent_conflicts_with_fixed_VIP",
        hole_locations=profile,
        covered_centres=sum(z["centre_inside_paste"] for z in profile),
        apertures_touching_tool=sum(z["tool_edge_to_stencil_um"] <= 0 for z in profile),
        min_edge_to_ep_um=min(z["land_clearance_to_edge_um"] for z in profile),
        actual_cap_planarity=None,
        material_filled=None,
        supplier_authorized=False,
    )


def artwork(u, land, profile, tech, files):
    centre = cam.trans(u, 0, 0)
    match(files["L1"][(False, cam.pad_tool(u, land, "size"), centre, None)], 1, "FLASH", "EP")
    match(files["Mask1"][(False, cam.pad_tool(u, land, "mask"), centre, None)], 1, "FLASH", "NSMD")
    for x, y in land["paste_offsets"]:
        match(
            files["Paste1"][(False, ("R", 1200, 1200), cam.trans(u, x, y), None)],
            1,
            "STENCIL",
            "window",
        )
    actual = {tuple(row["hole"]["at"]): row["hole"] for row in tech["drill_table"]}
    expected = Counter(("PTH", 1, 4, x, y, h["tool"]) for (x, y), h in actual.items())
    match(files["drill"], expected, "DRILL", "Excellon mechanical holes")
    for p in profile:
        pt = p["at"]
        diam = p["diameter_um"]
        for layer in range(2, 5):
            table = files[f"L{layer}"]
            match(
                table[(False, ("C", diam, diam), pt, None)],
                1,
                "RING",
                "VIP copper flash",
            )
        for layer in (1, 4):
            require(
                not any(
                    mark[1][0] == "C" and mark[2] == pt and count
                    for mark, count in files[f"Mask{layer}"].items()
                ),
                "OPEN_MASK",
                "via opening",
            )
    return dict(
        windows=4,
        nominal_aperture_area_mm2=5.76,
        ep_perimeter_stencil="1:1",
        unmodeled_chamfer_um=0 if land.get("chamfer_um") else 350,
        required_stencil_um=125,
        verified_stencil_um=None,
        real_paste_transfer=None,
    )


def read_files(folder):
    return {
        **{
            key: Counter(cam.parse_gerber(folder / (key + ".gbr")))
            for key in ("L1", "L2", "L3", "L4", "Mask1", "Mask4", "Paste1", "Paste4")
        },
        "drill": Counter(cam.parse_drill(folder / "PTH_L1-L4.drl")),
    }


def inner(q, tech):
    b = q["board"]
    match(
        (b["planes"], tech["planes"]),
        ({"2": "GND"}, {"2": "GND"}),
        "PLANE",
        "ground plane",
    )
    require(
        not b["rules"].get("width_um")
        and all(not r.get("width_um") for r in q["routes"]),
        "PROFILE",
        "only declared uniform track widths",
    )
    layers = b["copper"]
    match(
        (tech["copper_um"], tech["dielectric_um"]),
        (layers, b["dielectric"]),
        "STACK",
        "process",
    )
    require(
        len(layers) == 4
        and layers == layers[::-1]
        and len(b["dielectric"]) == 3
        and sum(layers + b["dielectric"]) == 800,
        "STACK",
        "symmetrical copper and connector thickness",
    )
    require(
        all(t > 0 and type(t) is int for t in layers + b["dielectric"]),
        "STACK",
        "material dimensions",
    )
    require(
        all(layer != 2 for route in q["routes"] for a, z, layer in route["lines"]),
        "PLANE",
        "no explicit L2 tracks",
    )
    owners = dt.unique(
        (tuple(v["at"]), r["net"]) for r in q["routes"] for v in r["vias"]
    )
    shapes = []
    rings = []
    plane = []
    inner_clearance = []
    for row in tech["drill_table"]:
        h = row["hole"]
        xy = tuple(h["at"])
        net = "GND" if "component_terminal" in row else owners[xy]
        shapes.append((Point(xy), h["land"] / 2, net, "land"))
        rings.append((Point(xy), h["tool"] / 2, net))
        if net != "GND":
            plane.append((h["anti"] - h["land"]) / 2)
            inner_clearance.append((h["anti"] - h["tool"]) / 2)

    def closest(items):
        return min(
            (a.distance(b) - rx - ry, na, ka, nb, kb)
            for i, (a, rx, na, ka) in enumerate(items)
            for b, ry, nb, kb in items[:i]
            if na != nb
        )

    second = min(closest(shapes)[0], min(plane))
    for r in q["routes"]:
        shapes.extend(
            (LineString((a, z)), b["line"] / 2, r["net"], "line")
            for a, z, layer in r["lines"]
            if layer == 3
        )
    third = closest(shapes)
    hole_to_copper = min(
        min(inner_clearance),
        min(
            a.distance(b) - rx - ry
            for a, rx, na in rings
            for b, ry, nb, kb in shapes
            if na != nb
        ),
    )
    local_min = min(second, third[0])
    require(
        local_min + 1e-6 >= b["gap"] >= 150 and b["line"] >= 150,
        "CLEARANCE",
        "public geometry",
    )
    outer_known = layers[0] in (35, 70)
    inner_min = {18: 90, 35: 90, 70: 150}.get(layers[1])
    guard = local_min - 2 * tech["policy"]["etch"] - inner_min if inner_min else None
    return dict(
        copper_um=layers,
        dielectric_um=b["dielectric"],
        inner_trace_um=b["line"],
        nominal_min_l2_um=second,
        nominal_min_l3_um=third[0],
        closest_l3=list(third[1:]),
        min_hole_to_foreign_inner_copper_um=hole_to_copper,
        finished_outer_weight_listed=outer_known,
        inner_weight_listed=inner_min is not None,
        nominal_multilayer_2oz_menu_min_um=150,
        reference_inner_gap_min_um=inner_min if layers[1] != 18 else None,
        reference_inner_etch_pair_margin_um=guard if layers[1] != 18 else None,
        nominal_trace_space_for_35_or_70_inner=local_min >= inner_min
        and b["line"] >= inner_min
        if layers[1] in (35, 70)
        else None,
        nominal_hole_to_inner_menu_ok=hole_to_copper >= 200,
        qualified_stack=False,
        scope="Selected vendor menu, not a stack offer. Etch applies on both edges as an independent sensitivity. No same-net sliver, laminate, cavity, registration or impedance certification.",
    )


def check_profile(profile, board, land):
    n = profile["vip_grid"]
    require(type(n) is int and n in (1, 2, 3), "GRID", "array order")
    match(
        board["copper"][:2],
        [profile["outer_copper_um"], profile["inner_copper_um"]],
        "GRID",
        "copper thicknesses",
    )
    match(board["through_um"], [340, 300, 600], "GRID", "tool, bore and ring")
    scale = 1000
    centres = [(2 * i + 1 - n) * scale // 2 for i in range(n)]
    expected = [[x, y, *board["through_um"]] for x in centres for y in centres]
    match(sorted(land["vip_um"]), expected, "GRID", "symmetric QFN28 thermal lattice")


def validate(doc, access, book, folder, legacy):
    q = base.project(doc)
    live = access.get("candidate", access)
    match(live["base_key"], doc["result"]["key"], "BASE", "power access")
    require(
        not live["open"]
        and live["ok"]
        and not live["qualified"]
        and not live["measured"],
        "STATUS",
        "under review",
    )
    origin = {"board": q["board"], "routes": q["routes"], "key": live["base_key"]}
    for field in ("board", "routes", "link"):
        if field == "board":
            before, after = deepcopy(q["board"]), deepcopy(live["board"])
            before.pop("probes", None)
            after.pop("probes", None)
            match(before, after, "BASE", "actual base board")
        q[field] = live.get(field, q[field])
    keep = trace_extra(origin, live)
    tech = dt.read(folder / "process.json")
    match(tech["key"], live["key"], "KEY", "probe copper")
    process = dt.verified(base.PROCESS)["ML23"]
    match(
        (tech["policy"], tech["process"], q["board"]["process"]),
        (process, "ML23", "ML23"),
        "PROCESS",
        "technology",
    )
    u, land = record(q, book)
    profile = holes(u, land, process, q["board"])
    if "cooling" in doc or not legacy:
        check_profile(doc["cooling"]["profile"], q["board"], land)
    finish = mechanical(tech, profile, u["id"], legacy)
    files = read_files(folder)
    art = artwork(u, land, profile, tech, files)
    layers = inner(q, tech)
    # The legacy pad auditor excludes all VIP by construction. Apply only its flat package checks
    # to the reference copper, mask and stencil; every actual hole is checked on original files above.
    footprint = deepcopy(q)
    _, bare = record(footprint, book)
    bare.pop("vip_um")
    old = base.screened(
        footprint, dt.read(base.BASE), dt.read(base.PUBLIC)["common"], book, process
    )
    readback = cam.verify(folder, q["board"], q["routes"])
    match(readback["status"], "consistent", "GERBER", "independent connectivity")
    if land.get("chamfer_um"):
        old["assembly"].update(chamfer_exact=True, omitted_triangle_um2=0)
    report = dict(
        schema="USBVipReview/1",
        status="HOLD",
        qualified=False,
        production=False,
        measured=False,
        sources={
            "land": SILABS,
            "reference_menu": FACTORY,
            "policy": process["evidence"],
        },
        board=live["key"],
        base_key=live["base_key"],
        retention=keep,
        finish=finish,
        assembly=art,
        inner=layers,
        geometry=readback,
        signal_and_static=old,
        boundaries=[
            "Legacy static and package checks cover planar artwork only. EP barrels, process metadata and original files separately checked.",
            "No manufacturer-specified VIP array, process offer or detailed stack certificate.",
            "No thermal solve, physical prototype, host-current guarantee or dynamic USB compliance in this check.",
            ("Original mask and power conditions remain unresolved." if land.get("chamfer_um")
             else "Original mask, chamfer and power conditions remain unresolved."),
        ],
    )
    return report, (u, land, profile, tech, files, q)


def attacks(payload):
    u, land, profile, tech, files, q = payload
    results = {}

    def test(name, fn, expected):
        try:
            fn()
        except dt.AuditError as err:
            match(err.code, expected, "DIAGNOSTIC", name)
            results[name] = expected
            return
        raise ValueError("accepted " + name)

    def mutate(raw, keys, value):
        row = trial = deepcopy(raw)
        for k in keys[:-1]:
            row = row[k]
        require(row[keys[-1]] != value, "UNCHANGED", keys)
        row[keys[-1]] = value
        return trial

    process = tech["policy"]
    if "mechanical_finish" in tech:
        thermal = {
            "outer_copper_um": q["board"]["copper"][0],
            "inner_copper_um": q["board"]["copper"][1],
            "vip_grid": int(sqrt(len(profile))),
        }
        test(
            "eccentric_lattice",
            lambda: check_profile(
                thermal, q["board"], mutate(land, ["vip_um", 0, 0], 331)
            ),
            "GRID",
        )
        test(
            "unreported_foil",
            lambda: check_profile(dict(thermal, inner_copper_um=0), q["board"], land),
            "GRID",
        )
    for name, key, data, code in (
        ("underplated", [0, 2], 320, "BARREL"),
        ("undersize_hole", [0, 3], 200, "BARREL"),
        ("edge_break", [0, 0], 1650, "CONTAINMENT"),
        ("undersized_land", [0, 4], 390, "BARREL"),
    ):
        damaged = mutate(land, ["vip_um", *key], data)
        test(name, lambda: holes(u, damaged, process, q["board"]), code)
    j = next(i for i, r in enumerate(tech["drill_table"]) if r["hole"]["vip"])
    for name, key, data, code in (
        ("tent_over_thermal_vip", ["mechanical"], "ordinary tent", "FINISH_CONFLICT"),
        ("lost_cap", ["drill_table", j, "hole", "capped"], False, "VIP_FINISH"),
        ("lost_fill", ["drill_table", j, "hole", "filled"], False, "VIP_FINISH"),
        (
            "signal_via",
            ["drill_table", j, "component_terminal"],
            u["id"] + ".3",
            "VIP_FINISH",
        ),
        ("changed_thickness", ["drill_table", j, "depth_um"], 1600, "BARREL"),
    ):
        damaged = mutate(tech, key, data)
        test(name, lambda: mechanical(damaged, profile, u["id"], False), code)
    bad = deepcopy(tech)
    bad["drill_table"].pop(j)
    test("missing_fixed_hole", lambda: mechanical(bad, profile, u["id"], False), "VIP")
    p = profile[0]
    for name, layer, mark, code in (
        ("missing_drill", "drill", ("PTH", 1, 4, *p["at"], p["tool_um"]), "DRILL"),
        (
            "missing_ring",
            "L3",
            (False, ("C", p["diameter_um"], p["diameter_um"]), p["at"], None),
            "RING",
        ),
        (
            "missing_window",
            "Paste1",
            (False, ("R", 1200, 1200), cam.trans(u, 750, 750), None),
            "STENCIL",
        ),
        (
            "missing_ep",
            "L1",
            (False, cam.pad_tool(u, land, "size"), cam.trans(u, 0, 0), None),
            "FLASH",
        ),
        ("mask_open", "Mask4", (False, ("C", 340, 340), p["at"], None), "OPEN_MASK"),
    ):
        bad = deepcopy(files)
        if code == "OPEN_MASK":
            bad[layer][mark] += 1
        else:
            del bad[layer][mark]
        test(name, lambda: artwork(u, land, profile, tech, bad), code)
    idx = next(
        i
        for i, row in enumerate(tech["drill_table"])
        if row["hole"]["at"]
        == next(r["vias"][0]["at"] for r in q["routes"] if r["net"] == "DP")
    )
    bad = mutate(tech, ["drill_table", idx, "hole", "anti"], 898)
    test("tight_antipad", lambda: inner(q, bad), "CLEARANCE")
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("design", "access", "cam", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument(
        "--legacy-tent",
        action="store_true",
        help="Retain historical contradictory tent summary as a failed manufacturing condition",
    )
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    r, state = validate(
        dt.read(a.design),
        dt.read(a.access),
        dt.verified(base.BOOK),
        a.cam,
        a.legacy_tent,
    )
    r["input_hashes"] = {
        k: dt.digest(v)
        for k, v in dict(
            design=a.design,
            access=a.access,
            book=base.BOOK,
            policy=base.PROCESS,
            manifest=a.cam / "manifest.json",
            process=a.cam / "process.json",
        ).items()
    }
    if a.mutate:
        r["rejections"] = attacks(state)
    if r["finish"]["global_finish"] == "consistent":
        q = state[-1]
        r["census"] = finish_051.check(a.cam, q["board"], q["routes"], a.mutate)
    dt.save(a.out, r)
    print(
        "MATCH" if "census" in r else "HISTORICAL_CONFLICT",
        r["geometry"],
        len(r.get("rejections", {})),
        "injections rejected",
        r["finish"]["global_finish"],
        r["status"],
    )
    if "census" not in r:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
