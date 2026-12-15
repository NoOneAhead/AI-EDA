"""Exact cancellation, orientation and arithmetic regression tests."""

from fractions import Fraction as F
from math import nextafter, inf
import unittest
import numpy as np

from .integer import gram, magnitude, exact_boundary, KS, UNIT
from .rational import root, Exact
from .plane import Sheet
from .disk_fast import mesh, solve
from .cuts import partitions


class Audit(unittest.TestCase):
    def test_product_limbs(self):
        rng = np.random.default_rng(479300)
        for p in range(1, 62, 4):
            x = rng.integers(-(1 << p), 1 << p, size=(17, 8), dtype=np.int64)
            h = rng.integers(1, 1 << min(61, 104 - p), size=(17, 1), dtype=np.uint64)
            ref = abs(x.astype(object)) * h.astype(object) // KS
            self.assertTrue(np.array_equal(magnitude(x, h), ref))

    def test_exact_dot(self):
        r = np.random.default_rng(727)
        values = r.integers(1 - (1 << 45), 1 << 45, size=(299, 37), dtype=np.int64)
        exact = values.astype(object)
        self.assertTrue(np.array_equal(gram(values), exact.T @ exact))
        with self.assertRaisesRegex(ValueError, "dot range"):
            gram(np.array([[1 << 45]], dtype=np.int64))

    def test_outward_root(self):
        for x in [F(0), F(10**19, 97), F(127, 111), F(1, 2**258), F(1, 4)]:
            a = root(x)
            self.assertGreaterEqual(a * a, x)
            self.assertLess(max(0, a - F(1, 2**90)) ** 2, x if x else 1)

    def test_directed(self):
        task = object.__new__(Exact)
        v = F(1, 10)
        task.out = {"signed": [-v, F(0), v], "boundary": [F(0)] * 3}
        first, _, last = task.result()["signed"]
        self.assertLessEqual(first, -v)
        self.assertGreaterEqual(last, v)
        self.assertTrue(nextafter(first, inf) > -v and nextafter(last, -inf) < v)
        self.assertEqual(task.result()["boundary"].tolist(), [0] * 3)

    def test_hollow_foil(self):
        sheet = Sheet(
            (3400, 3000),
            100,
            ((1750, 1410, 500),),
            ((610, 700, 540), (2250, 2130, 720), (2730, 600, 240)),
        )
        answers = []
        for outer in (True, False):
            z, report = solve(*mesh(sheet, 16, 390, outer, True))
            self.assertTrue(np.linalg.eigvalsh(z)[0] > 0)
            answers.append(z)
            if not outer:
                self.assertEqual(report["verification"]["after_quanta"], 0)
        self.assertTrue(np.linalg.eigvalsh(answers[1] - answers[0])[0] > 0)

    def test_packed_boundary(self):
        # First endpoints differ by 32768 on a mesh with 131072 points.
        # Multiplication in int32 would alias a boundary edge with the diagonal.
        points = np.zeros((131072, 2))
        points[0], points[1], points[65536], points[32768] = (
            (0, 0),
            (4, 0),
            (4, 5),
            (0, 5),
        )
        cells = np.array([[0, 1, 65536], [65536, 32768, 0]], dtype=np.int32)
        s = Sheet((4, 5), 0, (), ())
        _, det = exact_boundary(s, points, cells, 12, True)
        self.assertEqual(det.tolist(), [20 * UNIT**2] * 2)
        for bad in [cells[::-1, ::-1], cells[:1], np.vstack([cells, cells])]:
            with self.assertRaises(ValueError):
                exact_boundary(s, points, bad, 12, True)

    def test_isolation_after_change(self):
        names = {"reg": 0, "a": 1, "b": 2}
        branches = {0: {1}, 1: {0, 2}, 2: {1}}
        tag = ("a", "b", "reg", "a")
        self.assertIn(tag, partitions(branches, names))
        branches[2].add(0)
        branches[0].add(2)
        self.assertNotIn(tag, partitions(branches, names))


if __name__ == "__main__":
    unittest.main()
