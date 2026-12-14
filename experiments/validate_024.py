"""Check primary files from this release and issue a closed inventory. No equipment I/O."""

from common_024 import OUT, EXE, SRC, BASE, Path, read, sha, save
from cam_024 import audit
from collections import Counter
from xml.etree import ElementTree
import re

WORK = Path("build/s24")


def rust(mode):
    log = (WORK / (mode + ".log")).read_text()
    counts = [
        int(i) for i in re.findall(r"test result: ok\. (\d+) passed; 0 failed", log)
    ]
    assert len(counts) >= 16 and sum(counts) >= 209 and "FAILED" not in log
    return sum(counts)


def history(engine):
    hist = {}
    for index, path, goal in [
        (16, "final/archive16/validation", 154),
        (17, "final/archive17/cases", 198),
        (18, "final/results18/cases", 238),
    ]:
        a = read(WORK / (path + ".json"))
        x = a.get("counts", a)
        assert x["passed"] == goal == x.get("total", x.get("count", x.get("cases")))
        hist[index] = dict(passed=goal, total=goal)
    for index, goal in [(19, 248), (20, 336), (21, 468), (22, 338), (23, 523)]:
        z = read(OUT / f"regression{index}.json")
        assert z.get("engine", engine) == engine
        failed = z.get("failed", z.get("failures", []))
        total = z.get("count", z.get("total"))
        assert total - len(failed) == goal == z.get("passed", goal)
        if index == 19:
            assert set(failed) == {f"touchstone-{i}" for i in range(113, 125)}
        else:
            assert not failed
        hist[index] = dict(passed=goal, total=total, failed=failed)
    eco = {}
    for profile in ["final/archive17", "ship17"]:
        z = read(WORK / profile / "eco.json")
        assert engine == z["engine"]
        assert all(x["same"] for x in z["comparisons"] + z["dependent_preflight"])
        c = Counter(x["status"] for x in z["comparisons"] if x["eco"] == "capacitor")
        expected = (
            {"rejected": 10}
            if profile == "final/archive17"
            else {"review_required": 2, "qualification_required": 8}
        )
        assert c == expected
        eco[profile] = dict(
            comparisons=len(z["comparisons"]),
            downstream=len(z["dependent_preflight"]),
            capacitor=c,
            old_assertion=(c == {"rejected": 10}),
        )
    return dict(targeted=hist, eco17=eco)


def acceptance():
    engine = sha(EXE)
    seal = read(OUT / "freeze-before.json")
    assert seal == read(OUT / "freeze-after.json") and seal["engine"] == engine
    assert all(sha(f) == v for f, v in seal["files"].items())
    for p in Path("library/power/models24").glob("*.json"):
        assert p.with_suffix(".sha256").read_text().strip() == sha(p)
    assert read(OUT / "holdout.json")["ok"]
    c = read(OUT / "cases.json")
    assert (
        c["total"] == len(set(r["id"] for r in c["rows"])) >= 300
        and not c["failures"]
        and c["engine"] == engine
    )
    assert all(r["ok"] for r in c["rows"])
    sheet = max(
        abs(r["actual"] / r["expected"] - 1)
        for r in c["rows"]
        if r["id"].startswith("sheet/")
    )
    split = max(
        abs(r["actual"]) for r in c["rows"] if r["id"].startswith("barrel-split/")
    )
    assert sheet <= 0.01 and split <= 1e-8
    for p in OUT.rglob("*.svg"):
        ElementTree.parse(p)
    summary = {}
    checks = []
    for k in "ABCDEF":
        d = OUT / k
        a = read(d / "report.json")
        g = read(d / "cam/physical.json")
        assert sha(SRC / (k + ".json")) == a["source"] and a["revision"] == sha(
            d / "cam/physical.json"
        )
        assert (
            a["engine"] == engine
            and a["ok"]
            and not a["qualified"]
            and a["junction_c"] is None
        )
        assert audit(d / "cam") == read(d / "verified.json")
        for img in ["current", "drop", "temperature", "netlist", "loops"] + [
            f"L{i + 1}" for i in range(g["layers"])
        ]:
            assert (d / (img + ".svg")).exists()
        r = a["summary"]
        m = r["metrics"]
        checks.append(r)
        summary[k] = dict(
            parts=len(g["parts"]),
            nets=g["nets"],
            layers=g["layers"],
            barrels=g["barrels"],
            pins=g["pins"],
            widths_um=sorted(set(row[-1] for row in g["tracks"])),
            metrics=m,
            terminal=r["critical"]["drop"],
            loops=[{k: v for k, v in q.items() if k != "paths"} for q in a["loops"]],
        )
    assert all(
        x["audit"]["status"] == "consistent"
        for x in read(OUT / "migration.json").values()
    )
    assert len(read(OUT / "faults.json")["rejected"]) >= 6
    a = read(OUT / "A/envelope.json")
    assert sha(BASE / "source.board") == a["source"] == sha(SRC / "A.board")
    assert len(a["rows"]) == a["passing"] == 36 and all(
        all(r["check"].values()) for r in a["rows"]
    )
    assert {(v["vin_v"], v["amps"], v["ambient_c"]) for v in a["rows"]} == {
        (v, i, t)
        for v in [18, 24, 30]
        for i in [0.1, 0.5, 1, 1.2]
        for t in [-10, 25, 50]
    }
    checks += a["rows"]
    ranges = {
        k: [min(z[k] for z in a["rows"]), max(z[k] for z in a["rows"])]
        for k in ["rail_v", "efficiency", "ripple_v"]
    }
    z = read(OUT / "search-B.json")
    assert z["engine"] == engine and len(z["rows"]) == 2
    b = z["rows"][0]
    old = b["trials"][0]["metrics"]
    new = b["trials"][b["selected"]]
    assert (
        new["revision"] == read(OUT / "B/report.json")["revision"]
        and new["metrics"][1] < old[1]
    )
    z = read(OUT / "search-C.json")
    assert (
        z["engine"] == engine
        and z["trials"][z["selected"]]["revision"]
        == read(OUT / "C/report.json")["revision"]
    )
    thermal = []
    family = {}
    for key, n in [("cross", 7), ("independent", 8), ("boundary", 9), ("fixed", 10)]:
        t = read(OUT / f"thermal-{key}.json")
        assert (
            t["passed"]
            and t["threshold_K"] == 0.5
            and len(t["rows"]) == n
            and t["engine"] == engine
        )
        assert sha("output/v0.19.0/cluster/A/system.board") == t["board"]
        if key in ("cross", "fixed"):
            old23 = read("output/v0.23.0/thermal-" + key + ".json")
            assert [
                [v[k] for k in ("radius", "h", "factor", "raster")]
                for v in old23["rows"]
            ] == [r["spec"] for r in t["rows"]]
        thermal += t["rows"]
        family[key] = t["spread_k"]
    family["combined"] = [
        max(r["temps"][i] for r in thermal) - min(r["temps"][i] for r in thermal)
        for i in range(3)
    ]
    assert max(family["combined"]) <= 0.5
    checks += thermal
    errors = {}
    for item in checks:
        m = item["metrics"]
        a = item["numeric"]
        assert a["converged"]
        scale = sum(abs(p[3]) for p in item["paths"])
        conductor = sum(m[k] for k in ["sheet_w", "barrel_w", "contact_w"])
        for k, s in [
            ("kcl_a", scale),
            ("residual_a", scale),
            ("electrical_w", conductor),
            ("mapping_w", m["heat_w"]),
            ("thermal_w", m["heat_w"]),
            ("residual_w", m["heat_w"]),
        ]:
            value = a[k]
            assert 0 <= value <= 1e-8 + 1e-6 * s, (k, value, s)
            errors[k] = max(errors.get(k, 0), value)
    stress = read(OUT / "stress.json")
    bench = read(OUT / "bench.json")
    assert bench["engine"] == stress["engine"] == engine
    assert (
        stress["high"]["connected"] >= 5923
        and stress["high"]["passed"] >= 28
        and len(stress["cases"]) == 70
    )
    hashes = {tuple(r["key"]): r["digest"] for r in stress["cases"]}
    assert len(bench["rows"]) == 105 and all(
        hashes[tuple(r["key"])] == r["sha"] for r in bench["rows"]
    )
    assert len(read(OUT / "pair.json")) == 7 and all(
        z["answer"]["ok"] for z in read(OUT / "pair.json")
    )
    return dict(
        engine=engine,
        software_only=True,
        qualified=False,
        measured=False,
        debug=rust("debug"),
        release=rust("release"),
        history=history(engine),
        targeted=c["total"],
        new_counts=Counter(r["id"].split("/")[0] for r in c["rows"]),
        sheet_max_relative=sheet,
        annulus_split_a=split,
        thermal_ranges_k=family,
        extrema=errors,
        boards=summary,
        envelope=ranges,
        drop_improvement=1 - new["metrics"][0] / old[0],
        loss_improvement=1 - new["metrics"][1] / old[1],
        routing=stress["high"],
    )


def inventory():
    data = acceptance()
    save(OUT / "validation.json", data)
    files = {
        p.relative_to(OUT).as_posix(): sha(p)
        for p in sorted(OUT.rglob("*"))
        if p.is_file() and p.name != "inventory.json"
    }
    save(OUT / "inventory.json", dict(engine=sha(EXE), files=files))
    print(
        len(files),
        data["targeted"],
        data["extrema"],
        data["thermal_ranges_k"]["combined"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    inventory()
