"""Small exact networks exercise KCL, coupled currents and hidden package shunts."""

from fractions import Fraction as F
from itertools import product
import unittest

if __package__:
    from .bank import Net, System, Bundle, bundle_set
else:
    from bank import Net, System, Bundle, bundle_set


class Exact(unittest.TestCase):
    def test_single_path_and_auxiliary_closed_form(self):
        # Pin pairs exist on all three nets. The observed load is downstream
        # of a shared narrow neck. Each feedback anchor may select either pad.
        nets = {
            "vin": Net(
                [("v", "in1", "1/10"), ("v", "in2", "1/5"), ("v", "en", "1/2")],
                [["in1", "in2"]],
            ),
            "out": Net([("a", "sink", "1/10"), ("b", "sink", "1/5")], [["a", "b"]]),
            "g": Net(
                [("j", "r", "1/20"), ("j", "g1", "1/10"), ("j", "g2", "1/5")],
                [["g1", "g2"]],
            ),
        }
        banks = {
            "out": {
                "input": ["in1", "in2"],
                "enable": ["en"],
                "output": ["a", "b"],
                "ground": ["g1", "g2"],
            }
        }
        loads = [
            dict(rail="out", name="load", amps="1/10", feed=["sink"], returns=["r"])
        ]
        net = System(nets, bundle_set("v", "j", banks, loads))
        obs = {"in2": 1, "v": -1, "g2": -1, "j": 1}
        self.assertEqual(net.range(obs), (-F(2, 100), F(0)))
        self.assertEqual(net.range(obs, F(1, 100)), (-F(24, 1000), F(0)))
        self.assertAlmostEqual(
            net.limits(obs, F(-3, 100), F(1, 100))["supremum_a"], 0.025
        )
        self.assertEqual(
            net.limits(obs, F(-1, 100), F(1, 100))["status"], "INFEASIBLE_AT_ZERO_BIAS"
        )
        load = {"sink": 1, "b": -1, "r": -1, "g2": 1}
        self.assertEqual(net.range(load), (-F(25, 1000), -F(5, 1000)))
        self.assertEqual(net.range(load, 0.01), (-F(25, 1000), -F(3, 1000)))
        # S and non-EN bias form one budget. SHDN drop and ground rise
        # add when all available auxiliary current comes through SHDN.
        self.assertEqual(
            net.range({"en": 1, "v": -1, "j": 1, "g2": -1}, 0.01), (-F(7, 1000), F(0))
        )

    def test_reverse_current_missed_by_simplex(self):
        # A load near a remote ground pad drives an internal return even
        # when the regulator's aggregate GND current is identically zero.
        copper = [("g1", "j", 1), ("g2", "r", 1), ("r", "j", 2)]
        fixed = Bundle("load", 1, [(1, "r"), (-1, "j")])
        open_case = System({"g": Net(copper, [])}, [fixed])
        tied = Net(copper, [("g1", "g2")])
        closed = System({"g": tied}, [fixed])
        self.assertEqual(
            open_case.range(open_case.nets["g"].observe_current("g1")), (0, 0)
        )
        self.assertEqual(closed.range(tied.observe_current("g1")), (0, F(1, 2)))
        self.assertEqual(closed.range(tied.observe_current("g2")), (-F(1, 2), 0))
        self.assertEqual(closed.range({"r": 1, "j": -1}), (1, 2))

    def test_independent_internal_resistors_and_fractional_splits(self):
        copper = [
            ("a", "j", 2),
            ("b", "j", 3),
            ("c", "a", 4),
            ("d", "b", 7),
            ("r", "d", 1),
            ("r", "j", 1),
        ]
        groups = [("a", "b"), ("c", "d")]
        base = Net(copper, groups)
        upper = System(
            {"z": base},
            [
                Bundle("x", 1, [(1, groups[0]), (-1, "j")]),
                Bundle("y", 2, [(1, groups[1]), (-1, "r")]),
            ],
        )
        q = {"a": 1, "r": -1}
        bounds = upper.range(q)
        contact = upper.range(base.observe_current("a"))
        for ra, rb in product([F(1, 5), F(1), F(100)], repeat=2):
            finite = Net(copper + [("a", "b", ra), ("c", "d", rb)], [])
            for x, y in product([F(0), F(1, 3), F(1)], repeat=2):
                rhs = dict(a=x, b=1 - x, c=2 * y, d=2 * (1 - y), j=-1, r=-2)
                v = finite.response((), tuple(rhs.items()))
                value = v["a"] - v["r"]
                current = (v["a"] - v["j"]) / 2 + (v["a"] - v["c"]) / 4
                self.assertTrue(bounds[0] <= value <= bounds[1])
                self.assertTrue(contact[0] <= current <= contact[1])
                self.assertEqual(
                    sum(v[k] * b for k, b in rhs.items()),
                    sum((v[a] - v[b]) ** 2 / r for a, b, r in finite.edges),
                )

    def test_both_source_pads_must_be_upstream(self):
        net = Net([("a", "high", 1), ("b", "a", 2), ("high", "low", 3)], [("a", "b")])
        self.assertTrue(net.dominated(["a", "b"], "high", "low"))
        bad = Net([("a", "high", 1), ("b", "low", 2), ("high", "low", 3)], [("a", "b")])
        self.assertFalse(bad.dominated(["a", "b"], "high", "low"))

    def test_bad_inputs(self):
        for links, pairs in [
            ([("a", "b", 1), ("c", "d", 1)], []),
            ([("a", "b", -1)], []),
            ([("a", "b", 1)], [("a", "d")]),
            ([("a", "b", 1)], [("a", "b"), ("a", "b")]),
        ]:
            with self.assertRaises(ValueError):
                Net(links, pairs)
        net = Net([("a", "b", 1), ("a", "r", 1)], [("a", "b")])
        with self.assertRaisesRegex(ValueError, "KCL"):
            System({"z": net}, [Bundle("x", 1, [(1, ["a", "b"])])])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            System({"z": net}, [Bundle("x", 1, [(1, "a"), (-1, "r")])])
        with self.assertRaisesRegex(ValueError, "floating"):
            System({"z": net}, []).range({"a": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
