"""Offline audit for the public through-hole DDR fixture's finite surface tap family."""

import networkx as nx
from shapely import STRtree, Point, LineString, box, union_all, get_parts
from pathlib import Path
from collections import defaultdict
from common_024 import read, save, sha
import argparse


def rect(at, size):
    x, y = at
    w, h = size
    return box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)


class Audit:
    def __init__(self, s):
        b = s["board"]
        self.b = b
        self.proc = read("library/hdi/index.json")["entries"][b["process"]]
        assert (
            not b["npth"]
            and not b["rules"]["exclusion"]
            and not b["rules"]["clearance"]
        )
        assert not b["rules"].get("width_um") and all(
            not x.get("width_um") for x in s["routes"]
        )
        self.pins = {p["id"]: p for p in s["pins"]}
        self.gap = b["gap"]
        self.line = b["line"]
        self.tool, _, self.diameter = b["through_um"]
        self.anti = self.diameter + 2 * self.gap
        self.pitch = b["coupled"][0]["via_pitch_um"]
        self.paired = {k for p in b["coupled"] for k in p["nets"]}
        self.protected = self.paired | {k for a, z, _ in b["pairs"] for k in (a, z)}
        domains = s["diagnostic"]["domains"]
        self.primary = set(domains["power"] + domains["references"])
        self.sheets = set(b["planes"].values())
        self.entries = []
        for p in s["pins"]:
            a = p["land"]
            assert (
                not a.get("pth_um")
                and not a.get("vip_um")
                and not a.get("extra_copper_um")
            )
            for key in ("size", "mask"):
                size = a[key]
                geom, r = (
                    (rect(p["at"], size), 0)
                    if a["rect"]
                    else (Point(p["at"]), size[0] / 2)
                )
                self.entries.append((geom, r, p["l"], p["net"], 0, key))
        for p in b["parts"]:
            if p["id"] in b["rules"]["routing_keepout"]:
                size = b["rules"]["routing_keepout"][p["id"]]
                if p["rot"] % 180:
                    size = size[::-1]
                self.entries.append((rect(p["at"], size), 0, 0, None, 0, "keepout"))
        for t in s["routes"]:
            k = t["net"]
            rank = (
                1
                if k in self.protected
                else 2
                if k in self.sheets
                else 3
                if k in self.primary
                else 4
            )
            for a, z, level_id in t["lines"]:
                self.entries.append(
                    (LineString([a, z]), self.line / 2, level_id, k, rank, "track")
                )
            for v in t["vias"]:
                assert (
                    v["land"] == self.diameter
                    and v["anti"] == self.anti
                    and v["tool"] == self.tool
                )
                assert (
                    v["first"] == 1 and v["last"] == len(b["copper"]) and not v["nfp"]
                )
                self.entries.append(
                    (Point(v["at"]), self.diameter / 2, 0, k, rank, "via")
                )
        self.tree = STRtree([e[0] for e in self.entries])
        self.radius = (
            1
            + max(e[1] for e in self.entries)
            + max(
                self.anti,
                self.tool + self.proc["hole_gap"],
                self.gap + self.line,
                self.diameter + self.proc["mask_bridge"],
            )
        )
        self.cache = {}

    def limit(self, geom, k, level_id):
        # Rank of the first cut. Rank 5 means the primitive fits beside every route.
        via = level_id == 0
        r = self.diameter / 2 if via else self.line / 2
        x, y, u, v = geom.bounds
        w, h = self.b["size"]
        if min(x, y, w - u, h - v) < (
            450 + self.anti / 2 if via else self.b["rules"].get("edge_um", 300) + r
        ):
            return 0
        best = 5
        for j in self.tree.query(geom, predicate="dwithin", distance=self.radius):
            shape, rad, level, owner, status, kind = self.entries[j]
            if status >= best or (level and level_id and level != level_id):
                continue
            threshold = r + rad + self.gap
            inclusive = False
            if kind == "mask":
                if not via:
                    continue
                threshold = r + rad + self.proc["mask_bridge"]
            elif kind == "keepout":
                threshold = r
                inclusive = True
            elif kind == "via" and via:
                holes = self.tool + self.proc["hole_gap"]
                planes = max(
                    (self.anti + (self.diameter if plane == owner else self.anti)) / 2
                    + self.proc["min_line"]
                    for plane in self.sheets
                )
                threshold = max(threshold, holes, planes)
            elif owner == k:
                continue
            elif via and kind == "track" and owner in self.paired:
                threshold = max(threshold, self.anti / 2 + rad)
                inclusive = True
            d = shape.distance(geom)
            if d < threshold - 1e-8 or (inclusive and d <= threshold + 1e-8):
                best = status
                if not best:
                    break
        return best

    def enumerate(self, name):
        p = self.pins[name]
        x, y = p["at"]
        k = p["net"]
        h = self.pitch // 2
        levels = defaultdict(int)
        attempts = 0
        for sx in [-1, 1]:
            for sy in [-1, 1]:

                def point(i, j):
                    return (x + i * h * sx, y + j * h * sy)

                a = point(1, 0)
                c = point(0, 1)
                d = point(1, 1)
                r = point(3, 1)
                t = point(1, 3)
                z = point(3, 3)
                for leg in [
                    (d,),
                    (a, d),
                    (c, d),
                    (c, r),
                    (d, r),
                    (c, r, z),
                    (d, r, z),
                    (a, t),
                    (d, t),
                    (a, t, z),
                    (d, t, z),
                ]:
                    attempts += 1
                    at = leg[-1]
                    key = k, at
                    if key not in self.cache:
                        self.cache[key] = self.limit(Point(at), k, 0)
                    cap = self.cache[key]
                    if cap > levels[at]:
                        cap = min(
                            cap, self.limit(LineString([(x, y), *leg]), k, p["l"])
                        )
                        levels[at] = max(cap, levels[at])
        assert attempts == 44 and len(levels) == 16
        return [
            {pt for pt, allowed in levels.items() if allowed > limit}
            for limit in range(5)
        ]


def hall(slots):
    result = {}
    for i, level in enumerate(("static", "timed", "planes", "mandatory", "all")):
        g = nx.Graph()
        g.add_nodes_from(slots)
        g.add_edges_from((k, at) for k, v in slots.items() for at in v[i])
        match = (
            nx.algorithms.bipartite.hopcroft_karp_matching(g, top_nodes=set(slots))
            if slots
            else {}
        )
        left = set(slots) - match.keys()
        right = set()
        for _ in range(len(slots) + 1):
            other = {t for k in left for t in slots[k][i]}
            if right == other:
                break
            right = other
            left.update(match[t] for t in right)
        assert len(left) - len(right) == len(slots) - len(match) // 2
        isolated = sorted(k for k in slots if not slots[k][i])
        result[level] = dict(
            capacity=len(match) // 2,
            deficit=len(left) - len(right),
            isolated=isolated,
            shared=len(left) - len(right) - len(isolated),
            witness=dict(pins=sorted(left), slots=sorted(right)),
        )
    return result


def solve(geom, slots, cut):
    b = geom.b
    levels = [
        level_id
        for level_id in range(1, len(b["copper"]) + 1)
        if str(level_id) not in b["planes"]
    ]
    w = b["line"]
    d = b["rules"].get("edge_um", 300) + w / 2
    region = box(d, d, b["size"][0] - d, b["size"][1] - d)

    def filterentry(a):
        return a[4] == 0 or a[3] not in cut

    arr = [i for i in geom.entries if filterentry(i)]

    def parts(layer):
        obstacles = []
        kinds = []
        for shape, radius, level_id, owner, status, kind in arr:
            if level_id not in (0, layer) or kind == "mask":
                continue
            z = w / 2 + radius + (0 if kind == "keepout" else b["gap"])
            obstacles.append(shape.buffer(z - 0.01, quad_segs=8))
            kinds.append((owner, status, kind))
        areas = sorted(
            get_parts(region.difference(union_all(obstacles))), key=lambda s: -s.area
        )
        tree = STRtree(obstacles)
        access = {}
        if layer == 1:
            for key in slots:
                p = geom.pins[key]
                k = p["net"]
                pt = Point(p["at"])
                R = pt.buffer(
                    p["land"]["size"][0] / 2 + w / 2 + b["gap"] + 0.001, quad_segs=8
                )
                near = [
                    i for i in tree.query(R, predicate="intersects") if kinds[i][0] != k
                ]
                own = next(
                    a
                    for a in get_parts(
                        R.difference(union_all([obstacles[i] for i in near]))
                    )
                    if a.covers(pt)
                )
                access[key] = [
                    (layer, i)
                    for i, zone in enumerate(areas)
                    if zone.distance(own) < 0.001
                ]
        return areas, access

    def portals():
        obstacles = []
        for shape, radius, level_id, owner, status, kind in arr:
            z = geom.diameter / 2 + radius + b["gap"]
            if kind == "via":
                z = max(
                    z,
                    geom.tool + geom.proc["hole_gap"],
                    max(
                        (geom.anti + (geom.diameter if p == owner else geom.anti)) / 2
                        + geom.proc["min_line"]
                        for p in geom.sheets
                    ),
                )
            if kind == "keepout":
                z = geom.diameter / 2
            if kind == "mask":
                z = geom.diameter / 2 + radius + geom.proc["mask_bridge"]
            obstacles.append(shape.buffer(z - 0.01, quad_segs=8))
        opts = sorted(
            get_parts(region.difference(union_all(obstacles))), key=lambda s: -s.area
        )
        return opts

    axes = {}
    G = nx.Graph()
    via = portals()
    for level_id in levels:
        areas, acts = parts(level_id)
        axes[level_id] = len(areas)
        G.add_nodes_from((level_id, i) for i in range(len(areas)))
        if level_id == 1:
            access = acts
        tree = STRtree(areas)
        for j, z in enumerate(via):
            for i in tree.query(z, predicate="intersects"):
                G.add_edge(("tap", j), (level_id, int(i)))
    pairs = {}
    for key in slots:
        pairs.setdefault(geom.pins[key]["net"], []).append(key)

    def comp(keys):
        return [i for i in keys if i in G]

    best = {}
    for k, (a, z) in pairs.items():
        ways = [
            nx.shortest_path(G, i, j)
            for i in comp(access[a])
            for j in comp(access[z])
            if nx.has_path(G, i, j)
        ]
        if not ways:
            continue
        path = min(ways, key=len)
        best[k] = [
            list(map(int, via[i].representative_point().coords[0]))
            if level_id == "tap"
            else str((level_id, i))
            for level_id, i in path
        ]
    # Incidence lists preserve the independent region graph without exporting polygons.
    adjacency = {
        str(j): sorted(G[("tap", j)]) for j in range(len(via)) if ("tap", j) in G
    }
    assert sum(map(len, adjacency.values())) == G.number_of_edges()
    return dict(
        layer_regions=axes,
        drill_regions=len(via),
        nodes=len(G),
        edges=G.number_of_edges(),
        paths=best,
        tap_to_regions=adjacency,
        terminal_regions=access,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--release-each", nargs="*", default=[])
    opt = p.parse_args()
    r = read(opt.input)
    blocked = "route_screen" in r
    if blocked:
        from ddr_witness import audit
        audit(r)
        r = r["design"]["solution"]
    geom = Audit(r)
    slots = {}
    for k in sorted(set(r["open"]) - geom.primary - geom.protected):
        pins = [v for v in r["pins"] if v["net"] == k]
        if len(pins) != 2 or not all(p["array"] and p["l"] == 1 for p in pins):
            continue
        if len({p["id"].split(".")[0] for p in pins}) < 2:
            continue
        assert not any(t["net"] == k for t in r["routes"])
        for pin in pins:
            assert not pin["land"]["rect"]
            slots[pin["id"]] = geom.enumerate(pin["id"])
    names = {r["net"] for r in r["routes"]}
    assert set(opt.release_each) <= names and not geom.protected.intersection(
        opt.release_each
    )
    assert len(set(opt.release_each)) == len(opt.release_each)
    result = dict(
        source=sha(opt.input),
        eligible=len(slots),
        matching=hall(slots),
        slots={k: [sorted(s) for s in v] for k, v in slots.items()},
        fixed=solve(geom, slots, set()),
        removed={},
        qualified=False,
        measured=False,
        scope=("Blocked board, nominal through holes. " if blocked else "Public through-hole coupon. ")
        + "Distinct centres in 44 finite surface patterns. Optimistic polygon channels ignore new via compatibility, DRC and displaced net restoration.",
    )
    if blocked:
        work, limit = r["diagnostic"]["work"], r["board"]["budget"]
        result.update(
            revision=r["revision"],
            remaining=r["diagnostic"]["remaining"],
            per_net_left={k: limit - work[k] for k in r["open"]},
        )
    save(opt.out, result)
    print(
        "fixed",
        len(result["fixed"]["paths"]),
        [x["capacity"] for x in result["matching"].values()],
        flush=True,
    )
    for key in opt.release_each:
        trial = solve(geom, slots, {key})
        result["removed"][key] = trial
        save(opt.out, result)
        print(key, len(trial["paths"]), sorted(trial["paths"]), flush=True)


if __name__ == "__main__":
    main()
