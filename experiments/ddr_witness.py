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


def audit(doc, root=Path(".")):
    d = doc["design"]
    req = d["request"]
    sol = d["solution"]
    b = sol["board"]
    screen = doc["route_screen"]["copper"]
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
    need(
        doc["ok"] is False
        and doc["qualified"] is False
        and doc["written"] is False
        and sol["geometry_drc"] is True
        and screen["geometry_drc"] is True
        and sol["qualified"] is False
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
        all(
            report[k] == sol[k]
            for k in (
                "expanded",
                "connected",
                "key",
                "nets",
                "geometry_drc",
                "via",
                "length_um",
            )
        )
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


def compare(before, after, root=Path(".")):
    """Verify a committed retune against the original blocked geometry on the same input."""

    def omit(row, *keys):
        return {k: v for k, v in row.items() if k not in keys}

    a, b = before["design"], after["design"]
    old, new = a["solution"], b["solution"]

    def request(d):
        q = d["request"]
        return dict(q, bus_domains=omit(q["bus_domains"], "retune"))

    need(
        not a["request"]["bus_domains"].get("retune")
        and b["request"]["bus_domains"]["retune"] is True
        and request(a) == request(b)
        and omit(a, "request", "solution") == omit(b, "request", "solution")
        and omit(before, "design", "route_screen", "elapsed_us")
        == omit(after, "design", "route_screen", "elapsed_us")
        and omit(before["route_screen"], "copper")
        == omit(after["route_screen"], "copper"),
        "different upstream contract",
    )
    x, y = audit(before, root), audit(after, root)
    need(
        x["board"] == y["board"] and new["coupled"] == old["coupled"],
        "changed board or differential report",
    )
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
