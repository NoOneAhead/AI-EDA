"""Exact energy of conforming P2 and locally conservative curl-P2 fields.
Only for small, previously validated integer meshes with unit sheet resistance.
State and edge approximations are optional numerical inputs, never certificates.
"""

from fractions import Fraction as Q
from math import isfinite
from itertools import combinations

S = 10**12


def need(ok, why):
    if not ok:
        raise ValueError(why)


def rounded(x):
    need(isfinite(x), "finite coefficient")
    return round(float(x) * S)


def shape(tri):
    a, b, c = tri
    d = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    need(type(d) is int and d > 0, "orientation or noninteger")
    g = []
    edges = []
    for i in range(3):
        j, k = tri[(i + 1) % 3], tri[(i + 2) % 3]
        g.append((j[1] - k[1], k[0] - j[0]))
        edges.append(tuple(sorted((j, k))))
    return d, g, edges


def topology(triangles, ends):
    # Every terminal is an independent node of the dual graph. Oriented
    # edges store outward + current on the first incident triangle.
    cells = [shape(t) for t in triangles]
    nt = len(ends)
    need(nt >= 2 and len(set.union(*map(set, ends))) == sum(map(len, ends)), "contacts")
    endmap = {p: k for k, end in enumerate(ends) for p in end}
    incid = {}
    for c, (_, _, edges) in enumerate(cells, nt):
        for k in edges:
            incid.setdefault(k, []).append(c)
    graph = [[] for _ in range(nt + len(cells))]
    pins = {}
    for e, ids in incid.items():
        need(1 <= len(ids) <= 2, "nonmanifold")
        if len(ids) == 1:
            x, y = (endmap.get(p) for p in e)
            if x is None or x != y:
                continue
            ids.append(x)
            pins[e] = x
        a, b = ids
        graph[a].append((b, e, 1))
        graph[b].append((a, e, -1))
    parent = {0: None}
    order = [0]
    for i in order:
        for j, e, sign in graph[i]:
            if j not in parent:
                parent[j] = (i, e, -sign)
                order.append(j)
    need(len(order) == len(graph), "isolated cell or terminal")
    return cells, incid, pins, graph, parent, order


def current(nodes, graph, flows):
    return [
        nodes[i] - sum(sign * flows[e] for _, e, sign in row)
        for i, row in enumerate(graph)
    ]


def flux(cells, graph, parent, order, u, col):
    # Quantize each integrated flux ONCE on a common current grid. Eliminate
    # all integer imbalances from leaves to the reference, including ports.
    initial = {}
    for d, g, edges in cells:
        gradu = [-2 * sum(u[e] * g[i][k] for i, e in enumerate(edges)) for k in (0, 1)]
        for i, e in enumerate(edges):
            f = -Q(sum(x * y for x, y in zip(gradu, g[i], strict=True)), d)
            initial.setdefault(e, []).append(f)
    edges = {e for row in graph for _, e, _ in row}
    f = {
        e: round((v[0] - sum(v[1:])) / len(v)) if e in edges else 0
        for e, v in initial.items()
    }
    rhs = [0] * len(graph)
    rhs[0], rhs[col + 1] = S, -S
    r = current(rhs, graph, f)
    before = max(map(abs, r))
    largest = 0
    for child in reversed(order[1:]):
        p, e, sign = parent[child]
        largest = max(largest, abs(r[child]))
        f[e] += r[child] * sign
        r[p] += r[child]
    need(r[0] == 0 and not any(current(rhs, graph, f)), "current imbalance")
    return f, before, largest


def energy(triangles, ends, primal, states, bubbles):
    cells, incid, pins, graph, parent, order = topology(triangles, ends)
    n = len(ends) - 1
    need(len(states) == len(bubbles) == n, "excitation count")
    correction = []
    base = []
    changes = []
    work = [[Q(0)] * n for _ in range(n)]
    for col, (state, x) in enumerate(zip(states, bubbles, strict=True)):
        u = {key: rounded(val) for key, val in state.items()}
        z = {key: rounded(val) for key, val in x.items()}
        need(set(z) == set(incid), "incomplete bubbles")
        need(
            all(
                z[e] == 0
                for e in (
                    pins if primal else (k for k, v in incid.items() if len(v) == 1)
                )
            ),
            "contact or insulated boundary",
        )
        correction.append(z)
        if primal:
            for i, end in enumerate(ends):
                a = {u[k] for k in end}
                need(len(a) == 1 and (i > 0 or a == {0}), "terminal trace")
                v = a.pop()
                if i:
                    work[i - 1][col] += Q(v, S)
                    work[col][i - 1] += Q(v, S)
            base.append(u)
        else:
            f, b, m = flux(cells, graph, parent, order, u, col)
            changes.append((b, m))
            base.append(f)
    # Three edge midpoints integrate all polynomials of degree <=2. Use
    # integer numerators for the affine fields. Accumulate per determinant.
    mass = {}
    reversed_mass = {}
    raw_mass = {}
    for cell_id, (t, (d, g, edges)) in enumerate(
        zip(triangles, cells, strict=True), len(ends)
    ):
        values = []
        shifts = []
        for col in range(n):
            u = base[col]
            if primal:
                values.append(
                    tuple(sum(u[p] * g[i][k] for i, p in enumerate(t)) for k in (0, 1))
                )
            else:
                # F_i = -d q.grad(lambda_i), so d q = -sum_i F_i p_i.
                c = cell_id
                f = [u[e] if incid[e][0] == c else -u[e] for e in edges]
                need(sum(f) == 0, "local source")
                values.append(
                    tuple(-sum(f[i] * p[k] for i, p in enumerate(t)) for k in (0, 1))
                )
            z = correction[col]
            coeff = [z[e] for e in edges]
            local = []
            for mid in range(3):
                dx, dy = [
                    sum(
                        2
                        * coeff[i]
                        * ((j != mid) * g[basis][k] + (basis != mid) * g[j][k])
                        for i, j, basis in [(0, 1, 2), (1, 2, 0), (2, 0, 1)]
                    )
                    for k in (0, 1)
                ]
                local.append((-dx, -dy) if primal else (-dy, dx))
            shifts.append(local)
        for table, sign in [(mass, 1), (reversed_mass, -1), (raw_mass, 0)]:
            a = table.setdefault(d, [[0] * n for _ in range(n)])
            for mid in range(3):
                w = [
                    tuple(
                        x + sign * y
                        for x, y in zip(values[j], shifts[j][mid], strict=True)
                    )
                    for j in range(n)
                ]
                for j in range(n):
                    for i in range(n):
                        a[i][j] += w[i][0] * w[j][0] + w[i][1] * w[j][1]

    def evaluate(table):
        def single(i, j):
            m = sum(Q(block[i][j], 6 * d * S * S) for d, block in table.items())
            return work[i][j] - m if primal else m

        return [[single(i, j) for j in range(n)] for i in range(n)]

    return evaluate(mass), evaluate(raw_mass), evaluate(reversed_mass), changes


def sub(a, b):
    return [
        [i - j for i, j in zip(x, y, strict=True)] for x, y in zip(a, b, strict=True)
    ]


def det(a):
    if len(a) == 1:
        return a[0][0]
    return sum(
        (-1) ** i * x * det([row[:i] + row[i + 1 :] for row in a[1:]])
        for i, x in enumerate(a[0])
    )


def psd(a):
    n = len(a)
    need(0 < n <= 4 and all(len(r) == n for r in a), "matrix shape")
    need(all(a[i][j] == a[j][i] for i in range(n) for j in range(n)), "symmetry")
    return all(
        det([[a[i][j] for j in ix] for i in ix]) >= 0
        for m in range(1, n + 1)
        for ix in combinations(range(n), m)
    )


def outward(m, lower):
    # Round off-diagonal entries to the nearest integer at a dyadic scale.
    # Move each diagonal far enough to dominate the sum of row errors.
    scale = 2**45
    n = len(m)
    z = [[Q(round(v * scale), scale) for v in row] for row in m]
    for i in range(n):
        rad = sum(abs(m[i][j] - z[i][j]) for j in range(n) if i != j)
        d = (m[i][i] + (-rad if lower else rad)) * scale
        z[i][i] = Q(
            d.numerator // d.denominator
            if lower
            else -((-d.numerator) // d.denominator),
            scale,
        )
    need(psd(sub(m, z) if lower else sub(z, m)), "outward direction")
    need(
        all(Q.from_float(float(x)) == x for row in z for x in row), "display precision"
    )
    return [[float(x) for x in row] for row in z]
