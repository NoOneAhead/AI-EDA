"""Small exact counterexamples for the terminal Loewner enclosure."""

from fractions import Fraction as F
import math
import unittest
import numpy as np

if __package__:
    from . import port_bound as p
else:
    import port_bound as p


def psd2(m):
    a, b, c, d = map(F, m.ravel())
    return b == c and a >= 0 and d >= 0 and a * d >= b * b


class Copper(unittest.TestCase):
    def test_comparison_rounds_outward_at_threshold(self):
        from sheet_review.run import deviations

        for sign in (-1, 1):
            x = -sign * 2.0**-54
            err = deviations({"v": [x] * 3}, {"v": sign})
            self.assertEqual(err["min_possible"], 1.0)
            self.assertEqual(err["max_possible"], math.nextafter(1.0, math.inf))

    def test_edited_archive_is_not_a_witness(self):
        from hashlib import sha256
        from pathlib import Path
        import tempfile
        from sheet_review.check_ports import check

        with tempfile.TemporaryDirectory() as path:
            project = Path(path)
            package = project / "cold/initial/package"
            package.mkdir(parents=True)
            (package / "source.json").write_bytes(b"{}")
            archived = project / "mesh.json"
            expected = sha256(b'{"lo":1,"hi":2}').hexdigest()
            archived.write_bytes(b'{"lo":1,"hi":1}')
            with self.assertRaisesRegex(ValueError, "mesh digest differs"):
                check(project, archived, expected)

    def test_exact_square(self):
        self.assertEqual(p.strip(100, 10, 35), (70 * p.UNIT,) * 2)

    def test_radical(self):
        a, b = p.strip(2, 7, 3)
        self.assertLess(a * a * 2, (42 * p.UNIT) ** 2)
        self.assertLess((42 * p.UNIT) ** 2, b * b * 2)
        self.assertEqual(b - a, 1)

    def test_mixed_copper_centers(self):
        from fractions import Fraction

        # 93 um dielectric between 35 and 18 um copper. Reversing the stack
        # cannot change resistance. Doubling all dimensions doubles G.
        a, b = p.barrel(390, 350, 93 + Fraction(35 + 18, 2))
        c, d = p.barrel(780, 700, 239)
        self.assertTrue(2 * a <= c <= d <= 2 * b)
        self.assertLess(p.barrel(390, 350, 120)[1], a)
        self.assertLess(b, p.barrel(390, 350, 119)[0])
        with self.assertRaises(ValueError):
            p.barrel(390, 350, Fraction(479, 4))

    def test_barrel(self):
        # Independent decimal truncation of pi only in this test.
        low = F("3.14159265358979323846264338327950288419716939937510")
        high = low + F(1, 10**50)
        self.assertLess(p.PI_LO, low)
        self.assertGreater(p.PI_HI, high)
        a, b = p.barrel(390, 350, 128)
        scale = F((390**2 - 350**2) * p.UNIT, 4 * 128)
        self.assertLess(a, low * scale)
        self.assertGreater(b, high * scale)

    def test_bad_geometry(self):
        for fn, args in [
            (p.strip, (0, 10, 10)),
            (p.strip, (2, -1, 1)),
            (p.barrel, (5, 5, 1)),
            (p.barrel, (5, 4, 0)),
            (p.grid, ((0.25, 1),)),
        ]:
            with self.assertRaises(ValueError):
                fn(*args)

    def test_foreign_edge(self):
        src = dict(
            board=dict(copper=[1], line=1, rules=dict(width_um={})),
            routes=[dict(net="n", vias=[], lines=[[[0, 0], [2, 0], 1]])],
        )
        with self.assertRaisesRegex(ValueError, "trace association"):
            list(p.edges(src, "n", [((1, 0, 0), (1, 2, 1), 1)]))

    def test_denormal(self):
        tiny = F(1, 2**1080)
        self.assertLess(p.rounded(-tiny, False), -tiny)
        self.assertGreater(p.rounded(tiny, True), tiny)
        self.assertEqual(p.rounded(F(-1, 2), True), -0.5)


class Certificate(unittest.TestCase):
    def test_exact_psd_order(self):
        z = np.eye(3)
        p.ordered(z, z)
        w = np.array([[1.0, 0, 1], [0, 0, 0], [1, 0, 1]])
        p.ordered(z, z + w)
        with self.assertRaises(ValueError):
            p.ordered(z + w, z)

    def test_single_ulp_negative(self):
        lo = np.eye(2)
        hi = lo.copy()
        hi[1, 1] = math.nextafter(1.0, 0.0)
        with self.assertRaises(ValueError):
            p.ordered(lo, hi)

    def test_indefinite_zero(self):
        z = np.eye(2)
        top = z + np.array([[0.0, 1e-20], [1e-20, 0.0]])
        with self.assertRaisesRegex(ValueError, "zero pivot"):
            p.ordered(z, top)

    def test_asymmetric(self):
        z = np.eye(2)
        top = z + np.array([[1.0, 1e-20], [0.0, 1.0]])
        with self.assertRaisesRegex(ValueError, "symmetric"):
            p.ordered(z, top)

    def test_unusable_guess(self):
        eye = np.eye(2, dtype=object)
        for y in (np.zeros((2, 2)), np.ones((2, 2)), np.full((2, 2), np.inf)):
            with self.assertRaises(ValueError):
                p.dyadic_form(eye, 0, eye, y)

    def test_indefinite_coarse_saddle(self):
        A = np.array([[1, 1], [1, -2]], dtype=object)
        B = np.array([[1], [0]], dtype=object)
        # Deliberately coarse approximation; the residual term is necessary.
        Y = np.array([[0.625, 0.3125], [0.3125, -0.3125]])
        S, d, r, eta = p.dyadic_form(A, 0, B, Y)
        exact = F(2, 3)
        self.assertLess(eta, 1)
        self.assertNotEqual(F(S[0, 0], d), exact)
        self.assertLessEqual(abs(F(S[0, 0], d) - exact), r)
        lo, _ = p.outward(S, d, F(1), r, False)
        hi, _ = p.outward(S, d, F(1), r, True)
        self.assertLessEqual(F(float(lo[0, 0])), exact)
        self.assertGreaterEqual(F(float(hi[0, 0])), exact)

    def test_binary_conversion(self):
        S = np.array([[7, 2], [2, 11]], dtype=object)
        d = 17
        exact = np.array([[F(a, d) for a in row] for row in S], dtype=object)
        for up in [False, True]:
            v, _ = p.outward(S, d, F(1), F(), up)
            rounded = np.array([[F(float(a)) for a in row] for row in v], dtype=object)
            self.assertTrue(psd2((rounded - exact) * (1 if up else -1)))

    def test_sheet_in_parallel(self):
        # Two successive strips of R=1/2,1/4. A sheet (z/t) is in parallel
        # with the first strip. The ports are the intermediate and far ends.
        board = dict(board=dict(copper=[2]))
        nodes = {0: 0, 1: 1, 2: 2}
        arcs = [(0, 1, (2 * p.UNIT,) * 2), (1, 2, (4 * p.UNIT,) * 2)]

        def solve(z, upper):
            v, _ = p.endpoint(
                board,
                nodes,
                [0, 1, 2],
                arcs,
                [(1, [0, 1], p.binary([[z]]))],
                F(1),
                upper,
            )
            return np.array([[F(float(a)) for a in row] for row in v], dtype=object)

        lo = solve(2.0, False)
        hi = solve(4.0, True)
        for z in (2, 3, 4):
            a = F(z, 2 * z + 2)
            exact = np.array([[a, a], [a, a + F(1, 4)]], dtype=object)
            self.assertTrue(psd2(exact - lo))
            self.assertTrue(psd2(hi - exact))

    def test_floating_component_rejected(self):
        with self.assertRaisesRegex(ValueError, "singular"):
            p.endpoint({}, {0: 0, 1: 1}, [0, 1], [], [], F(1), True)


if __name__ == "__main__":
    unittest.main()
