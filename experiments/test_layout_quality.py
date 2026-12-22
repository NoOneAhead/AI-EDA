"""Counterexamples for layout measurements, physical ports and top legend."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

import layout_quality as meter
import pcb_live


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "examples/composition/layout"
EXE = Path(os.environ.get("AIEDA_EXE", ROOT / "target/debug/aieda.exe")).resolve()


class Geometry(unittest.TestCase):
    def test_actual_center(self):
        part = dict(
            at=[3000, 4000],
            bottom=False,
            rot=90,
            package=dict(body=[1500, 2500], body_offset=[100, 225]),
        )
        self.assertEqual(meter.body(part), (1525, 3350, 4025, 4850))
        self.assertEqual(meter.rectangle_gap((0, 0, 4, 5), (7, 9, 11, 12)), 5)

    def test_camera_fits_all_assembled_corners(self):
        import board_mesh as mesh
        import numpy as np

        for w, h, ht in [(90, 54, 9), (45, 60, 10), (18, 70, 18.7), (74, 12, 24)]:
            scene = mesh.Model()
            scene.ring("core", mesh.contour(w / 2, h / 2, w, h), -1.6, 0.0)
            scene.ring("terminal", mesh.contour(4, h - 5, 6, 8), 0.0, ht)
            scene.ring("slate", mesh.contour(0, 0, 1800, 1800), -3.0, -2.0)
            for view in ("top", "angle"):
                eye, target, up, size, aspect = mesh.frame(scene, w, h, view)
                normal = np.array(eye) - target
                normal /= np.linalg.norm(normal)
                right = np.cross(normal, up)
                right /= np.linalg.norm(right)
                vertical = np.cross(right, normal)
                self.assertGreater(eye[2] - abs(vertical[2]) * size / aspect, 1.0)
                for p in scene.vertices["core"] + scene.vertices["terminal"]:
                    rel = np.array(p) - target
                    self.assertGreater((np.asarray(eye) - p) @ normal, 3.9)
                    self.assertLess(abs(rel @ right) / size, 0.90)
                    self.assertLess(abs(rel @ vertical) * aspect / size, 0.90)
                    self.assertLess(
                        rel @ normal, np.linalg.norm(np.array(eye) - target)
                    )
                self.assertLess(size, 2 * max(w, h, ht))

    def test_oblique_view_respects_height_direction_and_offset(self):
        import shapely as sh

        part = dict(
            at=[4000, 5000],
            rot=90,
            bottom=False,
            package=dict(
                body=[2000, 4000],
                body_offset=[1000, 0],
                height=3000,
                source={"mating": {"mated_height_um": 6000}},
            ),
        )
        board = {"parts": [part]}
        top = meter.projected_bodies(board, (0, 0), False)
        front = meter.projected_bodies(board, (0, -1), False)
        plug = meter.projected_bodies(board, (0, -1), True)
        self.assertEqual(top.bounds, (2000, 5000, 6000, 7000))
        self.assertEqual(front.bounds, (2000, 5000, 6000, 10000))
        self.assertEqual(plug.bounds, (2000, 5000, 6000, 13000))
        diagonal = meter.projected_bodies(board, (1, -1), False)
        self.assertFalse(diagonal.contains(sh.Point(5500, 9500)))
        self.assertTrue(diagonal.contains(sh.Point(1000, 8800)))

    def test_empty_rectangle_against_grid(self):
        rng = random.Random(313)
        for _ in range(28):
            boxes = []
            for _ in range(rng.randrange(10)):
                x, u = sorted(rng.sample(range(8), 2))
                y, v = sorted(rng.sample(range(6), 2))
                boxes.append((x, y, u, v))
            free = max(
                [0]
                + [
                    (u - x) * (v - y)
                    for x in range(7)
                    for u in range(x + 1, 8)
                    for y in range(5)
                    for v in range(y + 1, 6)
                    if all(a >= u or c <= x or b >= v or d <= y for a, b, c, d in boxes)
                ]
            )
            measured = meter.empty_rectangle(
                [7000, 5000], [[1000 * t for t in box] for box in boxes]
            )
            self.assertEqual(measured["area_mm2"], free)

    def test_row_metric_respects_rotation_and_faces(self):
        rows = meter.passive_rows(
            [
                (2, 3, 90, 1),
                (7, 3.1, 270, 1),
                (2, 3, 90, 2),
                (2, 3, 0, 1),
                (14, 3.201, 90, 1),
            ]
        )
        self.assertEqual(rows, dict(aligned=2, total=5))

    def test_repeated_vectors_belong_to_two_separate_ports_and_parts(self):
        from layout_sources import repeated_links

        ports = [dict(ref=n, package="J4", turn=90) for n in ("X", "Y")]
        objects = [
            ("X", "XH", [("1", "a", (10, 15))], "F"),
            ("Y", "XH", [("1", "b", (10, 30))], "F"),
            ("P", "120", [("2", "a", (13, 19))], "F"),
            ("Q", "120", [("2", "b", (13, 34))], "F"),
        ]

        def links(q):
            return repeated_links(q, ports, {"P": "R", "Q": "R", "Z": "R"})

        (report,) = links(objects)
        self.assertEqual(report["spans_mm"], [5, 5])
        self.assertEqual(report["vector_range_mm"], 0)
        # An equal distance on the opposite side isn't a translated placement.
        mirror = objects[:3] + [("Q", "120", [("2", "b", (7, 34))], "F")]
        self.assertEqual(links(mirror)[0]["vector_range_mm"], 6)
        self.assertEqual(links(mirror)[0]["span_range_mm"], 0)
        for q in [
            objects[:3] + [("Q", "121", objects[3][2], "F")],
            objects[:3] + [("Q", "120", objects[3][2], "B")],
            objects[:3] + [("Q", "120", [("1", "b", (13, 34))], "F")],
            objects[:2] + [("P", "120", objects[2][2] + objects[3][2], "F")],
            objects + [("Z", "120", objects[3][2], "F")],
            [objects[0], ("Y", "XH", [("1", "a", (10, 30))], "F"), *objects[2:]],
        ]:
            self.assertFalse(links(q))
        ports[1]["turn"] = 270
        self.assertFalse(links(objects))

    def test_direction_retry_never_commits_or_reuses_a_stale_preview(self):
        from branch_048 import preview_shift
        from unittest.mock import Mock

        base = "old"
        blocked = dict(ok=False, head=base, committed=False, rejection="clearance")
        ready = dict(ok=True, head=base, committed=False, revision="next")
        client = Mock()
        client.call.side_effect = [blocked, ready]
        step, report, failed = preview_shift(client, base, ["passive"])
        self.assertIs(report, ready)
        self.assertEqual(step["shifts"][0]["delta_um"], [0, 100])
        self.assertEqual(failed[0]["step"]["shifts"][0]["delta_um"], [100, 0])
        self.assertTrue(all(c.args[0]["preview"] for c in client.call.call_args_list))
        for bad in (dict(blocked, head="stale"), dict(ready, committed=True), blocked):
            client = Mock()
            client.call.return_value = bad
            with self.assertRaises(AssertionError):
                preview_shift(client, base, ["passive"])
            self.assertEqual(client.call.call_count, 4 if bad is blocked else 1)

    def test_preview_uses_only_the_current_revision_heat_evidence(self):
        from composition import impact_heat

        cases = [dict(rise_k=25.25), dict(rise_k=28.5)]
        probe = dict(
            mesh_qualified=False,
            status="screened",
            case=1,
            nominal_k=28.5,
            rows=[dict(max_rise_k=26.2), dict(max_rise_k=28.8)],
            limit_k=30.0,
        )
        report = impact_heat(dict(thermal_sensitivity=probe), cases)
        heat = report["thermal_sensitivity"]
        self.assertEqual(heat["max_rise_k"], 28.8)
        self.assertFalse(heat["mesh_qualified"])
        # A branch that only reran nominal power cannot inherit the parent's grids.
        self.assertEqual(impact_heat({}, cases), {})
        unknown = dict(probe, status="UNKNOWN", rows=[dict(error="grid")])
        self.assertIsNone(
            impact_heat(dict(thermal_sensitivity=unknown), cases)[
                "thermal_sensitivity"
            ]["max_rise_k"]
        )
        for delta in (dict(case=-1), dict(nominal_k=25.25), dict(mesh_qualified=True)):
            with self.assertRaises(AssertionError):
                impact_heat(dict(thermal_sensitivity=probe | delta), cases)
        every = dict(
            probe,
            nominal_case=1,
            declared_cases=2,
            other_cases=[
                dict(probe, case=0, nominal_k=25.25, rows=[dict(max_rise_k=26.1)])
            ],
        )
        full = impact_heat(dict(thermal_sensitivity=every), cases)
        self.assertEqual(full["thermal_sensitivity"]["sampled_cases"], 2)
        every["other_cases"][0]["rows"][0]["max_rise_k"] = 29.3
        with self.assertRaises(AssertionError):
            impact_heat(dict(thermal_sensitivity=every), cases)

    def test_branch_inspection_requires_exact_receipt_and_complete_gates(self):
        from layout_study import edited_checks

        edit = dict(
            undo="base",
            edited="next",
            move=[1],
            nets=["A"],
            unchanged=7,
            independent_process_recheck=dict.fromkeys(("M09", "M10", "M11"), "PASS"),
        )
        after = dict(
            parent="base",
            revision="next",
            board="assembled",
            moves=[1],
            entries={"design.json": "placement", "cam/manifest.json": "art"},
        )
        report = dict(
            lineage=dict(
                parent="base",
                child="next",
                changed=["A"],
                unchanged=7,
                cold_digest="placement",
            ),
            fabrication=dict(
                connected=True,
                identity=dict(
                    parent="base",
                    revision="next",
                    board="assembled",
                    receipt_sha256="receipt",
                    design_sha256="placement",
                    manifest_sha256="art",
                ),
                checks={
                    k: {"status": "PASS"} for k in edit["independent_process_recheck"]
                },
                l2=dict(status="PASS"),
                geometry_drc=dict(status="PASS"),
                cam=dict(status="PASS"),
            ),
        )
        self.assertEqual(len(edited_checks(edit, after, "receipt", report)), 6)
        for fault in ("parent", "manifest_sha256", "receipt_sha256", "cam", "missing"):
            wrong = deepcopy(report)
            view = wrong["fabrication"]
            if fault == "cam":
                view["cam"]["status"] = "UNKNOWN"
            elif fault == "missing":
                del view["checks"]["M10"]
            else:
                view["identity"][fault] = "stale"
            with self.subTest(fault=fault), self.assertRaises(AssertionError):
                edited_checks(edit, after, "receipt", wrong)

    def test_failed_session_rejects_different_nets_and_stale_evidence(self):
        from layout_study import check_blocked

        view = dict(view="ports", nets=["regulated"])
        access = dict(reasons={"regulated": "search_exhausted"})
        failed = dict(
            written=False, qualified=False, artifacts=[], independent_review="UNKNOWN"
        )
        before = dict(access=access, next=dict(retry_patch=dict(diagnostic=view)))
        row = dict(
            cli=dict(within_budget=True, input_sha256="source"),
            status="blocked",
            diagnostic=before,
            written=False,
        )
        step = dict(op="project_read", diagnostic=view, diagnostic_sha256="snapshot")
        payload = dict(
            view="ports",
            pads_um_layer={"regulated": {"J.3": [[1, 2], 1]}},
            diagnostic_sha256="snapshot",
        )
        session = dict(
            frozen="build",
            request="source",
            brief=dict(**failed, ok=False, status="blocked", access=access, next=step),
            inspection=dict(
                **failed, ok=True, project_status="blocked", diagnostic=payload
            ),
            calls=[
                dict(op="hardware_project", error=False),
                dict(op="project_read", error=False),
                dict(op="project_read", error=True),
            ],
            routine=dict(calls=2),
        )
        check_blocked(row, session, "build")
        for key, value in (
            ("diagnostic_sha256", "stale"),
            ("pads_um_layer", {"logic": {}}),
            ("view", "power"),
        ):
            bad = deepcopy(session)
            bad["inspection"]["diagnostic"][key] = value
            with self.subTest(key=key), self.assertRaises(AssertionError):
                check_blocked(row, bad, "build")

    def test_watchdog_keeps_partial_output_out_of_review(self):
        from layout_study import summary

        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            f = p / "partial"
            (f / "package").mkdir(parents=True)
            (p / "freeze.json").write_text('{"frozen":{"executable":"fixture"}}')
            (f / "input.json").write_bytes(b"{}")
            (f / "stdout.json").write_bytes(b'{"ok":true')
            (f / "package" / "receipt.json").write_bytes(b"{")
            cost = dict(
                within_budget=False,
                engine="fixture",
                expiry=True,
                input_sha256=sha256(b"{}").hexdigest(),
                reply_sha256=sha256(b'{"ok":true').hexdigest(),
            )
            (f / "cost.json").write_text(json.dumps(cost))
            row = summary(p, f)
            self.assertFalse(row["independent_pass"] or row["written"] or row["ok"])
            self.assertEqual(row["status"], "time_limit")
            self.assertTrue(row["diagnostic"]["partial_receipt"])
            (f / "stdout.json").write_bytes(b"")
            with self.assertRaises(AssertionError):
                summary(p, f)

    def test_extra_fine_probe_is_required_and_can_block_a_nominal_pass(self):
        from module_readback import check_grid, finer_pitches

        board = dict(copper=[70] * 4, size=[80000, 56000])
        case = dict(conditions=dict(pitch_um=500, ambient_c=0.0))
        live = dict(board=board, source=dict(layout={}), mixed_cases=dict(cases=[case]))
        pitches = finer_pitches(board, 500, finest=True)
        self.assertEqual(pitches, [320, 400, 250])
        rows = [
            dict(
                pitch_um=p,
                plane_refinement=2,
                max_rise_k=t,
                hotspot=[[0, 0], 1, t],
                ok=t <= 30.0,
                converged=True,
                balance_w=0,
            )
            for p, t in zip(pitches, (29.73, 29.53, 33.69))
        ]
        sample = dict(
            case=0,
            rows=rows,
            mesh_qualified=False,
            status="FAIL",
            limit_k=30.0,
            grid_policy="reference_plus_finest",
        )
        check_grid(live, sample, 30.0, full=False)
        sample["status"] = "screened"
        with self.assertRaises(AssertionError):
            check_grid(live, sample, 30.0, full=False)
        sample["rows"] = rows[:2]
        sample.pop("grid_policy")
        with self.assertRaises(AssertionError):
            check_grid(live, sample, 30.0, full=False)
        # Historic two-row records did not have a bank or grid policy.
        check_grid(dict(live, source={}), sample, 30.0, full=False)

    def test_pad_projection_includes_nc_and_tolerance(self):
        def part(ref, x):
            package = dict(
                body=[1000, 1200],
                tolerance=50,
                source={},
                sites=[["1", "A", "unused", [0, 0], "l"]],
                lands=dict(l=dict(rect=True, mask=[1600, 500])),
            )
            return dict(
                id=ref, at=[x, 2000], bottom=False, rot=0, package=package, bind={}
            )

        b = dict(size=[10000, 5000], parts=[part("x", 2000), part("y", 3351)])
        clear = meter.mounting_clearance(b)
        self.assertEqual(clear["pairs"], 2)
        self.assertEqual(clear["worst"]["gap_um"], 1)
        self.assertEqual(clear["status"], "PASS")
        b["parts"][1]["at"][0] -= 1
        self.assertEqual(meter.mounting_clearance(b)["status"], "FAIL")
        for p in b["parts"]:
            p["rot"] = 90
        self.assertEqual(meter.mounting_clearance(b)["status"], "PASS")

    def test_panel_orientation_is_not_an_area_ratio(self):
        self.assertEqual(meter.panel_count([90000, 54000], [326, 426])["units"], 21)
        self.assertEqual(meter.panel_count([52000, 104000], [326, 426])["units"], 15)
        self.assertIsNone(
            meter.panel_count([25000, 50000], [35, 35])["panel_mm2_per_unit"]
        )

    def test_connector_row_respects_size(self):
        ports = [
            dict(ref=f"J{n}", package="XH", mpn=f"B{pins}B", turn=rot, center=[x, y])
            for n, (pins, rot, x, y) in enumerate(
                [(4, 0, 5, 10), (2, 0, 16, 10), (4, 0, 31, 10.1), (4, 180, 44, 10)]
            )
        ]
        self.assertEqual(
            meter.rows(ports),
            [dict(axis="X", package="XH", refs=["J0", "J2"], spacing_mm=[26.0])],
        )


class DebugSocket(unittest.TestCase):
    """Exercise the independent reader on a frozen, complete development board."""

    @classmethod
    def setUpClass(cls):
        cls.package = ROOT / "output/development/layout-quality/control-1x4"
        cls.d = json.loads((cls.package / "design.json").read_bytes())
        cls.s = json.loads((cls.package / "source.json").read_bytes())

    def test_top_copper_view_uses_the_actual_parent_and_branch(self):
        from board_mesh import copper_change
        from xml.etree import ElementTree

        base = self.package.parent / "control-front"
        child = self.package.parent / "control-front-eco"
        with self.assertRaisesRegex(ValueError, "E_EDIT_PARENT"):
            copper_change(self.package, child)
        svg = copper_change(base, child)
        root = ElementTree.fromstring(svg)
        labels = "".join(root.itertext())
        for pkg in (base, child):
            self.assertIn(meter.checked(pkg)["revision"][:12], labels)
        for marker in ("移除 0.2752", "新增 0.2846"):
            self.assertIn(marker, labels)
        strokes = [e for e in root.iter() if e.tag.endswith("}path") and e.get("fill")]
        self.assertEqual(len(strokes), 5)
        self.assertTrue(all(path.get("d") for path in strokes))

    def test_regrouping_tables_changes_visibility_without_moving_copper(self):
        from layout_study import compare

        pair = [self.package.parent / name for name in ("control-gap", "control-split")]
        controls = compare(*pair)
        self.assertTrue(controls["same_nets_nc"])
        self.assertFalse(controls["changed_parts"])
        self.assertEqual(controls["area_pct_delta"], 0)
        production = []
        for folder, tables, visible in zip(pair, (2, 3), (7, 8)):
            index = meter.checked(folder)
            report = meter.measure(folder)
            self.assertEqual(report["revision"], index["revision"])
            self.assertEqual(report["reading_space"]["tables"], tables)
            views = report["sightlines"]
            self.assertEqual(views["unmated_top"]["row"]["clear"], 8)
            row = views["unmated_angle"]["row"]
            self.assertEqual(row["clear"], visible)
            self.assertEqual(set(row["covered_pct"]), {"J2"} if visible == 7 else set())
            self.assertEqual(views["cables"], "UNKNOWN")
            # Exclude the two records that carry the new revision and digests.
            production.append(
                {
                    k: v
                    for k, v in index["entries"].items()
                    if (k.startswith("cam/") and not k.endswith(".json"))
                    or k == "BOM-harness.csv"
                }
            )
        before, after = production
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual(
            {k for k in before if before[k] != after[k]}, {"cam/Silk1.gbr"}
        )

    def test_heat_replays_cover_every_corner_and_bind_current_copper(self):
        from module_capture import mesh_rows

        record = json.loads((self.package.parent / "study.json").read_bytes())
        mesh = record["cases"]["control_swd"]["mesh"]
        pitches = [r["pitch_um"] for r in self.s["thermal_sensitivity"]["rows"]]
        cases = self.d["mixed_cases"]["cases"]
        data = mesh_rows(self.d, mesh, pitches)
        self.assertEqual(
            set(data), {(i, h) for i in range(len(cases)) for h in pitches}
        )
        for fault in (
            "missing",
            "duplicate",
            "old_copper",
            "swapped",
            "claim",
            "wrong_peak",
        ):
            bad = deepcopy(mesh)
            grid = bad["rows"][0]
            if fault == "missing":
                bad["rows"].pop()
                bad["calls"] -= 1
            elif fault == "duplicate":
                bad["rows"][1] = grid
            elif fault == "old_copper":
                grid["input_sha256"] = "0" * 64
            elif fault == "swapped":
                grid["channel"] += 1
            elif fault == "claim":
                bad["mesh_qualified"] = True
            else:
                grid["max_rise_k"] -= 1
            with self.subTest(fault=fault), self.assertRaises(AssertionError):
                mesh_rows(self.d, bad, pitches)

    def test_finer_copper_sampling_can_block_a_matched_replay(self):
        from layout_heat import verdict

        row = dict(
            native_k=29.895, rise_k=[29.895, 29.954, 30.029], matched=True, limit_k=30
        )
        self.assertEqual(verdict([row]), "FAIL")
        row["rise_k"][-1] = 29.98
        self.assertEqual(verdict([row]), "screened")
        self.assertEqual(verdict([row, dict(row, matched=False)]), "UNKNOWN")
        self.assertEqual(verdict([row, dict(row, native_k=30.001)]), "FAIL")
        with self.assertRaises(AssertionError):
            verdict([])

    def test_mixed_nominal_replay_retains_threshold_decisions(self):
        from module_screen import check_mixed_nominal

        review = json.loads((self.package / "review.json").read_bytes())
        nominal = review["power"]["cases"][0]["solved"]
        close = dict(nominal, max_rise_k=nominal["max_rise_k"] + 1e-8)
        self.assertAlmostEqual(check_mixed_nominal(nominal, close), 1e-8)
        for field, value in (
            ("board", "other"),
            ("measured", True),
            ("ok", False),
            ("thermal_margin_k", -0.01),
            ("max_rise_k", nominal["max_rise_k"] + 0.01),
            ("hotspot", [[0, 0], *nominal["hotspot"][1:]]),
        ):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                check_mixed_nominal(nominal, dict(nominal, **{field: value}))
        old = deepcopy(nominal)
        old["terminals"][0]["drop_margin_mv"] = 1e-8
        crossing = deepcopy(old)
        crossing["terminals"][0]["drop_margin_mv"] = -1e-8
        with self.assertRaises(AssertionError):
            check_mixed_nominal(old, crossing)

    def test_four_posts_match_mux_and_reset_probe(self):
        from connector_readback import debug_connector
        from layout_study import check_swd

        record = debug_connector(ROOT, self.d, self.s)
        missing = deepcopy(self.s)
        missing.pop("mux")
        with self.assertRaisesRegex(ValueError, "E_SWD_MUX_SOURCE"):
            debug_connector(ROOT, self.d, missing)
        self.assertEqual(record["pins"], ["VTREF", "GND", "SWDIO", "SWCLK"])
        self.assertTrue(record["nrst_probe_requested"])
        self.assertFalse(record["cable_verified"])
        brief = {"swd": dict(record, vtref_v=3.3)}
        self.assertEqual(check_swd(self.package, brief), brief["swd"])
        for bad in (
            None,
            dict(record, vtref_v=5),
            dict(record, vtref_v=3.3, cable_verified=True),
        ):
            with self.assertRaises(AssertionError):
                check_swd(self.package, {"swd": bad})

    def test_review_selection_uses_checked_board_points(self):
        import connector_readback

        data = pcb_live.service_points(self.package / "design.json")
        p = connector_readback.debug_projection(self.package, self.d)
        self.assertEqual(data["debug"]["voltage"], 3.3)
        self.assertEqual([row["role"] for row in p["pins"]], data["debug"]["pins"])
        (reset,) = [v for v in data["probes"] if v["net"] == "NRST"]
        self.assertEqual(reset, {k: p["reset_contact"][k] for k in reset})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "design.json"
            data = deepcopy(self.d)
            data["port"]["swd"]["nets"][0] = "VREF"
            raw = json.dumps(data).encode()
            path.write_bytes(raw)
            self.assertEqual(pcb_live.service_points(path), {})
            rec = root / "receipt.json"
            rec.write_bytes((self.package / "receipt.json").read_bytes())
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                pcb_live.service_points(path)
            rec.write_text(
                json.dumps({"entries": {"design.json": sha256(raw).hexdigest()}}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Debug port and PCB disagree"):
                pcb_live.service_points(path)

    def test_wrong_references_fail_even_if_bindings_agree(self):
        from connector_readback import debug_connector

        for wrong in ("VREF", "VEXT", "GND"):
            with self.subTest(net=wrong):
                d = deepcopy(self.d)
                ref = d["port"]["swd"]["id"]
                pin = ref + ".1"
                nets = d["schematic"]["nets"]
                nets["VCC"].remove(pin)
                nets[wrong].append(pin)
                header = next(p for p in d["board"]["parts"] if p["id"] == ref)
                header["bind"]["1"] = wrong
                d["port"]["swd"]["nets"][0] = wrong
                with self.assertRaisesRegex(ValueError, "E_SWD_NETS"):
                    debug_connector(ROOT, d, self.s)

    def test_pin_order_pitch_and_reset_negative_controls(self):
        from connector_readback import debug_connector

        for reason in (
            "package",
            "clock",
            "nrst",
            "nrst_pad",
            "swap",
            "reference",
            "pitch",
            "fifth",
        ):
            with self.subTest(reason=reason):
                d, s = deepcopy((self.d, self.s))
                ref = d["port"]["swd"]["id"]
                header = next(p for p in d["board"]["parts"] if p["id"] == ref)
                expect = "E_SWD_NETS"
                if reason == "package":
                    header["package"]["sites"][1][3][0] += 40
                    expect = "E_SWD_PACKAGE"
                elif reason == "clock":
                    block = next(u for u in s["mux"]["selected"] if u["unit"] == "SWD")
                    block["assignments"]["SWCLK"]["pad"] = block["assignments"][
                        "SWDIO"
                    ]["pad"]
                    expect = "E_SWD_MUX"
                elif reason == "nrst":
                    d["contacts"] = [r for r in d["contacts"] if r["net"] != "NRST"]
                    expect = "E_SWD_RESET_ACCESS"
                elif reason == "nrst_pad":
                    cpu = s["mux"]["controller"]
                    d["schematic"]["nets"]["NRST"] = [
                        item
                        for item in d["schematic"]["nets"]["NRST"]
                        if not item.startswith(cpu + ".")
                    ]
                elif reason == "swap":
                    header["bind"]["3"], header["bind"]["4"] = (
                        header["bind"]["4"],
                        header["bind"]["3"],
                    )
                elif reason == "reference":
                    s["source"]["composition"]["swd"]["reference"] = "power_output"
                    expect = "E_SWD_ROLE"
                elif reason == "pitch":
                    s["source"]["composition"]["swd"]["pitch_um"] = 2500
                    expect = "E_SWD_ROLE"
                else:
                    d["schematic"]["nc"].append(ref + ".5")
                with self.assertRaisesRegex(ValueError, expect):
                    debug_connector(ROOT, d, s)


class Physical(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from layout_study import sources

        cls.inputs = sources()
        cls.q = cls.inputs["serial"]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name) / "package"
        answer = cls.run_design(cls.q, cls.folder)
        assert answer["written"] and not answer["measured"] and not answer["qualified"]
        cls.live = meter.load(cls.folder / "design.json")
        cls.receipt = meter.load(cls.folder / "receipt.json")

    @staticmethod
    def run_design(q, path):
        res = subprocess.run(
            [EXE, "hdi", "-", "--out", path],
            input=json.dumps(q).encode(),
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        return json.loads(res.stdout)

    def reject(self, patch, reason):
        q = deepcopy(self.q)
        layout = q["brief"]["layout"]
        patch(layout)
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "package"
            reply = self.run_design(q, out)
            self.assertFalse(reply.get("ok") or reply.get("written"), reply)
            self.assertIn(reason, json.dumps(reply))
            self.assertFalse((out / "receipt.json").exists())

    def test_sizing_does_not_hide_the_board_thickness_error(self):
        import common_024

        q = deepcopy(self.inputs["control-swd"]["brief"])
        q["stage"] = "compile"
        q["sizing"] = {"min_mm": [112, 68]}
        report = common_024.run(q, exe=EXE)["sizing"]
        self.assertTrue(report["provisional"])
        self.assertEqual(report["basis"]["contacts"], 210)
        self.assertTrue(
            all(w >= 112000 and h >= 68000 for w, h in report["candidates_um"])
        )
        for key in ("sizing", "copper_um", "laminate_entry"):
            del q[key]
        reason = common_024.run(q, exe=EXE, strict=False)["error"]
        self.assertIn("1600 um", reason)
        self.assertIn("laminate", reason)

    def test_debug_port_requires_the_target_and_its_real_mux(self):
        import common_024

        request = deepcopy(self.inputs["controller-swd"])
        brief = request["brief"]
        brief["stage"] = "compile"
        unit = next(x for x in brief["instances"] if x["module"] == "swd")
        self.assertNotIn("NRST", unit["bind"])
        common_024.run(brief, exe=EXE)
        initial = unit["bind"]
        for patch in (
            {"SWDIO": initial["SWCLK"], "SWCLK": initial["SWDIO"]},
            {"VCC": "OTHER_RAIL"},
        ):
            unit["bind"] = dict(initial, **patch)
            failure = common_024.run(brief, strict=False, exe=EXE)
            self.assertIn("E_SWD", failure["error"])

    def test_instance_qualified_port_on_shared_rail(self):
        from connector_readback import verify
        from module_readback import check_debug_modules

        q = deepcopy(self.inputs["controller-swd"])
        with tempfile.TemporaryDirectory() as where:
            target = Path(where) / "out"
            product = self.run_design(q, target)
            self.assertTrue(product.get("written"), str(product)[:250])
            d = meter.load(target / "design.json")
            check_debug_modules(
                d["source"]["composition"]["ir"],
                {p["id"]: p for p in d["board"]["parts"]},
            )
            verify(target, q["brief"], d, meter.load(target / "receipt.json"))
            original = d["schematic"]["bom"]
            self.assertEqual(original["power_J1"], "1984633")
            self.assertEqual(original["debug_J2"], "TSW-104-07-G-S")
            info = pcb_live.service_points(target / "design.json")
            self.assertEqual(info["debug"]["id"], "debug_J2")
            self.assertEqual(info["debug"]["nets"], ["VCC", "GND", "SWDIO", "SWCLK"])
            self.assertEqual(info["debug"]["reference"], "sense_only")
            self.assertNotIn("voltage", info["debug"])
            altered = deepcopy(d)
            altered["source"]["composition"]["ir"]["owner"]["power_J1"] = (
                "root/power_backup[0]"
            )
            with self.assertRaises((AssertionError, ValueError)):
                verify(target, q["brief"], altered, meter.load(target / "receipt.json"))
        for selector in ("VCC", "wrong:VCC", "power:SWDIO", "power:VCC:VCC"):
            changed = json.loads(json.dumps(q).replace("power:VCC", selector))
            with (
                self.subTest(selector=selector),
                tempfile.TemporaryDirectory() as where,
            ):
                out = Path(where) / "rejected"
                self.assertIn("E_LAYOUT", self.run_design(changed, out)["error"])
                self.assertFalse(out.exists())
        q["brief"]["layout"]["connectors"]["SWDIO"] = "1984633"
        with tempfile.TemporaryDirectory() as where:
            self.assertIn("E_LAYOUT", self.run_design(q, Path(where) / "out")["error"])

    def test_collapsed_placement_failure_retains_actionable_context(self):
        q = deepcopy(self.inputs["control-swd-guide"])
        q["brief"]["layout"]["near_um"].update(
            IU_SENSE=4400, IV_SENSE=4400, F1=9400, F2=9400
        )
        q["brief"]["layout"]["repeat_weight"] = 80
        # A clearance tighter than the available component separation
        # exercises the no-board path even if ordinary placement improves.
        q["brief"]["layout"]["near_um"]["IU_SENSE"] = 500
        with tempfile.TemporaryDirectory() as where:
            out = Path(where) / "rejected"
            reply = self.run_design(q, out)
            self.assertFalse(reply.get("written"), str(reply)[:400])
            self.assertFalse(out.exists())
            self.assertIn("E_AUTO", reply["placement"]["first_error"])
            self.assertGreater(reply["placement"]["failed_passes"], 0)
            self.assertIn("check", reply["next"])
            self.assertNotIn("attempts", reply)

    def test_bad_physical_inputs(self):
        def swap(q):
            q["banks"][0]["reverse"] = True

        def count(q):
            q["connectors"]["RX1"] = "B2B-XH-A(LF)(SN)"

        def unexpected(q):
            q["banks"][0]["x_um"] = 1000

        def duplicate(q):
            q["banks"][0]["signals"].append("B1")

        def bad_names(q):
            q["labels"]["RX1"] = "!"

        def unlabelled(q):
            q["pinout"] = ["UNKNOWN"]

        def distant(q):
            q["near_um"] = {"MISSING": 5000}

        for f, reason in [
            (swap, "wire entry"),
            (count, "contacts"),
            (unexpected, "x_um"),
            (duplicate, "repeated"),
            (bad_names, "legend"),
            (unlabelled, "pinout"),
            (distant, "MISSING"),
        ]:
            with self.subTest(f=f.__name__):
                self.reject(f, reason)

    def test_size_intent_and_ledger(self):
        from outline_readback import verify

        self.assertNotIn("sizing_index", self.receipt)
        for name in ("serial-free", "serial-bound"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as root:
                q = self.inputs[name]
                folder = Path(root) / "package"
                result = self.run_design(q, folder)
                self.assertTrue(result.get("written"), result)
                d = meter.load(folder / "design.json")
                index = meter.load(folder / "receipt.json")
                self.assertEqual(q["brief"], index["execution"]["brief"])
                self.assertNotIn("size_mm", meter.load(folder / "request.json"))
                proof = verify(folder, q["brief"], d, index)
                self.assertEqual(result["sizing"]["size_um"], proof["size_um"])
                self.assertEqual(
                    proof["policy"], "bounded" if "sizing" in q["brief"] else "free"
                )
                self.assertGreaterEqual(proof["eligible"], 1)
                # Even someone replacing the history digest cannot rank an
                # out-of-range, unknown or overheated board as the best one.
                book = folder / "sizing.json"
                record = meter.load(book)
                selected = record["trials"][proof["selected"]]
                selected.update(mesh="FAIL", peak_rise_k=42.0, limit_k=30)
                book.write_bytes(json.dumps(record).encode())
                index["entries"]["sizing.json"] = sha256(book.read_bytes()).hexdigest()
                with self.assertRaisesRegex(ValueError, "E_SIZE_THERMAL"):
                    verify(folder, q["brief"], d, index)
                # The offline viewing path has to reject that same ledger.
                (folder / "receipt.json").write_bytes(json.dumps(index).encode())
                with self.assertRaisesRegex(ValueError, "E_SIZE_THERMAL"):
                    meter.measure(folder)

    def test_unplaced_catalog_and_sizing(self):
        import common_024

        cat = common_024.run(dict(op="module_catalog", layout=True), exe=EXE)["layout"]
        self.assertEqual(
            cat["connector_sha256"], self.q["brief"]["layout"]["connector_sha256"]
        )
        self.assertEqual(cat["connectors"]["1984633"]["entry"], "edge")
        for name in ("control", "serial-free"):
            brief = meter.load(CASES / (name + ".json"))["brief"]
            planned = common_024.run(dict(brief, stage="compile"), exe=EXE)["sizing"]
            self.assertTrue(planned["provisional"])
            self.assertEqual(planned["basis"]["mode"], "assembly")
            self.assertEqual(len(planned["candidates_um"]), 5)

    def test_conflicting_sizes_do_not_fall_back(self):
        for field in (
            None,
            {},
            {"trials": 0},
            {"min_mm": [70, 40], "max_mm": [67, 36]},
            {"max_mm": [200.001, 12]},
            {"min_mm": [12.0001, 14]},
        ):
            q = deepcopy(self.q)
            q["brief"]["sizing"] = field
            if field != {}:
                del q["brief"]["size_mm"]
            with self.subTest(field=field), tempfile.TemporaryDirectory() as root:
                f = Path(root) / "rejected"
                ans = self.run_design(q, f)
                self.assertFalse(ans.get("written") or f.exists(), ans)
                self.assertIn("error", ans)

    def test_two_independent_tables(self):
        from connector_readback import verify

        q = deepcopy(self.q)
        L = q["brief"]["layout"]
        L["pinout"] = [L["pinout"], ["RX1", "DIR1"]]
        q["brief"]["size_mm"] = [80, 60]
        with tempfile.TemporaryDirectory() as root:
            f = Path(root) / "split"
            result = self.run_design(q, f)
            self.assertTrue(result.get("written"), result)
            d = meter.load(f / "design.json")
            data = verify(f, q["brief"], d, meter.load(f / "receipt.json"))
            tabs = data["silk"]["pinout"]
            projection = meter.measure(f, data)["sightlines"]
            top = projection["unmated_top"]
            self.assertEqual(top["tag"], dict(clear=7, covered_pct={}))
            self.assertEqual(top["row"], dict(clear=5, covered_pct={}))
            self.assertEqual(len(projection["plug_height_45"]), 4)
            self.assertEqual(projection["plug_height_45"]["south"]["tag"]["clear"], 3)
            self.assertEqual(len(tabs), 2)
            self.assertEqual(tabs[1]["rows"][1][0], "UART 1")
            self.assertGreaterEqual(
                meter.rectangle_gap(*[t["rect_um"] for t in tabs]), 500
            )
        self.reject(lambda x: x.update(pinout=[["A1"], ["A1"]]), "distinct labelled")
        self.reject(lambda x: x.update(pinout=[["A1"], []]), "distinct labelled")

    def test_repeated_assembly_obeys_physical_guards(self):
        from connector_readback import verify
        from layout_study import sources

        q = sources()["serial-matched"]
        with tempfile.TemporaryDirectory() as root:
            f = Path(root) / "matched"
            answer = self.run_design(q, f)
            self.assertTrue(answer.get("written"), answer)
            d = meter.load(f / "design.json")
            index = meter.load(f / "receipt.json")
            check = verify(f, q["brief"], d, index)
            p = meter.measure(f, check)["placement"]
            self.assertEqual(p["mounting_clearance"]["status"], "PASS")
            self.assertEqual(check["mounting_clearance"], p["mounting_clearance"])
            self.assertEqual(len(p["repeated_links"]), 9)
            self.assertEqual(len(p["repeated_near"]), 1)
            for match in p["repeated_links"] + p["repeated_near"]:
                self.assertEqual(match["vector_range_mm"], 0)
            # A missing guard or a pad moved under the connector body must
            # be rejected even if the component centers have not changed.
            bad = deepcopy(d)
            bad["board"]["rules"]["guard_mounts"] = False
            with self.assertRaisesRegex(ValueError, "E_MISSING_MOUNT_GUARD"):
                verify(f, q["brief"], bad, index)
            bad = deepcopy(d)
            all_parts = bad["board"]["parts"]
            socket = next(x for x in all_parts if x["package"]["kind"] == "JST-XH")
            chip = next(x for x in all_parts if len(x["package"]["sites"]) == 8)
            x, y = chip["at"]
            a, b = socket["at"]
            u, v = a - x, b - y
            for _ in range(chip["rot"] // 90):
                u, v = v, -u
            chip["package"]["sites"][0][3] = [u, v]
            with self.assertRaisesRegex(ValueError, "E_FOREIGN_OPENING"):
                verify(f, q["brief"], bad, index)

    def test_repetition_out_of_range(self):
        for value in (0, 101, None):
            self.reject(lambda L: L.update(repeat_weight=value), "E_LAYOUT")

    def test_stale_catalog(self):
        self.reject(lambda L: L.update(connector_sha256="0" * 64), "catalog changed")
        self.reject(lambda L: L.update(connector_sha256="???"), "catalog lock")

    def test_silk_cam_and_table(self):
        import port_silk
        import readback_034 as rb

        files = rb.contents(self.folder / "cam")
        board = self.live["board"]
        proof = port_silk.review(files, board)
        self.assertEqual(proof["tags"], 7)
        self.assertGreaterEqual(proof["pinout"]["gap_um"], 500)
        self.assertIn(["5V IN", "V5", "GND", "NC", "GND"], proof["pinout"]["rows"])
        # Reproduce a changed pin order even if a display has cached text.
        wrong = deepcopy(board)
        part = next(
            p
            for p in wrong["parts"]
            if p["id"] in board["rules"]["port_pinout"] and "A1" in p["bind"].values()
        )
        part["bind"]["1"], part["bind"]["2"] = part["bind"]["2"], part["bind"]["1"]
        with self.assertRaisesRegex(Exception, "E_SILK_TABLE_CONTENT"):
            port_silk.review(files, wrong)
        raw = files["Silk1.gbr"].splitlines(keepends=True)
        # Remove a real stroke from the table, not a metadata entry.
        files["Silk1.gbr"] = b"".join(raw[:-4] + raw[-1:])
        with self.assertRaisesRegex(Exception, "E_SILK_TABLE_CONTENT"):
            port_silk.review(files, board)

    def test_cable_and_clearance(self):
        from connector_readback import verify

        v = verify(self.folder, self.q["brief"], self.live, self.receipt)
        self.assertNotIn("", v["wire_bom"])
        wrong = deepcopy(self.live)
        port = next(
            p
            for p in wrong["board"]["parts"]
            if p["id"] in wrong["board"]["rules"]["port_pinout"]
            and p["bind"].get("1") == "A1"
        )
        other = next(
            p for p in wrong["board"]["parts"] if p["package"]["kind"] == "R0805"
        )
        other["at"] = [port["at"][0], 1000]
        with self.assertRaisesRegex(AssertionError, "E_WIRE_ACCESS"):
            verify(self.folder, self.q["brief"], wrong, self.receipt)
        with tempfile.TemporaryDirectory() as root:
            import shutil

            path = Path(root) / "package"
            shutil.copytree(self.folder, path)
            index = deepcopy(self.receipt)
            name = "BOM-harness.csv"
            data = (path / name).read_bytes()
            altered = data.replace(b"3=<NC>", b"3=V5")
            self.assertNotEqual(data, altered)
            (path / name).write_bytes(altered)
            index["entries"][name] = sha256(altered).hexdigest()
            with self.assertRaises(AssertionError):
                verify(path, self.q["brief"], self.live, index)

    def test_preview_binds_cam(self):
        plot = self.folder / "cam/Silk1.gbr"
        geometry = pcb_live.legend(self.folder / "design.json")
        self.assertEqual(
            len(geometry),
            plot.read_bytes().count(b"D03*") + plot.read_bytes().count(b"D01*"),
        )
        self.assertGreater(sum(len(row) == 5 for row in geometry), 100)
        self.assertEqual(sum(f[2] for f in geometry), 7)
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            (p / "cam").mkdir()
            (p / "design.json").write_bytes((self.folder / "design.json").read_bytes())
            (p / "receipt.json").write_bytes(
                (self.folder / "receipt.json").read_bytes()
            )
            (p / "cam/Silk1.gbr").write_bytes(plot.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                pcb_live.legend(p / "design.json")


if __name__ == "__main__":
    unittest.main()
