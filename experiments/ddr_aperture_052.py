"""Independent centre-line evidence for a matched-bus aperture transfer."""

from pathlib import Path
from math import dist
from shapely import LineString, Point, union_all
from ddr_reach_050 import Audit
from ddr_access_043 import inspect
from common_024 import read, save, sha
import argparse
from itertools import combinations


def width_neutral(t):
    grouped = {}
    for a, b, layer_id in t["lines"]:
        grouped.setdefault(layer_id, []).append(LineString([a, b]))
    return sum(union_all(v).length for v in grouped.values())


def clearance(a, n, v):
    # Through holes on this public panel have constant lands. An owned
    # plane receives a pad, all other planes receive antipads. Include
    # every other plated hole on each sheet, including same-net barrels.
    at = Point(v["at"])
    r = v["land"] / 2
    req = max(v["tool"] + a.proc["hole_gap"], v["land"] + a.gap)
    for j in a.tree.query(at, predicate="dwithin", distance=a.radius):
        geo, width, _, other, _, kind = a.entries[j]
        if kind == "via":
            limit = max(
                req,
                max(
                    (a.diameter if s == n else a.anti) / 2
                    + (a.diameter if s == other else a.anti) / 2
                    + a.proc["min_line"]
                    for s in a.sheets
                ),
            )
        elif kind == "mask":
            limit = r + width + a.proc["mask_bridge"]
        elif kind == "keepout":
            assert at.distance(geo) > r
            continue
        elif other == n:
            continue
        elif kind == "track" and n != a.b["ground"] and other in a.paired:
            assert at.distance(geo) > v["anti"] / 2 + width
            continue
        else:
            limit = r + width + a.gap
        assert at.distance(geo) + 1e-7 >= limit, (n, v["at"], kind, other, limit)
    x, y = v["at"]
    assert min(x, y, a.b["size"][0] - x, a.b["size"][1] - y) >= 450 + v["anti"] / 2


def route_clearance(geom, k, r):
    for a, z, layer_id in r["lines"]:
        level = geom.limit(LineString([a, z]), k, layer_id)
        assert level == 5
    for v in r["vias"]:
        clearance(geom, k, v)
    for a, z in combinations(r["vias"], 2):
        assert dist(a["at"], z["at"]) >= max(
            geom.anti + geom.proc["min_line"], geom.tool + geom.proc["hole_gap"]
        )


def crosscheck(sol, names):
    active = {r["net"]: r for r in sol["routes"]}
    channels = {}
    for k in sorted(names):
        r = active[k]
        geom = Audit(sol | dict(routes=[q for n, q in active.items() if n != k]))

        route_clearance(geom, k, r)
        heights = [0]
        b = geom.b
        for i, d in enumerate(b["dielectric"]):
            heights.append(heights[-1] + d + (b["copper"][i] + b["copper"][i + 1]) / 2)
        hulls = [{h for a, z, h in r["lines"] if v["at"] in (a, z)} for v in r["vias"]]
        length = None
        if k not in geom.sheets:
            length = sum(dist(a, z) for a, z, _ in r["lines"]) + sum(
                max(heights[i - 1] for i in hull) - min(heights[i - 1] for i in hull)
                for hull in hulls
            )
            ref = next(t for t in sol["diagnostic"]["topology"] if t["net"] == k)
            assert abs(length - ref["length_um"]) < 1e-6
        channels[k] = dict(
            vias=len(r["vias"]),
            segments=len(r["lines"]),
            union_centerline_um=width_neutral(r),
            layers=sorted({layer_id for a, z, layer_id in r["lines"]}),
            length_um=length,
        )
    return channels


def details(old, sol):
    assert inspect(sol)["remaining"] == sol["open"]
    runs = {r["net"]: r for r in sol["routes"]}
    prior = {r["net"]: r for r in old["routes"]}
    changed = {n for n, r in prior.items() if runs[n] != r}
    added = runs.keys() - prior.keys()
    shifts = []

    def vias(t):
        return {tuple(v["at"]) for v in t["vias"]}

    for stage in sol["diagnostic"]["rounds"]:
        for task in stage.get("transfer", []):
            if not task["accepted"]:
                continue
            k = task["net"]
            plane = task["plane"]
            [evt] = [t for t in task["events"] if t.get("accepted")]
            n = evt["donor"]
            pair = set(map(tuple, (evt["old"], evt["relay"])))
            held = tuple(evt["plane_tap"])
            assert k in added and n in changed and plane in changed
            assert pair <= vias(prior[n]) & vias(runs[k])
            assert held in vias(prior[plane]) & vias(runs[k])
            assert tuple(evt["new"]) in vias(runs[n])
            shifts.append(dict(net=k, plane=plane, donor=n))
    after = crosscheck(sol, changed | added)
    before = crosscheck(old, changed)
    return dict(
        before=before,
        after=after,
        shifts=shifts,
        qualified=False,
        measured=False,
        scope="No conductor volume or AC model. Layers and via contacts, not transport or skew.",
    )


def main():
    p = argparse.ArgumentParser()
    for name in ("old", "solution", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    report = details(read(args.old), read(args.solution))
    save(args.out, report | dict(source=sha(args.solution), prior=sha(args.old)))
    print(report)


if __name__ == "__main__":
    main()
