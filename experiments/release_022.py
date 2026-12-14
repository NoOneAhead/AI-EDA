"""Maintainer gate over measured logs, independent CAM, source freeze and raw results."""

import re
import subprocess
import json
import os
from pathlib import Path
from xml.etree import ElementTree
from freeze_021 import core
from run_022 import EXE, OUT22, read, write, sha, verify
from common_017 import example
import eco_017

K = Path("build/h22")


def check():
    assert __debug__ and subprocess.check_output([EXE, "-V"]).strip() == b"aieda 0.22.0"
    after = core()
    assert read(OUT22 / "freeze-before.json") == after
    write(OUT22 / "freeze-after.json", after)
    engine = sha(Path(EXE))

    def count(f):
        log = (K / f).read_text()
        assert "test result: FAILED" not in log and "error:" not in log
        return sum(map(int, re.findall(r"test result: ok. (\d+) passed", log)))

    debug = count("debug.log")
    release = count("opt.log")
    assert (
        debug == release
        and release >= 202
        and "Finished" in (K / "lint.log").read_text()
    )
    assert not (K / "fmt.log").read_text().strip()

    def get(name):
        return read(K / (name + ".json"))

    hist = {}
    a = get("final/archive16/validation")["counts"]
    assert a["cases"] == a["passed"] == 154
    hist["16"] = a
    for key, f, expected in [
        ("17", "final/archive17/cases", 198),
        ("18", "final/results18/cases", 238),
        ("19", "reg19/cases", 248),
        ("20", "reg20/cases", 336),
        ("21", None, 468),
    ]:
        v = get(f) if f else read(OUT22 / "regression21.json")
        assert v["passed"] == expected
        assert v.get("engine", engine) == engine
        if key == "19":
            assert set(v["failed"]) == {f"touchstone-{i}" for i in range(113, 125)}
        hist[key] = dict(
            passed=v["passed"],
            total=v.get("total", v.get("count")),
            failures=v.get("failed", []),
        )
    raw = get("eco-current")
    legacy = get("final/archive17/eco")
    old = legacy["comparisons"]
    extra = legacy["dependent_preflight"]
    assert all(r["same"] for r in old + extra)
    assert all(r["status"] == "rejected" for r in old if r["eco"] == "capacitor")
    by_product = {
        r["product"]: r["status"] for r in raw["comparisons"] if r["eco"] == "capacitor"
    }
    assert by_product == {
        **{f"{i}ch": "qualification_required" for i in range(1, 9)},
        "gateway": "review_required",
        "independent": "review_required",
    }
    _, k, v = next(z for z in eco_017.proposals() if z[0] == "capacitor")
    src = dict(
        product=eco_017.result(example("products"))["1ch"],
        trial=get("final/archive17/engineering")["results"]["1ch"]["trial"],
        definitions={k: v},
    )
    x = []
    for exe in [Path(os.getenv("AIEDA_021", "build/h22/base.exe")), Path(EXE)]:
        resp = json.loads(
            subprocess.check_output(
                [exe, "family", "-"],
                input=json.dumps(dict(op="build", design=src)).encode(),
            )
        )
        x.append(dict(exe=sha(exe), geometry=resp["geometry"], status=resp["status"]))
    assert x[0]["geometry"] == x[1]["geometry"] and all(
        t["status"] == "qualification_required" for t in x
    )
    hist["17"]["eco"] = dict(
        frozen17=dict(matched=len(old), dependents=len(extra)),
        shipping21=dict(
            legacy_expectation="failed: capacitor is now present",
            one_channel=x,
            status_by_product=by_product,
        ),
    )
    cases = read(OUT22 / "cases.json")
    assert (
        not cases["failures"]
        and cases["engine"] == engine
        and len(cases["rows"]) >= 200
    )
    assert len({v["id"] for v in cases["rows"]}) == cases["total"] and all(
        v["ok"] for v in cases["rows"]
    )
    boards = {}
    for k in "ABCE":
        folder = OUT22 / k
        a = read(folder / "result.json")
        assert (
            a["geometry_drc"] and a["erc"] and a["ok"] and a["nets"] == a["connected"]
        )
        assert a["escaped_confirmed"] == a["balls"]
        if k == "B":
            assert a["laser"] > 0
        assert verify(folder / "cam", a["board"], a["routes"]) == read(
            folder / "verified.json"
        )
        assert abs(a["field"]["heat_balance_w"]) < 1e-6
        boards[k] = {
            name: a[name]
            for name in [
                "stack",
                "nets",
                "connected",
                "balls",
                "escaped_confirmed",
                "via",
                "laser",
                "length_um",
                "key",
                "return_risk",
            ]
        }
    stress = read(OUT22 / "stress.json")
    assert len({(x["layers"], x["type"], x["search_budget"]) for x in stress}) == 70
    assert (
        read(OUT22 / "thermal.json")["threshold_K"] == 0.5
        and len(read(OUT22 / "thermal.json")["rows"]) == 7
    )
    assert len(read(OUT22 / "contacts.json")) == 3
    assert all(
        (OUT22 / h).is_file()
        for h in re.findall(
            '(?:src|href)="([^#"]+)"', (OUT22 / "index.html").read_text(encoding="utf8")
        )
    )
    for p in OUT22.rglob("*.svg"):
        ElementTree.parse(p)
    summary = dict(
        engine=engine,
        hardware=False,
        qualified=False,
        cam=4,
        checks=cases["total"],
        cam_faults=sum(
            "-CAM-" in x["id"] or x["id"] == "graph-attack" for x in cases["rows"]
        ),
        core=after["sha256"],
        debug=debug,
        release=release,
        history=hist,
        boards=boards,
        stress_all=sum(s["summary"]["ok"] for s in stress),
        thermal32=read(OUT22 / "thermal.json")["passed"],
    )
    write(OUT22 / "verification.json", summary)
    files = {
        p.relative_to(OUT22).as_posix(): sha(p)
        for p in OUT22.rglob("*")
        if p.is_file() and p.name != "inventory.json"
    }
    write(OUT22 / "inventory.json", dict(engine=engine, files=files))
    print(debug, release, len(files), summary["checks"], summary["stress_all"])


if __name__ == "__main__":
    check()
