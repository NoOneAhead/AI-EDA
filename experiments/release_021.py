"""Generate a strict release manifest from executed test receipts. Do not rewrite historical output."""

import collections
import re
from pathlib import Path

from component21 import DEST, EXE, digest, read, require, save
from freeze_021 import core

OUTPUT = Path("output/v0.21.0")
K = Path("build/k21")


def written(p):
    return read(K / (p + ".json"))


def tests(log):
    s = (K / log).read_text(encoding="utf8")
    require("test result: FAILED" not in s and "error:" not in s, log)
    return sum(map(int, re.findall(r"test result: ok\. (\d+) passed", s)))


def run():
    x = read(OUTPUT / "coverage.json")
    e = digest(EXE)
    require(
        e == x["engine"] and digest(DEST) == x["sha256"] == digest(K / "repeat.sqlite"),
        "profile",
    )
    require(
        all(
            read(OUTPUT / f"freeze/{s}.json")["files"] == core()["files"]
            for s in ["before", "pre_board", "after"]
        ),
        "engine drift",
    )
    require(read(OUTPUT / "freeze/outcome.json")["success"] == 9, "holdout")
    d = read(OUTPUT / "cases.json")
    expected = digest("examples/component21/oracles.json")
    require(
        d["engine"] == e
        and d["total"] == d["passed"] == 468
        and d["oracles"] == expected,
        "gate",
    )
    h = written("final/archive16/validation")["counts"]
    a = written("final/archive17/cases")
    hist = written("final/archive17/migration")
    b = written("final/results18/cases")
    c = written("reg19/cases")
    old = written("final20/cases")
    assert (
        h["cases"] == h["passed"] == 154
        and a["count"] == a["passed"] == 198
        and b["total"] == b["passed"] == 238
    )
    assert (
        c["passed"] == 248
        and c["count"] == 260
        and c["failed"] == [f"touchstone-{i}" for i in range(113, 125)]
    )
    assert (
        old["passed"] == old["total"] == 336
        and old["engine"] == a["sha256"] == b["engine"] == e
    )
    restored = {
        k: sum(i[k] for i in hist.values())
        for k in ("original", "recovered", "restored", "nc")
    }
    assert restored["restored"] == restored["original"] == 969
    rust = [tests(p) for p in ("debugfinal.log", "optimized.log")]
    assert rust[0] == rust[1] >= 198
    boards = {}
    for p in sorted(OUTPUT.glob("[AB]/*/report.json")):
        r = read(p)
        require(
            r["engine"] == e
            and r["software"]
            and r["independent"]["cam_verified"]
            and not r["hardware"]
            and not r["approved"],
            str(p),
        )
        boards[p.parent.relative_to(OUTPUT).as_posix()] = dict(
            source=r["sha256"],
            mechanical=r["mechanical"]["counts"],
            manufacturing=r["manufacture"]["status"],
            cam=r["independent"]["cam_verified"],
        )
    require(len(boards) == 7, "boards")
    rows = [read(p) for p in sorted((OUTPUT / "C").glob("*/*.json"))]
    require(
        len(rows) == 32
        and all(
            not r["approved"]
            and r["layout"]["erc"] == "pass"
            and r["layout"]["constraints"]["hard"] == "pass"
            for r in rows
        ),
        "ECO",
    )
    require(
        all(not v["approved"] for v in read(OUTPUT / "D/modules.json")),
        "industrial release",
    )
    grids = {}
    for s in ["p06", "A"]:
        z = read(OUTPUT / f"thermal/{s}-sensitivity.json")
        steps = z["results"]
        for t in steps:
            require(
                t["status"] == "computed"
                and t["numeric"]["converged"]
                and t["numeric"]["mapping_w"] < 1e-7
                and t["numeric"]["thermal_w"] < 1e-7
                and t["observation"]["junction_c"] is None,
                "thermal",
            )
        grids[s] = dict(
            final=steps[-1]["metrics"]["max_c"],
            threshold=z["threshold_k"],
            last_transitions=[t["delta_k"] for t in steps[-3:]],
            max_mapping_w=max(t["numeric"]["mapping_w"] for t in steps),
        )
    gaps = [
        r["delta_from_last_valid_k"]
        for r in read(OUTPUT / "thermal/A-confirm.json")["results"]
    ]
    require(
        max(max(i) for i in gaps) > 0.5
        and not read(OUTPUT / "thermal/A-focus.json")["results"][-1]["metrics"],
        "retain contrary evidence",
    )
    criteria = read(OUTPUT / "criteria.json")
    require(
        criteria["B/ldo"]["failed"] == ["efficiency"],
        "keep original efficiency failure",
    )
    results = dict(
        engineering_failures={
            k: r["failed"] for k, r in criteria.items() if r["failed"]
        },
        engine=e,
        rust_debug=rust[0],
        rust_release=rust[1],
        total=d["total"],
        passed=d["passed"],
        oracles=expected,
        v016=h,
        v017=a["passed"],
        migration=restored,
        v018=b["passed"],
        v019=c["passed"],
        open_v019=c["failed"],
        v020=old["passed"],
        boards=boards,
        eco=collections.Counter(r["manufacture"]["status"] for r in rows),
        thermal=grids,
        unresolved_grid_A=gaps,
        engineering_release=False,
        measured=False,
    )
    save(OUTPUT / "verification.json", results)
    files = {
        f.relative_to(OUTPUT).as_posix(): digest(f)
        for f in sorted(OUTPUT.rglob("*"))
        if f.is_file() and f != OUTPUT / "inventory.json"
    }
    save(
        OUTPUT / "inventory.json",
        dict(version="0.21.0", library=digest(DEST), engine=e, files=files),
    )
    print("validated", len(files), "files", digest(OUTPUT / "inventory.json"))


if __name__ == "__main__":
    run()
