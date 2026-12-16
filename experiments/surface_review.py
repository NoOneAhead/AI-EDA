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


def undo_taps(board, raw, runs, spent, blocked):
    """Undo successful tap groups. Unsuccessful attempts have no action log."""
    taps = raw["diagnostic"].get("surface_taps", [])
    work = raw["diagnostic"]["work"]
    names = [t["net"] for t in taps]
    need(names == [k for k in runs if k in names], "surface tap order")
    live = {stamp(v | dict(at=None)) for r in runs.values() for v in r["vias"] if v["drill"] == "through"}
    costs = {}
    for tap in taps:
        k = tap["net"]
        r = runs[k]
        pins = [p for p in raw["pins"] if p["net"] == k]
        need(
            k not in blocked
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


def undo(run, edit, ports, board):
    side = edit["layer"]
    old, new, indices = edit["removed"], edit["added"], edit["remove"]
    need(
        side in (1, len(board["copper"]))
        and stamp(run) == edit["after_sha256"]
        and new
        and run["lines"][-len(new) :] == new,
        "surface suffix",
    )
    need(
        len(indices) == len(old)
        and indices == sorted(set(indices))
        and all(type(i) is int and i >= 0 for i in indices),
        "surface edit indices",
    )
    orig, joints = path(old, side, "cut")
    final, _ = path(new, side, "added")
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
    rest = run["lines"][: -len(new)]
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
    for i, edge in zip(indices, old, strict=True):
        need(i <= len(rest), "surface insertion")
        rest.insert(i, edge)
    run["lines"] = rest
    prior, original = groups(rest, side, ports)
    need(
        prior == current and leaves <= original and stamp(run) == edit["before_sha256"],
        "surface terminal cut, new stub or original digest",
    )


def audit(board, raw):
    """Bus solver with default board cap, before probes. The caller binds the input process and key."""
    diag, layers = raw["diagnostic"], len(board["copper"])
    report, work = diag["surface_repair"], diag["work"]
    rows = deepcopy(raw["routes"])
    runs = {r["net"]: r for r in rows}
    n, spent, tried = len(rows), report["tried_by_net"], report["tried"]
    need(
        board == raw["board"]
        and raw["geometry_drc"] is raw["ok"] is True
        and not raw["open"]
        and raw["nets"] == raw["connected"] == n == len(runs)
        and not board["probes"]
        and all(r["probe"] is None for r in rows)
        and raw["revision"] == stamp([raw["key"], rows])
        and stamp(rows) == report["after_sha256"]
        and raw["length_um"] == sum(length(r["lines"]) for r in rows),
        "surface output identity",
    )
    cap = board["budget"] or 20000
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
        and raw["expanded"] + diag["remaining"] == cap * n,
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
    for p in raw["pins"]:
        name, site, land = p["net"], p["id"], p["land"]
        x, y, face = centers[site]
        need(p["at"] == [x, y] and p["l"] == face and name == binding.get(site, ""), "surface terminal")
        if land.get("extra_copper_um") or land.get("chamfer_um"):
            blocked.add(name)
        for side in (1, layers):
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
            and held["layer"] in (1, layers)
            and held["reason"]
            and held.get("remaining", 1) > 0,
            "surface unresolved net",
        )
    order = {r["net"]: i for i, r in enumerate(rows)}
    prior, counts = (n, 0), {}
    for e in reversed(edits):
        name, side = e["net"], e["layer"]
        key = (order[name], side)
        need(key <= prior and counts.get(key, e["after"]) == e["after"], "surface sequence")
        prior, counts[key] = key, e["before"]
        ports = pins[name, side] | {tuple(v["at"]) for v in runs[name]["vias"]}
        undo(runs[name], e, ports, board)
    need(stamp(rows) == report["before_sha256"], "surface source digest")
    tap_cost = undo_taps(board, raw, runs, spent, blocked)
    return dict(
        before_taps_sha256=stamp(rows),
        accepted_tap_work=tap_cost,
        tried=tried,
        tried_by_net=spent,
        edits=len(edits),
        held=report["held"],
        before_sha256=report["before_sha256"],
        after_sha256=report["after_sha256"],
        delta_um=sum(e["delta_um"] for e in edits),
        protected=sorted(blocked),
    )


def controls(board, raw):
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
    results = {}
    for label, patch in tests.items():
        probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_repair=log | patch))
        results[label] = rejects(lambda: audit(board, probe))
    if log["edits"]:
        locked = board | dict(locked=board["locked"] + [first["net"]])
        results["protected"] = rejects(lambda: audit(locked, raw | dict(board=locked)))
    if taps := raw["diagnostic"].get("surface_taps"):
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
            results[label] = rejects(lambda: audit(board, probe))
        wrong = deepcopy(taps)
        branch = next((c for t in wrong for c in t["changes"] if c["action"] == "move_branch"), None)
        if branch:
            branch["to"][0] += 1
            probe = raw | dict(diagnostic=raw["diagnostic"] | dict(surface_taps=wrong))
            results["tap_branch"] = rejects(lambda: audit(board, probe))
    return results
