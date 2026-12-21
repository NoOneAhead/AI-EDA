"""Independent reversal of an optional inner grounding mesh; never scores M09."""
from collections import defaultdict
from heapq import heappop, heappush
from pathlib import Path

import shapely as sh
from peer_origin_061 import digest, need
import readback_034 as rb


def _junctions(lines, m):
    """Node the emitted centre lines independently, including T and X crossings."""
    need(type(m["joint_count"]) is int and len(lines) <= m["joint_count"] <= 8192
         and all(a < z and ((a[0] == z[0]) != (a[1] == z[1])) for a,z in lines),
         "mesh emitted strokes")
    axes = sh.multilinestrings(lines)
    parts = sh.get_parts(sh.node(axes))
    need(len(parts) == m["joint_count"] and sh.length(axes) == m["length_um"]
         and all(len(s.coords) == 2 for s in parts), "mesh junction count or overlap")
    edges = sorted(tuple(sorted(tuple(map(int, xy)) for xy in s.coords)) for s in parts)
    need(digest(edges) == m["joint_sha256"], "mesh junction graph")
    return edges


def _reach(lines, anchors):
    """All edges must be on a simple path between two distinct drill centres."""
    adj = defaultdict(set)
    roots = set(anchors)
    for u, v in lines:
        need(u < v and ((u[0] == v[0]) != (u[1] == v[1])) and v not in adj[u], "mesh segment")
        adj[u].add(v)
        adj[v].add(u)
    need(roots and {u for u, ns in adj.items() if len(ns) == 1} == roots, "mesh leaves")

    # Start DFS from a real drilled leaf. A child separated by a cut vertex
    # must have a root below it. This also rejects dangling closed loops.
    order, low, rooted = {}, {}, {}
    for r in sorted(roots):
        if r in order:
            continue
        order[r] = low[r] = len(order)
        rooted[r] = 1
        stack = [(r, None, iter(adj[r]))]
        while stack:
            u, prev, ns = stack[-1]
            v = next(ns, None)
            if v is None:
                stack.pop()
                if prev is not None:
                    need(low[u] < order[prev] or rooted[u], "single-contact mesh lobe")
                    low[prev] = min(low[prev], low[u])
                    rooted[prev] += rooted[u]
            elif v not in order:
                order[v] = low[v] = len(order)
                rooted[v] = int(v in roots)
                stack.append((v, u, iter(adj[v])))
            elif v != prev:
                low[u] = min(low[u], order[v])
        need(rooted[r] >= 2, "one-root mesh")
    need(len(order) == len(adj), "floating mesh")
    distance = lambda u, v: abs(u[0]-v[0]) + abs(u[1]-v[1])
    queue = [(0, r) for r in sorted(roots)]
    best = {}
    while queue:
        cost, a = heappop(queue)
        if a not in best:
            best[a] = cost
            for z in adj[a]:
                if z not in best:
                    heappush(queue, (cost + distance(a, z), z))
    return (max(best[u] + best[v] + distance(u, v) for u, v in lines),
            sum(distance(u, v) for u, v in lines))


def _clear(lines, holes, roots, width, gap):
    """Independently reject side contact and unsplit intersections on this net."""
    axes = sh.linestrings(lines)
    tree = sh.STRtree(axes)
    pairs = tree.query(axes, predicate="dwithin", distance=width + gap - 1e-7)
    for i,j in zip(*pairs):
        if i < j:
            need(set(lines[i]).intersection(lines[j])
                 and axes[i].intersection(axes[j]).geom_type == "Point", "incidental mesh contact")
    for pt, v in holes.items():
        reserve = max(v["anti"] / 2, v["land"] / 2 + gap, v["tool"] / 2 + gap + 109)
        ids = tree.query(sh.Point(pt), predicate="dwithin", distance=width/2 + reserve - 1e-7)
        if pt in roots:
            need(len(ids) == 1 and pt in lines[ids[0]], "mesh barrel contact")
        else:
            need(len(ids) == 0, "mesh hole clearance")


def undo_inner_mesh(s, rows, root=Path(".")):
    """After DFT, undo the mesh before reversing the optional back-side bridges."""
    b, log = s["board"], s["inner_mesh"]
    cfg, layers, net = log["settings"], log["layers"], b["ground"]
    fixed = b["rules"].get("ground_fill_width_um")
    if fixed is not None:
        need(type(fixed) is int and b["line"] <= fixed <= 1600 and not fixed % 2
             and "balance" in s and not any(x in s for x in ("joints", "power_face"))
             and not b["rules"].get("power") and not b["rules"].get("width_um")
             and log["status"] == "geometry_only", "inner ground scope")
        prior = s["balance"]
    else:
        prior = s.get("balance", s["power_face"])
    need(net == log["net"] and log["qualified"] is False
         and log["not_evaluated"] == ["supplier residual copper","PDN","thermal","SI/EMC"]
         and cfg["distance"] == "undirected centreline to nearest grounded through via"
         and log["after_sha256"] == digest(list(rows.values()))
         and ("joints" not in s or "balance" in s)
         and log["before_sha256"] == prior["after_sha256"], "mesh revision")
    if log["status"] == "baseline_retained":
        need(not layers and log["reason"] and log["before_sha256"] == log["after_sha256"],
             "mesh rollback")
        return log["after_sha256"]
    n, r = len(b["copper"]), rows[net]
    directory = Path(root) / "library/hdi"
    policy = (rb.reference(directory / "parts23.json")["ML23"] if b["process"] == "ML23"
              else rb.reference(directory / "index.json")["entries"][b["process"]])
    w = b["rules"]["width_um"][net] if fixed is None else fixed
    pitch = w + b["gap"] + 2 * policy["etch"] + 2
    expected = [l for l in range(2,n) if str(l) not in b["planes"]]
    need(log["status"] == "geometry_only" and log["reason"] is None and layers
         and [m["layer"] for m in layers] == expected and net in b["planes"].values()
         and net not in b["locked"] and not (b["rules"]["clearance"] or policy["buildup"]
             or (fixed is None and (b["pairs"] or b.get("coupled") or b["npth"]))) and (fixed or b["rules"]["power"])
         and cfg["width_um"] == w and cfg["stride"] == (12 if fixed is not None else 4) and cfg["max_distance_um"] == 50000
         and cfg["segments_per_layer"] == 8192 and cfg["offset_limit"] == 5
         and cfg["extra_drill_clearance_um"] == 109
         and sum(m["count" if fixed is None else "joint_count"] for m in layers) <= 16384, "mesh policy or scope")
    barrels = {tuple(v["at"]): v for other in rows.values() for v in other["vias"]}
    need(len(barrels) == sum(len(x["vias"]) for x in rows.values())
         and all(v["first"] == 1 and v["last"] == n and v["drill"] == "through"
                 and not any(v[k] for k in ("nfp", "vip", "capped", "filled", "backdrill"))
                 for v in barrels.values()), "mesh via type")
    eligible = {tuple(v["at"]) for v in r["vias"]}
    need(2 <= len(eligible) <= 256 and w >= policy["min_line"] + 2 * policy["etch"]
         and (b["size"][0]//pitch+1)*(b["size"][1]//pitch+1) <= 160000, "mesh grid")
    from carrier_physical_061 import lead_hole
    for part in b["parts"]:
        site = (*part["at"], n if part["bottom"] else 1, part["rot"])
        for pin,_,_,xy,key in part["package"]["sites"]:
            land = part["package"]["lands"][key]
            need(not land.get("vip_um"), "mesh VIP")
            if land.get("pth_um"):
                pt = rb.pose(site, *xy)[0]
                need(pt not in barrels, "mesh duplicate hole")
                barrels[pt] = lead_hole(land, pt, b, n, part["bind"].get(pin), policy)
    for m in reversed(layers):
        i, l = m["start"], m["layer"]
        need(all(type(m[k]) is int for k in ("start","count","layer","length_um","step_um",
             "feasible","offsets","max_distance_x2_um")) and i >= 0 and 0 < m["count"] <= 8192
             and i + m["count"] == len(r["lines"])
             and 1 <= m["feasible"] <= m["offsets"] == min(len(eligible),cfg["offset_limit"]),
             "mesh budget")
        raw = r["lines"][i:]
        if fixed is not None:
            need(all(r["width_um"].pop(str(j), None) == fixed for j in range(i, len(r["lines"]))),
                 "mesh local width")
            if not r["width_um"]:
                del r["width_um"]
        need(digest(raw) == m["append_sha256"] and all(k == l for a,z,k in raw)
             and all(int(j) < i for j in r.get("width_um",{})), "mesh slice")
        lines = [(tuple(a), tuple(z)) for a,z,_ in raw]
        anchors = list(map(tuple, m["anchors_um"]))
        origin = tuple(m["origin_um"])
        need(anchors == sorted(set(anchors)) and len(anchors) >= 2 and set(anchors) <= eligible
             and origin in eligible and pitch == m["step_um"] and lines == sorted(lines)
             and all(all(type(x) is int for x in a+z) for a,z in lines), "mesh anchor")
        if fixed is not None:
            lines = _junctions(lines, m)
        peak, length = _reach(lines, anchors)
        need(peak == m["max_distance_x2_um"] <= 2 * cfg["max_distance_um"]
             and length == m["length_um"], "mesh path length")
        anchor_set = set(anchors)
        off_grid = {z if a in anchor_set else a for a,z in lines if a in anchor_set or z in anchor_set}
        need(all((p[1]-origin[1]) % pitch == 0 and (p in off_grid or (p[0]-origin[0]) % pitch == 0)
                 for e in lines for p in e if p not in anchor_set)
             and all(a[0] == z[0] for a,z in lines if a in anchor_set or z in anchor_set),
             "mesh lattice")
        _clear(lines, barrels, anchor_set, w, b["gap"])
        del r["lines"][i:]
    need(not any(l in expected for _,_,l in r["lines"])
         and digest(list(rows.values())) == log["before_sha256"], "unreported mesh edit")
    return log["after_sha256"]
