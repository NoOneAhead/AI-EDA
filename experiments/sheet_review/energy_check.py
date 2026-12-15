"""Independent exact vertex quadrature on two pressure directions of a small perforated plate."""

from fractions import Fraction as F
from collections import defaultdict
from unittest.mock import patch
import json
import numpy as np
from sheet_review import integer as impl
from sheet_review.disk_fast import mesh, solve
from sheet_review.plane import Sheet


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(args, flow, result):
    cells, dets, index, keep, primal, v, state, x, k, tags = args
    size = state.shape[1]
    require(size == 2, "two port test")
    S = impl.S
    # Independent conversion to nearest-even of the binary trial, as used by the proposal.
    potential = np.array(
        [[0, 0], *[[round(float(y) * S) for y in row] for row in state]], dtype=object
    )
    coeff = np.zeros((len(keep), size), dtype=object)
    coeff[keep] = np.array(
        [[round(float(y) * S) for y in row] for row in x], dtype=object
    )
    traces = defaultdict(list)
    flux = defaultdict(lambda: np.zeros(size, dtype=object))
    total = np.zeros((size, size), dtype=object)
    for h, (cell, edges) in enumerate(zip(cells, index, strict=True)):
        pts = cell.astype(object)
        a, b, c = pts
        dx, dy = b - a
        ex, ey = c - a
        det = dx * ey - ex * dy
        require(det == int(dets[h]) and det > 0, "physical area")
        gradients = np.array([[dy - ey, ex - dx], [ey, -ex], [-dy, dx]], dtype=object)
        constant = (
            gradients.T @ potential[v[h]]
            if primal
            else -pts.T @ (flow[0][edges].astype(object) * flow[1][h, :, None])
        )
        sampled = []
        for j in range(3):
            # Derivative of 4 lambda_i lambda_j, evaluated at vertex j.
            bubble = sum(
                np.outer(gradients[i], 4 * coeff[edges[3 - i - j]])
                for i in range(3)
                if i != j
            )
            sampled.append(
                constant - bubble
                if primal
                else constant + np.stack([-bubble[1], bubble[0]])
            )
        # Integrate affine field products using area/12*(I+11').
        gram = sum(m.T @ m for m in sampled) + sum(sampled).T @ sum(sampled)
        total += gram * F(1, 24 * det * S * S)
        if not primal:
            for i, edge in enumerate(edges):
                a, b = (i + 1) % 3, (i + 2) % 3
                u, w = pts[b] - pts[a]
                normal = np.array([w, -u], dtype=object)
                face = []
                for j in (a, b):
                    face.append(
                        np.array([F(q, det) for q in normal @ sampled[j]], dtype=object)
                    )
                traces[edge].append(face)
                if tags[edge]:
                    flux[tags[edge]] += sum(face) * F(1, 2)
    if primal:
        U = potential[1:3] * F(1, S)
        total = U + U.T - total
    else:
        for idx, rows in traces.items():
            if len(rows) == 2:
                for a, b in zip(rows[0], reversed(rows[1]), strict=True):
                    require(not np.any(a + b), "normal mismatch")
            elif not tags[idx]:
                require(not np.any(rows), "insulated flux")
        require(
            flux[1].tolist() == [-S, -S]
            and flux[2].tolist() == [S, 0]
            and flux[3].tolist() == [0, S],
            "port conservation",
        )
    candidate = np.asarray([[F(float(k)) for k in r] for r in result], dtype=object)
    slack = total - candidate if primal else candidate - total
    a, b, c, d = slack.ravel()
    require(a >= 0 and d >= 0 and b == c and a * d >= b * b, "inward rounding")
    return dict(
        cells=len(cells),
        dual=not primal,
        contacts=len(flux),
        exact_psd_difference=True,
        largest_guard=max(float(a), float(d)),
    )


def trial(s, n, step, outer):
    seen = {}
    fn = impl.energy
    solve_flux = impl.equilibrate

    def remember(*args):
        seen["input"] = args
        return fn(*args)

    def currents(*args):
        seen["flow"] = solve_flux(*args)
        return seen["flow"]

    with (
        patch.object(impl, "energy", remember),
        patch.object(impl, "equilibrate", currents),
    ):
        z, _ = solve(*mesh(s, n, step, outer, True))
    return verify(seen["input"], seen.get("flow"), z)


if __name__ == "__main__":
    s = Sheet(
        (3400, 3000),
        100,
        ((1750, 1410, 500),),
        ((610, 700, 540), (2250, 2130, 720), (2730, 600, 240)),
    )
    print(
        json.dumps(
            [trial(s, n, 480, outer) for n in [12, 20] for outer in [True, False]],
            indent=2,
        )
    )
