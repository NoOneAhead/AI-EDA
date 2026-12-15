"""An elapsed-time change must never mask an engineering change."""

from copy import deepcopy
import unittest

from ablation_056 import split


class Legacy(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(
                cap=16,
                budget=8,
                nets=2,
                trials=[
                    dict(gate=12, open=["P"], expanded=8, search_us=10),
                    dict(gate=None, open=[], expanded=11, search_us=15),
                ],
            )
        ]

    def test_durations(self):
        other = deepcopy(self.rows)
        other[0]["trials"][1]["search_us"] = 3
        self.assertEqual(split(self.rows)[0], split(other)[0])
        self.assertEqual(split(other)[1], [10, 3])
        self.assertEqual(split(self.rows)[1], [10, 15])

    def test_missing_failures(self):
        other = deepcopy(self.rows)
        other[0]["trials"][0]["open"].clear()
        self.assertNotEqual(split(self.rows)[0], split(other)[0])

    def test_runtime_and_expansions(self):
        for k, v in [("expanded", 17), ("search_us", True), ("search_us", -1)]:
            other = deepcopy(self.rows)
            other[0]["trials"][1][k] = v
            with self.assertRaises(ValueError):
                split(other)


if __name__ == "__main__":
    unittest.main()
