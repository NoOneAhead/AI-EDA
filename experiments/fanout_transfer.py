"""Independent terminal and work checks on a mechanical fanout transfer."""

from collections import Counter
from math import dist, hypot
from copy import deepcopy

from carrier_physical_061 import canonical, check


def moved(board, pins, routes, guide, record, policy):
    # Reconstruct mask obstacles directly from the final pin art. Rectangles
    # are axis-aligned after rotation. Discs need the opening radius too.
    def margin(pin, pt, diameter):
        (a, b), (x, y), aperture = pt, pin["at"], pin["land"]
        w, h = aperture["mask"]
        if aperture["rect"]:
            z = hypot(max(0, abs(x - a) - w / 2), max(0, abs(y - b) - h / 2))
        else:
            z = hypot(x - a, y - b) - w / 2
        return z - diameter / 2 - policy["mask_bridge"]

    fixed = {k for pair in board["coupled"] for k in pair["nets"]}
    fixed.update(k for a, b, _ in board["pairs"] for k in [a, b])
    tool, bore, land = board["through_um"]
    t0, b0, d0 = guide["through_um"]
    check(bore == b0 and tool <= t0 and land <= d0 and land - tool >= d0 - t0, "E_TRANSFER_DIAMETER")
    lookup = {r["net"]: r for r in routes}
    moves = record["moves"]
    affected = Counter()
    work = Counter(c["net"] for c in record["bends"])
    work.update(c["net"] for c in record["chamfers"])
    peak = 0
    for item in moves:
        k, i = item["net"], item["via"]
        check(
            k in lookup and k not in fixed and type(i) is int and 0 <= i < len(lookup[k]["vias"]),
            "E_TRANSFER_OWNERSHIP",
        )
        barrel = lookup[k]["vias"][i]
        start, end = item["from"], item["to"]
        check(
            barrel["at"] == end
            and start != end
            and not barrel["vip"]
            and [barrel["tool"], barrel["finished"], barrel["land"]] == [tool, bore, land]
            and all(type(v) is int for v in start + end)
            and max(abs(a - b) for a, b in zip(start, end, strict=True)) <= min(25, (d0 - land) // 2 + 12)
            and dist(start, end) + board["line"] / 2 < land / 2,
            "E_TRANSFER_POSITION",
        )
        # The old location actually has to collide on the *new* board.
        check(
            min(margin(pin, start, land) for pin in pins) < -1e-7
            and min(margin(pin, end, land) for pin in pins) >= -1e-7,
            "E_TRANSFER_NEED",
        )

        def spent():
            # The meter charges the signed candidates actually examined,
            # including repeated axis and diagonal directions. Parallel
            # clearance translations are each one further operation.
            depth = max(abs(a - z) for a, z in zip(start, end, strict=True))
            deficit = -min(margin(pin, start, land) for pin in pins)
            trials = 0
            for radius in range(1, depth + 1):
                for low in range(radius + 1):
                    if radius**2 + low**2 < deficit**2 - 1e-8:
                        continue
                    for a, z in ((radius, low), (low, radius)):
                        for dx, dy in ((a, z), (-a, z), (a, -z), (-a, -z)):
                            trials += 1
                            if [start[0] + dx, start[1] + dy] == end:
                                return trials
            raise ValueError("invalid displacement")

        work[k] += spent()
        affected[k] += 1
        peak = max(peak, dist(start, end))
    check(
        len({(m["net"], m["via"]) for m in moves}) == len(moves)
        and len({tuple(m["from"]) for m in moves}) == len(moves)
        and type(record["work"]) is int
        and record["work"] >= len(moves),
        "E_TRANSFER_DUPLICATE",
    )
    check(record["work"] == sum(work.values()), "E_TRANSFER_CHARGE")
    return dict(
        count=len(moves),
        bends=len(record["bends"]),
        chamfers=sum(c["accepted"] is True for c in record["chamfers"]),
        charged=dict(work),
        affected=dict(affected),
        max_move_um=peak,
        work=record["work"],
        trace=canonical(record),
    )


def undo_chamfers(board, lookup, record):
    """Recover each timing edit and prove that no extra delay path remains."""
    matched = {net for a, z, _ in board["pairs"] for net in (a, z)}
    fixed = {net for p in board["coupled"] for net in p["nets"]} | set(board["locked"])
    width = board["line"]
    events = record["chamfers"]
    check(len(events) <= 64, "E_CHAMFER_COUNT")
    last = {}
    for event in reversed(events):
        net, i, c, accepted = (event[k] for k in ("net", "index", "corner", "accepted"))
        check(
            set(event) == {"net", "index", "corner", "accepted"}
            and net in matched - fixed
            and net in lookup
            and net not in board["rules"]["clearance"]
            and type(i) is int
            and i > last.get(net, 0)
            and type(accepted) is bool
            and len(c) == 2
            and all(type(x) is int for x in c),
            "E_CHAMFER_OWNER",
        )
        last[net] = i
        r = lookup[net]
        lines = r["lines"]
        check(not r.get("width_um") and i + 1 + (not accepted) < len(lines), "E_CHAMFER_INDEX")
        p, q, l = lines[i]
        if accepted:
            lines[i : i + 1] = [[p, c, l], [c, q, l]]
        x, y, z, w = lines[i - 1 : i + 3]
        a, b, l = x
        d, t, h = w

        def direction(u, v):
            return tuple((s > r) - (s < r) for r, s in zip(u, v, strict=True))

        check(
            y == [b, c, l]
            and z == [c, d, l]
            and h == l
            and 1 < l < len(board["copper"])
            and str(l) not in board["planes"]
            and b != d
            and direction(a, b) == direction(c, d)
            and direction(d, t) == direction(b, c)
            and ((b[0] == c[0] and c[1] == d[1]) or (b[1] == c[1] and c[0] == d[0]))
            and dist(b, c) == dist(c, d) > width
            and dist(b, d) < width + board["gap"]
            and all(v["at"] not in (b, c, d) for v in r["vias"])
            and not any(
                k == l and j not in range(i - 1, i + 3) and (u in (b, c, d) or v in (b, c, d))
                for j, (u, v, k) in enumerate(lines)
            ),
            "E_CHAMFER_GEOMETRY",
        )


def undo_bends(board, lookup, record):
    """Infer the orthogonal channel from its neighbouring corners and verify the blocker."""
    timed = {net for p in board["coupled"] for net in p["nets"]}
    timed.update(net for a, b, _ in board["pairs"] for net in (a, b))
    radius = (board["through_um"][2] + board["line"] + 1) // 2 + board["gap"]
    owners = set()
    for event in reversed(record["bends"]):
        net, i = event["net"], event["at"]
        check(
            net in lookup and net not in timed and type(i) is int and (net, i) not in owners, "E_BEND_OWNER"
        )
        owners.add((net, i))
        lines = lookup[net]["lines"]
        check(0 < i < len(lines) - 1, "E_BEND_INDEX")
        a, z, layer = event["from"]
        step = event["shift"]
        check(
            all(type(v) is int for v in [*a, *z, *step, layer])
            and len(step) == 2
            and 1 < layer < len(board["copper"])
            and step.count(0) == 1
            and max(map(abs, step)) <= 25,
            "E_BEND_SIZE",
        )
        j = step.index(0)
        k = 1 - j
        x, y = ([p[t] + step[t] for t in (0, 1)] for p in (a, z))
        u, c, first = lines[i - 1]
        d, v, last = lines[i + 1]
        lo, hi = sorted((u[k], v[k]))
        check(
            first == layer == last
            and a[k] == z[k]
            and a[j] != z[j]
            and u[j] == a[j]
            and v[j] == z[j]
            and lo < a[k] < hi
            and lo < x[k] < hi
            and c == x
            and d == y
            and lines[i] == [x, y, layer]
            and all(h["at"] not in (a, z) for h in lookup[net]["vias"])
            and not any(
                s == layer and n not in (i - 1, i, i + 1) and (p in (a, z) or q in (a, z))
                for n, (p, q, s) in enumerate(lines)
            ),
            "E_BEND_GEOMETRY",
        )
        check(
            any(
                move["net"] != net
                and min(a[j], z[j]) < move["to"][j] < max(a[j], z[j])
                and abs(move["from"][k] - a[k]) >= radius
                and abs(move["to"][k] - a[k]) < radius
                and abs(move["to"][k] - x[k]) == radius
                for move in record["moves"]
            ),
            "E_BEND_BLOCKER",
        )
        lines[i - 1 : i + 2] = [[u, a, layer], [a, z, layer], [z, v, layer]]


def restore(board, prior, record, guide, policy):
    from delivery_042 import json_hash as stamp

    check(stamp(prior) == record["after"], "E_TRANSFER_FINAL")
    rows = deepcopy(prior)
    lookup = {r["net"]: r for r in rows}
    undo_chamfers(board, lookup, record)
    undo_bends(board, lookup, record)
    index = {}
    for m in record["moves"]:
        index.setdefault(m["net"], {})[tuple(m["from"])] = m["to"]
        lookup[m["net"]]["vias"][m["via"]]["at"] = m["from"]
    check(index.keys() == record["joins"].keys(), "E_TRANSFER_JOIN_OWNER")
    for name, changes in index.items():
        lines = lookup[name]["lines"]
        joined = record["joins"][name]
        n = joined["count"]
        check(type(n) is int and 0 <= n <= len(lines), "E_TRANSFER_SIZE")
        restored = set()
        for i, old in joined["restore"]:
            check(type(i) is int and 0 <= i < n and i not in restored and old != lines[i], "E_TRANSFER_INDEX")
            restored.add(i)
            before, after = old[:2], lines[i][:2]
            check(
                old[2] == lines[i][2]
                and all(a == z or changes.get(tuple(a)) == z for a, z in zip(before, after, strict=True)),
                "E_TRANSFER_SEGMENT",
            )
            lines[i] = old
        for a, z, _ in lines[n:]:
            check(
                any(
                    max(dist(a, p), dist(z, p)) + board["line"] / 2 < board["through_um"][2] / 2
                    for p in changes.values()
                ),
                "E_TRANSFER_STUB",
            )
        del lines[n:]
    tool, bore, diameter = guide["through_um"]
    for r in rows:
        for v in r["vias"]:
            check(
                v["drill"] == "through"
                and not v["filled"]
                and not v["vip"]
                and [v[k] for k in ("tool", "finished", "land")] == board["through_um"],
                "E_TRANSFER_BARREL",
            )
            v.update(
                tool=tool,
                finished=bore,
                land=diameter,
                plate=(tool - bore) // 2,
                anti=max(diameter + 2 * board["gap"], tool + 2 * policy["hole_gap"]),
            )
    check(stamp(rows) == record["before"], "E_TRANSFER_ORIGINAL")


def audit(source, root, prior, mutate=False):
    import readback_034 as rb
    from pathlib import Path

    req, sol, stock = source["request"], source["solution"], source["fine_stock"]
    b = sol["board"]
    policy = rb.reference(Path(root) / "library/hdi/index.json")["entries"][b["process"]]
    guide = req["bus_seed_stack"]["fanout"]
    check(
        {k: v for k, v in guide.items() if k != "prior"} == stock["fanout"] and guide["prior"],
        "E_TRANSFER_SOURCE",
    )
    from carrier_window_061 import memory_records

    records = memory_records(Path(root) / "library", source)
    expected = {}
    for part in b["parts"]:
        name = part["mpn"]
        if not part.get("package") or name not in records:
            continue
        card = records[name]
        for key, vv in part["package"]["lands"].items():
            if not vv["rect"] or vv["smd"] or card.get("ep"):
                continue
            base = card.get("mask_clearance_um", 30)
            if base < guide["floor_um"]:
                expected.setdefault(name, {})[key] = base
    check(canonical(expected) == canonical(guide["prior"]), "E_TRANSFER_OPENINGS")
    rounds = sol["diagnostic"]["rounds"]
    slots = [i for i, row in enumerate(rounds) if "fanout_transfer" in row]
    check(len(slots) == 1 and slots[0] > 0, "E_TRANSFER_MISSING")
    row = rounds[slots[0]]
    seeds = [r for r in rounds[: slots[0]] if "seed_stack" in r]
    v = row["fanout_transfer"]
    check(
        len(seeds) == 1
        and row["launch"] == seeds[0]["target"]
        and row["target"] == sol["key"]
        and row["unresolved"] == v["unresolved"] == []
        and row["expanded"] - rounds[slots[0] - 1]["expanded"] == v["work"] >= 0
        and row["expanded"] <= sol["expanded"]
        and v["before"] != v["after"],
        "E_TRANSFER_LEDGER",
    )

    def verify(x):
        result = moved(b, sol["pins"], prior, guide, x, policy)
        restore(b, prior, x, guide, policy)
        return result

    info = verify(v)
    check(all(n <= sol["diagnostic"]["work"][k] for k, n in info["charged"].items()), "E_TRANSFER_CHARGE")
    bad = {}
    if mutate and v["moves"]:
        from usb_parts_032 import rejects

        for name, field, value in (
            ("shift", "to", [0, 0]),
            ("owner", "via", -1),
            ("no_motion", "from", v["moves"][0]["to"]),
        ):
            forged = deepcopy(v)
            forged["moves"][0][field] = value
            bad[name] = rejects(lambda: verify(forged))
        forged = deepcopy(v)
        forged["moves"].append(deepcopy(v["moves"][0]))
        bad["duplicate"] = rejects(lambda: verify(forged))
        forged = deepcopy(v)
        forged["moves"].pop()
        bad["deletion"] = rejects(lambda: verify(forged))
        forged = deepcopy(v)
        forged["before"] = "0" * 64
        bad["initial_copper"] = rejects(lambda: verify(forged))
        forged = deepcopy(v)
        forged["work"] += 1
        bad["charge"] = rejects(lambda: verify(forged))
        if v["bends"]:
            for key, value in (("at", 0), ("shift", [0, 0]), ("net", "")):
                forged = deepcopy(v)
                forged["bends"][0][key] = value
                bad["bend_" + key] = rejects(lambda: verify(forged))
            forged = deepcopy(v)
            forged["bends"] = []
            forged["work"] -= len(v["bends"])
            bad["lost_bend"] = rejects(lambda: verify(forged))
    if mutate and v["chamfers"]:
        from usb_parts_032 import rejects

        for key, val in (
            ("index", 0),
            ("net", ""),
            ("corner", [0, 0]),
            ("accepted", not v["chamfers"][0]["accepted"]),
        ):
            forged = deepcopy(v)
            forged["chamfers"][0][key] = val
            bad["chamfer_" + key] = rejects(lambda: verify(forged))
        if info["chamfers"]:
            forged = deepcopy(v)
            forged["chamfers"] = []
            forged["work"] -= len(v["chamfers"])
            bad["lost_chamfer"] = rejects(lambda: verify(forged))
    return info, bad
