"""Topology tests do not need a solver or a board rebuild."""

import copy
from fractions import Fraction as F
import json
import os
from pathlib import Path
import unittest

import rail_topology_058 as t


class Dominance(unittest.TestCase):
    def setUp(self):
        self.p = dict(
            source="s",
            sinks=["h", "l", "b", "u"],
            high="h",
            low={"B": "l"},
            preload="b",
        )
        self.pins = dict(s=0, h=1, l=2, b=3, u=4)
        self.links = [
            (0, 1, F(1)),
            (0, 4, F(2)),
            (1, 5, F(9)),
            (5, 6, F(1)),
            (6, 2, F(10)),
            (6, 3, F(4)),
        ]

    def run_graph(self, extra=()):
        return t.partition(self.pins, self.links + list(extra), self.p)["B"]

    def test_series_prefix_excludes_spurs(self):
        r = self.run_graph()
        self.assertEqual(r["status"], "ONE_BOUNDARY")
        b = r["proof"]
        self.assertEqual(b["trunk_min_uv_per_ma"], 10000)
        self.assertEqual(b["downstream"], ["b", "l"])
        self.assertEqual(b["isolated"], ["h", "u"])
        self.assertEqual(len(b["series"]), 2)
        # A parallel 9-ohm branch halves the first leg, never doubles it.
        self.assertEqual(
            self.run_graph([(5, 1, F(9))])["proof"]["trunk_min_uv_per_ma"], 5500
        )
        # Branching immediately permits dominance, not a common resistor.
        self.assertEqual(
            self.run_graph([(1, 2, F(1))])["proof"]["trunk_min_uv_per_ma"], 0
        )
        # Any bridge to the source invalidates isolation, even if highly resistive.
        self.assertEqual(self.run_graph([(2, 4, F(10**20))])["status"], "BYPASS")

    def test_planes_are_not_resistors(self):
        self.links[3] = (5, 6, None)
        self.assertEqual(self.run_graph()["proof"]["trunk_min_uv_per_ma"], 9000)
        self.assertEqual(self.run_graph([(6, 0, None)])["status"], "BYPASS")

    def test_no_unused_load_credit(self):
        self.p["preload"] = "u"
        self.assertFalse(self.run_graph()["proof"]["preload_inside"])

    def test_conductance_guards(self):
        for invalid in [(2, 4, F(-1)), (1, 1, F(1)), (2, 4, F()), (7, 8, F(10))]:
            with self.subTest(edge=invalid), self.assertRaises(ValueError):
                self.run_graph([invalid])
        self.pins["s"] = 1
        with self.assertRaisesRegex(ValueError, "port binding"):
            self.run_graph()

    def test_ground_polarity_is_explicit(self):
        positive = {"B": {"coefficients_uv_per_ma": {"b": [2, 2], "h": [0, 0]}}}
        ground = {"B": {"a": (F(-3), F(-3)), "u": (F(), F()), "e": (F(), F())}}
        pins = dict(analog="a", preload="u", external_preload="e")

        def calc():
            return t.local(positive, ground, pins, self.p, (F(1), F(1)))["B"]

        raw = calc()
        self.assertEqual(raw["ground_difference_uv_per_ma"]["analog"], [3, 3])
        self.assertEqual(raw["counterexample"]["local_uv"], [-1, -1])
        self.assertEqual(raw["counterexample"]["positive_uv"], [2, 2])
        positive["B"]["coefficients_uv_per_ma"]["h"] = [4, 4]
        self.assertIsNone(calc()["counterexample"])
        positive["B"]["coefficients_uv_per_ma"]["h"] = [0, 0]
        ground["B"]["a"] = (F(-3), F(1))
        self.assertIsNone(calc()["counterexample"])
        ground["B"]["a"] = (F(3), F(3))
        self.assertIsNone(calc()["counterexample"])

    def test_an_spd_two_port_alone_does_not_prove_monotonicity(self):
        # Z relative to h has positive determinant and diagonal. Yet sinking
        # at the second pin raises the first. Local positive edges are needed.
        Z = ((2, -1), (-1, 2))
        self.assertGreater(Z[0][0] * Z[1][1] - Z[0][1] ** 2, 0)
        voltage = [sum(x * y for x, y in zip(row, [0, -1], strict=True)) for row in Z]
        self.assertGreater(voltage[0], 0)


@unittest.skipUnless("RAIL_SIGN_PROJECT" in os.environ, "optional real package")
class Return(unittest.TestCase):
    def test_ground_assignments(self):
        src = json.loads(
            (
                Path(os.environ["RAIL_SIGN_PROJECT"])
                / "cold/initial/package/source.json"
            ).read_bytes()
        )
        p = t.base.subject(src)
        terms, pins = t.returns(src, p)
        self.assertNotEqual(terms["source"], pins["quiescent"])
        for kind in ("swap", "connector", "preload"):
            x = copy.deepcopy(src)
            a = x["supply_audit"]
            if kind == "swap":
                pairs = a["supply_groups"]["pairs"]
                k = next(iter(p["low"]))
                pairs[k][1], pairs["VDDA"][1] = pairs["VDDA"][1], pairs[k][1]
            elif kind == "connector":
                for r in a["domains"]:
                    if r["net"] == "VIN":
                        r["source"][1] = pins["quiescent"]
            else:
                pre = a["split"]["preload"]
                next(r for r in a["domains"] if r["feed"] == [pre + ".1"])[
                    "returns"
                ] = [pins["preload"]]
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                t.returns(x, p)


if __name__ == "__main__":
    unittest.main()
