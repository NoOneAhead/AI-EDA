"""Lightweight controls for offline polygonal contact validation."""

import copy
import json
import os
from pathlib import Path
import unittest

import numpy as np
import polar_ports_059 as v


class Profile(unittest.TestCase):
    def test_swapped_ring(self):
        # Star with positive spokes of different lengths. All rows are
        # distinguishable even without assuming a terminal permutation.
        Z = np.ones((3, 3)) + np.diag([2.0, 4.0, 8.0])
        reference = dict(
            lo=dict(z=(Z - np.eye(3) * 0.001).tolist()),
            hi=dict(z=(Z + np.eye(3) * 0.001).tolist()),
        )
        m = v.profiles(Z, reference)
        self.assertEqual(m["count"], m["separated"])
        perm = [1, 0, 2]
        changed = v.profiles(Z[perm][:, perm], reference)
        self.assertLess(changed["separated"], m["count"])
        self.assertLess(changed["min_profile_gap_squares"], 0)

    def test_symmetry_unresolved(self):
        Z = np.ones((3, 3)) + np.eye(3)
        ref = dict(lo=dict(z=(0.99 * Z).tolist()), hi=dict(z=(1.01 * Z).tolist()))
        self.assertEqual(v.profiles(Z, ref)["separated"], 0)

    def test_sheet_scale_and_orientation(self):
        links = [(0, 3, 1.0), (1, 3, 0.5), (2, 3, 0.25)]
        app, err = v.resistance(links, [2, 1, 0], v.RHO)
        np.testing.assert_allclose(app, [[6.0, 4.0], [4.0, 5.0]], atol=1e-12)
        self.assertLess(err, 1e-12)


@unittest.skipUnless(
    "POLAR_PROJECT" in os.environ and "POLAR_FOLDER" in os.environ,
    "supply a real pack and snapshot",
)
class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pkg = Path(os.environ["POLAR_PROJECT"])
        root = Path(os.environ["POLAR_FOLDER"])
        cls.src = json.loads((pkg / "cold/initial/package/source.json").read_bytes())
        cls.study = json.loads((root / "study.json").read_bytes())
        cls.pitch = cls.study[0]["pitch"]
        cls.item = json.loads((root / str(cls.pitch) / "answer.json").read_bytes())
        cls.ports = v.sign.subject(cls.src)
        cls.net = cls.ports["net"]
        cls.g = cls.item["conductors"][cls.net]
        cls.anchor, cls.sheet, cls.stats = v.conductors(cls.src, cls.net, cls.g)
        [(cls.layer, cls.area)] = [
            (l0, a)
            for l0, n, a in v.planes(cls.src["board"], cls.src["routes"])
            if n == cls.net
        ]
        cls.req = json.loads((pkg / str(cls.pitch) / "request.json").read_bytes())
        cls.folder = root / str(cls.pitch)

    def check(self, meta=None, links=None):
        return v.mesh(
            meta or self.g["plane"],
            self.layer,
            self.area,
            self.anchor,
            links or self.sheet,
            self.pitch,
            self.item["plane_refinement"],
        )

    def test_foreign_touch_missing_or_exchanged(self):
        contacts, _ = self.check()
        a, b = contacts[:2]
        pad = self.g["ports"][self.ports["high"]]
        for kind in ["single_wrong", "exchange", "missing", "extra_port"]:
            links = list(self.sheet)
            if kind == "exchange":
                change = {a: b, b: a}
                links = [(change.get(i, i), change.get(j, j), y) for i, j, y in links]
            elif kind == "missing":
                links = [
                    (b if i == a else i, b if j == a else j, y) for i, j, y in links
                ]
            else:
                k = next(ix for ix, (i, j, y) in enumerate(links) if i == a)
                _, j, y = links[k]
                links[k] = (pad if kind == "extra_port" else b, j, y)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.check(links=links)

    def test_renumbering_invariant(self):
        g = copy.deepcopy(self.g)

        def relabel(i):
            return g["nodes"] - 1 - i

        g["ports"] = {k: relabel(i) for k, i in g["ports"].items()}
        g["conductance_s"] = [
            (relabel(i), relabel(j), y) for i, j, y in g["conductance_s"]
        ]
        pair, links, stats = v.conductors(self.src, self.net, g)
        self.assertEqual(stats, self.stats)
        pts, _ = self.check()
        self.assertEqual(
            [relabel(j) for j in pts],
            v.mesh(
                g["plane"],
                self.layer,
                self.area,
                pair,
                links,
                self.pitch,
                self.item["plane_refinement"],
            )[0],
        )

    def test_wrong_source_and_weights(self):
        for kind in ["orientation", "weight", "negative", "alias"]:
            g = copy.deepcopy(self.g)
            if kind == "orientation":
                a = self.ports["high"]
                b = next(iter(self.ports["low"].values()))
                g["ports"][a], g["ports"][b] = g["ports"][b], g["ports"][a]
            elif kind == "alias":
                g["ports"][self.ports["high"]] = g["ports"][self.ports["source"]]
            elif kind == "negative":
                g["conductance_s"][-1][2] *= -1
            else:
                g["conductance_s"][0][2] *= 1.000001
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                v.conductors(self.src, self.net, g)

    def test_no_self_attestation(self):
        wrong = "0" * 64
        with self.assertRaisesRegex(ValueError, "untrusted"):
            v.sign.read(self.folder / "answer.json", wrong)
        v.snapshot_request(self.folder, self.study[0], self.req)
        anchor = {**self.study[0], "request_sha256": wrong}
        with self.assertRaisesRegex(ValueError, "request digest"):
            v.snapshot_request(self.folder, anchor, self.req)
        req = copy.deepcopy(self.req)
        req["pitch_um"] += 1
        with self.assertRaisesRegex(ValueError, "request semantics"):
            v.snapshot_request(self.folder, self.study[0], req)

    def test_mesh_corruption(self):
        old = self.g["plane"]
        for key in [
            "segments",
            "bonded",
            "triangles",
            "vertices",
            "area_error_um2",
            "negligible_links",
            "coaxial_merges",
            "omitted_squares_inverse",
        ]:
            m = old.copy()
            m[key] = m.get(key, 0) + 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check(m)
        mixed = {
            **old,
            "requested_pitch_um": self.pitch / self.item["plane_refinement"],
            "minimum_pitch_um": self.pitch / self.item["plane_refinement"],
        }
        with self.assertRaises(ValueError):
            self.check(mixed)
        if "minimum_edge_um" in old:
            for bad in [0.0, -1.0, 1e4, float("nan")]:
                with self.subTest(edge=bad), self.assertRaises(ValueError):
                    self.check({**old, "minimum_edge_um": bad})
            for key in ["coaxial_merges", "minimum_edge_um"]:
                m = old.copy()
                del m[key]
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    self.check(m)
        else:
            with self.assertRaises(ValueError):
                self.check({**old, "minimum_edge_um": old["minimum_pitch_um"]})


if __name__ == "__main__":
    unittest.main()
