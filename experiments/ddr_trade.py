"""Offline evidence for one projected elbow, one removed detour and one new escape."""

from collections import defaultdict
from itertools import combinations, product
from math import dist

from shapely import LineString, Point
from ddr_aperture_052 import clearance, width_neutral
from ddr_reach_050 import Audit
from ddr_witness import close, digest, explicit_joints, face_step, face_walk, measure_all, need


def d2(a, z):
    return sum((x - y) ** 2 for x, y in zip(a, z, strict=True))


def first_site(sol, key, chip, port):
    # Use the original obstacles at the time of the failed face search.
    w = Audit(sol)
    h = face_step(sol["board"])
    corners = [[chip["at"][0] + x, chip["at"][1] + y] for x, y in product((-h, h), repeat=2)]
    for at in sorted(corners, key=lambda p: (d2(p, port["at"]), p)):
        if w.limit(Point(at), key, 0) == w.limit(LineString([chip["at"], at]), key, chip["l"]) == 5:
            return at


def lift(r, vi, site, face, inside, layers):
    old = r["vias"][vi]["at"]

    def edges(at):
        return [
            (i, layer, z if at == p else p) for i, (p, z, layer) in enumerate(r["lines"]) if at in (p, z)
        ]

    incident = sorted(edges(old), key=lambda edge: edge[1] != face)
    if len(incident) != 2:
        return
    (i, layer, p), (_, entry, _) = incident
    if layer != face or entry == face or (layers is not None and entry not in layers):
        return
    next_edges = [(j, z) for j, m, z in edges(p) if j != i and m == face]
    if len(next_edges) != 1 or any(v["at"] == p for v in r["vias"]):
        return
    j, z = next_edges[0]
    ax = 0 if p[0] == old[0] else 1
    if old[ax] != p[ax] or p[1 - ax] != z[1 - ax] or not min(p[ax], z[ax]) < site[ax] < max(p[ax], z[ax]):
        return
    v, t = old.copy(), p.copy()
    v[ax] = t[ax] = site[ax]
    if not all(map(inside, (old, v, t, z))):
        return
    lines = [line for n, line in enumerate(r["lines"]) if n not in (i, j)]
    lines.extend([[old, p, entry], [p, t, entry], [t, v, entry], [v, t, face], [t, z, face]])
    vias = r["vias"].copy()
    vias[vi] = dict(vias[vi], at=v)
    meta = dict(
        old_slots=[i, j],
        via_index=vi,
        entry_layer=entry,
        exit_layer=face,
        old_via=old,
        new_via=v,
        shift=r["net"],
        site=site,
    )
    return meta, dict(r, lines=lines, vias=vias)


def proposal(sol, active, frozen, delta, chip, port, site):
    b, d = sol["board"], sol["diagnostic"]
    reach = 12 * face_step(b)

    def inside(p):
        return all(
            min(u, v) - reach <= x <= max(u, v) + reach
            for x, u, v in zip(p, site, port["at"], strict=True)
        )

    pins = defaultdict(list)
    for pin in sol["pins"]:
        pins[pin["net"]].append(pin)
    blocked = frozen.union(
        sol["open"], d["domains"]["power"], d["domains"]["references"], b["planes"].values(), b["locked"]
    )
    blocked.update(k for a, z, _ in b["pairs"] for k in (a, z))
    blocked.update(k for c in b["coupled"] for k in c["nets"])
    lifts, shorts = [], []
    for i, (k, r) in enumerate(active.items()):
        pp = pins[k]
        roles = {p["role"] for p in pp}
        if (
            k in blocked
            or roles & {"power", "ground"}
            or ("source" in roles and roles <= {"source", "passive"})
            or d["work"][k] + delta.get(k, 0) >= b["budget"]
            or r["probe"] is not None
            or r.get("width_um")
            or any(p["land"].get("pth_um") or p["land"].get("vip_um") for p in pp)
            or any(
                v["vip"] or v["filled"] or v["capped"] or v["plate"] != (v["tool"] - v["finished"]) // 2
                for v in r["vias"]
            )
        ):
            continue
        if (
            len(pp) == len(r["vias"]) == 2
            and all(p["l"] == chip["l"] for p in pp)
            and all(inside(v["at"]) for v in r["vias"])
            and any(layer == port["l"] for _, _, layer in r["lines"])
        ):
            shorts.append((i, r))
        for vi, v in enumerate(r["vias"]):
            if inside(v["at"]) and (result := lift(r, vi, site, port["l"], inside, d["layers"])):
                lifts.append((i, *result))
    choices = [
        (
            (min(d2(m["old_via"], v["at"]) for v in r["vias"]), i, j, m["via_index"]),
            dict(m, reduce=r["net"]),
            changed,
        )
        for i, m, changed in lifts
        for j, r in shorts
        if i != j
    ]
    if choices:
        _, info, changed = min(choices, key=lambda x: x[0])
        return dict(info, combinations=len(choices)), changed


def branch(sol, k):
    """The existing centre graph proves connectivity. Count each wall contact once."""
    b = sol["board"]
    run = next(r for r in sol["routes"] if r["net"] == k)
    topo = next(r for r in sol["diagnostic"]["topology"] if r["net"] == k)
    pp = [p for p in sol["pins"] if p["net"] == k]
    explicit_joints(run)
    nodes = {(*p["at"], p["l"]) for p in pp}
    edges = len(run["lines"])
    xy = 0.0
    world = Audit(dict(sol, routes=[r for r in sol["routes"] if r["net"] != k]))
    for p, q, layer in run["lines"]:
        need(world.limit(LineString([p, q]), k, layer) == 5, "trade clearance")
        xy += dist(p, q)
        nodes.update(((*p, layer), (*q, layer)))
    z = [None, 0.0]
    for gap, c1, c2 in zip(b["dielectric"], b["copper"][:-1], b["copper"][1:], strict=True):
        z.append(z[-1] + gap + (c1 + c2) / 2)
    barrels = {tuple(v["at"]): v for v in sol["physics"]["barrels"] if v["net"] == k}
    wall = 0.0
    for v in run["vias"]:
        try:
            clearance(world, k, v)
        except AssertionError as exc:
            raise ValueError("trade clearance") from exc
        at = tuple(v["at"])
        row = barrels[at]
        used = [layer for layer in range(1, len(z)) if (*at, layer) in nodes]
        need(
            len(used) >= 2
            and row["used"] == [used[0], used[-1]]
            and row["span"] == [1, len(z) - 1]
            and row["stub_um"] == z[used[0]] + z[-1] - z[used[-1]],
            "trade via contact",
        )
        edges += len(used) - 1
        wall += z[used[-1]] - z[used[0]]
    for u, v in combinations(run["vias"], 2):
        need(
            dist(u["at"], v["at"])
            >= max(world.anti + world.proc["min_line"], world.tool + world.proc["hole_gap"]),
            "trade drill",
        )
    need(edges == len(nodes) - 1 and close(xy, width_neutral(run)), "trade non-tree")
    need(
        topo["terminals"] == [p["id"] for p in pp]
        and topo["segments"] == len(run["lines"])
        and topo["vias"] == len(run["vias"])
        and topo["width_um"] == b["line"]
        and topo["clearance_um"] == b["gap"],
        "trade topology",
    )
    if len(pp) == 2:
        paths, _ = measure_all(sol, {k})
        need(close(paths[k]["total_um"], xy + wall), "trade length")
    else:
        need(len(pp) > 2 and topo["length_um"] is None, "trade branch length")
    return dict(terminals=len(pp), vias=len(run["vias"]), xy_um=xy, active_wall_um=wall)


def review(old, new, targets, history, tail, delta, cursor, limit):
    old_work = old["diagnostic"]["work"]
    per_net = old["board"]["budget"]
    now = {r["net"]: r for r in new["routes"]}
    frozen = {r["opposite_face"] for r in history if "opposite_face" in r and r["accepted"]}
    active = {r["net"]: r for r in old["routes"] if r["net"] not in frozen}
    pending, donors = [], {}
    for row in history:
        if "opposite_face" not in row:
            continue
        key = row["opposite_face"]
        if row["accepted"]:
            active[key] = now[key]
        elif key in targets and row["rejection"] == "no clear face":
            at = first_site(dict(old, routes=list(active.values())), key, *targets[key])
            if at is not None:
                pending.append((key, at))
    events = iter(tail)
    for k, site in pending:
        if limit - cursor < 3 or old_work[k] + delta.get(k, 0) >= per_net:
            continue
        found = proposal(old, active, frozen, delta, *targets[k], site)
        if found is None:
            continue
        meta, moved = found
        a, b = meta["shift"], meta["reduce"]
        record = next(events, None)
        expected = dict(meta, face_trade=k, prior=[active[a], active[b]])
        need(
            record
            and set(record)
            == set(expected)
            | {"cost", "charges", "visibility_tests", "expanded", "accepted", "rejection"}
            and digest({n: record[n] for n in expected}) == digest(expected),
            "trade identity",
        )
        charges, cost, tests = (record[n] for n in ("charges", "cost", "visibility_tests"))
        need(
            set(charges) == {k, a, b}
            and charges[a] == 1
            and type(cost) is int
            and all(type(v) is int and v >= 1 for v in charges.values())
            and cost == sum(charges.values())
            and type(record["expanded"]) is int
            and cursor + cost == record["expanded"] <= limit
            and type(tests) is int
            and 0 <= tests <= 18 * (cost - 3),
            "trade debit",
        )
        cursor += cost
        for name, n in charges.items():
            delta[name] = delta.get(name, 0) + n
            need(old_work[name] + delta[name] <= per_net, "trade net budget")
        error = record["rejection"]
        if record["accepted"] is False:
            need(isinstance(error, str) and error.strip(), "trade outcome")
            continue
        need(record["accepted"] is True and error is None, "trade outcome")
        need(digest(now[a]) == digest(moved) and now[k]["vias"][0]["at"] == site, "trade projected shift")
        run = now[b]
        pp = [p for p in old["pins"] if p["net"] == b]
        need(run == dict(active[b], vias=[], lines=run["lines"]), "trade retained detour")
        reach = 12 * face_step(old["board"])
        face_walk(run["lines"], pp[0]["l"], pp[1]["at"], pp[0]["at"], reach)
        port = targets[k][1]
        face_walk(now[k]["lines"][:-1], port["l"], port["at"], site, reach)
        need(
            charges[b] > len(run["lines"])
            and charges[k] >= len(now[k]["lines"])
            and tests >= len(run["lines"]) + len(now[k]["lines"]) - 1,
            "trade unbilled path",
        )
        for name in (a, b):
            donors[name] = dict(before=branch(old, name), after=branch(new, name))
        frozen.update((k, a, b))
        active.update({n: now[n] for n in (a, b, k)})
    need(next(events, None) is None, "trade eligibility")
    return cursor, dict(donors=donors)
