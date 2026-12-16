"""Independent drill finish census for HDI process.json, PCB and Excellon outputs."""

import argparse
from collections import Counter
from copy import deepcopy
from math import hypot
from pathlib import Path
from cam_022 import trans, parse_drill, parse_gerber
from shapely import Polygon, Point
from delivery_042 import (
    AuditError,
    match,
    require,
    read,
    save,
    unique,
    verified,
    digest,
)

FINISH = dict(
    routed_through="tented_both_sides",
    component_lead="plated_open",
    component_vip="filled_capped",
    npth="unplated",
    qualified=False,
)

GROUP = {"through": "PTH", "laser": "LASER", "buried": "CORE"}


def intended(board, routes):
    refs = {
        **verified(Path("library/hdi/index.json"))["entries"],
        **verified(Path("library/hdi/parts23.json")),
    }
    layers = len(board["copper"])
    parts = unique((p["id"], p) for p in board["parts"])
    fixed = {}
    for ref, p in parts.items():
        pkg = p.get("package") or refs[p["mpn"]]
        for label, _, _, (u, v), group in pkg["sites"]:
            land = pkg["lands"][group]
            lead = land.get("pth_um")
            sites = land.get("vip_um", [])
            if lead:
                require(
                    not sites and not land["rect"] and lead[0] == lead[1] + 2 * lead[2],
                    "LEAD",
                    "through land",
                )
                sites = [(0, 0, *lead[:2], land["size"][0])]
            for dx, dy, tool, finished, diameter in sites:
                pos = trans(p, u + dx, v + dy)
                k = ("PTH", 1, layers, *pos, tool)
                require(k not in fixed, "DUPLICATE", k)
                fixed[k] = dict(
                    ref=ref + "." + label,
                    role="lead" if lead else "filled_capped",
                    land=diameter,
                    finished=finished,
                )
    bare = Counter(("NPTH", 1, layers, *at, t) for at, t in board["npth"])
    bare.update(
        ("NPTH", 1, layers, *trans(parts[ref], *at), t)
        for ref, at, t in board.get("mounts", [])
    )
    planned = unique(
        ((GROUP[h["drill"]], h["first"], h["last"], *h["at"], h["tool"]), h)
        for run in routes
        for h in run["vias"]
    )
    require(
        not set(planned).intersection(fixed) and all(n == 1 for n in bare.values()),
        "DUPLICATE",
        "routed and component",
    )
    return planned, fixed, bare


def census(tech, files, plan):
    planned, fixed, bare = plan
    table = tech["drill_table"]
    plated = {}
    operations = Counter()
    has_vip = has_capped = has_buried = False
    for row in table:
        h = row["hole"]
        kind = GROUP[h["drill"]]
        k = (kind, h["first"], h["last"], *h["at"], h["tool"])
        require(k not in plated, "DUPLICATE", k)
        match(row["file"], f"{kind}_L{h['first']}-L{h['last']}.drl", "FILENAME", k)
        match(h["filled"], h["capped"], "UNFINISHED", k)
        if k in fixed:
            ref = fixed[k]
            vip = ref["role"] == "filled_capped"
            match(
                (
                    row.get("component_terminal"),
                    row.get("assembly"),
                    h["vip"],
                    h["filled"],
                    h["land"],
                    h["finished"],
                ),
                (ref["ref"], ref["role"], vip, vip, ref["land"], ref["finished"]),
                "TERMINAL",
                k,
            )
            has_vip |= vip
            expected = "filled_capped" if vip else "plated_open"
        else:
            require(
                k in planned
                and "component_terminal" not in row
                and "assembly" not in row,
                "UNPLANNED",
                k,
            )
            match(h, planned[k], "VIA", k)
            if kind == "LASER":
                require(
                    h["capped"] and tech["laser_fill"] == "copper and planar cap",
                    "LASER",
                    "copper",
                )
            else:
                has_buried |= kind == "CORE"
                has_capped |= h["capped"]
            expected = (
                "filled_capped"
                if h["capped"]
                else "inner_plated"
                if kind == "CORE"
                else "tented_both_sides"
            )
        plated[k] = expected
        operations[expected] += 1
    match(set(plated), set(planned) | set(fixed), "MISSING", "drill table")
    match(
        files,
        Counter(plated.keys()) + bare,
        "EXCELLON",
        "plated and unplated identities",
    )
    explicit = bool(fixed or bare or has_capped or has_buried)
    if explicit:
        match(
            tech["mechanical"],
            "see mechanical_finish and drill_table",
            "FINISH_CONFLICT",
            "global",
        )
        match(tech.get("mechanical_finish"), FINISH, "FINISH_CONFLICT", "defaults")
        require(
            "mask per drill_table" in tech["sequence"]
            and " / tent / " not in tech["sequence"],
            "SEQUENCE",
            "per drill",
        )
        match(
            "fill and cap component VIP" in tech["sequence"],
            has_vip,
            "SEQUENCE",
            "component",
        )
        match(
            "fill and cap specified routed barrels" in tech["sequence"],
            has_capped,
            "SEQUENCE",
            "routed",
        )
        for row, expected in zip(table, plated.values(), strict=True):
            match(row.get("finish"), expected, "HOLE_FINISH", row["hole"]["at"])
    else:
        match(
            tech["mechanical"],
            "tented both sides",
            "FINISH_CONFLICT",
            "ordinary plated holes",
        )
        require(
            "mechanical_finish" not in tech and all("finish" not in r for r in table),
            "FINISH_CONFLICT",
            "mixed conventions",
        )
    return dict(
        per_row=explicit,
        mechanical_and_laser=dict(operations),
        unplated=sum(bare.values()),
        fixed_leads=sum(v["role"] == "lead" for v in fixed.values()),
        fixed_thermal_vias=sum(v["role"] != "lead" for v in fixed.values()),
        release=False,
        verified_factory_finish=False,
        scope="Agreement among land metadata, Excellon drill identities and process declarations. Excellon itself cannot establish fill or plating quality.",
    )


def mask_clearance(tech, masks):
    """Check nominal finished-bore visibility, independent of drill-table descriptions."""
    min_clear = None
    leads = 0
    tented = 0
    for row in tech["drill_table"]:
        h = row["hole"]
        if h["drill"] != "through" or h["capped"]:
            continue
        x, y = h["at"]
        radius = h["finished"] / 2
        lead = row.get("assembly") == "lead"
        if lead:
            leads += 1
        else:
            tented += 1
        for layer, flashes in masks.items():
            seen = False
            for negative, (kind, sx, sy), (px, py), end in flashes:
                require(
                    not negative and end is None and (kind in ("C", "R") or isinstance(kind, tuple)),
                    "MASK_PROFILE",
                    layer,
                )
                dx, dy = abs(x - px), abs(y - py)
                if lead:
                    seen |= dx == dy == 0 and kind == "C" and sx >= h["land"]
                    continue
                delta = (
                    hypot(dx, dy) - sx / 2
                    if kind == "C"
                    else hypot(max(dx - sx / 2, 0), max(dy - sy / 2, 0))
                )
                if isinstance(kind, tuple):
                    delta = Polygon(kind).distance(Point(x-px, y-py))
                clearance = delta - radius
                require(clearance > 0, "TENT_BREACH", (x, y, layer))
                min_clear = (
                    clearance if min_clear is None else min(min_clear, clearance)
                )
            if lead:
                require(seen, "LEAD_MASK", (x, y, layer))
    return dict(
        lead_open_both_faces=leads,
        ordinary_tents=tented,
        min_bore_to_mask_opening_um=min_clear,
    )


def check(folder, board, routes, mutate=False):
    manifest = read(folder / "manifest.json")
    match(
        {f.name: digest(f) for f in folder.iterdir() if f.name != "manifest.json"},
        manifest,
        "MANIFEST",
        "CAM",
    )
    files = Counter(h for f in folder.glob("*.drl") for h in parse_drill(f))
    tech = read(folder / "process.json")
    match(
        (tech["copper_um"], tech["dielectric_um"], tech["planes"], tech["process"]),
        (board["copper"], board["dielectric"], board["planes"], board["process"]),
        "STACK",
        "process",
    )
    plan = intended(board, routes)
    answer = census(tech, files, plan)
    masks = {
        n: list(parse_gerber(folder / f"Mask{n}.gbr"))
        for n in (1, len(board["copper"]))
    }
    answer["surface"] = mask_clearance(tech, masks)
    answer.update(
        manifest_sha256=digest(folder / "manifest.json"),
        process_sha256=digest(folder / "process.json"),
        key=tech["key"],
    )
    if not mutate:
        return answer
    negatives = {}
    for role, code in (
        ("tented_both_sides", "TENT_BREACH"),
        ("plated_open", "LEAD_MASK"),
    ):
        if role not in answer["mechanical_and_laser"]:
            continue
        row = next(
            r
            for r in tech["drill_table"]
            if r.get(
                "finish",
                "tented_both_sides" if r["hole"]["drill"] == "through" else None,
            )
            == role
        )
        point = tuple(row["hole"]["at"])
        bad = deepcopy(masks)
        if role == "tented_both_sides":
            bad[1].append((False, ("C", 100, 100), point, None))
        else:
            bad[1] = [mark for mark in bad[1] if mark[2] != point]
        try:
            mask_clearance(tech, bad)
        except AuditError as e:
            match(e.code, code, "DIAGNOSTIC", role)
            negatives["mask_" + role] = e.code
        else:
            raise ValueError("accepted bad mask")

    def test(name, t=tech, f=files, expected="HOLE_FINISH"):
        try:
            census(t, f, plan)
        except AuditError as e:
            match(e.code, expected, "DIAGNOSTIC", name)
            negatives[name] = e.code
            return
        raise ValueError("accepted " + name)

    if files:
        reduced = files.copy()
        del reduced[next(iter(files))]
        test("missing_hole", f=reduced, expected="EXCELLON")
    if plan[2]:
        forged = files.copy()
        k = next(iter(plan[2]))
        del forged[k]
        forged[("PTH", *k[1:])] += 1
        test("plated_mount", f=forged, expected="EXCELLON")
    if answer["per_row"]:
        test(
            "tent_everything",
            dict(tech, mechanical="tented both sides"),
            expected="FINISH_CONFLICT",
        )
        test(
            "lost_sequence", dict(tech, sequence="plating / ENIG"), expected="SEQUENCE"
        )
        for key in answer["mechanical_and_laser"]:
            trial = deepcopy(tech)
            row = next(r for r in trial["drill_table"] if r["finish"] == key)
            row["finish"] = "plated_open" if key != "plated_open" else "filled_capped"
            test("wrong_" + key, trial)
        if plan[1]:
            trial = deepcopy(tech)
            row = next(r for r in trial["drill_table"] if "assembly" in r)
            row["assembly"] = "lead" if row["assembly"] != "lead" else "filled_capped"
            test("wrong_component", trial, expected="TERMINAL")
    else:
        test(
            "open_everything",
            dict(tech, mechanical="plated_open"),
            expected="FINISH_CONFLICT",
        )
    answer["rejections"] = negatives
    return answer


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("cam", "design", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    data = read(args.design)
    live = data.get("candidate", data.get("solution", data))
    r = check(args.cam, live["board"], live["routes"], args.mutate)
    if live.get("key"):
        match(r["key"], live["key"], "KEY", "expected copper")
    r["input_sha256"] = digest(args.design)
    save(args.out, r)
    print("MATCH", r)


if __name__ == "__main__":
    main()
