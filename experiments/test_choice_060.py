"""Checks for the voltage window, tolerance parity and original evidence."""

import copy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import unittest

import choice_060 as target


VIN = (4.75, 5.25)
VOUT = (3.201, 3.399)
MP = (67.3, 94.2, 909.0)
SOURCE = os.environ.get("SOURCE")
EXPECT = os.environ.get("SOURCE_SHA256")


def independent(vin, rt, rb, rf, rs, vr, ja):
    """Solve for the current leaving the bottom, eliminating the star voltage."""
    top = (vr + ja * rs) / rt
    bottom = top + ja if rf is None else (rf * (top + ja) + vin) / (rb + rf)
    sense = bottom * rb + ja * rs
    feed = bottom - top - ja
    return vr + sense, top, feed, sense


class Conditions(unittest.TestCase):
    def test_pll(self):
        ref = target.clocks(8, 0, 25, 4)
        self.assertEqual(ref["table_formula_nominal_ma"], 38.5)
        self.assertEqual(ref["formula_only_unloaded_ma"], 38.5)
        fails = target.clocks(8, 55, 25, 4)
        self.assertEqual(
            fails["uncovered"],
            ["MOSC_or_PLL_input", "PLL_output", "ICC_PLL200_condition"],
        )
        self.assertIsNone(fails["formula_only_unloaded_ma"])
        slow = target.clocks(8, 55, 24.5, 4)
        self.assertNotIn("PLL_output", slow["uncovered"])
        self.assertIn("ICC_PLL200_condition", slow["uncovered"])
        self.assertIsNone(slow["table_formula_nominal_ma"])
        for row in [
            (8, -55, 25, 4),
            (8, True, 25, 4),
            (8, 55, 24.9, 4),
            (8, 55, 25, 3),
        ]:
            with self.assertRaises(ValueError):
                target.clocks(*row)

    def test_guide(self):
        ok = target.guide_coverage(
            "CoreMark_100MHz", "synchronous_tx_100MHz", "controller_tx_50MHz", 75, 20
        )
        self.assertEqual([], ok["missing"])
        bad = target.guide_coverage(
            "CoreMark_100MHz", "uart_tx", "controller_tx_50MHz", 75, 30
        )
        self.assertEqual(["analog_ldo_leak", "serial_pair"], bad["missing"])
        with self.assertRaises(ValueError):
            target.guide_coverage("x", "y", "z", math.nan, 20)

    def test_kcl_bounds_and_counterexample(self):
        q = target.certify(MP, VIN, VOUT, 0.05, True, 80)
        self.assertTrue(q["conditional_window"])
        budget = q["budget_each_mv"] / 1000
        self.assertTrue(0.006 < budget < 0.0065)
        failed = q["outside_budget_witness"]
        self.assertLess(failed["slack_uv"], 0)
        self.assertAlmostEqual(failed["trial_mv"], budget * 1000 + 0.001)
        vo = independent(failed["vin"], *failed["rt_rb_rf_rs_vref_iadj"])[0]
        self.assertLess(vo, VOUT[0] + failed["trial_mv"] / 1000)
        rng = random.Random(60)
        for _ in range(1000):
            vin = rng.uniform(VIN[0] - budget, VIN[1] + budget)
            rt, rb, rf = [
                r * rng.uniform(0.999, 1.001) * rng.uniform(0.99945, 1.00055)
                + rng.uniform(0, 0.05)
                for r in MP
            ]
            rs = rng.uniform(0, 0.05)
            vr = rng.uniform(1.225, 1.270)
            ja = rng.uniform(-0.000120, 0.000120)
            vo, it, iff, va = independent(vin, rt, rb, rf, rs, vr, ja)
            self.assertTrue(VOUT[0] + budget <= vo <= VOUT[1] - budget)
            self.assertTrue(1.4 <= vin - vo <= 10)
            self.assertTrue(0.01 <= it)
            load = 0.08
            pl = (vin - vo) * (load + it) + (vin - va) * ja
            ptot = vin * (load + it + iff + ja) - vo * load
            self.assertLessEqual(pl * 1000, q["regulator_upper_mw"])
            self.assertLessEqual(ptot * 1000, q["power_excluding_load_upper_mw"])
            self.assertAlmostEqual(
                ptot,
                pl + it**2 * rt + iff**2 * rf + (it + iff + ja) ** 2 * rb + ja**2 * rs,
            )

    def test_wrong_sign_and_wrong_assumption(self):
        direct = (64.2, 104.0, None)
        self.assertTrue(
            target.certify(direct, VIN, VOUT, 0.05, False, 80)["conditional_window"]
        )
        self.assertFalse(
            target.certify(direct, VIN, VOUT, 0.05, True, 80)["conditional_window"]
        )
        self.assertFalse(
            target.certify(MP, VIN, VOUT, 0.05, True, 800)["conditional_window"]
        )
        self.assertFalse(
            target.certify((124, 174, 1690), VIN, VOUT, 0.05, True, 80)[
                "conditional_window"
            ]
        )
        self.assertFalse(
            target.certify((*MP[:2], None), VIN, VOUT, 0.05, True, 80)[
                "conditional_window"
            ]
        )
        for trial in [(True, 94.2, 909), (46.5, 94.2, 909), (67.3, 94.2, float("inf"))]:
            with self.assertRaises(ValueError):
                target.certify(trial, VIN, VOUT, 0.05, True, 80)
        for wire in [True, -0.1, 0.21, float("nan")]:
            with self.assertRaises(ValueError):
                target.certify(MP, VIN, VOUT, wire, True, 80)

    def test_report_authentication(self):
        with self.assertRaises(ValueError):
            target.report(b"{}", "0" * 64)


@unittest.skipUnless(
    SOURCE and EXPECT, "use SOURCE and SOURCE_SHA256 to run public baseline"
)
class Baseline(unittest.TestCase):
    def test_baseline_and_mutations(self):
        b = Path(SOURCE).read_bytes()
        self.assertEqual(sha256(b).hexdigest(), EXPECT)
        s = json.loads(b)
        data = target.inspect(s)
        self.assertEqual(
            sum(v is not None for v in data["remaining_limits_ma"].values()), 0
        )
        self.assertEqual(len(data["output_missing"]), 12)
        edits = [
            lambda q: q["supply_audit"]["regulation"]["limits"].update(
                tolerance_enable_v=5
            ),
            lambda q: q["supply_audit"]["demand"].update(output_upper_ma=300),
            lambda q: q["supply_audit"]["cases"][0].update(external_w=0),
            lambda q: q["supply_audit"]["cases"][0]["conditions"]["loads"][0].update(
                voltage_v=2
            ),
            lambda q: q["mux"].update(mpn="MSPM0G3507"),
            lambda q: q["schematic"]["nets"]["VIN"].remove(
                next(t for t in q["schematic"]["nets"]["VIN"] if t.endswith(".3"))
            ),
            lambda q: q["timing"]["contract"].update(positive_ppm=0),
        ]
        for i, f in enumerate(edits):
            sku = copy.deepcopy(s)
            f(sku)
            with self.subTest(index=i), self.assertRaises(ValueError):
                target.inspect(sku)


if __name__ == "__main__":
    unittest.main()
