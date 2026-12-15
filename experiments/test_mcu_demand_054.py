"""M03 evidence controls. All numerical fixtures are synthetic and local to tests."""

import json
from pathlib import Path
from copy import deepcopy
import unittest
from unittest.mock import patch

import mcu_demand_054 as ledger

HISTORIC = Path("output/v0.53.0/project53/cold/initial/package/source.json")


def control_book(report, src):
    # Built in memory, never exported into the part library or a project report.
    maxima = {ledger.MCU: 202, ledger.TAP: 0.1, ledger.LDO: 1.25, ledger.CAP: 0.002}
    result = {}
    for rail in report["rails"].values():
        for row in rail["branches"].values():
            kind, mpn = row["scope"], row["mpn"]
            if kind in maxima:
                result.setdefault(kind, {})[mpn] = dict(
                    grade="application_limit"
                    if kind == ledger.TAP
                    else "operating_max",
                    scope=kind,
                    mpn=mpn,
                    source="https://example.invalid/control",
                    source_sha256="a" * 64,
                    locator="synthetic control only",
                    max_ma=maxima[kind],
                    voltage_v=[0, 6],
                    temperature_c=[-55, 125],
                )
    for h in src["headers"].values():
        if "VCC" in h["pins"]:
            mpn = src["schematic"]["bom"][h["id"]]
            pins = {str(i): k for i, k in enumerate(h["pins"], 1)}
            result[ledger.TAP][mpn].setdefault("interfaces", []).append(
                dict(feed=str(h["pins"].index("VCC") + 1), connections=pins)
            )
    return result


class DemandChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = next(
            root / HISTORIC
            for root in Path(__file__).resolve().parents
            if (root / HISTORIC).is_file()
        )
        cls.src = json.loads(path.read_bytes())
        cls.hist = ledger.reconstruct(cls.src, {})[0]
        cls.fixtures = control_book(cls.hist, cls.src)

    def result(self, book):
        src = deepcopy(self.src)
        report, rated, mcu = ledger.reconstruct(src, book)
        p = src["supply_audit"]
        p["demand"] = report
        p["checks"].update(
            actual_active_upper_ma=report["output_upper_ma"], regulator_capacity=rated
        )
        p["supply_groups"]["actual_operating_upper_ma"] = mcu
        return src

    def test_legacy_projection_is_not_accepted_evidence(self):
        self.assertNotIn("demand", self.src["supply_audit"])
        with self.assertRaises(ValueError):
            ledger.verify(self.src)
        self.assertIsNone(self.hist["output_upper_ma"])
        self.assertIsNone(self.hist["input_upper_ma"])
        self.assertEqual(len(self.hist["output_missing"]), 15)
        self.assertEqual(len(self.hist["rails"]["VIN"]["missing"]), 6)

    def test_claiming_a_limit_needs_an_independent_authority(self):
        src = self.result(self.fixtures)
        with patch.object(ledger, "trusted", return_value={}):
            with self.assertRaises(ValueError):
                ledger.verify(src)
        with patch.object(ledger, "trusted", return_value=self.fixtures):
            result = ledger.verify(src)
        self.assertGreater(result["output_upper_ma"], 300)
        self.assertTrue(result["rated_for_operation"])
        self.assertEqual(result["output_missing"], [])
        self.assertAlmostEqual(
            result["input_upper_ma"] - result["output_upper_ma"], 2 * 1.25 + 2 * 0.002
        )
        self.assertGreater(result["rails"]["VCC"]["operating_reserve_ma"], 0)

    def test_every_grade_and_range_checked(self):
        for key, value in [
            ("grade", "absolute"),
            ("grade", "typical"),
            ("grade", "test"),
            ("scope", "bypass_only"),
            ("mpn", "other"),
            ("temperature_c", [-40, 85]),
            ("voltage_v", [3.6, 3.6]),
            ("source_sha256", "0" * 64),
            ("source", ""),
            ("locator", ""),
            ("max_ma", True),
            ("max_ma", float("inf")),
            ("max_ma", float("nan")),
            ("max_ma", -2),
        ]:
            with self.subTest(key=key, value=value):
                book = deepcopy(self.fixtures)
                book[ledger.MCU][ledger.F0][key] = value
                report, rated, mcu = ledger.reconstruct(self.src, book)
                self.assertIsNone(mcu)
                self.assertIsNone(report["output_upper_ma"])
                self.assertIsNone(report["input_upper_ma"])
                self.assertIsNone(report["rated_for_operation"])
                self.assertTrue(rated)
                self.assertIsNotNone(report["rails"]["VEXT"]["upper_ma"])

    def test_more_than_rated_on_either_load(self):
        book = deepcopy(self.fixtures)
        book[ledger.MCU][ledger.F0]["max_ma"] = 301
        report, rated, _ = ledger.reconstruct(self.src, book)
        self.assertFalse(rated)
        self.assertFalse(report["rated_for_operation"])
        self.assertLess(report["rails"]["VCC"]["operating_reserve_ma"], 0)

    def test_input_and_output_are_not_interchangeable(self):
        book = deepcopy(self.fixtures)
        del book[ledger.LDO]
        report, _, _ = ledger.reconstruct(self.src, book)
        self.assertIsNone(report["input_upper_ma"])
        self.assertIsNotNone(report["output_upper_ma"])
        self.assertEqual(len(report["rails"]["VIN"]["missing"]), 2)
        del book[ledger.TAP]
        report, _, _ = ledger.reconstruct(self.src, book)
        self.assertIsNone(report["output_upper_ma"])
        self.assertEqual(len(report["output_missing"]), 4)

    def test_same_connector_different_load(self):
        book = deepcopy(self.fixtures)
        options = max((r["interfaces"] for r in book[ledger.TAP].values()), key=len)
        self.assertGreater(len(options), 1)
        options.pop()
        report, _, _ = ledger.reconstruct(self.src, book)
        self.assertIsNone(report["output_upper_ma"])
        self.assertEqual(len(report["output_missing"]), 1)

    def test_unreviewed_feed_never_disappears(self):
        src = deepcopy(self.src)
        src["schematic"]["bom"]["Z"] = "unknown"
        src["schematic"]["nets"]["VEXT"].append("Z.1")
        report, _, _ = ledger.reconstruct(src, self.fixtures)
        self.assertEqual(report["output_missing"], ["VEXT/Z.1"])
        self.assertIsNone(report["output_upper_ma"])

    def test_binding_mutations(self):
        for pad, wrong in [
            ("U2.1", "GND"),
            ("U2.36", "VEXT"),
            ("U3.5", "VCC"),
            ("U3.3", "GND"),
            ("C15.2", "VCC"),
            ("R9.1", "VCC"),
            ("J1.3", "VCC"),
        ]:
            with self.subTest(pad=pad):
                src = deepcopy(self.src)
                nets = src["schematic"]["nets"]
                next(pads for pads in nets.values() if pad in pads).remove(pad)
                nets[wrong].append(pad)
                with self.assertRaises(ValueError):
                    ledger.reconstruct(src, self.fixtures)

    def test_forged_ledger(self):
        with patch.object(ledger, "trusted", return_value={}):
            src = self.result({})
            ledger.verify(src)
            p = src["supply_audit"]
            for path, key, value in [
                (p["checks"], "actual_active_upper_ma", 18.6),
                (p["supply_groups"], "actual_operating_upper_ma", 120),
                (p["demand"], "output_missing", []),
                (p["demand"]["rails"]["VCC"], "pressure_ma", 1.0),
                (p["demand"]["rails"]["VEXT"]["branches"]["C15.1"], "max_ma", 0.0),
            ]:
                before = path[key]
                path[key] = value
                with self.assertRaises(ValueError):
                    ledger.verify(src)
                path[key] = before


if __name__ == "__main__":
    unittest.main()
