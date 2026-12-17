"""Archive-only controls. Never invoke the solver."""
from copy import deepcopy
import unittest

import rail_archive as rail


class ArchivedCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info, cls.cases = rail.inputs(rail.ROOT/"output/v0.67.0/project67", rail.MODES)
        cls.board = cls.info["board"]

    def test_original_answers(self):
        for case in ("slices", "plane", "fine"):
            with self.subTest(case=case):
                q, ref = self.cases[case]
                v = rail.validate(q, ref, ref, self.board)
                self.assertTrue(v["archive_equal"])
                self.assertEqual(v["kcl_a"] is None, case != "fine")

    def test_false_equivalence(self):
        q, ref = self.cases["fine"]
        for field, path, value in [
            ("kcl", ("conductors",0,"kcl_a"), 1e-7),
            ("energy", ("conductors",0,"energy_error_w"), 1e-8),
            ("heat", ("balance_w",), 1e-6),
            ("convergence", ("converged",), False),
            ("residual", ("thermal","residual_inf"), 1.01e-10),
            ("terminal", ("terminals",0,"actual_v"), 0),
            ("binding", ("basis",), "different"),
            ("timer", ("elapsed_us",), False),
        ]:
            with self.subTest(field=field):
                a = deepcopy(ref)
                obj = a
                for key in path[:-1]:
                    obj = obj[key]
                obj[path[-1]] = value
                with self.assertRaises(ValueError):
                    rail.validate(q, a, ref, self.board)

    def test_only_explicit_root_timer_removed(self):
        q, ref = self.cases["fine"]
        a = dict(deepcopy(ref), elapsed_us=1234)
        self.assertTrue(rail.validate(q, a, ref, self.board)["archive_equal"])
        a["conductors"][0]["elapsed_us"] = 1
        self.assertFalse(rail.validate(q, a, ref, self.board)["archive_equal"])
        del a["conductors"][0]["elapsed_us"]
        a["thermal"]["iterations"] += 1
        self.assertFalse(rail.validate(q, a, ref, self.board)["archive_equal"])

    def test_request_binding_and_strict_json(self):
        original, old = self.cases["slices"]
        detailed, _ = self.cases["slices-detail"]
        self.assertEqual(original["routes"], detailed["routes"])
        self.assertNotEqual(original["conditions"]["basis"], detailed["conditions"]["basis"])
        with self.assertRaises(ValueError):
            rail.validate(detailed, old, old, self.board)
        for raw in [b'{"y":NaN}', b'{"y":1e999}', b'{"y":0,"y":1}']:
            with self.assertRaises(ValueError):
                rail.parse(raw)


if __name__ == "__main__":
    unittest.main()
