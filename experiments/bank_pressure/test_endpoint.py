"""Independent endpoint and copper loss tests on a closed, analytic one-regulator example."""

import unittest

if __package__:
    from .bank import bundle_set, System
    from .matrix import Reduced
    from .endpoint import endpoints
    from .loss import all_nets, confirm
    from .proof import Direct
else:
    from bank import bundle_set, System
    from matrix import Reduced
    from endpoint import endpoints
    from loss import all_nets, confirm
    from proof import Direct


def make(edges):
    pins = sorted({k for a, b, r in edges for k in (a, b)})
    return dict(
        nodes=len(pins),
        edges=len(edges),
        residual_a=0.0,
        ports={k: i for i, k in enumerate(pins)},
        conductance_s=[[pins.index(a), pins.index(b), 1 / r] for a, b, r in edges],
    )


class Bounds(unittest.TestCase):
    def setUp(self):
        self.g = {
            "input": make(
                [("jack", "in1", 0.1), ("jack", "in2", 0.2), ("jack", "en", 0.5)]
            ),
            "out": make([("a", "load", 0.1), ("b", "load", 0.2)]),
            "ground": make(
                [("ref", "r", 0.05), ("ref", "g1", 0.1), ("ref", "g2", 0.2)]
            ),
        }
        self.p = {
            "input": ["in1", "in2"],
            "enable": ["en"],
            "ground": ["g1", "g2"],
            "output": ["a", "b"],
        }
        self.d = {
            "rail": "out",
            "name": "load",
            "feed": ["load"],
            "returns": ["r"],
            "amps": 0.1,
        }
        self.layout = (
            "input",
            "ground",
            ("jack", "ref"),
            [{"net": "out", "feed": ["load"], "returns": ["r"], "current_a": 0.1}],
        )
        self.pressure = {
            "out": {
                "inputs": [
                    {"pins": ["in1", "g2"], "zero": [-0.01, 0.0]},
                    {"pins": ["en", "g2"], "zero": [0.0, 0.0]},
                ],
                "outputs": [
                    {"pins": ["load", "r", "b", "g2"], "zero": [-0.025, -0.005]}
                ],
            }
        }

    def test_endpoint_checks_both_sides(self):
        r = endpoints(
            Direct, self.g, {"out": {"ports": self.p}}, self.layout, self.pressure
        )
        self.assertEqual(r["boundaries"], 6)
        self.assertLess(r["max_delta_v"], 1e-13)
        self.pressure["out"]["outputs"][0]["zero"][1] = 0
        with self.assertRaisesRegex(ValueError, "direct window"):
            endpoints(
                Direct, self.g, {"out": {"ports": self.p}}, self.layout, self.pressure
            )

    def test_copper_loss_matches_series_and_parallel_extremes(self):
        nets = {
            k: Reduced(g, [self.p["output" if k == "out" else k]], g["ports"])
            for k, g in self.g.items()
        }
        system = System(nets, bundle_set("jack", "ref", {"out": self.p}, [self.d]))
        loss = all_nets(system)
        self.assertAlmostEqual(
            loss["sum_independent_upper_w"], 0.1**2 * (0.2 + 0.2 + 0.05), places=14
        )
        confirm(Direct, self.g, loss)
        loss["conductors"]["out"]["upper_w"] = 0
        with self.assertRaisesRegex(ValueError, "Joule mismatch"):
            confirm(Direct, self.g, loss)


if __name__ == "__main__":
    unittest.main()
