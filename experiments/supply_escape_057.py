"""Reconstruct the pad escape search from a nominal layout, not its final coordinates."""

from math import hypot
from itertools import product
import supply_layout_056 as layout
from supply_trials_056 import need


def metric(a, b):
    x, y = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(x, y) + 414 * min(x, y) // 1000


def tails(p, z):
    x, y = z[0] - p[0], z[1] - p[1]
    d = min(abs(x), abs(y))
    i = d * ((x > 0) - (x < 0))
    j = d * ((y > 0) - (y < 0))
    return ((z[0] - i, z[1] - j), (p[0] + i, p[1] + j), (p[0], z[1]), (z[0], p[1]))


def boxpt(a, p, h):
    x = max(0, abs(a[0] - p[0]) - p[h][0])
    y = max(0, abs(a[1] - p[1]) - p[h][1])
    return x * x + y * y


def linept(p, a, b):
    x, y = b[0] - a[0], b[1] - a[1]
    u, v = p[0] - a[0], p[1] - a[1]
    s = x * x + y * y
    t = x * u + y * v
    if t <= 0:
        return u * u + v * v
    if t >= s:
        return (x - u) ** 2 + (y - v) ** 2
    return (u * y - v * x) ** 2 / s


def orient(p, q, r):
    return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])


def linebox(a, b, p, margin):
    x, y = p[:2]
    u, v = p[2]
    dx = max(min(a[0], b[0]) - x - u, x - u - max(a[0], b[0]), 0)
    dy = max(min(a[1], b[1]) - y - v, y - v - max(a[1], b[1]), 0)
    if dx * dx + dy * dy >= margin * margin:
        return True
    if a[0] == b[0] or a[1] == b[1]:
        return False
    if boxpt(a, p, 2) < margin * margin or boxpt(b, p, 2) < margin * margin:
        return False
    if (
        dx == dy == 0
        and abs(orient(a, b, p)) <= abs(a[0] - b[0]) * v + abs(a[1] - b[1]) * u
    ):
        return False
    return all(
        linept((x + i, y + j), a, b) >= margin * margin
        for i in [-u, u]
        for j in [-v, v]
    )


def build(board):
    return {x["id"]: layout.model(x, *x["at"], x["rot"]) for x in board["parts"]}


def padmap(scene):
    return {k: v for x in scene.values() for k, v in x["pads"].items()}


def bindings(board):
    return {r["id"] + "." + k: v for r in board["parts"] for k, v in r["bind"].items()}


def geometry(b, scene, x, reserve):
    left = {k: v for k, v in scene.items() if k != x["id"]}
    rules = [(a, z, d - reserve) for a, z, d in b["rules"]["near"]]
    if not layout.free(x, left, b) or not layout.near(x, left, rules):
        return False
    for i, j, lo, hi in b["rules"]["distance"]:
        if x["id"] in (i, j):
            other = left[j if x["id"] == i else i]["centre"]
            if not lo <= hypot(*(q - r for q, r in zip(other, x["centre"]))) <= hi:
                return False
    return True


def entries(trial, bank):
    terminals = set(bank["ports"]["input"] + bank["ports"]["output"])
    rows = [
        (x, row["capacitor"], row["max_route_um"])
        for row in trial["bypass_banks"]
        for x in row["supply_contacts"]
        if x in terminals
    ]
    need(
        {x for x, _, _ in rows} == terminals and len(rows) == len(terminals),
        "unbound bank",
    )
    return rows


def rate(variant, deck, links, binding):
    pins = padmap(variant)
    grid = deck["grid"]
    margin = deck["rules"]["edge_um"]
    w = deck["rules"]["width_um"]
    blocked, length, paths = 0, 0, 0
    for source, target, limit in links:
        key = binding[source]
        need(binding[target] == key, "wrong rail")
        width = w.get(key, deck["line"])
        need(width > 0 and not width % 2 and limit > 0, "width")
        p = pins[source][:2]
        t = pins[target][:2]
        length = max(length, metric(p, t))
        keep = width // 2 + margin
        gap = width // 2 + deck["gap"]
        # Only cull boxes that cannot intersect a legal launch corridor.
        pads = [
            v
            for k, v in pins.items()
            if binding.get(k) != key
            and all(abs(v[i] - p[i]) <= limit + gap + v[2][i] + grid for i in (0, 1))
        ]

        def clear(a, b):
            return a == b or (
                all(
                    keep <= min(a[i], b[i]) <= max(a[i], b[i]) <= deck["size"][i] - keep
                    for i in (0, 1)
                )
                and all(linebox(a, b, land, gap) for land in pads)
            )

        exits = 0
        for x, y in product((-1, 0, 1), repeat=2):
            for n in range(1, 9) if x or y else (0,):
                z = p[0] + x * n * grid, p[1] + y * n * grid
                if not clear(p, z):
                    break
                if any(
                    metric(p, z) + metric(z, m) + metric(m, t) <= limit
                    and clear(z, m)
                    and clear(m, t)
                    for m in tails(z, t)
                ):
                    exits += 1
                    break
        blocked += int(not exits)
        paths += exits
    return [blocked, length, -paths]


def promote(deck, proposal, plan):
    """Modify a freshly reproduced deck only. Every probe remains a target."""
    need(
        not deck["locked"]
        and not deck["rules"]["clearance"]
        and not deck["rules"]["exclusion"]
        and not deck["npth"],
        "unsupported clearance",
    )
    scene = build(deck)
    g = deck["grid"]
    binding = bindings(deck)
    reserve = plan["local_search_reserve_um"]
    used = 0
    for stage in plan["changes"]:
        bank = proposal["power_banks"][stage["rail"]]
        rid = bank["id"]
        links = entries(proposal, bank)
        part = next(x for x in deck["parts"] if x["id"] == rid)
        need(
            rid not in deck["rules"]["window"]
            and not deck["rules"]["fixed"]
            and not deck["rules"]["rotation"],
            "fixed pin bank",
        )
        x, y = part["at"]
        current = rate(scene, deck, links, binding)
        choices = [(current, 0, [0, 0])]
        attempts = admissible = 0
        if current[0]:
            for a, b in product(range(-8, 9), repeat=2):
                if not (a or b):
                    continue
                attempts += 1
                pose = layout.model(part, x + a * g, y + b * g, part["rot"])
                if not geometry(deck, scene, pose, reserve):
                    continue
                admissible += 1
                score = rate(scene | {rid: pose}, deck, links, binding)
                if score[0] == 0:
                    choices.append((score, a * a + b * b, [a * g, b * g]))
        best, _, delta = min(choices)
        part["at"] = [x + delta[0], y + delta[1]]
        scene[rid] = layout.model(part, *part["at"], part["rot"])
        edit = next(t for t in stage["changes"] if t["id"] == rid)
        edit["delta_um"] = [i + j for i, j in zip(edit["delta_um"], delta, strict=True)]
        stage["escape_screen"] = dict(
            prior_at=[x, y],
            delta_um=delta,
            grid_steps=8,
            admissible=admissible,
            fully_open=len(choices) - 1,
            rank_before=current,
            rank_after=best,
            new_poses=attempts,
            exhausted=False,
            scope="independent_pad_launch_only",
        )
        used += attempts
    need(used <= deck["budget"], "too many position attempts")
    return used
