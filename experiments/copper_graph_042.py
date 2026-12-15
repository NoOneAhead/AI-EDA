"""Nominal through-hole connectivity and clearance from HDI board data, without CAM."""

import math
from collections import defaultdict
from delivery_042 import require, match, unique


def copper_graph(board, routes, parts, *, incomplete=False):
    """Conservative rounded cutouts. No use of engine open/connected flags."""
    from shapely import Point, box, LineString, STRtree, union_all, get_parts

    n = len(board["copper"])
    w, h = board["size"]
    planes = {int(k): v for k, v in board["planes"].items()}
    require(
        not board.get("npth")
        and not board.get("mounts")
        and not board.get("rules", {}).get("clearance")
        and not board.get("coupled"),
        "MODEL",
        "holes or nonuniform pair rules",
        "UNSUPPORTED",
    )
    require(
        all(1 < layer < n for layer in planes), "MODEL", "outer plane", "UNSUPPORTED"
    )
    q = 96
    correction = 1 / math.cos(math.pi / (4 * q))
    outline = box(0, 0, w, h)
    layers = defaultdict(lambda: defaultdict(list))
    terminals = []
    apertures = []
    for ref, item in parts.items():
        layer = n if item["placement"]["face"] == "B" else 1
        for slot, pad in item["pins"].items():
            key = f"{ref}.{slot}"
            net = pad["net"] or f"!{key}"
            x, y = pad["at_um"]
            dx, dy = pad["size_um"]
            require(pad["land"]["rect"], "MODEL", key, "UNSUPPORTED")
            layers[layer][net].append(
                box(x - dx / 2, y - dy / 2, x + dx / 2, y + dy / 2)
            )
            terminals.append((net, key, layer, Point(x, y)))
    traces = unique((r["net"], r) for r in routes)
    match(
        set(traces),
        {name for name, *_ in terminals if not name.startswith("!")},
        "TRACE_SET",
        "routes",
    )
    match(
        set(board["probes"]),
        {net for net, r in traces.items() if r.get("probe")},
        "PROBE_SET",
        "routes",
    )
    require(set(planes.values()) <= set(traces), "PLANE_NET", "board")
    for net, r in traces.items():
        base = board["rules"].get("width_um", {}).get(net, board["line"])
        for j, (a, b, layer) in enumerate(r["lines"]):
            require(layer in range(1, n + 1) and a != b, "TRACE", f"{net} segment {j}")
            require(
                layer not in planes,
                "TRACE_ON_PLANE",
                f"{net} layer {layer}",
                "UNSUPPORTED",
            )
            width = r.get("width_um", {}).get(str(j), base)
            require(width >= board["line"], "TRACE_WIDTH", net)
            layers[layer][net].append(LineString([a, b]).buffer(width / 2, quad_segs=q))
        if r.get("probe"):
            at, layer = r["probe"]
            require(layer in (1, n), "PROBE_FACE", net)
            point = Point(at)
            layers[layer][net].append(point.buffer(250, quad_segs=q))
            terminals.append((net, "probe." + net, layer, point))
        for v in r["vias"]:
            require(
                v["drill"] == "through"
                and not (v.get("nfp") or v.get("backdrill") or v.get("vip")),
                "MODEL",
                net + " via",
                "UNSUPPORTED",
            )
            match((v["first"], v["last"]), (1, n), "VIA_SPAN", net)
            match(
                [v[k] for k in ("tool", "finished", "land")],
                board["through_um"],
                "VIA_TOOL",
                net,
            )
            match(v["tool"] - v["finished"], 2 * v["plate"], "VIA_WALL", net)
            require(
                v["plate"] > 0
                and v["land"]
                > v["tool"]
                > v["finished"]
                >= board["min_finished_um"]
                > 0,
                "VIA_DIM",
                net,
            )
            if set(planes.values()) - {net}:
                require(v["anti"] - v["land"] >= 2 * board["gap"], "ANTIPAD", net)
            center = Point(v["at"])
            ring = center.buffer(v["land"] / 2, quad_segs=q)
            for layer in range(1, n + 1):
                layers[layer][net].append(ring)
            apertures.append((net, center, v))
    unique((tuple(v["at"]), net) for net, _, v in apertures)
    holes = union_all(
        [c.buffer(v["tool"] / 2 * correction, quad_segs=q) for _, c, v in apertures]
    )
    for layer, plane in planes.items():
        anti = union_all(
            [
                c.buffer(v["anti"] / 2 * correction, quad_segs=q)
                for net, c, v in apertures
                if net != plane
            ]
        )
        edge = board["rules"].get("edge_um")
        if edge is None:
            edge = 300
        require(type(edge) is int and 0 <= edge < min(w, h) / 2, "EDGE", "plane inset")
        layers[layer][plane].append(
            box(edge, edge, w - edge, h - edge).difference(anti)
        )
    indices = {}
    ids = []
    minimum = None
    for i in range(1, n + 1):
        labels = []
        shapes = []
        for net, pieces in layers[i].items():
            copper = union_all(pieces).difference(holes)
            require(
                not copper.is_empty and outline.covers(copper),
                "COPPER_EXTENT",
                f"{i}/{net}",
            )
            for shape in get_parts(copper):
                shapes.append(shape)
                labels.append(net)
        tree = STRtree(shapes)
        indices[i] = tree, len(ids)
        ids.extend(labels)
        for j, obj in enumerate(shapes):
            for k in tree.query(obj, predicate="dwithin", distance=board["gap"] + 50):
                if k <= j or labels[j] == labels[k]:
                    continue
                distance = float(obj.distance(shapes[k]))
                loc = f"{i}/{labels[j]}/{labels[k]} {distance:.5f}um"
                require(distance > 0, "SHORT", loc)
                require(distance + 1e-7 >= board["gap"], "CLEARANCE", loc)
                if minimum is None or minimum["distance_um"] > distance:
                    minimum = dict(
                        layer=i, nets=[labels[j], labels[k]], distance_um=distance
                    )
    parent = list(range(len(ids)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def hit(name, layer, geometry, where):
        tree, base = indices[layer]
        hits = tree.query(geometry, predicate="intersects")
        require(len(hits) == 1, "CONTACT", str(where))
        index = base + int(hits[0])
        match(ids[index], name, "COPPER_OWNER", where)
        return index

    for net, center, v in apertures:
        witness = center.buffer((v["tool"] + v["land"]) / 4, quad_segs=q).boundary
        first = hit(net, 1, witness, v["at"])
        for layer in range(2, n + 1):
            other = hit(net, layer, witness, v["at"])
            parent[root(other)] = root(first)
    if incomplete:
        groups = defaultdict(lambda: defaultdict(list))
        for net, pin, layer, point in terminals:
            groups[net][root(hit(net, layer, point, pin))].append(pin)
        parts = {
            net: sorted(sorted(group) for group in sets.values())
            for net, sets in groups.items()
            if len(sets) > 1
        }
        dangling = sorted(
            ids[i]
            for i in range(len(parent))
            if root(i) == i and i not in groups[ids[i]]
        )
        return dict(
            status="INCOMPLETE" if parts or dangling else "CONNECTED",
            open=sorted(parts),
            partitions=parts,
            floating=dangling,
            islands=len(ids),
            closest=minimum,
        )
    nets = {}
    for net, pin, layer, point in terminals:
        group = root(hit(net, layer, point, pin))
        match(nets.setdefault(net, group), group, "OPEN", pin)
    match(len(set(nets.values())), len(nets), "SHORT", "terminals")
    match(
        {root(j) for j in range(len(parent))}, set(nets.values()), "FLOATING", "copper"
    )
    return dict(
        status="PASS",
        scope="Nominal rectangular SMD copper and through-via connectivity. No physical process proof.",
        layers=n,
        terminals_and_probes=len(terminals),
        via_count=len(apertures),
        components=len(nets),
        islands=len(ids),
        closest_within_gap_plus_50_um=minimum,
        polygon_segments_per_quadrant=q,
        anti_radial_bound_um=max(
            (v["anti"] / 2 * (correction - 1) for _, _, v in apertures), default=0
        ),
    )
