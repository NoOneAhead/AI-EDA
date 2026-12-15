"""Controls for the return-path support calculation and static-failure precedence."""

from copy import deepcopy
from pathlib import Path
import json
import unittest

from bias_return_054 import support
from mcu_io_053 import grade


class SignedTest(unittest.TestCase):
    def test_coupled_input_and_return(self):
        pairs = [
            ("a", "z"),
            ("g", "h"),
            ("input", "U.1"),
            ("input", "U.3"),
            ("zero", "U.2"),
        ]
        rows = [
            dict(
                net="rail",
                source=["a", "g"],
                feed=["z"],
                returns=["h"],
                current_a=0.002,
            )
        ]

        def solve(v):
            return support(v, pairs, rows, {"U": "rail"}, ["input", "zero"])

        # The 2 mA rail also traverses IN. The extra IG and IEN terms
        # traverse IN and EN on independent intervals.
        self.assertEqual(solve([2.0, -1.0, -1.0, 0.0, 0.0]), [-2.0, 0.0])
        self.assertEqual(solve([-2.0, 1.0, 1.0, 0.0, 0.0]), [0.0, 2.0])
        self.assertEqual(solve([0.0, 0.0, 0.0, 2.0, 0.0]), [0.0, 0.0005])
        with self.assertRaises(ValueError):
            solve([1.0, 0.0, float("nan"), 2.0, 0.0])
        rows[0]["current_a"] = -1.0
        with self.assertRaises(ValueError):
            solve([1.0, 0.0, 0.0, 2.0, 0.0])

    def test_unknown_must_not_mask_a_hard_failure(self):
        r = json.loads(Path("output/v0.53.0/project53/audit/mcu_io.json").read_bytes())
        c, p = r["contacts"], r["ports"]
        self.assertEqual(grade(c, p), "UNKNOWN")
        altered = deepcopy(c)
        altered["states"][0]["bias_copper_pressure"]["supply_voltage_screen"] = False
        self.assertEqual(grade(altered, p), "FAIL")
        c["unresolved"] = []
        p["unresolved"] = []
        self.assertEqual(grade(c, p), "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
