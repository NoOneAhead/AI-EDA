"""Real wiring, historical UNKNOWN and in-memory-only synthetic evidence controls."""

from copy import deepcopy
from contextlib import contextmanager
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import mcu_accuracy_055 as accuracy
import mcu_demand_054 as demand
import mcu_probe_057 as probe
import mcu_limiter_057 as limiter
import mlcc_screen_059 as caps
import rail_budget_059 as budget
from test_mcu_accuracy_055 import active_control, control
from test_mcu_demand_054 import control_book


def read(path):
    return json.loads(path.read_bytes())


@contextmanager
def hypothetical(doc, book, grades):
    # None of these fixtures is written to a library or accepted by production trust.
    p = doc["supply_audit"]
    ledger, rated, core = demand.reconstruct(doc, book)
    p["demand"] = ledger
    p["supply_groups"]["actual_operating_upper_ma"] = core
    p["checks"].update(
        actual_active_upper_ma=ledger["output_upper_ma"], regulator_capacity=rated
    )
    p["accuracy"], p["checks"]["full_rating_accuracy"] = accuracy.reconstruct(
        doc, grades
    )
    with (
        patch.object(demand, "trusted", return_value=book),
        patch.object(accuracy, "ratings", return_value=grades),
    ):
        yield


def operating(doc):
    spec = budget.inputs(doc)
    args = budget.subject(doc)
    return budget.review_loads(doc, spec, args)


class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path("output/v0.58.0/project58")
        cls.root = next(
            r for r in Path(__file__).resolve().parents if (r / project).is_dir()
        )
        cls.package = cls.root / project / "cold/initial/package"
        cls.phys = cls.root / project / "physical"
        cls.source = read(cls.package / "source.json")
        cls.trials = read(cls.phys / "supply/network/trials.json")["alternatives"]
        cls.parts = read(cls.root / "library/mcu_fit56/parts.json")

    def setUp(self):
        self.doc = deepcopy(self.source)
        self.p = self.doc["supply_audit"]
        self.book = control_book(self.p["demand"], self.doc)
        self.book[demand.MCU][demand.F0]["max_ma"] = 30
        self.grades = control(deepcopy(self.doc))

    def test_historical(self):
        d, ports, rows, extra = operating(self.doc)
        self.assertEqual(12, len(d["output_missing"]))
        self.assertEqual({}, extra)
        self.assertIsNone(d["output_upper_ma"])
        self.assertIsNone(d["input_upper_ma"])
        self.assertIsNone(self.p["checks"]["full_rating_accuracy"])
        self.assertEqual(
            10, sum(len(row["direct_unknown_capacitors"]) for row in rows.values())
        )
        self.assertEqual(probe.assess(self.doc), read(self.phys / "probe.json"))
        self.assertIsNone(caps.assess(self.doc)["approved_output_ma"])
        self.assertTrue(all(z["operating_upper_ma"] is None for z in rows.values()))

    def test_operating_and_joint(self):
        with hypothetical(self.doc, self.book, self.grades):
            d, _, rows, extra = operating(self.doc)
            op = extra["operating"]
            self.assertIs(op["regulator_accuracy"], True)
            self.assertTrue(op["rated_for_operation"])
            self.assertEqual(d["output_missing"], [])
            self.assertEqual(op["vin_extra_unknown"], [])
            self.assertAlmostEqual(
                op["input_upper_ma"] - op["output_upper_ma"], 2 * 1.25 + 2 * 0.002
            )
            for key, z in rows.items():
                self.assertAlmostEqual(
                    z["operating_upper_ma"], d["rails"][key]["upper_ma"]
                )
                self.assertAlmostEqual(z["known_total_ma"], sum(z["known_ma"].values()))
                self.assertNotEqual(z["operating_upper_ma"], op["pressure_ma"][key])
            screened = caps.assess(self.doc)
            self.assertEqual(screened["approved_output_ma"], d["output_upper_ma"])
            cap = screened["rails"]["VCC"]
            self.assertIsNone(cap["operating_ua"])
            self.assertEqual(
                cap["replacement_free_ua"] - cap["free_for_all_unproven_ua"], 9 * 2
            )
            self.assertTrue(
                all(
                    row["original_approved_ma"] == 0.002 for row in cap["pads"].values()
                )
            )
        for fn in (operating, probe.assess, caps.assess):
            with self.assertRaises(ValueError):
                fn(self.doc)

    def test_application_not_probe_claim(self):
        for ma in (0, 0.1):
            with self.subTest(ma=ma):
                for row in self.book[demand.TAP].values():
                    row["max_ma"] = ma
                with hypothetical(self.doc, self.book, self.grades):
                    sw = probe.assess(self.doc)
                    p = sw["port"]
                    self.assertEqual(p["approved_application_upper_ma"], ma)
                    self.assertIsNone(sw["unconditional_reference_upper_ma"])
                    self.assertIs(
                        sw["application_current_cap_covers_profile"], ma == 0.1
                    )
                    self.assertAlmostEqual(
                        sw["conditional_rail_subtotal_ma"],
                        p["known_subtotal_ma"]
                        - ma
                        + sw["conditional_probe_reference_upper_ma"],
                    )
                    for trial in deepcopy(self.trials):
                        stage = trial["power_banks"]["VCC"]
                        branch = self.p["demand"]["rails"]["VCC"]
                        # The ECO stage copies the source's separate pressure field.
                        stage["pressure_only_ma"] = branch["pressure_ma"]
                        row = limiter.application(self.doc, trial, self.parts, sw)
                        self.assertIsNone(row["leakage_max_ua"])
                        self.assertAlmostEqual(
                            row["conditional_fixed_subtotal_ma"],
                            sw["conditional_rail_subtotal_ma"]
                            - 30
                            - (
                                0.002
                                if stage["cout"] in trial["substitutions"]
                                else 0.0
                            ),
                        )
                        self.assertAlmostEqual(
                            row["pressure_screen_ma"],
                            120 + row["conditional_fixed_subtotal_ma"],
                        )
                    sw["conditional_probe_reference_upper_ma"] = 0
                    with self.assertRaises(ValueError):
                        limiter.application(self.doc, trial, self.parts, sw)

    def test_per_rail_overload_and_saturation(self):
        for ma in (250, 301):
            self.book[demand.MCU][demand.F0]["max_ma"] = ma
            with hypothetical(self.doc, self.book, self.grades):
                ledger, _, rows, extra = operating(self.doc)
                self.assertGreater(extra["operating"]["output_upper_ma"], 300)
                self.assertIs(ledger["rated_for_operation"], ma == 250)
                self.assertIsNone(extra["operating"]["regulator_accuracy"])
                if ma > 300:
                    self.assertLess(
                        rows["VCC"]["sufficient_combined_unknown_ceiling_ma"], 0
                    )
                    self.assertIsNone(
                        rows["VCC"]["isolation_if_all_remaining_budget_free"]
                    )
                    cap = caps.assess(self.doc)["rails"]["VCC"]
                    self.assertLess(cap["free_for_all_unproven_ua"], 0)
                    self.assertIsNone(cap["maximum_k_if_no_other_load"])

    def test_failed_grade_does_not_invalidate_loads(self):
        self.grades[self.p["part"]]["VEXT"]["joint"]["enable_v"] = [1, 1]
        with hypothetical(self.doc, self.book, self.grades):
            _, _, _, extra = operating(self.doc)
            self.assertIsNone(extra["operating"]["regulator_accuracy"])
            self.assertGreater(extra["operating"]["input_upper_ma"], 0)
            self.p["checks"]["full_rating_accuracy"] = True
            with self.assertRaises(ValueError):
                operating(self.doc)

    def test_partial_inputs_and_no_pressure_transfer(self):
        del self.book[demand.LDO]
        with hypothetical(self.doc, self.book, self.grades):
            _, _, rows, extra = operating(self.doc)
            op = extra["operating"]
            self.assertIsNone(op["input_upper_ma"])
            self.assertIsNone(op["regulator_accuracy"])
            self.assertGreater(op["output_upper_ma"], 0)
            self.assertEqual(len(op["vin_extra_unknown"]), 2)
            self.assertEqual(len(rows["VCC"]["unresolved"]), 0)
            self.p["demand"]["input_upper_ma"] = op["pressure_ma"]["VIN"]
            with self.assertRaises(ValueError):
                operating(self.doc)

    def test_missing_output(self):
        for kind, changed in (
            (demand.MCU, {"grade": "absolute"}),
            (demand.MCU, {"temperature_c": [-40, 85]}),
            (demand.TAP, {"interfaces": []}),
            (demand.CAP, {"grade": "test"}),
            (demand.CAP, {"temperature_c": [25, 25]}),
            (demand.CAP, {"voltage_v": [3.6, 6]}),
            (demand.CAP, {"max_ma": True}),
            (demand.CAP, {"source_sha256": "0" * 64}),
        ):
            book = deepcopy(self.book)
            for row in book[kind].values():
                row.update(changed)
            with (
                self.subTest(kind=kind, changed=changed),
                hypothetical(self.doc, book, self.grades),
            ):
                d, _, rows, extra = operating(self.doc)
                op = extra["operating"]
                self.assertTrue(d["output_missing"])
                self.assertIsNone(op["output_upper_ma"])
                self.assertIsNone(op["input_upper_ma"])
                self.assertIsNone(op["regulator_accuracy"])
                self.assertIsNone(rows["VCC"]["operating_upper_ma"])
                if kind != demand.CAP:
                    self.assertGreater(rows["VEXT"]["operating_upper_ma"], 0)

    def test_declared_load_independent_sequence(self):
        import mcu_matrix_055 as matrix
        import mcu_load_053 as loads

        with hypothetical(self.doc, self.book, self.grades):
            passive = loads.passive(self.doc)["output"]
            self.assertAlmostEqual(
                passive["VCC"]["total_upper_ma"],
                self.p["demand"]["rails"]["VCC"]["upper_ma"],
            )
            unknown = set(loads.audit(self.doc, None)["unknown"])
            self.assertIn("terminal_potentials_not_solved", unknown)
            self.assertIn("ramp_and_sequence_unknown", unknown)
            self.assertNotIn("active_current_not_guaranteed", unknown)
            proof = active_control(self.doc)
            self.assertTrue(matrix.evaluate_operating(self.doc, proof))
            proof["branch_upper_ma"]["VCC"].clear()
            with self.assertRaises(ValueError):
                matrix.evaluate_operating(self.doc, proof)

    def test_stale_metadata(self):
        with hypothetical(self.doc, self.book, self.grades):
            spec = budget.inputs(self.doc)
            args = budget.subject(self.doc)
            for key, bad in (("unknown", ["omitted"]), ("working_ma", None)):
                with self.assertRaises(ValueError):
                    budget.review_loads(self.doc, spec, dict(args, **{key: bad}))
            self.p["demand"]["rails"]["VIN"]["branches"]["VCC"]["max_ma"] += 1
            with self.assertRaises(ValueError):
                operating(self.doc)


if __name__ == "__main__":
    unittest.main()
