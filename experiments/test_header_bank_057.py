"""Run from this directory, specifying a source package and public contract."""

from pathlib import Path
import copy
import sys
import unittest
from tempfile import TemporaryDirectory
import header_bank_057 as h


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = h.read(SOURCE)
        cls.c = h.card()
        cls.public = h.read(PUBLIC)["common"]
        cls.pins = h.pin_map(cls.source, cls.c)
        cls.data = h.audit(SOURCE, PUBLIC)

    def test_preserves_each_return(self):
        old = {
            f"{g['id']}.{idx}": net
            for g in self.source["headers"].values()
            for idx, net in enumerate(g["pins"], 1)
            if net
        }
        mapped = [p for p in self.pins["proposed_by_contact_designation"].values() if p]
        self.assertEqual(len(mapped), len(old))
        self.assertEqual({p["old"]: p["net"] for p in mapped}, old)
        self.assertEqual(
            self.pins["ground_terminals"],
            sum(n == self.source["board"]["ground"] for n in old.values()),
        )
        self.assertEqual(self.pins["spare"], 20 - len(old))
        self.assertIn("PARTIAL_CURVE_COVERAGE", self.data["unknown"])
        self.assertIn("NO_COMMON_ORIGINAL_WINDOW", self.data["hard_conflicts"])
        self.assertIsNone(self.data["installed_array_rating_a"])

    def test_cap_and_rating_card_tampering(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            path = Path(folder) / "temp.json"
            c = copy.deepcopy(self.c)
            c["curve_reading"]["ambient_c"][0] = 0
            path.write_text(h.canonical(c), encoding="utf-8")
            with self.assertRaises(ValueError):
                h.card(path)
            with self.assertRaises((ValueError, FileNotFoundError)):
                h.raw_sources(self.c, folder)

    def test_pressure_calculation(self):
        screen = self.data["screen"]
        i, o, r = screen["pressure_only_a"].values()
        self.assertAlmostEqual(i + o, r)
        path = screen["pressure_sensitivity"][0]
        self.assertAlmostEqual(
            path["vext_added_mv"], (i + 2 * o) * self.c["contact_max_mohm"]
        )
        self.assertAlmostEqual(
            path["vin_added_mv"], (o + 2 * i) * self.c["contact_max_mohm"]
        )
        self.assertAlmostEqual(
            path["power_contacts_mw"],
            sum(x * x for x in (i, o, r, r)) * self.c["contact_max_mohm"],
        )
        self.assertIsNone(screen["full_application_rating"])
        self.assertFalse(screen["board_rise_verified"])
        self.assertFalse(screen["entire_environment_inside_audited_curve"])

    def test_overtemperature_and_missing_current(self):
        public = dict(self.public, ambient_c=[10, 100])
        data = h.pressure(self.source, self.pins, self.c, public)
        self.assertIsNone(data["all_contacts_curve_floor_a"])
        self.assertFalse(data["material_range_contains_screen"])
        d = copy.deepcopy(self.source)
        d["supply_audit"]["domains"] = [
            g
            for g in d["supply_audit"]["domains"]
            if g["source"][0].split(".")[0] != d["headers"]["supply"]["id"]
        ]
        with self.assertRaises(ValueError):
            h.pressure(d, self.pins, self.c, self.public)

    def test_mixing_pressure_and_guaranteed_limit(self):
        d = copy.deepcopy(self.source)
        a = d["supply_audit"]
        ref = d["headers"]["supply"]["id"]
        feed = next(g for g in a["domains"] if g["source"][0].split(".")[0] == ref)
        feed["current_a"] *= 0.8
        with self.assertRaises(ValueError):
            h.pressure(d, self.pins, self.c, self.public)
        d = copy.deepcopy(self.source)
        ledger = d["supply_audit"]["demand"]
        rail = ledger["rails"][feed["net"]]
        ledger["input_upper_ma"] = rail["upper_ma"] = rail["pressure_ma"]
        with self.assertRaises(ValueError):
            h.pressure(d, self.pins, self.c, self.public)

    def test_false_harwin_qualification(self):
        d = copy.deepcopy(self.source)
        ref = d["headers"]["supply"]["id"]
        d["header_design"]["ratings"][ref]["limits"][
            "simultaneous_current_verified"
        ] = True
        with self.assertRaises(ValueError):
            h.pin_map(d, self.c)

    def test_false_nc_and_changed_pair(self):
        d = copy.deepcopy(self.source)
        d["schematic"]["nc"].remove(self.pins["old_unused"][0])
        with self.assertRaises(ValueError):
            h.pin_map(d, self.c)
        d = copy.deepcopy(self.source)
        ref = d["headers"]["supply"]["id"]
        d["header_design"]["ratings"][ref]["parameters"]["mate_candidate"] = self.c[
            "female"
        ]
        with self.assertRaises(ValueError):
            h.pin_map(d, self.c)

    def test_nonconforming_report(self):
        h.verify(self.data, SOURCE, PUBLIC)
        for key, value in [
            ("installed_array_rating_a", 2),
            ("unknown", []),
            ("verified_results_transferred", True),
            ("review", "PDF_VERIFIED"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                h.verify(dict(self.data, **{key: value}), SOURCE, PUBLIC)

    def test_too_large(self):
        d = copy.deepcopy(self.source)
        d["board"]["size"] = [10000, 10000]
        g = h.placement(d, self.c)
        self.assertEqual(
            g["broadside"]["center_points_ignoring_header_windows"]
            + g["endwise"]["center_points_ignoring_header_windows"],
            0,
        )


if __name__ == "__main__":
    SOURCE, PUBLIC = map(Path, sys.argv[1:])
    unittest.main(argv=[sys.argv[0]], verbosity=2)
