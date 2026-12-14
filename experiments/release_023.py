"""Release gate. Run in a checkout with isolated historical logs and original input decks."""

from pathlib import Path
from collections import Counter
from xml.etree import ElementTree
from html.parser import HTMLParser
import subprocess
import re
from stress_023 import ROOT, WORK, read, save, EXE, sha, requests, encode, hashlib
from freeze_021 import core
from run_023 import check_cam


def check():
    assert __debug__ and subprocess.check_output([EXE, "-V"]).strip() == b"aieda 0.23.0"
    engine = sha(Path(EXE))
    assert (
        core() == read(ROOT / "freeze-before.json") == read(ROOT / "freeze-after.json")
    )
    assert engine == read(ROOT / "holdout-proof.json")["engine"]
    assert (
        read(ROOT / "holdout-intake.json")["board"]
        == read(Path("examples/route23/F.json"))["board"]
    )

    def log(f):
        return (WORK / (f + ".log")).read_text()

    def count(f):
        t = log(f)
        assert "test result: FAILED" not in t and "error:" not in t
        return sum(int(x) for x in re.findall(r"test result: ok. (\d+) passed", t))

    debug, release = count("debug"), count("release")
    assert (
        debug == release >= 206 and "Finished" in log("lint") and not log("fmt").strip()
    )
    boards = {}
    for k in "ABCDEF":
        x = ROOT / k
        a = read(x / "result.json")
        assert (
            a["ok"] and a["geometry_drc"] and a["erc"] and a["connected"] == a["nets"]
        )
        if k != "A":
            assert not a["board"]["probes"] and not any(r["probe"] for r in a["routes"])
        report = read(x / "verified.json")
        assert not any(r["warnings"] for r in report["drills"])
        assert dict(check_cam(x / "cam", a), drills=report["drills"]) == report
        assert (x / "perf.json").exists() and read(x / "perf.json")["summary"][
            "bytes"
        ] <= 2048
        boards[k] = dict(
            nets=a["nets"],
            holes=report["holes"],
            cam=report["status"],
            layers=a["stack"],
            via=a["via"],
            balls=a["balls"],
            exits=a["diagnostic"]["physical_balls"],
            leaving=a["diagnostic"]["nets_leaving_body"],
        )
    assert len(read(ROOT / "D/result.json")["coupled"]) == 2
    assert all(read(ROOT / k / "field.json")["result"]["ok"] for k in "BCE")
    assert sum(len(s["drills"]) for s in read(ROOT / "G90.json").values()) == 11
    assert all(
        not r["warnings"] for v in read(ROOT / "G90.json").values() for r in v["drills"]
    )
    assert all(r["ok"] for r in read(ROOT / "cases.json")["rows"])
    cases = read(ROOT / "cases.json")
    assert not cases["failures"] and cases["total"] >= 300 and cases["engine"] == engine
    inputs = {key: hashlib.sha256(encode(q)).hexdigest() for key, q, _ in requests()}
    perf = {}
    for mode in ["base", "guided", "single", "matched", "quality", "flat"]:
        v = read(ROOT / f"A/{mode}.json")
        if mode != "base":
            assert engine == v["engine"]
        assert len(inputs) == len(v["cases"]) == 70
        assert inputs == {
            (r["type"], r["layers"], r["budget"]): r["digest"] for r in v["cases"]
        }
        group = {}
        for n in [1200, 20000]:
            rows = [r for r in v["cases"] if r["budget"] == n]
            x = [r["summary"] for r in rows]
            assert len(x) == 35 and sum(a["nets"] for a in x) == 6220
            s = v["summary"][str(n)]
            assert s["expanded"] == sum(a["expanded"] for a in x)
            assert s["connected"] == sum(a["connected"] for a in x) and s[
                "solved"
            ] == sum(a["ok"] for a in x)
            group[n] = dict(
                **s,
                search_us=sum(a["search_us"] for a in x),
                via=sum(a["via"] for a in x),
                length_um=sum(a["length_um"] for a in x),
                peak_sample=max(a["perf"]["peak_bytes"] for a in rows),
                best={
                    k: max(r["summary"]["connected"] for r in rows if r["type"] == k)
                    for k in ("8", "12", "16", "20")
                },
            )
        perf[mode] = group
    assert (
        perf["base"][20000]["connected"] == 4557 and perf["base"][20000]["solved"] == 9
    )
    for mode, goal in [("guided", 18), ("quality", 25)]:
        s = perf[mode][20000]
        assert s["connected"] >= 0.85 * 6220 and s["solved"] >= goal
        assert (
            s["best"]["12"] == 144
            and s["best"]["16"] == 256
            and s["best"]["20"] >= (380 if mode == "guided" else 400)
        )
    match = read(ROOT / "matched-cpu.json")
    assert match["new"] == engine and len(match["rows"]) == 35
    assert all(r["new"]["result"]["expanded"] <= r["limit"] for r in match["rows"])
    for k in ["cross", "fixed"]:
        v = read(ROOT / ("thermal-" + k + ".json"))
        assert v["threshold_K"] == 0.5 and len(v["rows"]) == (7 if k == "cross" else 10)
        assert all(
            r["temps"] and r["simulation"]["numeric"]["converged"] for r in v["rows"]
        )
    hist = {}

    def get(f):
        return read(WORK / (f + ".json"))

    raw = get("final/archive16/validation")["counts"]
    assert raw["cases"] == raw["passed"] == 154
    hist["16"] = raw
    for key, f, expected in [
        ("17", "final/archive17/cases", 198),
        ("18", "final/results18/cases", 238),
        ("19", "reg19/cases", 248),
        ("20", "reg20/cases", 336),
        ("21", None, 468),
    ]:
        v = get(f) if f else read(ROOT / "regression21.json")
        assert v["passed"] == expected and v.get("engine", engine) == engine
        if key == "19":
            assert set(v["failed"]) == {f"touchstone-{i}" for i in range(113, 125)}
        hist[key] = dict(
            passed=expected,
            total=v.get("total", v.get("count")),
            failed=v.get("failed", []),
        )
    prev = read(ROOT / "regression22.json")
    assert prev["total"] == 338 and not prev["failures"]
    hist["22"] = dict(passed=338, total=338)
    for p in ["final/archive17", "ship17"]:
        v = get(p + "/eco")
        assert all(r["same"] for r in v["comparisons"] + v["dependent_preflight"])
        statuses = {
            r["product"]: r["status"]
            for r in v["comparisons"]
            if r["eco"] == "capacitor"
        }
        assert len(statuses) == 10
        if p == "ship17":
            assert Counter(statuses.values()) == {
                "qualification_required": 8,
                "review_required": 2,
            }
        else:
            assert set(statuses.values()) == {"rejected"}
        hist["17"][p] = statuses
    for f in ROOT.rglob("*.svg"):
        ElementTree.parse(f)

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            for k, a in attrs:
                if k in ("href", "src") and not a.startswith("#"):
                    assert (ROOT / a).is_file(), a

    Links().feed((ROOT / "index.html").read_text(encoding="utf8"))
    save(
        ROOT / "acceptance.json",
        dict(
            engine=engine,
            debug=debug,
            release=release,
            history=hist,
            tests=cases["total"],
            boards=boards,
            bench=perf,
            physical_hardware=False,
            manufacturing_qualified=False,
        ),
    )
    files = {
        f.relative_to(ROOT).as_posix(): sha(f)
        for f in sorted(ROOT.rglob("*"))
        if f.is_file() and f.name != "inventory.json"
    }
    save(ROOT / "inventory.json", dict(engine=engine, files=files))
    print("release gate", debug, release, cases["total"], len(files), engine)


if __name__ == "__main__":
    check()
