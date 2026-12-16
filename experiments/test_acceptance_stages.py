"""Synthetic gate boundaries and a read-only replay of the last pre-policy archive."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from acceptance_stages import (
    assess,
    brief,
    levels,
    replay_cli_cost,
    structure,
    summarize,
    totals,
)
from common_024 import enc, read, save, sha
from contract_051 import FAIL, PASS, UNKNOWN, UNSUPPORTED

PROJECT = Path("output/v0.59.0/project59")


class ReplayCLI(unittest.TestCase):
    def setUp(self):
        # The 0.60 archive predates CLI capture. Build a wire fixture only in
        # memory from its committed edit, without assigning costs to that run.
        branch = Path("output/v0.60.0/project60/branch")
        self.receipt = read(branch / "cold/receipt.json")
        self.recipe = read(branch / "replay.json")
        self.edit = read(branch / "summary.json")["updated"]
        self.reply = {
            k: self.edit[k]
            for k in (
                "board",
                "source_key",
                "engine",
                "revision",
                "depth",
                "scope",
                "manifest_sha256",
                "schematic_sha256",
                "ok",
                "production",
                "qualified",
                "measured",
            )
        }
        self.reply.update(status="replayed", written=True)

    def audit(self, reply):
        wire = [enc(self.recipe).decode(), enc(reply).decode() + "\n"]
        return replay_cli_cost(
            dict(updated=self.edit, replay_cli=wire), self.recipe, self.receipt
        )

    def test_binds_replay_before_counting(self):
        with patch("wire_guard_060.offline", return_value=None):
            cost = self.audit(self.reply)
        self.assertEqual(cost["request_bytes"], len(enc(self.recipe)))
        self.assertEqual(cost["reply_bytes"], len(enc(self.reply)) + 1)
        self.assertIsNone(cost["input_tokens"])
        self.assertIsNone(cost["output_tokens"])
        for k in self.reply:
            original = self.reply[k]
            wrong = int(original) if type(original) is bool else "foreign"
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.audit(dict(self.reply, **{k: wrong}))
        for k in ("production", "qualified", "measured"):
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.audit(dict(self.reply, **{k: True}))

    def test_two_matching_messages_cannot_replace_cold_manifest(self):
        self.edit["manifest_sha256"] = self.reply["manifest_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "branch metadata"):
            self.audit(self.reply)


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

    def test_pre_peer_060_preserves_unassessed_and_costs(self):
        project = Path("output/v0.60.0/project60")
        report = assess(project, read(project.parent / "validation.json"))
        self.assertEqual(report["passed"], dict(L1=1, L2=1, L3=1, L4=0))
        self.assertEqual(report["total"], 10)
        self.assertEqual(len(report["unassessed"]), 9)
        self.assertEqual(report["official_counts"][FAIL], 6)
        self.assertIsNone(report["interface_cost"]["hardware_project_cli_default"])
        self.assertEqual(
            report["interface_cost"]["hardware_project_cli_detail"]["output_tokens"],
            sum(
                r["usage"]["output_tokens"]
                for r in read(project / "cold/cold.json")["runs"]
            ),
        )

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

    def test_unassessed_public_row_cannot_be_resigned(self):
        from public_matrix_052 import public_summary
        from hashlib import sha256

        for case in ("6", "5"):
            with self.subTest(case=case):
                index = deepcopy(self.index)
                public = deepcopy(self.public)
                public["results"][case]["status"] = PASS
                public["counts"][FAIL] -= 1
                public["counts"][PASS] += 1
                public["passed"] += 1
                public["changed"][case] = [FAIL, PASS]
                index["current_public"] = public_summary(public)
                forged = sha256(enc(public)).hexdigest()
                index["files"]["results/current_public.json"] = forged
                path = PROJECT.parent / "current_public.json"
                with (
                    patch("acceptance_stages.sha", side_effect=lambda p: forged if p == path else sha(p)),
                    patch("acceptance_stages.read", side_effect=lambda p: public if p == path else read(p)),
                    self.assertRaisesRegex(ValueError, "unverified public changes"),
                ):
                    assess(PROJECT, index)

    def test_edited_revision_binds_library_and_copper(self):
        from contract_051 import replay
        from shutil import copytree

        package = PROJECT / "cold/initial/package"
        branch = PROJECT / "branch"
        inputs = (
            read(package / "receipt.json"),
            read(package / "design.json"),
            self.public["engine"],
            read("library/hdi/index.json")["entries"]
            | read("library/hdi/parts23.json"),
        )
        replay(branch, *inputs)
        with TemporaryDirectory() as tmp:
            current = Path(tmp) / "branch"
            copytree(branch, current)
            for key in ("physical_revision", "library_sha256"):
                child = read(branch / "cold/receipt.json")
                child[key] = "0" * 64
                save(current / "cold/receipt.json", child)
                with self.assertRaisesRegex(
                    ValueError, "invalid physical or edit revision"
                ):
                    replay(current, *inputs)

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


class PeerEvidence(unittest.TestCase):
    """Synthetic evidence boundaries only. No design or manufacturing verdict."""

    def test_archived_schedules_do_not_follow_newer_runs(self):
        from peer_061 import registered, verify_schedule

        with TemporaryDirectory() as folder:
            root = Path(folder)
            for gen in (59, 60):
                self.assertEqual(registered(gen), ())
                self.assertEqual(verify_schedule(root, gen, None), set())
            (root / "peers/1").mkdir(parents=True)
            old = {"1": "a" * 64}
            new = {**old, "6": "b" * 64}
            self.assertEqual(verify_schedule(root, 61, old), {"1"})
            for missing in (None, old, new):
                with self.assertRaisesRegex(ValueError, "peer runs"):
                    verify_schedule(root, 62, missing)
            (root / "peers/6").mkdir()
            self.assertEqual(verify_schedule(root, 62, new), set(new))
            for gen, batch in (
                (61, old), (61, new), (62, old), (62, {**new, "2": ""}),
                (62, {**new, "6": None}),
            ):
                with self.assertRaisesRegex(ValueError, "peer runs"):
                    verify_schedule(root, gen, batch)

    def test_cold_peer_and_default_scopes_do_not_double_count(self):
        import peer_061 as peer
        from cold_052 import request

        for gen, peers in ((61, (1,)), (62, (1, 6))):
            root = Path("project" + str(gen))
            paths = {n: root / "peers" / str(n) for n in peers}
            expected = {root: request(2, read(peer.PUBLIC))}
            expected.update({p: request(n, read(peer.PUBLIC)) for n, p in paths.items()})

            def load(path):
                if path.name == "cold.json":
                    return dict(runs=[dict(written=False)])
                return deepcopy(expected[path.parents[2]])

            with (
                patch.object(peer.cold_052, "run") as cold,
                patch.object(peer.cold_052, "cold") as default,
                patch.object(peer, "sha", return_value="test"),
                patch.object(peer, "read", side_effect=load),
                patch.object(peer, "assess", return_value=dict(failure=["test"])),
            ):
                peer.generate(root, "exe", generation=gen)
            self.assertEqual(
                [c.args for c in cold.call_args_list],
                [(n, "exe", paths[n] / "cold") for n in peers],
            )
            for q in expected.values():
                q.pop("detail")
            self.assertEqual(
                [c.args for c in default.call_args_list],
                [("exe", q, p / "compact") for p, q in expected.items()],
            )

    def test_cost_from_another_public_run_is_rejected(self):
        from acceptance_stages import project_costs

        with self.assertRaisesRegex(ValueError, "mixed project cost"):
            project_costs({"6": Path(".")}, lambda _: dict(project=1, runs=[{}, {}]))

    def test_heat_controls_follow_the_verified_evidence(self):
        from peer_controls_061 import rejection_plan

        usage = dict(input_tokens=None, output_tokens=None)
        adc = rejection_plan(dict(thermal="x"), usage)
        bus = rejection_plan(dict(transfer="x", recheck="y"), usage)
        self.assertIn("different_rise", adc)
        self.assertNotIn("different_rise", bus)
        self.assertTrue(
            {"hold_cleared", "hidden_transfer_case", "double_count", "false_screen"}
            <= bus.keys()
        )
        for files in ({}, dict(thermal="x", transfer="x")):
            with self.assertRaisesRegex(ValueError, "ambiguous thermal"):
                rejection_plan(files, usage)

    def test_inventory_includes_unlisted_manufacturing_files(self):
        from peer_origin_061 import inventory

        with TemporaryDirectory() as directory:
            package = Path(directory)
            save(package / "receipt.json", {})
            save(package / "cam/manifest.json", {})
            entries = {"cam/manifest.json": sha(package / "cam/manifest.json")}
            self.assertEqual(inventory(package), entries)
            (package / "cam/stale.gbr").write_bytes(b"extra artwork")
            self.assertNotEqual(inventory(package), entries)

    def test_reopening_held_design_cannot_clear_power_failure(self):
        from peer_controls_061 import reopen_plan

        with TemporaryDirectory() as directory:
            package = Path(directory)
            save(package / "design.json", dict(schematic={}, physical={}, board={}))
            save(package / "review.json", dict(candidate={}))
            idx = dict(
                engineering_hold={"holds": ["power_or_thermal"]}, power=dict(ok=False)
            )
            cases = {tag: row for tag, _, row in reopen_plan(package, idx)}
            self.assertEqual(
                set(cases), {"direct", "candidate", "solution", "result", "status"}
            )
            for tag, row in cases.items():
                self.assertIs(row["held"], True)
                self.assertEqual(row["artifact"], "blocked")
                expected = ["upstream"]
                if tag in ("direct", "status"):
                    expected.append("power_or_thermal")
                self.assertEqual(row["holds"], expected)

    def test_controls_require_complete_diagnostics_and_actual_hold_state(self):
        from peer_controls_061 import rejection_plan, verify_controls

        with TemporaryDirectory() as directory:
            base = Path(directory)
            pkg = base / "cold/initial/package"
            usage = dict(input_tokens=None, output_tokens=None)
            facts = dict(engine="engine", revision="rev", files={"edit": "sha", "thermal": "hash"})
            save(base / "contract.json", facts)
            save(pkg / "design.json", dict(schematic={}, physical={}))
            save(pkg / "review.json", dict(candidate={}))
            save(pkg / "receipt.json", dict(power=dict(ok=True)))
            held = dict(held=True, artifact="blocked", holds=["upstream"])
            direct = dict(held=False, artifact="exact", holds=[])
            example = dict(
                revision=facts["revision"],
                contract_sha256=sha(base / "contract.json"),
                explicit_conflict=FAIL,
                rejected=rejection_plan(facts["files"], usage),
                reopen=dict(
                    engine=facts["engine"],
                    receipt=sha(pkg / "receipt.json"),
                    cases=dict(direct=direct, candidate=held, failed_screen=held),
                ),
                factory={"test": "specific refusal"},
            )
            # Isolate archive binding from the separate live artwork fault tests.
            with patch(
                "test_general_fab_061.run",
                return_value=dict(additional_controls=example["factory"]),
            ):
                verify_controls(base, example, facts, {}, usage)
                for path, replacement in (
                    (("revision",), "other"),
                    (("factory",), {"test": "foreign diagnosis"}),
                    (("rejected",), {}),
                    (("rejected", "wrong_rollback"), "accepted"),
                    (("reopen", "cases"), {}),
                    (("reopen", "cases", "candidate"), direct),
                    (("reopen", "cases", "failed_screen", "held"), 1),
                ):
                    bad = deepcopy(example)
                    item = bad
                    for key in path[:-1]:
                        item = item[key]
                    item[path[-1]] = replacement
                    with (
                        self.subTest(path=path),
                        self.assertRaisesRegex(ValueError, "peer controls"),
                    ):
                        verify_controls(base, bad, facts, {}, usage)


if __name__ == "__main__":
    unittest.main()
