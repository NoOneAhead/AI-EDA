"""Polarity, archive and port lineage controls. Optionally exercise a supplied cold package."""

import copy
import json
import os
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

import rail_sign_058 as v


def fixture():
    p = dict(
        source="s",
        high="a",
        low={"B": "b"},
        sinks=["a", "b", "r", "t"],
        preload="r",
        swd="t",
    )
    g = dict(
        nodes=5,
        edges=4,
        ports=dict(s=0, a=1, b=2, r=3, t=4),
        conductance_s=[[0, 1, 2.0], [1, 2, 8.0], [2, 3, 7.0], [2, 4, 1.0]],
    )
    return p, g


class Sign(unittest.TestCase):
    def setUp(self):
        self.p, self.g = fixture()
        self.current = (F(1), F(3, 2))

    def assess(self, rows):
        return v.evaluate(self.p, self.current, rows)["B"]

    def test_orientation_load_and_reverse(self):
        rows, info = v.finite_graph(self.p, self.g)
        data = self.assess(rows)
        self.assertEqual(data["status"], "NONNEGATIVE")
        self.assertEqual(data["exact_zero"], ["a"])
        self.assertTrue(info["B"]["cut"])
        self.assertEqual(data["preload_margin_uv"], 125)
        self.assertEqual(data["reverse_swd_only_ceiling_ma"], 1)
        for pin in ("b", "r", "t"):
            x, y = rows["B"][pin]
            self.assertLessEqual(x, 125)
            self.assertGreaterEqual(y, 125)
        witness = data["counterexample_without_direction"]
        net_high = witness["high_ma"] + witness["swd_ma"]
        self.assertEqual(net_high, 0)
        self.assertLess(witness["upper_uv"], 0)
        self.assertLessEqual(
            F(125) * (self.current[1] + witness["swd_ma"]), witness["upper_uv"]
        )
        # Equal and opposite edge storage has no effect on source orientation.
        for edge in self.g["conductance_s"]:
            edge[0], edge[1] = edge[1], edge[0]
        self.assertEqual(self.assess(v.finite_graph(self.p, self.g)[0]), data)

    def test_bypass_destroys_dominance(self):
        self.g["conductance_s"].append([0, 2, 4.0])
        self.g["edges"] += 1
        rows, info = v.finite_graph(self.p, self.g)
        self.assertFalse(info["B"]["cut"])
        data = self.assess(rows)
        self.assertEqual(data["negative"], ["a"])
        self.assertEqual(data["status"], "COUNTEREXAMPLE")
        self.assertIsNone(data["preload_margin_uv"])
        self.assertIsNone(data["reverse_swd_only_ceiling_ma"])

    def test_observation_swapped(self):
        self.p.update(high="b", low={"B": "a"})
        rows, _ = v.finite_graph(self.p, self.g)
        self.assertIn("r", self.assess(rows)["negative"])
        self.assertIsNone(self.assess(rows)["reverse_sum_ceiling_ma"])

    def test_unknown_is_not_clamped(self):
        rows, _ = v.finite_graph(self.p, self.g)
        rows["B"]["a"] = (-F(1, 1 << 96), F(1, 1 << 96))
        data = self.assess(rows)
        self.assertEqual(data["status"], "UNKNOWN")
        self.assertIsNone(data["preload_margin_uv"])
        self.assertEqual(data["uncertain"], ["a"])
        rows["B"]["a"] = (F(1, 10), F())
        with self.assertRaises(ValueError):
            self.assess(rows)
        del rows["B"]["a"]
        with self.assertRaises(ValueError):
            self.assess(rows)

    def test_invalid_graph(self):
        for kind in [
            "negative",
            "nan",
            "alias",
            "island",
            "bool",
            "empty",
            "miscount",
            "unmapped",
            "shorted",
        ]:
            g = copy.deepcopy(self.g)
            if kind == "negative":
                g["conductance_s"][0][2] = -1
            elif kind == "nan":
                g["conductance_s"][0][2] = float("nan")
            elif kind == "alias":
                g["ports"]["t"] = 1
            elif kind == "island":
                g["nodes"] += 1
            elif kind == "bool":
                g["conductance_s"][1][0] = True
            elif kind == "empty":
                g["conductance_s"] = []
                g["edges"] = 0
            elif kind == "miscount":
                g["edges"] += 1
            elif kind == "unmapped":
                del g["ports"]["t"]
            else:
                g["conductance_s"][0][0] = 1
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                v.finite_graph(self.p, g)

    def test_archive_does_not_attest_itself(self):
        def sign(path):
            return sha256(path.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            q = Path(folder) / "mesh.json"
            q.write_text(
                '{"n":96,"source":"s","planes":{"VCC":{"lo":{"z":[[1]]},"hi":{"z":[[2]]}}}}'
            )
            old = sign(q)
            # Even if the digest were known, no certificate accompanies these matrices.
            with self.assertRaisesRegex(ValueError, "uncertified"):
                v.certified(q, old, "s", 96)
            q.write_text(q.read_text().replace("[[2]]", "[[3]]"))
            with self.assertRaisesRegex(ValueError, "untrusted"):
                v.certified(q, old, "s", 96)
            with self.assertRaisesRegex(ValueError, "untrusted"):
                v.verify(Path(folder), Path(folder), q, old)
            with self.assertRaisesRegex(ValueError, "different mesh"):
                v.certified(q, sign(q), "wrong", 96)
            with self.assertRaisesRegex(ValueError, "different mesh"):
                v.certified(q, sign(q), "s", 128)
            for value in ['{"t":0,"t":9}', '{"t":NaN}']:
                q.write_text(value)
                with self.assertRaises(ValueError):
                    v.read(q, sign(q))


@unittest.skipUnless("RAIL_SIGN_PROJECT" in os.environ, "optional real package")
class Cold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = Path(os.environ["RAIL_SIGN_PROJECT"])
        cls.src = json.loads(
            (cls.project / "cold/initial/package/source.json").read_bytes()
        )
        cls.ports = v.subject(cls.src)

    def test_preload_drift(self):
        x = copy.deepcopy(self.src)
        (lo, hi), _ = v.preload(x, self.ports)
        self.assertLess(0, lo)
        self.assertLess(lo, hi)
        x["supply_audit"]["preload"]["min_ma"] += 0.01
        with self.assertRaisesRegex(ValueError, "preload condition drift"):
            v.preload(x, self.ports)

    def test_identity_mutations(self):
        for kind in [
            "suffix",
            "package",
            "source",
            "orientation",
            "polarity",
            "preload",
        ]:
            x = copy.deepcopy(self.src)
            p = x["supply_audit"]
            key = next(iter(self.ports["capacitors"][self.ports["net"]])).split(".")[0]
            row = next(r for r in x["board"]["parts"] if r["id"] == key)
            if kind == "suffix":
                row["mpn"] = row["mpn"][:-1] + "E"
            elif kind == "package":
                row["package"]["kind"] = "C0201"
            elif kind == "source":
                row["package"]["source"]["ref"] += "-UNPROVEN"
            elif kind == "orientation":
                x["terminal_map"][x["mux"]["controller"] + ".VDDA"] = next(
                    iter(self.ports["low"].values())
                )
            elif kind == "polarity":
                pairs = p["supply_groups"]["pairs"]
                low = next(iter(self.ports["low"]))
                pairs["VDDA"], pairs[low] = pairs[low], pairs["VDDA"]
            else:
                next(r for r in x["board"]["parts"] if r["id"] == p["preload"]["id"])[
                    "mpn"
                ] = "CRCW08052K20JNEA"
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                v.subject(x)


if __name__ == "__main__":
    unittest.main()
