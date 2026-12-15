"""Small independent closed forms and mutations. No EDA executable or project files."""

from copy import deepcopy
from math import pi
import unittest

import film_058 as f


def board():
    return dict(
        size=[20000, 10000],
        npth=[],
        copper=[35, 35],
        parts=[
            dict(
                id="IC",
                at=[5000, 5000],
                rot=90,
                bottom=False,
                package=dict(
                    body=[2000, 3000],
                    sites=[["2", "V", "power", [100, 200], "2"]],
                    lands={"2": dict(size=[400, 800], rect=True)},
                ),
            )
        ],
    )


def port():
    # Two-terminal toy board: 0.5 A times 0.2 V loss equals 0.1 W.
    load = dict(source=["A", "B"], sink=["C", "D"], amps=0.5)
    q = dict(
        board=board(),
        conditions=dict(
            pitch_um=200,
            basis="toy",
            h_w_m2k=20,
            watts={"IC.2": 0.06},
            ambient_c=30,
            max_rise_c=30,
            heat_model="slices",
            loads=[load],
        ),
    )
    reply = dict(
        board="demo",
        converged=True,
        mesh_qualified=False,
        qualified=False,
        measured=False,
        scope="toy",
        heat_model="slices",
        basis="toy",
        pitch_um=200,
        status="screened",
        hotspot=[[4900, 5100], 1, 50],
        max_rise_k=20,
        thermal_margin_k=10,
        port_volts={"A": 1, "B": 0, "C": 0.9, "D": 0.1},
        terminals=[dict(load)],
        conductors=[dict(joule_w={"trace": 0.07, "sheet": 0.03})],
        copper_w=0.1,
        balance_w=0.0,
    )
    return q, reply


class Film(unittest.TestCase):
    def test_union_overlap(self):
        self.assertEqual(f.union([(0, 0, 10, 10), (5, 0, 15, 10), (8, 8, 9, 10)]), 150)

    def test_rotated(self):
        sites = f.sources(board(), {"IC.2": 0.06})
        self.assertEqual(sites["IC.2"]["box_um"], [4400, 4900, 5200, 5300])
        self.assertAlmostEqual(sites["IC.2"]["projected_w_mm2"], 0.1875)

    def test_unknown_land(self):
        with self.assertRaisesRegex(ValueError, "unmapped"):
            f.sources(board(), {"unmapped": 0.06})

    def test_shadow_and_bore(self):
        v = dict(
            at=[5000, 5000],
            drill="through",
            first=1,
            last=2,
            finished=400,
            filled=False,
            capped=False,
            backdrill=None,
        )
        result = f.surface(board(), [dict(vias=[v])])
        self.assertAlmostEqual(result["gross_m2"], 400e-6, 12)
        self.assertAlmostEqual(result["solid_m2"], 400e-6 - 2 * pi * (200e-6) ** 2, 12)
        self.assertAlmostEqual(
            result["blocked_body_area_range_m2"][1], 394e-6 - pi * (200e-6) ** 2, 12
        )
        for vias in (
            [v, v],
            [dict(v, capped=True)],
            [dict(v, first=2)],
            [dict(v, at=[0, 0])],
        ):
            with self.assertRaisesRegex(ValueError, "aperture"):
                f.surface(board(), [dict(vias=vias)])

    def test_units(self):
        area = f.surface(board(), [])
        r = f.budget(area, 0.16, 20, 20)
        self.assertAlmostEqual(r["solid_floor_k"], 20)
        self.assertAlmostEqual(r["solid_required_h"], 20)
        self.assertTrue(r["shaded_violates_even_best_area"])
        for h in (0, -1, float("nan"), True):
            with self.assertRaisesRegex(ValueError, "physical"):
                f.budget(area, 0.16, h, 20)

    def test_cell_straddles_land(self):
        sites = f.sources(board(), {"IC.2": 0.06})
        r = f.locate(sites, dict(hotspot=[[5250, 5250], 1, 35], pitch_um=500))
        self.assertEqual(r["center_hits"], [])
        self.assertEqual(r["cell_hits"], ["IC.2"])
        r = f.locate(sites, dict(hotspot=[[5250, 5250], 2, 35], pitch_um=500))
        self.assertEqual(r["cell_hits"], [])

    def test_external_delivery(self):
        a = dict(
            input_connector_v=[4.75, 5],
            output_spec_v=[3.2, 3.4],
            declared_domains=[
                dict(name="input", source=["A", "B"]),
                dict(name="external", feed=["E"], returns=["F"], current_a=0.1),
            ],
        )
        c = dict(
            watts={"P": 0.18},
            loads=[
                dict(source=["A", "B"], sink=["C", "D"], amps=0.1),
                dict(source=["X", "Y"], sink=["E", "F"], amps=0.1),
            ],
        )
        self.assertFalse(f.ledger(a, c)["mixed_if_target_met"])
        c["watts"]["P"] += 0.00001
        self.assertTrue(f.ledger(a, c)["mixed_if_target_met"])
        c["loads"][-1]["amps"] = 0.08
        with self.assertRaisesRegex(ValueError, "external load"):
            f.ledger(a, c)

    def test_reported_energy(self):
        q, r = port()
        area = f.surface(q["board"], [])
        proof = f.check(q, r, "demo", area)
        self.assertAlmostEqual(proof["mean_floor_k"], 20)
        self.assertAlmostEqual(proof["terminal_work_gap_w"], 0)
        for mutation in (
            dict(copper_w=0.09),
            dict(balance_w=0.01),
            dict(mesh_qualified=True),
            dict(board="stale"),
            dict(hotspot=[[4901, 5100], 1, 50]),
            dict(qualified=True),
            dict(thermal_margin_k=9),
            dict(heat_model="point"),
            dict(terminals=[]),
        ):
            with self.assertRaises(ValueError, msg=str(mutation)):
                f.check(q, dict(r, **mutation), "demo", area)

    def test_under_mean(self):
        q, r = port()
        q = deepcopy(q)
        q["conditions"]["h_w_m2k"] = 19.99
        with self.assertRaisesRegex(ValueError, "film balance"):
            f.check(q, r, "demo", f.surface(q["board"], []))

    def test_evidence(self):
        inputs = [dict(h=7, no_package_model=True)]
        self.assertEqual(
            f.coverage({}, inputs, ["V"], ["V"])["ambient_film_evidence"], "NO_MODEL"
        )
        self.assertEqual(
            f.coverage({"h_w_m2k": 7}, inputs, [], [])["ambient_film_evidence"],
            "REVIEW_REQUIRED",
        )


if __name__ == "__main__":
    unittest.main()
