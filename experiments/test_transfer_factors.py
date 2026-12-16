"""Scoped LU reuse may save a factorization but never a solve or a check."""

from concurrent.futures import ThreadPoolExecutor
import os
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import supply_review_052 as rail
import numpy as np
from scipy.sparse import eye
import scipy.sparse.linalg as la


def circuit(*pins):
    graph = dict(nodes=132, ports={"a": 0, "b": 64, "c": 131},
                 conductance_s=[[i, i + 1, 1 + i % 5 / 10] for i in range(131)])
    return {"conductors": {"P": graph}}, [dict(source=["a", None], feed=pins, returns=[])]


class ScopedFactors(unittest.TestCase):
    def setUp(self):
        self.a = eye(131, format="csc")
        self.b = np.ones(131)
        self.pool = SimpleNamespace(threadpool_info=lambda: [{"num_threads": 1}])
        probe = patch.dict(sys.modules, {"threadpoolctl": self.pool})
        probe.start()
        self.addCleanup(probe.stop)

    def test_new_drive_and_rows(self):
        small, large = circuit("b"), circuit("c", "b")
        expected = rail.transfer(*large)
        with patch.object(la, "splu", wraps=la.splu) as calls:
            with rail.TransferFactors() as scope:
                rail.transfer(*small, factors=scope)
                got = rail.transfer(*large, factors=scope)
                self.assertEqual(calls.call_count, 1)
                self.assertFalse(scope.slots)
            self.assertEqual(got[0], expected[0])
            self.assertEqual(got[2], expected[2])
            for pin in expected[1]:
                np.testing.assert_array_equal(got[1][pin], expected[1][pin])
            with scope:
                rail.transfer(*small, factors=scope)
            self.assertEqual(calls.call_count, 2)
            self.assertFalse(scope.slots)

    def test_exact_matrix_and_settings(self):
        # Same carrier and dimensions, but either one ULP or a graph edge differs.
        for kind in ("value", "edge", "numpy", "pool"):
            with self.subTest(kind=kind), rail.TransferFactors() as scope, \
                    patch.object(la, "splu", wraps=la.splu) as calls:
                doc, banks = circuit("b")
                rail.transfer(doc, banks, factors=scope)
                edges = doc["conductors"]["P"]["conductance_s"]
                if kind == "value":
                    edges[0][2] = np.nextafter(1.0, 2.0)
                if kind == "edge":
                    edges.append([7, 29, 1.0])
                with np.errstate(**({"divide": "raise"} if kind == "numpy" else {})), \
                        patch.dict(os.environ, {"BLIS_NUM_THREADS": "01"} if kind == "pool" else {}):
                    rail.transfer(doc, banks, factors=scope)
                self.assertEqual(calls.call_count, 2)

    def test_solver_identity_and_storage(self):
        key = rail.TransferFactors.key
        a = self.a
        changed = a.copy()
        changed.indices = a.indices.astype(np.int64)
        self.assertNotEqual(key(a, la.splu), key(changed, la.splu))
        self.assertNotEqual(key(a, la.splu), key(a, object()))
        self.assertIsNone(key(a.tocsr(), la.splu))
        self.assertIsNone(key(eye(127, format="csc"), la.splu))
        changed.has_canonical_format = False
        self.assertIsNone(key(changed, la.splu))

    def test_no_setting_probe_falls_back(self):
        with patch.dict(sys.modules, {"threadpoolctl": None}), \
                patch.object(la, "splu", wraps=la.splu) as calls, rail.TransferFactors() as scope:
            for _ in range(2):
                rail.transfer(*circuit("b"), factors=scope)
                self.assertFalse(scope.slots)
            self.assertEqual(calls.call_count, 2)
        for missing in ([], [{}], [{"num_threads": None}]):
            self.pool.threadpool_info = lambda: missing
            self.assertIsNone(rail.TransferFactors.key(self.a, la.splu))
        with patch.object(self.pool, "threadpool_info", side_effect=OSError("probe unavailable")):
            self.assertIsNone(rail.TransferFactors.key(self.a, la.splu))

    def test_lib_settings_and_factor_limit(self):
        with patch.object(la, "splu", wraps=la.splu) as calls, rail.TransferFactors() as scope:
            scope.solve("P", self.a, self.b)
            self.pool.threadpool_info = lambda: [{"num_threads": 2}]
            scope.solve("P", self.a, self.b)
            self.assertEqual(calls.call_count, 2)
        large = SimpleNamespace(nnz=(1 << 22) + 1, solve=lambda v: v)
        with patch.object(la, "splu", return_value=large), rail.TransferFactors() as scope:
            scope.solve("P", self.a, self.b)
            self.assertFalse(scope.slots)

    def test_evict_before_allocation_and_cleanup_on_error(self):
        original = la.splu
        scope = rail.TransferFactors()
        sizes = []

        def checked(a):
            sizes.append(len(scope.slots))
            return original(a)

        with patch.object(la, "splu", checked), self.assertRaisesRegex(ValueError, "positive conductance"):
            with scope:
                for name in "ABCA":
                    scope.solve(name, self.a, self.b)
                doc, banks = circuit("b")
                doc["conductors"]["P"]["conductance_s"][0][2] = -1.0
                rail.transfer(doc, banks, factors=scope)
        self.assertEqual(sizes, [0, 1, 1, 1])
        self.assertFalse(scope.slots)
        with self.assertRaisesRegex(ValueError, "inactive"):
            scope.solve("A", self.a, self.b)

    def test_no_sharing(self):
        with rail.TransferFactors() as scope, ThreadPoolExecutor(1) as worker:
            scope.solve("P", self.a, self.b)
            with self.assertRaisesRegex(ValueError, "nested"):
                with scope:
                    self.fail("nested scope")
            with self.assertRaisesRegex(ValueError, "foreign"):
                worker.submit(scope.solve, "P", self.a, self.b).result()
            self.assertIn("P", scope.slots)

    def test_recheck_every_rhs(self):
        for fault, message in (("skew", "reciprocity"), ("offset", "sparse solve")):
            with self.subTest(fault=fault), rail.TransferFactors() as scope:
                data = circuit("b", "c") if fault == "skew" else circuit("b")
                rail.transfer(*data, factors=scope)
                key, lu = scope.slots["P"]

                class Fault:
                    def solve(self, rhs):
                        v = lu.solve(rhs)
                        if fault == "skew":
                            v[:, 0] *= 1 + 5e-8
                        else:
                            v[0, 0] += 1.0
                        return v

                scope.slots["P"] = key, Fault()
                with self.assertRaisesRegex(ValueError, message):
                    rail.transfer(*data, factors=scope)


if __name__ == "__main__":
    unittest.main()
