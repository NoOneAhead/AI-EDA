"""Replay the extra v0.54 controller search on one single delivered design."""

from copy import deepcopy
from math import dist, isclose, isfinite

from clock_detour_054 import audit as detour

from contract_051 import need
from clock_isolation_054 import audit as isolate
from regulator_budget_054 import canonical, unique


def flare_parent(extra, latest, board):
    """Insert an optional thermal width transaction before surface balancing."""
    if "flare" not in extra:
        return latest
    stage = extra["flare"]
    need(type(stage.get("accepted")) is bool, "unclassified flare")
    if not stage["accepted"]:
        need(
            bool(stage.get("rejected"))
            and "restore" not in stage
            and "before_balance" not in stage,
            "ambiguous rejected flare",
        )
        return latest
    stress = extra["stress"]
    old = extra["thermal"][-2]
    trace = stage["proposal"]
    need(
        "rejected" not in stage
        and old["ok"] is True
        and old["route_sha256"] == latest == trace["before_sha256"]
        and old["hotspot"] == trace["hotspot"]
        and old["thermal_margin_k"] == trace["thermal_margin_k"]
        and old["thermal_margin_k"] < 0.10 * stress["max_rise_c"]
        and trace["board"] == board
        and trace["changed"] is True
        and 0 < len(trace["actions"]) <= 4
        and bool(stage["restore"])
        and trace["after_sha256"] != latest,
        "stale flare decision",
    )
    bound = stage["bound"]
    need(
        len(bound["cuts"]) == 2
        and all(c["proved"] is True for c in bound["cuts"])
        and isfinite(bound["minimum_uv"])
        and bound["minimum_uv"] >= 0,
        "flare broke supply cut",
    )
    after = unique(stage["thermal"])
    point, layer, temp = after["hotspot"]
    need(
        after["board"] == board
        and after["route_sha256"] == trace["after_sha256"]
        and after["ok"] is True
        and isfinite(after["rail_margin_v"])
        and after["rail_margin_v"] >= 0
        and len(point) == 2
        and min(point) >= 0
        and layer >= 1
        and abs(after["balance_w"]) < 1e-7
        and after["rise_k"] >= 0
        and isclose(temp, stress["ambient_c"] + after["rise_k"], abs_tol=1e-7)
        and isclose(
            after["thermal_margin_k"],
            stress["max_rise_c"] - after["rise_k"],
            abs_tol=1e-7,
        )
        and after["thermal_margin_k"] > old["thermal_margin_k"] + 1e-6,
        "flare lacks same-route improvement",
    )
    return trace["after_sha256"]


def replay_flare(src, extra):
    """Recover the exact two prior copper revisions, then replay all splits."""
    stage = extra.get("flare")
    if not stage or not stage["accepted"]:
        return
    trace = stage["proposal"]

    def recover(runs, restore, expected):
        old = {v["net"]: v for v in restore}
        need(
            len(old) == len(restore) and set(old) <= {r["net"] for r in runs},
            "invalid restore set",
        )
        need(
            all(r != old[r["net"]] for r in runs if r["net"] in old),
            "unchanged restore record",
        )
        out = [old.get(r["net"], r) for r in runs]
        need(canonical(out) == expected, "stale flare copper")
        return out

    after = recover(src["routes"], stage["before_balance"], trace["after_sha256"])
    before = recover(after, stage["restore"], trace["before_sha256"])
    replay_profiles(src["board"], before, after, trace, extra["stress"])
    for old, new in zip(after, src["routes"], strict=True):
        if old == new:
            continue
        key = old["net"]
        bal = extra["balance"]
        need(key == new["net"] == bal["net"], "unexpected post-flare route")
        restored = deepcopy(old)
        for bridge in bal["bridges"]:
            for a, z in zip(bridge["points"], bridge["points"][1:]):
                restored.setdefault("width_um", {})[str(len(restored["lines"]))] = bal[
                    "width_um"
                ]
                restored["lines"].append([a, z, bal["layer"]])
        need(restored == new, "unreplayed balancing edit")


def replay_profiles(b, before, after, trace, stress):
    """Replay variable widths on the exact pre-probe copper and force pads."""
    need(canonical(before) == trace["before_sha256"], "stale flare source")
    current = deepcopy(before)
    by_net = {r["net"]: r for r in current}
    changed = set()
    rules = b["rules"]
    terminals = {}
    for p in b["parts"]:
        q = p["rot"] // 90
        for num, _, _, (x, y), _ in p["package"]["sites"]:
            x, y = ((x, y), (-y, x), (-x, -y), (y, -x))[q]
            if not p["bottom"]:
                terminals[p["id"] + "." + num] = (
                    [p["at"][0] + x, p["at"][1] + y],
                    p["bind"].get(num),
                )
    for item in trace["actions"]:
        key = item["net"]
        i = item["index"]
        old = item["old"]
        pin = item["pin"]
        run = by_net[key]
        need(
            type(i) is int and 0 <= i < len(run["lines"]) and (key, i) not in changed,
            "repeated flare index",
        )
        changed.add((key, i))
        start, end, layer = run["lines"][i]
        a, z, w = old["a"], old["z"], old["width"]
        need(
            layer == 1
            and (a, z) in ((start, end), (end, start))
            and key in b["planes"].values()
            and key not in b["locked"]
            and terminals.get(pin) == (a, key)
            and 0 < item["dissipated_w"] == stress["watts"][pin]
            and w == run.get("width_um", {}).get(str(i), rules["width_um"][key])
            and 0 < len(item["parts"]) <= 64,
            "changed flare terminal or width",
        )
        axis = 0 if a[1] == z[1] else 1
        need(a[1 - axis] == z[1 - axis] and a != z, "non axial flare")
        direction = 1 if z[axis] > a[axis] else -1
        last = a
        saved = 0.0
        for n, part in enumerate(item["parts"]):
            p, q, v = part["a"], part["z"], part["width"]
            need(
                p == last
                and q[1 - axis] == a[1 - axis]
                and (q[axis] - p[axis]) * direction > 0
                and all(type(t) is int for t in q)
                and type(v) is int
                and w <= v <= rules["power"]["spread_max_um"]
                and (v == w or v % 10 == 0),
                "off-axis flare or thinning",
            )
            saved += dist(p, q) * (1 / w - 1 / v)
            j = i if n == 0 else len(run["lines"])
            if n == 0:
                run["lines"][i] = [p, q, 1]
            else:
                run["lines"].append([p, q, 1])
            run.setdefault("width_um", {})[str(j)] = v
            last = q
        need(
            last == z
            and saved > 0
            and isclose(saved, item["saved_squares"], abs_tol=1e-9)
            and isclose(
                saved * item["dissipated_w"], item["projected_w_squares"], abs_tol=1e-9
            ),
            "invalid width evidence",
        )
    need(
        current == after and canonical(current) == trace["after_sha256"],
        "misapplied thermal width transaction",
    )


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
            base[-2]["ok"] is True,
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
    if len(stages) < 2:
        need(base[-2]["route_sha256"] == latest, "unbound pre-balance heat")
    latest = flare_parent(extra, latest, board)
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
        "reuse_after_heat": ("thermal", 0, "route_sha256"),
        "reuse_after_balance": ("thermal", -1, "route_sha256"),
        "borrow_board": ("final", "board"),
        "different_matrix": ("final", "route_sha256"),
        "changed_budget": ("tree", "expanded"),
    }
    extra = trial["reinforcement"]
    accepted = next(
        (
            i
            for i, stage in enumerate(extra["stages"])
            if stage.get("bound", {}).get("cuts")
        ),
        None,
    )
    changes["bypass_after_repair"] = (
        ("tree", "log", extra["tree"]["selected"], "split", "cuts", 0, "proved")
        if accepted is None
        else ("stages", accepted, "bound", "cuts", 0, "proved")
    )
    if extra.get("flare", {}).get("accepted"):
        changes.update(
            flare_cut=("flare", "bound", "cuts", 0, "proved"),
            flare_source=("flare", "proposal", "before_sha256"),
            flare_claim=("flare", "thermal", 0, "route_sha256"),
            flare_status=("flare", "accepted"),
        )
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
    replay_flare(src, extra)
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
    for r in extra["thermal"] + extra.get("flare", {}).get("thermal", []):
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
