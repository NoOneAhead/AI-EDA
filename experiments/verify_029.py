"""Single-owner integration checks. Use separate scratch space for all outputs."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from acceptance_029 import OUT, OLD, PE, BASE, sha, save, read, frozen
from common_024 import run, enc

WORK = Path("build/s29")
REFERENCE = Path("examples/acceptance/passive.json")


def script(name, *args):
    print(name, *args, flush=True)
    subprocess.run(
        [sys.executable, Path("experiments") / f"{name}_029.py", *args], check=True
    )


def design():
    request = read(REFERENCE)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        folder = Path(tmp) / "cam"
        v = run(dict(request, detail=True), folder)
        assert v["ok"] and v["erc"] == "pass" and v["qualified"] is False
        assert v["selected"]["source_sha256"] == sha(folder / "source.board")
        assert v["design"]["text"].encode() == (folder / "source.board").read_bytes()
        assert v["feasible"] == sum(t["ok"] for t in v["trials"])
        assert v["attempts"] == len(v["trials"]) and v["attempts"] >= 2
        expected = min(
            (t["vias"], t["length_um"], t["index"]) for t in v["trials"] if t["ok"]
        )
        assert expected == tuple(
            v["selected"][k] for k in ("vias", "length_um", "index")
        )
        assert all(
            (folder / f).exists()
            for f in ("board.svg", "schematic.svg", "bom.csv", "placement.csv")
        )
        compact = run(request)
        assert compact["selected"] == v["selected"] and len(enc(compact)) <= 2048
        assert "design" not in compact and "trials" not in compact
        verify = [PE, "verify", folder]
        verified = json.loads(subprocess.check_output(verify))
        assert verified["status"] == v["export"]["readback"]
        film = next(folder.glob("*.gbr"))
        film.write_bytes(b"M02*\n")
        bad = subprocess.run(verify, capture_output=True)
        assert bad.returncode and "error" in json.loads(bad.stdout)
        rejected = run(dict(request, pcb={"max_length_um": 1}), Path(tmp) / "rejected")
        assert not rejected["ok"] and not (Path(tmp) / "rejected").exists()
        save(
            OUT / "design.json",
            dict(
                engine=sha(PE),
                input=sha(REFERENCE),
                compact=compact,
                compact_bytes=len(enc(compact)),
                trials=v["trials"],
                selected=v["design"],
                independent_readback=verified,
                rejected=rejected["reason"],
                tamper=json.loads(bad.stdout)["error"],
            ),
        )


def bench():
    script("acceptance", "inject", "base", "new")
    script("transfer")
    script("session", "base", "new")
    script("placement", "--before", OLD, "--after", PE, "--out", OUT / "placement.json")
    script("routing", "prepare", "guards", "guided")
    for key in ("guided-result", "routing-guards"):
        row = read(WORK / f"{key}.json")
        assert row["engine"] == sha(PE)
        save(OUT / f"{key}.json", row)


def coverage():
    # Some supplementary candidates also have a record in the older index.
    # Missing index coverage is distinct from an explicit restriction.
    chosen = read(WORK / "selection/selection.json")
    legacy = {}
    for mpn in chosen["devices"]:
        proc = subprocess.run(
            [PE, "component", json.dumps(dict(op="inspect", mpn=mpn, detail=True))],
            capture_output=True,
            timeout=30,
        )
        data = json.loads(proc.stdout)
        if proc.returncode:
            assert "error" in data, data
            legacy[mpn] = {"unknown": data["error"]}
        else:
            assert data["mpn"] == mpn
            legacy[mpn] = {
                k: data["capabilities"][k]["status"] for k in ("layout", "synthesis")
            }
    missing, blocked = [], []
    for row in chosen["rows"]:
        status = legacy[row["mpn"]]
        assert not row["legacy_projection_blocked"] or "blocked" in status.values()
        if "blocked" in status.values():
            blocked.append([row["board"], row["ref"], row["mpn"]])
        elif "unknown" in status:
            missing.append([row["board"], row["ref"], row["mpn"]])
    print("legacy blocked", len(blocked), "missing", len(missing), flush=True)
    return dict(index=legacy, blocked=blocked, unavailable=missing)


def engineering():
    design()
    script("catalog", "--system", "--out", WORK / "selection")
    save(
        OUT / "selection.json",
        dict(
            engine=sha(PE),
            crosscheck=coverage(),
            **read(WORK / "selection/summary.json"),
        ),
    )
    script("cam", WORK / "selection/candidate.json")
    script("history")


def gate():
    frozen()
    assert sha(OLD) == read(BASE / "inventory.json")["engine"]
    files = {}

    def item(k, engine=PE):
        p = OUT / f"{k}.json"
        files[p.name] = sha(p)
        x = read(p)
        if engine:
            assert all(
                r["engine"] == sha(engine) for r in (x if isinstance(x, list) else [x])
            ), k
        return x

    a = item("base", OLD)
    b = item("new")
    assert len(a["cases"]) == len(b["cases"]) == 70
    for x, y in zip(a["cases"], b["cases"], strict=True):
        assert x["input"] == y["input"] and x["key"] == y["key"]
        assert y["connected"] + len(y["issues"]) == y["nets"]
        assert y["expanded"] <= y["nets"] * y["key"][2]
    assert b["20000"]["ok"] >= 33 and b["20000"]["connected"] >= 6189
    common = [
        (x, y)
        for x, y in zip(a["cases"], b["cases"])
        if x["key"][2] == 20000 and x["ok"] and y["ok"]
    ]
    same = {
        k: [sum(row[i][k] for row in common) for i in (0, 1)]
        for k in ("length_um", "via")
    }
    transfer = item("transfer")
    assert len(transfer["cases"]) == 8 and transfer["base"] == sha(OLD)
    assert item("placement", None)["engines"] == dict(before=sha(OLD), after=sha(PE))
    for k in ("bank4", "remapped"):
        result = item(k)
        assert all(
            x["review"]["copper"]["status"] == "consistent" for x in result["boards"]
        )
    assert not item("history")["cases"]["failures"]
    assert item("selection")["components"]["unresolved"] == 0
    assert item("design")["compact"]["ok"]
    assert len(item("guided-result")["rows"]) == 35
    item("routing-guards")
    m0, m1 = item("mcp-base", OLD), item("mcp-new")
    assert len(m0) == len(m1) == 2
    tests = {}
    for log in ("debug-final", "release", "ablation"):
        text = (WORK / f"{log}.log").read_text("utf8")
        values = re.findall(
            r"test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored;", text
        )
        assert values and all(int(v[1]) == 0 for v in values) and "FAILED" not in text
        assert len(values) == (
            1 if log == "ablation" else 1 + len(list(Path("tests").glob("*.rs")))
        )
        tests[log] = dict(
            passed=sum(int(v[0]) for v in values),
            ignored=sum(int(v[2]) for v in values),
        )
    assert tests["debug-final"] == tests["release"] and tests["ablation"]["passed"] == 1
    save(OUT / "ablation-result.json", read(WORK / "ablation-result.json"))
    assert len(item("ablation-result", None)) == 2
    manifest = dict(
        engine=sha(PE),
        previous=sha(OLD),
        files=files,
        tests=tests,
        common_20000=dict(boards=len(common), **same),
    )
    save(OUT / "inventory.json", manifest)
    print(tests, manifest["common_20000"])


if __name__ == "__main__":
    if not __debug__ or not os.getenv("AIEDA_EXE"):
        raise RuntimeError("set AIEDA_EXE and enable assertions")
    OUT.mkdir(parents=True, exist_ok=True)
    assert subprocess.check_output([PE, "-V"]).strip() == b"aieda 0.29.0"
    for task in sys.argv[1:] or ["bench", "engineering", "gate"]:
        {"bench": bench, "engineering": engineering, "gate": gate, "design": design}[
            task
        ]()
