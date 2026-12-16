"""Small exact thermal graphs and direction-of-inference controls."""

from fractions import Fraction as F
import unittest
import thermal_bound_060 as heat


def inverse(nx, ny, lateral, gaps, sink):
    """Explicit dense Gauss-Jordan, deliberately independent of the bound."""
    cols = nx * ny
    layers = len(gaps) + 1
    n = cols * layers
    a = [[F(j == n + i) for j in range(n * 2)] for i in range(n)]

    def edge(u, v, k):
        a[u][u] += k
        a[v][v] += k
        a[u][v] -= k
        a[v][u] -= k

    for i in range(n):
        layer, m = divmod(i, cols)
        if layer in (0, layers - 1):
            a[i][i] += sink
        if layer:
            # Deliberately unequal loading along the vertical paths.
            edge(i, i - cols, gaps[layer - 1] * (30 if m == layer else 1))
        if m % nx:
            edge(i, i - 1, lateral * (1 + i % 3))
        if m >= nx:
            edge(i, i - nx, lateral * (1 + i % 4))
    for j in range(n):
        a[j] = [x / a[j][j] for x in a[j]]
        for k in range(n):
            if k != j and a[k][j]:
                a[k] = [x - a[k][j] * y for x, y in zip(a[k], a[j], strict=True)]
    return [row[n:] for row in a]


def peak(g, p):
    return max(sum(x * y for x, y in zip(row, p, strict=True)) for row in g)


class Bounds(unittest.TestCase):
    def test_stack(self):
        for nx, ny, z, h in [
            (2, 2, [F(7)], F(1, 8)),
            (2, 3, [F(5), F(1, 4)], F(1, 3)),
            (3, 2, [F(1), F(3), F(4)], F(1, 6)),
        ]:
            g = inverse(nx, ny, F(1), z, h)
            b = heat.stack(nx, ny, F(1), z, h)
            self.assertGreater(min(map(min, g)), 0)
            self.assertLessEqual(max(map(max, g)), b["diagonal"])
            self.assertLessEqual(max(map(sum, g)), b["uniform"])
            # Uniform residual bound must account for all positive entries.
            self.assertGreater(max(map(sum, g)), max(map(max, g)))
            b.update(max_degree=9, max_abs=F(500))
            eps = F(1, 10**10)
            _, rise = heat.residual(b, eps, F(25))
            self.assertGreaterEqual(rise, max(map(sum, g)) * eps)

    def test_triangle(self):
        for side in (1, 2, 5, 10, 19):
            count = side * (side + 1) // 2
            source = {(0, 0): F(1)}
            work = F()
            for d in range(side):
                for i in range(d + 1):
                    j = d - i
                    left = source[i, j] - F(1, count)
                    self.assertGreaterEqual(left, 0)
                    if d + 1 == side:
                        self.assertEqual(left, 0)
                    else:
                        for target, m in (((i + 1, j), i + 1), ((i, j + 1), j + 1)):
                            y = left * F(m, d + 2)
                            source[target] = source.get(target, F()) + y
                            work += y * y
            # A deliberately large vertical penalty picks the largest patch.
            width = 2 * side - 1
            rz = F(10**6)
            cost, used = heat.spread_flow(width, width, F(1), rz)
            self.assertEqual(used, side)
            self.assertEqual(cost, work + rz / count)

    def test_power_placement(self):
        g = inverse(2, 2, F(1), [F(2)], F(1, 5))
        better = inverse(2, 2, F(1), [F(2)], F(1, 4))
        b = heat.stack(2, 2, F(1), [F(2)], F(1, 5))
        u = [F(1, 8)] * 8
        blob = [F(1)] + [F()] * 7
        self.assertEqual(sum(u), sum(blob))
        self.assertGreater(peak(g, blob), peak(g, u))
        self.assertGreaterEqual(peak(g, blob), peak(better, blob))
        ref = dict(enumerate(u))
        for target in (u, blob, [F(x, 80) for x in range(8)]):
            result, scale, extra = heat.template(
                b, peak(g, u), dict(enumerate(target)), ref, F()
            )
            self.assertGreaterEqual(result, peak(g, target))
            self.assertGreaterEqual(extra, 0)
            self.assertGreaterEqual(scale, 0)
        self.assertEqual(heat.template(b, peak(g, u), ref, ref, F())[0], peak(g, u))

    def test_density_and_total(self):
        b = heat.stack(100, 80, F(3, 10**5), [F(1, 10**4)] * 3, F(24, 10**8))
        self.assertEqual(heat.incremental(b, F(1), F(1))[0], "any_cell")
        self.assertEqual(heat.incremental(b, F(1), F(1, 32000))[0], "density")
        self.assertLess(b["diagonal"], b["column"])

    def test_bad_inputs(self):
        b = heat.stack(2, 2, F(1), [F(1)], F(1))
        for fn, args in (
            (heat.stack, (2, 2, F(), [F(1)], F(1))),
            (heat.stack, (2, 2, F(1), [F(-1)], F(1))),
            (heat.stack, (2, 2, F(1), [], F(1))),
            (heat.incremental, (b, F(-1))),
            (heat.incremental, (b, F(1), True)),
            (heat.incremental, (b, F(1), F(-1))),
            (heat.template, (b, F(1), {"hot": F(1)}, {"cold": F(2)}, F())),
            (heat.template, (b, F(1), {"a": F(-1)}, {"a": F(2)}, F())),
            (heat.template, (b, F(1), {"a": F(1)}, {"a": F(2)}, F(-1))),
            (heat.binary, (float("nan"),)),
            (heat.binary, (True,)),
        ):
            with self.subTest(fn=fn), self.assertRaises(ValueError):
                fn(*args)


if __name__ == "__main__":
    unittest.main()
