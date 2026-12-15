"""Signal-only reference edits, signed provenance and conditional cap limits."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from header_supply_055 import signal_only
from header_demand_study_055 import allowance, project, study
from mcu_demand_054 import reconstruct

HISTORY = Path("output/v0.53.0/project53/cold/initial/package/source.json")


class HeaderSupply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = next(
            root / HISTORY
            for root in Path(__file__).resolve().parents
            if (root / HISTORY).is_file()
        )
        cls.src = json.loads(path.read_bytes())

    def test_project_without_copper_or_silent_binding(self):
        before = deepcopy(self.src)
        d = project(self.src)
        self.assertEqual(before, self.src)
        self.assertNotIn("routes", d)
        self.assertNotIn("key", d)
        self.assertEqual(signal_only(self.src), set())
        self.assertEqual(signal_only(d), {"i2c1", "uart1", "uart2"})
        summary = study(self.src)
        self.assertEqual((len(summary["before"]), len(summary["after"])), (15, 12))
        self.assertIsNone(summary["upper_ma"])
        self.assertEqual(summary["removed"], ["VCC/J3.1", "VCC/J4.1", "VCC/J5.1"])
        self.assertIn("VCC/J2.1", summary["after"])
        self.assertEqual(d["schematic"]["bom"], self.src["schematic"]["bom"])
        self.assertEqual(
            len(d["schematic"]["nc"]), len(self.src["schematic"]["nc"]) + 3
        )

    def test_capacitor_data_cannot_be_upgraded(self):
        projected = project(self.src)
        ledger, _, _ = reconstruct(projected, {})
        detail = allowance(ledger)
        self.assertEqual(detail["VCC"]["count"], 9)
        self.assertEqual(detail["VEXT"]["count"], 1)
        self.assertAlmostEqual(detail["VEXT"]["conditional_ua"], 3.399 / 106)
        self.assertGreater(
            detail["VEXT"]["equal_per_cap_min_ohm_if_other_terms_zero"], 15
        )
        self.assertLess(detail["VEXT"]["equal_per_cap_min_ohm_if_other_terms_zero"], 16)
        for item in ledger["rails"].values():
            self.assertIsNone(item["upper_ma"])

    def test_real_supply_draw_is_not_optional(self):
        src = deepcopy(self.src)
        loads = src["supply_audit"]["cases"][0]["conditions"]["loads"]
        loads.append(dict(source=["U1.5", "U1.2"], sink=["J3.1", "J3.2"], amps=0.001))
        variant = project(src)
        self.assertNotIn("i2c1", signal_only(variant))
        self.assertIn("J3.1", variant["schematic"]["nets"]["VCC"])

    def test_mutations(self):
        def body(d):
            return next(x for x in d["board"]["parts"] if x["id"] == "J3")

        def refs(d):
            return next(
                x for x in d["supply_audit"]["domains"] if x["name"] == "reference"
            )

        for name, mutate in {
            "forgotten_ledger": lambda d: d["supply_audit"]["split"].pop("signal_only"),
            "forgotten_trace": lambda d: d["changes"].pop(),
            "relabelled": lambda d: d["changes"][-1].update(interface="i2c1"),
            "unreported_omission": lambda d: d["supply_audit"]["split"][
                "signal_only"
            ].pop(),
            "NC_still_bound": lambda d: body(d)["bind"].update({"1": "VCC"}),
            "nc_role": lambda d: d["roles"].update({"J3.1": "signal"}),
            "extra_debug_role": lambda d: d["roles"].update({"J2.6": "source"}),
            "stale_active_role": lambda d: d["roles"].update({"J4.3": "output"}),
            "stale_active_site": lambda d: body(d)["package"]["sites"][2].__setitem__(
                2, "output"
            ),
            "stale_physical": lambda d: d.update(
                physical=dict(
                    cases=[
                        dict(
                            conditions=dict(
                                loads=[
                                    dict(source=["J3.1", "J3.2"], sink=["U1.5", "U1.2"])
                                ]
                            )
                        )
                    ]
                )
            ),
            "active_site": lambda d: body(d)["package"]["sites"][0].__setitem__(
                2, "passive"
            ),
            "still_connected": lambda d: d["schematic"]["nets"]["VCC"].append("J3.1"),
            "wrong_net": lambda d: d["schematic"]["nets"]["GND"].append("J3.1"),
            "NC_not_listed": lambda d: d["schematic"]["nc"].remove("J3.1"),
            "debug_removed": lambda d: d["headers"]["debug"]["pins"].__setitem__(0, ""),
            "ground_removed": lambda d: d["headers"]["uart1"]["pins"].__setitem__(
                1, ""
            ),
            "stale_domain": lambda d: refs(d)["feed"].append("J3.1"),
            "stale_workload": lambda d: d["supply_audit"]["cases"][0]["conditions"][
                "loads"
            ][0]["sink"].__setitem__(0, "J3.1"),
            "supply_rebound": lambda d: d["headers"]["supply"]["pins"].__setitem__(
                2, "VCC"
            ),
            "UART_reversed": lambda d: d["headers"]["uart2"]["pins"].__setitem__(
                2, "UART2_RX"
            ),
        }.items():
            with self.subTest(name=name):
                d = project(self.src)
                mutate(d)
                with self.assertRaises(ValueError):
                    signal_only(d)


if __name__ == "__main__":
    unittest.main()
