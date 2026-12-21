"""Reverse native local surface edits. Independent Gerber and electrical checks remain mandatory."""

from collections import Counter, defaultdict
from copy import deepcopy
from itertools import pairwise
from math import dist
from buck_copper import length
from delivery_042 import json_hash as stamp
from peer_origin_061 import need
from usb_parts_032 import rejects
from usb_review_046 import pin_xy


def transfer(run, pins, board):
    """Re-derive all possible barrel actions in original via order, including skips."""
    import shapely as sh

    key, lines, vias = run["net"], run["lines"], run["vias"]
    width = board["line"]
    gap = board["rules"]["clearance"].get(key, board["gap"])
    pads = []
    for p in pins:
        x, y = p["at"]
        w, h = p["land"]["size"]
        pads.append(
            (sh.box(x - w / 2, y - h / 2, x + w / 2, y + h / 2), 0)
            if p["land"]["rect"]
            else (sh.Point(x, y), w / 2)
        )
    changes = []
    for via in vias.copy():
        p = via["at"]
        pt, r = sh.Point(p), via["land"] / 2
        if any(pt.distance(pad) <= r + s for pad, s in pads):
            continue

        def axial(i):
            return sh.LineString(lines[i][:2])

        top = [i for i, (a, z, k) in enumerate(lines) if k == 1 and p in (a, z)]
        arms = [i for i, (a, z, k) in enumerate(lines) if k != 1 and p in (a, z)]
        if (
            len(top) != 2
            or len(arms) > 1
            or any(
                pt.distance(axial(i)) <= r + width / 2 for i, line in enumerate(lines) if p not in line[:2]
            )
        ):
            continue
        index = vias.index(via)
        action = dict(index=index, via=via, at=p, face=top)
        if not arms:
            changes.append(action | dict(action="remove_unused"))
            vias.pop(index)
            continue
        j = arms[0]
        a, z, layer = lines[j]
        end = z if p == a else a
        step = (via["land"] + width + 1) // 2 + gap
        if all(u != v for u, v in zip(p, end)) or dist(p, end) <= step:
            continue
        to = [u + step * ((v > u) - (v < u)) for u, v in zip(p, end)]
        if any(sh.Point(to).distance(axial(i)) < r + width / 2 + gap - 1e-8 for i in top):
            continue
        changes.append(action | dict(action="move_branch", line=j, layer=layer, to=to))
        vias[index] = via | dict(at=to)
        lines[j] = [to, z, layer] if a == p else [a, to, layer]
        lines.append([p, to, 1])
    return changes


def fork_geometry(board, prior, stem):
    """The deleted barrel has no final NC row. Bind it to the surviving routed stack."""
    layers = len(board["copper"])
    spec = board.get("through_um")
    tool, finished, land = [240, 200, 400] if spec is None else spec
    anti = stem["anti"]
    need(
        all(type(x) is int and 2 <= x <= 30000 and x % 2 == 0 for x in (tool, finished, land, anti))
        and 24 <= tool - finished <= 160 and finished >= (board.get("min_finished_um") or 0)
        and land > tool and anti >= land + 2 * board["gap"],
        "surface fork through dimensions",
    )
    model = dict(drill="through", first=1, last=layers, tool=tool, finished=finished,
                 land=land, plate=(tool - finished) // 2, anti=anti, filled=False, capped=False,
                 vip=False, nfp=[], backdrill=None)

    def inside(pt):
        return len(pt) == 2 and all(type(c) is int and 0 <= c <= size for c, size in zip(pt, board["size"], strict=True))

    need(
        all(inside(h["at"]) and stamp(h) == stamp(model | dict(at=h["at"])) for h in prior["vias"])
        and len({tuple(h["at"]) for h in prior["vias"]}) == len(prior["vias"]),
        "surface fork through stack",
    )
    for x, y, l in prior["lines"]:
        need(
            type(l) is int and 1 <= l <= layers and str(l) not in board["planes"]
            and inside(x) and inside(y)
            and x != y and (x[0] == y[0] or x[1] == y[1] or abs(x[0] - y[0]) == abs(x[1] - y[1])),
            "surface fork prior span",
        )


def fork_proof(board, raw, runs, blocked, taps, spent):
    """Reconstruct sharing of a direct escape before any later surface edit."""
    import shapely as sh

    pins = {p["id"]: p for p in raw["pins"]}
    diag = raw["diagnostic"]
    forks, shared = diag["surface_forks"], diag.get("shared_shunts", [])
    need(isinstance(forks, list) and isinstance(shared, list)
         and ("shared_shunts" not in diag or shared and diag["access_policy"] == "channel")
         and len(forks) + len(shared) <= diag["access"], "surface fork inventory")
    keys = set()
    for number, fork in enumerate(forks + shared):
        net = fork["net"]
        a, z = fork["start"], fork["end"]
        src, end = pins[a], pins[z]
        p, q, side = src["at"], end["at"], src["l"]
        host, peer = a.partition(".")[0], z.partition(".")[0]
        other = [v for k, v in pins.items() if k.partition(".")[0] == peer and k != z]
        need(
            net in runs and net and net not in keys | blocked and net not in board["planes"].values()
            and net != board["ground"] and net == src["net"] == end["net"]
            and src["role"] == "source" and src["array"] is False and end["role"] == "passive"
            and all(v["role"] == "passive" for k, v in pins.items() if k != a and v["net"] == net)
            and len(other) == 1 and other[0]["role"] == "passive" and other[0]["net"] == board["ground"]
            and side in (1, len(board["copper"])) and side == end["l"] == other[0]["l"]
            and all(not t["land"].get("pth_um") and not t["land"].get("vip_um") for t in (src, end, other[0]))
            and any(u == host and v == peer and dist(p, q) <= bound for u, v, bound in board["rules"]["near"])
            and 1 + spent.get(net, 0) + taps.get(net, 0) <= diag["work"].get(net, 0),
            "surface fork owner or work",
        )
        keys.add(net)
        r, tip = runs[net], fork["tap"]
        holes = [v for v in r["vias"] if v["at"] == tip]
        need(len(holes) == 1 and (p[0] == tip[0]) != (p[1] == tip[1]), "surface fork barrel")
        gap = board["rules"].get("clearance", {}).get(net, board["gap"])
        radius = (holes[0]["land"] + board["line"] + 1) // 2 + gap
        join = [v - radius * ((v > u) - (v < u)) for u, v in zip(p, tip, strict=True)]
        corner = [j if x != y else h for j, x, y, h in zip(join, p, tip, q, strict=True)]
        target = dict(net=net, start=a, end=z, tap=tip, join=join, corner=corner, layer=side)
        path = sh.LineString([p, join, corner, q])
        need(
            radius < dist(p, tip) and join != corner
            and sum(dist(s, t) for s, t in pairwise([p, join, corner, q])) == sum(abs(x-y) for x, y in zip(p, q))
            and all(path.distance(sh.Point(v["at"])) >= (v["land"] + board["line"]) / 2 + gap
                    for v in r["vias"]),
            "surface fork crosses a barrel",
        )
        if number >= len(forks):
            # A reserved fan is already in the original copper. Its leaf runs
            # from the capacitor back to a tee before the surviving through tap.
            need(stamp(target) == stamp(fork) and len([v for v in pins.values() if v["net"] == net]) >= 3
                 and not r.get("width_um") and r["probe"] is None
                 and all(r["lines"].count([s, t, side]) == 1 for s, t in
                         [(p, join), (join, tip), (q, corner), (corner, join)] if s != t),
                 "shared shunt reconstruction")
            fork_geometry(board, r, holes[0])
            continue
        prior = fork["prior"]
        need(
            prior["net"] == net and prior["probe"] is None and not prior.get("width_um")
            and len(prior["vias"]) == len(r["vias"]) + 1,
            "surface fork source",
        )
        # Strip just the capacitor leaf, its through barrel, and the
        # unbranched single-layer continuation to the source barrel.
        fork_geometry(board, prior, holes[0])
        orig = deepcopy(prior)
        (barrel,) = [v for v in orig["vias"] if v not in r["vias"]]
        here = barrel["at"]
        need(
            (q[0] == here[0]) != (q[1] == here[1])
            and [q, here, side] in orig["lines"] and [p, tip, side] in orig["lines"]
            and here != tip,
            "surface fork removed barrel",
        )
        orig["vias"].remove(barrel)
        orig["lines"].remove([q, here, side])
        levels = set()
        while here != tip:
            segments = [span for span in orig["lines"] if here in span[:2]]
            need(len(segments) == 1 and all(v["at"] != here for v in orig["vias"]),
                 "surface fork branch")
            x, y, layer = segments[0]
            levels.add(layer)
            here = y if here == x else x
            orig["lines"].remove(segments[0])
        need(len(levels) == 1 and side not in levels, "surface fork internal chain")
        orig["lines"].remove([p, tip, side])
        orig["lines"].extend([[x, y, side] for x, y in pairwise([p, join, corner, q]) if x != y])
        orig["lines"].append([join, tip, side])
        height = sum(board["dielectric"])
        added = length(r["lines"]) - length(prior["lines"])
        need(added < height and stamp(orig) == stamp(r), "surface fork unrelated edit or length")
        target.update(prior=prior, added_planar_um=added, removed_height_min_um=height)
        need(
            stamp(target) == stamp(fork) and all(r["lines"].count([s, t, side]) == 1 for s, t in
                    [(p, join), (join, tip), (join, corner), (corner, q)] if s != t),
            "surface fork reconstruction",
        )
        # rows holds the same mutable run. Restore before checking the
        # aggregate digest so a deleted fork record cannot pass unnoticed.
        r.clear()
        r.update(deepcopy(prior))


def undo_supply(board, raw, runs, spent, blocked, taps):
    """Pop only the suffix of straight local bridges, in reverse proximity-rule order."""
    import shapely as sh

    costs = Counter()
    pins = {p["id"]: p for p in raw["pins"]}
    cursor = reversed(board["rules"].get("near", []))
    while taps and any(c.get("action") == "surface_supply" for c in taps[-1]["changes"]):
        tap = taps.pop()
        net = tap["net"]
        need(
            len(tap["changes"]) == 1 and net in runs and net and net != board["ground"]
            and net not in blocked and net not in board["planes"].values(),
            "surface supply protection",
        )
        run = runs[net]
        edit = tap["changes"][0]
        a, z = edit["start"], edit["end"]
        peer = z.partition(".")[0]
        need(a in pins and z in pins, "surface supply identity")
        src, end = pins[a], pins[z]
        returns = [p for k, p in pins.items() if k != z and k.partition(".")[0] == peer]
        need(len(returns) == 1, "surface supply shunt")
        ret = returns[0]
        p, q, layer = src["at"], end["at"], src["l"]
        need(
            src["role"] == "power" and src["array"] is False
            and end["role"] == ret["role"] == "passive"
            and src["net"] == end["net"] == net and ret["net"] == board["ground"]
            and layer == end["l"] == ret["l"] and layer in (1, len(board["copper"]))
            and all(not t["land"].get("pth_um") and not t["land"].get("vip_um") for t in (src, end, ret))
            and p != q and (p[0] == q[0] or p[1] == q[1])
            and any(u == a and v == peer and dist(p, q) <= bound for u, v, bound in cursor),
            "surface supply proximity",
        )
        costs[net] += 1
        need(costs[net] + spent.get(net, 0) <= raw["diagnostic"]["work"].get(net, 0), "supply work")
        line = [p, q, layer]
        need(run["lines"] and run["lines"][-1] == line, "surface supply suffix")
        after = stamp(run)
        run["lines"].pop()
        axis = sh.LineString([p, q])
        need(
            all(axis.intersection(sh.LineString([u, v])).length == 0
                for u, v, side in run["lines"] if side == layer),
            "surface supply duplicate copper",
        )
        action = dict(action="surface_supply", start=a, end=z, line=line)
        expected = dict(net=net, tried=1, changes=[action], before=stamp(run), after=after)
        need(stamp(tap) == stamp(expected), "surface supply replay")
    return dict(costs)


def undo_taps(board, raw, runs, spent, blocked):
    """Undo successful tap groups. Unsuccessful attempts have no action log."""
    taps = list(raw["diagnostic"].get("surface_taps", []))
    costs = undo_supply(board, raw, runs, spent, blocked, taps)
    work = raw["diagnostic"]["work"]
    names = [t["net"] for t in taps]
    need(names == [k for k in runs if k in names], "surface tap order")
    live = {stamp(v | dict(at=None)) for r in runs.values() for v in r["vias"] if v["drill"] == "through"}
    for tap in taps:
        k = tap["net"]
        r = runs[k]
        pins = [p for p in raw["pins"] if p["net"] == k]
        need(
            k not in costs and k not in blocked
            and k not in board["planes"].values()
            and len(pins) >= 3
            and sum(p["role"] == "source" for p in pins) == 1
            and all(
                p["l"] == 1
                and p["role"] in ("source", "passive")
                and not p["land"].get("pth_um")
                and not p["land"].get("vip_um")
                for p in pins
            ),
            "surface tap eligibility",
        )
        need(
            tap["changes"] and stamp(r) == tap["after"] and tap["before"] != tap["after"],
            "tap and repair discontinuity",
        )
        lines, vias = r["lines"], r["vias"]
        size = length(lines)
        for edit in reversed(tap["changes"]):
            i, p, v = edit.get("index"), edit.get("at"), edit.get("via")
            need(
                type(i) is int
                and 0 <= i <= len(vias)
                and isinstance(v, dict)
                and v.get("at") == p
                and (not live or stamp(v | dict(at=None)) in live)
                and all(x["at"] != p for x in vias),
                "tap via identity",
            )
            if edit["action"] == "remove_unused":
                vias.insert(i, v)
                continue
            j, side, to = edit.get("line"), edit.get("layer"), edit.get("to")
            need(
                edit["action"] == "move_branch"
                and type(j) is int
                and 0 <= j < len(lines) - 1
                and lines.pop() == [p, to, 1]
                and i < len(vias)
                and vias[i] == v | dict(at=to)
                and lines[j][2] == side
                and to in lines[j][:2],
                "tap branch",
            )
            lines[j] = [p if x == to else x for x in lines[j][:2]] + [side]
            vias[i] = v
        need(
            type(tap.get("tried")) is int
            and tap["tried"] == len(vias)
            and len(vias) + spent.get(k, 0) <= work.get(k, 0),
            "tap work",
        )
        costs[k] = len(vias)
        tool, finished, land = board.get("through_um") or [240, 200, 400]
        need(
            all(
                v["drill"] == "through"
                and v["first"] == 1
                and v["last"] == len(board["copper"])
                and not (v["nfp"] or v["filled"] or v["capped"] or v["vip"] or v["backdrill"] is not None)
                and [v["tool"], v["finished"], v["land"]] == [tool, finished, land]
                and v["plate"] * 2 == tool - finished
                and v["anti"] >= land + 2 * board["gap"]
                for v in vias
            )
            and length(lines) == size
            and stamp(r) == tap["before"],
            "surface tap input",
        )
        trial = deepcopy(r)
        need(
            stamp(transfer(trial, pins, board)) == stamp(tap["changes"]) and stamp(trial) == tap["after"],
            "surface tap operation",
        )
    return costs


def groups(lines, layer, ports):
    graph = defaultdict(list)
    for a, z, side in lines:
        if layer == side:
            graph[tuple(a)].append(tuple(z))
            graph[tuple(z)].append(tuple(a))
    loose = {p for p in graph if len(graph[p]) == 1 and p not in ports}
    unseen, components = set(ports), set()
    while unseen:
        stack, seen = [unseen.pop()], set()
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                stack.extend(graph[p])
        unseen -= seen
        components.add(frozenset(seen & ports))
    return components, loose


def path(lines, layer, label):
    ends = Counter()
    need(1 <= len(lines) <= 3, "surface path size")
    for a, z, face in lines:
        dx, dy = (abs(x - y) for x, y in zip(a, z, strict=True))
        need(
            face == layer
            and a != z
            and (not dx or not dy or dx == dy)
            and all(type(v) is int for v in a + z),
            "surface span",
        )
        ends.update((tuple(a), tuple(z)))
    need(
        len(ends) == len(lines) + 1
        and max(ends.values()) <= 2
        and len({frozenset((tuple(a), tuple(z))) for a, z, _ in lines}) == len(lines)
        and (label == "cut" or all(a[1] == z[0] for a, z in pairwise(lines))),
        "surface chain",
    )
    return {p for p in ends if ends[p] == 1}, {p for p in ends if ends[p] == 2}


def junction(run, edit, board, rest):
    """Recover the actual branch, independent of the solver's slit count."""
    import shapely as sh

    side = edit["layer"]
    old, new = edit["removed"], edit["added"]
    need(1 <= len(old) <= 12 and len(new) <= 4 * len(old)
         and length(new) < length(old), "surface branch size")
    for e in old + new:
        path([e], side, "cut")
    if edit["kind"]=="cross":
        # The original copper crosses at an internal point of both
        # centrelines. Derive that point from the old paths with GEOS.
        # Never credit a nearby trace, contact on another layer or a
        # segment end touching only the envelope of the proposed join.
        need(len(old)==3 and len(new)==4 and 1<side<len(board["copper"])
             and str(side) not in board["planes"], "signal cross size")
        start,join,_=new[0]
        base,other,_=new[1]
        end,target,_=new[3]
        common=set(map(tuple,old[0][:2])) & set(map(tuple,old[1][:2]))
        need(len(common)==1, "signal prior corner")
        corner=list(next(iter(common)))
        via=next((x for x in run["vias"] if x["at"]==target),None)
        across=sh.LineString(old[1][:2])
        stem=sh.LineString(old[2][:2])
        def span(x,a,b):
            return sorted(x[:2])==sorted([a,b])
        need(via is not None and other==join and new[2]==[join,end,side]
             and span(old[0],target,corner) and span(old[1],start,corner) and span(old[2],end,base)
             and all(a[0]==z[0] or a[1]==z[1] for a,z,_ in old)
             and across.crosses(stem) and across.intersection(stem).equals(sh.Point(join))
             and 2*dist(end,target)<=via["land"]+board["line"] and end!=target
             and abs(end[0]-target[0])==abs(end[1]-target[1])
             and not any(side==k and (corner in (a,z)) for a,z,k in rest),
             "signal cross continuity")
        return
    if edit["kind"] == "tap":
        need(len(old) == 2 and len(new) == 3, "surface barrel branch")
        p, q, _ = old[1]
        m, target, _ = new[2]
        via = next((x for x in run["vias"] if x["at"] == target), None)
        need(via is not None and target in old[0][:2] and m != target
             and new[:2] == [[p, m, side], [m, q, side]]
             and ((p[0] == q[0] == m[0] and m[1] == target[1])
                  or (p[1] == q[1] == m[1] and m[0] == target[0]))
             and sh.LineString([p, q]).contains(sh.Point(m))
             and 2 * dist(m, target) <= via["land"], "surface barrel contact")
        return

    def metal(edges):
        return sh.union_all([sh.LineString([p, q]) for p, q, k in edges if k == side])

    # No copper can be added by a split. The one eliminated stroke must
    # close a sufficiently small triangle across a surviving axial corner.
    prior, retained = metal(old), metal(new)
    gone = prior.difference(retained)
    need(retained.difference(prior).is_empty and gone.geom_type == "LineString"
         and len(gone.coords) == 2, "surface removed diagonal")
    a, z = gone.coords
    leg = abs(a[0] - z[0])
    after = metal(rest + new)
    need(leg == abs(a[1] - z[1]) and 0 < leg * (2 - 2**.5) - board["line"] < 127
         and any(after.covers(sh.LineString([a, mid, z]))
                 for mid in ((a[0], z[1]), (z[0], a[1]))), "surface triangular loop")


def signal_layers(board):
    n=len(board["copper"])
    layers=[1,n]
    if board.get("rules",{}).get("ground_pour_pitch_um"):
        layers.extend(i for i in range(2,n) if str(i) not in board["planes"])
    return layers


def undo(run, edit, ports, board):
    side = edit["layer"]
    old, new, indices = edit["removed"], edit["added"], edit["remove"]
    need(
        type(side) is int and side in signal_layers(board)
        and stamp(run) == edit["after_sha256"]
        and (new or edit["kind"] == "loop")
        and run["lines"][len(run["lines"]) - len(new):] == new,
        "surface suffix",
    )
    need(
        len(indices) == len(old)
        and len(indices) == len(set(indices))
        and (edit["kind"] in ("tap","cross") or indices == sorted(indices))
        and all(type(i) is int and i >= 0 for i in indices),
        "surface edit indices",
    )
    before, after = edit["before"], edit["after"]
    span = board["gap"] + board["line"]
    need(
        type(before) is type(after) is int
        and before > after >= 0
        and type(edit["delta_um"]) is int
        and length(new) - length(old) == edit["delta_um"]
        and edit["delta_um"] <= 2 * span,
        "surface length or search accounting",
    )
    rest = run["lines"][:len(run["lines"]) - len(new)]
    if edit["kind"] in ("loop", "tap","cross"):
        junction(run, edit, board, rest)
    else:
        orig, joints = path(old, side, "cut")
        final, _ = path(new, side, "added")
        need(
            not joints.intersection(ports)
            and not any(face == side and joints.intersection((tuple(a), tuple(z))) for a, z, face in rest),
            "surface cut at anchor or branch",
        )
        need(
            (edit["kind"] == "elbow" and orig == final)
            or (
                edit["kind"] == "foot"
                and len(orig & final) == 1
                and any(
                    face == side and {tuple(a), tuple(z)} == orig ^ final and dist(a, z) <= 8 * span
                    for a, z, face in rest
                )
            ),
            "surface endpoint transfer",
        )
    current, leaves = groups(run["lines"], side, ports)
    for i, edge in sorted(zip(indices, old, strict=True)):
        need(i <= len(rest), "surface insertion")
        rest.insert(i, edge)
    run["lines"] = rest
    if edit["kind"]=="cross":
        # For graph comparison node the two intersecting strokes, both
        # of which were explicitly verified to contain this same point.
        normalized=rest.copy()
        join=new[0][1]
        for i in indices[1:]:
            a,z,k=normalized[i]
            normalized[i]=[a,join,k]
            normalized.append([join,z,k])
        prior, original = groups(normalized, side, ports)
    else:
        prior, original = groups(rest, side, ports)
    need(
        prior == current and leaves <= original and stamp(run) == edit["before_sha256"],
        "surface terminal cut, new stub or original digest",
    )


def audit(board, raw, *, board_limit=None, before_taps=None):
    """Bus solver before probes. The caller binds the input process and key."""
    diag, layers = raw["diagnostic"], len(board["copper"])
    report, work = diag["surface_repair"], diag["work"]
    from inner_pour import undo as before_fill
    rows = deepcopy(raw["routes"])
    final = stamp([raw["key"], rows])
    pour = before_fill(board, diag, rows)
    runs = {r["net"]: r for r in rows}
    if "balance" in diag:
        from sparse_balance import undo_balance
        need(pour is not None, "missing inner pour for balance")
        undo_balance(dict(board=board, balance=diag["balance"], seams=report), runs)
    n, spent, tried = len(rows), report["tried_by_net"], report["tried"]
    need(
        board == raw["board"]
        and raw["geometry_drc"] is raw["ok"] is True
        and not raw["open"]
        and raw["nets"] == raw["connected"] == n == len(runs)
        and not board["probes"]
        and all(r["probe"] is None for r in rows)
        and raw["revision"] == final
        and stamp(rows) == report["after_sha256"]
        and raw["length_um"] == sum(length(r["lines"]) for r in raw["routes"]),
        "surface output identity",
    )
    cap = board["budget"] or 20000
    limit = cap * n if board_limit is None else min(cap * n, board_limit)
    rejected, edits = report["rejected"], report["edits"]
    need(
        type(tried) is type(raw["expanded"]) is type(diag["remaining"]) is int
        and work.keys() <= runs.keys()
        and spent.keys() <= work.keys()
        and rejected.keys()
        <= {"geometry", "terminal_graph", "physical_islands", "unresolved", "surface", "verify"}
        and 0 <= tried <= 1024
        and sum(spent.values()) == tried == len(edits) + sum(rejected.values())
        and all(type(q) is int and 0 < q for q in rejected.values())
        and all(type(q) is int and 0 <= q <= cap for q in work.values())
        and all(type(q) is int and 0 < q <= work[k] for k, q in spent.items())
        and raw["expanded"] == sum(work.values())
        and diag["remaining"] >= 0
        and raw["expanded"] + diag["remaining"] == limit,
        "surface work",
    )
    blocked = set(board["locked"]) | {net for pair in board["coupled"] for net in pair["nets"]}
    blocked |= {net for x, y, _ in board["pairs"] for net in (x, y)}
    rules = board["rules"]
    for name, r in runs.items():
        if (
            rules.get("power") is not None
            or any(name in rules.get(k, {}) for k in ("width_um", "pair_width_um", "clearance"))
            or r.get("width_um")
            or any(
                v["drill"] != "through"
                or v["first"] != 1
                or v["last"] != layers
                or v["nfp"]
                or v["vip"]
                or v["filled"]
                or v["capped"]
                or v["backdrill"] is not None
                for v in r["vias"]
            )
        ):
            blocked.add(name)
    centers = pin_xy(board)
    binding = {part["id"] + "." + key: net for part in board["parts"] for key, net in part["bind"].items()}
    pins = defaultdict(set)
    need(
        len(centers) == len(raw["pins"]) and set(centers) == {p["id"] for p in raw["pins"]},
        "surface pin inventory",
    )
    stack=signal_layers(board)
    for p in raw["pins"]:
        name, site, land = p["net"], p["id"], p["land"]
        x, y, face = centers[site]
        need(p["at"] == [x, y] and p["l"] == face and name == binding.get(site, ""), "surface terminal")
        if land.get("extra_copper_um") or land.get("chamfer_um"):
            blocked.add(name)
        for side in stack:
            if face == side or land.get("pth_um"):
                pins[name, side].add((x, y))
            pins[name, side].update((x + dx, y + dy) for dx, dy, *_ in land.get("vip_um", []))
    need(
        not blocked.intersection(spent) and Counter(e["net"] for e in edits) <= Counter(spent),
        "surface protected or unmetered net",
    )
    for held in report["held"]:
        need(
            held["net"] in runs
            and held["net"] not in blocked
            and type(held["layer"]) is int and held["layer"] in stack
            and held["reason"]
            and held.get("remaining", 1) > 0,
            "surface unresolved net",
        )
    order = {r["net"]: i for i, r in enumerate(rows)}
    prior, counts = (n, 0), {}
    for e in reversed(edits):
        name, side = e["net"], e["layer"]
        need(type(side) is int and side in stack, "signal layer scope")
        key = (order[name], stack.index(side))
        need(key <= prior and counts.get(key, e["after"]) == e["after"], "surface sequence")
        prior, counts[key] = key, e["before"]
        ports = pins[name, side] | {tuple(v["at"]) for v in runs[name]["vias"]}
        undo(runs[name], e, ports, board)
    need(stamp(rows) == report["before_sha256"], "surface source digest")
    tap_cost = undo_taps(board, raw, runs, spent, blocked)
    if "surface_forks" in diag:
        fork_proof(board, raw, runs, blocked, tap_cost, spent)
    digest = stamp(rows)
    if "pre_tap_sha256" in diag:
        need(digest == diag["pre_tap_sha256"], "surface initial copper")
    if before_taps is not None:
        before_taps.extend(rows)
    return dict(
        before_taps_sha256=digest,
        accepted_tap_work=tap_cost,
        tried=tried,
        tried_by_net=spent,
        edits=len(edits),
        held=report["held"],
        before_sha256=report["before_sha256"],
        after_sha256=report["after_sha256"],
        delta_um=sum(e["delta_um"] for e in edits),
        protected=sorted(blocked),
        **({"inner_pour": pour} if pour else {}),
    )


def controls(board, raw, *, board_limit=None):
    def recheck(board, raw):
        return audit(board, raw, board_limit=board_limit)

    log = raw["diagnostic"]["surface_repair"]
    tests = {"work": dict(tried=log["tried"] + 1), "origin": dict(before_sha256="0" * 64)}
    if log["edits"]:
        first, *tail = log["edits"]
        for label, change in (
            ("layer", dict(layer=0)),
            ("length", dict(delta_um=first["delta_um"] + 1)),
            ("anchor", dict(kind="foot" if first["kind"] == "elbow" else "elbow")),
        ):
            tests[label] = dict(edits=[first | change, *tail])
    for i, entry in enumerate(log["edits"]):
        if entry["layer"] not in (1,len(board["copper"])):
            altered=deepcopy(log["edits"])
            altered[i]["layer"]=int(next(iter(board["planes"]),0))
            tests["signal_on_plane"]=dict(edits=altered)
            break
    for kind in ("loop", "tap","cross"):
        for i, entry in enumerate(log["edits"]):
            if entry["kind"] == kind:
                altered = deepcopy(log["edits"])
                altered[i]["kind"] = "tap" if kind == "loop" else "loop"
                tests[kind + "_mislabeled"] = dict(edits=altered)
                break
    results = {}
    if "inner_pour" in raw["diagnostic"]:
        for key, value in (("components", 0), ("anchors_um", []), ("start", -1), ("count", 0)):
            probe = deepcopy(raw)
            probe["diagnostic"]["inner_pour"]["layers"][-1][key] = value
            results["pour_" + key] = rejects(lambda: recheck(board, probe))
        probe = deepcopy(raw)
        del probe["diagnostic"]["inner_pour"]
        results["lost_pour"] = rejects(lambda: recheck(board, probe))
    for label, patch in tests.items():
        probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_repair=log | patch))
        results[label] = rejects(lambda: recheck(board, probe))
    if log["edits"]:
        locked = board | dict(locked=board["locked"] + [first["net"]])
        results["protected"] = rejects(lambda: recheck(locked, raw | dict(board=locked)))
    taps = raw["diagnostic"].get("surface_taps", [])
    if "pre_tap_sha256" in raw["diagnostic"]:
        diag = raw["diagnostic"]
        probe = raw | dict(diagnostic=diag | dict(pre_tap_sha256="0" * 64))
        results["tap_initial"] = rejects(lambda: recheck(board, probe))
        if taps:
            probe = raw | dict(diagnostic=diag | dict(surface_taps=[]))
            results["tap_absent"] = rejects(lambda: recheck(board, probe))
    if shared := raw["diagnostic"].get("shared_shunts"):
        for key in ("tap", "join", "corner", "layer", "end", "duplicate"):
            wrong = deepcopy(shared)
            if key == "duplicate":
                wrong.append(wrong[0])
            elif key == "end":
                wrong[0][key] = wrong[0]["start"]
            elif key == "layer":
                wrong[0][key] += 1
            else:
                wrong[0][key][0] += 1
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(shared_shunts=wrong))
            results["shared_"+key] = rejects(lambda: recheck(board, probe))
    if forks := raw["diagnostic"].get("surface_forks"):
        probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_forks=[]))
        results["fork_missing"] = rejects(lambda: recheck(board, probe))
        for key in ("tap", "join", "corner", "added_planar_um", "removed_height_min_um", "prior"):
            wrong = deepcopy(forks)
            if key == "prior":
                wrong[0][key]["lines"].append([[0, 1], [0, 2], 1])
            elif type(wrong[0][key]) is int:
                wrong[0][key] += 1
            else:
                wrong[0][key][1] += 1
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_forks=wrong))
            results["fork_" + key] = rejects(lambda: recheck(board, probe))
        first = forks[0]
        prior = first["prior"]
        q = next(p["at"] for p in raw["pins"] if p["id"] == first["end"])
        index = next(i for i, h in enumerate(prior["vias"]) if [q, h["at"], first["layer"]] in prior["lines"])
        for key in ("tool", "finished", "plate", "land", "anti", "last"):
            wrong = deepcopy(forks)
            wrong[0]["prior"]["vias"][index][key] += 2
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_forks=wrong))
            reason = rejects(lambda: recheck(board, probe))
            need(reason == "surface fork through stack", "missing fork dimension check")
            results["fork_via_" + key] = reason
        wrong = deepcopy(forks)
        chain = next(e for e in wrong[0]["prior"]["lines"]
                     if prior["vias"][index]["at"] in e[:2] and e[2] != first["layer"])
        chain[2] = len(board["copper"]) + 1
        probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_forks=wrong))
        reason = rejects(lambda: recheck(board, probe))
        need(reason == "surface fork prior span", "missing fork layer check")
        results["fork_prior_layer"] = reason
    if taps and taps[-1]["changes"][0]["action"] == "surface_supply":
        last = taps[-1]
        edit = last["changes"][0]
        for key, patch in (
            ("work", dict(tried=0)),
            ("before", dict(before="0" * 64)),
            ("after", dict(after="0" * 64)),
            ("target", dict(changes=[edit | dict(end=edit["start"])])),
            ("terminal", dict(changes=[edit | dict(start=edit["end"])])),
            ("reverse", dict(changes=[edit | dict(line=[*edit["line"][1::-1], edit["line"][2]])])),
            ("extra", dict(changes=[edit, edit])),
        ):
            wrong = [*taps[:-1], last | patch]
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_taps=wrong))
            results["supply_" + key] = rejects(lambda: recheck(board, probe))
        changed = board | dict(rules=board["rules"] | dict(near=[]))
        results["supply_range"] = rejects(lambda: recheck(changed, raw | dict(board=changed)))
        if len(taps) >= 2:
            wrong = [*taps[:-2], last, taps[-2]]
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_taps=wrong))
            results["supply_sequence"] = rejects(lambda: recheck(board, probe))
    if taps and taps[0]["changes"][0]["action"] != "surface_supply":
        changes = taps[0]["changes"]

        def altered(delta):
            return dict(changes=[changes[0] | delta, *changes[1:]])

        for label, patch in (
            ("tap", dict(after="0" * 64)),
            ("tap_source", dict(before="0" * 64)),
            ("tap_work", dict(tried=taps[0]["tried"] + 1)),
            ("tap_face", altered(dict(face=[]))),
            ("tap_index", altered(dict(index=-1))),
            ("tap_via", altered(dict(via=changes[0]["via"] | dict(plate=0)))),
        ):
            wrong = [taps[0] | patch, *taps[1:]]
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_taps=wrong))
            results[label] = rejects(lambda: recheck(board, probe))
        wrong = deepcopy(taps)
        branch = next((c for t in wrong for c in t["changes"] if c["action"] == "move_branch"), None)
        if branch:
            branch["to"][0] += 1
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_taps=wrong))
            results["tap_branch"] = rejects(lambda: recheck(board, probe))
    return results
