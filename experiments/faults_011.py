"""Adversarial CAM / geometry / repair checks. Re-seal byte edits deliberately."""

from pathlib import Path
from hashlib import sha256
import sys
import copy
import json
import tempfile
import random
import shutil
import re
import boards_011 as b
from verify_011 import verify


def main(out):
    tests = {}
    rng = random.Random(1100)
    board = b.ROOT / "examples/sense.board"
    old = b.ROOT / "examples/industrial.board"
    src = board.read_text(encoding="utf8")
    line = next(l for l in src.splitlines() if l.startswith("manufacture "))
    spec = json.loads(line.split(" ", 1)[1])
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        trial = tmp / "trial.board"

        def inject(key, name, specimen, q=None, rule=None):
            trial.write_text(
                src.replace(
                    line, "manufacture " + json.dumps(dict(specimen, **{key: name}))
                ),
                encoding="utf8",
            )
            ans = b.run("manufacture", trial, dict(q or {}, detail=True), fail=not rule)
            if rule:
                assert any(row["rule"] == rule for row in ans["issues"]), (
                    rule,
                    ans.get("first"),
                )
            return rule or ans["code"]

        for name, ring in [
            ("open", [[0, 0], [2000, 0], [2000, 2000]]),
            ("self_intersection", [[0, 0], [300, 500], [1000, 0], [0, 500], [0, 0]]),
            ("zero_area", [[0, 0], [200, 200], [400, 400], [0, 0]]),
        ]:
            tests[name] = inject("outline", ring, spec)
        tests["outside_cutout"] = inject(
            "cutouts", [[[0, 0], [10, 0], [10, 10], [0, 0]]], spec
        )
        tests["repeat"] = inject(
            "holes", spec["holes"] + [dict(spec["holes"][0], id="dup")], spec
        )
        tests["unplated_blind"] = inject(
            "holes", [dict(spec["holes"][0], type="blind")], spec
        )
        tests["forbidden_flip"] = inject("single_side", True, spec)
        tests["narrow_slot"] = inject(
            "holes",
            [dict(x, diameter=600) if x["id"] == "S1" else x for x in spec["holes"]],
            spec,
            rule="slot",
        )
        tests["tight_drills"] = inject(
            "holes",
            [
                dict(spec["holes"][0], guard=2600),
                dict(spec["holes"][0], guard=2600, id="X", at=[6700, 4000]),
            ],
            spec,
            rule="hole_hole",
        )
        # Same source and netlist at the integer manufacturing limit.
        stats = []
        profile = b.load(b.ROOT / "library/process/economy.json")

        def check(name, q, rule):
            ans = b.run("manufacture", old, dict(q, detail=True))
            hits = [x for x in ans["issues"] if x["rule"] == rule]
            assert hits, (name, rule, ans.get("first"))
            tests[name] = dict(count=len(hits), example=hits[0])

        for ring in [149, 150, 151]:
            p = copy.deepcopy(profile)
            p["limits"]["via_ring"] = ring
            answer = b.run("manufacture", old, dict(profile=p, detail=True))
            bad = len([x for x in answer["issues"] if x["rule"] == "via_ring"])
            assert (bad > 0) == (ring > 150)
            stats.append([ring, bad])
        tests["threshold"] = stats
        check("expired", dict(profile=dict(profile, expires="2026-01-01")), "stale")
        check(
            "unknown",
            dict(profile=dict(profile, limits=dict(profile["limits"], pth_ring=None))),
            "pth_ring",
        )
        check("edge", dict(profile="conservative"), "edge")
        check("bridge", dict(mask_um=450), "mask_bridge")
        check("exposure", dict(mask_um=700), "mask_exposure")
        check("stencil", dict(paste={"R1.1": dict(offset=[500, 0])}), "paste_overhang")
        check(
            "silk_on_pad",
            dict(
                marks=[
                    dict(
                        at=b.load(out / "industrial" / "ir.json")["parts"][0]["at"],
                        text="TEXT",
                    )
                ]
            ),
            "legend_missing",
        )
        check("orientation", dict(assembly={"J1": {"rotation": 90}}), "insertion")
        check(
            "tool",
            dict(
                assembly={"J1": {"access": {"offset": [0, 0], "size": [60000, 60000]}}}
            ),
            "tool_access",
        )
        check(
            "assembly",
            dict(
                profile=dict(profile, limits=dict(profile["limits"], assembly_gap=3000))
            ),
            "assembly_gap",
        )
        for name, q in [
            ("probe_size", dict(diameter=1800)),
            ("pitch", dict(pitch=50000, mode="bed")),
        ]:
            ans = b.run("manufacture", old, dict(op="dft", test=q))
            assert ans["uncovered"]
            tests[name] = ans["uncovered"]
        widths = []
        for k in range(20):
            diam = rng.randrange(500, 2000) * 2
            x = rng.randrange(3100, 6000)
            new = copy.deepcopy(spec)
            new["holes"][0].update(diameter=diam, at=[x, 4000])
            trial.write_text(
                src.replace(line, "manufacture " + json.dumps(new)), encoding="utf8"
            )
            if 9000 - x < 4000:
                bad = b.run("manufacture", trial, dict(detail=True), fail=True)
                assert "fiducial collision" in bad["error"]
                widths.append([x, diam, "guard_rejected"])
                continue
            ans = b.run("manufacture", trial, dict(detail=True))
            assert not any(t["rule"] == "hole_edge" for t in ans["issues"])
            widths.append([x, diam, "clear"])
        tests["random_um"] = widths
        before = sha256(old.read_bytes()).hexdigest()
        repaired = b.audit(
            old, dict(op="manufacturing_repair", mask_um=500), tmp / "good"
        )
        audit = b.load(tmp / "good" / "repair.json")
        assert (
            audit["result"] == "candidate"
            and repaired["summary"]["dfm"]["counts"].get("error", 0) == 0
        )
        tests["mask_repair"] = audit
        cfg = dict(op="manufacturing_repair", profile="conservative", route_trial={})
        trial_request = b.run("manufacture", old, cfg)["route_trial"]
        if trial_request["result"] == "proposed_only":
            changed = tmp / "route.board"
            changed.write_text(trial_request.pop("source"), encoding="utf8")
            trial_request["cam"] = b.audit(
                changed, dict(profile="conservative"), tmp / "rerouted"
            )["decoded"]
            cfg["route_trial"]["freeze_nets"] = trial_request["changed_nets"]
            assert b.run("manufacture", old, cfg)["route_trial"]["result"] == "rejected"
            job = b.load(b.B2 / "search.json")["candidates"][0]["physical"]["thermal"][
                "request"
            ]
            cfg["route_trial"] = dict(
                physical=[dict(query=job, metric="max_drop_v", max=0.0)]
            )
            assert b.run("manufacture", old, cfg)["route_trial"]["result"] == "rejected"
        tests["copper_trial"] = trial_request
        assert before == sha256(old.read_bytes()).hexdigest()

        # All tampered folders have internally consistent SHA256 file lists.
        def tamper(name, pack, file, action):
            root = tmp / name
            shutil.copytree(out / pack, root)
            doc = root / file
            old = doc.read_text(encoding="utf8")
            new = action(old)
            assert old != new, name
            doc.write_text(new, encoding="utf8", newline="\n")
            manifest = b.load(root / "manifest.json")
            manifest["sha256"][file] = sha256(doc.read_bytes()).hexdigest()
            b.save(root / "manifest.json", manifest)
            try:
                verify(root)
            except (KeyError, AssertionError, ValueError, AttributeError, IndexError):
                tests[name] = "rejected_after_reseal"
            else:
                raise AssertionError(name)

        def alter(text):
            return re.sub(
                r"X(-?\d+)Y",
                lambda m: "X" + str(int(m[1]) + 100000) + "Y",
                text,
                count=1,
            )

        def stroke(text):
            return text.replace("M02*", "D10*\nX0Y0D02*\nX120000000Y85000000D01*\nM02*")

        def rotate(text):
            rows = text.splitlines()
            cells = rows[1].split(",")
            cells[5] = str((int(cells[5]) + 90) % 360)
            rows[1] = ",".join(cells)
            return "\n".join(rows) + "\n"

        tamper("pin", "sense", "B_Cu.gbr", alter)
        tamper(
            "mirror",
            "sense",
            "placement.csv",
            lambda s: re.sub(
                r",B,(\d+),", lambda m: f",B,{46000 - int(m[1])},", s, count=1
            ),
        )
        tamper("angle", "sense", "assembly.csv", rotate)
        tamper("covered_mechanical", "sense", "In1_Cu.gbr", stroke)
        tamper(
            "missing_polarity",
            "sense",
            "B_Silk.gbr",
            lambda s: s[: s.rfind("\nD")] + "\nM02*\n",
        )
        tamper("dnp_paste", "sense-variant", "B_Paste.gbr", stroke)
        tamper("npth", "sense", "NPTH.drl", lambda s: s.replace("NON_PLATED", "PLATED"))
        tamper("pth", "sense", "PTH.drl", lambda s: s.replace("PLATED", "NON_PLATED"))
        tamper("slot", "sense", "PTH_Slots.drl", lambda s: s.replace("G00X", "G00X8"))
        tamper("cross_unit", "sense-panel", "F_Cu.gbr", stroke)
        tamper(
            "unit_delta",
            "sense-panel",
            "panel.json",
            lambda s: s.replace('"delta":[', '"delta":[1', 1),
        )
        tamper(
            "probe",
            "industrial",
            "fixture.csv",
            lambda s: (
                s.replace(",1200,", ",100,")
                if ",1200," in s
                else s.replace(",600,", ",100,")
            ),
        )
        tamper(
            "short_production",
            "batch-10",
            "cost.json",
            lambda s: s.replace('"production":', '"production":1', 1),
        )
        tests["resealed"] = sum(x == "rejected_after_reseal" for x in tests.values())
    b.save(out / "faults.json", tests)
    print(len(tests), "records including", tests["resealed"], "re-sealed corruptions")


if __name__ == "__main__":
    b.EXE = Path(sys.argv[1]).resolve()
    main(Path(sys.argv[2]))
