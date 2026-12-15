"""Harwin application bounds. No routed reference or physical test implied."""

from copy import deepcopy
from pathlib import Path
import json
import unittest

from m20_contact_055 import DRAWING, check_header, limits, power_contact, per_case


def example():
    # Deliberately avoid reserved production identifiers in this control.
    part = dict(
        id="P9",
        mpn="M20-8760242",
        bind={"1": "VIN", "2": "GND", "3": "VEXT", "4": "GND"},
        package={
            "kind": "M20SMT2x2",
            "source": {"ref": DRAWING},
            "lands": {str(i): {} for i in range(1, 5)},
            "sites": [
                [str(i), "P" + str(i), "passive", [0, 0], str(i)] for i in range(1, 5)
            ],
        },
    )
    assignment = {"P9." + k: v for k, v in part["bind"].items()}
    row = dict(
        id="power",
        conditions=dict(
            loads=[
                dict(source=["P9.1", "P9.2"], sink=["A.1", "A.2"], amps=0.02),
                dict(source=["P9.1", "P9.2"], sink=["B.1", "B.2"], amps=0.09),
                dict(source=["B.5", "B.2"], sink=["P9.3", "P9.4"], amps=0.08),
            ]
        ),
    )
    return dict(physical=dict(cases=[row])), part, assignment


class M20Checks(unittest.TestCase):
    def test_history_projection(self):
        file = Path("output/v0.53.0/project53/cold/initial/package/source.json")
        path = next(
            root / file
            for root in Path(__file__).resolve().parents
            if (root / file).is_file()
        )
        source = json.loads(path.read_bytes())
        hand = power_contact(
            source["physical"]["cases"], source["headers"]["supply"]["id"]
        )
        self.assertEqual(hand["sample_count"], 7)
        self.assertEqual(hand["sample"], "io_hse_32_stress")
        self.assertAlmostEqual(hand["conditioned"]["external_pair_mv"], 4.8)
        self.assertGreater(hand["conditioned"]["relaxed_external_pair_mv"], 4.8)

    def test_bounds_and_unverified_array_current(self):
        d, p, v = example()
        result = check_header(d, p, v, 5.25)
        self.assertEqual(result["mate_candidate"], "M20-7870242")
        self.assertIsNone(result["verified_array_current_a"])
        self.assertIsNone(result["verified_temperature_rise_k"])
        self.assertFalse(result["simultaneous_current_verified"])
        self.assertTrue(result["insulation_conflict"])
        self.assertTrue(result["requires"])
        self.assertEqual(limits("M20-8760342")["mate_candidate"], "M20-7870342")
        control = result["contact_screen"]["conditioned"]
        self.assertAlmostEqual(control["input_pair_mv"], 6.6)
        self.assertAlmostEqual(control["pair_heat_sum_mw"], 1.11)
        self.assertAlmostEqual(control["relaxed_external_pair_mv"], 8.1)

    def test_stripped_design_conditions(self):
        d, p, v = example()
        case = d["physical"]["cases"][0]
        before = check_header(d, p, v, 5.25)["contact_screen"]
        case.pop("id")
        after = check_header(d, p, v, 5.25)["contact_screen"]
        self.assertEqual(after["sample"], "physical.cases[0]")
        self.assertEqual(after["conditioned"], before["conditioned"])
        d["physical"]["cases"].append(dict(case, id="mixed"))
        with self.assertRaisesRegex(ValueError, "MIXED_IDS"):
            check_header(d, p, v, 5.25)

    def test_nc_requires_unused_pad(self):
        d, p, v = example()
        p["bind"] = {"2": "GND", "3": "TX", "4": "RX"}
        v = {"P9.1": None, "P9.2": "GND", "P9.3": "TX", "P9.4": "RX"}
        with self.assertRaisesRegex(ValueError, "PIN"):
            check_header(d, p, v, 3.399)
        p["package"]["sites"][0][2] = "unused"
        self.assertNotIn("contact_screen", check_header(d, p, v, 3.399))

    def test_structure_rejections(self):
        for what, edit in {
            "wrong_mate": lambda x: x.update(mpn="M20-7870242"),
            "wrong_rows": lambda x: x.update(mpn="M20-8760342"),
            "through_hole": lambda x: x["package"]["lands"]["1"].update(
                pth_um=[1, 1, 1]
            ),
            "source": lambda x: x["package"]["source"].update(ref="other"),
            "bind": lambda x: x["bind"].update({"3": "VCC"}),
            "pin": lambda x: x["package"]["sites"][0].__setitem__(1, "P2"),
            "role": lambda x: x["package"]["sites"][0].__setitem__(2, "unused"),
        }.items():
            with self.subTest(what=what):
                d, p, v = example()
                edit(p)
                with self.assertRaises(ValueError):
                    check_header(d, p, v, 5.25)

    def test_current_and_port_rejections(self):
        d, p, v = example()
        for what, edit in {
            "over": lambda a: a[1].update(amps=3.0),
            "negative": lambda a: a[0].update(amps=-0.01),
            "nan": lambda a: a[1].update(amps=float("nan")),
            "reversed": lambda a: a[0]["source"].reverse(),
            "output": lambda a: a[2].update(amps=0.079),
            "duplicate": lambda a: a.append(deepcopy(a[2])),
        }.items():
            with self.subTest(what=what):
                src = deepcopy(d)
                edit(src["physical"]["cases"][0]["conditions"]["loads"])
                with self.assertRaises(ValueError):
                    check_header(src, p, v, 5.25)
        with self.assertRaises(ValueError):
            per_case(3.1, 0.08, 20)


if __name__ == "__main__":
    unittest.main()
