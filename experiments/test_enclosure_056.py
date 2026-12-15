"""Guard inclusive endpoint checks against inward rounding."""

import math
import unittest
from clock_fitted_055 import enclosure


class Enclosure(unittest.TestCase):
    def test_singleton(self):
        target = 2500.0
        for error in [math.ulp(0.0), 1e-14, 1e-13]:
            self.assertEqual(
                enclosure(target, target, error),
                [math.nextafter(target, 0), math.nextafter(target, math.inf)],
            )

    def test_exact(self):
        self.assertEqual(enclosure(1, 1, 0.5), [0.5, 1.5])
        self.assertEqual(enclosure(-1, 1, 0), [-1.0, 1.0])

    def test_signed(self):
        lo, hi = enclosure(-1, -1, 1e-20)
        self.assertLess(lo, -1)
        self.assertGreater(hi, -1)


if __name__ == "__main__":
    unittest.main()
