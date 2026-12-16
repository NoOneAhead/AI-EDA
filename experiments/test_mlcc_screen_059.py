import json
import os
from fractions import Fraction as F
from pathlib import Path
import unittest
from unittest.mock import patch

import mlcc_screen_059 as review


class Selection(unittest.TestCase):
    def test_codes_and_units(self):
        for case, nf, mv, code, ua in (
            ("0402", 10, 25000, "MD0402B103K250NHT-SA", F(1, 400)),
            ("0805", 100, 25000, "MD0805B104K250NHT-SA", F(1, 40)),
            ("0805", 1000, 25000, "MD0805BB105K250NHT-SA", F(5, 2)),
            ("0805", 4700, 10000, "MD0805BB475K100NHT-SA", F(47, 10)),
        ):
            x = review.evidence(case, nf, mv)
            self.assertEqual(x["catalog_code"], code)
            self.assertEqual(F(x["hot_point_nominal_basis_ua"]), ua)
            self.assertEqual(F(x["hot_point_nominal_basis_ir_mohm"]) * ua, F(mv, 1000))
            self.assertEqual(F(x["room_point_nominal_basis_ir_mohm"]) * ua, F(mv, 100))
            self.assertIsNone(x["in_service_max_ma"])

    def test_temperature_screening_not_operating_evidence(self):
        for suffix in ("EM", "BA", "BB", "BC"):
            self.assertEqual(review.eligible("0805", 4700, 3449, suffix), [])
        for suffix in ("SA", "SB", "SC", "SD"):
            options = review.eligible("0805", 4700, 3449, suffix)
            self.assertEqual([v["rated_mv"] for v in options], [10000, 6300])
            self.assertTrue(
                all(
                    v["hot_screen"] == "every_unit" and v["in_service_max_ma"] is None
                    for v in options
                )
            )

    def test_unlisted_voltages_and_shifted_columns(self):
        for args in (
            ("0402", 10, 50000),
            ("0805", 100, 100000),
            ("0805", 4700, 25000),
            ("0805", 4700, 16000),
            ("0402", 4700, 10000),
            ("0805", 1.0, 10000),
            ("0805", 100, 25000, "S1"),
        ):
            with self.assertRaises(ValueError):
                review.evidence(*args)
        self.assertEqual(review.eligible("0805", 4700, 10001, "SA"), [])
        with self.assertRaises(ValueError):
            review.eligible("0805", 100, False, "SA")

    def test_budget_reservations(self):
        a = F(47, 10)
        self.assertEqual(review.requirement(F(100), a, F(53)), 10)
        self.assertEqual(review.requirement(F(100), a, F(100)), 0)
        self.assertIsNone(review.requirement(F(100), a, F(101)))
        for args in (
            (F(-1), a, F()),
            (F(10), F(0), F()),
            (F(10), a, F(-1)),
            (F(1), a, False),
        ):
            with self.assertRaises(ValueError):
                review.requirement(*args)

    def test_temperature_endpoints_and_monotone_current_insufficient_after_assembly(
        self,
    ):
        # Same strict factory compliance, monotonic in V,T for both states.
        # The missing premise is that the assembled device is dominated by the test.
        def ua(v, t, extra_surface_siemens):
            ir = F(100, 47)
            return (
                v / (ir * (11 - (t - 25) * F(9, 100)))
                + v * 10**6 * extra_surface_siemens
            )

        self.assertLess(ua(10, 125, F()), F(47, 10))
        self.assertLess(ua(10, 25, F()), F(47, 100))
        self.assertGreater(ua(F(33, 10), 75, F(1, 100000)), F(47, 10))
        self.assertLess(ua(F(33, 10), 75, F()), F(47, 10))

    def test_unknown_key_duplicated(self):
        with self.assertRaises(ValueError):
            review.unique([("max_ma", None), ("max_ma", 0)])


@unittest.skipUnless(os.getenv("MLCC_RAW"), "optional factory documents")
class Factory(unittest.TestCase):
    def test_read_both_originals(self):
        review.verify_raw(os.environ["MLCC_RAW"])

    def test_bad_digest(self):
        with patch.dict(review.RAW, {"knowles-md.pdf": ("ignored", "0" * 64)}):
            with self.assertRaisesRegex(ValueError, "changed PDF"):
                review.verify_raw(os.environ["MLCC_RAW"])

    def test_reject_flattened_voltage(self):
        with patch.dict(review.CELLS, {("0805", 4700): ("BB", "B", "475", 25)}):
            with self.assertRaisesRegex(ValueError, "intersection"):
                review.verify_raw(os.environ["MLCC_RAW"])


@unittest.skipUnless(
    os.getenv("MLCC_PACKAGE") and os.getenv("MLCC_SOURCE"), "public package"
)
class Project(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkg = Path(os.environ["MLCC_PACKAGE"])
        cls.sha = os.environ["MLCC_SOURCE"]
        cls.report = review.verify(cls.pkg, cls.sha)
        cls.data = (cls.pkg / "source.json").read_bytes()

    def test_source_and_report(self):
        d = self.report
        self.assertEqual(len(d["unknown"]), 12)
        self.assertFalse(d["adopted"])
        self.assertFalse(d["measured"])
        self.assertIsNone(d["approved_output_ma"])
        for net, n, p, extra in (
            ("VCC", 9, F(6681, 400), 2),
            ("VEXT", 1, F(47, 10), 0),
        ):
            r = d["rails"][net]
            self.assertEqual(len(r["pads"]), n)
            self.assertEqual(F(r["candidate_sum_at_hot_points_ua"]), p)
            self.assertEqual(len(r["other_unbounded"]), extra)
            self.assertIsNone(r["warranted_k"])
            self.assertIsNone(r["operating_ua"])
        self.assertEqual(
            sum(v["reduced_nameplate_voltage"] for v in d["parts"].values()), 3
        )

    def test_wrong_digest(self):
        with self.assertRaisesRegex(ValueError, "source mismatch"):
            review.verify(self.pkg, "f" * 64)

    def test_case_confusion(self):
        d = json.loads(self.data)
        pad = next(iter(self.report["rails"]["VEXT"]["pads"]))
        part = next(x for x in d["board"]["parts"] if x["id"] == pad.split(".")[0])
        part["package"]["kind"] = "0402"
        with self.assertRaises(ValueError):
            review.assess(d)

    def test_promote_to_operating(self):
        d = json.loads(self.data)
        pad = next(iter(self.report["rails"]["VEXT"]["pads"]))
        d["supply_audit"]["demand"]["rails"]["VEXT"]["branches"][pad]["max_ma"] = 0.0047
        with self.assertRaises(ValueError):
            review.assess(d)

    def test_partial_rewire(self):
        d = json.loads(self.data)
        d["bypass"].pop()
        with self.assertRaises(ValueError):
            review.assess(d)

    def test_remove_thermal_limit(self):
        d = json.loads(self.data)
        d["source"]["max_rise_c"] = 60
        with self.assertRaises(ValueError):
            review.assess(d)


if __name__ == "__main__":
    unittest.main()
