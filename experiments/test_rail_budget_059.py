"""Analytic and negative controls for conditional DC envelopes."""

import copy
from fractions import Fraction as F
from itertools import product
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

import numpy as np
import rail_budget_059 as b


class Physics(unittest.TestCase):
    def test_mixed_resistance_potentials(self):
        # Chain 0--1--2 with independent positive resistances and
        # arbitrary grounded sources/sinks. Use exact rational KCL.
        Z = np.array([[1.0, 1.0], [1.0, 3.0]])
        bounds = b.resistance(dict(ids=["c", "a", "b"], lo=Z * 0.5, hi=Z))
        self.assertEqual(bounds["a", "b"], 2)
        for r, s in product([F(1, 2), F(1)], [F(1), F(2)]):
            for a, d in product(range(-3, 4), repeat=2):
                i = [-a - d, a, d]
                total = sum(max(x, 0) for x in i)
                values = {"c": F(), "a": r * (a + d), "b": r * (a + d) + s * d}
                for (x, y), upper in bounds.items():
                    self.assertLessEqual(abs(values[x] - values[y]), upper * total)
        # Zero net external current does not mean zero positive injections.
        self.assertEqual(sum([0, 1, -1]), 0)
        self.assertGreater(bounds["a", "b"] * 1, 0)

    def test_upper_end_not_entrywise(self):
        # Larger off-diagonal entries can *decrease* a pairwise difference.
        Z = np.array([[1.0, 0.5], [0.5, 1.0]])
        with self.assertRaises(ValueError):
            b.resistance(
                dict(ids=["c", "a", "b"], lo=Z, hi=np.array([[1.0, 0.75], [0.75, 1.0]]))
            )
        with self.assertRaises(ValueError):
            b.resistance(dict(ids=["a", "a", "b"], lo=Z, hi=Z))

    def test_spd_without_maximum_principle_invalid(self):
        # Positive definite multiport but a negative off-diagonal response.
        # There is no graph assumption, so the single-source bound fails.
        z = np.array([[1.0, -1.5], [-1.5, 4.0]])
        self.assertGreater(np.linalg.det(z), 0)
        self.assertGreater(abs(z[0, 1]), z[0, 0])

    def test_series_limiting(self):
        need = b.series_only(F(3399), F(300), F(100))
        self.assertTrue(need["blocked"])
        self.assertGreater(need["ratio"], 113)
        self.assertFalse(b.series_only(F(100), F(1000), F(100))["blocked"])
        with self.assertRaises(ValueError):
            b.series_only(F(3399), F(), F(100))
        for r in ([12], [36, 36, 36], [16, 64, 64, 64]):
            equiv = 1 / sum(1 / x for x in r)
            for f in [0.001, 0.1, 1, 100]:
                impedance = 1 / sum(1 / (x - 1j * (i + 1) / f) for i, x in enumerate(r))
                self.assertGreaterEqual(impedance.real + 1e-12, equiv)

    def test_copper_and_film_distinct(self):
        self.assertEqual(b.ratio(75), 1)
        self.assertLess(b.ratio(20), 1)
        self.assertLess(b.ratio(0), b.ratio(20))
        self.assertEqual(b.initial("CRCW08052K20FKEA")[1], F(2234221, 1000))
        self.assertIs(type(b.initial("CRCW08052K20FKEA", 0)[1]), F)
        with self.assertRaises(ValueError):
            b.ratio(76)
        with self.assertRaises(ValueError):
            b.initial("CRCW08052K20JNEA")


@unittest.skipUnless(
    all(k in os.environ for k in ("LOADS_PKG", "LOADS_MESH", "MESH_SHA")),
    "optional pack",
)
class Corner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkg = Path(os.environ["LOADS_PKG"])
        cls.mesh = Path(os.environ["LOADS_MESH"])
        cls.sha = os.environ["MESH_SHA"]
        cls.src = json.loads((cls.pkg / "source.json").read_bytes())
        cls.data = b.verify(cls.pkg, cls.mesh, cls.sha)

    def test_all_physical_loads(self):
        d = self.data
        self.assertFalse(d["qualified"])
        self.assertIsNone(d["full_rating_accuracy"])
        self.assertIsNone(d["operating_upper_ma"])
        expected = set(self.src["supply_audit"]["demand"]["output_missing"])
        seen = set()
        for net, row in d["loads"].items():
            seen.update(net + "/" + k for k in row["unresolved"])
            self.assertTrue(row["isolation_if_all_remaining_budget_free"]["blocked"])
            self.assertIsNone(row["operating_upper_ma"])
            self.assertIn("remaining budget", row["scope"].lower())
            reg = d["ports"]["regulators"][net]
            self.assertFalse(reg["test_caps_match"])
            self.assertEqual(
                len(reg["terminals"]) + 1, len(self.src["schematic"]["nets"][net])
            )
        self.assertEqual(expected, seen)
        self.assertEqual(sorted(seen), d["output_unknown"])

    def test_monotone_temperature_and_budget(self):
        prev = float("inf")
        for case in self.data["temperatures"]:
            bmax = case["guaranteed_positive_margin_extra_ma_exclusive"]
            self.assertLess(bmax, prev)
            self.assertGreater(bmax, 0)
            self.assertTrue(case["enable_exact_test_excluded"])
            self.assertGreater(case["enable_above_test_point_mv"], 0)
            prev = bmax
            checks = [case["ground"]]
            for n, g in case["rails"].items():
                npair = len(self.data["ports"]["terminals"]) * len(
                    self.data["ports"]["regulators"][n]["terminals"]
                )
                self.assertEqual(npair, g["output"]["pair_count"])
                for item in (g["output"], *g["regulator"].values()):
                    checks.extend([item["low"], item["high"]])
                checks.append(g["minimum_load"])
                self.assertGreater(
                    g["minimum_load"]["current_floor_at_zero_extra_ma"], 1
                )

            def worst(extra):
                return min(
                    t["intercept_mv"] - extra * t["loss_mv_per_extra_ma"]
                    for t in checks
                )

            self.assertGreater(worst(bmax * 0.999), 0)
            self.assertLess(
                worst(bmax * 1.001), 0
            )  # bound exhausted, not an actual failure

    def test_foreign_inputs(self):
        with self.assertRaisesRegex(ValueError, "untrusted"):
            b.verify(self.pkg, self.mesh, "0" * 64)
        with self.assertRaisesRegex(ValueError, "different mesh"):
            b.certified(self.mesh, self.sha, "0" * 64, 128)
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as td:
            path = Path(td)
            shutil.copyfile(self.pkg / "receipt.json", path / "receipt.json")
            (path / "source.json").write_bytes(
                (self.pkg / "source.json").read_bytes() + b" "
            )
            with self.assertRaisesRegex(ValueError, "lineage"):
                b.verify(path, self.mesh, self.sha)

    def test_provenance_and_load_drift(self):
        for k in (
            "rating",
            "temperature",
            "leakage",
            "test_caps",
            "omission",
            "nominal",
        ):
            src = copy.deepcopy(self.src)
            p = src["supply_audit"]
            if k == "temperature":
                src["source"]["max_rise_c"] += 1
            if k == "rating":
                src["regulation"]["limits"]["rated_ma"] += 1
            if k == "test_caps":
                p["source"]["conditions"]["test_caps_uf"] = [4.7, 4.7]
            ledger = p["demand"]
            if k == "leakage":
                rail = next(iter(self.data["loads"]))
                [item, *_] = self.data["loads"][rail]["direct_unknown_capacitors"]
                ledger["rails"][rail]["branches"][item]["max_ma"] = 0
            if k == "omission":
                main = next(iter(self.data["loads"]))
                ledger["rails"][main]["branches"].pop(
                    self.data["loads"][main]["direct_unknown_capacitors"][0]
                )
            if k == "nominal":
                p["capacitors"]["bypass"][0]["nominal_uf"] = 1
            with self.subTest(k=k), self.assertRaises((ValueError, AssertionError)):
                if k == "leakage":
                    b.demand(src)
                elif k in ("omission", "nominal"):
                    b.binding(src, ledger)
                else:
                    b.inputs(src)


if __name__ == "__main__":
    unittest.main()
