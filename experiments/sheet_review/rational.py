"""Exact pressure algebra on dyadic Loewner intervals."""

from fractions import Fraction as F
from math import isqrt, nextafter, inf
import numpy as np

from .intervals import Pressure
from .plane import need
from .port_bound import ordered


def restore(obj):
    if isinstance(obj, list):
        return [restore(v) for v in obj]
    if isinstance(obj, dict):
        return {k: restore(v) for k, v in obj.items()}
    if type(obj) is float:
        return F.from_float(obj)
    return obj


def root(value):
    need(value >= 0, "negative energy")
    p = 1 << 90
    q = isqrt((value.numerator * p * p) // value.denominator)
    if q * q * value.denominator < value.numerator * p * p:
        q += 1
    return F(q, p)


class Exact(Pressure):
    def prepare(self, lo, hi):
        ordered(lo, hi)

        def matrix(a):
            return np.pad(
                np.array([[F(float(v)) for v in row] for row in a], dtype=object),
                ((1, 0), (1, 0)),
            )

        lo, hi = matrix(lo), matrix(hi)
        return ((hi + lo) * F(1, 2), (hi - lo) * F(1, 2))

    def __init__(self, src, model, zeros):
        super().__init__(src, model, zeros)
        self.p = restore(self.p)
        self.index = {pin: i for ids in self.ids.values() for i, pin in enumerate(ids)}
        self.blank = np.asarray([F(0)] * 3, dtype=object)

    def term(self, obs, a, b):
        key = (*obs, a, b)
        if key not in self.drives:
            net = self.where[a]
            need(
                self.where[b] == net == self.where[obs[0]] == self.where[obs[1]],
                "pin identity",
            )
            i, j, r, s = (self.index[p] for p in key)
            m, w = self.maps[net]
            p = m[i, r] - m[i, s] - m[j, r] + m[j, s]
            d1 = w[i, i] + w[j, j] - 2 * w[i, j]
            d2 = w[r, r] + w[s, s] - 2 * w[r, s]
            rad = root(d1 * d2)
            if key in self.zeros:
                need(abs(p) <= rad, "open-branch witness")
                p = rad = F(0)
            self.drives[key] = (p, rad)
        return self.drives[key]

    def response(self, expr):
        def f(start, end):
            mid = rad = F(0)
            for j, (a, b) in enumerate(zip(start, end, strict=True)):
                net = self.where[a]
                need(
                    self.where[b] == net and (net == "GND") == bool(j),
                    "source and return",
                )
                if net in expr:
                    x, y = self.term(expr[net], a, b)
                    mid += -x if j else x
                    rad += y
            return np.array([mid - rad, mid, mid + rad], dtype=object) * 1_000_000

        return f

    def result(self):
        def directed(x, sign):
            need(type(x) in (int, F), "precision lost")
            v = float(x)
            return nextafter(v, sign * inf) if sign * (F(v) - x) < 0 else v

        return {
            k: np.array([directed(a, -1), float(b), directed(c, 1)])
            for k, (a, b, c) in self.out.items()
        }
