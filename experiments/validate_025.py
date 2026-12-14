"""Version gates. Run from root after the reports. Never rebuild any old evidence."""

from common_024 import save, sha, read, EXE, Path
from engineering_025 import OUT, np
from cam_024 import audit
import validate_024 as old
from xml.etree import ElementTree
from collections import Counter
from freeze_025 import freeze


def main():
    assert __debug__
    work = Path("build/s25")
    old.WORK = work
    old.OUT = work / "reg24"
    engine = sha(EXE)
    assert engine == sha("target/release/aieda.exe")
    assert (
        (work / "lastclippy.log")
        .read_text()
        .strip()
        .splitlines()[-1]
        .lstrip()
        .startswith("Finished")
    )
    debug, release = old.rust("lastdebug"), old.rust("lastrelease")
    assert debug == release >= 213
    hist = old.history(engine)
    for i, p, n in [(24, old.OUT, 422), (25, OUT, 400)]:
        x = read(p / "cases.json")
        assert (
            x["engine"] == engine
            and x["total"] == len(x["rows"]) >= n
            and not x["failures"]
        )
        assert all(r.get("ok", r.get("passed")) for r in x["rows"])
        hist["targeted"][i] = dict(passed=x["total"], total=x["total"])
    hist["groups"] = Counter(r["group"] for r in x["rows"])
    freeze("after")
    assert read(OUT / "bench.json")["engine"] == engine
    a = read(OUT / "routing/stress.json")
    assert a["engine"] == engine and len(a["cases"]) == 70
    hi = a["high"]
    assert (hi["passed"], hi["connected"], hi["total"]) == (28, 6021, 6220)
    temps = []
    for k in ["cross", "independent", "fixed", "boundary"]:
        item = read(OUT / f"history32/thermal-{k}.json")
        before = read(f"output/v0.24.0/thermal-{k}.json")
        assert all(
            item[p] == before[p]
            for p in ["threshold_K", "contact_um", "board", "method"]
        )
        assert (
            item["passed"] and item["engine"] == engine and item["threshold_K"] == 0.5
        )
        assert [z["spec"] for z in item["rows"]] == [z["spec"] for z in before["rows"]]
        temps.extend(row["temps"] for row in item["rows"])
    assert len(temps) == 34 and max(np.ptp(temps, axis=0)) <= 0.5
    for family in read(OUT / "C/grid.json").values():
        assert family["span_k"] <= 0.5 and all(
            row["revision"] == read("output/v0.24.0/C/report.json")["revision"]
            for row in family["rows"]
        )
    conv = read(OUT / "convergence.json")
    assert len(conv["rows"]) == 9
    assert max(v for row in conv["relative"].values() for v in row.values()) < 0.02
    causal = read(OUT / "causal.json")
    assert len(causal) == 30 and [r["name"] for r in causal if not r["ran"]] == [
        "causal/driver/0"
    ]
    assert len(read(OUT / "transfer.json")) == 4 and all(
        r["ran"] for r in read(OUT / "transfer.json")
    )
    trace = 0
    for p in OUT.rglob("check.json"):
        v = read(p)
        assert v["engine"] == engine
        if not v["ran"]:
            assert v["name"] == "causal/driver/0"
            continue
        path = p.parent / "trace.npz"
        assert sha(path) == v["sha"]
        w = np.load(path)["si"]
        assert w.shape == (v["samples"], 26) and np.all(np.diff(w[:, 0]) > 0)
        assert np.all(np.isfinite(w)) and v["numeric"]["converged"]
        trace += 1
    for p in OUT.rglob("*.svg"):
        ElementTree.parse(p)
    for name in ["D", "C/optimized", "C/original"]:
        folder = OUT / name
        assert audit(folder / "cam") == read(folder / "verified.json")
    opt = read(OUT / "optimization.json")
    assert opt["accepted"] and len(opt["trials"]) == 17 and opt["best"] in opt["pareto"]
    assert read(OUT / "comparison.json")["gain"] >= 0.1
    assert all(
        t["history"] and t["numeric"]["converged"] for t in opt["trials"] if t.get("ok")
    )
    assert len(read(OUT / "models.json")) == 6
    assert all(
        x["static_range"] and not x["dynamic_qualified"]
        for x in read(OUT / "D/measurement.json")["rows"]
    )
    for name in ["B", "C-s10", "C-s1000"]:
        a = read(OUT / f"oracle/{name}.json")
        assert a["deck_sha"] == sha(OUT / f"oracle/{name}.cir") and a["steps"] > 10000
    for f in OUT.rglob("*.json"):
        read(f)
    save(
        OUT / "acceptance.json",
        dict(
            engine=engine,
            debug=debug,
            release=release,
            thermal34=np.ptp(temps, axis=0).tolist(),
            routing=hi,
            detailed_traces=trace,
            qualification=False,
            hardware=False,
            **hist,
        ),
    )
    files = {
        p.relative_to(OUT).as_posix(): sha(p)
        for p in sorted(OUT.rglob("*"))
        if p.is_file() and p.name != "inventory.json"
    }
    save(OUT / "inventory.json", dict(engine=engine, files=files))
    print(debug, release, hi, trace, len(files))


if __name__ == "__main__":
    main()
