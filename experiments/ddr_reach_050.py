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

    def conflicts(self, geom, k, level_id):
        # Retain every blocking owner for the joint surface-access checks.
        via = level_id == 0
        r = self.diameter / 2 if via else self.line / 2
        x, y, u, v = geom.bounds
        w, h = self.b["size"]
        if min(x, y, w - u, h - v) < (
            450 + self.anti / 2 if via else self.b["rules"].get("edge_um", 300) + r
        ):
            yield 0, None
            return
        for j in self.tree.query(geom, predicate="dwithin", distance=self.radius):
            shape, rad, level, owner, status, kind = self.entries[j]
            if level and level_id and level != level_id:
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
                yield status, owner

    def limit(self, geom, k, level_id):
        # Rank 5 means the primitive fits beside every route.
        return min((rank for rank, _ in self.conflicts(geom, k, level_id)), default=5)

    def patterns(self, name):
        p = self.pins[name]
        x, y = p["at"]
        h = self.pitch // 2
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
                    yield leg[-1], LineString([(x, y), *leg])
        assert attempts == 44

    def enumerate(self, name):
        p = self.pins[name]
        k = p["net"]
        levels = defaultdict(int)
        for at, leg in self.patterns(name):
            key = k, at
            if key not in self.cache:
                self.cache[key] = self.limit(Point(at), k, 0)
            cap = self.cache[key]
            if cap > levels[at]:
                cap = min(cap, self.limit(leg, k, p["l"]))
                levels[at] = max(cap, levels[at])
        assert len(levels) == 16
        return [
            {pt for pt, allowed in levels.items() if allowed > limit}
            for limit in range(5)
        ]


def matching(slots):
    g = nx.Graph()
    g.add_nodes_from(slots)
    g.add_edges_from((k, at) for k, v in slots.items() for at in v)
    match = (
        nx.algorithms.bipartite.hopcroft_karp_matching(g, top_nodes=set(slots))
        if slots
        else {}
    )
    left = set(slots) - match.keys()
    right = set()
    for _ in range(len(slots) + 1):
        other = {t for k in left for t in slots[k]}
        if right == other:
            break
        right = other
        left.update(match[t] for t in right)
    assert len(left) - len(right) == len(slots) - len(match) // 2
    isolated = sorted(k for k in slots if not slots[k])
    return dict(
        capacity=len(match) // 2,
        deficit=len(left) - len(right),
        isolated=isolated,
        shared=len(left) - len(right) - len(isolated),
        witness=dict(pins=sorted(left), slots=sorted(right)),
    )


def hall(slots):
    result = {}
    for i, level in enumerate(("static", "timed", "planes", "mandatory", "all")):
        result[level] = matching({k: v[i] for k, v in slots.items()})
    return result


def required_portals(graph, contacts):
    """Regions whose removal disconnects the terminals even with all alternatives available."""
    g = graph.copy()
    ends = [("pin", key) for key in sorted(contacts)]
    g.add_nodes_from(ends)
    for node in ends:
        g.add_edges_from((node, u) for u in contacts[node[1]])
    if len(ends) < 2 or not all(nx.has_path(g, ends[0], x) for x in ends[1:]):
        return None
    # Every mandatory vertex is on any chosen path between the separated terminals.
    candidates = {u for end in ends[1:] for u in nx.shortest_path(g, ends[0], end) if u[0] == "tap"}
    must = set()
    for v in candidates:
        cut = nx.restricted_view(g, [v], [])
        if not all(nx.has_path(cut, ends[0], x) for x in ends[1:]):
            must.add(v[1])
    return must


def single_site(bounds, spacing):
    """A bounding rectangle with diagonal below spacing cannot contain two centres."""
    x, y, u, v = bounds
    return (u - x) ** 2 + (v - y) ** 2 < spacing ** 2 - 1e-8


def separation(geom):
    return max(geom.tool + geom.proc["hole_gap"], geom.diameter + geom.gap,
               geom.anti + geom.proc["min_line"])


def restoration(geom, access, graph, via, donor, targets):
    # Each net may traverse all of its own pads, including those with several attached
    # regions. Distinct ordinary through vias need clearance on all declared planes.
    spacing = separation(geom)

    def terminals(k):
        return {i: regions for i, regions in access.items() if geom.pins[i]["net"] == k}

    own = terminals(donor)
    prior = required_portals(graph, own)
    record = dict(donor=donor, terminals=own, min_separation_um=spacing, targets={})
    for k in sorted(targets):
        needed = required_portals(graph, terminals(k))
        if prior is None or needed is None:
            record["targets"][k] = dict(status="no_individual_path")
            continue
        shared = sorted(needed & prior)
        clashes = [dict(region=j, bounds=via[j].bounds) for j in shared if single_site(via[j].bounds, spacing)]
        record["targets"][k] = dict(
            status="single_site_conflict" if clashes else "unresolved",
            required=sorted(needed), donor_required=sorted(prior), shared=shared, conflicts=clashes,
        )
    return record


def solve(geom, slots, cut, *, check_donor=False, joint=(), plane=None, surface=(), focus=None, omit_face=None,
          occupancy=()):
    b = geom.b
    levels = [
        level_id
        for level_id in range(1, len(b["copper"]) + 1)
        if str(level_id) not in b["planes"]
    ]
    if surface:
        assert all(geom.pins[p]["l"] == 1 for p in slots)
        levels = [1]
    w = b["line"]
    d = b["rules"].get("edge_um", 300) + w / 2
    region = box(d, d, b["size"][0] - d, b["size"][1] - d)

    def filterentry(a):
        if omit_face is not None and a[3] == omit_face and a[2] == 1 and a[5] == "track":
            return False
        return a[4] == 0 or a[3] not in cut

    arr = [i for i in geom.entries if filterentry(i)]
    donor = None
    extra = [i for i, p in geom.pins.items() if p["net"] in cut] if joint or plane else []
    if check_donor and len(cut) == 1 and cut.isdisjoint(geom.sheets | geom.protected | geom.primary):
        candidate = next(iter(cut))
        ids = [i for i, p in geom.pins.items() if p["net"] == candidate]
        if len(ids) >= 2 and all(geom.pins[i]["l"] in levels for i in ids):
            donor, extra = candidate, ids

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
        if layer == 1 or extra:
            for key in [*slots, *extra]:
                p = geom.pins[key]
                if p["l"] != layer:
                    continue
                k = p["net"]
                pt = Point(p["at"])
                if p["land"]["rect"]:
                    R = rect(p["at"], p["land"]["size"]).buffer(w / 2 + b["gap"] + 0.001, quad_segs=8)
                else:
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

    axes, access = {}, {}
    G = nx.Graph()
    via = portals()
    for level_id in levels:
        areas, acts = parts(level_id)
        axes[level_id] = len(areas)
        G.add_nodes_from((level_id, i) for i in range(len(areas)))
        access.update(acts)
        tree = STRtree(areas)
        for j, z in enumerate(via):
            for i in tree.query(z, predicate="intersects"):
                G.add_edge(("tap", j), (level_id, int(i)))
    if surface:
        report = surface_pressure(geom, G, access, via, cut, surface)
        if occupancy:
            report["occupied"] = occupied_matching(geom, report, areas, via, occupancy)
        if focus:
            zone = union_all([areas[j] for l, j in access[focus]])
            report["area_um2"] = round(zone.area, 3)
            report["near"] = sorted({k for shape, r, l, k, rank, kind in arr if rank == 4 and
                                     shape.distance(zone) <= (separation(geom) if kind == "via"
                                                               else geom.diameter/2 + geom.gap + r) + 1})
        return report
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
    result = dict(
        layer_regions=axes,
        drill_regions=len(via),
        nodes=len(G),
        edges=G.number_of_edges(),
        paths=best,
        tap_to_regions=adjacency,
        terminal_regions={i: access[i] for i in slots},
    )
    if plane:
        assert cut == {plane} and plane in geom.sheets and not slots
        result["terminal_regions"] = access
        G.add_edges_from((("plane", plane), ("tap", j)) for j in range(len(via)))
        G.add_node(("plane", plane))
        for key, zones in access.items():
            G.add_edges_from((("pin", key), zone) for zone in zones)
        reached = nx.node_connected_component(G, ("plane", plane))
        result["missing"] = sorted(key for key in extra if ("pin", key) not in reached)
    if joint:
        result["joint"] = joint_proof(geom, G, access, via, cut, joint)
    if donor and best:
        result["restoration"] = restoration(geom, access, G, via, donor, best)
    return result


def surface_pressure(geom, graph, access, via, released, targets):
    """Count distinct first holes reachable from isolated ends, even after removing complete runs."""
    small = {j for j, area in enumerate(via) if single_site(area.bounds, separation(geom))}
    options = {pin: {tap[1] for zone in zones for tap in graph.neighbors(zone)}
               for pin, zones in access.items()}
    owners = {key: geom.pins[key]["net"] for key in access}
    bounded = {}
    for net in sorted(set(owners.values())):
        a, b = [p for p, k in owners.items() if k == net]
        # Direct face routes need no hole. A common drill region might serve
        # both ends, and a larger region might host several distinct holes.
        if set(access[a]) & set(access[b]) or options[a] & options[b]:
            continue
        for pin in (a, b):
            if options[pin] <= small:
                bounded[pin] = sorted(options[pin])
    cases = {}
    for name in targets:
        contacts = {p: taps for p, taps in bounded.items() if owners[p] in released | {name}}
        cases[name] = matching(contacts)
    used = sorted({j for row in bounded.values() for j in row})
    return dict(released=sorted(released), owners=owners, face_regions=access,
                drills={str(j): dict(bounds=via[j].bounds, zones=sorted(z for z in graph.neighbors(("tap", j))
                        if z[0] == 1)) for j in range(len(via)) if ("tap", j) in graph
                        and any(z[0] == 1 for z in graph.neighbors(("tap", j)))},
                small_used=used, bounded=bounded, cases=cases)


def occupied_matching(geom, report, areas, via, pins):
    """Test a tight group again with the space taken by its required through holes.

    Each owner needs one first hole. Other owners must clear even the disk common
    to *all* centres in a chosen region. Leave the tested owner's entire region
    accessible. Reaching that region remains necessary, not sufficient.
    """
    import math

    pins = sorted(set(pins))
    bounded = report["bounded"]
    if not pins or any(p not in bounded for p in pins) or len({report["owners"][p] for p in pins}) != len(pins):
        return dict(status="unbounded")
    options = {p: bounded[p] for p in pins}
    base = matching(options)
    if base["deficit"]:
        return dict(status="initial_deficit", initial=base)
    sites = sorted({j for choices in options.values() for j in choices})
    spare = len(sites) - len(pins)
    if spare > 1:
        return dict(status="outside_search", spare=spare)
    disks, boxes = {}, {}
    margin = geom.line / 2 + geom.gap
    for j in sites:
        boxes[str(j)] = x, y, u, v = via[j].bounds
        radius = geom.diameter / 2 + margin - math.hypot(u-x, v-y) / 2
        if radius <= 0.01 or not single_site(boxes[str(j)], separation(geom)):
            return dict(status="unbounded")
        disks[j] = Point((x+u)/2, (y+v)/2).buffer(radius - 0.01, quad_segs=8)
    pools = {}
    for key in pins:
        p = geom.pins[key]
        assert p["l"] == 1
        land = p["land"]
        if land["rect"]:
            start = rect(p["at"], land["size"]).buffer(margin+0.01, quad_segs=8)
        else:
            start = Point(p["at"]).buffer(land["size"][0]/2 + margin+0.01, quad_segs=8)
        # Relax the whole launch pad and widen the free area slightly.
        pools[key] = union_all([start] + [areas[j] for _, j in report["face_regions"][key]]).buffer(0.02)
    trials = []
    for unused in sites if spare else [None]:
        occupied = set(sites) - {unused}
        others = {j: union_all([disks[k] for k in sorted(occupied - {j})]) for j in occupied}
        reachable = {}
        for key, pool in pools.items():
            origin = Point(geom.pins[key]["at"])
            reachable[key] = [j for j in options[key] if j in occupied and any(
                part.covers(origin) and part.intersects(via[j])
                for part in get_parts(pool.difference(others[j])))]
        trials.append(dict(unused=unused, reachable=reachable, result=matching(reachable)))
    status = "conflict" if all(t["result"]["deficit"] for t in trials) else "unresolved"
    return dict(status=status, initial=base, options=options, bounds=boxes, spare=spare, trials=trials)


def surface_trials(sol, geom, signals, slots):
    limit = sol["board"]["budget"]
    frozen = {n for n in signals if sol["diagnostic"]["work"][n] >= limit}
    targets = sorted({geom.pins[pin]["net"] for pin in slots})

    def sample(free, focus=None, omit_face=None):
        keys = []
        for k in sorted(free | set(targets)):
            pins = [p for p in sol["pins"] if p["net"] == k]
            if len(pins) != 2 or not all(p["l"] == 1 for p in pins):
                continue
            # In this fixture the mandatory mask clearance also excludes a
            # same-net drill in the neighbourhood omitted around the pad.
            if all(mask/2 + geom.proc["mask_bridge"] >= pad/2 + geom.gap for p in pins
                   for mask, pad in zip(p["land"]["mask"], p["land"]["size"], strict=True)):
                keys.extend(p["id"] for p in pins)
        return solve(geom, keys, free, surface=targets, focus=focus, omit_face=omit_face)

    active = sample(signals - frozen)
    groups = {k: {active["owners"][p] for p in entry["witness"]["pins"]} & signals
              for k, entry in active["cases"].items() if entry["shared"]
              and any(active["owners"][p] == k for p in entry["witness"]["pins"])}
    local = {k: sample(group | frozen) for k, group in groups.items()}
    extensions, paths = {}, {}
    for name, row in local.items():
        if not row["cases"][name]["deficit"]:
            continue
        pin = next(p for p in active["cases"][name]["witness"]["pins"] if active["owners"][p] == name)
        cut = set(row["released"])
        current = sample(cut, pin)
        steps = []
        # Try all singles. For deeper releases prefer larger reachable
        # face area, considering only owners near the current component.
        for depth in range(6):
            choices = (set(current["near"]) if depth else signals) - cut
            tests = {}
            for donor in sorted(choices):
                result = sample(cut | {donor}, pin)
                tests[donor] = dict(result["cases"][name], area_um2=result["area_um2"])
            if not depth:
                extensions[name] = tests
            if not tests:
                break
            pick = min(tests, key=lambda k: (tests[k]["deficit"], -tests[k]["area_um2"], k))
            steps.append(dict(before_um2=current["area_um2"], pick=pick, neighbors=current["near"],
                              trials=tests if depth else None))
            cut.add(pick)
            current = sample(cut, pin)
            if not current["cases"][name]["deficit"]:
                break
        paths[name] = dict(pin=pin, steps=steps, final=current,
                           omitted=sorted(cut-set(current["owners"].values())))
    # If a cut persists with every ordinary signal released, determine
    # which fixed copper matters. Rebuild the graph with one additional
    # owner absent. Separately remove only its top traces, with all its
    # drilled holes and internal conductors still present.
    details = {}
    scarce = [k for k, case in active["cases"].items() if case["deficit"]]
    if not frozen and scarce:
        trials = {}
        for owner in sorted({r["net"] for r in sol["routes"]} - signals):
            whole = sample(signals | {owner})
            face = sample(signals, omit_face=owner)
            trials[owner] = dict(
                counted=owner in whole["owners"].values(),
                removed={k: whole["cases"][k]["deficit"] for k in scarce},
                top_traces_only={k: face["cases"][k]["deficit"] for k in scarce},
            )
        details["fixed_owners"] = dict(
            trials=trials, targets=scarce,
            scope="One additional owner at a time on the fully released surface. "
                  "Whole-run removals count eligible two-terminal owners. Top-trace removals "
                  "do not require the removed trace to be rerouted. Zero deficit is inconclusive.",
        )
    return dict(**details, min_separation_um=separation(geom), targets=targets, frozen=sorted(frozen), active=active,
                all_ordinary=sample(signals) if frozen else None,
                local=local, extensions=extensions, paths=paths,
                scope="Optimistic polygon regions. Release all ordinary signals with work left, then allow "
                      "even exhausted signals as a counterfactual. Local releases use only witness owners plus "
                      "exhausted signals. Extensions release one further signal. Paths are a bounded greedy sample. "
                      "No debit, routed result or general impossibility claim.")


def minimal_cuts(options):
    """Keep the inclusion-minimal sets, including the empty set when access is free."""
    return sorted((s for s in options if not any(t < s for t in options)),
                  key=lambda s: (len(s), sorted(s)))


def launch_cuts(geom, pin, ordinary):
    p = geom.pins[pin]
    k = p["net"]
    ways = set()
    for at, leg in geom.patterns(pin):
        blockers = [*geom.conflicts(Point(at), k, 0), *geom.conflicts(leg, k, p["l"])]
        if all(rank == 4 and name in ordinary for rank, name in blockers):
            ways.add(frozenset(name for rank, name in blockers))
    return minimal_cuts(ways)


def shared_pair(graph, terminals, via, spacing):
    """Three independent nets cannot cross a cut of two one-hole regions."""
    tiny = {j for j, shape in enumerate(via) if single_site(shape.bounds, spacing)}
    for a in sorted(tiny):
        reduced = nx.restricted_view(graph, [("tap", a)], [])
        possible = {j for j in tiny if j > a}
        for contacts in terminals:
            # If removing a breaks this net, it already needs the cut.
            # Otherwise b must be mandatory in the reduced graph.
            required = required_portals(reduced, contacts)
            if required is not None:
                possible.intersection_update(required)
            if not possible:
                break
        if possible:
            return [dict(region=j, bounds=via[j].bounds) for j in (a, min(possible))]
    return []


def through_sites(view, ends):
    # A terminal may join several accessible regions of the same net.
    # A shared stem of a multi-terminal tree occupies a site only once.
    if len(ends) == 2:
        starts, goals = ends.values()
        paths = nx.multi_source_dijkstra_path(view, sorted(starts), weight=None) if starts else {}
        ways = [paths[v] for v in goals if v in paths]
        return min(ways, key=lambda row: (len(row), row)) if ways else None
    tree = view.copy()
    pins = [("pin", key) for key in sorted(ends)]
    tree.add_nodes_from(pins)
    for pin in pins:
        tree.add_edges_from((pin, zone) for zone in ends[pin[1]])
    paths = nx.single_source_shortest_path(tree, pins[0])
    if any(pin not in paths for pin in pins):
        return None
    return list(dict.fromkeys(node for pin in pins[1:] for node in paths[pin]))


def exclusion_tree(graph, terminals, small, limit=128):
    """A bounded disjunction proof. At least one owner must avoid a single-site region."""
    if any(len(ends) < 2 for ends in terminals.values()):
        return None
    remaining = limit

    def search(banned):
        nonlocal remaining
        if remaining <= 0:
            return None
        remaining -= 1
        taken = {}
        for name, ends in terminals.items():
            view = nx.restricted_view(graph, [("tap", j) for owner, j in banned if owner == name], [])
            path = through_sites(view, ends)
            if path is None:
                return dict(missing=name)
            for tag, j in path:
                if tag != "tap" or j not in small:
                    continue
                if j in taken:
                    owners = [taken[j], name]
                    children = []
                    for owner in owners:
                        child = search(banned | {(owner, j)})
                        if child is None:
                            return None
                        children.append(child)
                    return dict(region=j, bounds=small[j], owners=owners, exclude=children)
                taken[j] = name
        # A relaxed assignment or an exhausted budget proves no conflict.
        return None

    return search(set())


def joint_proof(geom, graph, access, via, cut, targets):
    from itertools import combinations

    spacing = separation(geom)
    nets = sorted(set(targets) | cut)
    terminals = {k: {key: v for key, v in access.items() if geom.pins[key]["net"] == k}
                 for k in nets}
    must = {k: required_portals(graph, own) for k, own in terminals.items()}
    cases = {}
    for k in targets:
        group = sorted(cut | {k})
        missing = [n for n in group if must[n] is None]
        conflicts = []
        for a, b in combinations(group, 2):
            for j in sorted((must[a] or set()) & (must[b] or set())):
                if single_site(via[j].bounds, spacing):
                    conflicts.append(dict(nets=[a, b], region=j, bounds=via[j].bounds))
        if missing:
            status = "no_individual_path"
        elif conflicts:
            status = "single_site_conflict"
        else:
            pair = shared_pair(graph, [terminals[name] for name in group], via, spacing)
            status = "two_site_conflict" if pair else "unresolved"
        cases[k] = dict(status=status, missing=missing, conflicts=conflicts)
        if status == "two_site_conflict":
            cases[k]["cut"] = pair
        elif status == "unresolved" and len(cut) >= 3:
            small = {j: shape.bounds for j, shape in enumerate(via) if single_site(shape.bounds, spacing)}
            proof = exclusion_tree(graph, {n: terminals[n] for n in group}, small)
            if proof:
                cases[k].update(status="joint_conflict", proof=proof)
    return dict(donors=sorted(cut), terminals=terminals, min_separation_um=spacing,
                required={k: None if s is None else sorted(s) for k, s in must.items()}, cases=cases)


def joint_worker(solution, task):
    donors, targets = task
    geom = Audit(solution)
    pins = [k for k, p in geom.pins.items() if p["net"] in targets]
    result = solve(geom, pins, set(donors), joint=targets)
    return dict(result["joint"], tap_to_regions=result["tap_to_regions"])


def support_trials(sol, geom, name, targets):
    """Probe a supply release which unlocked at least one ordinary open signal."""
    if name not in geom.sheets:
        pins = [key for key, p in geom.pins.items() if p["net"] in targets]
        trial = solve(geom, pins, {name}, joint=targets)
        return dict(trial["joint"], tap_to_regions=trial["tap_to_regions"])

    # Give the plane every drill region, ignoring competition even between
    # its own branches. Keep all package pads in place. Commit only one
    # candidate signal launch at a time, omitting the remaining signal.
    retained = [r for r in sol["routes"] if r["net"] != name]
    loose = Audit(dict(sol, routes=retained))
    ordinary = {r["net"] for r in retained} - geom.primary - geom.protected - geom.sheets
    via = next(v for r in sol["routes"] for v in r["vias"])
    rows = []
    for pin, p in geom.pins.items():
        k = p["net"]
        if k not in targets or geom.enumerate(pin)[-1]:
            continue
        for at, line in loose.patterns(pin):
            if loose.limit(Point(at), k, 0) != 5 or loose.limit(line, k, p["l"]) != 5:
                continue
            path = [list(map(int, xy)) for xy in line.coords]
            leg = dict(net=k, vias=[dict(via, at=at)],
                       lines=[[a, b, p["l"]] for a, b in zip(path, path[1:])])
            world = Audit(dict(sol, routes=retained + [leg]))
            test = solve(world, [], {name}, plane=name)
            options = {key: list(map(sorted, launch_cuts(world, key, ordinary))) for key in test["missing"]}
            rows.append(dict(pin=pin, net=k, leg=leg, missing=test["missing"], release_options=options,
                             terminals=test["terminal_regions"], tap_to_regions=test["tap_to_regions"]))
    return dict(launches=rows,
                scope="Each isolated terminal separately, only the finite surface patterns. "
                      "Every drill region may reach the declared plane. A remaining path is not a repair.")


def support_debits(sol, name):
    trials = [dict(target=t["net"], **item) for r in sol["diagnostic"]["rounds"]
              for t in r.get("augment", []) if not t["accepted"]
              for item in t["trials"] if item["net"] == name]
    return dict(left=sol["board"]["budget"] - sol["diagnostic"]["work"][name],
                rejected_augment=trials, rejected_work=sum(t["cost"] for t in trials))


def displaced_trials(geom, groups, ordinary, tried):
    """Open an alternative at a displaced owner's terminal, keeping every load."""
    choices = {}
    for row in groups:
        donors = set(row["donors"])
        for target, case in row["cases"].items():
            blocked = {n for conflict in case["conflicts"] for n in conflict["nets"]} & donors
            for name in sorted(blocked):
                for pin in row["terminals"][name]:
                    for cut in launch_cuts(geom, pin, ordinary):
                        triple = tuple(sorted(donors | cut))
                        if len(triple) == 3 and target not in tried.get(triple, ()):
                            choices.setdefault(triple, set()).add(target)
    return [(triple, sorted(keys)) for triple, keys in sorted(choices.items())]


def joint_trials(geom, sol, pins, ordinary, *, alternatives=False, displaced=False):
    """All qualifying pairs, optionally with triples that expose a second launch or are minimal."""
    from concurrent.futures import ProcessPoolExecutor
    from functools import partial
    from itertools import combinations

    access = {key: launch_cuts(geom, key, ordinary) for key in pins}
    targets = sorted({geom.pins[i]["net"] for i in pins})
    needs = {}
    for k in targets:
        left, right = [v for key, v in access.items() if geom.pins[key]["net"] == k]
        needs[k] = minimal_cuts({a | b for a in left for b in right})
    trials = []
    for pair in combinations(sorted(ordinary), 2):
        keys = [k for k, sets in needs.items() if any(s <= set(pair) for s in sets)]
        if keys:
            trials.append((pair, keys))
    extra = {}
    if alternatives:
        # A minimal triple may itself be the only entry. Otherwise require
        # that it opens two different choices at the terminals of one net.
        # Do not try every arbitrary third donor on the board.
        for key, cuts in needs.items():
            for sites in sorted({tuple(sorted(a | b)) for a in cuts for b in cuts if len(a | b) == 3}):
                extra.setdefault(sites, []).append(key)
    details = {}
    with ProcessPoolExecutor(max_workers=4) as pool:
        worker = partial(joint_worker, sol)
        groups = list(pool.map(worker, trials + sorted(extra.items()), chunksize=2))
        if displaced:
            tasks = displaced_trials(geom, groups[:len(trials)], ordinary, extra)
            details.update(displaced=list(pool.map(worker, tasks, chunksize=2)),
                           displaced_scope="Additional triples opening a launch at a competing displaced terminal. "
                                           "Only recorded single-site conflicts seed this search.")
    if alternatives:
        details.update(alternatives=groups[len(trials):],
                       alternative_scope="Minimal triples or unions of two minimal access cuts for the same target. "
                                         "All displaced terminals retained. Incomplete search, no new routes.")
    return dict(
        **details, ordinary=sorted(ordinary),
        per_net_left={k: sol["board"]["budget"]-sol["diagnostic"]["work"][k] for k in sorted(ordinary)},
        pin_cuts={k: list(map(sorted, rows)) for k, rows in access.items()},
        minimum_releases={k: list(map(sorted, rows)) for k, rows in needs.items()}, groups=groups[:len(trials)],
        scope=("Ordinary release pairs and selected triples. " if alternatives else "Two ordinary nets only. ")
              + "Both new surface escapes must fit the 44 patterns individually. "
              + ("Optimistic polygon regions test every displaced net. " if alternatives else
                 "Optimistic polygon regions test all three nets. ")
              + "Unresolved is not a routed result. No changes to board, solver, work ledger, or acceptance."
    )


def reference_elbows(sol, geom, targets):
    """Surface elbows between two existing through barrels that cover a candidate drill site."""
    from itertools import combinations
    wanted = defaultdict(set)
    for pin in targets:
        p = geom.pins[pin]
        for at, _ in geom.patterns(pin):
            wanted[(at, p["l"])].add(pin)
    for r in sol["routes"]:
        name = r["net"]
        if name not in sol["diagnostic"]["domains"]["references"] or name in geom.protected | geom.sheets:
            continue
        holes = {tuple(v["at"]) for v in r["vias"]}
        legs = defaultdict(list)
        for i, (a, b, layer) in enumerate(r["lines"]):
            for u, v in [(a, b), (b, a)]:
                if (tuple(u), layer) in wanted and tuple(u) not in holes and tuple(v) in holes:
                    legs[(tuple(u), layer)].append((i, v))
        for (corner, level), ends in legs.items():
            for (i, a), (j, z) in combinations(ends, 2):
                if (corner not in [(a[0], z[1]), (z[0], a[1])]
                        or abs(a[0]-z[0]) != geom.pitch or abs(a[1]-z[1]) != geom.pitch):
                    continue
                for layer in range(1, len(geom.b["copper"])+1):
                    if str(layer) in geom.b["planes"]:
                        continue
                    hits = sorted({k or "obstacle" for _, k in geom.conflicts(LineString([a, z]), name, layer)})
                    yield dict(net=name, corner=corner, remove=[i, j], add=[a, z, layer],
                               pins=sorted(wanted[(corner, level)]), conflicts=hits)


def reference_trials(sol, geom, targets, ordinary, exe):
    """Probe a reference reroute without dropping a load or claiming the new signal."""
    import time
    from common_024 import run
    from composition import cost
    from ddr_witness import digest, power_delta
    from hardware_037 import tokenizer

    engine = sha(exe)
    bpe = tokenizer()
    rows = list(reference_elbows(sol, geom, targets))
    for row in rows:
        if row["conflicts"]:
            continue
        old = next(r for r in sol["routes"] if r["net"] == row["net"])
        new = dict(old, lines=[line for i, line in enumerate(old["lines"]) if i not in row["remove"]] + [row["add"]])
        trial = dict(sol, routes=[new if r is old else r for r in sol["routes"]])
        wire = []
        start = time.perf_counter()
        check = run(dict(op="check", board=sol["board"], routes=trial["routes"]), exe=exe, strict=False, wire=wire)
        row["cost"] = dict(seconds=time.perf_counter()-start, **cost(wire, bpe))
        assert sha(exe) == engine
        row.update(routes=digest(trial["routes"]), geometry_drc=check.get("geometry_drc"),
                   opened=check.get("open"), error=check.get("error"))
        if not row["geometry_drc"] or row["opened"] != sol["open"]:
            continue
        row["resistance"] = power_delta(sol, trial, old, new)
        view = Audit(trial)
        row["probes"] = {}
        for pin in row["pins"]:
            if launch_cuts(view, pin, ordinary) != [frozenset()] or launch_cuts(geom, pin, ordinary) == [frozenset()]:
                continue
            target = view.pins[pin]["net"]
            peer, = [key for key, p in view.pins.items() if key != pin and p["net"] == target]
            cuts = launch_cuts(view, peer, ordinary)
            choices = [joint_worker(trial, (sorted(cut), [target])) for cut in cuts if len(cut) == 1]
            row["probes"][pin] = dict(peer=peer, cuts=list(map(sorted, cuts)), single_releases=choices)
    return dict(engine=engine, trials=rows, scope="One reference elbow at a time. Check changed copper then "
                "probe single-net releases for newly exposed terminals. No board edits or solver credit.")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--release-each", nargs="*", default=[])
    p.add_argument("--donor-cuts", action="store_true",
                   help="also remove each ordinary signal in turn and check shared mandatory drill regions")
    p.add_argument("--joint-cuts", nargs="?", const="pairs", choices=("pairs", "alternatives", "displaced"),
                   help="check ordinary release pairs and optionally selected three-net alternatives")
    p.add_argument("--reference-cuts", type=Path, metavar="EXE",
                   help="check alternative reference elbows and openings with the given executable")
    p.add_argument("--support-cuts", action="store_true",
                   help="remove each supply or reference in turn and test whether its terminals can return")
    p.add_argument("--surface-cuts", action="store_true", help="bound first-hole capacity on released copper")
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
    signals = names - geom.primary - geom.protected - geom.sheets
    if opt.reference_cuts:
        assert blocked and slots
        result["reference"] = reference_trials(r, geom, slots, signals, opt.reference_cuts.resolve())
    if opt.surface_cuts:
        assert blocked and slots
        result["surface"] = surface_trials(r, geom, signals, slots)
    if opt.support_cuts:
        assert blocked
        opt.release_each.extend(sorted(names - signals - geom.protected - set(opt.release_each)))
    if opt.joint_cuts:
        assert blocked
        result["joint"] = joint_trials(geom, r, slots, signals, alternatives=opt.joint_cuts != "pairs",
                                       displaced=opt.joint_cuts == "displaced")
    if opt.donor_cuts:
        result["ordinary"] = sorted(signals)
        opt.release_each.extend(sorted(signals - set(opt.release_each)))
        result["donor_scope"] = (
            "Necessary shared drill regions in the optimistic polygon graph for ordinary signals. "
            "One compact mandatory region can rule out a simultaneous return in this model. "
            "An unresolved pair is not a success. No proof for continuous geometry or other copper."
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
        trial = solve(geom, slots, {key}, check_donor=opt.donor_cuts)
        if opt.support_cuts and trial["paths"] and key in geom.primary | geom.sheets:
            trial["support"] = support_trials(r, geom, key, sorted(trial["paths"]))
            trial["budget"] = support_debits(r, key)
        result["removed"][key] = trial
        if not opt.donor_cuts or trial["paths"]:
            save(opt.out, result)
            print(key, len(trial["paths"]), sorted(trial["paths"]), flush=True)
    save(opt.out, result)


if __name__ == "__main__":
    main()
