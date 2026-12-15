import unittest
from itertools import product
from regulator_budget_054 import ADI, TI, MODELS, budget, retention, land, corner


class Limits(unittest.TestCase):
    def test_signed_drop_and_asymmetric_table(self):
        for dv in [(-1.0, 5.0), (-2.0, 0.0), (0, 2.0), (-0.2, 18.2)]:
            for mpn in [TI, ADI]:
                offset = MODELS[mpn][0]
                seen = [3300 + x - y for x, y in product(offset, dv)]
                actual = budget(dv, offset)
                self.assertEqual(actual["terminal_mv"], [min(seen), max(seen)])
                self.assertEqual(
                    actual["extra_absolute_error_mv"],
                    min(min(seen) - 3201, 3399 - max(seen)),
                )

    def test_irrecoverable_corner_is_negative(self):
        self.assertLess(budget((0, 17), MODELS[ADI][0])["remaining_mv"][0], 0)
        self.assertLess(budget((-50, 1), MODELS[TI][0])["remaining_mv"][1], 0)

    def test_no_bad_ranges(self):
        for v in [(float("nan"), 2), (5, 0), (-1, float("inf"))]:
            with self.assertRaises(ValueError):
                budget(v, (-49.5, 49.5))
        with self.assertRaises(ValueError):
            retention(0, 0.47)

    def test_no_bias_claim(self):
        self.assertAlmostEqual(retention(4.7, 0.47) * 4.7 * 0.9 * 0.85, 0.47)
        self.assertGreater(retention(1, 0.7), 0.9)

    def test_land_edges(self):
        a = {"rect": True, "size": [900, 1200]}
        p = {
            "package": {
                "lands": {"1": a, "2": a},
                "sites": [
                    ["1", "A", "passive", [-1000, 0], "1"],
                    ["2", "B", "passive", [1000, 0], "2"],
                ],
            }
        }
        self.assertTrue(land(p)["reflow_recommended"])
        a["size"][0] += 1
        self.assertFalse(land(p)["reflow_recommended"])

    def test_interval_and_source_drift(self):
        p = dict(
            regulation=dict(rail_v=3.3, output_tolerance=0.03),
            input_connector_v=[4.75, 5.25],
            domains=[
                dict(
                    name="bias",
                    net="O",
                    feed=["L.1"],
                    source=["P.5", "P.2"],
                    current_a=0.08,
                ),
                dict(
                    name="power",
                    net="VIN",
                    feed=["P.1"],
                    returns=["P.2"],
                    current_a=0.08200025,
                ),
            ],
        )
        r = {
            "domains": {
                "domains": [
                    dict(name=n, interval_mv=[-1, 2], variable_ma_case_mv=2)
                    for n in ("power", "bias")
                ]
            }
        }
        ledger = {"O": {"reg": "P"}}
        self.assertEqual(corner(p, ledger, r, "domains")["O"]["status"], "UNKNOWN")
        p["domains"][0]["source"][1] = "P.4"
        with self.assertRaises(ValueError):
            corner(p, ledger, r, "domains")
        p["domains"][0]["source"][1] = "P.2"
        r["domains"]["domains"][1]["interval_mv"][0] = -3
        with self.assertRaises(ValueError):
            corner(p, ledger, r, "domains")


if __name__ == "__main__":
    unittest.main()
