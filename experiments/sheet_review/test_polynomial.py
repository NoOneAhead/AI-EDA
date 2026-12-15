"""Compare quadratic edge corrections to separate analytic problems."""

from math import log, pi
import numpy as np
from fraction_plate_058 import domain
from .plane import need
from .disk_fast import solve


def specimen(kind, n, primal):
    t, ends = domain(kind, n, primal)
    points = sorted(set(p for row in t for p in row))
    ids = {p: i for i, p in enumerate(points)}
    tri = np.asarray([[ids[p] for p in row] for row in t])
    tags = np.zeros(len(points), dtype=int)
    for j, end in enumerate(ends):
        for p in end:
            tags[ids[p]] = j + 1
    pairs = np.stack([np.roll(tri, -1, axis=1), np.roll(tri, 1, axis=1)], axis=2)
    edges, opp, count = np.unique(
        np.sort(pairs, axis=2).reshape(-1, 2),
        axis=0,
        return_inverse=True,
        return_counts=True,
    )
    opp = opp.reshape(-1, 3)
    contact = np.where(
        (count == 1) & (tags[edges[:, 0]] == tags[edges[:, 1]]), tags[edges[:, 0]], 0
    )
    a = np.asarray(t, dtype=float)
    # Affine basis from the inverse Vandermonde matrix.
    vand = np.concatenate((np.ones((*a.shape[:2], 1)), a), axis=2)
    area = np.linalg.det(vand) * 0.5
    need(np.all(area > 0), "fixture orientation")
    g = np.linalg.inv(vand)[:, 1:, :]
    k = g.transpose((0, 2, 1)) @ g * area[:, None, None]
    if primal:
        return solve(tri, tags, k, (opp, contact == 0, True))
    return solve(opp, contact, k * 4, (opp, (count == 2) | (contact > 0), False))


def controls():
    out = []
    for kind, n, exact in [("strip", 7, 7 / 3)] + [
        ("ring", n, log(5) / (2 * pi)) for n in (8, 16, 32, 64)
    ]:
        z, a = specimen(kind, n, True)
        y, b = specimen(kind, n, False)
        lo, hi = float(z[0, 0]), float(y[0, 0])
        need(lo - 1e-12 <= exact <= hi + 1e-12, "outside reference")
        if kind == "strip":
            need(max(abs(exact - lo), abs(exact - hi)) < 1e-12, "strip exactness")
        else:
            need(
                lo < exact < hi and min(a["improvement"], b["improvement"]) > 0,
                "nontrivial annulus",
            )
        out.append(
            dict(
                kind=kind,
                n=n,
                exact=exact,
                raw_lo=lo - a["improvement"],
                raw_hi=hi + b["improvement"],
                lo=lo,
                hi=hi,
                relative_gap=(hi - lo) / exact,
            )
        )
    need(
        all(
            x["relative_gap"] > y["relative_gap"]
            for x, y in zip(out[1:-1], out[2:], strict=True)
        ),
        "annulus contraction",
    )
    return out
