"""Reconstruct one public project without compiler-side identities or repair instructions."""

from pathlib import Path
import argparse
import json
import subprocess
from common_024 import EXE, run, read, save, sha
from verify_041 import python
import branch_048 as branch
import cold_052 as cold
import contract_052 as ledger


def resolve(root, exe):
    p = root / "cold/initial/package"
    source = read(p / "source.json")
    deck = source["laminate"]
    python(
        "process_window_052", "--package", p, "--out", root / "process.json", "--mutate"
    )
    python(
        "fixture_window_052", "--package", p, "--out", root / "fixture.json", "--mutate"
    )
    python("mcu_fab_052", "--package", p, "--out", root / "fab", "--mutate")
    python("mcu_erc_052", "--package", p, "--out", root / "erc", "--mutate")
    python(
        "supply_review_052",
        "--source",
        p / "source.json",
        "--exe",
        exe,
        "--out",
        root / "dc.json",
    )
    python(
        "clock_contract_052",
        "--exe",
        exe,
        "--package",
        p,
        "--out",
        root / "clock",
        "--revised",
        "--face-um",
        str(deck["face_um"]),
        "--er",
        str(deck["face_er"]),
        "--mutate",
    )
    python(
        "clock_limits_052",
        "--package",
        p,
        "--results",
        root / "clock",
        "--out",
        root / "limits.json",
        "--mutate",
    )
    python(
        "mcu_modes_052",
        "--exe",
        exe,
        "--source",
        p / "source.json",
        "--out",
        root / "modes.json",
    )
    python(
        "mcu_duty_052",
        "--package",
        p,
        "--dc",
        root / "dc.json",
        "--modes",
        root / "modes.json",
        "--out",
        root / "duty.json",
    )
    python("heat_review_052", "--package", p, "--exe", exe, "--out", root / "heat")
    print("independent reviews", source["key"], flush=True)


def integrity(root, exe):
    names = dict(
        receipt="cold/initial/package/receipt.json",
        electrical="erc/electrical.json",
        fabrication="fab/fabrication.json",
        fixture="fixture.json",
        process="process.json",
        supply="dc.json",
        clock="clock/contract.json",
        limits="limits.json",
        modes="modes.json",
        duty="duty.json",
        cold="cold/cold.json",
        edit="branch/summary.json",
        heat="heat/summary.json",
    )
    save(root / "inputs.json", names)
    v = ledger.audit(root, names)
    assert v["engine"] == sha(exe)
    p = root / "cold/initial/package"
    r = read(p / "receipt.json")
    d = read(p / "source.json")
    assert (
        r["signal_check"] == d["signal_check"] and d["timing"]["parent"] == v["board"]
    )
    assert (
        abs(
            r["signal_check"]["rate_margin_hz"]
            - v["records"]["M07"]["evidence"]["frequency_margin_hz"]
        )
        < 1e-6
    )
    assert (
        d["timing"]["contract"]["limits"]["nominal_pullup"]
        == d["timing"]["bus"]["pull_ohm"]
    )
    assert sha("library/laminate/choices.json") == d["stock_provenance"]["sha256"]
    assert d["laminate"] in read("library/laminate/choices.json")["choices"]
    modes = read(root / "modes.json")
    assert modes["source_sha256"] == sha(p / "source.json") and modes["negative_tests"]
    assert {k["mode"] for k in modes["scenarios"]} == {
        "source_test_current",
        "source_cmos_split",
        "capacitive",
    }
    assert all(
        result["solved"]["board"] == v["board"] and result["solved"]["converged"]
        for c in modes["scenarios"]
        for result in c["runs"]
    )
    v["mode_sensitivity"] = {
        c["mode"]: [r["solved"]["max_rise_k"] for r in c["runs"]]
        for c in modes["scenarios"]
    }
    v["modes_sha256"] = sha(root / "modes.json")
    assert read(root / "limits.json")["design_key"] == v["board"]
    assert read(root / "heat/summary.json")["case"] == next(
        k["stress"]
        for a in r["earlier_attempts"]
        if a["stage"] == "copper" and a["ok"]
        for k in a["trials"]
        if k["ok"]
    )
    # The same evidence may be independently bound to the cold copy only
    # when the complete inputs, copper and output hashes agree.
    failures = {}
    q = read(root / "cold/initial/input.json")
    for label, job in {
        "manual": dict(q, brief=dict(q["brief"], recover=True)),
        "shape": dict(q, brief=dict(q["brief"], placement=[])),
        "coordinates": dict(q, board={}),
        "unbudgeted": dict(
            q, common=dict(q["common"], budget=dict(q["common"]["budget"], time_s=0))
        ),
        "wrong_rule": dict(q, common=dict(q["common"], min_finished_via_mm=2.0)),
        "signoff": dict(q, common=dict(q["common"], certified=True)),
    }.items():
        ans = run(job, root / label, strict=False, exe=exe)
        assert ans.get("error") and not (root / label).exists(), label
        failures[label] = ans["error"]
    deltas = {}
    # Same board, different routing. A key-only check would accept this.
    alt = read(root / "clock/alternate.source.json")
    alt["design"]["routes"][0]["lines"].reverse()
    if alt["design"]["routes"] == d["routes"]:
        alt["design"]["routes"].reverse()
    try:
        ledger.route_binding(
            read(p / "design.json"),
            d,
            r,
            read(root / "clock/alternate.json"),
            alt,
            read(root / "heat/summary.json"),
        )
    except ValueError as exc:
        assert "clock route mismatch" in str(exc)
        deltas["same_board_foreign_routes"] = str(exc)
    assert "same_board_foreign_routes" in deltas
    for field, patch in (
        ("program", dict(engine="0" * 64)),
        ("revision", dict(revision="0" * 64)),
        ("candidate", dict(board="0" * 64)),
        ("coverage", dict(records={})),
    ):
        try:
            if field == "coverage":
                ledger.ledger(patch["records"], v["records"])
            elif field == "program":
                ledger.budget(
                    read(root / names["cold"]), root / "cold", q, r, patch["engine"]
                )
            elif field == "candidate":
                ledger.match_design(d, dict(d, **patch))
            else:
                assert not ledger.budget(
                    read(root / names["cold"]),
                    root / "cold",
                    q,
                    dict(r, **patch),
                    v["engine"],
                )
                deltas[field] = "different receipt revision"
        except ValueError as exc:
            deltas[field] = str(exc)
        assert field in deltas
    v.update(rejections=failures | deltas)
    save(root / "contract.json", v)
    print(
        json.dumps(
            {
                k: v[k]
                for k in (
                    "status",
                    "revision",
                    "counts",
                    "closed",
                    "new",
                    "regressions",
                )
            }
        ),
        flush=True,
    )
    return v


def project(project, exe, root):
    assert __debug__ and not root.exists()
    root.mkdir(parents=True)
    r = cold.run(project, exe, root / "cold")
    if not r["within_budget"] or not r["repeated"]:
        raise RuntimeError("No budgeted stable revision. Preserve both raw outcomes.")
    resolve(root, exe)
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            branch.verify(
                branch.Client(proc),
                read(root / "cold/initial/input.json"),
                exe,
                root / "branch",
            )
        finally:
            proc.stdin.close()
    return integrity(root, exe)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--project", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    project(args.project, args.exe.resolve(), args.out)
