import unittest
from copy import deepcopy
from surface_056 import verify_window, challenge, courtyard


class Quadrature(unittest.TestCase):
    def setUp(self):
        self.part = dict(
            at=[70, 160],
            rot=90,
            bottom=True,
            package=dict(
                body=[140, 340], body_offset=[-40, -30], court=10, tolerance=20
            ),
        )
        self.board = dict(copper=[35, 35], size=[400, 400])
        self.row = dict(
            layer=2,
            courtyard_um=[[-100, 100], [300, 300]],
            on_board_um=[0, 100, 300, 300],
            area_um2=60000,
            count=4,
            min_c=20.0,
            max_c=28.0,
            mean_c=23.5,
            hotspot_cell_um=[300, 300],
            cells=[
                [[100, 100], 20000, 25.0],
                [[300, 100], 10000, 23.0],
                [[100, 300], 20000, 20.0],
                [[300, 300], 10000, 28.0],
            ],
        )

    def test_back(self):
        self.assertEqual(courtyard(self.part), self.row["courtyard_um"])
        self.assertEqual(
            verify_window(self.row, self.part, self.board, 200, 28.0)["mean_c"], 23.5
        )
        self.assertEqual(len(challenge(self.row, self.part, self.board, 200, 28.0)), 7)

    def test_loss_compensated_by_duplicate(self):
        row = deepcopy(self.row)
        row["cells"][2] = row["cells"][0]
        with self.assertRaises(ValueError):
            verify_window(row, self.part, self.board, 200, 28.0)

    def test_front(self):
        part = dict(self.part, bottom=False)
        with self.assertRaises(ValueError):
            verify_window(self.row, part, self.board, 200, 28.0)
        self.assertEqual(courtyard(part), [[-100, 20], [300, 220]])

    def test_pitch(self):
        with self.assertRaises(ValueError):
            verify_window(self.row, self.part, self.board, 100, 28.0)


if __name__ == "__main__":
    unittest.main()
