"""Counterexamples for steady DC implications and archived configuration."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
import joint_058 as j


def small(edges, count=3):
    pins = {str(i): i for i in range(count)}
    return j.Paths(
        dict(ports=pins, nodes=count, conductance_s=edges, edges=len(edges)), list(pins)
    )


class Conditions(unittest.TestCase):
    def test_open_interval(self):
        self.assertEqual(j.band([3.9, 5.25], [3.9, 45], True), j.NO)
        self.assertEqual(j.band([1, 199], [1, 200], True), j.NO)
        self.assertEqual(j.band([2, 200], [1, 200], True), j.NO)
        self.assertEqual(j.band([3.6, 6], [3.6, 6]), j.YES)

    def test_upper_bound_crossing_is_inconclusive(self):
        self.assertEqual(j.band([3.8, 5.4], [3.9, 45], True, True), j.UNKNOWN)
        self.assertEqual(j.band([4, 6], [1, 1], False, True), j.NO)
        self.assertEqual(j.band([3, None], [1, 200]), j.UNKNOWN)

    def test_no_interpolation_or_typical(self):
        tests = [
            dict(vin_v=3.9, load_ma=10, max_ua=500),
            dict(vin_v=3.9, load_ma=100, max_ua=4000),
        ]
        self.assertEqual(
            j.point_evidence(tests, dict(vin_v=[3.9] * 2, load_ma=[100] * 2)), 4000
        )
        for vin, load in [(3.9, 80), (5.0, 100), (3.9, 130)]:
            self.assertIsNone(
                j.point_evidence(tests, dict(vin_v=[vin] * 2, load_ma=[load] * 2))
            )
        self.assertIsNone(
            j.point_evidence([dict(load_ma=300, typ_ua=2000)], dict(load_ma=[300] * 2))
        )

    def test_gate_and_silent_edit(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as d:
            f = Path(d) / "spec.json"
            f.write_bytes(
                j.BOOK.read_bytes().replace(b'"typ_ua":2000', b'"max_ua":2000')
            )
            with self.assertRaisesRegex(ValueError, "unreviewed specification"):
                j.profile(f)

    def test_parallel_and_reciprocal(self):
        g = small([[0, 1, 1.0], [1, 2, 1.0], [2, 0, 0.5]])
        for a, b in [("0", "2"), ("2", "0")]:
            item = g.span([a], [b])
            self.assertGreaterEqual(item["ohm"], 1.0)
            self.assertLess(item["ohm"], 1.000001)
            self.assertEqual(item["series_ceiling_ohm"], 2.0)

    def test_parallel_duplicates(self):
        g = small([[0, 1, 1.0], [1, 0, 1.0], [1, 2, 2.0]])
        self.assertAlmostEqual(g.span(["0"], ["2"])["ohm"], 1.0, places=6)

    def test_no_unpowered_island(self):
        with self.assertRaisesRegex(ValueError, "disconnected"):
            small([[0, 1, 1.0]])

    def test_invalid_branch(self):
        for conductance in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                small([[0, 1, 1.0], [1, 2, conductance]])

    def test_analytical_transfer_bound(self):
        # Unit drive across 0 and 2, 1-ohm and 2-ohm series resistors.
        # Arbitrary source and sink between any vertices cannot exceed 3 V per amp.
        g = small([[0, 1, 1.0], [1, 2, 0.5]])
        z = g.responses
        for p in z:
            for q in z:
                s = g.span([p], [q])["ohm"]
                for a in z:
                    for b in z:
                        self.assertLessEqual(
                            abs(z[a][p] - z[a][q] - z[b][p] + z[b][q]), s + 1e-14
                        )

    def test_reference_independent(self):
        g = small([[0, 1, 2.0], [0, 2, 1.0]])
        self.assertAlmostEqual(g.span(["1"], ["2"])["ohm"], 1.5)


class Actual(unittest.TestCase):
    def setUp(self):
        self.src = j.read(root / "source.json")
        self.trials = j.read(root / "trials.json")
        self.alt = self.trials["alternatives"][0]
        self.board = self.trials["layout"][0]["repair"]["access"]["board"]
        self.book = j.profile()

    def check(self):
        return j.contexts(
            self.src, self.alt["schematic"], self.board, self.book, self.alt
        )

    def test_does_not_assume_sole_output_contact(self):
        rail = next(iter(self.alt["power_banks"].values()))
        rail["ports"]["output"].pop()
        with self.assertRaisesRegex(ValueError, "candidate bindings"):
            self.check()

    def test_missing_return(self):
        rail = next(iter(self.alt["power_banks"].values()))
        self.alt["schematic"]["nets"][self.board["ground"]].remove(
            rail["ports"]["ground"][-1]
        )
        with self.assertRaisesRegex(ValueError, "topology"):
            self.check()

    def test_pressure_not_a_rating(self):
        rail = next(iter(self.alt["power_banks"].values()))
        rail["operating_max_ma"] = rail["pressure_only_ma"]
        with self.assertRaisesRegex(ValueError, "separate evidence"):
            self.check()

    def test_polarity(self):
        rail = next(iter(self.alt["power_banks"].values()))
        part = next(p for p in self.board["parts"] if p["id"] == rail["cout"])
        part["bind"]["1"], part["bind"]["2"] = part["bind"]["2"], part["bind"]["1"]
        with self.assertRaisesRegex(ValueError, "local assignments|polarity"):
            self.check()

    def test_missing_preload(self):
        bank = self.check()
        rail, item = next(iter(bank.items()))
        self.alt["schematic"]["nets"][rail].remove(item["resistor"] + ".1")
        with self.assertRaisesRegex(ValueError, "preload"):
            self.check()

    def test_stress_not_used_as_rating(self):
        report = j.read(output)
        self.assertEqual(report["source"], j.sha(root / "source.json"))
        for case in report["records"]:
            for v in case["rails"].values():
                self.assertIsNone(v["working_load_upper_ma"])
                self.assertIsNone(v["ground_working_upper_ua"])
                self.assertFalse(v["all_conditions_established"])
                self.assertEqual(v["checks"]["working_load_voltage"], j.UNKNOWN)
                for p in v["paths"].values():
                    self.assertLessEqual(p["ohm"], p["series_ceiling_ohm"])
                    self.assertLess(p["worst_residual_l1_a"], 2e-6)


if __name__ == "__main__":
    root = Path(sys.argv.pop(1))
    output = Path(sys.argv.pop(1))
    unittest.main()
