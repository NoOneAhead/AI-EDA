"""Read-only audit and deterministic numerical replay for shipping engines and source builds."""

import sys, os, tempfile
from pathlib import Path
from common_024 import run, sha, read
from concurrent.futures import ThreadPoolExecutor

O = Path("output/v0.27.0")
P = Path("examples/system27")
EXE = Path(os.getenv("AIEDA_EXE", "dist/aieda.exe")).resolve()


def call(q):
    return run(q, exe=EXE, strict=False)


def check(d):
    v = read(O / d / "result.json")
    u = call(read(O / d / "request.json"))
    assert u["cycle"]["converged"] and u["cycle"]["ledger"]["balanced"], d
    assert v["cycle"]["ledger"] == u["cycle"]["ledger"] and v.get("peaks_v") == u.get(
        "peaks_v"
    ), d
    if "sampling" in v:
        assert u["sampling"]["filters"] == v["sampling"]["filters"], d
    return d


def replay():
    if not __debug__:
        raise RuntimeError("assertions required")
    manifest = read(O / "inventory.json")
    if "--source" not in sys.argv:
        assert sha(EXE) == manifest["engine"]
    for p, h in manifest["files"].items():
        assert sha(O / p) == h, p
    print(len(manifest["files"]), "files verified")
    for f in (
        "A-RC",
        "A-RL",
        "A-three",
        "A-buck",
        "A-half",
        "A-bridge",
        "A-RLC",
        "field-stage",
        "budget",
        "assembly",
        "faults",
    ):
        r = call(read(P / (f + ".json")))
        if f == "faults":
            assert r == read(O / "E/faults.json") and not r["qualified"]
        elif f == "assembly":
            assert r == read(O / "E/erc.json")
        else:
            assert r["ok"], f
    refined = O / "E/stress/thick"
    for d in [O / "D", O / "E/power", O / "F/power", refined / "power"]:
        with tempfile.TemporaryDirectory() as temp:
            result = run(read(d / "thermal-request.json"), Path(temp) / "cam", exe=EXE)
            assert result["revision"] == read(d / "verified.json")["source"]
            assert read(Path(temp) / "cam/manifest.json") == read(
                d / "cam/manifest.json"
            )
    assert call(read(refined / "system.json")) == read(refined / "erc.json")
    print("A, budget, faults, systems and four independent CAM regenerations matched")
    jobs = []
    if "--all" in sys.argv:
        jobs = [x["path"] for x in read(O / "recheck.json")["rows"]]
        jobs += ["F/feedback/2"]
        for r in read(refined / "decision.json")["rows"]:
            n = len(read(Path(r["path"]) / "history.json"))
            if r.get("revision"):
                jobs.append(str(Path(r["path"]).relative_to(O) / str(n - 1)))
    elif "--power" in sys.argv:
        jobs = [
            "B/7/12",
            "B/27/12",
            "C/conditioned/0",
            "E/mid/56/2",
            "F/feedback/2",
            "E/stress/thick/graph-24-1/60.4/2",
        ]
    if jobs:
        with ThreadPoolExecutor(int(os.getenv("JOBS27", "4"))) as executor:
            for p in executor.map(check, jobs):
                print(p, "matched", flush=True)


if __name__ == "__main__":
    replay()
