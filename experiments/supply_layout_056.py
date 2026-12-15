"""Bounded ECO geometry probe. Does not read or reuse any source copper route."""

import argparse
import itertools as it
import json
from math import hypot
from pathlib import Path
import supply_trials_056 as v


def turn(x, y, angle):
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle]


def pose(p, x, y, r):
    pkg = p["package"]
    v.need(
        not p["bottom"] and not pkg.get("body_offset"), "unsupported bottom or offset"
    )
    u, w = map(abs, turn(*pkg["body"], r))
    court = pkg["court"] + pkg["tolerance"]
    shape = (x, y, u / 2 + court, w / 2 + court)
    pads = {}
    for k, _, _, xy, key in pkg["sites"]:
        land = pkg["lands"][key]
        v.need(
            not any(land.get(z) for z in ["extra_copper_um", "pth_um", "vip_um"]),
            "unsupported contact",
        )
        a, b = turn(*xy, r)
        sizes = [tuple(abs(t) / 2 for t in turn(*land[j], r)) for j in ["size", "mask"]]
        pads[p["id"] + "." + k] = (x + a, y + b, *sizes)
    return {"id": p["id"], "centre": [x, y], "rotation": r, "box": shape, "pads": pads}


def gap(a, b, j):
    return hypot(*(max(0, abs(a[k] - b[k]) - a[j][k] - b[j][k]) for k in [0, 1]))


def pair(p, q):
    x, y, u, h = p["box"]
    X, Y, U, H = q["box"]
    dx, dy = abs(X - x), abs(Y - y)
    if dx <= u + U and dy <= h + H:
        return False
    # Broadphase bound from actual contact extents, not nominal body.
    if (
        dx > p["reach"][0] + q["reach"][0] + 150
        or dy > p["reach"][1] + q["reach"][1] + 150
    ):
        return True
    return all(
        gap(a, b, 2) >= 150 and gap(a, b, 3) >= 80
        for a, b in it.product(p["pads"].values(), q["pads"].values())
    )


def model(p, x, y, r):
    q = pose(p, x, y, r)
    q["reach"] = [
        max(
            abs(t[k] - q["centre"][k]) + max(t[2][k], t[3][k])
            for t in q["pads"].values()
        )
        for k in [0, 1]
    ]
    return q


def near(q, scene, rules):
    pts = q["pads"]
    for p, n, d in rules:
        if p in pts:
            a, z = pts[p], n
        elif n in pts:
            a, z = pts[n], p
        else:
            continue
        other = z.split(".")[0]
        if other not in scene:
            continue
        target = scene[other]["pads"][z]
        if hypot(a[0] - target[0], a[1] - target[1]) > d:
            return False
    return True


def free(q, scene, board):
    x, y, u, h = q["box"]
    X, Y = board["size"]
    e = board["rules"]["edge_um"]
    if min(x - u, y - h, X - x - u, Y - y - h) < 300:
        return False
    if any(
        min(a - c[0], X - a - c[0], b - c[1], Y - b - c[1]) < e
        for a, b, c, _ in q["pads"].values()
    ):
        return False
    return all(pair(q, p) for p in scene.values())


def seek(src, trial, reserve_um=0):
    board = src["board"]
    parts = v.index(trial["parts"], "id")
    old = v.index(board["parts"], "id")
    rules = trial["rules"]
    v.need(
        not board["locked"]
        and not board["npth"]
        and all(
            not rules[k]
            for k in [
                "fixed",
                "rotation",
                "no_body",
                "exclusion",
                "clearance",
                "attract",
            ]
        ),
        "unsupported search rules",
    )
    scene = {k: model(p, *old[k]["at"], old[k]["rot"]) for k, p in parts.items()}
    grid = board["grid"]
    v.need(100 <= grid <= 250, "trial budget")
    targets = [(a, b, d - reserve_um) for a, b, d in rules["near"]]
    summary = []
    moved = set()
    for rail, bank in sorted(trial["power_banks"].items()):
        rid = bank["id"]
        cid = bank["cout"]
        split = src["supply_audit"]["split"]
        pre = (
            split["preload"]
            if rid == split["reg"]
            else src["supply_audit"]["preload"]["id"]
        )
        mutable = {rid, cid, pre}
        v.need(
            not mutable.intersection(moved | set(rules["window"])),
            "shared part or placement window",
        )
        limits = [d for p, n, d in rules["near"] if cid + ".1" in {p, n}]
        radius = min(limits)
        v.need(0 < radius <= 4000, "search radius")
        offsets = sorted(
            (x * x + y * y, x, y)
            for x in range(-(radius // grid) * grid, radius + 1, grid)
            for y in range(-(radius // grid) * grid, radius + 1, grid)
            if x * x + y * y <= radius**2
        )
        state = {k: p for k, p in scene.items() if k not in mutable}
        best = None
        cost = None
        tested = 0
        rotations = 0
        for angle in (0, 90, 180, 270):
            reg = model(parts[rid], *old[rid]["at"], angle)
            if not near(reg, state, targets) or not free(reg, state, board):
                continue
            rotations += 1
            fixed = state | {rid: reg}

            def choices(key, allow):
                x, y = old[key]["at"]
                start = old[key]["rot"]
                rotated = sorted((0, 90, 180, 270), key=lambda r: r != start)
                for delta, i, j in offsets if allow else [(0, 0, 0)]:
                    if cost and delta > cost[0]:
                        break
                    for r in rotated if allow else [start]:
                        q = model(parts[key], x + i, y + j, r)
                        if near(q, fixed, targets) and free(q, fixed, board):
                            yield delta, r != start, q

            # A second component is released only if the first search fails.
            for release in (False, True):
                anchors = list(choices(pre, release))
                if not anchors:
                    continue
                for c, changed, cap in choices(cid, True):
                    for q, pr, bias in anchors:
                        if cost and c + q > cost[0]:
                            break
                        tested += 1
                        if not pair(cap, bias):
                            continue
                        if not near(cap, {pre: bias}, targets):
                            continue
                        score = (
                            c + q,
                            int(changed) + int(pr),
                            angle != old[rid]["rot"],
                        )
                        if cost is None or score < cost:
                            cost = score
                            best = {rid: reg, cid: cap, pre: bias}
                if best:
                    break
        if not best:
            return {
                "status": "NO_LOCAL_FIT",
                "rail": rail,
                "trials": tested,
                "accepted": False,
            }
        scene.update(best)
        moved.update(mutable)
        summary.append(
            {
                "rail": rail,
                "rotations": rotations,
                "pair_trials": tested,
                "changes": [
                    {
                        "id": key,
                        "delta_um": [
                            a - b for a, b in zip(p["centre"], old[key]["at"])
                        ],
                        "rot": p["rotation"],
                    }
                    for key, p in best.items()
                ],
            }
        )
    pts = {k: v for p in scene.values() for k, v in p["pads"].items()}
    nearest = [
        d - hypot(pts[p][0] - pts[n][0], pts[p][1] - pts[n][1])
        for p, n, d in rules["near"]
    ]
    local = [
        (delta, a, b)
        for delta, (a, b, _) in zip(nearest, rules["near"], strict=True)
        if a.split(".")[0] in moved or b.split(".")[0] in moved
    ]
    edges = []
    for a, b in it.combinations(scene, 2):
        if a not in moved and b not in moved:
            continue
        if not pair(scene[a], scene[b]):
            return {"status": "PAIR_CONFLICT", "ids": [a, b], "accepted": False}
        for i, j in it.product(scene[a]["pads"], scene[b]["pads"]):
            edges.append((gap(pts[i], pts[j], 2), gap(pts[i], pts[j], 3), i, j))
    distance_ok = all(
        lo
        <= hypot(*(x - y for x, y in zip(scene[a]["centre"], scene[b]["centre"])))
        <= hi
        for a, b, lo, hi in rules["distance"]
    )
    return {
        "status": "LOCAL_GEOMETRY_ONLY"
        if distance_ok and min(nearest) >= 0
        else "DISTANCE_CONFLICT",
        "changes": summary,
        "all_near_um_min_margin": min(nearest),
        "closest_overall_terminals": rules["near"][nearest.index(min(nearest))][:2],
        "affected_near_minimum": min(local),
        "local_search_reserve_um": reserve_um,
        "min_copper_um": min(e[0] for e in edges),
        "min_mask_web_um": min(e[1] for e in edges),
        "pairs": len(edges),
        "uses_old_routes": False,
        "accepted": False,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("trials", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    raw = args.source.read_bytes()
    s = json.loads(raw)
    t = json.loads(args.trials.read_bytes())
    v.need(t["source_sha256"] == v.sha(raw), "stale source")
    reports = v.audit(s, t, v.load())
    for row, trial in zip(reports, t["alternatives"], strict=True):
        row["assembly"] = seek(s, trial)
        row["extra_grid"] = seek(s, trial, s["board"]["grid"])
    obj = {
        "source_sha256": v.sha(raw),
        "trial_sha256": v.sha(args.trials.read_bytes()),
        "checks": reports,
        "scope": "Local re-placement of affected geometry only. Existing courts. Copper and solder mask pad rectangles without routes. No DRC, thermal, EP or production approval.",
    }
    args.out.write_bytes((json.dumps(obj, indent=2, sort_keys=True) + "\n").encode())
