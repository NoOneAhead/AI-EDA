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


class ArchiveBinding(unittest.TestCase):
    def test_parser_rejection_is_specific_to_release(self):
        from contract_053 import verify_report

        old = read("output/v0.71.0/project71/contract.json")
        live = {k: v for k, v in old.items() if k != "rejections"}
        recent = deepcopy(old)
        recent["rejections"]["coordinates"] += ", `diagnostic`"
        for generation, expected, wrong in [(71, old, recent), (72, recent, old)]:
            self.assertIs(verify_report(live, expected, generation=generation), live)
            with self.assertRaisesRegex(ValueError, "negative control"):
                verify_report(live, wrong, generation=generation)
            forged = deepcopy(expected)
            forged["rejections"]["coordinates"] += ", `board`"
            with self.assertRaisesRegex(ValueError, "negative control"):
                verify_report(live, forged, generation=generation)

    def test_capture_matrix_and_wire_exponents(self):
        import hashlib
        import capture_heat
        from carrier_physical_061 import canonical

        obj = {"x": 1e-5, "label": "1e-05", "y": 2e-7}
        archived = b'{"label":"1e-05","x":1e-05,"y":2e-07}'
        wire = b'{"label":"1e-05","x":0.00001,"y":2e-7}'
        self.assertEqual(capture_heat.canonical(obj), hashlib.sha256(archived).hexdigest())
        self.assertEqual(canonical(obj), hashlib.sha256(wire).hexdigest())

    def test_edited_converter_uses_structured_mode(self):
        import general_fab_061

        root = Path("output/development/transactions/3")
        child = root / "branch/cold"
        self.assertIsInstance(read(child / "source.json")["mode"], dict)
        parent = read(root / "cold/initial/package/receipt.json")
        r = general_fab_061.audit(child, mutate=False, parent=parent, require_pressure=True)
        for check in (r["geometry_drc"], r["cam"], *r["checks"].values()):
            self.assertEqual(check["status"], PASS, check)

    def test_archived_cli_keeps_original_output_argument(self):
        from pathlib import PureWindowsPath
        from peer_061 import recorded_action, fabrication_action

        name = "project72/peers/11/compact/package"
        source = PureWindowsPath("build/s72pre/results") / name
        archive = PureWindowsPath("output/v0.72.0") / name
        original = {"cli_output": str(source)}
        self.assertEqual(recorded_action(archive, original), fabrication_action(source))
        self.assertEqual(recorded_action(source, {}), fabrication_action(source))
        for bad in (str(source).replace("11", "15"), "../" + name, "package"):
            with self.assertRaisesRegex(ValueError, "different archived CLI target"):
                recorded_action(archive, {"cli_output": bad})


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

    def test_corner_requires_the_registered_ep_and_proposal(self):
        from peer_origin_061 import usb_corners

        ep = {"pin": 7, "chamfer": "upper_left", "chamfer_um": 200}
        book = {"parts": {"bridge": {"ep": ep}}}
        lands = {"thermal": {}, "edge": {}}
        part = dict(id="A", mpn="bridge", package=dict(sites=[["7", "thermal"]], lands=lands))
        design = {"board": {"parts": [part]}}
        launch = {}

        def audit():
            usb_corners({"design_spec": {"launch": launch}}, design, book, "bridge")

        audit()
        launch["ep_corners"] = True
        with self.assertRaisesRegex(ValueError, "USB corner"):
            audit()
        lands["thermal"]["chamfer_um"] = [-200, 200]
        audit()
        for target, value in (("thermal", [200, 200]), ("thermal", [-201, 200]), ("edge", [-200, 200])):
            with patch.dict(lands[target], chamfer_um=value), self.assertRaisesRegex(ValueError, "USB corner"):
                audit()
        launch.clear()
        with self.assertRaisesRegex(ValueError, "USB corner"):
            audit()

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
            with self.assertRaisesRegex(ValueError, "peer runs"):
                verify_schedule(root, 63, new)
            for gen, batch in (
                (61, old), (61, new), (62, old), (62, {**new, "2": ""}),
                (62, {**new, "6": None}),
            ):
                with self.assertRaisesRegex(ValueError, "peer runs"):
                    verify_schedule(root, gen, batch)
            (root / "peers/5").mkdir()
            usb = {**new, "5": "c" * 64}
            full = {**usb, "3": "d" * 64}
            for missing in (usb, full):
                with self.assertRaisesRegex(ValueError, "peer runs"):
                    verify_schedule(root, 63, missing)
            (root / "peers/3").mkdir()
            self.assertEqual(verify_schedule(root, 63, full), set(full))
            for generation, batch in ((63, usb), (62, usb), (62, full)):
                with self.assertRaisesRegex(ValueError, "peer runs"):
                    verify_schedule(root, generation, batch)

    def test_cold_peer_and_default_scopes_do_not_double_count(self):
        import peer_061 as peer
        from cold_052 import request

        for gen, peers in ((61, (1,)), (62, (1, 6)), (63, (1, 6, 5, 3)), (64, (1, 6, 5, 3, 4)),
                           (65, (1, 6, 5, 3, 4, 9, 12)), (66, (1, 6, 5, 3, 4, 9, 12, 15, 11))):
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

    def test_compact_route_binds_even_omitted_failures(self):
        from peer_061 import route_summary
        c=dict(nets=4,physical_open=["A"],physical_connected=3,open=["A","B","C"],connected=1,
               length_failed=2,length_checked=3,length_not_checked=1,length_rules=4,
               failed_pair_index_delta_um=[[1,10.0],[2,15.0]])
        summary=route_summary(c)
        self.assertEqual(summary["issues"]["worst_pair_index_delta_um"],[2,15.0])
        for patch in (dict(open=["A","B","D"]),dict(failed_pair_index_delta_um=[[1,9.0],[2,15.0]])):
            self.assertNotEqual(summary["issues"]["sha256"],route_summary(c|patch)["issues"]["sha256"])
        for patch in (dict(connected=True),dict(open=["A","B"]),dict(physical_open=["D"]),
                      dict(length_rules=3), dict(failed_pair_index_delta_um=[[1,10.0],[1,15.0]])):
            with self.assertRaises(ValueError):
                route_summary(c|patch)

    def test_blocked_route_is_not_a_receipt(self):
        from peer_061 import blocked_record, check_blocked_compact

        r = dict(clock={}, strict_length_rules=True, hard_failures=["corner"])
        brief = dict(engine="solver", ok=False, written=False, previous=0, attempts=None,
                     measured=False, qualified=False, production=False, elapsed_us=10,
                     route_screen=r, status="blocked", reason="constraint", holds=["corner"])
        detail = dict(brief, attempts=[], design=dict(
            holds=["corner"], hard_failures=["corner"], strict_length_rules=True,
            ok=False, qualified=False, measured=False, screen={"clock":{}}))
        sample = blocked_record(detail,detail=True,max_us=20)
        first = dict(detail, design=dict(detail["design"], solution={"via": [2, 3], "cost": 8}))
        self.assertEqual(sample, blocked_record(
            dict(first, elapsed_us=15), detail=True, max_us=20, prior=first))
        for change in ({"via": [2, 4], "cost": 8}, {"via": [2, 3], "cost": 7}):
            other = dict(detail, design=dict(detail["design"], solution=change))
            with self.assertRaisesRegex(ValueError, "blocked design drift"):
                blocked_record(other, detail=True, max_us=20, prior=first)
        proof = dict(status=FAIL, revision=None, failure=[
            dict(run=k,reason="constraint",diagnostic=sample) for k in ("initial","repeat")])
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"package"
            check_blocked_compact(proof,dict(brief,elapsed_us=15),out,20)
            for bad in (dict(brief,ok=0), dict(brief,elapsed_us=True), dict(brief,holds=[]),
                        dict(brief,write=False), dict(brief,attempts=[]), dict(brief,qualified=True),
                        dict(brief,route_screen=dict(r,strict_length_rules=False)), detail):
                with self.assertRaises(ValueError):
                    check_blocked_compact(proof,bad,out,20)
            for bad in (dict(proof,status=PASS),dict(proof,revision="r"),dict(proof,failure=proof["failure"][:1])):
                with self.assertRaises(ValueError):
                    check_blocked_compact(bad,brief,out,20)
            out.mkdir()
            with self.assertRaises(ValueError):
                check_blocked_compact(proof,brief,out,20)

    def test_cost_from_another_public_run_is_rejected(self):
        from acceptance_stages import project_costs

        with self.assertRaisesRegex(ValueError, "mixed project cost"):
            project_costs({"6": Path(".")}, lambda _: dict(project=1, runs=[{}, {}]))

    def test_predeclared_edit_scope_never_swallows_an_attempt(self):
        from peer_061 import edit_gap, needs_edit
        from peer_controls_061 import rejection_plan

        origin = dict(family="usb_uart", engineering_hold=None)
        self.assertEqual(edit_gap(origin), UNSUPPORTED)
        with self.assertRaisesRegex(ValueError, "undeclared edit"):
            edit_gap(dict(origin, family="future"))
        with TemporaryDirectory() as scratch:
            path = Path(scratch)
            self.assertFalse(needs_edit(path, origin))
            for family in ("analog_capture", "can485_design"):
                self.assertTrue(needs_edit(path, dict(origin, family=family)))
            held = dict(origin, family="can485_design", engineering_hold={"holds": ["upstream"]})
            self.assertEqual(edit_gap(held), UNKNOWN)
            for name in ("edit.json", "branch"):
                item = path / name
                item.touch()
                with self.assertRaisesRegex(ValueError, "unreported edit"):
                    needs_edit(path, origin)
                with self.assertRaisesRegex(ValueError, "under hold"):
                    needs_edit(path, held)
                item.unlink()
        usage = dict(input_tokens=None, output_tokens=None)
        self.assertIn("unreported_edit", rejection_plan({}, usage, family="usb_uart"))
        for name in ("edit", "thermal", "transfer"):
            with self.assertRaisesRegex(ValueError, "unexpected external"):
                rejection_plan({name:"sha"}, usage, family="usb_uart")

    def test_precision_capability_requires_unambiguous_compiled_input(self):
        from peer_origin_061 import electrical_model
        from peer_controls_061 import rejection_plan
        from peer_061 import needs_edit

        common = dict(op="analog_capture", layers=4, size_um=[70000, 50000],
                      ambient_c=[0, 45], channels=3, input_tolerance=0.05, input_v=[0, 2],
                      logic_v=3.3, min_bits=18, rate_hz=50, source_ohm=100, supply_v=5)
        spec = dict(common, max_input_error_mv=3, max_reference_pp_mv=1)

        def classify(base, chosen=None):
            return electrical_model(dict(engine=base["op"], base_spec=base,
                                         design_spec=base if chosen is None else chosen))

        self.assertEqual(classify(dict(common, max_dc_fraction=0.01)), "analog_capture")
        self.assertEqual(classify(spec), "precision")
        for change in (
            dict(max_dc_fraction=0.01), dict(max_input_error_mv=True),
            dict(max_reference_pp_mv=None), dict(max_input_error_mv=-1),
            dict(portfolio={}), dict(op="precision"),
        ):
            with self.assertRaisesRegex(ValueError, "precision"):
                classify(spec | change)
        for changed in (dict(front_end={}), dict(rate_hz=1), dict(source_ohm=10)):
            with self.assertRaisesRegex(ValueError, "precision"):
                classify(spec, spec | changed)
        usage = dict(input_tokens=None, output_tokens=None)
        self.assertIn("stale_precision_copper", rejection_plan({}, usage, family=classify(spec)))
        for name in ("edit", "thermal", "transfer"):
            with self.assertRaisesRegex(ValueError, "unexpected external"):
                rejection_plan({name: "sha"}, usage, family=classify(spec))
        with TemporaryDirectory() as tmp:
            item = dict(family=classify(spec), engineering_hold=None)
            self.assertFalse(needs_edit(Path(tmp), item))
            (Path(tmp) / "branch").mkdir()
            with self.assertRaisesRegex(ValueError, "unreported edit"):
                needs_edit(Path(tmp), item)

    def test_precision_formal_dispatch_never_exposes_the_internal_proposal(self):
        import peer_061 as peer
        from cold_052 import request

        generation = 63
        planned = (1, 6, 5, 3)
        q = request(3, read(peer.PUBLIC))
        self.assertEqual(set(q), {"op", "common", "brief", "detail"})
        self.assertEqual(set(q["brief"]), {"op", "text", "size_mm", "layers", "stage"})
        with (
            patch.object(peer, "generate_peer") as cold,
            patch.object(peer, "measure_project") as compact,
        ):
            root = Path("project")
            peer.generate(root, "exe", generation=generation)
            self.assertEqual([c.args[1] for c in cold.call_args_list], list(planned))
            self.assertEqual([c.args[0] for c in compact.call_args_list],
                             [root] + [root / "peers" / str(n) for n in planned])
        self.assertEqual(peer.registered(generation), planned)

    def test_precision_trace_keeps_failed_orientations_and_probe_copper(self):
        from peer_origin_061 import precision_trace
        previous = [{"error": "placement"}, {"ok": False, "open": ["s"]}]
        trial = dict(ok=True, connected=1, expanded=8, missing=[])
        access = dict(ok=True, key="k", fixture={"pin":1}, contacts=["a"], open=[], missing=[])
        routes = [{"net": "s"}]
        sol = dict(ok=True, dft=access, open=[], connected=1, expanded=8, routes=routes, board="b")
        state = dict(solution=sol, key="k", fixture=access["fixture"], connected=1, open=[],
                     attempts=3, geometry_ok=True, dft_missing=[], trials=[*previous, trial], package_revisions={})
        index = dict(earlier_attempts=previous, evidence_gaps=[
            "full_temperature_input_error", "reference_ripple", "host_loading", "thermal_contact"])
        final = dict(key="k", fixture=access["fixture"], contacts=["a"],
                     board="b", routes=routes, package_revisions={})
        precision_trace(index, state, final)
        for changed in ([], previous[1:], previous[::-1], [*previous, trial]):
            with self.assertRaisesRegex(ValueError, "history"):
                precision_trace(dict(index, earlier_attempts=changed), state, final)
        for change in ({"contacts": []}, {"routes": [{"net": "other"}]}, {"key": "earlier"}):
            with self.assertRaisesRegex(ValueError, "candidate"):
                precision_trace(index, state, final | change)

    def test_unsupported_transaction_only_blocks_full_offline_contract(self):
        from contract_051 import GROUPS
        rows = {k: dict(status=PASS) for group in GROUPS.values() for k in group}
        rows["M12"]["status"] = UNSUPPORTED
        self.assertEqual(levels(rows, PASS, PASS), dict(L1=PASS,L2=PASS,L3=PASS,L4=UNSUPPORTED))
        for key in ("M09","M10","M11","M14"):
            for state in (UNKNOWN,FAIL):
                trial = rows | {key:dict(status=state)}
                self.assertEqual(levels(trial,PASS,PASS)["L3"], state)
                if state == FAIL:
                    self.assertEqual(levels(trial,PASS,PASS)["L4"], FAIL)
        self.assertEqual(levels(rows,PASS,FAIL)["L3"], FAIL)

    def test_missing_or_failed_supported_edit_cannot_be_downgraded(self):
        from peer_061 import score

        def m12(family, edit=None, held=None):
            part = dict(status=PASS, mpn="test", violations=[], requires=[])
            app = dict(components={"X":part}, failed=[], missing=[], status=PASS)
            clear = dict(status=PASS, failures=[], gaps=[])
            proof = score(
                dict(X="test"),
                dict(family=family, engineering_hold=held, revision="r", consistent=True, within=True),
                dict(application=app, status=PASS, erc=True, m14=clear),
                dict(l2=clear, connected=True, geometry_drc=clear, cam=clear,
                     checks=dict.fromkeys(("M09","M10","M11"),clear)),
                clear,
                edit,
            )
            return proof["records"]["M12"]["status"]

        transaction = dict(parent="r", child="c", transport=dict(restored="r", edited="c"),
                           changed=True, unchanged=1)
        self.assertEqual(m12("analog_capture", transaction), PASS)
        self.assertEqual(m12("can485_design", held={"holds":["upstream"]}), UNKNOWN)
        self.assertEqual(m12("usb_uart"), UNSUPPORTED)
        self.assertEqual(m12("precision"), UNSUPPORTED)
        self.assertEqual(m12("precision", held={"holds":["upstream"]}), UNSUPPORTED)
        for family in ("analog_capture","can485_design"):
            with self.assertRaisesRegex(ValueError,"capability"):
                m12(family)
            with self.assertRaisesRegex(ValueError,"edit does not match"):
                m12(family, dict(transaction, transport=dict(restored="c", edited="c")))
        with self.assertRaisesRegex(ValueError,"capability"):
            m12("usb_uart", transaction)
        with self.assertRaisesRegex(ValueError,"capability"):
            m12("precision", transaction)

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

    def test_reopen_binds_copper_when_board_key_does_not_change(self):
        from peer_061 import check_reopen

        with TemporaryDirectory() as directory:
            base = Path(directory)
            pkg = base / "package"
            exe = base / "dummy"
            exe.write_bytes(b"offline test")
            design = dict(key="board", board={"parts": []}, routes=[{"net": "n"}],
                          fixture={}, contacts=[], open=[])
            save(pkg / "design.json", design)
            report = dict(receipt="receipt", manifest="manifest", revision="rev")
            reply = dict(board=design["key"], candidate=design, holds=["upstream"],
                         ok=False, artifact={"status": "blocked"},
                         measured=False, production=False, qualified=False)

            def replay(version, program=None):
                return check_reopen(base, pkg, design, report, sha(exe), program, version)

            with patch("peer_061.run", return_value=reply):
                evidence = replay(64, exe)
            self.assertEqual(replay(64), evidence)
            for key in ("routes", "contacts", "fixture"):
                stale = deepcopy(reply)
                stale["candidate"][key] = [{"other": "path"}]
                with self.subTest(key), patch("peer_061.run", return_value=stale):
                    with self.assertRaisesRegex(ValueError, "stale recheck copper"):
                        replay(64, exe)
                self.assertEqual(replay(64), evidence)
            for key in evidence["binding"]:
                changed = deepcopy(evidence)
                changed["binding"][key] = "0" * 64
                save(base / "recheck.json", changed)
                with self.subTest(key), self.assertRaisesRegex(ValueError, "stale recheck copper"):
                    replay(64)
            del evidence["binding"]
            save(base / "recheck.json", evidence)
            self.assertEqual(replay(63), evidence)
            with self.assertRaisesRegex(ValueError, "stale recheck copper"):
                replay(64)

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
            save(pkg / "receipt.json", dict(power=dict(ok=True), entries={}))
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

                # The manifest binds the extra reopen challenges even if the
                # archived reviewer dropped them and refreshed its digests.
                idx = read(pkg / "receipt.json")
                idx.update(entries={"BOM-accessories.csv": "hash"}, books={})
                save(pkg / "receipt.json", idx)
                example["reopen"]["receipt"] = sha(pkg / "receipt.json")
                with patch("usb_panel.reopen", return_value={"deleted": "E_USB cable missing"}) as panel:
                    with self.assertRaisesRegex(ValueError, "peer controls"):
                        verify_controls(base, example, facts, {}, usage)
                    panel.assert_called_once_with(read(pkg / "design.json"), idx["books"])
                    example["reopen"]["accessory"] = panel.return_value
                    verify_controls(base, example, facts, {}, usage)


if __name__ == "__main__":
    unittest.main()
