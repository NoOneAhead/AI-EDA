import unittest
from feed_graph_054 import centreline, cut, matrix_cut


class StageChecks(unittest.TestCase):
    def test_source_thermal_via_bypasses_control(self):
        loc = {"source": (0, 0), "high": (100, 0), "load": (1000, 0)}
        run = dict(
            lines=[((0, 0), (200, 0), 1)],
            vias=[dict(at=(x, 0), first=1, last=4) for x in (200, 1000)],
        )
        start = cut(*centreline(run, 3, loc), "source", "high", ["load"])
        self.assertTrue(start["mandatory"])
        run["vias"].append(dict(at=(0, 0), first=1, last=4))
        end = cut(*centreline(run, 3, loc), "source", "high", ["load"])
        self.assertFalse(end["mandatory"])
        self.assertIn((3, -1, -1), end["witness"])

    def test_half_unit_crossing_and_overlap(self):
        run = dict(
            lines=[((0, 0), (3, 3), 1), ((0, 3), (3, 0), 1), ((0, 0), (2, 2), 1)],
            vias=[],
        )
        adj, ports = centreline(run, 3, {"a": (0, 0), "z": (3, 3), "hi": (2, 2)})
        self.assertEqual(len(adj[(1, 3, 3)]), 4)
        self.assertTrue(cut(adj, ports, "a", "hi", ["z"])["mandatory"])

    def test_no_numeric_filter(self):
        g = dict(
            nodes=4,
            edges=3,
            conductance_s=[[0, 1, 1], [1, 2, 1], [1, 3, 1]],
            ports={"s": 0, "h": 1, "a": 2, "b": 3},
        )
        self.assertTrue(matrix_cut(g, "s", "h", ["a", "b"])["mandatory"])
        g["conductance_s"].append([3, 0, 1e-25])
        g["edges"] += 1
        self.assertEqual(matrix_cut(g, "s", "h", ["a", "b"])["bypassed"], ["b"])
        for invalid in [0, -1e-25, float("nan")]:
            g["conductance_s"][-1][2] = invalid
            with self.assertRaises(ValueError):
                matrix_cut(g, "s", "h", ["a", "b"])

    def test_disconnected_is_not_separation(self):
        g = dict(
            nodes=4,
            edges=2,
            conductance_s=[[0, 1, 1], [2, 3, 1]],
            ports={"s": 0, "h": 1, "a": 2},
        )
        with self.assertRaises(ValueError):
            matrix_cut(g, "s", "h", ["a"])


if __name__ == "__main__":
    unittest.main()
