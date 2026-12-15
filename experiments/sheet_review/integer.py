"""Integer postprocessing of quadratic plate trial functions.

No exactness is required of the preliminary floating point trial. Quantize
it, restore conservation on the dual graph and evaluate an upper bound on
the resulting Gram energy. Applied separately to each polygonal sheet.
"""

from math import isqrt
from fractions import Fraction
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order
from .plane import need

UNIT = 10000
S = 10**9
SHIFT = 42
Q = 1 << SHIFT
KS = 1 << 48
LIM = 1 << 62


def exact_boundary(s, xy, t, n, outer):
    """Directed boundaries and exact signed areas after snapping to 0.1 nm."""
    points = np.rint(xy * UNIT).astype(np.int64)
    need(np.max(np.abs(points)) <= 5_000_000_000, "integer domain")
    x0 = y0 = s.edge * UNIT
    x1, y1 = [(v - s.edge) * UNIT for v in s.size]
    need(np.all((points >= [x0, y0]) & (points <= [x1, y1])), "board edge")
    disks = s.cuts + s.contacts
    bounds = []
    circles = []
    for j, (a, b, d) in enumerate(disks):
        scaled = d * UNIT // 2
        cx, cy = a * UNIT, b * UNIT
        ring = [(int(x) - cx, int(y) - cy) for x, y in points[j * n : (j + 1) * n]]
        need(len(set(ring)) == n, "repeated vertex")
        rr = 0
        for i, (x, y) in enumerate(ring):
            u, v = ring[(i + 1) % n]
            r = x * x + y * y
            rr = max(rr, r)
            cross = x * v - y * u
            need(
                cross > 0
                and all((u - x) * (w - y) - (v - y) * (z - x) >= 0 for z, w in ring),
                "orientation",
            )
            if (j >= len(s.cuts)) == outer:
                need(
                    cross**2 >= scaled**2 * ((x - u) ** 2 + (y - v) ** 2),
                    "outside disk",
                )
            else:
                need(r <= scaled**2, "inside disk")
            circles.append((j * n + (i + 1) % n, j * n + i))
        radius = max(isqrt(rr) + 1, scaled)
        need(min(cx - x0, x1 - cx, cy - y0, y1 - cy) > radius, "disk outside frame")
        for px, py, rad in bounds:
            need(
                (px - cx) ** 2 + (py - cy) ** 2 > (rad + radius) ** 2, "touching disks"
            )
        bounds.append((cx, cy, radius))
    # Internal edges must cancel in pairs. The remaining oriented chain
    # has winding number one on the polygon and zero outside it.
    u, v = t.ravel(), np.roll(t, -1, axis=1).ravel()
    # Qhull triangle indices are int32. A packed edge key can exceed 2^32.
    codes = np.minimum(u, v).astype(np.int64) * len(points) + np.maximum(u, v)
    order = np.argsort(codes)
    z = codes[order]
    pair = z[:-1] == z[1:]
    need(not (pair[:-1] & pair[1:]).any(), "edge manifold")
    a, b = order[:-1][pair], order[1:][pair]
    need(
        np.array_equal(u[a], v[b]) and np.array_equal(u[b], v[a]), "oriented incidence"
    )
    ix = order[~(np.r_[False, pair] | np.r_[pair, False])]
    boundary = set(zip(u[ix].tolist(), v[ix].tolist(), strict=True))
    for e in circles:
        boundary.remove(e)
    length = 0
    for i, j in boundary:
        (x, y), (a, b) = points[i], points[j]
        need(
            (y == b == y0 and x < a)
            or (x == a == x1 and y < b)
            or (y == b == y1 and a < x)
            or (x == a == x0 and b < y),
            "oriented outer frame",
        )
        length += abs(int(a - x)) + abs(int(b - y))
    need(length == 2 * (x1 - x0 + y1 - y0), "frame perimeter")
    cell = points[t]
    p = cell - cell[:, :1]
    need(np.max(abs(p)) <= 500_000_000, "edge overflow")
    det = p[:, 1, 0] * p[:, 2, 1] - p[:, 2, 0] * p[:, 1, 1]
    need(det.min() > 0, "inverted triangle")
    return cell, det


def equilibrate(edges, keep, contact, approx):
    """One common signed flux per edge. Enforce all cells and terminal RHSs."""
    m, n = len(edges), approx.shape[2]
    ix = edges.ravel()
    first = np.full(len(keep), len(ix), dtype=np.int64)
    last = np.zeros(len(keep), dtype=np.int64)
    np.minimum.at(first, ix, np.arange(len(ix)))
    np.maximum.at(last, ix, np.arange(len(ix)))
    used = np.flatnonzero(keep)
    a = first[used] // 3
    b = np.where(first[used] == last[used], m + contact[used] - 1, last[used] // 3)
    need(np.all(a != b) and np.all(b >= 0), "dual links")
    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(m + n + 1,) * 2).tocsr()
    seq, prev = breadth_first_order(graph, m, directed=False, return_predecessors=True)
    need(len(seq) == m + n + 1, "dual graph")
    # Record one parent edge even for a terminal with multiple boundary faces.
    links = np.full(len(seq), -1, dtype=np.int64)
    sign = np.zeros(len(seq), dtype=np.int64)
    for i, j, polarity in [(a, b, 1), (b, a, -1)]:
        hit = prev[i] == j
        links[i[hit]] = used[hit]
        sign[i[hit]] = polarity
    need(np.all(links[seq[1:]] >= 0), "missing tree edge")
    fac = np.where(np.arange(len(ix)) == first[ix], 1, -1).reshape(edges.shape)
    need(np.all(np.isfinite(approx)) and np.max(np.abs(approx)) < 100, "unusable flux")
    f = np.zeros((len(keep), n), dtype=np.int64)
    f[used] = np.rint(S * approx.reshape(-1, n)[first[used]]).astype(np.int64)
    rhs = np.zeros((len(seq), n), dtype=np.int64)
    rhs[m] = S
    rhs[m + 1 :] = -S * np.eye(n, dtype=np.int64)

    def residual():
        # This bound keeps every intermediate, even a partial sum, in int64.
        need(int(np.max(np.abs(f))) * len(used) + S < LIM, "incidence overflow")
        r = rhs.copy()
        np.subtract.at(r, a, f[used])
        np.add.at(r, b, f[used])
        return r

    r = residual()
    before = int(abs(r).max())
    need(before * len(seq) < LIM, "correction overflow")
    # Nodes at the same distance cannot be ancestors of one another.
    depth = np.zeros(len(seq), dtype=int)
    for child in seq[1:]:
        depth[child] = depth[prev[child]] + 1
    for layer in reversed(np.split(seq, np.flatnonzero(np.diff(depth[seq])) + 1)[1:]):
        f[links[layer]] += sign[layer, None] * r[layer]
        np.add.at(r, prev[layer], r[layer])
    need(not np.any(residual()), "integer current conservation")
    return (
        f,
        fac,
        dict(
            quantum_a=1 / S,
            before_quanta=before,
            max_correction_quanta=int(abs(r).max()),
            after_quanta=0,
        ),
    )


def magnitude(x, h):
    """floor(abs(x) * h / 2^48) by four unsigned 32-bit products."""
    xx = np.abs(x).astype(np.uint64)
    mask = np.uint64((1 << 32) - 1)
    u, v = xx >> 32, xx & mask
    a, b = h >> 32, h & mask
    ab = u * a
    # Every input magnitude is <2^62. An additional bound limits the high word.
    need(ab.max() < (1 << 43), "weighted edge overflow")
    left = u * b
    r = v * a
    middle = (v * b >> 32) + (left & mask) + (r & mask)
    high = ab + (left >> 32) + (r >> 32) + (middle >> 32)
    need(high.max() < (1 << 43), "carry")
    return ((high << 16) + ((middle & mask) >> 16)).astype(np.int64)


def gram(x):
    """Exact dot products with a binary64 GEMM on bounded integer digits."""
    need(x.shape[0] <= 49152 and int(abs(x).max()) < (1 << 45), "dot range")
    # 17-bit high word. Any partial dot fits in 51 bits, by the triangle
    # inequality. No dependence on reduction order for binary64 sums.
    a = (x >> 28).astype(float)
    b = ((x >> 14) & 16383).astype(float)
    c = (x & 16383).astype(float)

    def mul(left, r):
        return (left.T @ r).astype(np.int64).astype(object)

    ab = mul(a, b)
    ac = mul(a, c)
    bc = mul(b, c)
    return (
        mul(a, a) * (1 << 56)
        + (ab + ab.T) * (1 << 42)
        + (ac + ac.T + mul(b, b)) * (1 << 28)
        + (bc + bc.T) * (1 << 14)
        + mul(c, c)
    )


def energy(cell, det, edges, keep, primal, v, state, x, k, tags):
    """Return a matrix with directed rounding in quadratic form order."""
    n = state.shape[1]
    need(1 <= n <= 80 and len(cell) <= 850000, "certificate budget")
    coeff = np.zeros((len(keep), n), dtype=np.int64)
    need(np.max(abs(x)) < 100 and np.max(abs(state)) < 100, "coefficient range")
    coeff[keep] = np.rint(x * S).astype(np.int64)
    values = np.vstack([np.zeros((1, n)), state])
    meta = dict()
    if primal:
        vals = np.rint(values * S).astype(np.int64)
    else:
        trial = np.einsum("ijk,ikl->ijl", k, values[v])
        flows, signs, meta = equilibrate(edges, keep, tags, trial)
        del trial
    num = (Q * KS) ** 2
    # Use an upper dyadic for the square root coefficient. Diagonal
    # inflation below bounds the subsequent truncation in all directions.
    factors = np.fromiter(
        (1 + isqrt(num // (6 * int(d) * S * S)) for d in det), np.uint64
    )
    block = np.zeros((n, n), dtype=object)
    for start in range(0, len(cell), 8192):
        ids = slice(start, start + 8192)
        p = cell[ids] - cell[ids, :1]
        e = edges[ids]
        g = np.roll(p, -1, axis=1) - np.roll(p, 1, axis=1)
        g = np.stack([g[:, :, 1], -g[:, :, 0]], axis=2)
        z = coeff[e]
        if primal:
            f = vals[v[ids]]
            f = f - f[:, :1]
            direction = g
        else:
            f = flows[e] * signs[ids, :, None]
            need(not f.sum(axis=1).any(), "cell current")
            direction = -p
        edge = int(np.max(np.abs(g)))
        need(
            (3 * int(np.max(abs(f))) + 6 * int(np.max(abs(z)))) * edge < LIM,
            "field product overflow",
        )
        base = np.einsum("ijk,ijl->ikl", direction, f)
        terms = []
        for i in range(3):
            delta = 2 * (z[:, (i + 1) % 3] + z[:, (i + 2) % 3] - z[:, i])
            vec = g[:, i, :]
            if primal:
                vec = -vec
            else:
                vec = np.stack([-vec[:, 1], vec[:, 0]], axis=1)
            vector = base + vec[:, :, None] * delta[:, None, :]
            q = magnitude(vector, factors[ids, None, None])
            terms.append(np.where(vector < 0, -q, q))
        block += gram(np.concatenate(terms, axis=1).reshape(-1, n))
    eps = Fraction(1, 1 << 26)
    # Each of (6*triangles) rows has n errors with magnitude at most
    # 1/Q. Young's inequality converts that Frobenius norm to a PSD guard.
    slack = (1 + 1 / eps) * Fraction(6 * len(cell) * n, Q * Q)
    gram_exact = block * (1 + eps) / Q**2
    if primal:
        work = vals[1 : n + 1].astype(object)
        gram_exact = (work + work.T) * Fraction(1, S) - gram_exact
    unit = 1 << 44
    grid = np.array(
        [[round(x * unit) for x in row] for row in gram_exact], dtype=np.int64
    )
    need(np.max(abs(grid)) < 1 << 51, "dyadic range")
    guard = (n + 1) // 2 + int(slack * unit) + 1
    grid += np.eye(n, dtype=np.int64) * guard * (-1 if primal else 1)
    meta.update(rounding_guard_squares=guard / unit, relative_energy_guard=float(eps))
    return grid.astype(float) / unit, meta
