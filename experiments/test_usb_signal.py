"""In-memory geometric controls only. No package, engine, or board solution."""

from copy import deepcopy
import unittest

from usb_signal import ep_cut, shoulder


class EpChecks(unittest.TestCase):
    def setUp(self):
        self.land = dict(
            size=[3350, 3350],
            rect=True,
            paste=[1200, 1200],
            paste_offsets=[[x, y] for x in (-750, 750) for y in (-750, 750)],
        )
        pkg = dict(
            sites=[
                ["1", "DCD_N", "input", [-2400, 1500], "1"],
                ["29", "GND", "ground", [0, 0], "29"],
            ],
            lands={"29": self.land, "1": {}},
        )
        self.u = dict(
            id="IC", at=[0, 0], rot=0, bottom=False, mpn="bridge", package=pkg
        )
        self.b = dict(parts=[self.u])
        ep = dict(pin=29, chamfer="upper_left", chamfer_um=350, source="table")
        self.book = dict(
            parts=dict(
                bridge=dict(
                    pads_um=[[-2400, 1500, 950, 300]]
                    + [None] * 27
                    + [[0, 0, 3350, 3350]],
                    ep=ep,
                )
            )
        )

    def test_orientation(self):
        self.land["chamfer_um"] = [-350, 350]
        for rot, corner in enumerate(
            [[-1675, 1675], [-1675, -1675], [1675, -1675], [1675, 1675]]
        ):
            self.u["rot"] = rot * 90
            cut = ep_cut(self.b, "IC", self.book, dict(ep_corners=True))
            self.assertEqual(cut["removed_corner_um"], corner)
            self.assertEqual(cut["removed_area_um2"], 61250)
            self.assertAlmostEqual(cut["stencil_to_cut_um"], 212.13203435596424)

    def test_legacy_and_cut_cannot_be_confused(self):
        self.assertIsNone(ep_cut(self.b, "IC", self.book, {}))
        with self.assertRaises(ValueError):
            ep_cut(self.b, "IC", self.book, dict(ep_corners=True))
        for cut in [[-350, -350], [350, 350], [-350, 349], [-350.0, 350], None]:
            self.land["chamfer_um"] = cut
            with self.assertRaises(ValueError):
                ep_cut(self.b, "IC", self.book, dict(ep_corners=True))
        self.land["chamfer_um"] = [-350, 350]
        with self.assertRaises(ValueError):
            ep_cut(self.b, "IC", self.book, {})
        self.u["package"]["lands"]["1"]["chamfer_um"] = [-350, 350]
        with self.assertRaises(ValueError):
            ep_cut(self.b, "IC", self.book, dict(ep_corners=True))


def example():
    pins = {"A.1": (1450, 2600, 1), "B.1": (2000, 1425, 1)}
    parts = []
    for name, size in (("A", [900, 900]), ("B", [350, 1150])):
        pkg = {
            "lands": {"p": dict(rect=True, size=size)},
            "sites": [["1", "X", "passive", [0, 0], "p"]],
        }
        parts.append(
            dict(
                id=name,
                rot=0,
                bottom=False,
                at=list(pins[name + ".1"][:2]),
                bind={"1": "X"},
                package=pkg,
            )
        )
    board = dict(line=152, gap=150, coupled=[], parts=parts, copper=[35] * 4)
    run = dict(
        net="X",
        vias=[],
        lines=[[[2125, 2000], [2125, 2600], 1], [[2125, 2600], [1450, 2600], 1]],
    )
    action = dict(
        shoulder=True,
        net="X",
        bounds=[[1900, 2150], [2049, 2600]],
        added=[[[1974, 2150], [1974, 2600], 1], [[2049, 1998], [2049, 2600], 1]],
    )
    return board, pins, run, action


class ShoulderChecks(unittest.TestCase):
    def test_cap_closes(self):
        for horizontal in (True, False):
            for sign in (1, -1):
                b, p, r, a = example()
                a["added"][1][0][0] = a["added"][1][1][0] = 1974 + 75 * sign
                if horizontal:
                    for part in b["parts"]:
                        part["at"].reverse()
                        part["package"]["lands"]["p"]["size"].reverse()
                    p = {k: (y, x, layer) for k, (x, y, layer) in p.items()}
                    for start, end, _ in a["added"] + r["lines"]:
                        start.reverse()
                        end.reverse()
                    for pt in a["bounds"]:
                        pt.reverse()
                (one,) = shoulder(b, p, r, a)["closures"]
                self.assertEqual(one["pad"], "B.1")
                self.assertEqual(one["gap_um"], 74)
                self.assertGreater(one["visible_lower_um"], 73.99)
                self.assertEqual(one["uncovered_after_um"], 0)

    def test_bad_strokes(self):
        b, p, r, seed = example()
        cases = {
            "offset": [[2050, 1998], [2050, 2600], 1],
            "short": [[2049, 1999], [2049, 2600], 1],
            "extends both": [[2049, 1998], [2049, 2752], 1],
            "diagonal": [[2049, 1998], [2048, 2600], 1],
            "same": [[1974, 1998], [1974, 2600], 1],
            "layer": [[2049, 1998], [2049, 2600], 4],
            "wrong end": [[2049, 2150], [2049, 2752], 1],
            "missing": None,
        }
        for label, extra in cases.items():
            a = deepcopy(seed)
            a["added"] = a["added"][:1] + ([extra] if extra else [])
            with self.subTest(label=label), self.assertRaises(ValueError):
                shoulder(b, p, r, a)

    def test_attachment(self):
        b, p, r, a = example()
        r["lines"][-1][1][0] = 1974
        a["added"][1][0][0] = a["added"][1][1][0] = 1899
        with self.assertRaisesRegex(ValueError, "floating shoulder"):
            shoulder(b, p, r, a)
        r["lines"][-1][1][0] = 2049
        a["added"][1][0][0] = a["added"][1][1][0] = 2049
        with self.assertRaisesRegex(ValueError, "floating fill"):
            shoulder(b, p, r, a)

    def test_offset_misses_corner(self):
        b, p, r, a = example()
        b["parts"][1]["at"][0] = 2195
        p["B.1"] = (2195, 1425, 1)
        a["added"][1][0][0] = a["added"][1][1][0] = 1899
        with self.assertRaisesRegex(ValueError, "uncovered"):
            shoulder(b, p, r, a)

    def test_false_opening(self):
        b, p, r, a = example()
        b["parts"].pop()
        with self.assertRaisesRegex(ValueError, "no new"):
            shoulder(b, p, r, a)
        b, p, r, a = example()
        r["lines"].append([[1974, 1970], [1974, 2200], 1])
        with self.assertRaisesRegex(ValueError, "no new"):
            shoulder(b, p, r, a)


if __name__ == "__main__":
    unittest.main()
