"""Synthetic gate boundaries and a read-only replay of the last pre-policy archive."""

from copy import deepcopy
from pathlib import Path
import unittest

from acceptance_stages import assess, brief, levels, structure, summarize, totals
from common_024 import enc, read
from contract_051 import FAIL, PASS, UNKNOWN, UNSUPPORTED

PROJECT = Path("output/v0.59.0/project59")


class Milestones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = read(PROJECT.parent / "validation.json")
        cls.public = read(PROJECT.parent / "current_public.json")
        cls.records = read(PROJECT / "contract.json")["records"]
        cls.electrical = read(PROJECT / "audit/electrical.json")["m02"]
        cls.fab = read(PROJECT / "audit/fabrication.json")

    def test_archive_preserves_denominator_and_unknowns(self):
        report = assess(PROJECT, self.index)
        self.assertEqual(report["passed"], dict(L1=1, L2=1, L3=1, L4=0))
        self.assertEqual(report["official_passed"], 0)
        self.assertEqual(report["total"], 10)
        self.assertEqual(len(report["unassessed"]), 9)
        self.assertEqual(report["official_counts"][FAIL], 6)
        self.assertEqual(report["projects"]["1"]["levels"]["L4"], FAIL)
        board = report["projects"]["2"]
        self.assertEqual(board["official"], UNKNOWN)
        self.assertEqual(len(board["open_items"]), 7)
        self.assertEqual(set(board["clarify"]), {"M02", "M03", "M07", "M08"})
        for key in ("blind", "production", "hardware", "certification"):
            self.assertIsNone(report[key])

    def test_brief_keeps_failures_and_separates_costs(self):
        report = assess(PROJECT, self.index)
        short = brief(report)
        states = {k: row["official"] for k, row in short["projects"].items()}
        self.assertEqual(
            states | short["unassessed"],
            {k: row["status"] for k, row in self.public["results"].items()},
        )
        self.assertEqual(short["projects"]["2"], report["projects"]["2"])
        self.assertLess(len(enc(short)), len(enc(report)))
        costs = short["interface_cost"]
        self.assertEqual(costs["hardware_brief_mcp"]["recorded_calls"], 10)
        self.assertEqual(costs["hardware_brief_mcp"]["reply_tokens"], 4146)
        self.assertEqual(costs["hardware_project_cli_detail"]["recorded_calls"], 2)
        self.assertEqual(costs["hardware_project_cli_detail"]["output_tokens"], 160464)
        self.assertIsNone(costs["hardware_project_cli_default"])

    def test_incomplete_cost_is_not_zero(self):
        for missing in (None, {}, {"tokens": -1}, {"tokens": True}):
            self.assertIsNone(totals([{"tokens": 2}, missing], "tokens")["tokens"])
        self.assertEqual(totals([{"tokens": 0}], "tokens")["tokens"], 0)

    def test_only_identifiable_rating_gaps_can_wait(self):
        record = deepcopy(self.records["M02"])
        app = record["evidence"]["application"]
        self.assertEqual(structure(record, self.electrical, self.fab), PASS)
        for state in (FAIL, UNSUPPORTED):
            self.assertEqual(
                structure(dict(record, status=state), self.electrical, self.fab), state
            )
        self.assertEqual(
            structure(record, dict(self.electrical, erc=False), self.fab), FAIL
        )
        self.assertEqual(
            structure(
                record, self.electrical, dict(self.fab, nominal_geometry_ok=False)
            ),
            FAIL,
        )
        app["missing"].pop()
        self.assertEqual(structure(record, self.electrical, self.fab), UNKNOWN)
        app["components"]["J1"]["violations"].append("overload")
        self.assertEqual(structure(record, self.electrical, self.fab), FAIL)

    def test_synthetic_complete_and_defective_cases(self):
        # Test aggregation only. Never substitute these states for real evidence.
        records = {k: dict(status=PASS) for k in self.records}
        self.assertEqual(list(levels(records, True, PASS).values()), [PASS] * 4)
        self.assertEqual(
            list(levels(records, False, PASS).values()), [PASS] + [FAIL] * 3
        )
        self.assertEqual(levels(records, True, UNKNOWN)["L4"], UNKNOWN)
        for key, first in (("M13", 1), ("M09", 3), ("M14", 3), ("M05", 4), ("M12", 4)):
            changed = {**records, key: dict(status=FAIL)}
            self.assertEqual(
                list(levels(changed, True, PASS).values()),
                [PASS] * (first - 1) + [FAIL] * (5 - first),
            )
        del records["M07"]
        with self.assertRaisesRegex(ValueError, "incomplete register"):
            levels(records, True, PASS)

    def test_synthetic_last_rating_closes_l4_only_after_review(self):
        records = {k: dict(status=PASS) for k in self.records}
        record = records["M02"] = deepcopy(self.records["M02"])
        app = record["evidence"]["application"]

        def grade():
            return levels(records, True, structure(record, self.electrical, self.fab))

        self.assertEqual(grade()["L4"], UNKNOWN)
        record["status"] = PASS
        self.assertEqual(grade()["L4"], UNKNOWN)
        app["missing"].clear()
        record["evidence"]["unresolved"].clear()
        for part in app["components"].values():
            part.update(status=PASS, requires=None, review_sha256="a" * 64)
        self.assertEqual(grade()["L4"], PASS)
        del app["components"]["J1"]
        self.assertEqual(grade()["L3"], UNKNOWN)

    def test_no_foreign_or_upgraded_public_result(self):
        with self.assertRaisesRegex(ValueError, "unregistered"):
            summarize(self.public, {"99": {}})
        with self.assertRaisesRegex(ValueError, "offline grade"):
            summarize(self.public, {"2": {"levels": {"L4": PASS}}})

    def test_tampered_manifest_and_cross_revision(self):
        for path in (
            "current_public.json",
            "project59/contract.json",
            "project59/audit/electrical.json",
        ):
            index = deepcopy(self.index)
            index["files"]["results/" + path] = "0" * 64
            with self.assertRaisesRegex(ValueError, "stale"):
                assess(PROJECT, index)
        index = deepcopy(self.index)
        index["autonomous_controller"]["revision"] = "other"
        with self.assertRaisesRegex(ValueError, "different public result"):
            assess(PROJECT, index)
        index = deepcopy(self.index)
        index["current_public"]["total"] -= 1
        with self.assertRaisesRegex(ValueError, "inconsistent public batch"):
            assess(PROJECT, index)


if __name__ == "__main__":
    unittest.main()
