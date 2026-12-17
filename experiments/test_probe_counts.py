"""Accounting-only coupons. No engine, manufacturing pass or fixture controller."""
import unittest
from copy import deepcopy

from buck_copper import before_access


def coupon():
    a, b, c = [1000, 1000], [1250, 1000], [1250, 1500]
    stage = dict(checks=48, step_um=250, max_length_um=8000)
    dft = dict(ok=True, key="sample", missing=[], open=[], budget=540,
               checks=533, bend_search=stage, added=[
                   dict(net="A", layer=1, added_um=750, **{"from": a, "bend": b, "at": c})])
    return dict(key="sample", board=dict(probes=["A"], copper=[35, 35]), dft=dft, routes=[
        dict(net="A", probe=[c, 1], lines=[[[0, 1000], a, 1], [a, b, 1], [b, c, 1]])])


class ProbeAccounting(unittest.TestCase):
    def test_omitted_zero_and_separate_prefix_counts(self):
        old = coupon()
        new = deepcopy(old)
        new["dft"]["checks"] -= 12
        new["dft"]["bend_search"].update(checks=36, pruned_by_prefix=12)
        self.assertEqual(before_access(old, bends=True), before_access(new, bends=True))

    def test_straight_only(self):
        s = coupon()
        d = s["dft"]
        d.update(checks=0, added=[])
        d["bend_search"]["checks"] = 0
        s["routes"][0].update(probe=None, lines=s["routes"][0]["lines"][:1])
        s["board"]["probes"] = []
        before_access(s, bends=True)
        d["bend_search"]["pruned_by_prefix"] = 1
        with self.assertRaises(ValueError):
            before_access(s, bends=True)

    def test_invalid_counts(self):
        for change in [
            {"checks": -1}, {"checks": 48.0}, {"checks": True},
            {"pruned_by_prefix": 0}, {"pruned_by_prefix": -1},
            {"pruned_by_prefix": True}, {"pruned_by_prefix": 7.0},
            {"pruned_by_prefix": 5 * 3968},  # more than five anchors can visit
            {"checks": 49},  # total now lacks a straight check
            {"checks": 40},  # all shorter offsets, but no charged or clipped hit
            {"checks": 1, "pruned_by_prefix": 47},  # first seed sweep never paid
        ]:
            with self.subTest(change=change):
                s = coupon()
                s["dft"]["bend_search"].update(change)
                with self.assertRaises(ValueError):
                    before_access(s, bends=True)
        for key, value in [("checks", 533.0), ("budget", 540.0), ("checks", 541)]:
            s = coupon()
            s["dft"][key] = value
            with self.assertRaises(ValueError):
                before_access(s, bends=True)


class BypassPaths(unittest.TestCase):
    def test_branch_must_join_at_explicit_endpoints(self):
        from ether_erc import input_bound

        a, b = (0, 0, 1), (1000, 0, 1)
        limits = dict(center_um=1000, trace_um=1400)
        run = dict(lines=[[[0, 0], [1200, 0], 1], [[0, 0], [1000, 0], 2]])
        with self.assertRaises(ValueError):
            input_bound(run, limits, a, b)
        run["lines"].append([[1200, 0], [1000, 0], 1])
        self.assertEqual(input_bound(run, limits, a, b), 1400)
        for field in limits:
            with self.assertRaises(ValueError):
                input_bound(run, limits | {field: limits[field] - 1}, a, b)

    def test_per_edge_rounding_and_independent_lower_layer(self):
        from ether_erc import input_bound

        # Each diagonal is sqrt(2)*100. Rounding after summation gives
        # 283, but the actual integer graph charges 142 twice.
        limits = dict(center_um=200, trace_um=283)
        a, b = (0, 0, 1), (200, 0, 1)
        run = dict(lines=[[[0, 0], [100, 100], 1], [[100, 100], [200, 0], 1],
                          [[0, 0], [200, 0], 2]])
        with self.assertRaises(ValueError):
            input_bound(run, limits, a, b)
        self.assertEqual(input_bound(run, limits | {"trace_um": 284}, a, b), 284)


if __name__ == "__main__":
    unittest.main()
