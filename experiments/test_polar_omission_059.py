"""Independent small-network and negative checks for omitted signed edges."""

import unittest
from fractions import Fraction as F

import polar_omission_059 as q


class Controls(unittest.TestCase):
    def test_diameter_upper_for_rational_chain(self):
        d = q.diameter([(1, 2, 3.0), (2, 3, 7.0), (2, 4, 9.0)])
        self.assertGreaterEqual(d, 2 * (F(1, 3) + F(1, 7)))
        self.assertLessEqual(d - 2 * (F(1, 3) + F(1, 7)), F(4, q.S))

    def test_reinsert_both_polarities(self):
        shape = q.diameter([(0, 1, 2.0), (1, 2, 8.0)])
        count = 1000
        mass = 5e-8
        cert = q.limit(shape, count, mass, 35)
        # Adding an edge in parallel to the chain. Compare exact rationals.
        r = F(1, 2) + F(1, 8)
        for key, norm in [
            ("reported_sum", F(mass)),
            ("cutoff_only", count * q.THRESHOLD),
        ]:
            for sign in [-1, 1]:
                ratio = 1 / (1 + r * sign * norm * 35 / q.RHO)
                proof = cert[key]
                self.assertLessEqual(F(proof["lower_factor"]), ratio)
                self.assertGreaterEqual(F(proof["upper_factor"]), ratio)
                self.assertGreaterEqual(
                    F(proof["inverse_relative_error"]), abs(ratio - 1)
                )

    def test_transfer_bound_and_open_branch_guards(self):
        g = dict(
            nodes=5,
            edges=4,
            ports={"s": 0, "h": 1, "l": 2, "r": 3, "t": 4},
            conductance_s=[(0, 1, 2.0), (1, 2, 1.0), (2, 3, 4.0), (3, 4, 8.0)],
        )
        ports = dict(
            high="h",
            low={"L": "l"},
            source="s",
            sinks=["h", "l", "r", "t"],
            preload="r",
        )
        plane = g["conductance_s"][-2:]
        cert = q.limit(q.diameter(plane), 1, 1e-11, 35)
        q.transfer(cert, g, plane, ports)
        m = cert["cutoff_only"]["articulation"]["L"]
        self.assertTrue(m["direction_resolved"])
        self.assertGreater(m["minimum_downstream_uv_per_ma"], 990)
        self.assertEqual(m["isolated"], ["h"])
        with self.assertRaisesRegex(ValueError, "cut belongs"):
            q.transfer(cert, g, g["conductance_s"], ports)
        g["conductance_s"].append((0, 3, 0.01))
        g["edges"] += 1
        with self.assertRaisesRegex(ValueError, "missing articulation"):
            q.transfer(cert, g, plane, ports)

    def test_reject_invalid_claims(self):
        for links in [
            [(1, 1, 5.0)],
            [(1, 2, 3.0), (3, 4, 1.0)],
            [(0, 1, float("nan"))],
            [(0, 1, -0.1)],
        ]:
            with self.assertRaises(ValueError):
                q.diameter(links)
        for args in [
            (F(1), 0, 1e-13, 35),
            (F(1), 1, 2e-10, 35),
            (F(1), 5, -1e-11, 35),
            (F(100), 1000000, 0, 35),
        ]:
            with self.assertRaises(ValueError):
                q.limit(*args)
        self.assertEqual(
            q.limit(F(1), 0, 0, 35)["cutoff_only"]["inverse_relative_error"], 0
        )


if __name__ == "__main__":
    unittest.main()
