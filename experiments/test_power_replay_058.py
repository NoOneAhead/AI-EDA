"""Small negative controls for the DC evidence chain. No solver execution."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from copy import deepcopy

import power_replay_058 as replay
from bank_side_058 import graph_cut
from bank_pressure.verify_cut import verify


def simple():
    edges = [[0, 2, 4.0], [1, 2, 8.0], [2, 3, 1.0]]
    return dict(
        nodes=4,
        edges=len(edges),
        ports={"x": 0, "y": 1, "h": 2, "l": 3},
        conductance_s=edges,
    )


class Cuts(unittest.TestCase):
    def test_single_pad(self):
        result = graph_cut(simple(), ["x", "y"], "h", ["l"])
        self.assertTrue(result["proved"])
        self.assertEqual(len(result["contacts"]), 2)

    def test_bypass(self):
        graph = simple()
        graph["conductance_s"].append([1, 3, 0.0000001])
        graph["edges"] += 1
        result = graph_cut(graph, ["x", "y"], "h", ["l"])
        self.assertFalse(result["proved"])
        self.assertTrue(result["contacts"][0]["proved"])
        self.assertEqual(result["contacts"][1]["reachable_after_cut"], ["l"])
        forged = graph_cut(simple(), ["x", "y"], "h", ["l"])
        with self.assertRaises(ValueError):
            verify(graph, forged, ["x", "y"], "h", ["l"])

    def test_broken_before_removal(self):
        g = simple()
        g["conductance_s"].pop()
        with self.assertRaisesRegex(ValueError, "already disconnected"):
            graph_cut(g, ["x", "y"], "h", ["l"])

    def test_bad_branch(self):
        g = simple()
        for bad in (0, -1, float("nan"), float("inf")):
            g["conductance_s"][0][-1] = bad
            with self.assertRaisesRegex(ValueError, "physical edge"):
                graph_cut(g, ["x", "y"], "h", ["l"])

    def test_alias(self):
        g = simple()
        g["ports"]["x"] = 1
        with self.assertRaisesRegex(ValueError, "aliased ports"):
            graph_cut(g, ["x", "y"], "h", ["l"])


class Matrix(unittest.TestCase):
    def setUp(self):
        self.q = dict(
            board={"ground": "g"},
            routes=[dict(width=200)],
            pitch_um=500,
            plane_refinement=4,
            copper_c=75,
            domains=[dict(name="m", current_a=0, net="p")],
        )
        self.request = replay.stamped(self.q, "engine", "trial")
        self.response = dict(
            board="b",
            ok=True,
            qualified=False,
            measured=False,
            pitch_um=500,
            copper_c=75,
            plane_refinement=4,
            domains=[dict(name=self.request["domains"][0]["name"], max_abs_mv=0)],
            conductors={"p": simple(), "g": simple()},
        )

    def check(self):
        return replay.check_response(self.request, self.response, "b")

    def test_tag_binds_exe_trial_mesh_copper(self):
        original = self.request["domains"]
        for new, engine, t in [
            (self.q, "next", "trial"),
            (self.q, "engine", "changed"),
            (dict(self.q, pitch_um=400), "engine", "trial"),
            (dict(self.q, routes=[dict(width=201)]), "engine", "trial"),
        ]:
            self.assertNotEqual(replay.stamped(new, engine, t)["domains"], original)

    def test_fault_scope(self):
        for k, v in [
            ("pitch_um", 400),
            ("board", "c"),
            ("copper_c", 20),
            ("plane_refinement", 5),
            ("qualified", True),
            ("measured", True),
        ]:
            with self.assertRaisesRegex(ValueError, "scope"):
                replay.check_response(self.request, dict(self.response, **{k: v}), "b")

    def test_response_name(self):
        self.response["domains"][0]["name"] = "other"
        with self.assertRaisesRegex(ValueError, "scope"):
            self.check()

    def test_nonzero(self):
        self.response["domains"][0]["max_abs_mv"] = 1
        with self.assertRaisesRegex(ValueError, "observation"):
            self.check()

    def test_missing_ground(self):
        del self.response["conductors"]["g"]
        with self.assertRaisesRegex(ValueError, "scope"):
            self.check()

    def test_forged_archive_hashes(self):
        actual = self.check()
        with TemporaryDirectory(dir=Path(__file__).parent) as temp:
            folder = Path(temp)
            req = folder / "request.json"
            ans = folder / "answer.json"
            req.write_bytes(replay.canon(self.request))
            ans.write_bytes(replay.canon(self.response))

            def replay_old():
                ref = dict(request=replay.sha(req), answer=replay.sha(ans))
                return replay.verify_old(folder, ref, self.request, "b", actual)

            self.assertEqual(replay_old(), replay.sha(ans))
            for key in ("ports", "conductance_s"):
                r = deepcopy(self.response)
                c = r["conductors"]["p"]
                if key == "ports":
                    c["ports"].update(x=1, y=0)
                else:
                    c["conductance_s"][0][-1] *= 1.001
                ans.write_bytes(replay.canon(r))
                with self.assertRaisesRegex(ValueError, "matrix differs"):
                    replay_old()
            req.write_bytes(replay.canon(dict(self.request, routes=[])))
            with self.assertRaisesRegex(ValueError, "detached request"):
                replay_old()


class Cache(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.stamps = dict(
            source="project", archives=dict(previous="first", additional="second")
        )
        self.receipt = dict(
            schema="SideVerification/1",
            replay_ok=True,
            qualified=False,
            measured=False,
            adopted=False,
            mesh_qualified=False,
            inputs=dict(self.stamps, native_engine="engine"),
        )

        def step(name):
            return dict(actual=name, match=True, expected=name, initial="g")

        row = dict(index=0, board="B", trial="T")
        self.native = dict(
            schema="BranchNative/1",
            engine="engine",
            comparison_ok=True,
            rows=[
                dict(row, staged=True, collar=step("g"), side=step("s"), both=step("s"))
            ],
        )
        self.geom = dict(rows=[dict(row, sha256=dict(side="s", guarded="g"))])
        self.seal = self.store()
        self.assertEqual(self.read(), self.geom)

    def store(self):
        saved = {}
        for n, x in [("geometry.json", self.geom), ("native.json", self.native)]:
            f = self.path / n
            f.write_bytes(replay.canon(x))
            saved[n] = replay.sha(f)
        rec = self.path / "verification.json"
        rec.write_bytes(replay.canon(dict(self.receipt, outputs=saved)))
        return replay.sha(rec)

    def read(self):
        return replay.read_geometry(self.path, self.seal, self.stamps, "engine")

    def test_untrusted_receipt(self):
        self.receipt["scope"] = "other"
        self.store()
        with self.assertRaisesRegex(ValueError, "unsealed"):
            self.read()

    def test_forged_copper(self):
        (self.path / "geometry.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.read()

    def test_old_branch_reused_after_rehash(self):
        self.native["rows"][0]["side"]["actual"] = "g"
        self.seal = self.store()
        with self.assertRaisesRegex(ValueError, "native mismatch"):
            self.read()

    def test_partial_rows(self):
        self.native["rows"] = []
        self.seal = self.store()
        with self.assertRaises(ValueError):
            self.read()

    def test_mixed_previous(self):
        self.stamps["archives"]["previous"] = "other"
        with self.assertRaisesRegex(ValueError, "differs"):
            self.read()

    def test_mixed_engine(self):
        self.native["engine"] = "prior"
        self.seal = self.store()
        with self.assertRaisesRegex(ValueError, "engine"):
            self.read()

    def test_blocked_replay(self):
        self.receipt["replay_ok"] = False
        self.seal = self.store()
        with self.assertRaisesRegex(ValueError, "differs"):
            self.read()

    def test_missing_geometry(self):
        data = {"identity": 1}
        geom = dict(
            schema="BranchCopper/1",
            qualified=False,
            adopted=False,
            source="a",
            trials="b",
            archive=replay.identity(data),
            rows=[],
        )
        with self.assertRaisesRegex(ValueError, "provenance"):
            replay.branch_rows(geom, dict(source="a", trials="b"), data, [(None, None)])


if __name__ == "__main__":
    unittest.main()
