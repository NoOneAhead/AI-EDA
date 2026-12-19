"""Read-only witness for same-board bus retuning. Explicit centreline joints, mechanical through vias."""

from collections import defaultdict
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import json
import math

from ddr_access_043 import inspect


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(x):
    return sha256(
        json.dumps(
            x,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def close(a, b):
    return abs(a - b) < 1e-7


def rounded(x):
    return int(x + 0.5)


def unique(items, key):
    out = {key(row): row for row in items}
    need(len(out) == len(items), "duplicate key")
    return out


def explicit_joints(run):
    # On these simple paths no hidden joins to a segment interior are permitted.
    def side(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    def inside(a, b, p):
        return (
            not side(a, b, p)
            and p != a
            and p != b
            and all(
                min(x, y) <= z <= max(x, y) for x, y, z in zip(a, b, p, strict=True)
            )
        )

    for (a, b, layer), (c, d, m) in combinations(run["lines"], 2):
        if layer == m:
            need(
                not (
                    side(a, b, c) * side(a, b, d) < 0
                    and side(c, d, a) * side(c, d, b) < 0
                )
                and not any(
                    inside(x, y, p)
                    for x, y, p in ((a, b, c), (a, b, d), (c, d, a), (c, d, b))
                ),
                "implicit join",
            )
    need(
        not any(inside(a, b, v["at"]) for a, b, _ in run["lines"] for v in run["vias"]),
        "implicit via join",
    )


def measure(run, terminals, heights, barrels):
    """Join explicit XY endpoints, then compress only contacted portions of the vertical walls."""
    explicit_joints(run)
    k = run["net"]
    need(len(terminals) == 2 and not run.get("probe"), "two terminals")
    a, b = [(*p["at"], p["l"]) for p in terminals]
    graph = defaultdict(set)

    def link(x, y):
        need(x != y and y not in graph[x], "non-simple edge")
        graph[x].add(y)
        graph[y].add(x)

    layers = defaultdict(float)
    for x, y, layer in run["lines"]:
        link((*x, layer), (*y, layer))
        layers[layer] += math.dist(x, y)
    active = set(graph) | {a, b}
    itinerary = []
    for v in run["vias"]:
        p = tuple(v["at"])
        first, last = v["first"], v["last"]
        used = [layer for layer in range(first, last + 1) if (*p, layer) in active]
        need(len(used) in (1, 2), "invalid wall contacts")
        u, z = used[0], used[-1]
        if u != z:
            link((*p, u), (*p, z))
        left, right = heights[u] - heights[first], heights[last] - heights[z]
        row = barrels[k, p]
        # The Rust scalar report is legacy integer um. Reject fractional spans here.
        need(
            left.is_integer() and right.is_integer(),
            "fractional stub reporting unsupported",
        )
        need(
            row["span"] == [first, last]
            and row["used"] == [u, z]
            and row["stub_um"] == left + right,
            "wall span or stub",
        )
        itinerary.append(
            dict(
                at=p, used=[u, z], path_um=heights[z] - heights[u], stub_um=left + right
            )
        )
    seen = set()
    now = a
    while now != b:
        seen.add(now)
        choices = graph[now] - seen
        need(len(choices) == 1, "not a simple path")
        now = next(iter(choices))
    need(
        a != b
        and len(seen) + 1 == len(graph)
        and sum(map(len, graph.values())) == 2 * len(seen),
        "unvisited edge",
    )
    wall = sum(v["path_um"] for v in itinerary)
    return dict(
        total_um=sum(layers.values()) + wall,
        layer_um=dict(sorted(layers.items())),
        wall_um=wall,
        unused_barrel_um=sum(v["stub_um"] for v in itinerary),
        via=itinerary,
    )


def measure_all(sol, timed):
    b = sol["board"]
    cu = b["copper"]
    heights = [None, 0.0]
    for g, x, y in zip(b["dielectric"], cu[:-1], cu[1:], strict=True):
        heights.append(heights[-1] + g + (x + y) / 2)
    barrels = unique(sol["physics"]["barrels"], lambda v: (v["net"], tuple(v["at"])))
    terminal = defaultdict(list)
    for pin in sol["pins"]:
        if pin["net"]:
            terminal[pin["net"]].append(pin)
    need(set(terminal) == set(sol["diagnostic"]["work"]), "terminal inventory")
    topology = unique(sol["diagnostic"]["topology"], lambda m: m["net"])
    routes = unique(sol["routes"], lambda r: r["net"])
    need(
        routes.keys() == topology.keys() and set(routes) <= set(terminal),
        "route inventory",
    )
    physical = {}
    legs = {}
    xy = [0] * len(cu)
    vias = set()
    for k, r in routes.items():
        for v in r["vias"]:
            key = k, tuple(v["at"])
            need(
                key in barrels
                and key not in vias
                and v["drill"] == "through"
                and v["first"] == 1
                and v["last"] == len(cu)
                and not v["nfp"]
                and v["backdrill"] is None
                and [v["tool"], v["finished"], v["land"]] == b["through_um"],
                "through wall required",
            )
            vias.add(key)
        span = 0
        for a, z, layer in r["lines"]:
            need(1 <= layer <= len(cu) and a != z, "line layer or length")
            step = rounded(math.dist(a, z))
            xy[layer - 1] += step
            span += step
        if k not in timed:
            continue
        need(k not in b["planes"].values(), "timed plane")
        m = measure(r, terminal[k], heights, barrels)
        row = topology[k]
        need(
            set(row["terminals"]) == {p["id"] for p in terminal[k]}
            and len(r["lines"]) == row["segments"]
            and len(r["vias"]) == row["vias"]
            and close(row["length_um"], m["total_um"]),
            "path inventory",
        )
        legs[k] = dict(layers=sorted(m["layer_um"]), via=len(r["vias"]), xy_um=span)
        physical[k] = m
    need(
        vias == barrels.keys()
        and len(vias) == sol["via"]
        and xy == sol["layer_um"]
        and sum(xy) == sol["length_um"],
        "layer inventory",
    )
    return physical, legs


def lengths(sol, stats):
    b = sol["board"]
    timed = {k for a, z, t in b["pairs"] for k in (a, z)}
    measure_by_net, legs = measure_all(sol, timed)
    centers = inspect(sol)
    missing = set(centers["disconnected"])
    need(
        sorted(missing) == stats["physical_open"]
        and set(measure_by_net) == timed - missing
        and centers["connected_centers"]
        == stats["physical_connected"]
        == len(sol["routes"]),
        "physical connectivity",
    )
    checked = iter(sol["diagnostic"]["length_pairs"])
    failed = {}
    passed = []
    skipped = []
    conflict = set()
    for i, ((a, z, bound), raw) in enumerate(
        zip(b["pairs"], sol["physics"]["pairs"], strict=True)
    ):
        need(
            raw["nets"] == [a, z]
            and raw["max_skew_um"] == bound
            and raw["paths"] == [legs.get(a), legs.get(z)],
            "pair legs",
        )
        if a in missing or z in missing:
            skipped.append(i)
            continue
        row = next(checked, None)
        actual = [measure_by_net[k]["total_um"] for k in (a, z)]
        delta = abs(actual[0] - actual[1])
        need(
            row
            and row["nets"] == [a, z]
            and row["max_um"] == bound
            and close(row["delta_um"], delta)
            and all(close(x, y) for x, y in zip(row["length_um"], actual, strict=True)),
            "pair measurement",
        )
        if delta > bound + 1e-8:
            conflict.update((a, z))
            failed[i] = delta
        else:
            passed.append(i)
    reported = stats["failed_pair_index_delta_um"]
    need(
        next(checked, None) is None
        and len(b["pairs"]) == stats["length_rules"]
        and len(skipped) == stats["length_not_checked"]
        and len(failed) == stats["length_failed"] == len(reported)
        and set(failed) == {i for i, v in reported}
        and all(close(failed[i], v) for i, v in reported)
        and len(passed) + len(failed)
        == stats["length_checked"]
        == centers["evaluated"],
        "pair inventory",
    )
    strict = missing | conflict
    need(
        sorted(strict)
        == sorted(sol["open"])
        == sorted(stats["open"])
        == centers["remaining"]
        and sol["nets"] - len(strict) == stats["connected"] == sol["connected"],
        "strict inventory",
    )
    return dict(
        paths=measure_by_net,
        failed=failed,
        passed=passed,
        skipped=skipped,
        strict_open=sorted(strict),
        physical_open=sorted(missing),
        connected=sol["connected"],
        physical_connected=len(sol["routes"]),
    )


def board_identity(d, screen, root=Path(".")):
    req, sol = d["request"], d["solution"]
    b = sol["board"]
    index = Path(root) / "library" / "hdi" / "index.json"
    data = index.read_bytes()
    need(
        sha256(data).hexdigest() == index.with_suffix(".sha256").read_text().strip(),
        "HDI book checksum",
    )
    expected = dict(
        dict(locked=[], max_height=None, npth=[], probes=[]), **req["board"]
    )
    expected["coupled"] = [
        dict(dict(group=None, min_length=0), **row) for row in expected["coupled"]
    ]
    expected["rules"] = dict(
        dict(
            attract=[],
            clearance={},
            distance=[],
            exclusion=[],
            fixed=[],
            heat={},
            no_body=[],
            priority={},
            rotation={},
            window={},
        ),
        **expected["rules"],
    )
    policy = json.loads(data)["entries"][b["process"]]
    need(
        b == expected
        and b["process"] == sol["process"]
        and digest([b, policy, sol["pins"]]) == sol["key"] == screen["board"],
        "board identity",
    )
    need(
        digest([sol["key"], sol["routes"]]) == sol["revision"] == screen["revision"],
        "copper identity",
    )


def audit(doc, root=Path(".")):
    d = doc["design"]
    req = d["request"]
    sol = d["solution"]
    b = sol["board"]
    screen = doc["route_screen"]["copper"]
    board_identity(d, screen, root)
    need(
        doc["ok"] is False
        and doc["qualified"] is False
        and doc["written"] is False
        and sol["geometry_drc"] is True
        and screen["geometry_drc"] is True
        and sol["qualified"] is False
        and sol["measured"] is d["ok"] is False
        and sol["ok"] is d["routed"] is (not sol["open"])
        and d["holds"] == doc["holds"] == [
            *d["hard_failures"], *(["open_or_length"] if sol["open"] else []),
            "flight_time_impedance_power_access_and_cam_unverified"]
        and doc["reason"] == ("geometry_blocked" if sol["open"] else "review_blocked")
        and d["strict_length_rules"] is True
        and screen["flight_time"] == screen["impedance"] == "unverified",
        "scope must remain a blocked geometry screen",
    )
    dg = sol["diagnostic"]
    work = dg["work"]
    spent = sum(work.values())
    permitted = min(req["board_limit"], len(work) * b["budget"])
    need(
        len(work) == sol["nets"] == screen["nets"]
        and req["board_limit"] == screen["board_limit"]
        and b["budget"] == screen["per_net"]
        and all(type(v) is int and 0 <= v <= b["budget"] for v in work.values())
        and spent == screen["expanded"] == sol["expanded"]
        and permitted - spent == dg["remaining"] >= 0,
        "work ledger",
    )
    proof = lengths(sol, screen)
    (report,) = sol["reports"]
    need(
        all(report[k] == sol[k] for k in (
            "expanded", "connected", "key", "nets", "geometry_drc", "via",
            "length_um", "layer_um", "measured", "ok", "qualified", "return_risk",
        ))
        and sol["return_risk"] == sol["physics"]["risk_counts"]
        and report["open"] == sol["open"][:8]
        and set(sol["errors"]) == set(sol["open"]),
        "solver summary",
    )
    if req["bus_domains"].get("retune"):
        worst = {}
        for i, delta in proof["failed"].items():
            a, z, limit = b["pairs"][i]
            for k in (a, z):
                if k not in worst or delta - limit > worst[k][0] - worst[k][1]:
                    worst[k] = (delta, limit)
        for k, (delta, limit) in worst.items():
            msg = sol["errors"][k].split()
            need(
                len(msg) == 6
                and msg[:2] == ["length", "difference"]
                and msg[3:] == [">", str(limit), "um"]
                and close(float(msg[2]), delta),
                "worst length error",
            )
    return dict(
        **proof,
        board=sol["key"],
        revision=sol["revision"],
        spent=spent,
        remaining=permitted - spent,
        budget=permitted,
        wall_stubs_um=sum(v["unused_barrel_um"] for v in proof["paths"].values()),
    )


def gains(x, y):
    need(
        x["physical_open"] == y["physical_open"] and x["skipped"] == y["skipped"],
        "changed physical or test set",
    )
    need(
        set(x["passed"]) <= set(y["passed"])
        and y["failed"].keys() <= x["failed"].keys(),
        "lost passing pair",
    )
    need(
        all(v <= x["failed"][i] + 1e-8 for i, v in y["failed"].items()),
        "worse failing pair",
    )
    before, after = map(set, (x["strict_open"], y["strict_open"]))
    need(
        after < before and y["connected"] - x["connected"] == len(before - after),
        "no strict gain or lost net",
    )
    return sorted(before - after), sorted(set(y["passed"]) - set(x["passed"]))


def transaction(x, y, old, new, changed):
    """Reconcile the immutable prefix, every billed attempt and the final aggregate, without double charging."""
    diag = new["diagnostic"]
    prefix = old["diagnostic"]["rounds"]
    rounds = diag["rounds"]
    need(
        rounds[: len(prefix)] == prefix and len(rounds) > len(prefix) + 1,
        "changed or missing prefix",
    )
    work = {k: diag["work"][k] - v for k, v in old["diagnostic"]["work"].items()}
    need(
        min(work.values()) >= 0 and all(work[k] > 0 for k in changed),
        "reallocated work",
    )
    delta = {k: v for k, v in sorted(work.items()) if v}
    cursor = x["spent"]
    lengths = {k: rounded(r["total_um"]) for k, r in x["paths"].items()}
    parked = {}
    billed = []
    limits = {frozenset((a, z)): t for a, z, t in new["board"]["pairs"]}
    for row in rounds[len(prefix) : -1]:
        charge = row["cost"]
        need(
            type(charge) is int and charge >= 0 and row["expanded"] == cursor + charge,
            "round debit",
        )
        cursor += charge
        billed.append(charge)
        if "local_timing" in row:
            need(row["provisional"] is (row["rejection"] is None), "rejection state")
            for edit in row["changed"]:
                k, anchor = edit["net"], edit["reference"]
                need(
                    edit["before_um"] == lengths[k]
                    and abs(edit["after_um"] - lengths[anchor])
                    < abs(lengths[k] - lengths[anchor]),
                    "local change",
                )
                if row["provisional"]:
                    lengths[k] = edit["after_um"]
                elif row["failed_after"] is not None:
                    parked[k] = edit["after_um"]
            continue
        need(
            row["balance"] is True
            and row["adopted"] is True
            and row["rejection"] is None
            and sorted(row["revisited"]) == sorted(parked)
            and row["failed_before"] == len(x["failed"])
            and row["failed_after"] == len(y["failed"])
            and row["trial_open"] == len(y["strict_open"]),
            "joint result",
        )
        lengths.update(parked)
        for edit in row["adjusted"]:
            k = edit["net"]
            lo, hi = edit["bounds_um"]
            need(
                edit["before_um"] == lengths[k]
                and not lo <= lengths[k] <= hi
                and lo <= edit["after_um"] <= hi
                and max(abs(u - lengths[edit["pivot"]]) for u in (lo, hi))
                <= limits[frozenset((k, edit["pivot"]))],
                "adjustment history",
            )
            need(
                close(edit["unused_barrel_um"][1], y["paths"][k]["unused_barrel_um"]),
                "accepted residual wall",
            )
            lengths[k] = edit["after_um"]
    need(
        lengths == {k: rounded(v["total_um"]) for k, v in y["paths"].items()}
        and set(delta) <= lengths.keys(),
        "history vs final paths",
    )
    summary = rounds[-1]
    need(
        summary["retune"] is True
        and summary["adopted"] is True
        and summary["start_open"] == len(x["strict_open"])
        and summary["trial_open"] == len(y["strict_open"])
        and summary["expanded"] == cursor == y["spent"]
        and summary["spent_in_rounds"] == sum(delta.values()) == sum(billed),
        "final transaction",
    )
    return dict(per_net_delta=delta, steps=billed, extra=sum(billed))


def face_targets(s, request):
    """Recover all eligible opposite-side attempts without trusting the attempt log."""
    b, dg = s["board"], s["diagnostic"]
    flags = request["bus_domains"]
    need(
        request.get("bus_control_layer")
        and request.get("bus_mesh") is True
        and request["bus_access"] == "cluster_match"
        and all(flags.get(f) is True for f in ("augment", "transfer", "retune"))
        and not b["locked"]
        and not b["probes"]
        and not b["rules"].get("power")
        and set(flags["references"]) == set(dg["domains"]["references"])
        and dg["layers"] == request.get("bus_layers"),
        "face solver profile",
    )
    pins = defaultdict(list)
    for p in s["pins"]:
        if p["net"]:
            pins[p["net"]].append(p)
    blocked = set(flags["references"]) | set(b["planes"].values())
    blocked.update(n for a, z, _ in b["pairs"] for n in (a, z))
    blocked.update(n for c in b["coupled"] for n in c["nets"])
    layers = {1, len(b["copper"])} - set(map(int, b["planes"]))
    if dg["layers"] is not None:
        layers.intersection_update(dg["layers"])
    targets = {}
    for k in set(s["open"]) - blocked - {r["net"] for r in s["routes"]}:
        row = pins[k]
        roles = {t["role"] for t in row}
        if (
            len(row) != 2
            or roles & {"power", "ground"}
            or ("source" in roles and roles <= {"source", "passive"})
            or dg["work"][k] >= b["budget"]
            or {t["l"] for t in row} != layers
            or len(layers) != 2
            or {t["array"] for t in row} != {False, True}
            or any(t["land"].get("pth_um") or t["land"].get("vip_um") for t in row)
        ):
            continue
        targets[k] = sorted(row, key=lambda t: not t["array"])

    def key(k):
        p, q = targets[k]
        return sum(abs(x - y) for x, y in zip(p["at"], q["at"], strict=True)), k

    return {k: targets[k] for k in sorted(targets, key=key)}


def face_step(b):
    pitch = next((c["via_pitch_um"] for c in b["coupled"] if c.get("via_pitch_um")), 4 * b["grid"])
    return max(pitch // 2, b["line"] + b["gap"])


def face_shape(b, run, pins):
    a, z = pins
    h = face_step(b)
    need(
        len(run["vias"]) == 1 and not run.get("width_um") and run["probe"] is None,
        "face needs one ordinary via",
    )
    v = run["vias"][0]
    at = v["at"]
    need(
        v["vip"] is v["filled"] is v["capped"] is False
        and v["plate"] == (v["tool"] - v["finished"]) // 2
        and all(abs(x - y) == h for x, y in zip(at, a["at"], strict=True))
        and run["lines"][-1:] == [[at, a["at"], a["l"]]],
        "face launch",
    )
    face_walk(run["lines"][:-1], z["l"], z["at"], at)


def face_walk(lines, face, cursor, stop, reach=None):
    start = cursor
    for p, q, layer in lines:
        dx, dy = (abs(x - y) for x, y in zip(p, q, strict=True))
        need(
            layer == face
            and p == cursor
            and (not dx or not dy or dx == dy)
            and (
                reach is None
                or all(
                    min(a, b) - reach <= x <= max(a, b) + reach
                    for x, a, b in zip(q, start, stop, strict=True)
                )
            )
            and all(type(v) is int for v in p + q),
            "face return path",
        )
        cursor = q
    need(cursor == stop, "face return endpoint")


def face_work(x, y, old, new, targets, additions):
    dg = new["diagnostic"]
    prefix = old["diagnostic"]["rounds"]
    log = dg["rounds"]
    need(log[: len(prefix)] == prefix, "face prefix")
    cursor = x["spent"]
    delta = {}
    accepted = []
    tail = log[len(prefix) :]
    cut = next((i for i, r in enumerate(tail) if "face_trade" in r), len(tail))
    prior_face = bool(prefix and "opposite_face" in prefix[-1])
    names = iter(()) if prior_face else iter(targets)
    for row in tail[:cut]:
        k, cost, tests = row["opposite_face"], row["cost"], row["visibility_tests"]
        need(cursor < x["budget"] and k == next(names, None), "face attempt order")
        # At most 256 entries per sorted axis. Two binary searches take
        # <=18 visibility tests, a bevel takes one and the initial hole none.
        need(
            type(cost) is int
            and cost > 0
            and row["expanded"] == cursor + cost
            and type(tests) is int
            and 0 <= tests <= 18 * (cost - 1)
            and (tests or cost <= 4),
            "face debit",
        )
        cursor += cost
        delta[k] = cost
        error = row["rejection"]
        need(
            (row["accepted"] is True and error is None)
            or (row["accepted"] is False and isinstance(error, str) and error.strip()),
            "face attempt outcome",
        )
        if row["accepted"]:
            need(
                len(accepted) < len(additions)
                and cost >= len(additions[len(accepted)]["lines"])
                and tests >= len(additions[len(accepted)]["lines"]) - 1,
                "face unbilled path",
            )
            accepted.append(k)
    logged = accepted + [r["face_trade"] for r in tail[cut:] if r.get("accepted") is True]
    need(
        (cursor == x["budget"] or next(names, None) is None) and logged == [r["net"] for r in additions],
        "face attempt inventory",
    )
    trade = {}
    if tail[cut:]:
        from ddr_trade import review

        cursor, trade = review(
            old, new, targets, log[: len(prefix) + cut], tail[cut:], delta, cursor, x["budget"]
        )
    need(
        cursor == y["spent"]
        and old["diagnostic"]["work"].keys() == dg["work"].keys()
        and all(dg["work"][k] == v + delta.get(k, 0) for k, v in old["diagnostic"]["work"].items()),
        "face per-net ledger",
    )
    return dict(per_net_delta=delta, extra=sum(delta.values()), attempts=tail, **trade)


def face_extension(x, y, old, new, req, root):
    """Append opposite-face runs, allowing only audited donor transactions."""
    need(old["pins"] == new["pins"], "face changed prior copper")
    extra = new["routes"][len(old["routes"]) :]
    added = {r["net"] for r in extra}
    targets = face_targets(old, req)
    need(added <= targets.keys(), "face protected net")
    face_scope(new["board"], root)
    face_inventory(new, extra, targets)
    work = face_work(x, y, old, new, targets, extra)
    changed = set(work.get("donors", {}))
    for prev, now in (
        (old["routes"], new["routes"]),
        (old["diagnostic"]["topology"], new["diagnostic"]["topology"]),
    ):
        need(
            all(
                a["net"] == b["net"] and (a["net"] in changed or a == b)
                for a, b in zip(prev, now[: len(prev)], strict=True)
            ),
            "face changed prior copper",
        )
    need(
        added
        and all(set(y[key]) == set(x[key]) - added for key in ("physical_open", "strict_open"))
        and all(y[key] - x[key] == len(added) for key in ("physical_connected", "connected")),
        "no strict face gain",
    )
    need(
        all(x[k] == y[k] for k in ("paths", "passed", "failed", "skipped"))
        and old["diagnostic"]["length_pairs"] == new["diagnostic"]["length_pairs"]
        and old["physics"]["pairs"] == new["physics"]["pairs"],
        "face timing changed",
    )
    prior = old["diagnostic"]["domains"]
    rank = prior["open_counts_timing_planes_required_total"]
    need(
        new["diagnostic"]["domains"]
        == dict(prior, open_counts_timing_planes_required_total=rank[:3] + [len(new["open"])]),
        "face domain inventory",
    )
    channels = face_channels(new, added)
    face_returns(old, new, added | changed)
    return sorted(added), [], sorted(added | changed), dict(work, channels=channels)


def face_returns(old, new, changed):
    """L0 only. Uniform through holes cross every reference plane. Count repeated segments."""
    b = new["board"]
    g, planes = b["ground"], set(b["planes"].values())
    physical = new["physics"]
    original, current = old["physics"]["barrels"], physical["barrels"]

    def fixed(rows):
        return [v for v in rows if v["net"] not in changed]

    need(
        original
        and g in planes
        and fixed(original) == fixed(current)
        and all(v["model"] == original[0]["model"] for v in current)
        and all(
            physical[k] == old["physics"][k] for k in ("ground_layers", "ground_reference", "limits")
        ),
        "face barrel binding",
    )
    return_projection(new)


def return_projection(new):
    from shapely import LineString, Point, STRtree

    b = new["board"]
    g, planes = b["ground"], set(b["planes"].values())
    current = new["physics"]["barrels"]
    walls = [(r["net"], Point(v["at"])) for r in new["routes"] for v in r["vias"]]
    tracks = [
        LineString([a, z]) for r in new["routes"] if r["net"] not in planes for a, z, _ in r["lines"]
    ]
    radius = (b["through_um"][2] + 2 * b["gap"] + b["line"]) / 2

    def hits(points, shapes, radius):
        ids, _ = STRtree(points).query(shapes, predicate="dwithin", distance=radius + 1e-8)
        return len(set(ids))
    interrupts = hits([p for k,p in walls if k!=g], tracks, radius)
    signal = [p for k,p in walls if k not in planes]
    distant = len(signal)-hits([p for k,p in walls if k==g], signal, 1500)
    stub = sum(v["stub_um"] for v in current if v["net"] not in planes)
    need(new["return_risk"] == [interrupts,distant,stub], "face projection")


def face_scope(b, root):
    # Existing clearance audit reads its process index relative to cwd.
    index = Path("library/hdi/index.json")
    need(
        __debug__ and index.read_bytes() == (Path(root) / index).read_bytes(),
        "face clearance audit unavailable",
    )
    entries = json.loads(index.read_bytes())["entries"]
    proc = entries[b["process"]]
    rules = b["rules"]
    need(
        not b.get("mounts")
        and not any(rules.get(k) for k in ("plane_web_um", "drill_reserve_um", "through_opening_um"))
        and not any(
            (p.get("package") or entries.get(p["mpn"], {})).get("route_exclusion_um") for p in b["parts"]
        )
        and not proc["buildup"],
        "unsupported face clearance rules",
    )
    # ddr_reach_050 models uniform full lands and nominal plane-web separation.
    tool, _, land = b["through_um"]
    anti = land + 2 * b["gap"]
    need(anti >= tool + 2 * proc["hole_gap"], "unsupported face antipad")


def face_inventory(new, extra, targets):
    b = new["board"]
    anti = b["through_um"][2] + 2 * b["gap"]
    topo = unique(new["diagnostic"]["topology"], lambda t: t["net"])
    for r in extra:
        face_shape(b, r, targets[r["net"]])
        t = topo[r["net"]]
        need(
            r["vias"][0]["anti"] == anti and t["width_um"] == b["line"] and t["clearance_um"] == b["gap"],
            "face width or antipad",
        )


def face_channels(new, added):
    from ddr_aperture_052 import crosscheck

    paths, _ = measure_all(new, added)
    try:
        checks = crosscheck(new, added)
    except AssertionError as err:
        raise ValueError("face clearance or path") from err
    for k, row in checks.items():
        need(
            not paths[k]["unused_barrel_um"]
            and close(row["length_um"], paths[k]["total_um"])
            and close(row["union_centerline_um"] + paths[k]["wall_um"], row["length_um"]),
            "face length",
        )
    return checks


def relief_work(old, new, x, y):
    """Reconcile the prior routing log and the charges for each late signal."""
    a, b = old["diagnostic"], new["diagnostic"]
    prefix = a["rounds"]
    tail = b["rounds"][len(prefix) :]
    need(tail and b["rounds"][: len(prefix)] == prefix, "relief prefix")
    work = a["work"].copy()
    spent = x["spent"]
    for i, row in enumerate(tail):
        k, charges = row["timing_relief"], row["charges"]
        need(
            row["failed_before"] == len(x["failed"])
            and k in x["paths"]
            and k in x["strict_open"]
            and k in charges
            and row["accepted"] is (i == len(tail) - 1)
            and (row["change"] is not None) == row["accepted"],
            "relief outcome",
        )
        for n, count in charges.items():
            need(n in work and type(count) is int and count > 0, "relief debit")
            work[n] += count
        spent += sum(charges.values())
        need(row["cost"] == sum(charges.values()) and row["expanded"] == spent, "relief debit")
    need(b["work"] == work and spent == y["spent"], "relief ledger")
    return tail


def relief_extension(x, y, old, new, root):
    """Rebuild changed paths, used wall heights, untimed shortcut and nominal clearances."""
    from ddr_aperture_052 import crosscheck

    recovered, pairs = gains(x, y)
    tail = relief_work(old, new, x, y)
    last = tail[-1]
    k, change = last["timing_relief"], last["change"]
    donor = change["straightened"]
    board = new["board"]
    previous, current = old["diagnostic"], new["diagnostic"]
    locked = {n for pair in board["coupled"] for n in pair["nets"]}
    domains = previous["domains"]
    timed = {n for a, z, _ in board["pairs"] for n in (a, z)}
    protected = timed | locked | set(domains["power"] + domains["references"])
    need(
        k in recovered
        and k not in locked
        and donor not in protected
        and donor in last["charges"]
        and change["failed_after"] == len(y["failed"]),
        "relief protected or unbilled",
    )
    changed = {k, donor}
    need(
        old["pins"] == new["pins"] and old["via"] == new["via"] and previous["layers"] == current["layers"],
        "relief terminals",
    )
    for prev, now in ((old["routes"], new["routes"]), (previous["topology"], current["topology"])):
        need(
            len(prev) == len(now)
            and all(
                a["net"] == b["net"] and ((a["net"] in changed) == (a != b))
                for a, b in zip(prev, now, strict=True)
            ),
            "relief changed scope",
        )
    rank = domains["open_counts_timing_planes_required_total"]
    need(
        current["domains"]
        == dict(
            domains,
            open_counts_timing_planes_required_total=[
                rank[0] - len(recovered),
                *rank[1:3],
                len(new["open"]),
            ],
        ),
        "relief domain inventory",
    )
    prior, now = [unique(s["routes"], lambda r: r["net"]) for s in (old, new)]
    need(
        all(
            prior[n] == dict(now[n], lines=prior[n]["lines"]) and not now[n].get("width_um")
            for n in changed
        ),
        "relief barrel or width changed",
    )
    face_scope(board, root)
    face_returns(old, new, changed)
    try:
        traces = [crosscheck(sol, changed) for sol in (old, new)]
    except AssertionError as exc:
        raise ValueError("relief clearance") from exc
    for sol, checks in zip((old, new), traces, strict=True):
        paths, _ = measure_all(sol, changed)
        for n, path in paths.items():
            need(
                close(checks[n]["union_centerline_um"] + path["wall_um"], path["total_um"]),
                "relief centreline",
            )
    need(traces[1][donor]["length_um"] < traces[0][donor]["length_um"], "relief donor length")
    # Reconstruct the layer transfer without trusting the recorded flight values.
    sections = change["section"]
    first, last_layer = change["layers"]
    permitted = previous["layers"]
    lines = prior[k]["lines"]
    need(
        first != last_layer
        and 1 <= last_layer <= len(board["copper"])
        and (permitted is None or last_layer in permitted)
        and str(last_layer) not in board["planes"]
        and sections
        and len(sections) == len(set(sections)) <= last["charges"][k]
        and all(type(i) is int and 0 <= i < len(lines) and lines[i][2] == first for i in sections),
        "relief section",
    )
    old_path, new_path = x["paths"][k], y["paths"][k]
    stops = [dict() for _ in range(2)]
    for j, route in enumerate((lines, now[k]["lines"])):
        for via in prior[k]["vias"]:
            pos = via["at"]
            stops[j][tuple(pos)] = {level for a, z, level in route if pos in (a, z)}
    ends = {tuple(p) for i in sections for p in lines[i][:2]} & stops[0].keys()
    need(
        len(ends) == 2
        and all(
            (first in layers and stops[1][p] == (layers - {first}) | {last_layer})
            if p in ends
            else stops[1][p] == layers
            for p, layers in stops[0].items()
        ),
        "relief wall contact",
    )
    lengths = [
        old_path["total_um"],
        old_path["total_um"] + new_path["wall_um"] - old_path["wall_um"],
        new_path["total_um"],
    ]
    peers = [
        (x["paths"][n]["total_um"], t)
        for a, z, t in board["pairs"]
        if k in (a, z)
        for n in [z if a == k else a]
        if n in x["paths"]
    ]
    bounds = [math.ceil(max(v - t for v, t in peers)), math.floor(min(v + t for v, t in peers))]
    need(
        last["bounds_um"] == bounds
        and lengths[0] > bounds[1]
        and bounds[0] <= lengths[-1] <= bounds[1]
        and lengths[1] <= lengths[-1] + 1e-8
        and len(change["length_um"]) == 3
        and all(close(a, b) for a, b in zip(lengths, change["length_um"], strict=True))
        and change["unused_barrel_um"] == [p["unused_barrel_um"] for p in (old_path, new_path)],
        "relief flight",
    )
    return (
        recovered,
        pairs,
        sorted(changed),
        dict(
            relief=tail,
            extra=y["spent"] - x["spent"],
            traces=traces,
            delay_added_um=lengths[-1] - lengths[1],
            return_risk=[s["return_risk"] for s in (old, new)],
        ),
    )


def layer_geometry(sol, root):
    """Check nominal line/via clearances and physical contact extents on every routed net."""
    from ddr_aperture_052 import route_clearance
    from ddr_reach_050 import Audit
    from shapely import Point

    board = sol["board"]
    face_scope(board, root)
    z = [None, 0]
    for a, d, b in zip(board["copper"][:-1], board["dielectric"], board["copper"][1:], strict=True):
        need((a + b) % 2 == 0, "fractional barrel height")
        z.append(z[-1] + d + (a + b) // 2)
    table = unique(sol["physics"]["barrels"], lambda v: (v["net"], tuple(v["at"])))
    copper = defaultdict(list)
    for shape, r, level, k, _, kind in Audit(sol).entries:
        if kind in ("size", "track"):
            copper[k].append((shape, r, level))
    runs = sol["routes"]
    active = set()
    for run in runs:
        name = run["net"]
        world = Audit(dict(sol, routes=[r for r in runs if r["net"] != name]))
        try:
            route_clearance(world, name, run)
        except AssertionError as err:
            raise ValueError("layer clearance") from err
        for a, b, layer in run["lines"]:
            dx, dy = [abs(x - y) for x, y in zip(a, b, strict=True)]
            need(
                a != b
                and (not dx or not dy or dx == dy)
                and 1 <= layer < len(z)
                and str(layer) not in board["planes"],
                "layer trace",
            )
            active.add(layer)
        for via in run["vias"]:
            point = Point(via["at"])
            used = {int(level) for level, net in board["planes"].items() if net == name}
            used.update(
                level
                for shape, r, level in copper[name]
                if point.distance(shape) <= r + via["land"] / 2 + 1e-8
            )
            record = table.pop((name, tuple(via["at"])))
            need(
                used
                and record["used"] == [min(used), max(used)]
                and record["span"] == [1, len(z) - 1]
                and record["stub_um"] == z[min(used)] + z[-1] - z[max(used)],
                "layer barrel",
            )
    need(not table, "layer extra barrel")
    return_projection(sol)
    return dict(
        signal_layers=sorted(active),
        nets=len(runs),
        vias=sol["via"],
        segments=sum(len(r["lines"]) for r in runs),
    )


def compare_layers(before, after, root):
    """A fresh solve on the same placement. List every lost connection and new connection."""
    a, b = (v["design"] for v in (before, after))
    x, y = (v["solution"] for v in (a, b))
    old, new = (v["request"] for v in (a, b))
    previous, current = (v["route_screen"] for v in (before, after))
    plan = b["layer_assignment"]
    board = old["board"]
    ground = board["ground"]
    n = len(board["copper"])
    layer = new["bus_control_layer"]
    kept = sorted(int(level) for level, k in board["planes"].items() if k == ground and int(level) != layer)
    expected = dict(layer=layer, to="signal", ground_layers=kept, return_path="unverified")
    expected["from"] = ground
    need(
        plan == expected
        and 2 < layer < n - 1
        and 2 in kept
        and n - 1 in kept
        and board["planes"].get(str(layer)) == ground
        and all(c["reference"] != layer for c in board["coupled"])
        and current["selector"] == dict(previous["selector"], control_layer=layer, layer_assignment=plan)
        and y["physics"]["ground_layers"] == kept,
        "protected layer assignment",
    )
    planes = {level: k for level, k in board["planes"].items() if int(level) != layer}
    need(
        new == dict(old, board=dict(board, planes=planes), bus_control_layer=layer)
        and x["pins"] == y["pins"]
        and x["key"] != y["key"]
        and b == dict(a, request=new, solution=y, layer_assignment=plan)
        and before == dict(after, design=a, route_screen=previous, elapsed_us=before["elapsed_us"])
        and current
        == dict(
            previous,
            copper=current["copper"],
            selector=current["selector"],
            return_screen=current["return_screen"],
        ),
        "layer upstream drift",
    )
    old_proof, new_proof = (audit(v, root) for v in (before, after))
    risks = y["return_risk"]
    need(
        current["return_screen"]
        == dict(interruptions=risks[0], distant_vias=risks[1], unused_wall_um=risks[2], verified=False),
        "layer return summary",
    )
    missing = set(new_proof["physical_open"])
    prior = set(old_proof["physical_open"])
    domains = x["diagnostic"]["domains"]
    protected = set(domains["power"] + domains["references"])
    protected.update(k for c in board["coupled"] for k in c["nets"])
    need(
        not missing & protected
        and not new_proof["failed"]
        and not new_proof["skipped"]
        and len(missing) < len(prior)
        and new_proof["connected"] > old_proof["connected"],
        "incomplete matched or required net",
    )
    geometry = layer_geometry(y, root)
    need(layer in geometry["signal_layers"], "unused control layer")
    return dict(
        before=old_proof,
        after=new_proof,
        assignment=plan,
        added=sorted(prior - missing),
        lost=sorted(missing - prior),
        retained_open=sorted(missing & prior),
        return_risk=[x["return_risk"], risks],
        geometry=geometry,
        holds=after["holds"],
        scope="Declared uniform through holes and nominal geometry. No CAM, flight time, impedance, power, access or release.",
    )


def radius_by_net(sol):
    """Independent, symmetric rank from pad centres. Exclude fixed and declared special nets."""
    b = sol["board"]
    domains = sol["diagnostic"]["domains"]
    blocked = set(domains["power"] + domains["references"])
    blocked.update(k for a, z, _ in b["pairs"] for k in (a, z))
    blocked.update(k for pair in b["coupled"] for k in pair["nets"])
    origins = {p["id"]: p["at"] for p in b["parts"]}
    terminals = defaultdict(list)
    for pin in sol["pins"]:
        k = pin["net"]
        if k and k not in blocked:
            terminals[k].append(pin)

    result = {}
    for k, pins in terminals.items():
        if len(pins) != 2 or not all(p["array"] for p in pins):
            continue
        owners = [p["id"].split(".", 1)[0] for p in pins]
        if owners[0] == owners[1] or any(
            p["land"].get("pth_um") or p["land"].get("vip_um") for p in pins
        ):
            continue
        result[k] = max(
            abs(a - b)
            for pin, part in zip(pins, owners, strict=True)
            for a, b in zip(pin["at"], origins[part], strict=True)
        )
    return result


def deferred_transfer(old, new, position, ranks):
    """Check an accepted plane/array exchange against the previous copper and actual hole ownership."""
    from ddr_aperture_052 import details

    before, after = (s["diagnostic"]["rounds"] for s in (old, new))
    checkpoint = after[position + 1]
    earlier = before[position + 1]
    augment, transfer, direct = after[-3:]
    need(
        "deferred_direct" in checkpoint and "direct_access" in earlier
        and before[position] == after[position]
        and checkpoint["expanded"] == earlier["expanded"] - earlier["cost"]
        and checkpoint["deferred_direct"] == after[position + 2]["before"]
        and set(checkpoint["deferred_direct"]) <= ranks.keys()
        and set(checkpoint["deferred_direct"]) == {t["net"] for t in earlier["direct_access"]}
        and not any(t["connected"] for t in earlier["direct_access"]),
        "deferred scope",
    )
    need(
        sum(t["expanded"] for t in direct["direct_access"]) == direct["cost"]
        and direct["expanded"] == new["expanded"]
        == after[-4]["expanded"] + augment["cost"] + transfer["cost"] + direct["cost"]
        and not any(t["connected"] for t in direct["direct_access"])
        and all(t["net"] in new["open"] for t in direct["direct_access"]),
        "deferred work",
    )
    tasks = transfer["transfer"]
    need(
        sum(t["work"] for t in tasks) == transfer["cost"]
        and all(sum(t["charges"].values()) == t["work"]
                and all(0 < v <= new["diagnostic"]["work"].get(k, 0) for k, v in t["charges"].items())
                for t in tasks),
        "transfer work",
    )
    try:
        report = details(old, new)
    except (AssertionError, ValueError) as exc:
        raise ValueError("transfer holes") from exc
    names = set()
    added = set()
    for item in tasks:
        if not item["accepted"]:
            continue
        (event,) = [e for e in item["events"] if e.get("accepted")]
        target, donor = item["net"], event["donor"]
        prior = measure_all(old, {donor})[0]
        current = measure_all(new, {donor, target})[0]
        need(
            donor in ranks and target in ranks and item["plane"] in old["board"]["planes"].values()
            and close(current[target]["total_um"], event["signal_um"])
            and close(current[donor]["total_um"], event["donor_um"][1])
            and close(prior[donor]["total_um"], event["donor_um"][0]),
            "transfer lengths",
        )
        names.update((donor, item["plane"]))
        added.add(target)
    need(
        names and names == report["before"].keys()
        and added == set(old["open"]) - set(new["open"]),
        "transfer inventory",
    )
    return dict(channels=report, earlier_cost=earlier["cost"], final_cost=direct["cost"],
                transfer=transfer, checkpoint=checkpoint)


def shared_access(old, new, records, *, extend=False):
    """Audit individual fallback sites as well as distinct-centre capacity on the retained copper."""
    from ddr_reach_050 import Audit, hall
    from shapely import Point

    before, after = Audit(old), Audit(new)
    nets = set(old["open"]) & radius_by_net(old).keys()
    half = before.pitch // 2
    owners = defaultdict(set)
    pins = []
    for pin in old["pins"]:
        if pin["net"] not in nets:
            continue
        pins.append(pin["id"])
        x, y = pin["at"]
        for i in (-3, -1, 1, 3):
            for j in (-3, -1, 1, 3):
                owners[x+i*half, y+j*half].add(pin["net"])
    shared = {at for at in owners if len(owners[at]) > 1}
    first, last = ({p: state.enumerate(p) for p in pins} for state in (before, after))
    if extend:
        pins = [p for p in pins if before.pins[p]["net"] in new["open"]]
    lost = {p: sorted(first[p][-1] - last[p][-1]) for p in pins if first[p][-1] - last[p][-1]}
    need(not lost or (extend and all(last[p][-1] for p in lost)), "lost fallback site")
    expected = shared & set().union(*(row[-1] for row in first.values()))
    for entry in records.values():
        sites = set(map(tuple, entry["shared_sites"]))
        need(
            entry["shared_probes"] == len(shared) < entry["cost"]
            and len(sites) == len(entry["shared_sites"]) and expected <= sites <= shared
            and all(after.limit(Point(at), "", 0) == 5 for at in sites),
            "shared drill inventory",
        )
    capacity = [hall({p: table[p] for p in pins})["all"]["capacity"] for table in (first, last)]
    need(not extend or capacity[0] <= capacity[1], "lost fallback capacity")
    result = dict(terminals=len(pins), contested=len(shared), capacity=capacity)
    if extend:
        result.update(lost_options=lost, scope="Distinct drill centres only. Individual legs can change.")
    return result


def projected_span(sol, key):
    """Union of track intervals inside non-ground antipad projections, including own lands."""
    board = sol["board"]
    radius = (board["through_um"][2] + 2 * board["gap"] + board["line"]) / 2
    points = [v["at"] for r in sol["routes"] if r["net"] != board["ground"] for v in r["vias"]]
    run = next(r for r in sol["routes"] if r["net"] == key)
    count = 0
    total = 0.0
    for (x, y), (u, v), _ in run["lines"]:
        dx, dy = u - x, v - y
        size = math.hypot(dx, dy)
        intervals = []
        for a, b in points:
            cross = ((a-x) * dy - (b-y) * dx) / size
            if abs(cross) > radius:
                continue
            center = ((a-x) * dx + (b-y) * dy) / size
            half = math.sqrt(max(0, radius**2 - cross**2))
            start, end = max(0, center - half), min(size, center + half)
            if start <= end:
                intervals.append((start, end))
        count += bool(intervals)
        limit = 0
        for start, end in sorted(intervals):
            total += max(0, end - max(limit, start))
            limit = max(limit, end)
    return dict(segments=count, span_um=total)


def shortened_runs(old, new, changed, prior, now):
    """Require the same holes, launches and other layers, plus an exact incremental work ledger."""
    from collections import Counter

    stages, steps = (sol["diagnostic"]["rounds"] for sol in (old, new))
    need(stages[:-2] == steps[:-2], "shorten prefix")
    (a,), (b,) = ([t for t in row["transfer"] if t["accepted"]] for row in (stages[-2], steps[-2]))
    (prev,), (event,) = ([e for e in t["events"] if e.get("accepted")] for t in (a, b))
    records = unique(event.get("refinements", []), lambda r: r["net"])
    need(
        a["net"] == b["net"] and a["plane"] == b["plane"]
        and all(prev[k] == event[k] for k in ("donor", "old", "new", "relay", "plane_tap"))
        and set(records) <= {a["net"], prev["donor"]}
        and {k for k, rec in records.items() if rec["accepted"]} == set(changed) != set(),
        "shorten exchange",
    )
    debit = {k: r["cost"] for k, r in records.items()}

    def direct(row):
        return Counter({t["net"]: t["expanded"] for t in row["direct_access"]})

    early, late = direct(stages[-1]), direct(steps[-1])
    need(
        all(type(v) is int and v >= 0 for v in debit.values())
        and a["work"] + sum(debit.values()) == b["work"]
        and Counter(a["charges"]) + Counter(debit) == b["charges"]
        and steps[-2]["cost"] == stages[-2]["cost"] + sum(debit.values())
        and sum(late.values()) == steps[-1]["cost"] and sum(early.values()) == stages[-1]["cost"]
        and all(v - early[k] + debit.get(k, 0) + late[k] == new["diagnostic"]["work"][k]
                for k, v in old["diagnostic"]["work"].items()),
        "shorten debit",
    )
    before, after = (measure_all(s, set(changed))[0] for s in (old, new))
    for k in changed:
        x, y = before[k], after[k]
        rec = records[k]
        layer = rec["layer"]
        endpoints = [v["at"] for v in prior[k]["vias"] if any(
            level == layer and v["at"] in (p, q) for p, q, level in prior[k]["lines"]
        )]
        def keep(r):
            return [e for e in r["lines"] if e[2] != layer]

        need(
            len(endpoints) == 2 and rec["ends"] == endpoints
            and prior[k]["vias"] == now[k]["vias"] and x["via"] == y["via"]
            and keep(prior[k]) == keep(now[k]),
            "shorten section",
        )
        excursion = max(
            max(min(pair) - coord, coord - max(pair), 0)
            for p, q, level in prior[k]["lines"] if level == layer
            for at in (p, q)
            for coord, pair in zip(at, zip(*endpoints, strict=True), strict=True)
        )
        need(rec["offset_um"] == excursion > 0, "shorten window")
        distance = event["signal_um"] if k == a["net"] else event["donor_um"][1]
        need(
            rec["cost"] > 0 and y["total_um"] < x["total_um"]
            and close(rec["prior_um"], x["total_um"]) and close(rec["length_um"], y["total_um"])
            and close(distance, y["total_um"]),
            "shorten length",
        )
    projections = {k: [projected_span(s, k) for s in (old, new)] for k in changed}
    need(
        sum(y["segments"] - x["segments"] for x, y in projections.values())
        == new["return_risk"][0] - old["return_risk"][0]
        and new["return_risk"][1:] == old["return_risk"][1:],
        "shorten return",
    )
    return dict(before=before, after=after, records=records, cost=sum(debit.values()),
                projections=projections, access=shared_access(old, new, records))


def relaunch_proof(old, new, layer, ranks, prior, now):
    """Verify a pure extension and reconcile each held allowance with actual spent work."""
    before, after = (s["diagnostic"]["rounds"] for s in (old, new))
    a, b = (next(i for i, row in enumerate(rows) if "deferred_direct" in row)
            for rows in (before, after))
    need(before[:a+1] == after[:b+1] and prior.items() <= now.items(), "relaunch prefix")
    augment, transfer, retry, direct = after[-4:]
    steps = unique(retry["relaunch"], lambda e: e["net"])
    held = retry["held"]
    limit = new["board"]["budget"]
    work = new["diagnostic"]["work"]
    tail = {r["net"]: r["expanded"] for r in direct["direct_access"]}
    extra = now.keys() - prior.keys()
    need(
        set(steps) == set(held) <= set(after[b]["deferred_direct"]) <= ranks.keys()
        and retry["layer"] == layer
        and {k for k, row in steps.items() if row["accepted"]} == extra
        and all(row["reach_um"] == 2 * ranks[k] for k, row in steps.items()),
        "relaunch scope",
    )
    need(
        sum(t["work"] for t in transfer["transfer"]) == transfer["cost"]
        and all(sum(t["charges"].values()) == t["work"] for t in transfer["transfer"])
        and after[-5]["expanded"] + augment["cost"] + transfer["cost"] + retry["cost"] == retry["expanded"]
        and retry["cost"] == sum(r["work"] for r in steps.values())
        and direct["cost"] == sum(tail.values())
        and len(tail) == len(direct["direct_access"])
        and not any(t["connected"] for t in direct["direct_access"])
        and set(tail) <= set(new["open"])
        and direct["expanded"] == new["expanded"] == retry["expanded"] + direct["cost"]
        and all(
            0 < held[k] <= limit // 3 and (limit + 1) // 2 <= row["prior"] <= limit - held[k]
            and row["prior"] + row["work"] + tail.get(k, 0) == work[k]
            and 0 < row["shared_probes"] + sum(v["work"] for v in row["legs"]) <= row["work"]
            and all(0 < v["work"] <= 1400 for v in row["legs"])
            for k, row in steps.items()
        ),
        "relaunch debit",
    )
    paths, _ = measure_all(new, extra)
    for k, path in paths.items():
        pins = [p for p in new["pins"] if p["net"] == k]
        legs = steps[k]["legs"]
        need(
            len(path["via"]) == len(legs) == 2
            and [p["id"] for p in pins] == [p["pin"] for p in legs]
            and all(list(v["at"]) == leg["at"] and v["used"] == sorted([pin["l"], layer])
                    for v, leg, pin in zip(path["via"], legs, pins, strict=True))
            and set(path["layer_um"]) == {layer, *(p["l"] for p in pins)}
            and close(path["total_um"], steps[k]["length_um"]),
            "relaunch path",
        )
    records = {k: dict(v, cost=v["work"]) for k, v in steps.items()}
    sites = shared_access(old, new, records, extend=True)
    return dict(paths=paths, retry=retry, sites=sites, projection={k: projected_span(new, k) for k in extra})


def plane_distances(route, pins):
    """Shortest on-face copper centrelines from each terminal to a plane hole."""
    import networkx as nx
    from shapely import LineString, Point, get_parts, union_all

    holes = {tuple(v["at"]) for v in route["vias"]}
    result = {}
    for face in sorted({p["l"] for p in pins}):
        local = [p for p in pins if p["l"] == face]
        anchors = holes | {tuple(p["at"]) for p in local}
        graph = nx.Graph()
        lines = union_all([LineString([a, z]) for a, z, l in route["lines"] if face == l])
        for segment in get_parts(lines):
            points = list(segment.coords)
            for a, z in zip(points, points[1:]):
                # Collinear pads or vias can fall inside an unsplit segment.
                edge = LineString([a, z])
                joint = sorted({a, z} | {p for p in anchors if edge.distance(Point(p)) < 1e-8})
                for x, y in zip(joint, joint[1:]):
                    graph.add_edge(x, y, weight=math.dist(x, y))
        sources = holes & graph.nodes
        need(sources, "plane surface source")
        distance = nx.multi_source_dijkstra_path_length(graph, sources)
        for pin in local:
            at = tuple(pin["at"])
            need(at in distance, "plane surface contact")
            result[pin["id"]] = distance[at]
    return result


def branch_proof(old, new, prior, now, changed):
    """Audit a last-stage repair against the complete preceding solve."""
    from collections import Counter
    from ddr_reach_050 import Audit, hall
    from ddr_aperture_052 import width_neutral
    from shapely import Point

    dg = new["diagnostic"]
    previous = old["diagnostic"]
    steps = dg["rounds"]
    tail = steps[-1]
    events = tail["plane_branches"]
    planes = set(old["board"]["planes"].values())
    (chosen,) = [row for row in events if row["accepted"]]
    k, plane = chosen["net"], chosen["plane"]
    need(
        steps[:-1] == previous["rounds"] and plane in planes and changed == [plane]
        and set(now) - set(prior) == {k}
        and not chosen["missing"] and chosen["detached"]
        and {row["net"] for row in events} == set(old["open"]),
        "branch prefix",
    )
    bill = Counter(previous["work"])
    for row in events:
        name, donor = row["net"], row["plane"]
        checks = row["access"]
        need(
            donor in planes and 1 <= len(checks) <= 2
            and [v["pin"] for v in checks] == [p["id"] for p in new["pins"] if p["net"] == name][:len(checks)]
            and all(0 < probe["cost"] <= 1400 for probe in checks)
            and ("grid" in row) == (len(checks) == 2 and all(v["at"] for v in checks))
            and row["signal_work"] == sum(v["cost"] for v in checks)
                + row.get("grid", 0) + int(row.get("protected") is not None)
            and row["plane_work"] >= 0,
            "branch probes",
        )
        bill[name] += row["signal_work"]
        bill[donor] += row["plane_work"]
    need(
        dict(bill) == dg["work"] and tail["expanded"] == new["expanded"] == old["expanded"] + tail["cost"],
        "branch debit",
    )
    source, target = prior[plane], now[plane]
    prefix = len(source["vias"])
    lines = lambda v: Counter((tuple(x), tuple(y), l) for x, y, l in v["lines"])
    kept = lines(source) & lines(target)
    ends = {(*pt, l) for x, y, l in kept for pt in (x, y)}
    pads = [p for p in new["pins"] if p["net"] == plane]
    detached = [p["id"] for p in pads if (*p["at"], p["l"]) not in ends]
    holes = [v["at"] for v in target["vias"][prefix:]]
    need(
        source["vias"] == target["vias"][:prefix]
        and chosen["removed"] == len(source["lines"]) - kept.total()
        and chosen["added"] == len(target["lines"]) - kept.total()
        and chosen["detached"] == detached,
        "plane restoration",
    )
    path = measure_all(new, {k})[0][k]
    need(close(path["total_um"], chosen["length_um"]), "branch path")
    scratch = Audit(dict(old, routes=[dict(r, lines=[]) if n == plane else r for n, r in prior.items()]))
    need(all(scratch.limit(Point(v["at"]), k, 0) == 5 for v in chosen["access"]), "branch entry")
    if chosen.get("protected") is not None:
        i = events.index(chosen)
        first = events[i-1]
        def segments(v):
            return sum(rounded(math.dist(a, b)) for a, b, _ in v["lines"])
        need(
            i > 0 and first["net"] == k and first["plane"] == plane
            and first["protected"] is None and not first["accepted"]
            and chosen["protected"] in holes == chosen["new_holes"]
            and chosen["protected"] not in [v["at"] for v in now[k]["vias"]]
            and chosen["plane_segments_um"] == segments(target) < first["plane_segments_um"]
            and chosen["signal_segments_um"] == segments(now[k])
            and chosen["signal_segments_um"] + chosen["plane_segments_um"]
                < first["signal_segments_um"] + first["plane_segments_um"],
            "plane preference",
        )
    first, last = (plane_distances(r, pads) for r in (source, target))
    taps = []
    for solution in (old, new):
        world = Audit(solution)
        taps.append({p["id"]: world.enumerate(p["id"]) for p in new["pins"] if p["net"] in new["open"]})
    return dict(
        signal=k, path=path, projection=projected_span(new, k), plane=plane,
        pads=len(pads), new_holes=holes, changed_pads={p: [v, last[p]] for p, v in first.items() if not close(v, last[p])},
        max_surface_um=[max(first.values()), max(last.values())],
        union_surface_um=[width_neutral(r) for r in (source, target)],
        remaining_centres=[hall(table)["all"]["capacity"] for table in taps],
        lost_options={p: sorted(v[-1] - taps[1][p][-1]) for p, v in taps[0].items() if v[-1] - taps[1][p][-1]},
        stage=tail, scope="Shortest surface centreline to any actual plane hole. No DC, current, loop or delay proof.",
    )


def tree_graph(sol, route):
    """All pin-to-pin shortest paths along merged trace axes and actual layer spans."""
    import networkx as nx
    from shapely import LineString, Point, get_parts, union_all

    board = sol["board"]
    pins = {p["id"]: (*p["at"], p["l"]) for p in sol["pins"] if p["net"] == route["net"]}
    holes = {tuple(v["at"]) for v in route["vias"]}
    need(route["net"] not in board["planes"].values(), "tree cannot use plane edges")
    graph = nx.Graph()
    cu = board["copper"]
    for level in range(1, len(cu) + 1):
        anchors = holes | {(x, y) for x, y, l in pins.values() if level == l}
        lines = union_all([LineString([a, z]) for a, z, l in route["lines"] if level == l])
        for line in get_parts(lines):
            for a, z in zip(line.coords, list(line.coords)[1:]):
                edge = LineString([a, z])
                pts = sorted({a, z} | {p for p in anchors if edge.distance(Point(p)) < 1e-8})
                for x, y in zip(pts, pts[1:]):
                    graph.add_edge((*x, level), (*y, level), weight=math.dist(x, y))
        if level < len(cu):
            height = board["dielectric"][level-1] + (cu[level-1] + cu[level]) / 2
            for at in holes:
                graph.add_edge((*at, level), (*at, level+1), weight=height)
    need(nx.is_connected(graph) and set(pins.values()) <= graph.nodes, "isolated tree branch")
    return graph, pins


def tree_distances(sol, route):
    import networkx as nx

    graph, pins = tree_graph(sol, route)
    return {(a, z): nx.shortest_path_length(graph, pins[a], pins[z], weight="weight")
            for a, z in combinations(sorted(pins), 2)}


def pair_mohm(sol, route):
    """Solve every independent current pair against a grounded nodal matrix."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import splu

    graph, pins = tree_graph(sol, route)
    nodes = {node: i for i, node in enumerate(graph)}
    board = sol["board"]
    drill, finished, _ = board["through_um"]
    wall = math.pi * (drill**2 - finished**2) / 4
    need(not route.get("width_um") and not board["rules"].get("width_um") and wall > 0
         and all([v["tool"], v["finished"], v["land"]] == board["through_um"] for v in route["vias"]),
         "resistor section")
    row, col, vals = [], [], []
    for a, z, length in graph.edges(data="weight"):
        section = wall if a[2] != z[2] else board["line"] * board["copper"][a[2]-1]
        g = section / (0.01724 * length)
        i, j = nodes[a], nodes[z]
        row.extend([i, j, i, j])
        col.extend([i, j, j, i])
        vals.extend([g, g, -g, -g])
    matrix = coo_matrix((vals, (row, col)), shape=(len(nodes), len(nodes))).tocsc()
    pairs = list(combinations(sorted(pins), 2))
    rhs = np.zeros((len(nodes), len(pairs)))
    for k, (a, z) in enumerate(pairs):
        rhs[nodes[pins[a]], k] += 1
        rhs[nodes[pins[z]], k] -= 1
    volts = np.zeros_like(rhs)
    volts[1:] = splu(matrix[1:, 1:]).solve(rhs[1:])
    residual = float(np.abs(matrix @ volts - rhs).max())
    need(residual < 1e-7, "resistor balance")
    return dict(zip(pairs, map(float, 1000 * (volts * rhs).sum(axis=0)), strict=True)), residual


def link_proof(old, new, prior, now, changed):
    """Rebuild each proposed single-layer link and evaluate all port pairs independently."""
    from ddr_aperture_052 import width_neutral
    from ddr_reach_050 import Audit, hall
    from shapely import LineString, Point

    x, y = old["diagnostic"], new["diagnostic"]
    stage = y["rounds"][-1]
    (event,) = stage["rail_links"]
    k = event["tree"]
    (exchange,) = [a for a in x["rounds"][-1]["supply_junctions"] if a["accepted"]]
    before, after = prior[k], now[k]
    need(changed == [k] and k == exchange["tree"] and k in x["domains"]["power"]
         and y["rounds"][:-1] == x["rounds"] and new["open"] == old["open"]
         and new["via"] == old["via"] and after["vias"] == before["vias"]
         and event["anchors"] == sorted(r["to"] for r in exchange["legs"]),
         "rail link context")
    b = old["board"]
    levels = [l for l in range(1, len(b["copper"])+1) if str(l) not in b["planes"]]
    trials = event["trials"]
    n = sum(p["net"] == k for p in new["pins"])
    count = event["screen_work"] + sum(row["grid"] + row.get("screen_work", 0) for row in trials)
    need([t["layer"] for t in trials] == levels and event["screen_work"] == n
         and all(0 < t["grid"] <= 7500 and t.get("screen_work", 0) == (n if t.get("lines") else 0)
                 for t in trials)
         and event["work"] == count == stage["cost"]
         and new["expanded"] == stage["expanded"] == old["expanded"] + count
         and y["work"] == dict(x["work"], **{k: x["work"][k]+count}), "rail link debit")

    world = Audit(old)
    via_points = [(r["net"], v["at"]) for r in old["routes"] if r["net"] != b["ground"] for v in r["vias"]]
    radius = (b["through_um"][2] + 2 * b["gap"] + b["line"]) / 2
    projected = {}
    errors = []

    def check(route, record):
        values, residual = pair_mohm(old, route)
        errors.append(residual)
        peak, mean = max(values.values()), sum(values.values()) / len(values)
        need(len(values) == record["pairs"] and abs(peak-record["peak_mohm"]) < 1e-5
             and abs(mean-record["mean_mohm"]) < 1e-5, "rail port solve")
        return values

    base = check(before, event)
    ranked = []
    for r in trials:
        if "lines" not in r:
            continue
        layer = r["layer"]
        need(all(l == layer and a != z and world.limit(LineString([a, z]), k, l) == 5
                 for a, z, l in r["lines"]), "rail link geometry")
        hits = []
        for a, z, _ in r["lines"]:
            seg = LineString([a, z])
            cut = [(net, at) for net, at in via_points if seg.distance(Point(at)) <= radius+1e-8]
            if cut:
                hits.append(dict(segment=[a, z], antipads=cut))
        projected[layer] = hits
        route = dict(before, lines=before["lines"]+r["lines"])
        trial = check(route, r)
        length = sum(rounded(math.dist(a, z)) for a, z, _ in r["lines"])
        if (max(trial.values()) < max(base.values()) - 1e-6
                and all(trial[p] <= v+1e-6 for p, v in base.items())):
            score = rounded(max(trial.values())*1e6), rounded(sum(trial.values())*1e6), length
            ranked.append((score, layer, route, trial))
    need(ranked, "rail candidates")
    _, layer, chosen, final = min(ranked, key=lambda a: a[:2])
    need(layer == event["selected"] and chosen == after, "rail selection")
    need(new["return_risk"][0] == old["return_risk"][0] + len(projected[layer]), "rail projection")
    paths = [tree_distances(new, r) for r in (before, after)]
    need(max(paths[1].values()) < max(paths[0].values())
         and all(paths[1][p] <= v + 1e-6 for p, v in paths[0].items()), "rail detour")
    slots = []
    for model in (world, Audit(new)):
        slots.append({p["id"]: model.enumerate(p["id"]) for p in new["pins"] if p["net"] in new["open"]})
    need(all(s[-1] <= slots[1][name][-1] for name, s in slots[0].items()), "rail blocked escape")
    return dict(
        rail=k, stage=stage, selected=layer, projected=projected, max_kcl_a=max(errors), pairs=len(base),
        union_um=[width_neutral(r) for r in (before, after)],
        peak_um=[max(d.items(), key=lambda a: a[1]) for d in paths],
        peak_mohm=[max(d.items(), key=lambda a: a[1]) for d in (base, final)],
        shorter=sum(paths[1][p] < v-1e-6 for p, v in paths[0].items()),
        lower=sum(final[p] < v-1e-6 for p, v in base.items()),
        centres=[hall(s)["all"]["capacity"] for s in slots],
        changes=[dict(ends=p, um=[d[p] for d in paths], mohm=[base[p], final[p]]) for p in sorted(base)],
        scope="Single non-plane rail, isothermal copper at 20 C. No package, contact, return loop or operating load.",
    )


def swap_proof(old, new, prior, now, changed):
    """Reconstruct the donor's retained face, first feasible via and both centre paths."""
    from ddr_reach_050 import Audit, hall
    from shapely import Point

    x, y = old["diagnostic"], new["diagnostic"]
    stage = y["rounds"][-1]
    events = stage["escape_swaps"]
    chosen = [r for r in events if r["accepted"]]
    need(y["rounds"][:-1] == x["rounds"] and len(chosen) == 1, "swap prefix")
    (event,) = chosen
    k, d = event["net"], event["donor"]
    geom = Audit(old)
    need(changed == [d] and set(now)-set(prior) == {k}
         and {k, d}.isdisjoint(geom.primary | geom.protected | geom.sheets)
         and k in old["open"] and d not in old["open"] and d not in new["open"],
         "swap domains")
    bill = dict(x["work"])
    for r in events:
        a, b = r["net"], r["donor"]
        tails = r.get("tails", [])
        need(a in old["open"] and b in prior and a != b
             and {a, b}.isdisjoint(geom.primary | geom.protected | geom.sheets)
             and r["donor_work"] == 1 + r.get("restore", 0)
             and r["signal_work"] == sum(r.get(s, 0) for s in ("probes", "entry", "turn"))
             + sum(t["grid"] for t in tails)
             and all(0 < t["grid"] <= 7500 for t in tails)
             and (r["accepted"] or r.get("issue")), "swap charges")
        bill[a] += r["signal_work"]
        bill[b] += r["donor_work"]
    need(bill == y["work"] and sum(bill.values()) == stage["expanded"] == new["expanded"]
         and stage["cost"] == new["expanded"]-old["expanded"], "swap ledger")

    failed = []
    scene = old
    for r in events:
        if r["accepted"]:
            scene = new
            continue
        donor = r["donor"]
        board = Audit(dict(scene, routes=[line for line in scene["routes"] if line["net"] != donor]))
        holes = [r["replacement"], r["shifted"]]
        blocked = [pt for pt in holes if board.limit(Point(pt), donor, 0) < 5]
        need(r["signal_work"] == 0 and r["donor_work"] == 1 and blocked
             and any(r["issue"] == f"E_HDI via conflict {donor} Pt({pt[0]}, {pt[1]})" for pt in blocked),
             "swap conflict")
        failed.append(dict(donor=donor, blocked=blocked))
    pin = geom.pins[event["pin"]]
    owner = geom.pins[event["owner"]]
    (far,) = [p for p in old["pins"] if p["net"] == k and p != pin]
    h, z, repl, moved, guide, site = [event[name] for name in
                                      ("launch", "exit", "replacement", "shifted", "guide", "site")]
    face, layer = owner["l"], event["layer"]
    old_d, new_d = prior[d], now[d]
    need(pin["net"] == k and owner["net"] == d and face == pin["l"]
         and pin["array"] and owner["array"] and far["array"]
         and len(old_d["vias"]) == 2 and {tuple(h), tuple(z)} == {tuple(v["at"]) for v in old_d["vias"]}
         and [v["at"] for v in new_d["vias"]] == [repl, moved]
         and [v["at"] for v in now[k]["vias"][:2]] == [h, site]
         and layer not in (1, len(geom.b["copper"]))
         and {l for a, b, l in old_d["lines"]} == {face, layer}, "swap contacts")
    pitch = geom.pitch
    lon = int(abs(z[1]-h[1]) >= abs(z[0]-h[0]))
    across = 1-lon
    sign = 1 if z[lon] > h[lon] else -1
    way = 1 if far["at"][across] > z[across] else -1
    step = max(1, pitch//16)
    need(all(pin["at"][i]+owner["at"][i] == 2*h[i]
             and abs(pin["at"][i]-owner["at"][i]) == pitch for i in (0, 1))
         and repl[lon] == h[lon] and repl[across]+h[across] == 2*owner["at"][across]
         and moved[across] == z[across] == guide[across]
         and guide[lon]-z[lon] == z[lon]-moved[lon] == sign*(pitch//4)
         and site[lon] == z[lon] and 0 < event["probes"] <= 64
         and site[across]-z[across] == event["probes"]*step*way, "swap placement")
    kept = [line for line in old_d["lines"] if line[-1] == face and owner["at"] not in line[:2]]
    need(any(l == face and h in (a,b) and owner["at"] in (a,b) for a,b,l in old_d["lines"])
         and [line for line in new_d["lines"] if line[-1] == face]
         == kept + [[owner["at"], repl, face], [moved, z, face]]
         and [pin["at"], h, face] in now[k]["lines"]
         and {l for a,b,l in now[k]["lines"] if guide in (a,b)} == {layer}
         and event["tails"][-1]["layer"] in [l for a,b,l in now[k]["lines"] if site in (a,b)],
         "swap preserved tail")

    # Rebuild only the copper already present at the time of the drill probes.
    routes = [r for r in old["routes"] if r["net"] != d]
    routes.append(dict(new_d, lines=[line for line in new_d["lines"] if line[-1] == face]))
    routes.append(dict(now[k], lines=[[pin["at"], h, face]], vias=now[k]["vias"][:1]))
    scratch = Audit(dict(old, routes=routes))
    probes = []
    for i in range(1, event["probes"]+1):
        pt = list(z)
        pt[across] += i*step*way
        probes.append(scratch.limit(Point(pt), k, 0))
    need(probes[-1] == 5 and 5 not in probes[:-1], "swap first drill")
    previous = measure_all(old, {d})[0]
    actual = measure_all(new, {k, d})[0]
    need(close(actual[d]["total_um"], event["donor_um"])
         and close(actual[k]["total_um"], event["length_um"]), "swap lengths")
    slots = []
    for model in (geom, Audit(new)):
        slots.append({p["id"]: model.enumerate(p["id"]) for p in new["pins"] if p["net"] in new["open"]})
    lost = {name: sorted(row[-1] - slots[1][name][-1]) for name, row in slots[0].items()
            if row[-1] - slots[1][name][-1]}
    return dict(stage=stage, donor=d, signal=k, retained=len(kept), previous=previous, actual=actual, failed=failed,
                first_clear=site, probe_ranks=probes, lost_sites=lost,
                remaining_capacity=[hall(s)["all"]["capacity"] for s in slots])


def junction_proof(old, new, prior, now, changed):
    """Verify the accepted supply fork, branch endpoints and work conservation."""
    from collections import Counter
    from ddr_aperture_052 import width_neutral

    x, y = (s["diagnostic"] for s in (old, new))
    tail = y["rounds"][-1]
    events = tail["supply_junctions"]
    (event,) = [e for e in events if e["accepted"]]
    key, rail = event["net"], event["tree"]
    need(event["accepted"] and changed == [rail] and set(now) - set(prior) == {key}
         and rail in y["domains"]["power"] and rail not in new["board"]["planes"].values(),
         "junction selection")
    (pre,) = [s for s in x["rounds"] if "remap" in s]
    (post,) = [s for s in y["rounds"] if "remap" in s]
    saved = pre["work"] - post["work"]
    need(post["tree_reserved"] == {rail: new["board"]["budget"] // 3}
         and 0 < saved <= post["tree_reserved"][rail]
         and len(pre["remap"]) == len(post["remap"]), "tree reservation")
    reduced = 0
    for a, z in zip(pre["remap"], post["remap"]):
        if a == z:
            continue
        need(a["net"] == z["net"] and len(a["trials"]) == len(z["trials"]), "tree trial")
        cuts = 0
        for u, v in zip(a["trials"], z["trials"]):
            if u == v:
                continue
            need(not u["accepted"] and not v["accepted"]
                 and u["trial"]["gap"][0] == v["trial"]["gap"][0] == rail
                 and u["trial"] == dict(v["trial"], gap=u["trial"]["gap"])
                 and u["work"] > v["work"] > 0, "tree trial")
            cuts += u["work"] - v["work"]
        need(cuts == a["work"] - z["work"], "tree trial")
        reduced += cuts
    need(reduced == saved, "tree trial")
    for a, z in zip(x["rounds"], y["rounds"][:-1], strict=True):
        if "remap" in a or a == z:
            continue
        offsets = {k: z[k]+saved for k in ("expanded", "previous_work") if k in z}
        need(a == dict(z, **offsets), "junction prefix")
    bill = Counter(x["work"])
    bill[rail] -= saved
    spent = 0
    for attempt in events:
        if attempt["accepted"]:
            continue
        n = attempt["net"]
        need(n in old["open"] and n in new["open"] and attempt["tree"] == rail
             and attempt["issue"] == "signal path"
             and attempt["work"] == 1 + attempt["signal_work"] > 1, "junction rejection")
        bill[n] += attempt["work"]
        spent += attempt["work"]
    steps = sum(row["work"] for row in event["legs"])
    fee = 1 + event["signal_work"]
    bill[key] += fee
    bill[rail] += steps
    need(all(0 < r["work"] <= 7500 for r in event["legs"])
         and 0 < event["signal_work"] <= 7500 and bill == y["work"]
         and tail["expanded"] == new["expanded"] == old["expanded"] - saved + tail["cost"]
         and tail["cost"] - spent == event["work"] == steps + fee, "junction debit")

    before, after = prior[rail], now[rail]
    holes = lambda r: {tuple(v["at"]) for v in r["vias"]}
    removed, added = holes(before) - holes(after), holes(after) - holes(before)
    need(all(attempt["released"] == event["released"] for attempt in events)
         and removed == set(map(tuple, event["released"])) and len(removed) == len(event["legs"]) >= 2
         and added == {tuple(at) for l in event["legs"] for at in l["added"]}
         and removed & holes(now[key]) and tuple(event["hub"]) in holes(before) & holes(after),
         "junction barrels")
    lines = lambda r: Counter((tuple(x), tuple(z), layer) for x, z, layer in r["lines"])
    absent, extra = lines(before) - lines(after), lines(after) - lines(before)
    def endpoints(edges):
        return {p for x, z, _ in edges for p in (x, z)}
    for via in removed:
        need(any(l == event["face"] and {a, z} == {tuple(event["hub"]), via}
                 for a, z, l in absent), "junction origin")
    ends = {tuple(row["from"]) for row in event["legs"]}
    fixed = holes(before) & holes(after)
    need(ends == (fixed & endpoints(absent)) - {tuple(event["hub"])}
         and len(ends) == len(removed) and ends <= endpoints(extra)
         and {tuple(row["to"]) for row in event["legs"]} == (fixed & endpoints(extra)) - ends,
         "junction contact")
    path = measure_all(new, {key})[0][key]
    need(close(path["total_um"], event["length_um"]) and
         event["segments_um"] == sum(rounded(math.dist(a, z)) for a, z, _ in after["lines"]),
         "junction length")
    first, last = (tree_distances(sol, run) for sol, run in ((old, before), (new, after)))
    need(first.keys() == last.keys() and len(first) > 0, "tree inventory")
    diff = {k: last[k]-v for k, v in first.items() if not close(last[k], v)}
    return dict(
        stage=tail, saved=saved, signal=key, path=path, projection=projected_span(new, key),
        rail=rail, changed_holes=dict(removed=sorted(removed), added=sorted(added)),
        union_trace_um=[width_neutral(r) for r in (before, after)],
        pin_pairs=len(first), longer=sum(v > 0 for v in diff.values()),
        shorter=sum(v < 0 for v in diff.values()), unchanged=len(first)-len(diff),
        maximum=[max(tab.items(), key=lambda item: item[1]) for tab in (first, last)],
        delta_um=[dict(ends=k, old=first[k], new=last[k], delta=v) for k, v in sorted(diff.items())],
        scope="Merged line centres and layer spans only. No resistance, current, delay or temperature result.",
    )


def enclosed_face(sol, routes, pin_id):
    """Audit a trace centre on one face, with no new drills or changes to obstacles."""
    from ddr_reach_050 import Audit
    from shapely import Point, box, get_parts, union_all

    g = Audit(dict(sol, routes=routes))
    bare = routes[-1]
    k = bare["net"]
    pin = g.pins[pin_id]
    p, layer = Point(pin["at"]), pin["l"]
    joints = {(*at, l) for a, z, l in bare["lines"] for at in (a, z)}
    pending = [u["id"] for u in sol["pins"] if u["net"] == k and (*u["at"], u["l"]) not in joints]
    need(pending == [pin_id] and pin["array"] and layer in (1, len(g.b["copper"])), "enclosure pin")
    tips = {(x, y) for x, y, l in joints if l == layer} | {tuple(v["at"]) for v in bare["vias"]}
    # Use an inscribed polygon for each open offset, slightly shrinking even
    # straight edges so that a legal tangency is never counted as a barrier.
    h = g.b["grid"]
    frame = box(p.x-32*h, p.y-32*h, p.x+32*h, p.y+32*h)
    obstacles = [(shape, r+g.gap+g.line/2) for shape, r, l, net, _, kind in g.entries
                 if l in (0, layer) and kind in ("size", "track", "via") and net != k
                 and frame.distance(shape) <= r+g.gap+g.line/2]
    free = frame.difference(union_all([s.buffer(d-1e-6, quad_segs=32) for s, d in obstacles]))
    pockets = [zone for zone in get_parts(free) if zone.contains(p)]
    need(len(pockets) == 1 and pockets[0].disjoint(frame.boundary)
         and tips and all(pockets[0].disjoint(Point(t)) for t in tips), "enclosure not isolated")

    # Recover the discrete debit separately, allowing a crossing unless one
    # convex obstacle covers a whole edge. The continuous test above never
    # depends on the grid expansion or its count.
    region = {tuple(pin["at"])}
    stack = list(region)
    while stack:
        x, y = stack.pop()
        cell = box(x-h, y-h, x+h, y+h)
        need(frame.contains(cell) and len(region) <= 128 and
             not any(abs(x-u) <= h and abs(y-v) <= h for u, v in tips), "enclosure grid")
        corners = list(cell.exterior.coords)
        for a, z in zip(corners, corners[1:]):
            nxt = (a[0]+z[0]-x, a[1]+z[1]-y)
            if nxt in region:
                continue
            start, stop = Point(a), Point(z)
            if not any(s.distance(start) < d-1e-8 and s.distance(stop) < d-1e-8 for s, d in obstacles):
                region.add(nxt)
                stack.append(nxt)
    return dict(layer=layer, cells=len(region), cell_um=2*h, tips=len(tips),
                free_area_um2=round(pockets[0].area, 2))


def remote_access(old, new, prior, now, changed):
    """Reconstruct the retained sections, the clipped plane and the remote drill window."""
    from ddr_reach_050 import Audit, separation
    from shapely import Point
    import networkx as nx

    x, y = old["diagnostic"], new["diagnostic"]
    stage = y["rounds"][-1]
    events = stage["access_windows"]
    chosen = [e for e in events if e["accepted"]]
    need(y["rounds"][:-1] == x["rounds"] and len(chosen) == 1, "window prefix")
    event = chosen[0]
    k, d = event["net"], event["donor"]
    g = Audit(old)
    protected = g.primary | g.protected | g.sheets
    need(set(changed) == {d, g.b["ground"]} and set(now)-set(prior) == {k}
         and {k, d}.isdisjoint(protected) and d in prior and k in old["open"], "window domains")
    bill = dict(x["work"])
    for e in events:
        a, donor = e["net"], e["donor"]
        need(a in old["open"] and donor in prior and {a, donor}.isdisjoint(protected)
             and set(e["charges"]) <= {a, donor} | g.sheets
             and all(cost > 0 for cost in e["charges"].values())
             and all(t.get("accepted") or t.get("issue") for t in e["attempts"])
             and sum(bool(t.get("accepted")) for t in e["attempts"]) == int(e["accepted"]),
             "window charges")
        for name, cost in e["charges"].items():
            bill[name] += cost
    need(bill == y["work"] and stage["expanded"] == new["expanded"]
         and stage["cost"] == new["expanded"]-old["expanded"], "window ledger")
    trial = event["attempts"][-1]
    probes = trial["windows"]
    paid = sum(t["face"] + sum(z["cost"] for z in t["links"]) for t in probes)
    need(trial.get("accepted") and event["charges"][k] == 1 + trial["probes"] + paid
         and trial["restore"] > 0 and trial["restore"] < event["charges"][d], "window search")
    pin, owner = g.pins[event["pin"]], g.pins[event["owner"]]
    (far,) = [p for p in new["pins"] if p["net"] == k and p != pin]
    entry, exit_at, back = (event[n] for n in ("entry", "exit", "back"))
    kept = [v for v in prior[d]["vias"] if v["at"] not in (entry, exit_at)]
    need(pin["net"] == k and owner["net"] == d and pin["l"] == owner["l"]
         and [v["at"] for v in now[k]["vias"][:2]] == [entry, exit_at]
         and all(v in prior[d]["vias"] for v in now[k]["vias"][:2])
         and now[d]["vias"][:-1] == kept and back in [v["at"] for v in kept]
         and now[d]["vias"][-1]["at"] == trial["site"], "window barrels")

    def walk(lines, start, end):
        graph = nx.Graph()
        graph.add_edges_from((tuple(x), tuple(z)) for x, z, _ in lines)
        return bool(lines) and tuple(start) in graph and tuple(end) in graph and nx.has_path(
            graph, tuple(start), tuple(end))

    shared = [e for e in prior[d]["lines"] if e in now[k]["lines"]]
    escape = event["launch"]
    need(len({l for _, _, l in shared}) == 1 and walk(shared, entry, exit_at)
         and walk(escape, pin["at"], entry) and walk(trial["escape"], owner["at"], trial["site"])
         and all(e in now[k]["lines"] for e in escape)
         and all(e in now[d]["lines"] for e in trial["escape"])
         and walk([e for e in now[d]["lines"] if e[-1] == event["layer"]], trial["site"], back)
         and all(e in now[d]["lines"] for e in prior[d]["lines"]
                 if e[-1] not in (event["layer"], shared[0][2]) and owner["at"] not in e[:2]),
         "window sections")
    previous, actual = measure_all(old, {d})[0], measure_all(new, {k, d})[0]
    need(close(actual[d]["total_um"], trial["donor_um"]) and close(actual[k]["total_um"], trial["length_um"]),
         "window lengths")

    plane = g.b["ground"]
    both = [p for p in old["pins"] if p["net"] == plane]
    ground = [plane_distances(routes[plane], both) for routes in (prior, now)]
    joints = {(*xy, l) for a, z, l in prior[plane]["lines"] if [a, z, l] in now[plane]["lines"]
              for xy in (a, z)}
    loose = [p["id"] for p in both if (*p["at"], p["l"]) not in joints]
    need(len(trial["repairs"]) == 1 and trial["repairs"][0]["net"] == plane
         and loose == trial["repairs"][0]["pins"] and loose
         and trial["repairs"][0]["cost"] + len(event["attempts"]) == event["charges"][plane]
         and prior[plane]["vias"] == now[plane]["vias"], "window ground")

    # Remove just the remote tail. Check every preceding drill against
    # actual pad, mask, barrel and track clearances in that intermediate state.
    stem = dict(now[k], lines=escape + shared, vias=now[k]["vias"][:2])
    world = Audit(dict(new, routes=[r for r in new["routes"] if r["net"] != k] + [stem]))
    holes = {tuple(at.coords[0]) for at, _, _, _, _, kind in world.entries if kind == "via"}
    sep, pitch = separation(world), world.pitch
    half = pitch // 2
    offset = math.ceil(math.sqrt(sep**2 - half**2))
    radius = 2 * radius_by_net(old)[k]
    sites = set()
    for x0, y0 in holes:
        for sign in (-1, 1):
            if (x0+pitch, y0) in holes:
                sites.add((x0+half, y0+sign*offset))
            if (x0, y0+pitch) in holes:
                sites.add((x0+sign*offset, y0+half))
    sites = sorted((math.dist(far["at"], s), s) for s in sites if math.dist(far["at"], s) <= radius)
    valid = [(i, list(pt)) for i, (_, pt) in enumerate(sites, 1) if world.limit(Point(pt), k, 0) == 5]
    chosen_site = now[k]["vias"][-1]["at"]
    item = probes[0]
    need(valid and [(p["probe"], p.get("first", p["site"])) for p in probes] == valid[:1]
         and item["site"] == chosen_site
         and walk([e for e in now[k]["lines"] if e[-1] == far["l"]], far["at"], chosen_site)
         and walk([e for e in now[k]["lines"] if e[-1] == item["links"][-1]["layer"]], exit_at, chosen_site),
         "window placement")
    original = valid[0][1]
    adjacent = sorted(holes, key=lambda xy: math.dist(xy, original))[:2]
    median = [(a+b)/2 for a, b in zip(*adjacent)]
    normal = [(a-b)/offset for a, b in zip(original, median)]
    need(math.dist(*adjacent) == pitch and sorted(map(abs, normal)) == [0, 1], "window axis")

    def along(i):
        return [x+i*d for x, d in zip(original, normal)]

    usable = []
    for i in range(33):
        pt = along(i)
        if math.dist(far["at"], pt) > radius or world.limit(Point(pt), k, 0) != 5:
            break
        usable.append(pt)
    if "first" in item:
        need(item["axis"] == normal and item["span_um"] == len(usable)-1
             and chosen_site == usable[len(usable)//2] and trial["probes"] == item["probe"]+min(len(usable), 32),
             "window midpoint")
    else:
        need(chosen_site == original and trial["probes"] == item["probe"], "window tangent")
    nearest = sorted(math.dist(chosen_site, pt) for pt in holes)[:2]
    need(nearest[0] == nearest[1] and sep <= nearest[0] and sep <= math.dist(original, adjacent[0]) < sep+1,
         "window spacing")
    return dict(signal=k, donor=d, stage=stage, previous=previous, actual=actual,
                pitch_um=pitch, offset_um=offset, separation_um=sep, observed_um=nearest,
                candidates=len(sites), legal=valid, usable=usable, ground_pins=len(both), detached=loose,
                max_plane_um=[max(a.values()) for a in ground], total_plane_um=[sum(a.values()) for a in ground])


def enclosure_proof(old, new, root):
    """A debit reduction is admissible only on identical copper and matched failed proposals."""
    from common_024 import read

    archive = read(root / "output/bus-study/enclose-scenes.json")
    pool = {digest(r): r for r in old["routes"]}
    pool.update(archive["routes"])
    scenes = archive["scenes"]
    saved = old["expanded"] - new["expanded"]
    x, y = old["diagnostic"], new["diagnostic"]
    need(saved > 0 and archive["revision"] == old["revision"] and
         new == dict(old, expanded=new["expanded"], diagnostic=y,
                     reports=[dict(r, expanded=new["expanded"]) for r in old["reports"]])
         and y == dict(x, remaining=x["remaining"]+saved, work=y["work"], rounds=y["rounds"]),
         "enclosure scope")
    (idx,) = [i for i, row in enumerate(x["rounds"]) if "augment" in row]
    before, after = (diag["rounds"][idx] for diag in (x, y))
    need(x["rounds"][:idx] == y["rounds"][:idx] and before["cost"]-after["cost"] == saved
         and len(before["augment"]) == len(after["augment"]), "enclosure prefix")
    ledger = dict(x["work"])
    proofs, extra = {}, []
    for a, b in zip(before["augment"], after["augment"]):
        need(b == dict(a, trials=b["trials"], work=b["work"]) and len(a["trials"]) == len(b["trials"]),
             "enclosure trial")
        for prev, step in zip(a["trials"], b["trials"]):
            k = step["net"]
            delta = prev["cost"] - step["cost"]
            ledger[k] -= delta
            if "enclosure" not in step:
                need(step == dict(prev, cost=step["cost"]) and delta <= 0, "unexplained saving")
                if delta:
                    extra.append(dict(net=k, cost=-delta))
                continue
            check = step["enclosure"]
            h = check["snapshot"]
            need(h in scenes and h not in proofs and not b["accepted"] and prev["provisional"]
                 and step == dict(prev, cost=step["cost"], enclosure=check)
                 and prev["missing"] == [check["pin"]], "enclosure event")
            trace = scenes[h]
            routes = [pool[v] for v in trace["refs"]]
            need(digest([routes[:-1], routes[-1]]) == h and trace["plane"] == k == routes[-1]["net"]
                 and trace["signal"] == b["net"] and any(r["net"] == b["net"] for r in routes[:-1]),
                 "enclosure snapshot")
            zone = enclosed_face(old, routes, check["pin"])
            need(check["closed"] is True and all(check[f] == zone[f] for f in ("layer", "cells", "cell_um"))
                 and 0 < trace["before_cover"] == step["cost"]-zone["cells"] and delta > 0, "enclosure debit")
            proofs[h] = dict(target=b["net"], plane=k, pin=check["pin"], before=prev["cost"],
                             after=step["cost"], saved=delta, **zone)
    need(proofs.keys() == scenes.keys() and ledger == y["work"], "enclosure ledger")
    def transfer(diag):
        row = diag["rounds"][idx+1]
        # Unsuccessful independent probes can trade places as the budget changes.
        return dict(row, transfer=sorted(row["transfer"], key=lambda t: (t["net"], t["plane"])))
    need(transfer(x) == transfer(y) and
         y["rounds"][idx+2:] == [dict(r, expanded=r["expanded"]-saved) for r in x["rounds"][idx+2:]],
         "enclosure suffix")
    return dict(saved=saved, probes=proofs, extra=extra,
                scope="Fixed copper, one face, fixed tip set. No new holes. No claim about other escapes.")


def retry_proof(old, new, root, ranks, required):
    """Reconcile the skipped trials against the previous build's phase counters."""
    from collections import Counter
    from common_024 import read

    archive = read(root / "output/bus-study/retry-ledger.json")
    x, y = old["diagnostic"], new["diagnostic"]
    saved = old["expanded"] - new["expanded"]
    need(saved > 0 and archive["revision"] == old["revision"] and archive["diagnostic"] == digest(x)
         and new == dict(old, expanded=new["expanded"], diagnostic=y,
                         reports=[dict(r, expanded=new["expanded"]) for r in old["reports"]])
         and y == dict(x, remaining=x["remaining"]+saved, work=y["work"], rounds=y["rounds"]),
         "retry scope")
    prior, now = x["rounds"], y["rounds"]
    i = next(j for j, row in enumerate(prior) if "victims" in row)
    skip = now[i]
    lost = set(skip["unavailable_trunks"])
    balance = Counter(archive["balance"])
    gaps = set(prior[i-1]["before"])
    need(now[:i] == prior[:i] and not prior[i-1]["adopted"] and skip["round"] == 1
         and skip["remaining"] == prior[i-1]["before"] and gaps <= ranks.keys()
         and lost == required.intersection(skip["victims"]) and lost and gaps.isdisjoint(required)
         and skip["victims"] == prior[i]["victims"]
         and skip["expanded"] == prior[i-1]["expanded"] == balance.total(),
         "retry prefix")
    pins = {p["id"]: p["net"] for p in old["pins"]}
    need(all(pins.get(pin) == k for k, pin in skip["unavailable_trunks"].items()), "retry owner")
    budget = old["board"]["budget"]
    held = {k: balance[k] for k in ranks.keys()-gaps if budget <= 2*balance[k] < 2*budget}
    need(held and skip["sheltered"] == held, "retry shelter")
    trials = archive["retry"]
    need(len(trials) == 4, "retry archive")
    ledger = Counter(x["work"])
    for j, charges in enumerate(trials, start=i):
        row = prior[j]
        balance.update(charges)
        need(not row["adopted"] and lost <= set(row["victims"]) and lost <= set(row["remaining"])
             and charges.keys().isdisjoint(lost) and min(charges.values()) > 0
             and row["expanded"] == balance.total() and max(balance.values()) <= budget, "retry archive")
        ledger.subtract(charges)

    a, b = prior[i+len(trials):], now[i+1:]
    need(len(a) == len(b) and a[1] == b[1] and a[2].get("relaunch")
         and [(t["net"], t["accepted"]) for t in a[0]["augment"]]
         == [(t["net"], t["accepted"]) for t in b[0]["augment"]], "retry decisions")
    savings = {"trunks": balance.total()-skip["expanded"]}
    for j, (before, after) in enumerate(zip(a, b, strict=True)):
        if not j:
            key = "augment"
            def items(r):
                return [(s["net"], s["cost"]) for t in r[key] for s in t["trials"]]
            need(held.keys().isdisjoint(k for k, _ in items(after)), "retry shelter")
        elif "direct_access" in before:
            key = "direct_access"
            def items(r):
                return [(s["net"], s["expanded"]) for s in r[key]]
            need(all(not s["connected"] for s in after[key]) and
                 [s["net"] for s in before[key]] == [s["net"] for s in after[key]], "retry direct")
        elif "access_windows" in before:
            key = "access_windows"
            def items(r):
                return [pair for e in r[key] for pair in e["charges"].items()]
            need([e for e in after[key] if e["donor"] not in held] == before[key]
                 and all(not e["accepted"] and not e["attempts"] for e in after[key] if e["donor"] in held),
                 "retry windows")
        else:
            need(after == dict(before, expanded=before["expanded"]-sum(savings.values())) if "expanded" in before
                 else after == before, "retry suffix")
            continue
        for r, sign in [(before, -1), (after, 1)]:
            bill = items(r)
            need(sum(w for k, w in bill) == r["cost"] and all(w >= 0 for k, w in bill), "retry debit")
            for k, cost in bill:
                ledger[k] += sign * cost
        savings[key] = before["cost"] - after["cost"]
        if "expanded" in before:
            need(after["expanded"] == before["expanded"]-sum(savings.values()), "retry suffix")
    need(sum(savings.values()) == saved and ledger == y["work"], "retry ledger")
    return dict(saved=saved, stages=savings, skipped=skip, previous_attempts=len(trials),
                balance_after={k: budget-ledger[k] for k in held},
                scope="Verifies previous failed trees, owners, stage totals and per-net deltas. "
                      "Availability of internal fanouts is reported by the solver.")


def power_delta(old, new, before, after):
    prev, r0 = pair_mohm(old, before)
    nxt, r1 = pair_mohm(new, after)
    need(prev.keys() == nxt.keys(), "stitch power terminals")
    delta = {p: nxt[p]-v for p, v in prev.items()}
    return dict(pairs=len(prev), increased=sum(v > 1e-7 for v in delta.values()),
                before_max_mohm=round(max(prev.values()), 6),
                after_max_mohm=round(max(nxt.values()), 6),
                worst_delta_mohm=round(max(delta.values()), 6),
                residual_below_1e_7=max(r0, r1) < 1e-7)


def stitch_proof(old, new, prior, now, changed):
    """Rebuild first-hole ownership and the translated timing section from the two copper graphs."""

    board = new["board"]
    x, y = old["diagnostic"], new["diagnostic"]
    before, after = x["rounds"], y["rounds"]
    stage = after[-1]
    events = stage["stitch_exchange"]
    need(len(events) == 1 and events[0]["accepted"] and len(after) == 1+len(before), "stitch commit")
    e = events[0]
    target = e["net"]
    pins = {p["id"]: p for p in new["pins"]}
    ground = board["ground"]
    protected = {k for c in board["coupled"] for k in c["nets"]}
    timed = {k for a, z, _ in board["pairs"] for k in (a, z)}
    supplies = set(x["domains"]["power"] + x["domains"]["references"])
    row = e["row"]
    pull = e["pull"]
    source = e["pin"]
    need(row and all(i in pins and pins[i]["array"] for i in row+[source, pull])
         and pins[source]["net"] == target and now.keys()-prior.keys() == {target}, "stitch terminals")
    signals = [pins[i]["net"] for i in row+[pull]]
    (slide,) = e["slides"]
    k = slide["net"]
    moved = set(signals+[target])
    need(len(moved) == len(row)+2 and not moved & (protected | supplies | timed)
         and k in timed-protected and not set(e["patches"]) & (protected | timed)
         and (moved | set(e["patches"]) | {ground, k}) == set(changed) | {target}
         and set(changed) & timed == {k} and len(set(e["patches"])) == len(e["patches"]),
         "stitch domains")

    def holes(runs, net):
        return {tuple(v["at"]) for v in runs[net]["vias"]}

    def touches(net, pin, site, runs):
        p = pins[pin]
        return any(l == p["l"] and {tuple(p["at"]), site} == {tuple(a), tuple(z)}
                   for a, z, l in runs[net]["lines"])

    old_gnd, new_gnd = map(tuple, e["return"])
    cursor = tuple(e["entry"])
    line = [cursor]
    need(holes(now, target) == {cursor, tuple(e["far"])} and len(now[target]["vias"]) == 2
         and touches(target, source, cursor, now), "stitch endpoint")
    for pin, net in zip(row+[pull], signals, strict=True):
        out = holes(prior, net) - holes(now, net)
        take = holes(now, net) - holes(prior, net)
        if pin == pull:
            need(out == {new_gnd} and line[-1] == old_gnd, "stitch pull")
            cursor = new_gnd
        need(out == {cursor} and len(take) == 1 and touches(net, pin, next(iter(take)), now),
             "stitch chain")
        if pin == pull:
            short = next(iter(take))
            need(touches(net, pin, short, prior) and
                 any(l == pins[pin]["l"] and {tuple(a), tuple(z)} == {short, cursor}
                     for a, z, l in prior[net]["lines"]), "stitch pull")
        else:
            need(touches(net, pin, cursor, prior), "stitch chain")
            cursor = next(iter(take))
            line.append(cursor)
    steps = {tuple(y-x for x, y in zip(a, z)) for a, z in zip(line, line[1:])}
    pitch = board["coupled"][0]["via_pitch_um"]
    need(len(steps) == 1 and sorted(map(abs, next(iter(steps)))) == [0, pitch]
         and all(holes(prior, net) == holes(now, net) for net in e["patches"]), "stitch pitch")
    need(prior[ground]["lines"] == now[ground]["lines"]
         and holes(prior, ground)-holes(now, ground) == {old_gnd}
         and holes(now, ground)-holes(prior, ground) == {new_gnd}, "stitch ground")
    returns = []
    for spec in board["coupled"]:
        for a, z in zip(*(now[n]["vias"] for n in spec["nets"]), strict=True):
            def distance(site):
                return max(math.dist(site, v["at"]) for v in (a, z))
            if distance(old_gnd) <= spec["stitch"]:
                need(distance(new_gnd) <= spec["stitch"], "stitch radius")
                returns.append(dict(pair=spec["nets"], before_um=distance(old_gnd),
                                    after_um=distance(new_gnd), limit_um=spec["stitch"]))
    power_pins = [p for p in new["pins"] if p["net"] == ground]
    planes = [plane_distances(r[ground], power_pins) for r in (prior, now)]
    need(returns and planes[0] == planes[1] and len(planes[1]) == len(power_pins), "stitch return")

    pos = slide["index"]
    lines = prior[k]["lines"]
    shifted = now[k]["lines"]
    sections = [r[pos:pos+5] for r in (lines, shifted)]
    need(0 <= pos <= len(lines)-5 and prior[k] == dict(now[k], lines=lines)
         and lines[:pos] == shifted[:pos] and lines[pos+5:] == shifted[pos+5:]
         and all(len(r) == 5 and all(a[1] == z[0] for a, z in zip(r, r[1:])) for r in sections),
         "stitch timing section")
    delta = {tuple(y-x for x, y in zip(a[1], z[1])) for a, z in zip(*sections)}
    # The outer end of the fifth segment must stay put.
    shifts = [tuple(y-x for x, y in zip(a[1], z[1])) for a, z in zip(*sections)]
    a, z = sections
    need(a[0][0] == z[0][0] and shifts[-1] == (0, 0) and len(delta) == 2
         and shifts[:4] == [shifts[0]]*4 and 0 in shifts[0]
         and max(map(abs, shifts[0])) in (pitch, 2*pitch)
         and {l for r in sections for _, _, l in r} == {slide["lane"][2]}
         and slide["lane"] in now[signals[-2]]["lines"]
         and tree_distances(old, prior[k]) == tree_distances(new, now[k]), "stitch translation")
    paths = {}
    for net in sorted(moved | set(e["patches"])):
        prev = tree_distances(old, prior[net]) if net in prior else {}
        nxt = tree_distances(new, now[net])
        paths[net] = dict(pairs=len(nxt), longest_um=max(nxt.values()),
                          worst_delta_um=max((nxt[p]-w for p, w in prev.items()), default=None))
    resistance = {}
    for net in sorted(set(e["patches"]) & supplies):
        resistance[net] = power_delta(old, new, prior[net], now[net])
    ledger = stitch_debit(old, new, changed, target)
    return dict(added=target, row=line, pull_to=short, ground_terminals=len(power_pins),
                nominal_resistance=resistance,
                returns=returns, translated=k, shift_um=shifts[0], paths=paths, **ledger)


def stitch_debit(old, new, changed, target):
    from collections import Counter

    x, y = old["diagnostic"], new["diagnostic"]
    before = x["rounds"]
    after, stage = y["rounds"][:-1], y["rounds"][-1]
    (i,) = [j for j, r in enumerate(before) if "remap" in r]
    a, b = before[i], after[i]
    kept = b["repair_reserved"]
    need(len(kept) == 1 and set(kept) <= set(x["domains"]["power"])-set(x["domains"]["planes"])
         and all(w == old["board"]["budget"]//32 for w in kept.values())
         and a["tree_reserved"] == b["tree_reserved"] and not kept.keys() & a["tree_reserved"].keys()
         and len(a["remap"]) == len(b["remap"]), "stitch reserve")
    savings = Counter()
    for prev, current in zip(a["remap"], b["remap"], strict=True):
        need(prev["net"] == current["net"] and len(prev["trials"]) == len(current["trials"]),
             "stitch remap")
        delta = 0
        for p, q in zip(prev["trials"], current["trials"]):
            if p == q:
                continue
            group = set(p["trial"]["group"])
            need(group == kept.keys() and not p["accepted"] and not q["accepted"]
                 and p["trial"]["at"] == q["trial"]["at"] and group == set(q["trial"]["group"])
                 and 0 < q["work"] <= p["work"], "stitch remap")
            delta += p["work"] - q["work"]
            savings[next(iter(group))] += p["work"] - q["work"]
        need(prev["work"]-current["work"] == delta, "stitch remap")
    saved = savings.total()
    need(savings == kept and a["work"]-b["work"] == saved, "stitch reserve")
    for j, r in enumerate(before):
        if j == i:
            continue
        expected = dict(r)
        if j > i:
            for key in ("expanded", "previous_work"):
                if key in r:
                    expected[key] -= saved
            if "relaunch" in r:
                expected["held"] = r["held"] | kept
        need(after[j] == expected, "stitch prefix")
    e = stage["stitch_exchange"][0]
    charges = stage["charges"]
    need(charges.keys() == set(changed) | {target} and min(charges.values()) > 0
         and stage["cost"] == sum(charges.values()) == new["expanded"]-old["expanded"]+saved
         and stage["expanded"] == new["expanded"] and e["direct"]["issue"]
         and 0 < e["direct"]["cost"] < stage["cost"] and e["slides"][0]["issue"] is None
         and 0 < e["slides"][0]["cost"] <= stage["cost"]-e["direct"]["cost"], "stitch cost")
    bill = Counter(x["work"])
    bill.subtract(savings)
    bill.update(charges)
    need(bill == y["work"], "stitch ledger")
    return dict(reserved=kept, charges=charges, added_work=stage["cost"]-saved)


def check_pivot_pair(sol, spec, routes):
    """Rebuild the trunk between the two named pins and merge adjacent intervals at the specified pitch."""
    import networkx as nx
    from shapely import LineString, union_all

    board = sol["board"]
    pair = spec["nets"]
    summary, = [c for c in sol["coupled"] if c["nets"] == pair]
    lengths, totals, lines = [], [], []
    for key, ends in zip(pair, zip(*spec["pins"], strict=True), strict=True):
        route = routes[key]
        graph, pins = tree_graph(sol, route)
        path = nx.shortest_path(graph, pins[ends[0]], pins[ends[1]], weight="weight")
        planar = [(p, q) for p, q in zip(path, path[1:]) if p[2] == q[2]]
        lines.append(planar)
        trace = sum(rounded(math.dist(p, q)) for p, q in planar)
        depth = sum(board["dielectric"]) + sum(board["copper"])
        lengths.append(trace + depth * len(route["vias"]))
        totals.append(sum(rounded(math.dist(a, z)) for a, z, _ in route["lines"]))
        need(all(p[2] in (1, len(board["copper"])) for p, _ in planar)
             and len(route["vias"]) == spec["transitions"] == summary["paired_transitions"],
             "pivot pair layers")
    need(lengths == summary["length_um"] and abs(lengths[0]-lengths[1]) == summary["skew_um"] <= spec["skew"]
         and min(lengths) >= spec["min_length"], "pivot pair length")

    def coupled(source, peer):
        # Keep the kernel's total separate from the longest uninterrupted
        # planar gap. Stop the latter at each barrel, but not at a bend.
        parts = defaultdict(list)
        longest = run = 0
        previous = None
        for a, z in source:
            if a != previous:
                run = 0
            previous = z
            intervals = []
            for axis in (0, 1):
                if a[axis] != z[axis]:
                    continue
                side = 1-axis
                for p, q in peer:
                    if p[2] != a[2] or p[axis] != q[axis] or abs(p[axis]-a[axis]) != spec["pitch"]:
                        continue
                    lo = max(min(p[side], q[side]), min(a[side], z[side]))
                    hi = min(max(p[side], q[side]), max(a[side], z[side]))
                    if hi > lo:
                        parts[axis, a[2]].append(LineString([(lo, a[axis]), (hi, a[axis])]))
                        intervals.append(sorted((abs(lo-a[side]), abs(hi-a[side]))))
            cursor = 0
            for left, right in sorted(intervals):
                if right > cursor:
                    longest = max(longest, run + max(0, left-cursor))
                    cursor, run = right, 0
            run += math.dist(a, z) - cursor
            longest = max(longest, run)
        # Only co-linear pieces on the same axis and layer may overlap.
        return int(sum(union_all(group).length for group in parts.values())), longest

    metrics = [coupled(*lines), coupled(*reversed(lines))]
    overlap = min(n for n, _ in metrics)
    span = max(lengths) - spec["transitions"] * depth - overlap
    need(overlap == summary["coupled_um"] and summary["uncoupled_max_um"] == span <= spec["free"]
         and summary["pitch_um"] == spec["pitch"], "pivot pair coupling")
    ground = routes[board["ground"]]["vias"]
    distances = []
    for first, second in zip(*(routes[n]["vias"] for n in pair), strict=True):
        need(math.dist(first["at"], second["at"]) == spec["via_pitch_um"]
             and first["first"] == second["first"] == 1
             and first["last"] == second["last"] == len(board["copper"])
             and (first["tool"], first["land"]) == (second["tool"], second["land"]), "pivot via pitch")
        valid = [v for v in ground if v["first"] <= first["first"] and v["last"] >= first["last"]]
        need(valid, "pivot return depth")
        radius = min(max(math.dist(v["at"], h["at"]) for h in (first, second)) for v in valid)
        need(radius <= spec["stitch"], "pivot return")
        distances.append(radius)
    return dict(length_um=lengths, planar_with_stubs_um=totals, coupled_um=overlap,
                uncoupled_max_um=span, longest_planar_gap_um=[v for _, v in metrics],
                return_um=distances, limit_um=spec["stitch"])


def pivot_proof(old, new, prior, now, changed):
    """Compare all old barrels with the committed endpoint, pair, free transition and shifted gate."""
    x, y = old["diagnostic"], new["diagnostic"]
    stage = y["rounds"][-1]
    need(y["rounds"][:-1] == x["rounds"], "pivot prefix")
    events = stage["pair_pivot"]
    need(len(events) == 1 and events[0]["accepted"] and events[0]["entrance"]
         and events[0]["joined"] == 5, "pivot commit")
    e = events[0]
    key, gate, pair = e["net"], e["gate"], e["pair"]
    affected = set(changed) | {key}
    power = set(y["domains"]["power"] + y["domains"]["references"])
    locked = {k for c in old["board"]["coupled"] for k in c["nets"]}
    need(affected.isdisjoint(power) and locked & affected == set(pair)
         and {e["peer"], e["via_owner"], e["face_owner"], gate["via"], *gate["owners"]} <= set(changed)
         and now.keys()-prior.keys() == {key}, "pivot owners")
    pins = [p for p in new["pins"] if p["net"] == key]
    entry, corner, exit_ = map(tuple, e["near"])
    far, reuse = map(tuple, e["exit"])

    def holes(wire):
        return {tuple(v["at"]) for v in wire["vias"]}

    def replaced(name, before, after):
        a, z = holes(prior[name]), holes(now[name])
        need(a-z == {before} and z-a == {after}, "pivot barrel exchange")

    need(len(pins) == 2 and holes(now[key]) == {entry, far}
         and sum(p["id"] == e["pin"] for p in pins) == 1
         and all(any({tuple(a), tuple(z)} == {tuple(p["at"]), entry if p["id"] == e["pin"] else far}
                     and l == p["l"] for a, z, l in now[key]["lines"]) for p in pins), "pivot endpoints")
    replaced(pair[0], entry, corner)
    replaced(pair[1], corner, exit_)
    need(sum((a-b)*(z-b) for a, b, z in zip(entry, corner, exit_, strict=True)) == 0, "pivot angle")
    replaced(e["via_owner"], far, reuse)
    post = gate["via"]
    replaced(post, tuple(gate["old"]), tuple(gate["new"]))
    need(gate["layer"] in {l for _, _, l in now[key]["lines"]}
         and all(any(l == gate["layer"] for _, _, l in now[n]["lines"])
                 for n in [post, e["peer"], *gate["owners"]]), "pivot gate")
    face = e["face_owner"]
    need(holes(prior[face])-holes(now[face]) == {reuse} and not holes(now[face])-holes(prior[face])
         and {l for a, z, l in prior[face]["lines"] if reuse in (tuple(a), tuple(z))} == {pins[0]["l"]}
         and all(now[n]["vias"] == prior[n]["vias"]
                 for n in set(changed)-{*pair, post, face, e["via_owner"]}), "pivot recycled barrel")
    spec, = [c for c in old["board"]["coupled"] if set(c["nets"]) == set(pair)]
    a, z = [check_pivot_pair(s, spec, r) for s, r in ((old, prior), (new, now))]
    need(a["length_um"] == z["length_um"] and a["planar_with_stubs_um"] == z["planar_with_stubs_um"]
         == e["matched_copper_um"] and all(all(close(length, tree_distances(new, now[n])[ends])
                                for ends, length in tree_distances(old, prior[n]).items()) for n in pair), "pivot match")
    expected = [dict(r, coupled_um=z["coupled_um"], uncoupled_max_um=z["uncoupled_max_um"])
                if r["nets"] == spec["nets"] else r for r in old["coupled"]]
    need(expected == new["coupled"], "pivot other pair fields")
    paths, _ = measure_all(new, affected-set(pair))
    for n, info in paths.items():
        actual, = tree_distances(new, now[n]).values()
        need(close(actual, info["total_um"]), "pivot shortcut")
    return_projection(new)
    debit = stage["charges"]
    need(stage["expanded"] == new["expanded"] == old["expanded"] + stage["cost"]
         and stage["cost"] == sum(debit.values()) and all(type(v) is int and v > 0 for v in debit.values())
         and set(debit) == affected, "pivot charges")
    need(y["work"] == {k: n+debit.get(k, 0) for k, n in x["work"].items()}, "pivot ledger")
    return dict(pair=pair, before=a, after=z, added=key, changed=sorted(affected),
                gate_shift_um=math.dist(gate["old"], gate["new"]), charges=debit, paths=paths)


def fanout_proof(old, new, prior, now, changed):
    """Replay all ownership changes from the prior copper and the committed terminals."""
    x, y = old["diagnostic"], new["diagnostic"]
    stage = y["rounds"][-1]
    need(y["rounds"][:-1] == x["rounds"], "fanout prefix")
    wins = [e for e in stage["fanout_exchange"] if e["accepted"]]
    need(len(wins) == 1, "fanout commit")
    e = wins[0]
    pins = {p["id"]: p for p in new["pins"]}
    key, matched = e["net"], e["matched"]
    power, owner, pull, left, right = [pins[k]["net"] for k in
                                      [e["supply"], e["entry"], e["surface"], *e["row"]]]
    ground = new["board"]["ground"]
    need(set(changed) == {power, owner, pull, left, right, ground, matched}
         and len({pull, left, right}) == 3 and now.keys()-prior.keys() == {key}
         and pins[e["pin"]]["net"] == key and power in y["domains"]["power"]
         and ground in y["domains"]["planes"]
         and matched in {n for a, z, _ in new["board"]["pairs"] for n in (a, z)}
         and not set(changed).intersection(n for c in new["coupled"] for n in c["nets"]),
         "fanout owners")

    def holes(routes, name):
        return {tuple(v["at"]) for v in routes[name]["vias"]}

    def original_leaf(pin):
        pad = pins[pin]
        name = pad["net"]
        own = holes(prior, name)
        sites = {tuple(end) for a, z, l in prior[name]["lines"] for start, end in [(a, z), (z, a)]
                 if start == pad["at"] and l == pad["l"] and tuple(end) in own}
        need(len(sites) == 1, "fanout original launch")
        return sites.pop()

    first, mid, end = map(tuple, e["tap"])
    a, b = map(tuple, e["promoted"])
    x0, x1 = map(original_leaf, e["row"])
    vacant = holes(prior, pull) - holes(now, pull)
    need(len(vacant) == 1, "fanout pull")
    vacated, = vacant
    # The two ends of the same conductor may both move. Compare the
    # complete sets after applying every change for each owner.
    changes = [(owner, first, mid), (power, mid, end), (pull, vacated, x1),
               (left, x0, a), (right, x1, b)]
    for name in {owner, power, pull, left, right}:
        old_sites = {x for k, x, z in changes if k == name}
        new_sites = {z for k, x, z in changes if k == name}
        need(holes(prior, name)-holes(now, name) == old_sites and
             holes(now, name)-holes(prior, name) == new_sites, "fanout sites")
    need(first == original_leaf(e["entry"]) and mid == original_leaf(e["supply"])
         and first in holes(now, key)
         and vacated not in {tuple(v["at"]) for r in new["routes"] for v in r["vias"]}
         and all(now[k]["vias"] == prior[k]["vias"] for k in (ground, matched)), "fanout sites")
    need(all(any({tuple(u), tuple(v)} == {site, tuple(pins[k]["at"])} and l == pins[k]["l"]
                 for u, v, l in now[pins[k]["net"]]["lines"])
             for k, site in [(e["pin"], first), (e["entry"], mid), (e["supply"], end), (e["surface"], x1)]),
         "fanout terminals")
    gnd = [p for p in new["pins"] if p["net"] == ground]
    bridge = {tuple(p) for p in e["return_bridge"]}
    need(len(bridge) == 2 and any({tuple(u), tuple(v)} == bridge and
         bridge <= {tuple(p["at"]) for p in gnd if p["l"] == l} for u, v, l in now[ground]["lines"]),
         "fanout ground bridge")
    debit = stage["charges"]
    need(stage["expanded"] == new["expanded"] == old["expanded"] + stage["cost"]
         and stage["cost"] == sum(debit.values()) and all(type(v) is int and v > 0 for v in debit.values())
         and set(changed) | {key} <= debit.keys()
         and debit[key] == sum(1 + t.get("trunk_cost", 0) for t in stage["fanout_exchange"] if t["net"] == key)
         and y["work"] == {k: n+debit.get(k, 0) for k, n in x["work"].items()}, "fanout ledger")
    paths, _ = measure_all(new, {key, matched, owner, pull, left, right})
    for name, path in paths.items():
        actual, = tree_distances(new, now[name]).values()
        need(close(actual, path["total_um"]), "fanout shortcut")
    previous, = tree_distances(old, prior[matched]).values()
    need(close(previous, paths[matched]["total_um"]), "fanout matched length")
    a0, a1 = [plane_distances(routes[ground], gnd) for routes in [prior, now]]
    return_projection(new)
    return dict(added=key, matched=matched, paths=paths, charges=debit, ground=dict(
        pins=len(a1), longer=sum(a1[k] > a0[k]+1e-7 for k in a1),
        max_before_um=max(a0.values()), max_after_um=max(a1.values())),
        supply=dict(net=power, **power_delta(old, new, prior[power], now[power])))


def bridge_proof(old, new, prior, now, changed):
    """Check a shorter escape against the previous committed exchange, including its meter."""
    from collections import Counter
    from shapely import LineString

    x, y = (s["diagnostic"] for s in (old, new))
    first, last = (d["rounds"][-1] for d in (x, y))
    a, z = (s["fanout_exchange"] for s in (first, last))
    need(x["rounds"][:-1] == y["rounds"][:-1] and a[:-1] == z[:-1]
         and a[-1]["accepted"] is True and not any(e["accepted"] for e in a[:-1])
         and "bridge" not in a[-1] and "bridge" in z[-1], "bridge prefix")
    previous, event = a[-1], z[-1]
    t = event["bridge"]
    need(event == dict(previous, bridge=t, trunk_cost=t["trunk_cost"])
         and t["accepted"] is True and "issue" not in t, "bridge commit")
    plane, net, layer = t["plane"], event["net"], t["layer"]
    need(set(changed) == {plane, net} and plane in new["board"]["planes"].values()
         and net not in y["domains"]["planes"] and new["open"] == old["open"], "bridge owners")
    start, far = t["old"]
    near, end = t["parallel"]
    pins = [p for p in new["pins"] if p["net"] == plane]
    pads = [p["at"] for p in pins if p["l"] == layer and p["array"]]
    pitch = next(c["via_pitch_um"] for c in new["board"]["coupled"] if c.get("via_pitch_um"))
    need(all(pt in pads for pt in [start, near, far])
         and all(abs(x-y) == pitch for x, y in zip(start, far, strict=True))
         and near in ([start[0], far[1]], [far[0], start[1]])
         and all(u-v == m-n for u, v, m, n in zip(start, far, near, end, strict=True))
         and all(2*c == u+v for c, u, v in zip(t["site"], start, far, strict=True)), "bridge cell")

    def edge(a, b, level):
        return (level, *sorted((tuple(a), tuple(b))))

    r, s = prior[plane], now[plane]
    before, after = (Counter(edge(*line) for line in wire["lines"]) for wire in (r, s))
    rail = LineString([far, end])
    need(r == dict(s, lines=r["lines"]) and before-after == Counter([edge(start, far, layer)])
         and after-before == Counter([edge(start, near, layer)]) and before[edge(near, end, layer)]
         and any(l == layer and LineString([a, b]).covers(rail) for a, b, l in r["lines"]), "bridge rail")
    d0, d1 = [plane_distances(run, pins) for run in (r, s)]
    need(d0.keys() == d1.keys() and all(close(d0[k], d1[k]) for k in d0), "bridge plane distance")
    paths = []
    for sol, routes in [(old, prior), (new, now)]:
        path = measure_all(sol, {net})[0][net]
        actual, = tree_distances(sol, routes[net]).values()
        need(close(actual, path["total_um"]), "bridge shortcut")
        return_projection(sol)
        paths.append(path)
    p, q = paths
    need(t["site"] in [v["at"] for v in now[net]["vias"]]
         and t["site"] not in [v["at"] for v in prior[net]["vias"]]
         and len(q["via"]) < len(p["via"]) and q["total_um"] < p["total_um"]
         and q["unused_barrel_um"] <= p["unused_barrel_um"], "bridge escape")
    price = t["trunk_cost"]
    need(type(price) is int and 0 < price <= new["board"]["budget"]//8, "bridge quota")
    delta = {plane: 1, net: price-previous["trunk_cost"]}

    def adjusted(table):
        return {k: v+delta.get(k, 0) for k, v in table.items()}

    need(last["charges"] == adjusted(first["charges"]) and y["work"] == adjusted(x["work"])
         and last["expanded"] == new["expanded"] == old["expanded"]+sum(delta.values())
         and last["cost"] == sum(last["charges"].values()) == first["cost"]+sum(delta.values())
         and last["charges"][net] == sum(1+e.get("trunk_cost", 0) for e in z if e["net"] == net),
         "bridge ledger")
    return dict(net=net, plane=plane, pins=len(d0), unchanged_distances=True, max_um=max(d1.values()),
                site=t["site"], paths=paths, charges=last["charges"], cost_change=delta)


def relay_proof(old, new, prior, now, changed, before, after):
    """Check the public regression's three-barrel escape from the two copper graphs."""
    left, right = (s["diagnostic"] for s in (old, new))
    stage = right["rounds"][-1]
    need(right["rounds"][:-1] == left["rounds"], "relay prefix")
    events = stage["relay"]
    accepted = [t for t in events if t["accepted"] is True]
    need(len(accepted) == 1 and accepted[0] is events[-1] and all(
        (t["accepted"] is True) != bool(t.get("issue")) for t in events), "relay commit")
    event = accepted[0]
    net, peer = event["net"], event["shift"]
    pin = unique(old["pins"], lambda p: p["id"])[event["pin"]]
    rail, start, stop, layer = event["rail"]
    ref, center, level = event["bridge"]
    slide, leg, offset = event["slide"]
    timed, aside, face, shift = event["passage"]
    matching = event["detour"]["net"]
    first, second = event["via"]
    moved = {rail, ref, peer, slide, aside, matching, timed}
    paired = {n for a in old["board"]["coupled"] for n in a["nets"]}
    domains = left["domains"]
    need(len(moved) == 7 and moved == set(changed) and net not in moved
         and not moved & paired and pin["net"] == net and set(now) - set(prior) == {net}
         and set(domains["power"] + domains["references"]) & moved == {rail, ref}
         and not set(domains["planes"]) & moved
         and moved & set(before["paths"]) == {matching, timed}, "relay owners")

    def holes(items, name):
        return {tuple(h["at"]) for h in items[name]["vias"]}

    def edge(items, k, a, z, layer):
        return any(level_id == layer and (p, q) in ((a, z), (z, a)) for p, q, level_id in items[k]["lines"])

    need(holes(prior, peer) - holes(now, peer) == {tuple(first)}
         and holes(now, peer) - holes(prior, peer) == {tuple(second)}
         and holes(prior, rail) - holes(now, rail) == {tuple(second)}
         and holes(now, rail) == holes(prior, rail) - {tuple(second)}
         and {tuple(start), tuple(stop)} <= holes(now, rail)
         and edge(prior, rail, start, second, pin["l"])
         and any(level_id == layer and second in [a, z] for a, z, level_id in prior[rail]["lines"])
         and edge(now, net, pin["at"], first, pin["l"])
         and len(holes(now, net)) == 3 and {tuple(center), tuple(first)} <= holes(now, net),
         "relay holes")
    need(all(prior[k]["vias"] == now[k]["vias"] for k in moved - {rail, peer})
         and all(before["paths"][k] == after["paths"][k] for k in before["paths"]),
         "relay matched length")
    removed = [line for line in prior[ref]["lines"] if line not in now[ref]["lines"]]
    added = [line for line in now[ref]["lines"] if line not in prior[ref]["lines"]]
    need(len(removed) == 2 and len(added) == 1 and all(center in line[:2] for line in removed)
         and {tuple(p) for line in removed for p in line[:2]} - {tuple(center)}
         == {tuple(p) for p in added[0][:2]} <= holes(now, ref) and added[0][2] == level
         and first != center, "relay corner")
    a, z, level_id = prior[slide]["lines"][leg]
    p, q, n = now[slide]["lines"][leg]
    need(level_id == n and a != p and math.dist(a, p) == abs(offset) == math.dist(z, q)
         and [u-v for u, v in zip(a, z)] == [u-v for u, v in zip(p, q)], "relay diagonal")
    def shifted_turn():
        # Compare the parallel sides of the two actual delay cells.
        def returns(routes):
            lines = routes[timed]["lines"]
            for (a, b, level_id), (u, v, m), (c, d, n) in zip(lines, lines[1:], lines[2:]):
                if b == u and c == v and level_id == m == n == face and (
                        (b[0]-a[0], b[1]-a[1]) == (c[0]-d[0], c[1]-d[1])):
                    yield a, d
        for a, b in returns(prior):
            length = math.dist(a, b)
            if not length:
                continue
            delta = [round(shift * (v-u)/length) for u, v in zip(a, b)]
            expected = tuple([x+t for x, t in zip(site, delta)] for site in (a, b))
            if expected in returns(now):
                return True
        return False
    need(shifted_turn(), "relay length cell")
    d = event["detour"]
    i, j = d["clip"]
    segment = prior[matching]["lines"][i:j]
    need(segment and d["layer"] == layer and d["ends"] == [segment[0][0], segment[-1][1]]
         and all(line[2] == layer for line in segment) and segment != now[matching]["lines"][i:j]
         and all(any(line[2] == face and line not in prior[k]["lines"] for line in now[k]["lines"])
                 for k in (timed, aside))
         and face != event["exit_layer"]
         and all(any(center in line[:2] and line[2] == z for line in now[net]["lines"])
                 for z in (face, event["exit_layer"])), "relay channel")
    cost = {k: value - left["work"][k] for k, value in right["work"].items() if value != left["work"][k]}
    need(stage["charges"] == cost and all(v > 0 for v in cost.values()) and moved | {net} <= cost.keys()
         and stage["cost"] == sum(cost.values()) == sum(t["work"] for t in events)
         and old["expanded"] + stage["cost"] == stage["expanded"] == new["expanded"],
         "relay ledger")
    power = {k: power_delta(old, new, prior[k], now[k]) for k in [rail, ref]}
    need(all(v["residual_below_1e_7"] and not v["increased"] for v in power.values()),
         "relay supply regression")
    return dict(net=net, power=power, matched=sorted([matching, timed]), active_layer=face,
                added=measure_all(new, {net})[0][net], projected=projected_span(new, net),
                charges=cost, cost=stage["cost"])


def exchange_proof(old, new, prior, now, changed, before, after):
    """Rebuild both plane graphs, the two supply port matrices and each displaced signal."""
    from collections import Counter
    import networkx as nx

    left, right = (s["diagnostic"] for s in (old, new))
    stage = right["rounds"][-1]
    events = stage["plane_exchange"]
    accepted = [e for e in events if e["accepted"] is True]
    need(right["rounds"][:-1] == left["rounds"], "plane exchange prefix")
    need(len(accepted) == 1 and events[-1] is accepted[0] and all(
        type(e["accepted"]) is bool and e["accepted"] != bool(e.get("issue")) for e in events),
        "plane exchange commit")
    event = accepted[0]
    net, step = event["net"], event["transfer"]
    one, two = step["planes"]
    x, y, root = map(tuple, step["sites"])
    rail, start, stop, layer = event["rail"]
    bend = step["bend"]
    chords = [event[key] for key in ("shoulder", "passage")]
    moved = {one, two, rail, bend, *(c["net"] for c in chords)}
    domains = left["domains"]
    need(set(changed) == moved and len(moved) == 6 and set(now)-set(prior) == {net}
         and moved & set(domains["power"] + domains["references"]) == {one, two, rail, bend}
         and moved & set(domains["planes"]) == {one, two} and layer not in map(int, old["board"]["planes"])
         and before["paths"] == after["paths"], "plane exchange owners")

    def holes(items, name):
        return {tuple(h["at"]) for h in items[name]["vias"]}

    def edges(items, k):
        return Counter((min(tuple(a), tuple(z)), max(tuple(a), tuple(z)), level)
                       for a, z, level in items[k]["lines"])

    def ends(segments, face):
        graph = nx.Graph()
        for a, z, level in segments.elements():
            need(level == face, "plane exchange chord layer")
            graph.add_edge(a, z)
        need(graph and nx.is_tree(graph) and max(dict(graph.degree).values()) == 2,
             "plane exchange chord")
        return {p for p, n in graph.degree if n == 1}

    def total(segments):
        return round(sum(math.dist(a, z) for a, z, _ in segments.elements()))

    pins = [p for p in old["pins"] if p["net"] == net]
    pins.sort(key=lambda p: p["id"] != event["pin"])
    need(len(pins) == 2 and pins[0]["id"] == event["pin"] and pins[0]["l"] == pins[1]["l"]
         and len(holes(now, net)) == 2 and x in holes(now, net), "plane exchange pin")
    z, = holes(now, net) - {x}
    pitch = next(c["via_pitch_um"] for c in old["board"]["coupled"] if c.get("via_pitch_um"))
    need(all({2*abs(a-b) for a, b in zip(p["at"], site)} == {pitch}
             and any(p["l"] == level and {tuple(u), tuple(v)} == {tuple(p["at"]), site}
                     for u, v, level in now[net]["lines"]) for p, site in zip(pins, (x, z)))
         and ends(Counter({e: n for e, n in edges(now, net).items() if e[2] != pins[0]["l"]}), layer)
         == {x, z}, "plane exchange escape")
    need(all(holes(prior, k)-holes(now, k) == {a} and holes(now, k)-holes(prior, k) == {b}
             for k, a, b in ((one, x, y), (two, y, root)))
         and math.dist(x, y) == pitch and all(prior[k]["vias"] == now[k]["vias"]
                                               for k in moved - {rail, one, two}),
         "plane exchange transfer")
    start, stop = tuple(start), tuple(stop)
    need(holes(prior, rail) - holes(now, rail) == {z} and not holes(now, rail)-holes(prior, rail)
         and {start, stop} <= holes(now, rail)
         and any({a, b} == {start, z} and lev != layer for a, b, lev in edges(prior, rail))
         and ends(edges(now, rail)-edges(prior, rail), layer) == {start, stop},
         "plane exchange supply")
    lost, gained = (edges(a, bend)-edges(b, bend) for a, b in ((prior, now), (now, prior)))
    need(lost.total() == gained.total() == 2 and all(root in e[:2] for e in lost)
         and all(root not in e[:2] for e in gained)
         and sorted((math.dist(a, z), lev) for a, z, lev in lost.elements())
         == sorted((math.dist(a, z), lev) for a, z, lev in gained.elements()), "plane exchange bend")

    leads, signals = {}, {}
    for k, value in zip((one, two), step["leads_um"], strict=True):
        pads = [p for p in old["pins"] if p["net"] == k]
        a, b = [plane_distances(items[k], pads) for items in (prior, now)]
        changes = {name: b[name]-v for name, v in a.items()}
        need(a.keys() == b.keys() and max(changes.values()) <= 1e-6 and round(sum(b.values())) == value,
             "plane exchange lead")
        leads[k] = dict(pads=len(pads), improved=sum(d < -1e-6 for d in changes.values()),
                        worst_delta_um=max(changes.values()), saved_um=-sum(changes.values()))
    sites = [t for t in event["sites"] if "leads_um" in t]
    need(sites and min(sites, key=lambda t: t["leads_um"]) ==
         dict(site=list(root), leads_um=step["leads_um"][-1]), "plane exchange site")
    for claim in chords:
        k = claim["net"]
        old_lines, new_lines = edges(prior, k), edges(now, k)
        removed, added = old_lines-new_lines, new_lines-old_lines
        need(ends(removed, layer) == ends(added, layer) == set(map(tuple, claim["ends"]))
             and total(added) == claim["after_um"] <= claim["before_um"] == total(removed),
             "plane exchange recovery")
        a, b = tree_distances(old, prior[k]), tree_distances(new, now[k])
        worst = max(b[name]-v for name, v in a.items())
        need(a.keys() == b.keys() and worst <= 1e-6, "plane exchange signal paths")
        signals[k] = dict(pairs=len(a), worst_delta_um=worst, saved_um=total(removed)-total(added))

    power = {k: power_delta(old, new, prior[k], now[k]) for k in (rail, bend)}
    need(all(v["residual_below_1e_7"] and not v["increased"] for v in power.values()),
         "plane exchange resistance")
    cost = {k: n-left["work"][k] for k, n in right["work"].items() if n != left["work"][k]}
    need(stage["charges"] == cost and all(type(v) is int and v > 0 for v in cost.values())
         and moved | {net} <= cost.keys() and sum(cost.values()) == stage["cost"] == sum(t["work"] for t in events)
         and old["expanded"]+stage["cost"] == stage["expanded"] == new["expanded"], "plane exchange ledger")
    return dict(net=net, power=power, leads=leads, signals=signals, active_layer=layer,
                added=measure_all(new, {net})[0][net], projected=projected_span(new, net),
                charges=cost, cost=stage["cost"])


def chain_proof(old, new, prior, now, changed, before, after):
    """Reconstruct a completed two-ended chain from both sets of copper."""
    left, right = (s["diagnostic"] for s in (old, new))
    stage = right["rounds"][-1]
    events = stage["launch_chain"]
    accepted = [e for e in events if e["accepted"] is True]
    need(right["rounds"][:-1] == left["rounds"], "chain prefix")
    need(len(accepted) == 1 and accepted[0] is events[-1] and all(
        type(t["accepted"]) is bool and t["accepted"] != bool(t.get("issue")) for t in events),
        "chain commit")
    event = accepted[0]
    net, layer = event["net"], event["layer"]
    pins = {p["id"]: p for p in old["pins"] if p["net"] == net}
    pitch = next(c["via_pitch_um"] for c in old["board"]["coupled"] if c.get("via_pitch_um"))

    def holes(items, name):
        return {tuple(h["at"]) for h in items[name]["vias"]}

    def edge(k, a, z, l):
        return any(lev == l and {tuple(u), tuple(v)} == {tuple(a), tuple(z)}
                   for u, v, lev in now[k]["lines"])

    sides = event["sides"]
    exits = {tuple(side["launch"]) for side in sides}
    need(len(pins) == len(sides) == len(exits) == 2 and {s["pin"] for s in sides} == set(pins)
         and event["pin"] in pins and holes(now, net) == exits and set(now)-set(prior) == {net}
         and layer not in map(int, new["board"]["planes"]), "chain endpoints")
    for side in sides:
        p = pins[side["pin"]]
        start = tuple(side["launch"])
        need({2*abs(a-b) for a, b in zip(p["at"], start)} == {pitch}
             and edge(net, p["at"], start, p["l"]) and layer != p["l"]
             and any(list(start) in e[:2] and e[2] == layer for e in now[net]["lines"]),
             "chain launch")
        for donor, owner in zip(side["members"], side["members"][1:]):
            inherited = (holes(now, donor)-holes(prior, donor)) & (holes(prior, owner)-holes(now, owner))
            need(start in holes(prior, donor)-holes(now, donor) and len(inherited) == 1
                 and math.dist(start, next(iter(inherited))) == pitch, "chain inheritance")
            start, = inherited
        need(start in holes(prior, side["members"][-1])-holes(now, side["members"][-1]),
             "chain terminal")
    transfer, = [s for s in sides if "transition" in s]
    folded, = [s for s in sides if "exchange" in s]
    move = transfer["transition"]
    plane, rail = move["plane"], transfer["members"][-1]
    swap = folded["exchange"]
    over, u, v, old_level, new_level = folded["overpass"]
    channel = event["channel"]
    matched = {channel["track"], folded["tangent"][0], move["slide"][0]}
    domains = left["domains"]
    moved = set(changed)
    expected = ({over, plane} | matched | {k for k, _, _ in channel["slides"]} |
                set(swap["nets"]) | {k for s in sides for k in s["members"]})
    need(moved == expected and net not in moved and matched == moved & set(before["paths"])
         and moved & set(domains["power"] + domains["references"]) == {rail, plane}
         and moved & set(domains["planes"]) == {plane}
         and not moved & {k for c in old["board"]["coupled"] for k in c["nets"]},
         "chain owners")
    for k in matched:
        prev, cur = (p["paths"][k] for p in (before, after))
        need(prior[k]["vias"] == now[k]["vias"] and prev["via"] == cur["via"]
             and prev["layer_um"].keys() == cur["layer_um"].keys()
             and all(close(cur["layer_um"][l], v) for l, v in prev["layer_um"].items())
             and close(prev["total_um"], cur["total_um"]), "chain length")
    need(channel["layer"] == layer == channel["clearance"][2]
         and channel["track"] in matched and len(matched) == 3
         and any(e[2] == layer and e not in prior[channel["track"]]["lines"]
                 for e in now[channel["track"]]["lines"]), "chain passage")

    def moved_line(k, index, vec, exact):
        source, target = prior[k]["lines"], now[k]["lines"]
        need(type(index) is int and 0 <= index < min(len(source), len(target)), "chain line index")
        a, z, face = source[index]
        p, q, lev = target[index]
        axes = [j for j in (0, 1) if a[j] == z[j]]
        need(face == lev and len(axes) == 1 and [j for j, v in enumerate(vec) if v] == axes
             and all(point[axes[0]]-a[axes[0]] == vec[axes[0]] for point in (p, q)), "chain normal shift")
        if exact:
            need({tuple(x) for x in [p, q]} == {tuple(u+v for u, v in zip(x, vec)) for x in (a, z)},
                 "chain translation")

    k, j, axis, distance = folded["tangent"]
    need(distance > 0 and sum(abs(v) for v in axis) == 1, "chain normal shift")
    moved_line(k, j, [v*distance for v in axis], False)
    moved_line(*move["slide"], True)
    for k, j, amount in channel["slides"]:
        a, z, face = prior[k]["lines"][j]
        if tuple(a) not in holes(prior, k):
            a, z = z, a
        need(tuple(a) in holes(prior, k) and amount > 0 and face == layer and any(
            edge(k, a, p, face) and math.dist(p, a) == amount and
            edge(k, p, [u+v-t for u, v, t in zip(z, p, a)], face)
            for line in now[k]["lines"] if a in line[:2] for p in line[:2] if p != a), "chain shoulder")
    a, z, face = channel["clearance"]
    start = transfer["launch"]
    need(2 * math.dist(start, a) == 2 * math.dist(a, z) == pitch
         and sum((u-v)*(w-v) for u, v, w in zip(start, a, z)) == 0, "chain lane")

    for k, site, target in zip(swap["nets"], swap["vias"], swap["vias"][::-1], strict=True):
        need(tuple(site) in holes(prior, k)-holes(now, k)
             and tuple(target) in holes(now, k)-holes(prior, k)
             and any(target in e[:2] and e[2] == swap["layer"] for e in now[k]["lines"]), "chain swap")
    need(holes(now, over) == holes(prior, over) | {tuple(u)}
         and tuple(v) in holes(prior, over) and tuple(u) not in holes(prior, over)
         and new_level != old_level and str(new_level) not in old["board"]["planes"]
         and all(any(x in e[:2] and e[2] == new_level for e in now[over]["lines"]) for x in [u, v])
         and any(u in e[:2] and e[2] == old_level for e in now[over]["lines"]), "chain overpass")
    need(holes(now, rail)-holes(prior, rail) == {tuple(move["via"])}
         and len(holes(prior, rail)-holes(now, rail)) == 1
         and prior[plane]["vias"] == now[plane]["vias"], "chain supply holes")
    pads = [p for p in old["pins"] if p["net"] == plane]
    a, b = (plane_distances(items[plane], pads) for items in (prior, now))
    delta = {name: b[name]-v for name, v in a.items()}
    need(a.keys() == b.keys() and max(delta.values()) <= 1e-6, "chain plane")
    leads = dict(pads=len(pads), improved=sum(v < -1e-6 for v in delta.values()),
                 worst_delta_um=max(delta.values()), saved_um=-sum(delta.values()))
    ports = power_delta(old, new, prior[rail], now[rail])
    need(ports["residual_below_1e_7"] and not ports["increased"], "chain port resistance")
    signals = {}
    for k in sorted(moved - {rail, plane}):
        prev, cur = tree_distances(old, prior[k]), tree_distances(new, now[k])
        need(prev.keys() == cur.keys(), "chain signal terminals")
        worst = max(cur[name]-v for name, v in prev.items())
        signals[k] = dict(pairs=len(prev), worst_delta_um=round(worst, 6))
    cost = {k: n-left["work"][k] for k, n in right["work"].items() if n != left["work"][k]}
    need(stage["charges"] == cost and all(type(v) is int and v > 0 for v in cost.values())
         and moved | {net} <= cost.keys() and sum(cost.values()) == stage["cost"] == sum(t["work"] for t in events)
         and old["expanded"]+stage["cost"] == stage["expanded"] == new["expanded"], "chain ledger")
    return dict(net=net, active_layer=layer, power={rail: ports}, leads={plane: leads},
                signals=signals, matched=sorted(matched), added=measure_all(new, {net})[0][net],
                projected=projected_span(new, net), charges=cost, cost=stage["cost"])


def compare_mesh(before, after, root):
    """Same board and preflight. Require a strict gain in connections, length or verified search cost."""
    a, b = (v["design"] for v in (before, after))
    old, new = (v["solution"] for v in (a, b))
    previous, current = (v["route_screen"] for v in (before, after))
    closed = old["open"] and not new["open"]
    holds = [k for k in before["holds"] if not closed or k != "open_or_length"]
    need(
        b == dict(a, solution=new, holds=holds, routed=bool(closed) or a["routed"])
        and after == dict(before, design=b, route_screen=current, elapsed_us=after["elapsed_us"],
                          holds=holds, reason="review_blocked" if closed else before["reason"])
        and current == dict(previous, copper=current["copper"], return_screen=current["return_screen"])
        and old["pins"] == new["pins"]
        and old["key"] == new["key"]
        and not old["board"]["rules"]["priority"]
        and a["request"]["bus_domains"]["retune"] is True,
        "mesh upstream drift",
    )
    x, y = (audit(doc, root) for doc in (before, after))
    older, newer = (s["diagnostic"] for s in (old, new))
    (i,) = [i for i, row in enumerate(older["rounds"]) if row.get("mesh")]
    first, second = (diag["rounds"][i] for diag in (older, newer))
    junction = "supply_junctions" in newer["rounds"][-1]
    stitch = "stitch_exchange" in newer["rounds"][-1]
    pivot = "pair_pivot" in newer["rounds"][-1]
    fanout = "fanout_exchange" in newer["rounds"][-1]
    relay = "relay" in newer["rounds"][-1]
    exchange = "plane_exchange" in newer["rounds"][-1]
    chain = "launch_chain" in newer["rounds"][-1]
    bridge = fanout and "fanout_exchange" in older["rounds"][-1]

    def preflight(diag):
        return [r for r in diag["rounds"][:i] if not (junction or stitch) or "remap" not in r]
    need(
        all(older[k] == newer[k] for k in ("capture", "captured", "access", "length_pairs"))
        and preflight(older) == preflight(newer)
        and all(first[k] == second[k] for k in ("mesh", "groups", "unreachable", "tracks"))
        and 0 < second["work"] <= y["spent"]
        and set(second["assigned"]) <= set(first["groups"])
        and len(set(second["assigned"])) == len(second["assigned"]),
        "mesh preflight",
    )
    ranks = radius_by_net(old)
    need(ranks and second.get("short_first_radius_um") == ranks, "mesh radius")
    prior, now = (unique(sol["routes"], lambda r: r["net"]) for sol in (old, new))
    changed = sorted(k for k in prior if now.get(k) != prior[k])
    paired = {k for pair in old["board"]["coupled"] for k in pair["nets"]}
    timed = set(x["paths"]) | paired
    domain = older["domains"]
    required = set(domain["power"] + domain["references"])
    missing, initial = set(y["physical_open"]), set(x["physical_open"])
    relaunch = any("relaunch" in row for row in newer["rounds"])
    link = "rail_links" in newer["rounds"][-1]
    pruning = any("enclosure" in step for row in newer["rounds"]
                  for t in row.get("augment", []) for step in t["trials"]) and old["routes"] == new["routes"]
    shortening = not (relay or exchange or chain) and (bridge or pruning or link or (not relaunch and "deferred_direct" in older["rounds"][i + 1]))
    need(
        not x["skipped"] and not x["failed"] and not y["skipped"] and not y["failed"]
        and ((missing == initial and prior.keys() == now.keys()) if shortening else
             (missing < initial and prior.keys() < now.keys()))
        and now.keys() - prior.keys() == initial - missing
        and (initial - missing) <= ranks.keys()
        and not (missing & required)
        and timed <= prior.keys() and (stitch or pivot or fanout or relay or chain or not timed.intersection(changed))
        and (not pivot or not (timed - paired).intersection(changed))
        and (pivot or old["coupled"] == new["coupled"])
        and all(domain[k] == newer["domains"][k] for k in ("power", "references", "planes"))
        and newer["domains"]["open_counts_timing_planes_required_total"] == [0, 0, 0, len(missing)],
        "mesh lost connection or timing",
    )
    (attempts,) = [row for row in newer["rounds"] if "augment" in row]
    events = attempts["augment"]
    need(
        all(t["work"] == sum(step["cost"] for step in t["trials"]) for t in events)
        and attempts["cost"] == sum(t["work"] for t in events)
        and all(t["net"] in now for t in events if t["accepted"]),
        "mesh donor debit",
    )
    extra = {}
    if chain:
        extra["chain"] = chain_proof(old, new, prior, now, changed, x, y)
    elif exchange:
        extra["exchange"] = exchange_proof(old, new, prior, now, changed, x, y)
    elif relay:
        extra["relay"] = relay_proof(old, new, prior, now, changed, x, y)
    elif bridge:
        extra["bridge"] = bridge_proof(old, new, prior, now, changed)
    elif fanout:
        extra["fanout"] = fanout_proof(old, new, prior, now, changed)
    elif pivot:
        extra["pivot"] = pivot_proof(old, new, prior, now, changed)
    elif stitch:
        extra["stitch"] = stitch_proof(old, new, prior, now, changed)
    elif pruning and any("unavailable_trunks" in r for r in newer["rounds"]):
        extra["retry"] = retry_proof(old, new, root, ranks, required)
    elif pruning:
        extra["enclosure"] = enclosure_proof(old, new, root)
    elif "access_windows" in newer["rounds"][-1]:
        extra["window"] = remote_access(old, new, prior, now, changed)
    elif "escape_swaps" in newer["rounds"][-1]:
        extra["swap"] = swap_proof(old, new, prior, now, changed)
    elif link:
        extra["link"] = link_proof(old, new, prior, now, changed)
    elif junction:
        extra["junction"] = junction_proof(old, new, prior, now, changed)
    elif "plane_branches" in newer["rounds"][-1]:
        extra["branches"] = branch_proof(old, new, prior, now, changed)
    elif relaunch:
        extra["relaunch"] = relaunch_proof(old, new, b["request"]["bus_control_layer"], ranks, prior, now)
    elif shortening:
        extra["shortened"] = shortened_runs(old, new, changed, prior, now)
    elif "short_first_radius_um" in first:
        extra["deferred"] = deferred_transfer(old, new, i, ranks)
    risks = new["return_risk"]
    need(
        current["return_screen"]
        == dict(interruptions=risks[0], distant_vias=risks[1], unused_wall_um=risks[2], verified=False),
        "mesh return summary",
    )
    return dict(
        before=x,
        after=y,
        added=sorted(initial - missing),
        lost=[],
        changed=changed,
        changed_required=sorted(required.intersection(changed)),
        mesh=dict(before=first, after=second, recovered=[t for t in events if t["net"] in initial - missing]),
        **extra,
        geometry=layer_geometry(new, root),
        return_risk=[old["return_risk"], risks],
        holds=after["holds"],
        scope="Same-board reroute. Nominal geometry only. No electrical, CAM or release qualification.",
    )


def additional_returns(before, after, rules, root=Path(".")):
    """Check simultaneous radius edits, differential geometry and every displaced terminal."""
    from copy import deepcopy

    a, b = before["design"], after["design"]
    old, new = a["solution"], b["solution"]
    expected = deepcopy(a["request"])
    declared = {frozenset(r["nets"]): r["stitch"] for r in rules}
    need(len(declared) == len(rules) and all(r.keys() == {"nets", "stitch"} for r in rules), "return list")
    tightened = []
    for pair in expected["board"]["coupled"]:
        value = declared.pop(frozenset(pair["nets"]), pair["stitch"])
        need(type(value) is int and 0 < value <= pair["stitch"], "return bound")
        if value < pair["stitch"]:
            tightened.append(pair["nets"])
        pair["stitch"] = value
    need(not declared and len(tightened) > 1 and b == dict(a, request=expected, solution=new)
         and new["pins"] == old["pins"] and new["key"] != old["key"] and new["revision"] != old["revision"]
         and after == dict(before, design=b, route_screen=after["route_screen"], elapsed_us=after["elapsed_us"])
         and after["route_screen"] == dict(before["route_screen"], copper=after["route_screen"]["copper"],
                                            return_screen=after["route_screen"]["return_screen"]), "return upstream")
    x, y = audit(before, root), audit(after, root)
    need(x["paths"] == y["paths"] and not y["failed"] and not y["skipped"] and old["open"] == new["open"]
         and old["coupled"] == new["coupled"] and x["connected"] == y["connected"] == y["physical_connected"],
         "return timing")
    first, last = [{r["net"]: r for r in s["routes"]} for s in (old, new)]
    ground = new["board"]["ground"]
    changed = sorted(k for k in first if first[k] != last.get(k))
    need(first.keys() == last.keys() and ground in changed, "return owners")
    pairs = []
    for doc, sol, routes in ((before, old, first), (after, new, last)):
        return_projection(sol)
        interruptions, distant, stub = sol["return_risk"]
        need(doc["route_screen"]["return_screen"] == dict(interruptions=interruptions, distant_vias=distant,
             unused_wall_um=stub, verified=False), "return screen")
        pairs.append([dict(nets=spec["nets"], **check_pivot_pair(sol, spec, routes))
                      for spec in sol["board"]["coupled"]])
    for original, revised in zip(*pairs, strict=True):
        if original["nets"] in tightened:
            need(max(original["return_um"]) > revised["limit_um"] >= max(revised["return_um"]),
                 "return improvement")
    pins = [p for p in new["pins"] if p["net"] == ground]
    planes = [plane_distances(r[ground], pins) for r in (first, last)]
    need(planes[0] == planes[1], "ground escape")
    paths, power = {}, {}
    for name in changed:
        if name == ground:
            continue
        pre, post = [tree_distances(s, r[name]) for s, r in ((old, first), (new, last))]
        need(pre.keys() == post.keys(), "return endpoints")
        paths[name] = dict(pairs=len(pre), before_max_um=max(pre.values()), after_max_um=max(post.values()),
                           worst_delta_um=max(post[p]-v for p, v in pre.items()))
        if name in new["diagnostic"]["domains"]["power"]:
            power[name] = power_delta(old, new, first[name], last[name])
    return dict(board=new["key"], revision=new["revision"], prior_revision=old["revision"],
                connected=y["connected"], open=new["open"], checked=len(new["board"]["pairs"]),
                expanded=new["expanded"], budget=y["budget"], changed=changed, paths=paths, power=power,
                ground_terminals=len(pins), ground_vias=[len(r[ground]["vias"]) for r in (first, last)],
                pairs=pairs, risk=[old["return_risk"], new["return_risk"]], holds=after["holds"],
                scope="Geometry and nominal pair resistance only. No loading, thermal or impedance result.")


def joint_debit(original, sol):
    """The nested turn is a sub-total. Count its work once, including shared nets."""
    from collections import Counter

    exchange, turn = original["diagnostic"]["rounds"][-2:]
    prior, joined = sol["diagnostic"]["rounds"][-2:]
    need("stitch_exchange" in joined and len(joined["stitch_exchange"]) == 1, "missing joint return")
    event = dict(joined["stitch_exchange"][0])
    nested = event.pop("joint_turn", [])
    need(exchange["stitch_exchange"] == [event] and event["accepted"], "joint exchange")
    need(nested == [dict(turn, expanded=joined["expanded"])]
         and turn["pair_pivot"][0]["accepted"], "joint turn")
    charges = Counter(exchange["charges"]) + Counter(turn["charges"])
    need(joined["charges"] == dict(charges) and all(type(x) is int and x > 0 for x in charges.values())
         and joined["cost"] == sum(charges.values()) == exchange["cost"] + turn["cost"]
         and joined["expanded"] == sol["expanded"] == prior["expanded"] + joined["cost"], "joint debit")
    return dict(prefix=prior["expanded"], cost=joined["cost"], charges=dict(charges),
                exchange=event["net"], turn=turn["pair_pivot"][0]["net"], turn_cost=turn["cost"])


def joint_return(before, after, limit, root=Path(".")):
    """Bind a declared radius change to the same placed board and both original accepted geometry edits."""
    from copy import deepcopy

    a, b = before["design"], after["design"]
    old, new = a["solution"], b["solution"]
    q = deepcopy(a["request"])
    rules = q["board"]["coupled"]
    match = [i for i, r in enumerate(rules) if set(r["nets"]) == set(limit["nets"])]
    need(len(match) == 1 and limit.keys() == {"nets", "stitch"} and type(limit["stitch"]) is int
         and 0 < limit["stitch"] < rules[match[0]]["stitch"], "joint declaration")
    spec = rules[match[0]]
    spec["stitch"] = limit["stitch"]
    need(q == b["request"] and b == dict(a, request=q, solution=new)
         and old["pins"] == new["pins"] and old["key"] != new["key"]
         and after == dict(before, design=b, route_screen=after["route_screen"], elapsed_us=after["elapsed_us"])
         and after["route_screen"] == dict(before["route_screen"], copper=after["route_screen"]["copper"]),
         "joint upstream")
    need(old["routes"] == new["routes"] and old["open"] == new["open"]
         and old["coupled"] == new["coupled"] and new["revision"] != old["revision"], "joint copper")
    debit = joint_debit(old, new)
    x, y = audit(before, root), audit(after, root)
    need(x["paths"] == y["paths"] and not y["failed"] and not y["skipped"]
         and x["physical_connected"] == y["connected"] == y["physical_connected"], "joint timing")
    return_projection(new)
    pair = check_pivot_pair(new, new["board"]["coupled"][match[0]], {r["net"]: r for r in new["routes"]})
    event = new["diagnostic"]["rounds"][-1]["stitch_exchange"][0]
    move, = event["joint_turn"][0]["pair_pivot"]
    ground = next(r for r in new["routes"] if r["net"] == new["board"]["ground"])
    old_hole, now = event["return"]
    first, corner, tip = move["near"]
    radii = [max(math.dist(h, p) for p in pts) for h, pts in
             ((old_hole, [first, corner]), (now, [first, corner]), (now, [corner, tip]))]
    need(set(move["pair"]) == set(spec["nets"]) and debit["turn"] != debit["exchange"]
         and now in [v["at"] for v in ground["vias"]]
         and max(radii[0], radii[2]) <= spec["stitch"] < radii[1], "joint return geometry")
    return dict(board=new["key"], revision=new["revision"], prior_revision=old["revision"],
                connected=y["connected"], open=new["open"], checked=len(new["board"]["pairs"]),
                routes_sha256=digest(new["routes"]), expanded=new["expanded"], budget=y["budget"],
                debit=debit, pair=pair, return_before_intermediate_after_um=radii, risk=new["return_risk"],
                holds=after["holds"], scope="Same traces and pins under a tighter return rule. Geometry only.")


def compare(before, after, root=Path(".")):
    """Verify a committed retune, escape or local exchange on the same blocked design."""

    def omit(row, *keys):
        return {k: v for k, v in row.items() if k not in keys}

    a, b = before["design"], after["design"]
    old, new = a["solution"], b["solution"]
    if "layer_assignment" in b and "layer_assignment" not in a:
        return compare_layers(before, after, root)
    if any("short_first_radius_um" in row for row in new["diagnostic"]["rounds"]):
        return compare_mesh(before, after, root)

    def request(d):
        q = d["request"]
        return dict(q, bus_domains=omit(q["bus_domains"], "retune"))

    need(
        b["request"]["bus_domains"]["retune"] is True
        and request(a) == request(b)
        and omit(a, "request", "solution") == omit(b, "request", "solution")
        and omit(before, "design", "route_screen", "elapsed_us")
        == omit(after, "design", "route_screen", "elapsed_us")
        and omit(before["route_screen"], "copper") == omit(after["route_screen"], "copper"),
        "different upstream contract",
    )
    x, y = audit(before, root), audit(after, root)
    need(
        x["board"] == y["board"] and new["coupled"] == old["coupled"],
        "changed board or differential report",
    )
    if a["request"]["bus_domains"].get("retune"):
        need(a["request"] == b["request"], "different face contract")
        if any("timing_relief" in row for row in new["diagnostic"]["rounds"]):
            recovered, matched, changed, costs = relief_extension(x, y, old, new, root)
        else:
            recovered, matched, changed, costs = face_extension(x, y, old, new, a["request"], root)
    else:
        recovered, matched = gains(x, y)
        prev, now = ({r["net"]: r for r in s["routes"]} for s in (old, new))
        changed = {k for k in now if prev[k] != now[k]}
        locked = {n for pair in new["board"]["coupled"] for n in pair["nets"]}
        domains = new["diagnostic"]["domains"]
        locked.update(domains["power"] + domains["references"])
        need(
            changed <= set(x["paths"]) & set(x["strict_open"]) and not changed & locked,
            "changed protected copper",
        )
        costs = transaction(x, y, old, new, changed)
    rules = new["board"]["pairs"]

    def compact(row):
        return dict(
            omit(row, "passed", "failed", "skipped"),
            passed=len(row["passed"]),
            unevaluated=row["skipped"],
            failed=len(row["failed"]),
        )

    return dict(
        before=compact(x),
        after=compact(y),
        new_strict=recovered,
        changed=sorted(changed),
        new_pair_indices=matched,
        remaining_pairs=[
            dict(
                index=i,
                nets=rules[i][:2],
                max_um=rules[i][2],
                delta_um=v,
                before_um=x["failed"][i],
            )
            for i, v in y["failed"].items()
        ],
        work=costs,
        holds=after["holds"],
        scope="Two-terminal geometry and recorded expansion ledger only. No cold reroute, DRC, physical delay, impedance, power, access or CAM proof.",
    )



def cold(folder):
    request = (folder / "input.json").read_bytes()
    raw = (folder / "stdout.json").read_bytes()
    cost = json.loads((folder / "cost.json").read_bytes())
    need(
        cost["within_budget"] is True
        and cost["code"] == 0
        and cost["expiry"] is False
        and cost["input_sha256"] == sha256(request).hexdigest()
        and cost["reply_sha256"] == sha256(raw).hexdigest(),
        "cold input, budget or response digest",
    )
    return request, json.loads(raw), {k: cost[k] for k in ("engine", "reply_sha256")}


def verify_dirs(baseline, trial, root=Path("."), *, checks=None):
    req, before, first = cold(Path(baseline))
    other, after, second = cold(Path(trial))
    need(req == other, "cold inputs differ")
    proof = dict(input_sha256=sha256(req).hexdigest(), baseline=first, trial=second,
                 **compare(before, after, root))
    if checks is not None:
        proof["rejected"] = checks(before, after, root)
    return proof
