"""Check published examples and a real set of bound alternatives supplied by the caller."""

from pathlib import Path
from copy import deepcopy
import unittest
import sys
import json

if __package__:
    from . import mcu_limiter_057 as dut
else:
    import mcu_limiter_057 as dut


class Screen(unittest.TestCase):
    def test_vendor_examples(self):
        for r, nominal, ref in (
            (226, 120.0, [101.3, 120.0, 142.1]),
            (133, 200.0, [173.7, 201.5, 233.9]),
        ):
            actual = dut.threshold(r, drift=0)
            for x, y in zip(ref, actual, strict=True):
                self.assertAlmostEqual(x, y, delta=0.1)
            self.assertTrue(actual[0] < nominal < actual[2])

    def test_strict_boundaries(self):
        lo, hi = 140, 200
        op = dut.inverse(lo, hi)
        self.assertAlmostEqual(dut.threshold(op["strict_floor_kohm"])[2], hi)
        self.assertAlmostEqual(dut.threshold(op["strict_ceiling_kohm"])[0], lo)

    def test_drift_expands(self):
        initial = dut.threshold(165, 0)
        T = dut.threshold(165)
        self.assertLess(T[0], initial[0])
        self.assertEqual(T[1], initial[1])
        self.assertGreater(T[2], initial[2])

    def test_aux_counterexample(self):
        self.assertTrue(dut.inverse(140, 200)["nonempty"])
        self.assertFalse(dut.inverse(150, 200)["nonempty"])
        self.assertIsNone(dut.screen(150, 200, [4.75, 5.25], 3.9, 20, 30)["preferred"])

    def test_droop_blocks(self):
        self.assertIsNone(dut.screen(140, 200, [3.91, 5.25], 3.9, 20, 30)["preferred"])

    def test_outside(self):
        for r in (15, 232, 0, -1):
            with self.assertRaises(ValueError):
                dut.threshold(r)

    def test_hot_cost(self):
        x = dut.screen(140, 200, [4.75, 5.25], 3.9, 20, 30)["preferred"]
        self.assertAlmostEqual(
            x["normal_fet_mw"] * 1000,
            x["normal_max_drop_mv"] * x["estimated_ios_ma"][2],
        )
        self.assertAlmostEqual(
            x["full_short_fet_mw_at_model_clamp"]
            * x["short_continuous_required_theta_k_w"],
            30000,
        )


class Raw(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(cls, "paths"):
            raise unittest.SkipTest(
                "Supply source, trials and parts JSON for real-board checks"
            )
        cls.report = dut.study(*cls.paths)

    def setUp(self):
        self.source, self.trials, self.book = (
            json.loads(p.read_bytes()) for p in self.paths
        )
        self.probe = dut.assess(self.source)
        self.t = deepcopy(self.trials["alternatives"][0])
        self.rail = self.probe["port"]["rail"]
        self.bank = self.t["power_banks"][self.rail]

    def apply(self):
        return dut.application(self.source, self.t, self.book, self.probe)

    def test_no_new_pass(self):
        self.assertFalse(self.report["eligible_for_board"])
        self.assertIsNone(self.report["controller_operating_upper_ma"])
        self.assertEqual(len(self.report["trials"]), len(self.trials["alternatives"]))
        for d in self.report["profiles"].values():
            self.assertIsNone(d["leakage_max_ua"])
            self.assertFalse(d["strict_inverse"]["example_extra_10ma_fits"])
            self.assertTrue(
                d["original_screen_choice"]["estimated_ios_ma"][0]
                < d["pressure_screen_ma"]
            )

    def test_closed_cut(self):
        cut = self.apply()["cut"]
        moved = cut["move_to_switched_input"]
        self.assertTrue(
            set(self.bank["ports"]["input"] + self.bank["ports"]["enable"])
            <= set(moved)
        )
        self.assertFalse(set(cut["remaining_unswitched_pins"]) & set(moved))
        self.assertEqual(cut["ports"]["6"], cut["isolated_net"])

    def test_no_missing_input(self):
        self.bank["ports"]["input"].pop()
        with self.assertRaisesRegex(ValueError, "power pins"):
            self.apply()

    def test_no_substituted_pressure(self):
        self.bank["pressure_only_ma"] -= 0.01
        with self.assertRaisesRegex(ValueError, "supply evidence"):
            self.apply()

    def test_no_copied_max(self):
        self.bank["operating_max_ma"] = self.bank["pressure_only_ma"]
        with self.assertRaisesRegex(ValueError, "supply evidence"):
            self.apply()

    def test_no_substituted_resistor(self):
        [name, *_] = [
            p["id"]
            for p in self.t["parts"]
            if p["mpn"].startswith("CRCW") and self.rail in p["bind"].values()
        ]
        next(p for p in self.t["parts"] if p["id"] == name)["mpn"] = "other"
        self.t["schematic"]["bom"][name] = "other"
        with self.assertRaisesRegex(ValueError, "changed loads"):
            self.apply()


if __name__ == "__main__":
    Raw.paths = list(map(Path, sys.argv[1:4]))
    del sys.argv[1:4]
    unittest.main()
