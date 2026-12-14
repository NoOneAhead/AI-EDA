"""Native route, independent graph reconstruction and span-aware drill verification."""

from stress_023 import call, ROOT, read, sha, save, requests
from boards_023 import core, dual, interface, control, entries, database, ROOT as EX
from pathlib import Path
from collections import Counter
import shutil
import sys
import tempfile
import warnings
import gerbonara as g
import cam_022 as cam
import review_022 as review

review.colors = review.colors[:8] + ["#adc5f9", "#e5ff87", "#b59bd4", "#b57f52"]


def drill(path):
    with warnings.catch_warnings(record=True) as bag:
        warnings.simplefilter("always")
        doc = g.ExcellonFile.open(path)
    ref = Counter(
        (round(a.x * 1000), round(a.y * 1000), round(a.tool.diameter * 1000))
        for a in doc.objects
    )
    assert ref == Counter(tuple(row[-3:]) for row in cam.parse_drill(path))
    return dict(
        file=path.name,
        holes=sum(ref.values()),
        warnings=[str(w.message) for w in bag],
        sha256=sha(path),
    )


def copy_cam(p, dest):
    if dest.exists():
        assert read(p / "manifest.json") == read(dest / "manifest.json")
    else:
        shutil.copytree(p, dest)


def history():
    summary = {}
    for k in "ABCE":
        folder = Path("output/v0.22.0") / k
        q = read(folder / "solve.json")
        q.pop("conditions", None)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cam"
            r, _ = call(dict(q, solver="v22", detail=True), path=p)
            assert r["ok"] and r["routes"] == read(folder / "result.json")["routes"]
            check = cam.verify(p, r["board"], r["routes"])
            logs = [drill(f) for f in sorted(p.glob("*.drl"))]
            for f in p.iterdir():
                if f.name != "manifest.json":
                    b = (folder / "cam" / f.name).read_bytes()
                    if f.suffix == ".drl":
                        b = b.replace(b"%\nG90\n", b"G90\n%\n")
                    assert b == f.read_bytes(), f
            summary[k] = dict(verification=check, drills=logs)
            copy_cam(p, ROOT / "G90" / k)
    assert sum(len(v["drills"]) for v in summary.values()) == 11
    assert all(not row["warnings"] for v in summary.values() for row in v["drills"])
    save(ROOT / "G90.json", summary)


def conditions(k):
    if k == "B":
        q = read(Path("output/v0.22.0/A/solve.json"))["conditions"]
        return dict(q, pitch=200)
    if k == "C":
        return dict(
            pitch=200,
            ambient_c=25,
            h_w_m2k=10,
            basis="5 mA per supply pin, 12 mW per package, sensitivity only",
            loads=[
                [u + "." + p, u + ".E2", 0.005]
                for u in ["U1", "U2"]
                for p in ["B3", "B4"]
            ],
            watts={"U1.B4": 0.012, "U2.B4": 0.012},
        )
    if k == "E":
        return dict(
            pitch=300,
            ambient_c=25,
            h_w_m2k=10,
            basis="Low voltage DC sensitivity. Prescribed mW and mA, not worst case or measurement.",
            loads=[
                ["U5.24", "U5.23", 0.02],
                ["U5.36", "U5.35", 0.02],
                ["U5.48", "U5.47", 0.02],
                ["U3.8", "U3.3", 0.001],
                ["U2.8", "U2.4", 0.001],
                ["U4.8", "U4.5", 0.02],
            ],
            watts={"U1.5": 0.17, "U4.8": 0.09, "U5.36": 0.12},
        )


def coupon():
    return next(
        q["board"]
        for (name, n, b), q, _ in requests()
        if (name, n, b) == ("20", 12, 20000)
    )


def check_cam(p, r):
    old = cam.oracle

    def lookup(name):
        if name != "ART_20":
            return old(name)
        return {
            a + str(i + 1): (800 * i - 7600, 7600 - 800 * j, a + str(i + 1))
            for j, a in enumerate("ABCDEFGHJKLMNPRTUVWY")
            for i in range(20)
        }

    cam.oracle = lookup
    try:
        return cam.verify(p, r["board"], r["routes"], database() | entries())
    finally:
        cam.oracle = old


def run(k):
    if k == "F":
        from holdout_023 import unknown

        deck = unknown()
    else:
        deck = dict(A=coupon, B=core, C=dual, D=interface, E=control)[k]()
    if k != "A":
        assert not deck["probes"]
        deck.setdefault("rules", {}).setdefault(
            "fixed", [x["id"] for x in deck["parts"] if x["id"].startswith("J")]
        )
    q = dict(op="solve", board=deck)
    save(EX / (k + ".json"), q)
    folder = ROOT / k
    short, t = call(q)
    print(
        k,
        short.get("connected"),
        short.get("nets"),
        short.get("failure"),
        t["bytes"],
        flush=True,
    )
    assert short.get("ok") and t["bytes"] <= 2048, (
        short.get("error"),
        short.get("open"),
    )
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "cam"
        a, perf = call(dict(q, detail=True), path=p)
        assert a["ok"] and short["key"] == a["key"]
        verify = check_cam(p, a)
        verify["drills"] = [drill(f) for f in sorted(p.glob("*.drl"))]
        assert all(not d["warnings"] for d in verify["drills"])
        copy_cam(p, folder / "cam")
        save(folder / "verified.json", verify)
        save(folder / "result.json", a)
        save(folder / "perf.json", dict(summary=t, detail_cam=perf))
        review.OUT22 = ROOT
        review.board(k, a)
    if conditions(k):
        req = dict(q, conditions=conditions(k))
        f, t = call(req)
        save(folder / "field.json", dict(request=req["conditions"], result=f, perf=t))
        print(k, "field", f.get("ok"), str(f.get("error", ""))[:210], flush=True)
    print(k, verify["holes"], a["diagnostic"]["physical_balls"], flush=True)


if __name__ == "__main__":
    for k in sys.argv[1] if len(sys.argv) > 1 else "GABCDEF":
        if k == "G":
            history()
        else:
            run(k)
