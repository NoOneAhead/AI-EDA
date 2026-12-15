"""Run with the path to an actual public board source.json."""

from pathlib import Path
from copy import deepcopy
import sys
import unittest
import json

if __package__:
    from . import mcu_probe_057 as dut
else:
    import mcu_probe_057 as dut


class Cover(unittest.TestCase):
    def setUp(self):
        self.library = dut.catalog()
        self.v = [3.201, 3.399]

    def choose(self, a):
        return dut.cover(self.library, a, self.v)

    def test_single(self):
        self.assertEqual(self.choose([5, 45])[0]["strict_lt_ua"], 25)
        self.assertEqual(self.choose([0, 30])[0]["strict_lt_ua"], 50)

    def test_overlap_and_inclusive(self):
        self.assertEqual(self.choose([5, 5])[0]["strict_lt_ua"], 25)
        self.assertEqual(self.choose([60, 60])[0]["strict_lt_ua"], 25)
        self.assertEqual(self.choose([5, 30])[0]["strict_lt_ua"], 25)

    def test_hole(self):
        self.library[0]["ambient_c"][0] = 30.00001
        self.assertEqual(self.choose([0, 45]), [])

    def test_no_coverage(self):
        self.assertEqual(self.choose([-0.01, 45]), [])
        self.assertEqual(self.choose([0, 60.01]), [])
        self.v[1] = 5.01
        self.assertEqual(self.choose([0, 45]), [])

    def test_duplicate_rejected(self):
        self.library.append(self.library[0])
        with self.assertRaises(ValueError):
            self.choose([0, 45])

    def test_invalid_range(self):
        for x in (float("nan"), True, -5):
            with self.assertRaises(ValueError):
                self.choose([0, x])


class Binding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(cls, "raw"):
            raise unittest.SkipTest(
                "Supply an actual public source.json for binding tests"
            )

    def setUp(self):
        self.src = deepcopy(self.raw)
        self.unchanged = dut.digest(self.src)
        self.proof = dut.assess(self.src)
        p = self.proof["port"]
        self.header = p["header"]
        self.f = p["target"]["VTref"]
        self.branch = self.src["supply_audit"]["demand"]["rails"][p["rail"]][
            "branches"
        ][self.f]

    def test_bound(self):
        self.assertEqual(dut.digest(self.src), self.unchanged)
        self.assertEqual(self.proof["conditional_probe_reference_upper_ma"], 0.05)
        self.assertTrue(self.proof["covers_ambient"])
        self.assertFalse(self.proof["one_model_full_range"])
        self.assertIsNone(self.proof["unconditional_reference_upper_ma"])
        self.assertTrue(
            dut.verify(self.src, json.loads(json.dumps(self.proof))) == self.proof
        )
        self.assertEqual(
            len(self.proof["conditional_remaining"]),
            len(self.proof["original_missing"]) - 1,
        )
        for x in self.proof["assignments"]:
            self.assertTrue(
                set(x["open_probe"])
                >= set(
                    x["ratings"]["must_open"]["supply"]
                    + x["ratings"]["must_open"]["nReset"]
                )
            )

    def test_no_target_power(self):
        self.proof["assignments"][0]["wire_to_target"]["11"] = self.f
        with self.assertRaises(ValueError):
            dut.verify(self.src, self.proof)

    def test_false_acceptance(self):
        self.proof["qualified"] = True
        self.proof["configuration_sha256"] = dut.digest(
            {k: v for k, v in self.proof.items() if k != "configuration_sha256"}
        )
        with self.assertRaises(ValueError):
            dut.verify(self.src, self.proof)

    def test_no_blind_override(self):
        self.branch["max_ma"] = 0.0001
        with self.assertRaises(ValueError):
            dut.assess(self.src)

    def test_no_mixed_setup(self):
        self.src["source"]["ambient_c"] = [5, 45]
        with self.assertRaises(ValueError):
            dut.verify(self.src, self.proof)

    def test_no_miswire(self):
        g = next(
            x
            for x in self.src["supply_audit"]["supply_groups"]["signals"]
            if x["signal"] == "SWCLK"
        )
        g["header"] = self.proof["port"]["target"]["SWDIO"]
        with self.assertRaises(ValueError):
            dut.assess(self.src)

    def test_no_mismatch(self):
        self.src["header_design"]["mating"][self.header][0]["net"] = "unbound"
        with self.assertRaises(ValueError):
            dut.assess(self.src)

    def test_wrong_package(self):
        part = next(x for x in self.src["board"]["parts"] if x["id"] == self.header)
        del part["package"]["sites"][-1]
        with self.assertRaises(ValueError):
            dut.assess(self.src)


if __name__ == "__main__":
    Binding.raw = json.loads(Path(sys.argv.pop(1)).read_bytes())
    unittest.main()
