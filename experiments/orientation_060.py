"""Recreate each orientation from retained routes and a small copper delta."""

from math import ceil, isqrt
from itertools import combinations
from collections import defaultdict
from shapely.ops import nearest_points
from shapely.geometry import Point
from mcu_fab_052 import primitive
from fit_fab_057 import digest, marks, lines
from prune_plane_060 import need


def distance(a, b):
    # Nearest integer micrometre for each segment before the board total.
    n = sum((x - y) ** 2 for x, y in zip(a, b, strict=True))
    i = isqrt(n)
    return i + int(n > i * (i + 1))


def apertures(board, routes):
    """Independent nearest-geometry screen only. CAM union is checked separately."""
    job = dict(board=board, routes=routes)
    pads, _, _, owners, _, _ = marks(job)
    groups = defaultdict(list)
    for ref, art in pads.items():
        if owners[ref] is not None:
            groups[owners[ref], 1].append(primitive(art))
    for run in routes:
        for via in run["vias"]:
            for layer in (1, 4):
                if via["first"] <= layer <= via["last"] and layer not in via["nfp"]:
                    groups[run["net"], layer].append(
                        (Point(via["at"]), via["land"] / 2)
                    )
    for art, k, net in lines(job):
        if k in (1, 4):
            groups[net, k].append(primitive(art))
    openings = []
    for (name, layer), items in groups.items():
        for (a, r), (b, s) in combinations(items, 2):
            d = a.distance(b)
            if not 1.0e-8 < d - r - s < board["gap"] - 1.0e-8:
                continue
            start, end = nearest_points(a, b)
            steps = min(33, max(2, ceil(d - r - s)))
            for k in range(1, steps):
                ratio = (r + (d - r - s) * k / steps) / d
                pt = Point(
                    start.x + (end.x - start.x) * ratio,
                    start.y + (end.y - start.y) * ratio,
                )
                if all(pt.distance(obj) > rad + 1.0e-8 for obj, rad in items):
                    openings.append((name, layer))
                    break
    return openings


def check_counts(board, dirty, counts, expanded):
    need(
        type(expanded) is int
        and 0 <= expanded <= 350000
        and type(counts) is dict
        and set(counts) <= set(dirty)
        and all(type(n) is int and 0 <= n <= board["budget"] for n in counts.values())
        and sum(counts.values()) == expanded,
        "expansion budget",
    )


def check(board, kept, dirty, r):
    need(
        r["attempts_sha256"] == digest({k: r[k] for k in ("attempts", "witnesses")}),
        "unbound orientation search",
    )
    witnesses = iter(r["witnesses"])
    for item in r["attempts"]:
        if not item["connected"]:
            if "failure" in item:
                failure = item["failure"]
                check_counts(board, dirty, failure["counts"], item["expanded"])
                need(
                    failure["ok"] is False
                    and failure["expanded"] == item["expanded"]
                    and (failure["missed"] or failure["open"]),
                    "unexplained failure",
                )
            else:
                need(bool(item["error"]) and "expanded" not in item, "missing error")
            continue
        witness = next(witnesses, None)
        need(
            witness is not None and witness["reverse"] == item["reverse"],
            "wrong witness",
        )
        check_counts(board, dirty, witness["counts"], item["expanded"])
        need([v["net"] for v in witness["routes"]] == dirty, "wrong route delta")
        routes = sorted(kept + witness["routes"], key=lambda v: v["net"])
        need(
            len({v["net"] for v in routes}) == len(routes)
            and digest(routes) == item["digest"],
            "orientation copper",
        )
        length = sum(distance(a, z) for v in routes for a, z, _ in v["lines"])
        need(
            item["length_um"] == length
            and item["vias"] == sum(len(v["vias"]) for v in routes),
            "candidate geometry statistics",
        )
        need(
            item["openings"] == len(apertures(board, routes)),
            "unverified aperture count",
        )
        if item == r["selected"]:
            need(
                r["best"]["search"]["counts"] == witness["counts"]
                and r["best"]["access"]["routes"] == routes,
                "selected route evidence",
            )
    need(next(witnesses, None) is None, "unused witness")


def controls(item, src):
    from copy import deepcopy
    from prune_plane_060 import prepare

    trial = item["routing"]
    need(trial["connected"], "missing positive route")
    board = item["board"]
    query = dict(item, **{k: src[k] for k in ("bypass", "supply_audit", "fixture")})
    kept, ledger = prepare(src, query)
    dirty = sorted(ledger["pending"])

    def verify(r):
        check(board, kept, dirty, r)

    verify(trial)
    rejected = []

    def change(label, edit):
        r = deepcopy(trial)
        edit(r)
        # Reseal the local digest. Arithmetic must still reject tampering.
        r["attempts_sha256"] = digest({k: r[k] for k in ("attempts", "witnesses")})
        try:
            verify(r)
        except ValueError:
            rejected.append(label)
        else:
            raise ValueError("accepted changed " + label)

    for i, a in enumerate(trial["attempts"]):
        if not a["connected"]:
            continue
        for k in ("expanded", "length_um", "openings", "vias"):
            change(f"{i}/{k}", lambda r: r["attempts"][i].update({k: a[k] + 1}))
    change("not_covered", lambda r: r["witnesses"].pop())
    change("rerouted_record", lambda r: r["witnesses"][0]["routes"].pop())
    for value in (True, -1, board["budget"] + 1):

        def forge(r):
            w = r["witnesses"][0]
            key = next(iter(w["counts"]))
            w["counts"][key] = value
            next(v for v in r["attempts"] if v["connected"])["expanded"] = sum(
                w["counts"].values()
            )

        change(f"invalid_expansion/{value}", forge)
    verify(trial)
    return rejected
