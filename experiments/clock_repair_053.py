"""Compare two independent native placement reports after a blocked bypass repair.

No native call. Rebuild the top and bottom copper contact graph plus continuous
inner planes with foreign antipads. Does not replace full fabrication DRC.
"""

from argparse import ArgumentParser
from collections import defaultdict
from copy import deepcopy
from math import dist, acos, sqrt
from heapq import heappush, heappop
from pathlib import Path
import json
from shapely import box, Point, LineString, union_all, STRtree
from clock_copper_053 import assembly
from clock_feedback_053 import need, one, read, sha, packet
from clock_window_053 import pin, rot
from clock_escape_053 import reach


def conductors(q):
    d = q["placement"]
    b = d["board"]
    need(
        len(b["copper"]) == 4
        and set(b["planes"]) == {"2", "3"}
        and b["planes"]["2"] == b["ground"]
        and b["planes"]["3"] != b["ground"]
        and not b["npth"],
        "plane assumptions",
    )
    need(not b["rules"]["clearance"], "uniform gap")
    layers = defaultdict(list)
    root = {}
    net = {}
    terminals = defaultdict(set)
    costs = {}
    barrels = []
    core = {}

    def add(side, label, n, geometry):
        layers[side].append((label, geometry))
        need(net.setdefault(label, n) == n, "ambiguous connection")
        root[label] = label

    for p in b["parts"]:
        need(p["mpn"] == q["bom"][p["id"]], "BOM")
        pkg = p["package"]
        for k, _, _, _, g in pkg["sites"]:
            label = p["id"] + "." + k
            pt = pin(p, k)
            land = pkg["lands"][g]
            a, w = [abs(i) / 2 for i in rot(land["size"], p["rot"])]
            x, y = pt
            geo = (
                box(x - a, y - w, x + a, y + w)
                if land["rect"]
                else Point(pt).buffer(a, quad_segs=24)
            )
            core[label] = (geo, 0) if land["rect"] else (Point(pt), a)
            n = p["bind"].get(k, "nc:" + label)
            if k in p["bind"]:
                terminals[n].add(label)
            if land.get("pth_um"):
                need(a == w and not land["rect"], "round PTH")
                barrels.append((label, n, pt, geo, a + b["gap"]))
                add(4, label, n, geo)
            else:
                need(not p["bottom"], "top-only fitting")
            add(1, label, n, geo)
    need(
        {n: sorted(v) for n, v in q["nets"].items()}
        == {n: sorted(v) for n, v in terminals.items()},
        "terminals",
    )
    need(
        len(terminals) == len(d["routes"])
        and set(terminals) == {r["net"] for r in d["routes"]},
        "net coverage",
    )
    need(
        {r["net"] for r in d["routes"] if r["probe"]} == set(b["probes"]), "probe list"
    )
    for r in d["routes"]:
        n = r["net"]
        if r["probe"]:
            pt, side = r["probe"]
            need(side in (1, 4), "probe face")
            label = "probe:" + n
            core[label] = (Point(pt), 250)
            add(side, label, n, Point(pt).buffer(250, quad_segs=24))
        length = []
        for j, (start, stop, z) in enumerate(r["lines"]):
            w = r.get("width_um", {}).get(
                str(j), b["rules"]["width_um"].get(n, b["line"])
            )
            geo = LineString([start, stop])
            length.append(geo)
            need(z in (1, 4) and w >= b["line"], "signal layer or width")
            label = "trace:" + n + ":" + str(j)
            core[label] = (geo, w / 2)
            add(z, label, n, geo.buffer(w / 2, quad_segs=24))
        for j, v in enumerate(r["vias"]):
            need(v["first"] == 1 and v["last"] == 4 and not v["nfp"], "through via")
            label = "via:" + n + ":" + str(j)
            geo = Point(v["at"]).buffer(v["land"] / 2, quad_segs=24)
            core[label] = (Point(v["at"]), v["land"] / 2)
            barrels.append((label, n, v["at"], geo, v["anti"] / 2))
            for z in (1, 4):
                add(z, label, n, geo)
        costs[n] = dict(
            segments=len(length),
            vias=len(r["vias"]),
            raw_um=sum(item.length for item in length),
            distinct_um=sum(
                union_all(
                    [item for item, line in zip(length, r["lines"]) if line[2] == face]
                ).length
                for face in (1, 4)
            ),
        )
    for z, rail in b["planes"].items():
        side = int(z)
        e = b["rules"]["edge_um"]
        clearances = []
        for label, n, pt, geo, anti in barrels:
            if n != rail:
                clearances.append(Point(pt).buffer(anti, quad_segs=24))
            add(side, label, n, geo)
        pane = box(e, e, b["size"][0] - e, b["size"][1] - e).difference(
            union_all(clearances)
        )
        need(pane.geom_type == "Polygon", "split plane")
        add(side, "plane:" + z, rail, pane)

    def find(a):
        while root[a] != a:
            root[a] = root[root[a]]
            a = root[a]
        return a

    outer_min = 1e6
    nearest = None
    need(
        max(radius for _, radius in core.values()) <= 1000,
        "arc tessellation error budget",
    )
    for z, rows in layers.items():
        tree = STRtree([g for _, g in rows])
        for i, (u, shape) in enumerate(rows):
            neighbors = tree.query(
                shape, predicate="dwithin", distance=b["gap"] + 2 if z in (1, 4) else 1
            )
            for j in neighbors:
                if i >= j:
                    continue
                v, g = rows[j]
                if net[u] != net[v]:
                    need(not shape.intersects(g), "cross-net short on layer " + str(z))
                    if z in (1, 4):
                        # Distances of analytical circles, swept segments and rectangles.
                        # Inscribed 96-gons lose below 0.54um per radius <= 1mm, covered
                        # by the additive 2um guard in the spatial-index query.
                        first, r0 = core[u]
                        second, r1 = core[v]
                        exact = first.distance(second) - r0 - r1
                        if exact < outer_min:
                            outer_min = exact
                            nearest = [u, v]
                elif shape.intersects(g):
                    root[find(u)] = find(v)
    need(outer_min >= b["gap"] - 1e-6, "outer clearance")
    islands = {}
    for n, ends in terminals.items():
        groups = defaultdict(list)
        for pt in sorted(ends):
            groups[find(pt)].append(pt)
        if len(groups) != 1:
            islands[n] = list(groups.values())
        if n in b["probes"]:
            need(find("probe:" + n) in groups, "probe lost")
    need(sorted(islands) == sorted(d["open"]), "independent connectivity")
    return dict(
        copper=costs,
        open=islands,
        connected=len(terminals) - len(islands),
        nets=len(terminals),
        members=sum(len(x) for x in terminals.values()),
        external_min_gap_um=outer_min,
        nearest_shapes=nearest,
        totals={
            k: sum(row[k] for row in costs.values())
            for k in ("segments", "vias", "raw_um", "distinct_um")
        },
    )


def trace(d, first, last):
    b = d["board"]
    parts = {x["id"]: x for x in b["parts"]}
    obj, pad = first.split(".")
    source = pin(parts[obj], pad)
    name = parts[obj]["bind"][pad]
    copper = one(x for x in d["routes"] if x["net"] == name)
    if last:
        dest, p = last.split(".")
        ends = {pin(parts[dest], p)}
    else:
        ends = {tuple(v["at"]) for v in copper["vias"]}
    steps = defaultdict(list)
    for x, y, z in copper["lines"]:
        if z == 1:
            steps[tuple(x)].append(tuple(y))
            steps[tuple(y)].append(tuple(x))
    queue = [(0.0, source)]
    seen = set()
    while queue:
        cost, current = heappop(queue)
        if current in seen:
            continue
        if current in ends:
            return cost
        seen.add(current)
        for v in steps[current]:
            heappush(queue, (cost + dist(current, v), v))
    return None


def return_plane(d, blocked):
    b = d["board"]
    reference = b["ground"]
    v = one(r for r in d["routes"] if r["net"] == reference)
    if not b["planes"].get("2") == reference:
        return None
    links = [
        (to, radius) for start, to, radius in b["rules"]["near"] if start == blocked
    ]
    if len(links) != 1:
        return None
    other, radius = links[0]

    def direct(label):
        ref, pad = label.split(".")
        p = one(x for x in b["parts"] if x["id"] == ref)
        here = pin(p, pad)
        vias = [tuple(x["at"]) for x in v["vias"]]
        sites = [
            pos
            for pos in vias
            if any(
                side == 1 and {tuple(a), tuple(z)} == {here, pos}
                for a, z, side in v["lines"]
            )
        ]
        return (here, sites[0]) if len(sites) == 1 else (here, None)

    (p, a), (q, c) = direct(blocked), direct(other)
    record = dict(
        connected_pair=[blocked, other], near_max_um=radius, center_um=dist(p, q)
    )
    need(record["center_um"] <= radius, "bypass return near")
    if a is None or c is None:
        return dict(record, return_plane_path=None)
    baseline = dist(a, c)
    lower = baseline
    hits = []
    # Geometrical lower bound around each obstructing foreign antipad.
    # For one forbidden disk the shortest detour is tangent-arc-tangent.
    # Multiple obstacles only increase the bound; this is not a current path.
    for r in d["routes"]:
        if r["net"] == reference:
            continue
        for w in r["vias"]:
            x = w["at"]
            rad = w["anti"] / 2
            if LineString([a, c]).distance(Point(x)) >= rad:
                continue
            l0, l1 = dist(x, a), dist(x, c)
            if min(l0, l1) <= rad:
                return dict(record, return_plane_path=None)
            angle = acos(
                max(-1, min(1, (l0 * l0 + l1 * l1 - baseline**2) / (2 * l0 * l1)))
            )
            arc = max(angle - acos(rad / l0) - acos(rad / l1), 0.0)
            via_len = sqrt(l0 * l0 - rad * rad) + sqrt(l1 * l1 - rad * rad) + rad * arc
            lower = max(lower, via_len)
            hits.append(
                dict(
                    net=r["net"], clearance_radius_um=rad, detour_um=via_len - baseline
                )
            )
    return dict(
        record,
        return_plane_path=dict(
            top_first_um=dist(p, a),
            top_last_um=dist(c, q),
            via_center_chord_um=baseline,
            projected_via_center_detour_lower_um=lower,
            foreign_hits=hits,
            scope="Model starts and ends at via centers on L2, omits via depth, current spreading and off-axis contacts. Near constrains pad separation only.",
        ),
    )


def summary(q, blocked):
    p = q["placement"]
    out = conductors(q)
    out.update(
        key=p["key"],
        clock_group=assembly(dict(board=p["board"], mux=q["t"]["mux"])),
        clock=p["clock"],
        return_escape=reach(p, blocked, "all"),
        plane_projection=return_plane(p, blocked),
        blocked_to_via_um=trace(p, blocked, None),
        expanded_selected=p["expanded"],
        expanded_all_attempts=sum(x.get("expanded", 0) for x in p["history"]),
    )
    supply = one(
        x for x in p["bypass"] if x["from"].split(".")[0] == blocked.split(".")[0]
    )
    out["supply_link"] = supply
    out["supply_path_exact_um"] = trace(p, supply["from"], supply["to"])
    need(out["supply_path_exact_um"] <= supply["trace_limit_um"], "local supply")
    return out


def link_package(source, package):
    # A placement key is not the final package key. Require the actual
    # successful attempt in its history and account for later probe edits.
    q = read(source)
    partial = q["placement"]
    d, evidence = packet(package)
    need(
        partial["ok"] and not partial["open"] and d["history"] == partial["history"],
        "placement evidence",
    )
    attempt = one(
        h for h in d["history"] if h.get("board") == partial["key"] and h.get("ok")
    )
    need(attempt["connected"] == len(q["nets"]), "history net count")
    need(
        {k: sorted(v) for k, v in q["nets"].items()}
        == {k: sorted(v) for k, v in d["schematic"]["nets"].items()},
        "terminal identity",
    )
    obj = {p["id"]: p for p in d["board"]["parts"]}
    swapped = []
    for p in partial["board"]["parts"]:
        x = obj[p["id"]]
        for k in ("at", "rot", "bottom", "bind"):
            need(x[k] == p[k], "placement drift")
        for k in ("sites", "body", "tolerance", "court"):
            need(x["package"][k] == p["package"][k], "package drift")
        if x["mpn"] != p["mpn"]:
            swapped.append(dict(part=p["id"], original=p["mpn"], installed=x["mpn"]))
    need(
        d["clock_change"]["from"] == q["bom"]
        and d["clock_change"]["to"] == d["schematic"]["bom"],
        "substitutions",
    )
    probes = []
    for run in partial["routes"]:
        x = one(y for y in d["routes"] if y["net"] == run["net"])
        if x == run:
            continue
        need(
            x.get("probe") and x["net"] in d["board"]["probes"],
            "unrecorded route change",
        )
        probes.append(
            dict(
                net=x["net"],
                line_delta=len(x["lines"]) - len(run["lines"]),
                via_delta=len(x["vias"]) - len(run["vias"]),
            )
        )
    final = conductors({"placement": d, **d["schematic"]})
    need(
        not final["open"] and final["connected"] == len(q["nets"]),
        "disconnected release",
    )
    return dict(
        delivery=evidence,
        final_conductors=final,
        placement_key=partial["key"],
        substitutions=swapped,
        probe_changes=probes,
        scope="Trace to the successful placement. Physical proof is separate for the released routes, including probe copper.",
    )


def injections(source):
    raw = read(source)
    errors = {}

    def spoof(bad):
        bad["placement"]["open"] = []

    def skip(bad):
        next(iter(bad["nets"].values())).pop()

    def missing(bad):
        bad["placement"]["routes"].pop()

    def changed(bad):
        bad["placement"]["board"]["parts"][0]["mpn"] = "unverified"

    def short(bad):
        r = bad["placement"]["routes"]
        b = bad["placement"]["board"]
        one(x for x in r if x["net"] == b["ground"])["lines"].append(
            one(x for x in r if x["net"] == b["planes"]["3"])["lines"][0]
        )

    for fn in [spoof, skip, missing, changed, short]:
        bad = deepcopy(raw)
        fn(bad)
        try:
            conductors(bad)
        except (ValueError, KeyError) as exc:
            errors[fn.__name__] = str(exc)
        else:
            raise AssertionError(fn.__name__)
    return errors


def compare(start, end):
    old = read(start)
    new = read(end)
    need(
        all(old[k] == new[k] for k in ["plan", "candidate", "t", "bom", "nets"]),
        "changed inputs",
    )
    a, z = (x["placement"] for x in [old, new])
    x, y = a["board"], z["board"]

    def delta(before, after):
        need(set(before) == set(after), "different board dimensions")
        return sorted(k for k in before if before[k] != after[k])

    need(
        delta(x, y) == ["parts", "rules"]
        and delta(x["rules"], y["rules"]) == ["priority"],
        "changed geometry",
    )
    p, q = one((m, n) for m, n in zip(x["parts"], y["parts"], strict=True) if m != n)
    need(
        delta(p, q) == ["rot"] and (p["rot"] + 180) % 360 == q["rot"], "single rotation"
    )
    blocked = one(r["from"] for r in a["missed"] if r["net"] == x["ground"])
    need(blocked.split(".")[0] == p["id"], "affected terminal")
    first, last = summary(old, blocked), summary(new, blocked)
    trace_rows = [
        {
            k: v
            for k, v in h.items()
            if k
            in {
                "attempt",
                "connected",
                "expanded",
                "ok",
                "open",
                "priority",
                "stage",
                "change",
            }
        }
        for h in z["history"]
        if h.get("stage") == "rotate_bypass" or "attempt" in h
    ]
    for s in (first, last):
        s["receipt_kind"] = "placement_diagnostic_only"
    routes = {r["net"]: r for r in a["routes"]}
    changed = sorted(r["net"] for r in z["routes"] if r != routes[r["net"]])
    return dict(
        input_sha256=[sha(start), sha(end)],
        before=first,
        after=last,
        attempts=trace_rows,
        changes=dict(
            part=p["id"],
            rotation=[p["rot"], q["rot"]],
            modified_routes=changed,
            priorities=[x["rules"]["priority"], y["rules"]["priority"]],
            totals={k: last["totals"][k] - v for k, v in first["totals"].items()},
        ),
        scope="Local diagnostic only. Native priority retry included. Lengths count straight segments, exact duplicated centerlines removed per layer in distinct_um. Outer gap uses analytic circular radii after spatial candidate search. Plane connectivity uses continuous planes cut by foreign antipads. No through-hole wall process, drill file, analog response or release evidence.",
    )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--mutate", action="store_true")
    a = parser.parse_args()
    result = compare(a.before, a.after)
    if a.package:
        result["link"] = link_package(a.after, a.package)
    if a.mutate:
        result["rejected"] = injections(a.before)
    with a.out.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(result["changes"])
