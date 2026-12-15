"""Replay the extra v0.54 controller search on one single delivered design."""

from copy import deepcopy
from math import dist, isclose, isfinite

from clock_detour_054 import audit as detour

from contract_051 import need
from clock_isolation_054 import audit as isolate
from regulator_budget_054 import canonical, unique


def chain(trial, routes, board):
    extra = trial["reinforcement"]
    prior = trial["ordered_ports"]
    first = (
        prior["attempts"][prior["selected"]]["route_sha256"]
        if prior.get("thermal_ok")
        else prior["before_sha256"]
    )
    tree = extra["tree"]
    chosen = tree["log"][tree["selected"]]
    move = extra["isolation"]
    need(
        first == extra["before_sha256"]
        and extra["accepted"] is True
        and chosen["route_sha256"] == move["routes_before_sha256"]
        and move["parent"] == extra["before_key"]
        and move["key"] == board == trial["key"]
        and tree["expanded"] == sum(item["expanded"] for item in tree["log"])
        and len(chosen["split"]["cuts"]) == 2
        and all(item["proved"] is True for item in chosen["split"]["cuts"]),
        "stale selected supply or clock branch",
    )
    surface = extra["pockets"]
    need(
        move["routes_sha256"] == surface["before_sha256"]
        and surface["changed"] is bool(surface["actions"])
        and surface["changed"] is (surface["route_sha256"] != surface["before_sha256"]),
        "pocket geometry drift",
    )
    need(surface["resolved"] is True and surface["reason"] is None, "surface pocket")
    latest = surface["route_sha256"]
    base = extra["thermal"]
    stages = extra["stages"]
    stress = extra["stress"]
    need(
        len(stages) <= 2 and len(base) == len(stages) + 1 + int(len(stages) < 2),
        "missing or extra thermal rerun",
    )
    for row in base:
        point, level, temp = row["hotspot"]
        need(
            row["board"] == board
            and len(point) == 2
            and min(point) >= 0
            and level >= 1
            and isfinite(row["rail_margin_v"])
            and row["rise_k"] >= 0
            and abs(row["balance_w"]) < 1e-7
            and isclose(temp, stress["ambient_c"] + row["rise_k"], abs_tol=1e-7)
            and isclose(
                row["thermal_margin_k"],
                stress["max_rise_c"] - row["rise_k"],
                abs_tol=1e-7,
            )
            and row["ok"] is (min(row["thermal_margin_k"], row["rail_margin_v"]) >= 0),
            "invalid repair heat record",
        )
    if len(stages) < 2:
        need(
            base[-2]["ok"] is True
            and base[-2]["route_sha256"] == extra["balance"]["before_sha256"],
            "missing pre-balance thermal decision",
        )
    for i, item in enumerate(stages):
        trace = item["proposal"]
        need(
            trace["board"] == base[i]["board"] == board
            and trace["before_sha256"] == latest == base[i]["route_sha256"]
            and trace["transfer"] is bool(i)
            and base[i]["ok"] is False
            and base[i]["thermal_margin_k"] < 0,
            "thermal repair used older hotspot",
        )
        if trace["changed"] and "rejected" not in item:
            need(
                len(item["bound"]["cuts"]) == 2
                and all(row["proved"] is True for row in item["bound"]["cuts"]),
                "thermal bypass",
            )
            latest = trace["after_sha256"]
    balance = extra["balance"]
    need(
        balance["board"] == board
        and balance["before_sha256"] == latest
        and balance["after_sha256"]
        == routes
        == trial["route_sha256"]
        == extra["final"]["route_sha256"]
        == base[-1]["route_sha256"]
        and board == base[-1]["board"] == extra["final"]["board"],
        "different final geometry",
    )
    return extra


def mutations(trial, routes, board):
    # Keep the same board and its entire contract for all falsification tests.
    rejected = {}
    changes = {
        "prior_route": ("before_sha256",),
        "discarded_candidate": ("accepted",),
        "surface_parent": ("pockets", "before_sha256"),
        "missing_resolution": ("pockets", "resolved"),
        "bypass_after_repair": ("stages", 0, "bound", "cuts", 0, "proved"),
        "reuse_after_heat": ("thermal", 0, "route_sha256"),
        "reuse_after_balance": ("thermal", -1, "route_sha256"),
        "borrow_board": ("final", "board"),
        "different_matrix": ("final", "route_sha256"),
        "changed_budget": ("tree", "expanded"),
    }
    for name, path in changes.items():
        altered = deepcopy(trial)
        obj = altered["reinforcement"]
        for k in path[:-1]:
            obj = obj[k]
        old = obj[path[-1]]
        obj[path[-1]] = (
            not old
            if isinstance(old, bool)
            else (-1 if isinstance(old, int) else "0" * 64)
        )
        try:
            chain(altered, routes, board)
        except ValueError as e:
            rejected[name] = str(e)
        else:
            raise AssertionError("undetected change: " + name)
    return rejected


def surface_evidence(src, extra):
    copper = {row["net"]: row for row in src["routes"]}
    for item in extra["pockets"]["actions"]:
        need(
            isinstance(item, dict)
            and {"path", "net", "layer", "edge", "width_um", "added_length_um"}
            <= item.keys(),
            "missing surface geometry",
        )
        path = item["path"]
        need(item["net"] in copper and len(path) >= 2, "surface net or path")
        run = copper[item["net"]]
        for a, b in zip(path, path[1:]):
            need(
                any(
                    k == item["layer"]
                    and ((x == a and y == b) or (x == b and y == a))
                    and run.get("width_um", {}).get(
                        str(i),
                        src["board"]["rules"]["width_um"].get(
                            item["net"], src["board"]["line"]
                        ),
                    )
                    == item["width_um"]
                    for i, (x, y, k) in enumerate(run["lines"])
                ),
                "surface path absent from delivered copper",
            )
        delta = sum(dist(a, b) for a, b in zip(path, path[1:])) - dist(
            path[0], path[-1]
        )
        need(abs(item["added_length_um"] - delta) <= 1, "surface length")
    board = src["board"]
    for r in extra["thermal"]:
        point, layer, _ = r["hotspot"]
        need(
            layer <= len(board["copper"])
            and all(x < limit for x, limit in zip(point, board["size"], strict=True)),
            "thermal coordinates",
        )


def verify(pkg, src, trial, routes, exposure):
    extra = chain(trial, routes, src["key"])
    need(
        canonical(src["routes"]) == routes
        and extra["tree"]["expanded"] <= src["board"]["budget"],
        "route hash or expansion budget",
    )
    surface_evidence(src, extra)
    clock = isolate(pkg, True)
    stress = extra["stress"]
    (row,) = [r for r in src["physical"]["cases"] if r["id"] == trial["stress"]]
    expected = dict(
        row["conditions"],
        pitch_um=200,
        plane_refinement=1,
        heat_model="slices",
        h_w_m2k=min(7, row["conditions"]["h_w_m2k"]),
    )
    v = unique(
        v
        for v in exposure["rows"]
        if v["pitch_um"] == expected["pitch_um"]
        and v["h_w_m2k"] == expected["h_w_m2k"]
        and v["refine"] == expected["plane_refinement"]
    )
    final = extra["thermal"][-1]
    need(
        stress == expected
        and v["case"] == row["id"]
        and final["ok"] is True
        and v["hotspot"][:2] == final["hotspot"][:2]
        and isclose(v["hotspot"][2], final["hotspot"][2], abs_tol=1e-6)
        and v["margin_k"] >= 0
        and abs(final["balance_w"]) < 1e-7
        and isclose(v["rise_k"], final["rise_k"], abs_tol=1e-6)
        and isclose(v["margin_k"], final["thermal_margin_k"], abs_tol=1e-6),
        "weak exposure rerun mismatch",
    )
    return dict(
        routes=routes,
        clock=clock,
        rejections=mutations(trial, routes, src["key"]),
        reroute=detour(src, trial, True),
        source=extra["before_sha256"],
        pivots=extra["pockets"]["actions"],
        heat=final,
        attempts=extra["tree"]["expanded"],
    )
