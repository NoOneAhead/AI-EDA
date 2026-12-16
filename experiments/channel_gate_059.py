"""Read-only audit of channel parent selection and the rebuilt thermal field.
No native solver invocation; use channel_coupon_059 for executable controls.
"""

import argparse
import math
from copy import deepcopy
from pathlib import Path
import flux_057 as flux
import refined_056 as coarse
import film_058 as film
from common_024 import save, sha
from thermal_corner_053 import bind
from thermal_gate_055 import number, read
from flux_057 import digest


def need(value, why):
    if not value:
        raise ValueError(why)


def unsigned(q, **flags):
    c = dict(q["conditions"], **flags)
    c["basis"] = c["basis"].split(" | request-sha256=")[0]
    return dict(q, conditions=c)


def inputs(pilot, count):
    need(type(count) is int and 0 < count <= 300000, "parent limit")
    p = unsigned(pilot)
    c = p["conditions"]
    need(
        c.get("face_copper") is True
        and c.get("wall_anchor") is True
        and not set(c) & {"rebuild_channels", "channel_parents", "flux_parents"},
        "pilot options",
    )
    diagnostic = unsigned(pilot, channel_parents=count)
    return [
        bind(p),
        bind(diagnostic),
        bind(unsigned(diagnostic, rebuild_channels=True)),
    ]


def integer(n):
    need(type(n) is int and n >= 0, "unsigned")
    return n


def stroke(q, line):
    k = line["net"]
    rr = [r for r in q["routes"] if r["net"] == k]
    need(len(rr) == 1, "ambiguous route")
    r = rr[0]
    i = integer(line["segment"])
    need(i < len(r["lines"]), "stroke index")
    a, z, level = r["lines"][i]
    default = q["board"].get("rules", {}).get("width_um", {}).get(k, q["board"]["line"])
    w = r.get("width_um", {}).get(str(i), default)
    pts = []
    for u, v in [(a, z), (z, a)]:
        p = list(u)
        for h in r["vias"]:
            if h["at"] != u:
                continue
            radius = (h["tool"] + h["land"]) / 4
            d = math.dist(u, v)
            if d > radius + 1:
                p = [
                    j + int(math.copysign(int(abs((m - j) * radius / d) + 0.5), m - j))
                    for j, m in zip(u, v, strict=True)
                ]
            break
        pts.append(p)
    need(
        digest(line)
        == digest(dict(net=k, segment=i, width_um=w, layer=level, anchors=pts)),
        "stroke origin",
    )
    return k, level, i


def tile_hits(tile, anchors, width):
    # Exact segment-rectangle squared distance via the ray/slab breakpoints.
    start, end = anchors
    delta = [b - a for a, b in zip(start, end, strict=True)]
    times = {0.0, 1.0}
    for j, v in enumerate(delta):
        if v:
            for side in [j, j + 2]:
                t = (tile[side] - start[j]) / v
                if 0 < t < 1:
                    times.add(t)
    old = sorted(times)
    for lo, hi in zip(old, old[1:]):
        d = p = 0.0
        for j, v in enumerate(delta):
            at = start[j] + (lo + hi) * 0.5 * v
            border = min(tile[j + 2], max(tile[j], at))
            if border != at:
                d += v * v
                p += v * (border - start[j])
        if d:
            times.add(min(hi, max(lo, p / d)))
    return any(
        sum(
            max(0, tile[j] - u, u - tile[j + 2]) ** 2
            for j, u in enumerate(
                [p + t * v for p, v in zip(start, delta, strict=True)]
            )
        )
        < (width // 2) ** 2
        for t in times
    )


def stroke_indices(q, info):
    """Only fully enumerated differences can classify regressions."""
    records = info.get("stroke_indices")
    if not records:
        need("same_component" not in info, "missing channel index")
        return None
    need(
        q.get("detail") is True and records["order"] == ["net", "layer", "segment"],
        "channel index layout",
    )
    hot = {
        k
        for part in q["board"]["parts"]
        for n, k in part["bind"].items()
        if q["conditions"]["watts"].get(part["id"] + "." + n, 0) > 0
    }
    inventory = {
        (r["net"], layer, i)
        for r in q["routes"]
        if r["net"] in hot
        for i, (_, _, layer) in enumerate(r["lines"])
    }
    need(len(inventory) == info["segments"], "duplicate network")
    groups = []
    for name in ("separated", "ambiguous_or_void"):
        entries = records[name]
        need(
            len(entries) == min(info[name], 4096)
            and all(
                len(entry) == 3 and type(entry[1]) is int and type(entry[2]) is int
                for entry in entries
            ),
            "index count",
        )
        listed = {tuple(v) for v in entries}
        need(len(entries) == len(listed) and listed <= inventory, "nonexistent index")
        groups.append(listed)
    missing, unknown = groups
    need(
        missing.isdisjoint(unknown)
        and integer(info["same_component"])
        + info["separated"]
        + info["ambiguous_or_void"]
        == len(inventory),
        "channel partition",
    )
    head = records["separated"][:12]
    need(
        [tuple(row) for row in head]
        == [stroke(q, row) for row in info["first_separations"]],
        "trace order",
    )
    cut = max(info["separated"], info["ambiguous_or_void"]) > 4096
    need(records["truncated"] is cut, "index cutoff")
    if cut:
        return None
    return dict(
        separated=missing, ambiguous=unknown, same=inventory - missing - unknown
    )


def transitions(q, first, last):
    a = stroke_indices(q, first)
    b = stroke_indices(q, last)
    if a is None or b is None:
        return dict(indexed=False)
    return dict(
        indexed=True,
        **{f"{u}_to_{v}": [list(x) for x in sorted(a[u] & b[v])] for u in a for v in b if u != v},
    )


def decision(q, info, grid, post=False):
    c = q["conditions"]
    b = q["board"]
    step = c["pitch_um"]
    layers = len(b["copper"])
    cells = layers * len(grid[0])
    cap = min(
        60000 if q.get("matrices") else 300000,
        32000000 // max(1, sum(len(r["vias"]) for r in q["routes"])),
    )
    cost = layers * ((step + 49) // 50) ** 2
    nx = b["size"][0] // step
    count = c["channel_parents"]
    need(cells <= cap, "pilot budget")
    for key, v in [
        ("node_cap", cap),
        ("upper_cost_per_parent", cost),
        ("available", (cap - cells) // cost),
        ("requested", count),
    ]:
        need(integer(info[key]) == v, "budget " + key)
    net_power = {}
    for p in b["parts"]:
        for pin, k in p["bind"].items():
            watts = c["watts"].get(p["id"] + "." + pin, 0)
            if watts > 0:
                net_power[k] = net_power.get(k, 0.0) + watts
    total = sum(len(r["lines"]) for r in q["routes"] if r["net"] in net_power)
    need(
        integer(info["segments"]) == total
        and info["mesh_qualified"] is False
        and info["selection_performed"] is (not post),
        "inventory",
    )
    lost = integer(info["separated"])
    need(
        lost + integer(info["ambiguous_or_void"]) <= total
        and len(info["first_separations"]) == min(lost, 12),
        "coverage",
    )
    gaps = {stroke(q, r) for r in info["first_separations"]}
    need(
        len(gaps) == len(info["first_separations"])
        and all(k in net_power for k, _, _ in gaps),
        "missing inventory",
    )
    parts = stroke_indices(q, info)
    if parts is not None:
        gaps = parts["separated"]
    hits = integer(info["successful_trials"])
    attempt = integer(info["attempts"])
    ranked = info["ranked"]
    ids = info["xy_indices"]
    need(
        hits <= attempt <= 1024
        and len(ranked) == min(hits, 12)
        and integer(info["visited"]) <= 4000000
        and integer(info["work"]) <= 2000000
        and type(info["search_truncated"]) is bool,
        "search accounting",
    )
    need(
        all(type(v) is int for v in ids)
        and len(set(ids))
        == len(ids)
        == integer(info["selected"])
        <= min(hits, count, (cap - cells) // cost),
        "address budget",
    )
    if post:
        need(not attempt and not ids and not info["search_truncated"], "post search")
        return gaps
    eligible = {
        x // step + nx * (y // step) for x, y, u, v in grid[0] if u - x == v - y == step
    }
    previous = None
    holes = [(r["net"], v) for r in q["routes"] for v in r["vias"]]
    for entry in ranked:
        line = entry["stroke"]
        name = stroke(q, line)
        need(name in gaps or (parts is None and lost > 12), "score for intact route")
        k, layer, i = name
        parent = integer(entry["parent"])
        need(parent in eligible, "inactive parent")
        x, y = parent % nx * step, parent // nx * step
        tile = (x, y, x + step, y + step)
        need(tile_hits(tile, line["anchors"], line["width_um"]), "parent off conductor")
        plane = b["planes"].get(str(layer))
        for via_net, v in holes:
            m, n = v["at"]
            radius = max(v["tool"], v["anti"] if plane and plane != via_net else 0) / 2
            need(
                max(x - m, m - x - step, 0) ** 2 + max(y - n, n - y - step, 0) ** 2
                >= radius**2,
                "trial drill overlap",
            )
        direct = number(entry["source_side_w"])
        power = number(entry["source_net_w"])
        series = number(entry["path_series_k_w"])
        need(
            0 <= direct <= sum(net_power.values()) + 1e-9
            and abs(net_power[k] - power) < 1e-9
            and series > 0,
            "nonphysical priority",
        )
        order = (-direct, -power, series, parent)
        need(previous is None or previous <= order, "rank inversion")
        previous = order
    need(all(i in eligible for i in ids), "ineligible selected parent")
    if hits and info["available"]:
        need(ids and ids[0] == ranked[0]["parent"], "top decision")
    if hits <= 12:
        need(set(ids) <= {v["parent"] for v in ranked}, "unranked address")
    return gaps


def compare(src, requests, answers):
    first, dry, final = requests
    old, diagnostic, after = answers
    need(
        digest(requests) == digest(inputs(first, dry["conditions"]["channel_parents"])),
        "request drift",
    )
    need(
        digest(src["board"]) == digest(first["board"])
        and digest(src["routes"]) == digest(first["routes"]),
        "copper drift",
    )
    for q, r in zip(requests, answers, strict=True):
        need(
            q["conditions"]["basis"] == r["basis"]
            and r["board"] == src["key"]
            and "flux_refinement" not in r
            and r["iteration_log"][0]["warm"] is False,
            "origin",
        )
        need(
            r["refined"]["face_copper"]["qualified"] is False
            and "wall_anchor" in r["refined"]["face_copper"],
            "face scope",
        )
    need("channel_refinement" not in old, "pilot scope")
    d = diagnostic["channel_refinement"]
    f = after["channel_refinement"]
    need(d["applied"] is False and d["mode"] == "diagnostic", "mode")
    need(
        digest(
            {
                k: v
                for k, v in diagnostic.items()
                if k not in ("basis", "channel_refinement")
            }
        )
        == digest({k: v for k, v in old.items() if k != "basis"}),
        "diagnosis changed pilot",
    )
    trial = {k: v for k, v in d.items() if k not in ("applied", "mode")}
    need(
        digest(trial)
        == digest(
            {
                k: v
                for k, v in f.items()
                if k not in ("applied", "baseline", "after", "delta_k", "reason")
            }
        ),
        "different selection",
    )
    grid = coarse.mesh(first, first["conditions"])
    decision(dry, d, grid)
    expected = {k: old[k] for k in flux.FIELDS}
    expected.update(cells=len(grid[0]) * len(first["board"]["copper"]), active=grid[1])
    need(digest(f["baseline"]) == digest(expected), "pilot substitution")
    area = film.surface(first["board"], first["routes"])
    base = coarse.validate(first, src["key"], old, grid)
    flux.screen(old)
    film.check(first, old, src["key"], area)
    ids = f["xy_indices"]
    if not ids:
        need(
            f["applied"] is False
            and after["status"] == "refinement_unavailable"
            and after["ok"] is False
            and "after" not in f
            and "delta_k" not in f,
            "unavailable promoted",
        )
        ignore = {"basis", "status", "ok", "channel_refinement"}
        need(
            digest({k: v for k, v in old.items() if k not in ignore})
            == digest({k: v for k, v in after.items() if k not in ignore}),
            "unavailable drift",
        )
        return dict(pilot=base, ids=[], rebuild="UNAVAILABLE", qualified=False)
    need(
        f["applied"] is True
        and abs(after["max_rise_k"] - old["max_rise_k"] - number(f["delta_k"])) < 1e-10,
        "pilot delta",
    )
    enlarged = flux.expanded(final, final["conditions"], grid, ids)
    decision(final, f["after"], enlarged, True)
    fresh = coarse.validate(final, src["key"], after, enlarged)
    flux.screen(after)
    result = film.check(final, after, src["key"], area)
    need(
        fresh["cells"] > base["cells"]
        and after["thermal"]["nodes"] == fresh["cells"]
        and old["thermal"]["nodes"] == base["cells"],
        "unchanged matrix",
    )
    return dict(
        pilot=base,
        rebuilt=fresh,
        ids=ids,
        delta_k=f["delta_k"],
        rebuild="APPLIED",
        hottest=result["cell_hits"],
        separated=[f["separated"], f["after"]["separated"]],
        transitions=transitions(final, f, f["after"]),
        ambiguous=[d["ambiguous_or_void"], f["after"]["ambiguous_or_void"]],
        truncated=d["search_truncated"],
        qualified=False,
    )


def controls(src, requests, answers):
    # Inputs and summary mutations are checked before rebuilding large grids.
    checks = []
    for tag, idx, key, value in [
        ("wrong package", 1, "board", "wrong"),
        ("mixed baseline", 1, "max_rise_k", answers[1]["max_rise_k"] + 0.1),
        ("substituted request", 2, "basis", "wrong"),
    ]:
        edited = list(answers)
        edited[idx] = dict(edited[idx], **{key: value})
        try:
            compare(src, requests, edited)
        except ValueError as e:
            checks.append([tag, str(e)])
        else:
            raise ValueError(tag + " accepted")
    forged = list(requests)
    c = forged[2]["conditions"]
    forged[2] = bind(unsigned(forged[2], h_w_m2k=c["h_w_m2k"] + 1))
    try:
        compare(src, forged, answers)
    except ValueError as e:
        checks.append(["rebound conditions", str(e)])
    else:
        raise ValueError("condition spoof")
    info = answers[1]["channel_refinement"]
    grid = coarse.mesh(requests[0], requests[0]["conditions"])
    for tag, key, v in [
        ("qualified", "mesh_qualified", True),
        ("budget", "node_cap", info["node_cap"] + 1),
        ("unknown", "ambiguous_or_void", info["segments"] + 1),
        ("out of board", "xy_indices", [10**8]),
    ]:
        fake = dict(info, **{key: v})
        try:
            decision(requests[1], fake, grid)
        except ValueError as e:
            checks.append([tag, str(e)])
        else:
            raise ValueError(tag + " accepted")
    if info["ranked"]:
        fake = deepcopy(info)
        fake["ranked"][0]["path_series_k_w"] = -1
        try:
            decision(requests[1], fake, grid)
        except ValueError as e:
            checks.append(["negative resistance", str(e)])
        else:
            raise ValueError("score accepted")
    if "stroke_indices" in info:
        fake = deepcopy(info)
        fake["same_component"] += 1
        try:
            decision(requests[1], fake, grid)
        except ValueError as e:
            checks.append(["unknown credited", str(e)])
        else:
            raise ValueError("coverage spoof")
        fake = deepcopy(info)
        fake["stroke_indices"]["truncated"] = not fake["stroke_indices"]["truncated"]
        try:
            decision(requests[1], fake, grid)
        except ValueError as e:
            checks.append(["truncation spoof", str(e)])
        else:
            raise ValueError("truncation spoof")
    return checks


def review(pkg, folders):
    src, _, peak = flux.source(pkg)
    queries = [read(p / "req.json") for p in folders]
    results = [read(p / "res.json") for p in folders]
    c = queries[0]["conditions"]
    old = flux.requests(src, peak, c["pitch_um"], c["h_w_m2k"])[0]
    expected = bind(unsigned(old, face_copper=True, wall_anchor=True))
    need(digest(expected) == digest(queries[0]), "wrong pressure")
    data = compare(src, queries, results)
    return dict(
        board=src["key"],
        comparison=data,
        controls=controls(src, queries, results),
        hashes=[[sha(p / name) for name in ("req.json", "res.json")] for p in folders],
        scope="Offline pilot and selected XY partition check, film and energy consistency. Does not regenerate all single-parent trials, certify mesh or prove measured temperature.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("pkg", type=Path)
    p.add_argument("folders", nargs=3, type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    out = review(args.pkg, args.folders)
    save(args.output, out)
    print(out["board"], out["comparison"]["rebuild"], len(out["controls"]))
