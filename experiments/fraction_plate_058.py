"""P1 lower / CR upper certificates for exact strip and annulus examples.
Standard library only. All geometry admitted as integers. The discrete trial
state only needs to be finite; it need not be a floating point exact solution.
"""

from collections import deque
from fractions import Fraction as Q
from math import cos, sin, pi, isfinite, nextafter, inf, fsum
import json
import sys


def need(ok, tag):
    if not ok:
        raise ValueError(tag)


def det(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def arc(points, r, outer):
    need(len(set(points)) == len(points), "duplicate boundary vertex")
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        need(all(type(v) is int for v in (*a, *b)), "integer boundary")
        cross = det((0, 0), a, b)
        need(
            cross > 0 and all(det(a, b, c) >= 0 for c in points),
            "nonconvex or reversed",
        )
        if outer:
            need(
                cross**2 >= r * r * sum((a[j] - b[j]) ** 2 for j in (0, 1)),
                "chord cuts circle",
            )
        else:
            need(a[0] ** 2 + a[1] ** 2 <= r * r, "vertex leaves disk")


def area2(points):
    return sum(
        det((0, 0), a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)
    )


def domain(kind, n, p1):
    need(type(n) is int and 1 <= n <= 64 and kind in ("strip", "ring"), "budget")
    if kind == "strip":
        rows = [[(i, j) for i in range(n + 1)] for j in range(4)]
        ends = [[row[j] for row in rows] for j in (0, -1)]
        target = 6 * n
    else:
        need(n % 4 == 0 and n >= 8, "sectors")
        # Five-to-one radius. A conservative 3-unit pad is checked, not assumed.
        inner, outer = 1000000, 5000000
        scale = 1 / cos(pi / n)
        r0 = inner * scale + 3 if p1 else inner - 3
        r1 = outer - 3 if p1 else outer * scale + 3
        r = [r0 * (r1 / r0) ** (j / (n // 4)) for j in range(1 + n // 4)]
        rows = [
            [
                (round(d * cos(2 * pi * i / n)), round(d * sin(2 * pi * i / n)))
                for i in range(n)
            ]
            for d in r
        ]
        ends = [rows[0], rows[-1]]
        arc(ends[0], inner, p1)
        arc(ends[1], outer, not p1)
        target = area2(rows[-1]) - area2(rows[0])
        need(
            all(
                det(a, b, c) > 0
                for a, b in zip(ends[1], ends[1][1:] + ends[1][:1], strict=True)
                for c in ends[0]
            ),
            "nested",
        )
        rows = [x + x[:1] for x in rows]
    triangles = []
    for row, nxt in zip(rows[:-1], rows[1:], strict=True):
        for j in range(n):
            a, b, c, d = row[j], row[j + 1], nxt[j + 1], nxt[j]
            if kind == "ring":
                b, d = d, b
            triangles.extend([(a, b, c), (a, c, d)])
    need(sum(det(*t) for t in triangles) == target, "coverage")
    return triangles, ends


def build(triangles, ends, p1):
    need(len(ends) == 2 and not set(ends[0]).intersection(ends[1]), "terminal overlap")
    node = {}
    edge = {}
    forms = []
    for tri in triangles:
        d = det(*tri)
        need(d > 0, "orientation")
        local = []
        gradients = []
        for i in range(3):
            a, b = tri[(i + 1) % 3], tri[(i + 2) % 3]
            key = tuple(sorted((a, b)))
            edge.setdefault(key, []).append(1 if a < b else -1)
            local.append(node.setdefault(tri[i] if p1 else key, len(node)))
            gradients.append((a[1] - b[1], b[0] - a[0]))
        k = [
            [(1 if p1 else 4) * (v[0] * w[0] + v[1] * w[1]) for w in gradients]
            for v in gradients
        ]
        need(
            all(sum(a) == 0 for a in k)
            and 4 * 3 * (k[0][0] * k[1][1] - k[0][1] ** 2)
            == (3 if p1 else 48) * (2 * d) ** 2,
            "local metric",
        )
        forms.append((tuple(local), k, 2 * d))
    need(
        all(len(x) == 1 or (len(x) == 2 and sum(x) == 0) for x in edge.values()),
        "nonmanifold",
    )
    # In these fixtures the boundary contains the two electrode paths and,
    # for the strip alone, two insulated rows of unit-length segments.
    strip = (0, 0) in ends[0]
    boundary = set()
    for side in ends:
        path = side if strip else side + side[:1]
        boundary.update(
            tuple(sorted((a, b))) for a, b in zip(path[:-1], path[1:], strict=True)
        )
    if strip:
        for y in (0, 3):
            boundary.update(((x, y), (x + 1, y)) for x in range(ends[1][0][0]))
    need({k for k, e in edge.items() if len(e) == 1} == boundary, "open mesh")
    tags = [0] * len(node)
    for tag, side in enumerate(ends, 1):
        side = set(side)
        for k, idx in node.items():
            if k in side if p1 else len(edge[k]) == 1 and set(k) <= side:
                need(tags[idx] == 0, "shorted terminals")
                tags[idx] = tag
        need(tag in tags, "empty terminal")
    return tags, forms


def merge(tags, forms):
    idx = []
    count = 2
    for t in tags:
        idx.append(t - 1 if t else count)
        count += int(not t)
    return count, [([idx[j] for j in a], b, c) for a, b, c in forms]


def trial(n, forms):
    # Approximation only. Rounding, loss of accuracy and early termination
    # are covered by the rational verification below.
    mat = [{} for _ in range(n)]
    for loc, k, d in forms:
        for i, v in enumerate(loc):
            for j, w in enumerate(loc):
                mat[v][w] = mat[v].get(w, 0.0) + k[i][j] / d

    def dot(a, b):
        return fsum(x * y for x, y in zip(a, b, strict=True))

    def pre(v):
        return [v[i] / mat[i][i] for i in range(n)]

    x = [0.0] * n
    r = [0.0] * n
    r[1] = 1.0
    p = pre(r)
    old = dot(p, r)
    for j in range(2000):
        ap = [0.0] + [fsum(v * p[i] for i, v in row.items()) for row in mat[1:]]
        alpha = old / dot(p, ap)
        x = [u + alpha * w for u, w in zip(x, p, strict=True)]
        r = [u - alpha * w for u, w in zip(r, ap, strict=True)]
        if max(map(abs, r)) < 1.0e-12:
            break
        z = pre(r)
        new = dot(z, r)
        p = [u + new / old * w for u, w in zip(z, p, strict=True)]
        old = new
    return x


def outward(lo, hi):
    need(lo <= hi, "order")
    a, b = nextafter(float(lo), -inf), nextafter(float(hi), inf)
    need(Q.from_float(a) <= lo <= hi <= Q.from_float(b), "outward rounding")
    return [a, b]


def certificate(n, forms, p1, v):
    need(len(v) == n and v[0] == 0 and all(isfinite(y) for y in v), "trial state")
    denom = 10**13
    phi = [round(float(x) * denom) for x in v]
    residual = [Q(0) for _ in range(n)]
    residual[0], residual[1] = Q(-1), Q(1)
    incidence = [set() for _ in range(n)]
    alpha = None
    for loc, k, d in forms:
        # The two nonzero eigenvalues have product 3/4 (P1) or 12 (CR).
        # Sum of the three squared differences = 3 * squared projection.
        factor = Q(d, (4 if p1 else 1) * sum(k[i][i] for i in range(3)))
        if not p1:
            factor *= 4
        alpha = factor if alpha is None else min(alpha, factor)
        for j, ix in enumerate(loc):
            incidence[ix].update(loc)
            residual[ix] -= Q(
                sum(k[j][i] * phi[h] for i, h in enumerate(loc)), d * denom
            )
    distance = {0: 0}
    queue = deque([0])
    while queue:
        a = queue.popleft()
        for j in incidence[a]:
            if j not in distance:
                distance[j] = distance[a] + 1
                queue.append(j)
    need(len(distance) == n and sum(residual) == 0, "charge balance or connectivity")
    norm2 = sum(x * x for x in residual[1:])
    floor = (phi[1] + sum(a * b for a, b in zip(residual, phi, strict=True))) / denom
    width = norm2 * (n - 1) * max(distance.values()) / alpha
    # Rational comparisons and bounds; serialization is outward only at the end.
    return (
        floor,
        floor + width,
        dict(
            nodes=n,
            triangles=len(forms),
            enclosure=outward(floor, floor + width),
            residual_norm_inf=float(max(map(abs, residual))),
            residual_sum=int(sum(residual)),
            path=max(distance.values()),
            error_bound=nextafter(float(width), inf),
        ),
    )


def reference(kind, n):
    if kind == "strip":
        return Q(n, 3), Q(n, 3)

    # log 5 = 2 atanh(2/3), geometric bound for the positive tail.
    # Machin's pi formula with signed alternating series brackets.
    def atan(d, m):
        a = sum(Q((-1) ** j, d ** (2 * j + 1) * (2 * j + 1)) for j in range(m))
        b = a + Q((-1) ** m, d ** (2 * m + 1) * (2 * m + 1))
        return sorted((a, b))

    a, b = atan(5, 24)
    c, d = atan(239, 9)
    x = Q(2, 3)
    m = 76
    loglo = sum(2 * x ** (2 * j + 1) / (2 * j + 1) for j in range(m))
    loghi = loglo + 2 * x ** (2 * m + 1) / ((2 * m + 1) * (1 - x * x))
    return loglo / (2 * (16 * b - 4 * c)), loghi / (2 * (16 * a - 4 * d))


def case(kind, n, hook=None):
    exact = reference(kind, n)
    result = {}
    for primal, name in ((True, "P1"), (False, "CR")):
        tags, forms = build(*domain(kind, n, primal), primal)
        size, system = merge(tags, forms)
        u = trial(size, system)
        lo, hi, report = certificate(size, system, primal, u)
        if hook:
            report["independent_float_solver"] = hook(tags, forms)
            need(
                abs(report["independent_float_solver"] - u[1]) < 1e-9,
                "external approximation",
            )
        result[name] = report
        if primal:
            lower = lo
        else:
            upper = hi
    need(lower <= exact[0] <= exact[1] <= upper, "reference outside")
    return dict(
        kind=kind,
        resolution=n,
        exact=outward(*exact),
        bounds=outward(lower, upper),
        width_fraction=nextafter(float((upper - lower) / exact[0]), inf),
        **result,
    )


def controls():
    tests = []

    def reject(key, fn, *a):
        try:
            fn(*a)
        except ValueError:
            tests.append(key)
        else:
            raise ValueError(key)

    t, ends = domain("ring", 8, True)
    reject("inside_as_outside", arc, ends[1], 5000000, True)
    reject("outside_as_inside", arc, ends[0], 1000000, False)
    reject("orientation", build, [t[0][::-1]] + t[1:], ends, True)
    reject("repeated_element", build, t + [t[0]], ends, False)
    reject("missing_element", build, t[:5] + t[6:], ends, True)
    reject("terminal_short", build, t, [ends[0], ends[0]], True)
    reject("budget", domain, "ring", 2, False)
    reject("inverted_enclosure", outward, Q(2), Q(1))
    tags, forms = build(*domain("strip", 7, True), True)
    n, sysm = merge(tags, forms)
    reject("nonfinite", certificate, n, sysm, True, [0, float("inf")] + [0] * (n - 2))
    reject("floating_node", certificate, n + 1, sysm, True, [0] * (n + 1))
    z = trial(n, sysm)
    z[1] += 0.1
    a, b, _ = certificate(n, sysm, True, z)
    need(a <= Q(7, 3) <= b and b - a > Q(1, 100), "damaged trial escaped")
    tests.append("corrupt_trial_widens")
    return tests


def run(hook=None):
    rows = [case("strip", 7, hook)] + [case("ring", n, hook) for n in (8, 16, 32, 64)]
    need(
        all(
            a["width_fraction"] > b["width_fraction"]
            for a, b in zip(rows[1:-1], rows[2:], strict=True)
        ),
        "no refinement gain",
    )
    return dict(
        scope="Exact integer geometry and unit sheet resistance for these examples only. No PCB qualification.",
        structures=rows,
        controls=controls(),
    )


if __name__ == "__main__":
    sys.stdout.write(json.dumps(run(), allow_nan=False, sort_keys=True) + "\n")
