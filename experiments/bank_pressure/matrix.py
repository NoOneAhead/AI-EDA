"""Reduce a native positive DC conductance graph, independent sparse factorization."""

if __package__:
    from . import serial_cpu as serial_cpu
    from .bank import need
else:
    import serial_cpu as serial_cpu
    from bank import need
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu
from fractions import Fraction as F
from functools import lru_cache


class Reduced:
    def __init__(self, g, pairs, pins):
        p = g["ports"]
        n = g["nodes"]
        self.nodes = sorted(p)
        self.idx = {k: i for i, k in enumerate(self.nodes)}
        self.pairs = tuple(tuple(k) for k in pairs)
        ixs = [p[k] for k in self.nodes]
        flat = [k for pair in pairs for k in pair]
        need(
            2 <= n <= 60000
            and set(p) == set(pins)
            and 2 <= len(ixs) <= 64
            and len(ixs) == len(set(ixs))
            and min(ixs) >= 0
            and max(ixs) < n,
            "node identity",
        )
        need(
            all(len(pair) == 2 for pair in pairs)
            and len(flat) == len(set(flat))
            and set(flat) <= set(p),
            "pair identity",
        )
        data = np.asarray(g["conductance_s"], dtype=float)
        need(
            data.shape == (g["edges"], 3)
            and np.all(np.isfinite(data))
            and np.all(data[:, 2] > 0)
            and np.all(np.equal(data[:, :2], np.floor(data[:, :2])))
            and data[:, :2].min() >= 0
            and data[:, :2].max() < n,
            "invalid copper",
        )
        a, b = data[:, 0].astype(int), data[:, 1].astype(int)
        y = data[:, 2]
        need(np.all(a != b), "self-loop")
        lap = coo_matrix(
            (np.r_[y, y, -y, -y], (np.r_[a, b, a, b], np.r_[a, b, b, a])), shape=(n, n)
        ).tocsc()
        lu = splu(lap[1:, 1:], permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0)
        z = np.zeros((len(ixs), len(ixs)))
        residual = 0.0
        for j, node in enumerate(ixs[1:], 1):
            rhs = np.zeros(n)
            rhs[node] = 1.0
            rhs[ixs[0]] = -1.0
            v = np.r_[0.0, lu.solve(rhs[1:])]
            residual = max(residual, float(np.abs(lap @ v - rhs).max()))
            z[:, j] = v[ixs] - v[ixs[0]]
        reciprocity = float(np.max(np.abs(z - z.T)))
        need(
            residual < 1e-7 and reciprocity < 1e-8 and np.all(np.isfinite(z)),
            "matrix residual",
        )
        self.z = (z + z.T) / 2
        need(np.linalg.eigvalsh(self.z[1:, 1:])[0] > 0, "terminal SPD")
        self.evidence = dict(
            nodes=n,
            edges=g["edges"],
            ports=len(p),
            residual_a=residual,
            reciprocity_ohm=reciprocity,
            native_residual_a=g["residual_a"],
        )
        self.y = np.zeros_like(z)
        self.y[1:, 1:] = np.linalg.inv(self.z[1:, 1:])
        self.y[0, :] = -np.sum(self.y[1:, :], axis=0)
        self.y[:, 0] = -np.sum(self.y[:, 1:], axis=1)
        self.response = lru_cache(maxsize=2048)(self._solve)
        self.project = lru_cache(maxsize=16)(self._project)
        self.port = p
        self.edges = (a, b)

    def _project(self, shorts):
        rows = []
        for short, (a, b) in zip(shorts, self.pairs, strict=True):
            if short:
                vector = np.zeros(len(self.nodes))
                vector[self.idx[a]] = 1.0
                vector[self.idx[b]] = -1.0
                rows.append(vector)
        if not rows:
            return self.z
        r = np.asarray(rows)
        t = r @ self.z
        small = t @ r.T
        need(np.linalg.eigvalsh(small)[0] > 1e-13, "unresolved short")
        z = self.z - t.T @ np.linalg.solve(small, t)
        need(np.max(np.abs(r @ z)) < 1e-11, "short constraint")
        return z

    def _solve(self, shorts, coeff):
        need(sum(x for _, x in coeff) == 0, "floating functional")
        c = np.zeros(len(self.nodes))
        for k, x in coeff:
            c[self.idx[k]] += float(x)
        response = self.project(shorts) @ c
        return {k: float(response[i]) for k, i in self.idx.items()}

    def observe_current(self, p):
        row = {
            k: F(str(float(x)))
            for k, x in zip(self.nodes, self.y[self.idx[p]])
            if k != p
        }
        row[p] = -sum(row.values())
        return row

    def dominated(self, sources, high, low):
        need(
            len(sources) > 0 and len(set(sources + [high, low])) == len(sources) + 2,
            "cut labels",
        )
        n = self.evidence["nodes"]
        owner = list(range(n))

        def head(i):
            while owner[i] != i:
                owner[i] = owner[owner[i]]
                i = owner[i]
            return i

        stop = self.port[high]
        a, b = self.edges
        for i, j in zip(
            a.tolist() + [self.port[x] for x, _ in self.pairs],
            b.tolist() + [self.port[y] for _, y in self.pairs],
        ):
            if stop not in (i, j):
                owner[head(i)] = head(j)
        return all(head(self.port[k]) != head(self.port[low]) for k in sources)
