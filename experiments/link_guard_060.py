"""Reconstruct actual top-layer bypass paths and crystal length after a retained edit."""

from copy import deepcopy
from math import dist, isfinite, isqrt
from fit_fab_057 import marks, graph, shortest, digest
from readback_034 import reference

# Match carrier/fanout.rs::check_links. This is a physical route bound only.
CLOCK_LIMIT_UM = 16_000


def need(test, reason):
    if not test:
        raise ValueError("E_PHYSICAL_LINK " + reason)


def path_upper(a, b):
    value = sum((x - y) ** 2 for x, y in zip(a, b, strict=True))
    need(type(value) is int and value > 0, "segment")
    return isqrt(value - 1) + 1


def verify(query, reply):
    a = reply["access"]
    b = a["board"]
    need(
        a["base_key"] == a["key"]
        and digest(b) == digest(query["board"])
        and a["status"] == "geometry_pass"
        and a["ok"] is True
        and a["verification"] == {"ok": True, "open": [], "link": None}
        and all(a[k] == [] for k in ("before_missing", "added", "missing", "open"))
        and a["blocked"] == {}
        and all(type(a[k]) is int and a[k] == 0 for k in ("checks", "cold_rejections")),
        "unchanged access",
    )
    expected = sorted(b["probes"])
    reg = reference("library/hdi/parts23.json")[b["process"]]["registration"]
    need(
        a["nets"] == expected == sorted(row["net"] for row in a["contacts"])
        and a["fixture"] == query["fixture"]
        and a["search_reserve_um"] == query["fixture"]["position_um"] + reg
        and type(a["budget"]) is int
        and a["budget"] == 120_000,
        "access settings",
    )
    nets = {row["net"]: row for row in a["routes"]}
    need(
        len(nets) == len(a["routes"])
        and set(nets) == query["schematic"]["nets"].keys(),
        "net set",
    )
    pads, _, _, owner, _, _ = marks(a)
    rings = reply["links"]["bypass"]
    reported = {(x["from"], x["to"]): x for x in rings}
    requests = {(x, y): (r, z) for x, y, r, z in query["bypass"]}
    need(
        requests
        and len(requests) == len(query["bypass"])
        and len(reported) == len(rings)
        and reported.keys() == requests.keys(),
        "unique bypasses",
    )
    near = {tuple(row) for row in b["rules"]["near"]}
    graphs = {}
    results = []
    for (x, y), (r, z) in requests.items():
        net = owner[x]
        need(
            net
            and net == owner[y]
            and (x, y, r) in near
            and type(r) is type(z) is int
            and min(r, z) > 0,
            "bypass domain",
        )
        if net not in graphs:
            graphs[net] = graph(nets[net])
        p, q = pads[x][4], pads[y][4]
        cost, _ = shortest(graphs[net], p, q)
        center = dist(p, q)
        row = reported[x, y]
        need(
            type(row["center_um"]) in (float, int)
            and isfinite(row["center_um"])
            and 0 < center <= r
            and abs(center - row["center_um"]) < 1e-7
            and type(cost) is type(row["upper_um"]) is int
            and 0 < cost == row["upper_um"] <= z
            and row["limit_um"] == z
            and row["radius_um"] == r,
            "bypass path",
        )
        results.append(dict(capacitor=x, load=y, center_um=center, path_um=cost))
    # Resolve the two actual passive crystal contacts instead of trusting
    # which clock paths the reply decided to include.
    crystals = [
        p
        for p in b["parts"]
        if [site[1:3] for site in p["package"]["sites"]]
        == [["X1", "passive"], ["X2", "passive"]]
    ]
    need(len(crystals) == 1, "clock scope")
    names = set(crystals[0]["bind"].values())
    clock = reply["links"]["clock"]
    need(
        len(names) == len(clock) == 2 and {x["net"] for x in clock} == names,
        "clock set",
    )
    lengths = {}
    for x in clock:
        w = nets[x["net"]]
        need(
            w["lines"]
            and not w["vias"]
            and all(type(layer) is int and layer == 1 for _, _, layer in w["lines"]),
            "clock layer",
        )
        length = sum(path_upper(p, q) for p, q, _ in w["lines"])
        need(
            type(x["upper_um"]) is type(x["limit_um"]) is int
            and 0 < length == x["upper_um"] <= x["limit_um"] == CLOCK_LIMIT_UM,
            "clock route",
        )
        lengths[w["net"]] = length
    return dict(clock_um=lengths, top_bypass=results)


def controls(query, reply):
    checked = verify(query, reply)
    rejected = {}

    def bad(name, mutate, reason):
        copy = deepcopy(reply)
        mutate(copy["access"], copy["links"])
        try:
            verify(query, copy)
        except ValueError as e:
            need(
                str(e) == "E_PHYSICAL_LINK " + reason,
                "diagnostic " + name + " " + str(e),
            )
            rejected[name] = str(e)
        else:
            raise AssertionError("accepted " + name)

    bad("zero_length", lambda a, t: t["bypass"][0].update(upper_um=0), "bypass path")
    bad(
        "negative_span", lambda a, t: t["bypass"][0].update(center_um=-1), "bypass path"
    )
    bad("missing_path", lambda a, t: t["bypass"].pop(), "unique bypasses")
    bad("stale_clock", lambda a, t: t["clock"][0].update(upper_um=1), "clock route")
    bad("lost_clock", lambda a, t: t.update(clock=[]), "clock set")
    bad("no_base", lambda a, t: a.update(base_key="!"), "unchanged access")
    bad("altered_dft", lambda a, t: a.update(added=[1]), "unchanged access")
    bad("omitted_probe", lambda a, t: a["contacts"].pop(), "access settings")
    bad("altered_budget", lambda a, t: a.update(budget=1), "access settings")

    def shift(access, links):
        name = links["clock"][0]["net"]
        path = next(p for p in access["routes"] if p["net"] == name)
        path["lines"][0][-1] = 2

    bad("clock_layer", shift, "clock layer")

    def break_path(access, links):
        p = links["bypass"][0]["from"]
        name = marks(access)[3][p]
        trace = next(row for row in access["routes"] if row["net"] == name)
        trace["lines"] = [
            (x, y, 2 if layer == 1 else layer) for x, y, layer in trace["lines"]
        ]

    bad("lost_top_path", break_path, "bypass path")
    need(verify(query, reply) == checked, "control isolation")
    return rejected
