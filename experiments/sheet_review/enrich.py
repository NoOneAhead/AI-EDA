"""Nested trial fields using quadratic edge functions B_i=4 lambda_j lambda_k.

For P1, the extremal principle is max(2 I.V - energy). Correct the
potential by subtracting edge bubbles that vanish on terminal edges. For
CR, minimize complementary energy. Add a rotated gradient, continuous
normal across edges, zero on insulated edges and zero *total* at each
terminal. This preserves the flux constraints of the original CR solution
in exact arithmetic. The same Laplacian block applies in either space.
"""

import numpy as np
from .plane import need
from scipy.sparse import coo_matrix


def tighten(z, v, k, extra, state, steps=10, collector=None):
    edges, keep, potential = extra
    terms = z.shape[1]
    n = len(keep)
    if not potential:
        k = k * 0.25
    # Integral of grad(B_i).grad(B_j) = 8/3 K_ij off diagonal,
    # 4/3 trace(K) on the diagonal. Linear gradients are constant.
    h = k * (8.0 / 3.0)
    h[:, np.arange(3), np.arange(3)] = (4.0 / 3.0) * np.trace(k, axis1=1, axis2=2)[
        :, None
    ]
    a = coo_matrix(
        (
            h.ravel(),
            (np.repeat(edges, 3, axis=1).ravel(), np.tile(edges, (1, 3)).ravel()),
        ),
        shape=(n, n),
    ).tocsr()
    a = a[keep][:, keep]
    diag = a.diagonal()[:, None]
    need(np.all(diag > 0), "edge stiffness")
    u = np.vstack([np.zeros((1, terms)), state])
    if potential:
        local = k * (-4.0 / 3.0)
        g = coo_matrix(
            (
                local.ravel(),
                (np.repeat(edges, 3, axis=1).ravel(), np.tile(v, (1, 3)).ravel()),
            ),
            shape=(n, len(u)),
        ).tocsr()
    else:
        idx = np.roll(v, 1, axis=1)
        jj = np.roll(v, -1, axis=1)
        g = coo_matrix(
            (
                np.tile([4.0 / 3.0, -4.0 / 3.0], edges.size),
                (np.repeat(edges.ravel(), 2), np.stack([idx, jj], axis=2).ravel()),
            ),
            shape=(n, len(u)),
        ).tocsr()
    rhs = g[keep] @ u
    del g, u
    residual = rhs
    x = np.zeros_like(rhs)
    direction = None
    prev = None
    for _ in range(steps):
        scaled = residual / diag
        size = (residual * scaled).sum(axis=0)
        d = (
            scaled
            if direction is None
            else scaled + direction * (size / (prev + 1e-80))
        )
        ad = a @ d
        alpha = size / ((d * ad).sum(axis=0) + 1e-80)
        x += d * alpha
        residual = residual - ad * alpha
        direction = d
        prev = size
    # Use the achieved energy change even when the edge solve is
    # incomplete. The stationary cross term alone would exaggerate gain.
    t = x.T @ (rhs * 2 - a @ x)
    delta = (t + t.T) / 2
    need(
        np.isfinite(delta).all() and np.min(np.linalg.eigvalsh(delta)) >= -1e-10,
        "complement",
    )
    if collector is not None:
        collector.append(x)
    return z + (delta if potential else -delta), float(np.max(np.diag(delta))), len(rhs)
