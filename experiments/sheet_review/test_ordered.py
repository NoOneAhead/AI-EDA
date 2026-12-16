"""Port orientation, one-boundary signs and optional cold polar replay."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest import TestCase, skipUnless
import json
import math
import os

from . import ordered as o


class Branch(TestCase):
    def setUp(self):
        self.graph = dict(
            source="p",
            high="h",
            low={"L": "l"},
            cuts={
                "L": dict(
                    status="ONE_BOUNDARY", proof=dict(isolated=["h"], downstream=["l"])
                )
            },
            kcl_positive={"L": dict(cut=True, forced_zeros=["h"])},
            bounds={
                "L": dict(
                    status="NONNEGATIVE",
                    negative=[],
                    uncertain=[],
                    exact_zero=["h"],
                    coefficients_uv_per_ma={"h": [0.0, 0.0], "l": [2.0, 3.0]},
                )
            },
        )
        self.b = [
            dict(
                source=["p", "g"],
                current_a=0.5,
                name="group",
                feed=["h", "l"],
                returns=["r"],
            )
        ]
        self.col = {
            ("p", "h"): -1e-14,
            ("p", "l"): 2.5,
            ("g", "r"): 0.0,
            ("x", "y"): 0.0,
        }
        self.w = dict(domain="group", feed="h", ground="r", current_ma=500.0, mv=-5e-15)
        self.record = dict(interval_mv=[-5e-15, 1.25], minimum_witness=[self.w])
        self.ref = [0.0, 0.0]

    def value(self):
        return o.lower(self.graph, "L", self.b, self.record, self.ref, self.col)

    def test_exact_sign(self):
        self.assertEqual(self.value(), 0)
        self.assertLess(self.record["interval_mv"][0], 0)
        self.col["p", "h"] = 1e-14
        self.record["interval_mv"][0] = 0.0
        self.record["minimum_witness"] = []
        self.assertEqual(self.value(), 0)
        self.b[0]["current_a"] = 0.0
        self.record["interval_mv"][1] = 0.0
        self.assertEqual(self.value(), 0)

    def test_non_structural_even_subnormal(self):
        for v in (-1e-300, 0.0, -0.1, 3.1, math.inf, math.nan):
            self.col["p", "l"] = v
            with self.assertRaises(ValueError):
                self.value()

    def test_coupling(self):
        for pair in (("g", "r"), ("x", "y")):
            self.col[pair] = 1e-300
            with self.assertRaises(ValueError):
                self.value()
            self.col[pair] = 0.0

    def test_missing_witness(self):
        self.record["minimum_witness"] = []
        with self.assertRaises(ValueError):
            self.value()

    def test_duplicate_witness(self):
        self.record["minimum_witness"].append(self.w)
        with self.assertRaises(ValueError):
            self.value()

    def test_changed_witness(self):
        for key, val in (
            ("mv", 0),
            ("mv", float("nan")),
            ("ground", "g"),
            ("feed", "l"),
            ("domain", "other"),
            ("current_ma", 1),
        ):
            old = self.w[key]
            self.w[key] = val
            with self.assertRaises(ValueError):
                self.value()
            self.w[key] = old

    def test_synchronized_fake_raw_voltage(self):
        self.w["mv"] = self.record["interval_mv"][0] = -300.0
        with self.assertRaises(ValueError):
            self.value()

    def test_invalid_pressure(self):
        for v in (True, -1e-300, math.inf, math.nan):
            self.b[0]["current_a"] = v
            with self.assertRaises(ValueError):
                self.value()

    def test_uncertain_continuum(self):
        for z in ([False, 0.0], [-1e-300, 0.0], [0.0, 1e-300], [0.0, math.inf]):
            self.ref = z
            with self.assertRaises(ValueError):
                self.value()

    def test_nonstructural_interval(self):
        for bad in ([-1e-300, 3.0], [0.0, 2.5], [2.0, math.inf], [True, 3.0]):
            self.graph["bounds"]["L"]["coefficients_uv_per_ma"]["l"] = bad
            with self.assertRaises(ValueError):
                self.value()

    def test_no_certified_cut(self):
        self.graph["kcl_positive"]["L"]["cut"] = False
        with self.assertRaises(ValueError):
            self.value()


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=o.sign.unique)


@skipUnless(
    os.getenv("ORDERED_PACKAGE") and os.getenv("ORDERED_ACCURACY"),
    "optional real-board replay",
)
class Board(TestCase):
    @classmethod
    def setUpClass(cls):
        from mcu_supply_f0 import audit
        from .resolve import request

        pkg = Path(os.environ["ORDERED_PACKAGE"])
        folder = Path(os.environ["ORDERED_ACCURACY"])
        ports = read(folder / "ports.json")
        ref = read(folder / "reference.json")
        cls.pairs = {k: [a, b] for k, (a, _, b) in ref["finest_uv"].items()}
        cls.src = o.sign.read(pkg / "source.json", ref["source"])
        cls.graphs = ports["rows"]
        cls.reports = []
        cls.captures = []
        raw = (
            read(Path(os.environ["ORDERED_RAW"])) if os.getenv("ORDERED_RAW") else None
        )
        for i, g in enumerate(cls.graphs):
            f = folder / "polar" / str(g["pitch"])
            ans = o.sign.read(f / "answer.json", g["answer"])
            q = request(cls.src, g["pitch"], "polar")
            o.need(
                o.sign.digest(q)
                == g["request_semantics"]
                == o.sign.digest(read(f / "request.json")),
                "different request",
            )
            scratch = {}

            def hook(columns, rows, _, out=scratch):
                cls.captures.append((columns, rows))
                o.capture(cls.src, columns, rows, out)

            result = audit(cls.src, ans, transfer_hook=hook)
            result.update(
                matrix_sha256=g["answer"],
                routes_sha256=o.sign.digest(cls.src["routes"]),
                engine=ports["engine"],
                request_sha256=sha256((f / "request.json").read_bytes()).hexdigest(),
            )
            if raw is not None:
                o.need(
                    all(raw[i][k] == v for k, v in result.items()),
                    "drift from archived raw trial",
                )
            result["signed_gains"] = scratch
            cls.reports.append(result)
            del ans

    def test_intact(self):
        before = o.sign.digest(self.reports)
        revised, proofs = o.replay(self.src, self.reports, self.graphs, self.pairs)
        self.assertEqual(before, o.sign.digest(self.reports))
        self.assertGreaterEqual(len(proofs), 2)
        for y, z in zip(revised, proofs, strict=True):
            self.assertEqual(y["matrix_sha256"], z["matrix"])
            self.assertTrue(
                all(u["exact_minimum_uv"] == 0 for u in z["probe_zero"].values())
            )
            for mode in o.MODES:
                self.assertEqual(
                    y["terminal_voltage"]["bounds"][mode]["minimum_VDDA_mv"], 0
                )

    def test_all_terminal_coverage_and_cut(self):
        for attack in (
            "missing_net",
            "missing_sink",
            "pad_digest",
            "reference",
            "extra_net",
            "low",
            "renamed",
            "same_grid",
        ):
            with self.subTest(attack):
                rows = deepcopy(self.graphs)
                g = rows[0]
                label = next(iter(g["low"]))
                b = g["bounds"][label]
                down = g["cuts"][label]["proof"]["downstream"]
                if attack == "missing_net":
                    g["nets"].pop(next(iter(g["nets"])))
                elif attack == "missing_sink":
                    b["coefficients_uv_per_ma"].pop(down.pop())
                elif attack == "pad_digest":
                    next(iter(g["nets"].values()))["port_sha256"] = "0" * 64
                elif attack == "reference":
                    g["ground_reference"] = g["high"]
                elif attack == "extra_net":
                    g["nets"]["OTHER"] = {}
                elif attack == "low":
                    g["low"][label] = g["high"]
                elif attack == "renamed":
                    old = down[0]
                    down[0] = "?"
                    b["coefficients_uv_per_ma"]["?"] = b["coefficients_uv_per_ma"].pop(
                        old
                    )
                elif attack == "same_grid":
                    rows[0] = deepcopy(rows[1])
                with self.assertRaises(ValueError):
                    o.replay(self.src, self.reports, rows, self.pairs)

    def test_mixed_rails_and_ports(self):
        for field in ("source", "feed", "returns"):
            for mode in o.MODES:
                src = deepcopy(self.src)
                bank = src["supply_audit"][mode][0]
                bank[field][0] = (
                    self.graphs[0]["ground_reference"]
                    if field != "returns"
                    else self.graphs[0]["high"]
                )
                with self.assertRaises((ValueError, AssertionError)):
                    o.replay(src, self.reports, self.graphs, self.pairs)

    def test_independent_transfer_vectors(self):
        p, r = self.captures[0]
        pin = self.graphs[0]["high"]
        other = next(i for i, (a, b) in enumerate(p) if a != self.graphs[0]["source"])
        data = deepcopy(r)
        data[pin][other] = 1e-300
        with self.assertRaisesRegex(ValueError, "coupled"):
            o.capture(self.src, p, data, {})
        with self.assertRaises(ValueError):
            o.capture(self.src, p[:-1], r, {})
        data.pop(pin)
        with self.assertRaises(ValueError):
            o.capture(self.src, p, data, {})

    def test_raw_minimum_integrity(self):
        rows = deepcopy(self.reports)
        rows[0]["terminal_voltage"]["bounds"]["domains"]["minimum_VDDA_mv"] = -500.0
        with self.assertRaisesRegex(ValueError, "raw signed summary"):
            o.replay(self.src, rows, self.graphs, self.pairs)

    def test_forged_column_even_with_digest(self):
        raws = deepcopy(self.reports)
        g = self.graphs[0]
        x = raws[0]["signed_gains"]
        label = next(iter(g["low"]))
        i = x["columns"].index([g["source"], g["low"][label]])
        x["uv_per_ma"][label][i] = -1e-300
        x["sha256"] = o.sign.digest({k: v for k, v in x.items() if k != "sha256"})
        with self.assertRaisesRegex(ValueError, "non-structural"):
            o.replay(self.src, raws, self.graphs, self.pairs)
