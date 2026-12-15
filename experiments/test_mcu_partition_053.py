"""Small exact networks and brute-force extrema for the aggregate inequalities."""

from itertools import product
import unittest

from mcu_partition_053 import direct, frontier


class Partition(unittest.TestCase):
    def test_vertices_and_crossing(self):
        k = {"d1": 7.0, "d2": 3.0, "a": -4.0, "x": -1.0, "p": 2.0, "q": -0.5}
        f = frontier(
            k,
            ["d1", "d2"],
            ["a", "x"],
            {"p": [1.0, 2.0], "q": [0.0, 3.0]},
            10.0,
            (4.0, 2.0),
        )
        self.assertAlmostEqual(f["passive_min_uv"], 0.5)
        self.assertAlmostEqual(f["digital_floor_at_reference_other_ma"], 2.5)
        self.assertAlmostEqual(f["other_ceiling_at_reference_digital_ma"], 3.125)

        def brute(dsum, asum):
            return min(
                k["d1"] * d
                + k["d2"] * (dsum - d)
                + k["a"] * a
                + k["x"] * (asum - a)
                + p * k["p"]
                + q * k["q"]
                for d, a, p, q in product(
                    (0.0, dsum / 2, dsum), (0.0, asum / 2, asum), (1.0, 2.0), (0.0, 3.0)
                )
            )

        self.assertAlmostEqual(brute(4.0, 2.0), f["illustration_margin_uv"])
        cross = f["other_ceiling_at_fixed_combined_ma"]
        self.assertAlmostEqual(brute(10.0 - cross, cross), 0.0)
        self.assertLess(brute(10.0 - cross - 0.001, cross + 0.001), 0.0)

    def test_missing_or_duplicate_port(self):
        for extra in ([], ["a", "d"]):
            with self.assertRaisesRegex(ValueError, "partition"):
                frontier({"a": -1.0, "d": 1.0}, ["d"], extra, {}, 10.0, (5.0, 5.0))

    def test_inverse_not_assumed(self):
        for k in ({"a": -1.0, "d": -2.0}, {"a": 1.0, "d": 2.0}, {"a": -1.0, "d": 0.0}):
            f = frontier(k, ["d"], ["a"], {}, 10.0, (5.0, 5.0))
            self.assertFalse(f["inverse_supported"])
            self.assertNotIn("other_ceiling_at_fixed_combined_ma", f)

    def test_raw_negative_threshold(self):
        f = frontier(
            {"a": -1.0, "d": 1.0, "p": -30.0},
            ["d"],
            ["a"],
            {"p": [0.0, 2.0]},
            10.0,
            (5.0, 5.0),
        )
        self.assertLess(f["other_ceiling_at_fixed_combined_ma"], 0.0)

    def test_shared_tree(self):
        # 1 ohm common trunk, then 2 ohm to the analog and 4 ohm to the
        # digital terminal. The common trunk cancels in the differential.
        gram = dict(
            nodes=4,
            ports={"L": 0, "a": 2, "d": 3},
            conductance_s=[(0, 1, 1.0), (1, 2, 0.5), (1, 3, 0.25)],
        )
        uv, kcl = direct(gram, "L", "a", "d", {"a": 3.0, "d": 2.0})
        self.assertAlmostEqual(uv, 2000.0)
        self.assertLess(kcl, 1e-12)


if __name__ == "__main__":
    unittest.main()
