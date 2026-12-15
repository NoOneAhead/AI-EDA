"""Minimal differential tests for the pre-CAM geometric advisory."""

from copy import deepcopy
import unittest

from mcu_spread_053 import same_net_open
from mcu_gap_search_053 import suggest, violations


def line(x1, y1, x2, y2, layer=1):
    return [[x1, y1], [x2, y2], layer]


def case():
    return dict(
        board=dict(
            copper=[35] * 4,
            grid=125,
            line=150,
            gap=150,
            parts=[],
            rules=dict(width_um={}, power=dict(spread_max_um=900)),
        ),
        routes=[
            dict(
                net="A",
                lines=[line(500, 500, 3500, 500), line(500, 725, 3500, 725)],
                vias=[],
                probe=None,
            )
        ],
    )


def opens(c):
    return same_net_open(c["board"], c["routes"])


class Gaps(unittest.TestCase):
    def setUp(self):
        self.case = case()
        self.run = self.case["routes"][0]
        self.lines = self.run["lines"]

    def test_parallel(self):
        self.assertEqual(opens(self.case)[0]["gap_um"], 75)
        self.assertEqual(opens(self.case)[0]["free_um"], 75)
        self.assertFalse(same_net_open(self.case["board"], self.case["routes"], "B"))
        self.assertFalse(list(suggest(self.case, opens(self.case)[0], 5)))

    def test_grouped_land(self):
        self.lines.pop()
        self.case["board"]["parts"] = [
            dict(
                id="P",
                at=[800, 1000],
                bottom=False,
                bind={"1": "A"},
                rot=90,
                package=dict(
                    sites=[
                        ["1", "A", "passive", [0, 0], "group"],
                        ["2", "B", "missing", [0, 0], "none"],
                    ],
                    lands={"group": dict(size=[600, 200], rect=True)},
                ),
            )
        ]
        self.assertAlmostEqual(opens(self.case)[0]["gap_um"], 125)

    def test_tool_and_registration(self):
        board = self.case["board"]
        board["rules"]["edge_um"] = 400
        metrics = dict.fromkeys(
            (
                "trace",
                "edge",
                "pad_expansion",
                "minimum_other_net",
                "plane_clearance",
                "mask_bridge",
                "mask_foreign",
                "via_to_opening",
                "hole_gap",
            ),
            (900,),
        )
        metrics.update(tool_to_foreign=(258,), small_cavities=[])
        self.assertEqual(violations(metrics, board), ["tool_to_foreign"])
        metrics.update(tool_to_foreign=(259,))
        self.assertEqual(violations(metrics, board), [])

    def test_union(self):
        self.lines.append(line(500, 612, 3500, 612))
        self.assertFalse(opens(self.case))

    def test_threshold(self):
        self.lines[1] = line(500, 800, 3500, 800)
        self.assertFalse(opens(self.case))
        self.lines[1] = line(500, 799, 3500, 799)
        self.assertAlmostEqual(opens(self.case)[0]["gap_um"], 149)

    def test_layers(self):
        self.lines[1][-1] = 4
        self.assertFalse(opens(self.case))

    def test_other_net(self):
        x = deepcopy(self.run)
        x.update(net="B", lines=[self.lines.pop()])
        self.case["routes"].append(x)
        self.assertFalse(opens(self.case))

    def test_footprint_growth(self):
        self.lines.pop()
        self.run["probe"] = [[500, 950], 1]
        self.assertEqual(opens(self.case)[0]["gap_um"], 125)

    def test_rotation(self):
        self.lines.pop()
        p = dict(
            id="P",
            at=[800, 1000],
            bottom=False,
            bind={"1": "A"},
            rot=90,
            package=dict(
                sites=[["1", "A", "passive", [0, 0], "1"]],
                lands={"1": dict(size=[600, 200], rect=True)},
            ),
        )
        self.case["board"]["parts"] = [p]
        self.assertAlmostEqual(opens(self.case)[0]["gap_um"], 125)
        p["rot"] = 0
        self.assertFalse(opens(self.case))

    def test_via_type(self):
        self.lines.pop()
        self.run["vias"] = [dict(at=[1800, 1000], land=650, first=1, last=4)]
        self.assertAlmostEqual(opens(self.case)[0]["gap_um"], 100)
        self.run["vias"][0]["first"] = 2
        with self.assertRaisesRegex(ValueError, "E_VIA_TYPE"):
            opens(self.case)

    def test_power(self):
        self.case["board"]["rules"]["width_um"]["A"] = 180
        self.run["width_um"] = {"0": 220}
        self.lines[1] = line(500, 830, 3500, 830)
        issue = opens(self.case)[0]
        self.assertEqual(issue["gap_um"], 130)
        proposals = list(suggest(self.case, issue, 5))
        self.assertTrue(any(not opens(c) for c, _ in proposals))
        self.assertTrue(all(180 <= edit["to_um"] <= 900 for _, edit in proposals))
        self.assertEqual(opens(self.case), [issue])

    def test_parallel_shift(self):
        self.lines.extend([line(400, 825, 500, 725), line(3500, 725, 3600, 825)])
        source = deepcopy(self.case)
        options = list(suggest(self.case, opens(self.case)[0], 5))
        fixes = [r for r, m in options if not opens(r)]
        self.assertTrue(fixes)
        for fix in fixes:
            after = fix["routes"][0]
            self.assertEqual(after["lines"][2][0], self.lines[2][0])
            self.assertEqual(after["lines"][3][1], self.lines[3][1])
            self.assertNotIn("width_um", after)
        self.assertEqual(self.case, source)
        self.case["board"]["locked"] = ["A"]
        self.assertFalse(list(suggest(self.case, opens(self.case)[0], 5)))


if __name__ == "__main__":
    unittest.main()
