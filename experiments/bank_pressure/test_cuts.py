from copy import deepcopy
import unittest

if __package__:
    from .verify_cut import ordering, verify
else:
    from verify_cut import ordering, verify


class ContactCut(unittest.TestCase):
    def setUp(self):
        self.g = dict(
            nodes=6,
            ports=dict(a=0, b=1, h=2, d1=3, d2=4),
            conductance_s=[[0, 1, 1], [0, 2, 2], [2, 3, 3], [2, 4, 5], [4, 5, 7]],
        )
        self.row = dict(
            proved=True,
            contacts=[
                dict(
                    proved=True,
                    source=p,
                    higher="h",
                    lower=["d1", "d2"],
                    node=2,
                    nodes=6,
                    upstream_nodes=2,
                    downstream_nodes=3,
                    downstream_components=2,
                    downstream_neighbors=2,
                    lower_bound_uv=0.0,
                )
                for p in ("a", "b")
            ],
        )

    def check(self, row):
        return verify(self.g, row, ["a", "b"], "h", ["d1", "d2"])

    def test_intersection(self):
        self.assertEqual(self.check(self.row), {"a": True, "b": True})
        self.row["contacts"].pop()
        with self.assertRaisesRegex(ValueError, "coverage"):
            self.check(self.row)

    def test_reject_one_contact_shortcut(self):
        self.g["conductance_s"][0] = [1, 3, 1]
        with self.assertRaisesRegex(ValueError, "modified|false"):
            self.check(self.row)
        self.row["contacts"][1]["proved"] = False
        self.row["contacts"][0].update(upstream_nodes=1, downstream_nodes=4)
        with self.assertRaisesRegex(ValueError, "intersection"):
            self.check(self.row)
        self.row["proved"] = False
        self.assertEqual(self.check(self.row), {"a": True, "b": False})

    def test_disconnected_precondition(self):
        self.g["conductance_s"].pop()
        with self.assertRaisesRegex(ValueError, "already disconnected"):
            self.check(self.row)

    def test_spoofed_witness(self):
        for k in (
            "downstream_components",
            "downstream_neighbors",
            "upper",
            "lower",
            "node",
            "nodes",
            "upstream_nodes",
            "downstream_nodes",
            "lower_bound_uv",
        ):
            bad = deepcopy(self.row)
            field = "higher" if k == "upper" else k
            bad["contacts"][0][field] = 123
            with self.assertRaisesRegex(ValueError, "modified"):
                self.check(bad)

    def test_order_from_references_not_prefix_only(self):
        audit = dict(
            supply_groups=dict(
                pairs={
                    "A": ["a", "ga"],
                    "I_1": ["p", "gp"],
                    "I_2": ["q", "gq"],
                    "I_OB": ["aux", "gx"],
                }
            ),
            source=dict(controller=dict(pin_feed_range_v={"A": ["I", 3.6]})),
        )
        self.assertEqual(ordering(audit), ("a", ["p", "q"]))
        audit["source"]["controller"]["pin_feed_range_v"]["A"][0] = "NONE"
        with self.assertRaisesRegex(ValueError, "reference"):
            ordering(audit)


if __name__ == "__main__":
    unittest.main()
