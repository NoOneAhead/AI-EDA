"""Regression and negative controls for mcu_leakage_056."""

from pathlib import Path
import sys
import json
import unittest
from copy import deepcopy
from unittest.mock import patch
import mcu_leakage_056 as screen


class Leakage(unittest.TestCase):
    def setUp(self):
        self.d = deepcopy(self.src)
        self.a = self.d["supply_audit"]
        self.ledger = self.a["demand"]

    def rejected(self):
        with self.assertRaises((ValueError, AssertionError)):
            screen.assess(self.d)

    def test_current_population(self):
        doc = screen.assess(self.d)
        self.assertEqual(doc["direct_output_count"], 10)
        self.assertEqual(doc["indirect_reset_count"], 1)
        self.assertEqual(len(doc["unknown"]), 12)
        self.assertEqual(len(doc["separate_clock_caps"]), 2)
        self.assertIsNone(doc["operating_upper_ma"])
        for n, k in {"VCC": 9, "VEXT": 1, "VIN": 2}.items():
            r = doc["rails"][n]
            self.assertEqual(len(r["items"]), k)
            self.assertIsNone(r["approved_leakage_ma"])
            self.assertIsNone(r["dynamic_peak_a"])
            self.assertTrue(
                all(
                    x["within_voltage_and_temperature_classes"]
                    for x in r["items"].values()
                )
            )

    def test_independent_sums(self):
        doc = screen.assess(self.d)
        x = doc["rails"]["VCC"]
        self.assertAlmostEqual(
            x["point_sum_ua_at_different_test_voltages"],
            3 * 25 / 106 + 4 * 100 / 5000 + 50 / 10000 + 25 / 500,
        )
        self.assertAlmostEqual(
            x["conditional_ua"], 3.399 * (3 / 106 + 4 / 5000 + 1 / 10000 + 1 / 500)
        )
        self.assertAlmostEqual(x["nominal_charge_uc"], 15.51 * 3.399)
        self.assertAlmostEqual(x["nominal_energy_uj"], 0.5 * 15.51 * 3.399**2)
        self.assertFalse(doc["reset"]["insert_new_rail_branch"])
        self.assertNotIn(doc["reset"]["terminal"], x["items"])
        self.assertGreater(
            doc["alternatives"][1]["max_spec_over_required_esr_ratio"], 1
        )
        self.assertGreater(
            doc["alternatives"][0]["ratio_to_old_if_both_ir_retained"], 1
        )

    def test_lifetime_point_is_not_operating_limit(self):
        # Two positive hypothetical conductances agree at the test voltage.
        # Both vary continuously; their current at actual voltage differs.
        for part, (_, rated, ir, _) in screen.TDK.items():
            i = screen.component(part, 3.399)

            def current(v, a):
                return (v / ir) * (1 + a * (1 - v / rated) ** 2)

            self.assertEqual(current(rated, 0), current(rated, 500))
            self.assertGreater(
                current(3.399, 500), i["conditional_ua_if_ir_retained_at_rail"]
            )
            self.assertFalse(
                screen.component(part, rated + 1)[
                    "within_voltage_and_temperature_classes"
                ]
            )

    def test_hot_endpoint_is_not_an_interval(self):
        def dcl(c, a):
            f = (c - 25) / 60
            return 0.5 + 4.5 * f + a * f * (1 - f)

        for temp in (25, 85):
            self.assertEqual(dcl(temp, 0), dcl(temp, 40))
        self.assertGreater(dcl(60, 40), 5)

    def test_forged_cap(self):
        branch = self.ledger["rails"]["VCC"]["branches"]
        cap = next(r for r in branch.values() if r["scope"] == screen.demand.CAP)
        cap["max_ma"] = 0.00001
        self.rejected()

    def test_bad_population(self):
        self.a["capacitors"]["bypass"].pop()
        self.rejected()

    def test_intrinsic_IR(self):
        with patch.dict(screen.loads.IR_MOHM, {next(iter(screen.TDK)): 21}):
            self.rejected()

    def test_duplicate(self):
        self.a["capacitors"]["bypass"][-1] = self.a["capacitors"]["bypass"][0]
        self.rejected()

    def test_same_voltage_rebind(self):
        rows = self.a["capacitors"]["bypass"]
        rows[1]["supply"] = rows[2]["supply"]
        self.rejected()

    def test_reset_swap(self):
        x = next(
            p
            for p in self.d["board"]["parts"]
            if p["bind"].get("1") == "NRST" and p["mpn"] in screen.TDK
        )
        x["bind"]["1"] = "VCC"
        self.rejected()

    def test_excess_temperature(self):
        self.d["source"]["max_rise_c"] = 32
        self.rejected()

    def test_unknown_probe(self):
        port = next(
            q
            for q in self.ledger["rails"]["VCC"]["branches"].values()
            if q["scope"] == screen.demand.TAP
        )
        port["max_ma"] = 0
        self.rejected()

    def test_promote_pressure(self):
        self.a["supply_groups"]["actual_operating_upper_ma"] = 120
        self.rejected()

    def test_promote_stress_to_hse(self):
        self.a["source"]["controller"]["hse"]["steady_max_ma"] = 8.5
        self.rejected()

    def test_changed_characterization(self):
        self.a["source"]["controller"]["flash_ma"][1] = 16.5
        self.rejected()


if __name__ == "__main__":
    path = Path(sys.argv.pop(1))
    Leakage.src = json.loads(
        (path / "source.json" if path.is_dir() else path).read_bytes()
    )
    unittest.main()
