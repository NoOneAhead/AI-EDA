"""Independent P1 and nonconforming CR enclosures on a perforated sheet.
Only isolated disks. Coordinates in micrometers. Floating-point consistency test, without an interval arithmetic guarantee.
"""

import numpy as np
from scipy.spatial import Delaunay, cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu
from .plane import need
from math import pi, cos, ceil
import time


def mesh(s, n, step, outer, exact=False):
    need(n >= 8 and n <= 256 and n % 4 == 0 and step > 0, "mesh budget")
    need(
        len(s.size) == 2
        and all(type(x) is int and 0 < x <= 500_000 for x in s.size)
        and type(s.edge) is int
        and 0 <= s.edge < min(s.size) / 2,
        "sheet size",
    )
    need(
        all(
            len(p) == 3 and all(type(i) is int and 0 < i <= 500_000 for i in p)
            for p in s.contacts + s.cuts
        ),
        "disk dimensions",
    )
    need(
        len(s.contacts) <= 80
        and np.isfinite(step)
        and step >= 1
        and (s.size[0] / step + 2) * (s.size[1] / step + 2) < 1_250_000,
        "mesh limits",
    )
    x0 = y0 = s.edge
    x1, y1 = np.subtract(s.size, s.edge)
    need(
        len(s.contacts) >= 2 and len(s.cuts) + len(s.contacts) <= 1000, "contact domain"
    )
    holes = len(s.cuts)
    d = np.array(s.cuts + s.contacts, dtype=float)
    z = d[:, :2]
    r = d[:, 2] / 2
    outer_mask = (np.arange(len(d)) >= holes) == outer
    guard = np.maximum(r * 1e-12, 64 * np.spacing(float(max(s.size))))
    if exact:
        guard = np.maximum(guard, 0.0002)
    radius = np.where(outer_mask, (r + guard) / cos(pi / n), r - guard)
    gap = (
        np.linalg.norm(z[:, None, :] - z[None, :, :], axis=2)
        - radius[:, None]
        - radius[None, :]
    )
    gap += np.eye(len(gap)) * 1e10
    need(
        gap.min() > 0
        and np.min(np.c_[z - [x0, y0], [x1, y1] - z] - radius[:, None]) > 0,
        "non-disjoint disks",
    )

    def frame(count):
        angles = np.arange(count) * 2 * pi / count
        return np.stack([np.cos(angles), np.sin(angles)], axis=1)

    pts = (z[:, None, :] + radius[:, None, None] * frame(n)[None, :, :]).reshape(-1, 2)
    # Check each inscribed vertex and every circumscribed supporting line
    # in local coordinates, even for small annuli near a large origin offset.
    u = pts.reshape(len(d), n, 2) - z[:, None, :]
    v = np.roll(u, -1, axis=1)
    distance = (u[:, :, 0] * v[:, :, 1] - u[:, :, 1] * v[:, :, 0]) / np.linalg.norm(
        v - u, axis=2
    )
    need(
        np.all(
            np.where(
                outer_mask,
                np.min(distance, axis=1) > r,
                np.max(np.linalg.norm(u, axis=2), axis=1) < r,
            )
        ),
        "roundoff at disk",
    )
    tags = np.repeat(np.maximum(0, np.arange(len(d)) - holes + 1), n)

    def axis(lo, hi):
        return np.linspace(lo, hi, 1 + ceil((hi - lo) / step))

    x = axis(x0, x1)
    y = axis(y0, y1)
    grid = np.stack(np.meshgrid(x, y), axis=2).reshape(-1, 2)
    need(len(pts) + len(grid) < 1_250_000, "point budget")
    chunks = [pts]
    # Radial grading, spacing grows by at most 40% per ring. Only candidates
    # closer to this disk than the neighboring guard radius are admitted.
    added = [grid]
    spacing = 2 * radius * np.sin(pi / n)
    dr = spacing.copy()
    for j in range(16):
        if min(spacing) > step:
            break
        count = max(8, round(2 * pi * np.mean((radius + dr) / spacing)))
        rings = (
            z[:, None, :] + (radius + dr)[:, None, None] * frame(count)[None, :, :]
        ).reshape(-1, 2)
        added.append(rings)
        spacing *= 1.32
        dr += spacing
    groups = [(r0, cKDTree(z[radius == r0])) for r0 in np.unique(radius)]
    for priority, chunk in enumerate(added[::-1]):
        clear = np.full(len(chunk), np.inf)
        for r0, tree in groups:
            clear = np.minimum(clear, tree.query(chunk, k=1)[0] - r0)
        keep = np.min(np.c_[chunk - [x0, y0], [x1, y1] - chunk], axis=1) > 0
        if priority == len(added) - 1:
            keep = np.ones(len(chunk), bool)
        local = np.minimum(step, np.maximum(2 * np.min(radius) * pi / n, 0.23 * clear))
        valid = (clear > 0.57 * local) & keep
        if len(chunks) > 1:
            valid &= cKDTree(np.vstack(chunks)).query(chunk)[0] > 0.54 * local
        if priority == len(added) - 1:
            valid |= np.min(np.c_[chunk - [x0, y0], [x1, y1] - chunk], axis=1) == 0
        good = chunk[valid]
        if len(good) > 1:
            pairs = cKDTree(good).query_pairs(
                0.55 * min(step, 2 * np.min(radius) * pi / n), output_type="ndarray"
            )
            good = np.delete(good, np.unique(pairs[:, 1]), axis=0)
        chunks.append(good)
    p = np.vstack(chunks)
    tag = np.pad(tags, (0, len(p) - len(tags)))
    # Cost of simultaneous Schur RHS and sparse factors in both spaces.
    need(len(p) * len(s.contacts) < 12_000_000 and len(p) < 420000, "matrix budget")
    tri = Delaunay(p).simplices.copy()
    # Discard precisely the triangles inside each regular polygon. Check all
    # circle segments survived the unconstrained triangulation as boundary edges.
    group = np.arange(len(p)) // n
    same = group[tri]
    interior = (same[:, 0] < len(d)) & (same.max(axis=1) == same.min(axis=1))
    t = tri[~interior]
    e = np.sort(
        np.stack([np.roll(t, 1, axis=1), np.roll(t, -1, axis=1)], axis=2), axis=2
    )
    edges, inv, counts = np.unique(
        e.reshape(-1, 2), axis=0, return_inverse=True, return_counts=True
    )
    need(counts.max() == 2 and not np.any(counts > 2), "non-manifold")
    idx = np.arange(len(tags))
    wanted = np.sort(
        np.stack([idx, np.where(idx % n == n - 1, idx - n + 1, idx + 1)], axis=1),
        axis=1,
    )
    actual = edges[(counts == 1) & (edges[:, 0] < len(tags))]
    need(np.array_equal(wanted[np.lexsort(wanted.T[::-1])], actual), "lost boundary")
    seg = edges[(counts == 1) & (edges[:, 0] >= len(tags))]
    need(len(seg) == 2 * (len(x) + len(y)) - 4, "outer boundary")
    A = p[t]
    b = np.roll(A, 1, axis=1) - np.roll(A, -1, axis=1)
    v = A[:, 1] - A[:, 0]
    w = A[:, 2] - A[:, 0]
    area = (v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0]) * 0.5
    need(np.min(area) > 0, "triangle polarity")
    expected = (x1 - x0) * (y1 - y0) - np.sum(radius**2) * n * np.sin(2 * pi / n) * 0.5
    need(abs(np.sum(area) - expected) < 1e-9 * expected, "coverage")
    k = (b @ b.transpose(0, 2, 1)) / (4 * area[:, None, None])
    edge_tag = np.where(
        (counts == 1) & (tag[edges[:, 0]] == tag[edges[:, 1]]), tag[edges[:, 0]], 0
    )
    opp = inv.reshape(-1, 3)
    appended = ()
    if exact:
        from .integer import exact_boundary

        appended = exact_boundary(s, p, t, n, outer)
    if outer:
        return t, tag, k, (opp, edge_tag == 0, outer, *appended)
    return opp, edge_tag, k * 4, (opp, (counts == 2) | (edge_tag > 0), outer, *appended)


def solve(tri, tags, k, extra):
    terms = int(max(tags))
    ind = tags - 1
    ind[tags == 0] = terms + np.arange((tags == 0).sum())
    n = int(ind.max() + 1)
    v = ind[tri]
    i = np.repeat(v, 3, axis=1).ravel()
    j = np.tile(v, (1, 3)).ravel()
    g = coo_matrix((k.ravel(), (i, j)), shape=(n, n)).tocsc()
    need(np.max(abs(g.sum(axis=0))) < 1e-8, "constant")
    rhs = np.zeros((n - 1, terms - 1))
    rhs[: terms - 1] = np.eye(terms - 1)
    a = g[1:, 1:]
    q = terms - 1
    links = a[q:, :q].toarray()
    t = time.perf_counter()
    fac = splu(
        a[q:, q:],
        permc_spec="COLAMD",
        diag_pivot_thresh=0.0,
        options={"SymmetricMode": True},
    )
    factor_s = time.perf_counter() - t
    u = fac.solve(-links)
    schur = a[:q, :q].toarray() + links.T @ u
    z = np.linalg.solve(schur, np.eye(q))
    state = np.vstack([z, u @ z])
    e = float(abs(a @ state - rhs).max())
    need(e < 1e-8 and np.max(abs(z - z.T)) < 1e-8, "residual")
    # Roundoff witness only. The trial state has not been verified with
    # interval arithmetic. Preserve the uncorrected response for comparison.
    initial = (z + z.T) * 0.5
    fill = fac.nnz
    del fac, u, links, rhs, i, j
    from .enrich import tighten

    fields = []
    z, delta, work = tighten((z + z.T) / 2, v, k, extra[:3], state, collector=fields)
    meta = {}
    if len(extra) > 3:
        from .integer import energy

        safe, meta = energy(*extra[3:], *extra[:3], v, state, fields[0], k, tags)
        meta["floating_deviation"] = float(np.max(np.abs(safe - z)))
        need(meta["floating_deviation"] < 1e-4, "excessive flux correction")
        z = safe
    return z, dict(
        verification=meta,
        initial=initial.tolist(),
        improvement=delta,
        work=work,
        triangles=len(tri),
        size=n,
        nnz=g.nnz,
        residual=e,
        factor_s=factor_s,
        fill=fill,
    )


def bracket(s, parts, step, exact=True):
    rows = {}
    for outer, key in [(True, "lo"), (False, "hi")]:
        t = time.perf_counter()
        z, stats = solve(*mesh(s, parts, step, outer, exact))
        rows[key] = dict(z=z.tolist(), **stats, seconds=time.perf_counter() - t)
        print(
            key,
            {k: v for k, v in stats.items() if k != "initial"},
            round(rows[key]["seconds"], 3),
            flush=True,
        )
    a, b = [np.array(rows[k]["z"]) for k in ("lo", "hi")]
    initial = [np.array(rows[k]["initial"]) for k in ("lo", "hi")]
    for diff in [a - initial[0], initial[1] - b, b - a]:
        need(np.min(np.linalg.eigvalsh(diff)) >= -1e-10, "energy order")
    return rows
