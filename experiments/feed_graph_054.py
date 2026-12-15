"""Independent check of single-supply separation on PCB centrelines and positive conductance graphs."""

from collections import defaultdict, deque
from math import isfinite
from regulator_budget_054 import canonical, need, unique


def add(adj, a, b):
    need(a != b, "self edge")
    adj[a].add(b)
    adj[b].add(a)


def walk(adj, src, blocked=None):
    need(src in adj and src != blocked, "missing source")
    path = {src: None}
    todo = deque([src])
    while todo:
        u = todo.popleft()
        for v in sorted(adj[u]):
            if v != blocked and v not in path:
                todo.append(v)
                path[v] = u
    return path


def cut(adj, ports, source, high, targets):
    need(
        targets
        and len(set(ports.values())) == len(ports)
        and set(ports.values()) <= adj.keys()
        and high != source
        and high not in targets
        and source not in targets,
        "invalid ports",
    )
    start = ports[source]
    need(len(walk(adj, start)) == len(adj), "disconnected before cut")
    pred = walk(adj, start, ports[high])
    bypass = {}
    for pin in targets:
        t = ports[pin]
        if t in pred:
            points = []
            while t is not None:
                points.append(t)
                t = pred[t]
            bypass[pin] = list(reversed(points))
    return dict(
        mandatory=not bypass,
        nodes=len(adj),
        upstream_nodes=len(pred),
        bypassed=sorted(bypass),
        witness=next(iter(bypass.values()), None),
    )


def matrix_cut(graph, source, high, targets):
    adj = defaultdict(set)
    n = graph["nodes"]
    for a, b, g in graph["conductance_s"]:
        need(
            type(a) is int
            and type(b) is int
            and 0 <= a < n
            and 0 <= b < n
            and g > 0
            and isfinite(g),
            "invalid copper",
        )
        add(adj, a, b)
    need(len(adj) == n and graph["edges"] == len(graph["conductance_s"]), "matrix size")
    return cut(adj, graph["ports"], source, high, targets)


def site(part, offset):
    need(not part["bottom"] and part["rot"] in (0, 90, 180, 270), "top footprint")
    x, y = offset
    for _ in range(part["rot"] // 90):
        x, y = -y, x
    return part["at"][0] + x, part["at"][1] + y


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def delta(a, b):
    return a[0] - b[0], a[1] - b[1]


def inside(p, a, z):
    return all(
        min(lo, hi) <= x <= max(lo, hi) for x, lo, hi in zip(p, a, z, strict=True)
    )


def xy(at):
    # Half micron units retain intersections of opposed diagonal traces.
    return 2 * at[0], 2 * at[1]


def centreline(run, plane, locations):
    """Join plated contacts on each sheet; this is only an upper connectivity screen."""
    adj = defaultdict(set)
    sites = defaultdict(set)
    pts = {k: (1, *xy(v)) for k, v in locations.items()}
    sites[1].update(v[1:] for v in pts.values())
    for via in run["vias"]:
        need(not via.get("backdrill") and not via.get("vip"), "unmodelled drill")
        pos = xy(via["at"])
        for layer in range(via["first"], via["last"] + 1):
            sites[layer].add(pos)
            if layer == plane:
                add(adj, (layer, *pos), (layer, -1, -1))
            if layer > via["first"]:
                add(adj, (layer - 1, *pos), (layer, *pos))
    spans = defaultdict(list)
    for start, end, layer in run["lines"]:
        a, z = xy(start), xy(end)
        x, y = delta(z, a)
        need(a != z and (x == 0 or y == 0 or abs(x) == abs(y)), "invalid trace")
        sites[layer].update([a, z])
        u = ((x > 0) - (x < 0), (y > 0) - (y < 0))
        for b, c, v in spans[layer]:
            det = cross(u, v)
            if det:
                t = cross(delta(b, a), v) // det
                pt = (a[0] + t * u[0], a[1] + t * u[1])
                if inside(pt, a, z) and inside(pt, b, c):
                    sites[layer].add(pt)
        spans[layer].append((a, z, u))
    for layer, lines in spans.items():
        for a, z, u in lines:
            line = sorted(
                p
                for p in sites[layer]
                if inside(p, a, z) and cross(delta(p, a), u) == 0
            )
            for b, c in zip(line, line[1:]):
                add(adj, (layer, *b), (layer, *c))
    return adj, pts


def terminals(src):
    audit = src["supply_audit"]
    groups = audit["supply_groups"]["pairs"]
    main = unique(x for x in audit["domains"] if x["name"] == "controller")
    rail = main["net"]
    high = groups["VDDA"][0]
    targets = [groups[k][0] for k in ("VDD_1", "VDD_2", "VDDIO2")]
    board = src["board"]
    layer = unique(int(k) for k, v in board["planes"].items() if v == rail)
    locations = {}
    fixed = []
    drivers = []
    for part in board["parts"]:
        for key, _, role, pos, land in part["package"]["sites"]:
            if part["bind"].get(key) == rail:
                pin = part["id"] + "." + key
                contact = part["package"]["lands"][land]
                need(not contact.get("vip_um"), "unmodelled via in pad")
                if contact.get("pth_um"):
                    fixed.append(
                        dict(at=site(part, pos), first=1, last=len(board["copper"]))
                    )
                locations[pin] = site(part, pos)
                if role == "source":
                    drivers.append(pin)
    source = unique(drivers)
    need(
        set(locations) == set(src["schematic"]["nets"][rail])
        and main["source"][0] == source
        and set(main["feed"]) == set(targets + [high]),
        "supply graph pin map",
    )
    for case in src["physical"]["cases"]:
        for load in case["conditions"]["loads"]:
            a, b = load["source"]
            z, ret = load["sink"]
            need(
                isfinite(load["amps"])
                and load["amps"] >= 0
                and b not in locations
                and ret not in locations,
                "reverse load",
            )
            if a in locations or z in locations:
                need(a == source and z in locations and z != a, "secondary injection")
    return rail, layer, locations, fixed, source, high, targets


def geometry(routes, context):
    rail, layer, locations, fixed, source, high, targets = context
    positive = unique(r for r in routes if r["net"] == rail)
    adj, pts = centreline(
        dict(positive, vias=positive["vias"] + fixed), layer, locations
    )
    record = cut(adj, pts, source, high, targets)
    record["rail_sha256"] = canonical(positive)
    record["plane_bypass"] = bool(
        record["witness"] and (layer, -1, -1) in record["witness"]
    )
    return record


def compare(src, trial, answer, route_hash, pitch):
    branch = trial["reinforcement"]
    key = src["key"]
    certified = branch["final"]
    need(
        branch["accepted"] is True
        and key == certified["board"] == answer["board"]
        and trial["route_sha256"]
        == route_hash
        == certified["route_sha256"]
        == canonical(src["routes"])
        and branch["balance"]["after_sha256"] == route_hash,
        "mismatched final copper",
    )
    context = terminals(src)
    rail, _, locations, _, source, high, targets = context
    graph = answer["conductors"][rail]
    need(set(graph["ports"]) == set(locations), "missing matrix pin")
    copper = geometry(src["routes"], context)
    matrix = matrix_cut(graph, source, high, targets)
    need(copper["mandatory"] and matrix["mandatory"], "independent bypass")
    rows = certified["after"]
    need(
        sorted(r["pitch_um"] for r in rows) == [400, 500],
        "missing mesh or extra screen",
    )
    row = unique(r for r in rows if r["pitch_um"] == pitch)
    bound = row["cut"]
    need(
        bound["proved"] is True
        and bound["source"] == source
        and bound["higher"] == high
        and bound["nodes"] == matrix["nodes"]
        and bound["upstream_nodes"] == matrix["upstream_nodes"]
        and bound["lower_bound_uv"] == 0
        and row["net"] == rail
        and {z["lower"] for z in row["rows"]} == set(bound["lower"])
        and set(bound["lower"]) <= set(targets)
        and all(z["higher"] == high for z in row["rows"])
        and certified["bound"]["cuts"] == [r["cut"] for r in rows],
        "cut summary drift",
    )
    return dict(
        copper=copper, matrix=matrix, high=high, source=source, downstream=targets
    )
