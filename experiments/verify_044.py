"""Reproduce sensor, manufacturing and harness checks on the release executable."""

from pathlib import Path
from copy import deepcopy
import sys
from common_024 import EXE, run, read, save, sha
from hardware_037 import call, tokenizer, mcp
from verify_041 import python
import verify_043 as old
import sensor_parts_044 as audit

EXAMPLES = Path("examples/acceptance")


def configure(root):
    global ROOT, OUT, S, W
    ROOT = root
    OUT = root / "results"
    S = OUT / "sensor"
    W = OUT / "wire"
    old.configure(root)


def previous():
    import schedule_044

    schedule_044.previous()


def sensor():
    python("sensor_044", "--exe", EXE, "--out", S)
    python("sensor_matrix_044", "--exe", EXE, "--out", S / "matrix.json")
    proof = {}
    for case in [
        "assembly",
        "post-accuracy",
        "post-burden",
        "variant-IIII",
        "variant-I",
        "variant-V",
        "variant-IV",
        "variant-IVV",
        "variant-VVVV",
    ]:
        value = read(S / (case + ".json"))
        folder = S / "cam" if case == "assembly" else None
        checked = audit.verify(
            S / (case + ".source.json"),
            Path("library/sensor/parts.json"),
            S / (case + ".json"),
            folder,
        )
        save(S / (case + ".audit.json"), checked)
        assert checked["geometry"] == "PASS" and checked["binding"] == "PASS"
        assert not checked["qualified"] and not checked["measured"]
        assert value["geometry_ok"] and not value["open"]
        assert checked["acceptance"] == (
            "FAIL" if case.startswith("post-") else "UNKNOWN"
        )
        assert value["ok"] == (checked["acceptance"] == "UNKNOWN")
        if folder:
            assert checked["cam"] == "PASS"
        for row in value["trials"]:
            assert row.get("expanded", 0) <= 350000
            if "plane_retry" in row:
                assert row["plane_retry"]["repair_work"] <= row["expanded"]
        proof[case] = dict(
            connected=value["connected"],
            parts=value["parts"],
            nets=value["nets"],
            status=value["status"],
            source=sha(S / (case + ".source.json")),
            design=sha(S / (case + ".json")),
            audit=sha(S / (case + ".audit.json")),
            cam=checked["cam"],
            model=value["board_screen"]["status"],
        )
    # Independent negative test. A shared ground can raise actual
    # reference voltage. Reject a signed-drop formula for symmetric limits.
    four = read(S / "variant-IIII.json")
    cells = [
        (t, l)
        for t, l in zip(
            four["board_screen"]["terminals"],
            four["recommended_conditions"]["loads"],
            strict=True,
        )
        if t["feed_mv"] + t["return_mv"] < 0
    ]
    assert cells
    t, l = cells[0]
    t["drop_margin_mv"] = (
        l["voltage_v"] * 1000 * four["recommended_conditions"]["max_drop_fraction"]
        - t["feed_mv"]
        - t["return_mv"]
    )
    save(S / "asymmetric.json", four)
    try:
        audit.verify(
            S / "variant-IIII.source.json",
            Path("library/sensor/parts.json"),
            S / "asymmetric.json",
        )
    except audit.AuditError as bad:
        assert bad.code == "NUMBER" and "terminal margin" in str(bad)
    else:
        raise AssertionError("overstated reverse margin accepted")
    save(
        S / "checks.json",
        dict(engine=sha(EXE), cases=proof, qualified=False, measured=False),
    )


def brief():
    q = read(EXAMPLES / "sensor-brief.json")
    spec = read(EXAMPLES / "sensor.json")
    r = run(dict(q, stage="compile"))
    assert r["spec"] == {k: v for k, v in spec.items() if k != "detail"}
    root = OUT / "sensor-brief"
    root.mkdir(parents=True, exist_ok=True)
    d, cost = call(EXE, dict(q, detail=True), root / "cam")
    assert d["ok"] and not d["qualified"] and d["artifact"]["status"] == "review_export"
    save(root / "result.json", d)
    design = d["design"]
    copper = design["solution"]
    candidate = d["review"]["candidate"]
    assert all(candidate[k] == copper[k] for k in ["board", "routes"])
    assert d["review"]["power"]["source"] == "sensor_recomputed"
    assert (
        abs(
            d["review"]["power"]["worst_fraction"]
            - design["board_screen"]["worst_fraction"]
        )
        < 1e-11
    )
    small, bytes_used = mcp(EXE, q, tokenizer())
    assert small["ok"] and small["key"] == design["key"] and "design" not in small
    assert small["board_screen"] == d["board_screen"]
    holds = {}
    for label, text, why in [
        ("excess", q["text"].replace("≤1%", "≤0.1%"), "sensor_constraints"),
        ("burden", q["text"].replace("≤4 V", "≤2 V", 1), "sensor_constraints"),
        (
            "post",
            q["text"].replace(
                "≤1%",
                "≤"
                + str(
                    50
                    * (
                        design["input_error"]["worst_fraction"]
                        + design["board_screen"]["worst_fraction"]
                    )
                )
                + "%",
            ),
            "sensor_board_blocked",
        ),
    ]:
        path = root / label
        fail = run(dict(q, text=text), path)
        assert not fail["ok"] and not path.exists() and why in fail["holds"]
        assert fail["artifact"]["status"] == "blocked"
        holds[label] = fail
    # A client cannot turn the original ok flag into proof after a changed
    # electrical requirement, even with old self-reported positive margins.
    changed = deepcopy(design)
    changed["sensor_spec"]["max_error_fraction"] = 0.5 * (
        design["input_error"]["worst_fraction"]
        + design["board_screen"]["worst_fraction"]
    )
    changed["recommended_conditions"]["loads"] = []
    failed = run(dict(op="fabrication_review", design=changed), root / "stale")
    assert (
        not failed["ok"]
        and "sensor_board_budget" in failed["holds"]
        and not (root / "stale").exists()
    )
    assert failed["power"]["error_margin_fraction"] < 0
    holds["stale"] = failed
    del changed["sensor_spec"]
    invalid = run(dict(op="fabrication_review", design=changed), strict=False)
    assert "sensor spec required" in invalid["error"]
    holds["missing_source"] = invalid
    save(
        root / "summary.json",
        dict(
            engine=sha(EXE),
            source=sha(EXAMPLES / "sensor-brief.json"),
            result=sha(root / "result.json"),
            cli=cost,
            mcp=bytes_used,
            reply=small,
            blocked=holds,
        ),
    )


def wire():
    python("interconnect_044", "--exe", EXE, "--out", W)
    for name in [
        "nested",
        "switched",
        "pinned",
        "two-0",
        "two-1",
        "reversed-0",
        "reversed-1",
        "active",
    ]:
        args = [
            "--input",
            W / (name + ".source.json"),
            "--response",
            W / (name + ".json"),
            "--out",
            W / (name + ".audit.json"),
        ]
        if name == "nested":
            args += ["--materialized", W / "active.source.json"]
        if name in ["nested", "switched"]:
            args += ["--faults"]
        python("harness_parts_044", *args)
        check = read(W / (name + ".audit.json"))
        assert not check["qualified"] and not check["measured"]
        assert check["response_sha256"] == sha(W / (name + ".json"))
    q = read(EXAMPLES / "interconnect.json")
    q["detail"] = False
    result, metrics = mcp(EXE, q, tokenizer())
    assert result["wiring_ok"] and not result["ok"] and not result["qualified"]
    assert result["key"] == read(W / "summary.json")["key"]
    save(W / "replay.json", dict(engine=sha(EXE), request=q, mcp=metrics, reply=result))


def current():
    sensor()
    brief()
    wire()


def gate(version="0.44.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    timing = OUT / "integrated_schedule.json"
    assert read(timing)["engine"] == sha(EXE)
    v["files"][timing.relative_to(ROOT).as_posix()] = sha(timing)
    short = read(OUT / "sensor-brief/summary.json")
    checks = read(S / "checks.json")
    rec = read(W / "replay.json")
    matrix = read(S / "matrix.json")
    assert (
        v["engine"]
        == short["engine"]
        == checks["engine"]
        == rec["engine"]
        == matrix["exe_sha256"]
        == sha(EXE)
    )
    assert len(matrix["ordered_inputs"]) == 30 and len(matrix["infeasible"]) == 4
    assert len(checks["cases"]) == 9 and checks["cases"]["assembly"]["cam"] == "PASS"
    assert len(short["blocked"]) == 5
    assert short["result"] == sha(OUT / "sensor-brief/result.json")
    assert short["reply"]["key"] == read(S / "assembly.json")["key"]
    for folder in [S, OUT / "sensor-brief"]:
        for name, digest in read(folder / "cam/manifest.json").items():
            assert sha(folder / "cam" / name) == digest
    assert read(S / "cam/manifest.json") == read(OUT / "sensor-brief/cam/manifest.json")
    summary = read(W / "summary.json")
    h = read(W / "nested.audit.json")
    assert (
        len(summary["tests"]) >= 23
        and len(h["system_faults"]) >= 55
        and len(h["part_faults"]) >= 59
    )
    assert (
        h["system"]["terminals"] == summary["contacts"] == 20
        and summary["housings"] == 6
    )
    assert rec["reply"]["status"] == "electrical_hold"
    for path in [W, S, OUT / "sensor-brief"]:
        for p in sorted(path.rglob("*.json")):
            v["files"][p.relative_to(ROOT).as_posix()] = sha(p)
    v["interconnect"] = dict(
        status=rec["reply"]["status"],
        contacts=summary["contacts"],
        holds=summary["holds"],
    )
    v["sensor_interface"] = checks["cases"]
    save(OUT / "validation.json", v)
    print(v["sensor_interface"], v["interconnect"], flush=True)


configure(Path("build/s44"))
if __name__ == "__main__":
    actions = {f.__name__: f for f in (previous, sensor, brief, wire, current, gate)}
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_044.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        previous()
        current()
        gate()
    else:
        actions[sys.argv[1]]()
