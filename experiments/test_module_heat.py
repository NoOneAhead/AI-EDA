"""Small analytic checks for CAM paint, thermal assembly and heat placement."""

from math import pi
import unittest
from unittest.mock import patch

import numpy as np

import module_heat as heat


class HeatTest(unittest.TestCase):
    def test_stroke_and_clear(self):
        mask = np.zeros((5, 5), dtype=bool)
        axis = np.arange(5)
        heat.paint(mask, axis, axis, (True, "round", 2, 2, (1, 2), (3, 2)))
        self.assertEqual(mask.sum(), 11)
        heat.paint(mask, axis, axis, (False, "round", 2, 2, (2, 2), None))
        self.assertEqual(mask.sum(), 6)
        heat.paint(mask, axis, axis, (True, "rect", 1, 1, (2, 2), None))
        self.assertTrue(mask[2, 2])
        self.assertFalse(mask[2, 3])

    def test_pad_spans_four_cells(self):
        pins = {"pad": (4, (125, 100), 100, 100, None)}
        c = dict(pitch_um=100, watts={"pad": 2})
        p = heat.deposit(pins, {}, c, (4, 2, 2))
        self.assertEqual(p[:3].sum(), 0)
        np.testing.assert_allclose(p[-1], [[0.25, 0.75], [0.25, 0.75]])
        with self.assertRaises(AssertionError):
            heat.deposit(pins, {(125, 100): 1}, c, (4, 2, 2))

    def test_sheet_barrel_and_two_faces(self):
        # Two square cells in each of two sheets, a single cylindrical wall.
        board = dict(size=[200, 100], copper=[35, 35], dielectric=[100])
        holes = {(50, 50): (dict(tool=60, finished=40), None)}
        with patch.object(
            heat, "raster", return_value=np.ones((1, 8, 2, 8), dtype=bool)
        ):
            shape, edges = heat.network(None, board, holes, 100, 8)
        self.assertEqual(shape, (2, 1, 2))
        sheet = 390 * 35e-6 + 0.3 * 100e-6
        gap = 0.3 * 100e-6
        barrel = 390 * pi * (60**2 - 40**2) * 1e-6 / (4 * 135)
        np.testing.assert_allclose(edges[:, 2], [sheet, sheet, gap + barrel, gap])
        rise, _ = heat.direct(
            edges, [1.0] * 4, np.full(4, 0.1), ordering="MMD_AT_PLUS_A"
        )
        np.testing.assert_allclose(rise, 10)

    def test_stress_keeps_layout_and_limits(self):
        c = dict(max_rise_c=30, h_w_m2k=10, watts={"p": 1})
        board = dict(copper=[35] * 4, dielectric=[93, 130, 93])
        live = dict(
            board=board, routes=["n"], mixed_cases=dict(cases=[dict(conditions=c)])
        )
        grid = dict(pitch_um=300, plane_refinement=2)
        spec = dict(copper_delta_um=[-5, 0, 0, -5], h_w_m2k=8)
        q = heat.request(live, 0, grid, spec)
        self.assertEqual(q["conditions"], dict(c, h_w_m2k=8, **grid))
        self.assertEqual(q["board"]["copper"], [30, 35, 35, 30])
        self.assertEqual(board["copper"], [35] * 4)
        self.assertEqual(c["h_w_m2k"], 10)
        self.assertEqual(q["routes"], live["routes"])
        with self.assertRaises(ValueError):
            heat.request(live, 0, grid, dict(spec, copper_delta_um=[1]))
