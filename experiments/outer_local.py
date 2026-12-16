"""Undo local same-face edits before append-only repairs. No grade or solver."""

from collections import Counter
from copy import deepcopy
from itertools import combinations

import shapely as sh
import readback_034 as rb
from carrier_physical_061 import flash
from carrier_window_061 import slit_witness
from peer_origin_061 import digest, need
from surface_review import undo


def lands(b, name, layer):
    ports = []
    for p in b["parts"]:
        side = len(b["copper"]) if p["bottom"] else 1
        if side != layer:
            continue
        pkg = p["package"]
        pose = (*p["at"], side, p["rot"])
        for tag, _, _, (x, y), key in pkg["sites"]:
            if p["bind"].get(tag) != name:
                continue
            land = pkg["lands"][key]
            need(
                land["rect"]
                and not land["smd"]
                and not any(
                    land.get(k)
                    for k in ("vip_um", "pth_um", "extra_copper_um", "chamfer_um")
                ),
                "unexpected local land",
            )
            ports.append(flash(*rb.pose(pose, x, y, *land["size"])))
    return ports


def survey(run, side, ports, b):
    width = b["line"]
    marks = ports + [
        (True, "round", width, width, tuple(a), tuple(z))
        for a, z, i in run["lines"]
        if side == i
    ]
    need(len(marks) <= 384, "local face capacity")
    body = sh.union_all([rb.geometry(c) for c in marks])
    islands = set()
    for part in sh.get_parts(body):
        group = frozenset(c[4] for c in ports if part.covers(sh.Point(c[4])))
        need(group, "detached local trace")
        islands.add(group)
    slots = set()
    for c, d in combinations(marks, 2):
        (x, r), (y, s) = rb.core(c), rb.core(d)
        if 1e-6 < x.distance(y) - r - s < b["gap"] - 1e-6 and slit_witness(c, d, body):
            slots.add(frozenset((c, d)))
    # In the same units and at the same radius as carrier_window_061.measure.
    pockets = set()
    for island in sh.get_parts(body):
        for ring in island.interiors:
            void = sh.Polygon(ring).difference(body)
            if not void.is_empty and void.buffer(-63.5).is_empty:
                pockets.add(sh.normalize(void).wkb)
    return islands, slots, pockets


def minor(board, run, edit):
    side, name = edit["layer"], edit["net"]
    pins = lands(board, name, side)
    vias = [flash(tuple(v["at"]), v["land"]) for v in run["vias"]]
    ports = pins + vias
    new = edit["added"]
    need(len(new) == 2, "local step count")
    end = survey(run, side, ports, board)
    undo(run, edit, {c[4] for c in ports}, board)
    (a, m, _), (_, z, _) = new
    steps = [[abs(i - j) for i, j in zip(u, v)] for u, v, _ in new]
    need(
        sum(0 in pair for pair in steps) == 1
        and all(x + y == abs(i - j) for x, y, i, j in zip(*steps, a, z)),
        "local monotone turn",
    )
    old = edit["removed"]
    if edit["kind"] == "foot":
        moved = {tuple(a), tuple(z)} - {tuple(pt) for u, v, _ in old for pt in (u, v)}
        need(
            edit["delta_um"] < 0 and len(moved) == 1 and moved <= {c[4] for c in vias},
            "local via endpoint",
        )
    else:
        elbow = [x + y - w for x, y, w in zip(a, z, m)]
        need(
            len(old) == 2
            and edit["delta_um"] == 0
            and all(elbow in line[:2] for line in old),
            "local exchanged elbow",
        )
    start = survey(run, side, ports, board)
    need(
        start[0] == end[0]
        and end[1] <= start[1]
        and end[2] <= start[2]
        and start != end,
        "local geometry did not improve",
    )
    return dict(
        net=name,
        layer=side,
        kind=edit["kind"],
        delta_um=edit["delta_um"],
        slits=[len(start[1]), len(end[1])],
        pockets=[len(start[2]), len(end[2])],
    )


def audit(board, report, before, after, protected):
    rows = deepcopy(after)
    runs = {r["net"]: r for r in rows}
    edits, tried, spent, rejected = (
        report[k] for k in ("edits", "tried", "tried_by_net", "rejected")
    )
    need(
        not board["probes"]
        and len(rows) == len(runs)
        and len(board["copper"]) == 4
        and all(not r["probe"] for r in rows)
        and report["protected"] == sorted(protected)
        and digest(rows) == report["after_sha256"],
        "local output or locks",
    )
    need(
        type(tried) is int
        and 0 <= tried <= 1024
        and tried == sum(spent.values()) == len(edits) + sum(rejected.values())
        and all(type(n) is int and n > 0 for n in [*spent.values(), *rejected.values()])
        and spent.keys() <= runs.keys() - set(protected)
        and rejected.keys()
        <= {
            "geometry",
            "terminal_graph",
            "physical_islands",
            "unresolved",
            "surface",
            "verify",
        }
        and Counter(e["net"] for e in edits) <= Counter(spent)
        and all(
            h["net"] in runs.keys() - set(protected)
            and h["layer"] in (1, 4)
            and h["reason"]
            and h.get("remaining", 1) > 0
            for h in report["held"]
        ),
        "local work",
    )
    priors, counts, proof = (len(rows), 0), {}, []
    for action in reversed(edits):
        name = action["net"]
        key = list(runs).index(name), action["layer"]
        need(
            key <= priors and counts.get(key, action["after"]) == action["after"],
            "local sequence",
        )
        priors, counts[key] = key, action["before"]
        proof.append(minor(board, runs[name], action))
    need(
        digest(rows) == report["before_sha256"] == digest(before)
        and bool(edits) == (before != after),
        "local input or unlogged changes",
    )
    return dict(
        before_sha256=digest(rows),
        after_sha256=digest(after),
        edits=proof[::-1],
        held=report["held"],
        tried=tried,
    )
