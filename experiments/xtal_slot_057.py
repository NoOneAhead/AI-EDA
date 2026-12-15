"""On the same face, derive geometric necessary conditions, with a separate relocation witness."""

from math import ceil, isqrt, hypot
from itertools import combinations
from clock_feedback_053 import need


def rotated(x, y, quarter):
    for _ in range(quarter):
        x, y = -y, x
    return x, y


def tighten(rect, circles):
    # Closed rectangle over-approximates circular proximity constraints. 1 um outward rounding.
    a, b, c, d = rect
    for _ in range(16):
        old = (a, b, c, d)
        for x, y, r in circles:
            if c < a or d < b:
                return None
            dx = max(0, a - x, x - c)
            dy = max(0, b - y, y - d)
            if dx * dx + dy * dy > r * r:
                return None
            rx = isqrt(r * r - dy * dy) + int(
                isqrt(r * r - dy * dy) ** 2 != r * r - dy * dy
            )
            ry = isqrt(r * r - dx * dx) + int(
                isqrt(r * r - dx * dx) ** 2 != r * r - dx * dx
            )
            a = max(a, x - rx)
            b = max(b, y - ry)
            c = min(c, x + rx)
            d = min(d, y + ry)
        if old == (a, b, c, d):
            break
    return (a, b, c, d) if c >= a and d >= b else None


def feasible_boxes(box, disks, obs):
    # Once protected bodies cannot move, tighten the near circles again in
    # each remaining closed box. Body boundaries are intentionally admissible.
    boxes = [box] if box else []
    for _, a, b, c, d in obs:
        nextboxes = []
        for xl, yl, xu, yu in boxes:
            if xl >= c or xu <= a or yl >= d or yu <= b:
                nextboxes.append((xl, yl, xu, yu))
                continue
            for small in [
                (xl, yl, a, yu),
                (c, yl, xu, yu),
                (max(xl, a), yl, min(xu, c), b),
                (max(xl, a), d, min(xu, c), yu),
            ]:
                sup = tighten(small, disks)
                if sup:
                    nextboxes.append(sup)
        boxes = nextboxes
    return boxes


def hits(rect, s):
    a, b, c, d = rect
    return [
        (ref, x, y, u, v)
        for ref, (x, y, u, v) in s.items()
        if x < c and u > a and y < d and v > b
    ]


def vertices(rect, obs):
    a, b, c, d = rect
    xs = {a, c}
    ys = {b, d}
    for _, x, y, u, v in obs:
        xs.update(i for i in (x, u) if a <= i <= c)
        ys.update(i for i in (y, v) if b <= i <= d)
    for p in sorted(xs):
        for q in sorted(ys):
            yield (
                (p, q),
                {
                    key: min(p - x, u - p, q - y, v - q)
                    for key, x, y, u, v in obs
                    if x < p < u and y < q < v
                },
            )


def summarize(rect, obs, protected):
    # A new vertex of the overlay is in no additional open rectangle. On a closed
    # overlay cell each obstacle's distance to the outside is concave, and so is the sum.
    points = list(vertices(rect, obs))
    eligible = [(p, d) for p, d in points if protected.isdisjoint(d)]
    if not eligible:
        return None
    p, d = min(eligible, key=lambda s: (sum(s[1].values()), len(s[1]), s[0]))
    k = min(len(z) for _, z in eligible)
    return dict(
        min_others=k,
        minimum_sets=sorted(set(tuple(z) for _, z in eligible if len(z) == k)),
        sum_distance_lower_um=sum(d.values()),
        relaxed_extremum_um=p,
        contributions_um=d,
    )


def analyze(deck, sheet, part, shape, mpn):
    items = {i["id"]: i for i in deck["parts"]}
    (y,) = [k for k, v in items.items() if v["mpn"] == part]
    package = items[y]
    pins = {p["id"]: p["at"] for c in sheet["parts"] for p in c["pins"]}
    contacts = [y + "." + k for k in package["bind"]]
    close = []
    for p, q, m in deck["rules"]["near"]:
        if q in contacts:
            p, q = q, p
        if p in contacts and q not in contacts:
            close.append((contacts.index(p), q, m))

    def owner(q):
        return q.split(".")[0]

    anchors = {owner(ref) for _, ref, _ in close}
    fixed = set(deck["rules"]["fixed"]) | set(deck["locked"])
    need(
        not fixed
        and not deck["rules"]["rotation"]
        and not deck["rules"]["exclusion"]
        and not deck["rules"]["no_body"],
        "locked or constrained geometry",
    )
    need(
        all(
            not t["package"].get("body_offset")
            and not t["bottom"]
            and t["rot"] % 90 == 0
            for t in items.values()
        ),
        "offset, face or rotation",
    )
    side = shape["pin_delta_abs_um"]
    need(side[0] % 2 == 0 and side[1] == 0, "axial two-terminal option")
    need(
        all(x % 2 == 0 for k in items for x in items[k]["package"]["body"]),
        "integer boxes",
    )

    def half(key, quarter, expanded):
        pkg = items[key]["package"]
        m, n = shape["body_max_um"] if key == y else pkg["body"]
        if expanded and key == y:
            m = max(m, side[0] + 6000)
        if quarter % 2:
            m, n = n, m
        guard = (pkg["court"] + pkg["tolerance"]) if expanded else 0
        return m // 2 + guard, n // 2 + guard

    at = {k: tuple(v["at"]) for k, v in items.items()}
    orientation = {k: v["rot"] // 90 for k, v in items.items()}

    def delta(i, n):
        return rotated((2 * i - 1) * (side[0] // 2), 0, n)

    def domain(
        n, expanded=False, shrink=0, anchored=False, free_rotate=False, release=()
    ):
        w, h = half(y, n, expanded)
        frame = (w, h, deck["size"][0] - w, deck["size"][1] - h)
        disks = []
        for j, q, m in close:
            px, py = pins[q]
            sx, sy = delta(j, n)
            key = owner(q)
            if key in release:
                continue
            reach = 0 if anchored else shrink
            if free_rotate and not anchored:
                a, b = at[key]
                reach += ceil(2 * hypot(px - a, py - b))
            disks.append((px - sx, py - sy, m + reach))
        obstacles = {}
        for key in sorted(items):
            if key == y:
                continue
            dx, dy = half(key, orientation[key], expanded)
            allowance = 0 if (anchored and key in anchors) else shrink
            if free_rotate and not (anchored and key in anchors):
                dx = dy = min(dx, dy)
            xx, yy = at[key]
            a = w + dx - allowance + int(expanded)
            b = h + dy - allowance + int(expanded)
            if min(a, b) > 0:
                obstacles[key] = (xx - a, yy - b, xx + a, yy + b)
        return frame, disks, obstacles

    def record(n):
        frame, disks, allobs = domain(n)
        box = tighten(frame, disks)
        point = at[y]
        gaps = {
            key: min(point[0] - a, c - point[0], point[1] - b, d - point[1])
            for key, (a, b, c, d) in allobs.items()
            if a < point[0] < c and b < point[1] < d
        }
        e = dict(
            rotation=n * 90,
            near_centers_and_radii_um=disks,
            original_center_overlap_depths_um=gaps,
            original_center_near_violation_count=sum(
                (x - point[0]) ** 2 + (z - point[1]) ** 2 > m * m for x, z, m in disks
            ),
            relaxed_center_box=box,
        )
        if box is not None:
            obs = hits(box, allobs)
            narrow = feasible_boxes(box, disks, [q for q in obs if q[0] in anchors])
            recs = [dict(box_um=s, limits=summarize(s, obs, anchors)) for s in narrow]
            e.update(
                open_obstacles_um=obs,
                anchors_fixed=recs,
                initial_overlap=summarize(box, obs, set()),
            )
        return e

    records = [record(j) for j in range(4)]

    def impossible(limit, anchored=False, free_rotate=False, expanded=False):
        for n in range(4):
            frame, disks, allobs = domain(
                n,
                shrink=limit,
                anchored=anchored,
                free_rotate=free_rotate,
                expanded=expanded,
            )
            box = tighten(frame, disks)
            if box and feasible_boxes(box, disks, hits(box, allobs)):
                return False
        return True

    def lower(**kw):
        # Rejecting limit m means at least one other part must move strictly more than m.
        if not impossible(0, **kw):
            return dict(strict_lower_um=None, certified_nonnegative_um=0)
        lo, hi = 0, max(deck["size"])
        if impossible(hi, **kw):
            return dict(strict_lower_um=None, no_relaxed_center=True)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if impossible(mid, **kw):
                lo = mid
            else:
                hi = mid
        return dict(strict_lower_um=lo, next_not_excluded_um=hi)

    def witness(expanded, release=frozenset(), gap=1):
        gap = gap if expanded else 0
        step = deck["grid"]
        halfsize = {key: half(key, orientation[key], expanded) for key in items}

        def collision(A, B, sa, sb):
            return abs(A[0] - B[0]) < sa[0] + sb[0] + int(expanded) and abs(
                A[1] - B[1]
            ) < sa[1] + sb[1] + int(expanded)

        def valid(current, n, measure=False, ignore=()):
            status = {}
            for p, q, m in deck["rules"]["near"]:
                if owner(p) in ignore or owner(q) in ignore:
                    continue

                def pos(s):
                    key = owner(s)
                    if key == y:
                        i = contacts.index(s)
                        dx, dy = delta(i, n)
                    else:
                        dx, dy = pins[s][0] - at[key][0], pins[s][1] - at[key][1]
                    x, z = current[key]
                    return x + dx, z + dy

                a, b = pos(p)
                c, d = pos(q)
                if (a - c) ** 2 + (b - d) ** 2 > m * m:
                    return False
                if measure and (
                    owner(p) == y
                    or owner(q) == y
                    or at[owner(p)] != current[owner(p)]
                    or at[owner(q)] != current[owner(q)]
                ):
                    status[p + "/" + q] = [hypot(a - c, b - d), m]
            for k, h, u, v in deck["rules"]["distance"]:
                if k in ignore or h in ignore:
                    continue
                x, z = current[k]
                j, i = current[h]
                if not u * u <= (x - j) ** 2 + (z - i) ** 2 <= v * v:
                    return False
            return status if measure else True

        def fits(k, p):
            x, z = p
            w, h = halfsize[k]
            if (
                x < w + 300
                or x > deck["size"][0] - w - 300
                or z < h + 300
                or z > deck["size"][1] - h - 300
            ):
                return False
            if k in deck["rules"]["window"]:
                (a, b), (c, d) = deck["rules"]["window"][k]
                if not (a <= x <= c and b <= z <= d):
                    return False
            return True

        potential = []
        for n in range(4):
            frame, disks, allobs = domain(n, expanded=expanded, release=release)
            box = tighten(frame, disks)
            if not box:
                continue
            obstacles = hits(box, allobs)
            a, b, c, d = box
            points = []
            narrow = feasible_boxes(
                box, disks, [q for q in obstacles if q[0] in (anchors - release)]
            )
            for a, b, c, d in narrow:

                def candidates(lo, hi):
                    return {
                        lo,
                        hi,
                        (lo + hi) // 2,
                        *range(ceil(lo / step) * step, hi + 1, step),
                    }

                points.extend(
                    (x, z) for x in candidates(a, c) for z in candidates(b, d)
                )
            need(len(points) < 200000, "witness budget")
            for x, z in points:
                if any((i - x) ** 2 + (j - z) ** 2 > r * r for i, j, r in disks):
                    continue
                costs = {
                    k: min(x - ax, bx - x, z - az, bz - z)
                    for k, ax, az, bx, bz in obstacles
                    if ax < x < bx and az < z < bz
                }
                if not (anchors - release).isdisjoint(costs):
                    continue
                for i, q, m in close:
                    k = owner(q)
                    if k in release:
                        ox, oy = delta(i, n)
                        if (pins[q][0] - x - ox) ** 2 + (
                            pins[q][1] - z - oy
                        ) ** 2 > m * m:
                            costs.setdefault(k, 0)
                potential.append(
                    (len(costs), sum(costs.values()), n, (x, z), tuple(sorted(costs)))
                )
        constraints = {owner(p) for u, v, _ in deck["rules"]["near"] for p in (u, v)}
        for _, _, n, center, blockers in sorted(potential)[:160]:
            current = dict(at)
            current[y] = center
            halfsize[y] = half(y, n, expanded)
            if not fits(y, center) or not valid(current, n, ignore=blockers):
                continue
            remaining = set(blockers)
            for k in sorted(blockers, key=lambda z: (z not in constraints, z)):
                remaining.remove(k)
                x, z = at[k]
                w, h = halfsize[k]
                # Candidate centers from nearby obstacle faces, no specified coordinates.
                xx = {x}
                zz = {z}
                for j, (a, b) in current.items():
                    if j == k:
                        continue
                    m, r = halfsize[j]
                    if abs(a - x) - m - w < 8_000 and abs(b - z) - r - h < 8_000:
                        xx.update((a - m - w - gap, a + m + w + gap))
                        zz.update((b - r - h - gap, b + r + h + gap))
                proposals = sorted(
                    ((x - a) ** 2 + (z - b) ** 2, a, b) for a in xx for b in zz
                )
                for _, a, b in proposals:
                    pos = (a, b)
                    if not fits(k, pos):
                        continue
                    if any(
                        collision(pos, q, halfsize[k], halfsize[j])
                        for j, q in current.items()
                        if j != k and j not in remaining
                    ):
                        continue
                    current[k] = pos
                    if valid(current, n, ignore=remaining):
                        break
                else:
                    break
            else:
                need(
                    all(
                        not collision(current[i], current[j], halfsize[i], halfsize[j])
                        for i, j in combinations(items, 2)
                    ),
                    "overlap witness",
                )
                need(valid(current, n), "invalid near")
                shifts = {
                    k: [p[0] - at[k][0], p[1] - at[k][1]]
                    for k, p in current.items()
                    if p != at[k]
                }
                shifts.setdefault(y, [0, 0])
                other = [hypot(*v) for k, v in shifts.items() if k != y]
                nearest = min(
                    (
                        max(
                            abs(current[i][0] - current[j][0])
                            - halfsize[i][0]
                            - halfsize[j][0],
                            abs(current[i][1] - current[j][1])
                            - halfsize[i][1]
                            - halfsize[j][1],
                        ),
                        i,
                        j,
                    )
                    for i, j in combinations(items, 2)
                    if i in shifts or j in shifts
                )
                return dict(
                    anchor_positions_unchanged=anchors.isdisjoint(shifts),
                    rotation=n * 90,
                    minimum_separation_um=nearest[0],
                    worst_changed_pair=nearest[1:],
                    candidate_padding_um=gap,
                    offsets_um=shifts,
                    max_others_um=max(other, default=0),
                    sum_others_um=sum(other),
                    changed_distances_um=valid(current, n, True),
                    body_pairs=len(items) * (len(items) - 1) // 2,
                )
        return None

    return dict(
        candidate=mpn,
        resonator=y,
        anchors=sorted(anchors),
        unchanged_others=records,
        largest_other_translation_um=dict(
            anchors_fixed=lower(anchored=True),
            allow_anchor_moves=lower(),
            allow_all_quarter_turns=lower(free_rotate=True),
        ),
        integer_courtyard_pressure=dict(
            body_and_land_span_um=[
                max(shape["body_max_um"][0], side[0] + 6000),
                shape["body_max_um"][1],
            ],
            extra_per_side_um=package["package"]["court"]
            + package["package"]["tolerance"],
            anchors_fixed=lower(anchored=True, expanded=True),
            allow_anchor_moves=lower(expanded=True),
            allow_all_quarter_turns=lower(expanded=True, free_rotate=True),
        ),
        witness_bodies=witness(False),
        witness_with_inherited_courtyard=witness(True),
        witness_release_shunts=witness(
            True,
            anchors - {max(anchors, key=lambda i: len(items[i]["package"]["sites"]))},
            gap=deck["grid"],
        ),
        scope="Necessary movement, independent bounds, same face body boxes. New part modeled at Raltron maximum body. No pad/copper/DFM/ECO acceptance. No placement imported.",
    )


def check_motion(deck, sheet, part, report, style):
    """No geometry search. Reconstruct output centers and pins from the generated witness."""
    w = report[style]
    if w is None:
        return None
    strict = style != "witness_bodies"
    (crystal,) = [p["id"] for p in deck["parts"] if p["mpn"] == part]
    need(
        report["resonator"] == crystal and w["rotation"] in (0, 90, 180, 270),
        "part and orientation",
    )
    parts = {x["id"]: x for x in deck["parts"]}
    moved = w["offsets_um"]
    need(moved.keys() <= parts.keys() and crystal in moved, "movement owner")
    coordinates = {}
    rects = {}
    terminals = {}
    for x in sheet["parts"]:
        key = x["id"]
        b = parts[key]
        pkg = b["package"]
        shift = moved.get(key, [0, 0])
        need(
            x["at"] == b["at"]
            and x["rotation"] == b["rot"]
            and all(type(z) is int for z in shift),
            "unbound placement",
        )
        dx, dy = shift
        i, j = b["at"]
        pt = i + dx, j + dy
        coordinates[key] = pt
        if key == crystal:
            lx, ly = (15000 if strict else 13500), 4900
            direction = [(4500, 0), (0, 4500), (-4500, 0), (0, -4500)][
                w["rotation"] // 90
            ]
            for pin, sign in zip(b["bind"], [-1, 1], strict=True):
                terminals[crystal + "." + pin] = (
                    pt[0] + sign * direction[0],
                    pt[1] + sign * direction[1],
                )
            if w["rotation"] in (90, 270):
                lx, ly = ly, lx
        else:
            lx, ly = pkg["body"]
            lx, ly = (ly, lx) if b["rot"] in (90, 270) else (lx, ly)
            for pin in x["pins"]:
                a, c = pin["at"]
                terminals[pin["id"]] = (a + dx, c + dy)
        if strict:
            lx += 2 * (pkg["court"] + pkg["tolerance"])
            ly += 2 * (pkg["court"] + pkg["tolerance"])
        box = (pt[0] - lx / 2, pt[1] - ly / 2, pt[0] + lx / 2, pt[1] + ly / 2)
        need(
            min(box[0], box[1], deck["size"][0] - box[2], deck["size"][1] - box[3])
            >= 300,
            "outline",
        )
        rects[key] = box
    need(rects.keys() == parts.keys(), "all components")
    small = []
    ctr = 0
    for i, j in combinations(rects, 2):
        a, b, c, d = rects[i]
        p, q, r, s = rects[j]
        g = max(p - c, a - r, b - s, q - d)
        need(g >= int(strict), "body or courtyard conflict")
        if i in moved or j in moved:
            small.append(g)
        ctr += 1
    need(
        min(small) == w["minimum_separation_um"] and ctr == w["body_pairs"],
        "contact metric",
    )
    for name, (a, b) in deck["rules"]["window"].items():
        need(
            all(x <= v <= y for v, x, y in zip(coordinates[name], a, b, strict=True)),
            "window",
        )

    def separation2(u, v):
        return sum((a - b) ** 2 for a, b in zip(u, v, strict=True))

    distances = []
    for a, b, r in deck["rules"]["near"]:
        m = separation2(terminals[a], terminals[b])
        need(m <= r * r, "near")
        if a.split(".")[0] in moved or b.split(".")[0] in moved:
            distances.append((r - m**0.5, a, b))
    for a, b, lo, hi in deck["rules"]["distance"]:
        need(lo**2 <= separation2(coordinates[a], coordinates[b]) <= hi**2, "distance")
    other = [hypot(*v) for k, v in moved.items() if k != crystal]
    need(
        sum(other) == w["sum_others_um"]
        and max(other, default=0) == w["max_others_um"],
        "witness displacement",
    )
    return dict(
        strict=strict,
        pairs=ctr,
        near=len(deck["rules"]["near"]),
        minimum_changed_near_margin_um=min(distances)[0],
        windows=len(deck["rules"]["window"]),
        distances=len(deck["rules"]["distance"]),
    )
