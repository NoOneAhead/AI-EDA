"""Exact finite change decomposition for one fixed dual. Single small CPU coupon only."""

from pathlib import Path
from collections import defaultdict
import json
import math

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve

from face_coupon_059 import coupon, check


def explain(q, a, b):
    left, right = b["heat_system"], a["heat_system"]
    check(
        b["refined"]["xy_rectangles_um"] == a["refined"]["xy_rectangles_um"]
        and left["shunt"] == right["shunt"],
        "same cells",
    )
    cells = b["refined"]["xy_rectangles_um"]
    n = len(cells)
    _, holes = coupon.geometry(q)
    before = np.array(a["rise_k"])
    after = np.array(b["rise_k"])
    peak = np.argmax(after)
    i, j, g = np.array(left["edges"]).T
    i, j = i.astype(int), j.astype(int)
    other = np.array(right["edges"])
    check(np.array_equal(other[:, :2], np.stack((i, j)).T), "edge support")
    A = coo_matrix(
        (np.r_[-g, -g], (np.r_[i, j], np.r_[j, i])), shape=(len(before),) * 2
    ).tocsc()
    A += diags(np.asarray(left["shunt"]) - np.asarray(A.sum(axis=0)).ravel())
    rhs = np.zeros(len(before))
    rhs[peak] = 1
    dual = spsolve(A, rhs, permc_spec="MMD_AT_PLUS_A")
    by_edges = (dual[i] - dual[j]) * (before[i] - before[j]) * (other[:, 2] - g)
    groups = defaultdict(float)
    for u, v, w in zip(i, j, by_edges, strict=True):
        if u // n != v // n:
            check(abs(w) < 1e-12, "vertical links changed")
            continue
        p, z = cells[u % n], cells[v % n]

        def nearest(h, r):
            x, y = h["at"]
            return math.hypot(max(r[0] - x, x - r[2], 0), max(r[1] - y, y - r[3], 0))

        wall = min(nearest(h, r) - h["tool"] * 0.5 for h in holes for r in (p, z))
        outer = min(nearest(h, r) - h["land"] * 0.5 for h in holes for r in (p, z))
        name = "barrel" if wall < 0 else "rim" if outer < 0 else "other"
        groups[name] += float(w)
    groups["projection"] = float(
        dual @ (np.array(left["rhs"]) - np.array(right["rhs"]))
    )
    groups["peak_shift"] = float(before[peak] - before.max())
    delta = float(after.max() - before.max())
    err = abs(sum(groups.values()) - delta)
    check(err < 1e-4, "adjoint balance")
    return dict(
        pitch=q["conditions"]["pitch_um"],
        prior=a["max_rise_k"],
        next=b["max_rise_k"],
        delta_k=delta,
        terms_k=groups,
        residual_k=err,
    )


if __name__ == "__main__":
    import sys

    results = []
    for step in (500, 250, 200, 125):
        q = coupon.fixture(step)
        exe = Path(sys.argv[1])
        a = coupon.solve(exe, q)
        q["conditions"]["face_copper"] = True
        b = coupon.solve(exe, q)
        d = explain(q, a, b)
        print(d, flush=True)
        results.append(d)
    Path(sys.argv[2]).write_text(json.dumps(results, indent=2))
