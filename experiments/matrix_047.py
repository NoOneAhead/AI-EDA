"""Shard frozen DDR campaigns by board. No policy, work budget or failure filtering."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import time

from common_024 import EXE, read, save, sha
from verify_041 import python


def run_set(output: Path, lane: bool, domains: bool = False, remap: bool = False, augment: bool = False):
    assert not augment or remap
    assert not remap or domains
    assert not (domains and lane)
    workers = int(os.environ.get("AIEDA_MATRIX_WORKERS", 3))
    if not 1 <= workers <= 4 or not __debug__:
        raise ValueError("1..4 workers and enabled assertions required")
    placements = output / "matrix43" / "layout"
    baseline = output / ("matrix43/rescue" if lane else "remap" if augment else "domains" if remap else "mesh" if domains else "lanes")
    root = output / ("lanes" if lane else "augment" if augment else "remap" if remap else "domains" if domains else "mesh")
    root.mkdir(exist_ok=False)
    reference = baseline / "summary.json"
    ref_hash = sha(reference)
    exe_hash = sha(EXE)
    cases = sorted(p.parent.name for p in placements.glob("*/request.json"))
    prior = read(reference)
    assert len(cases) == len(prior["cases"]) == 73
    assert cases == sorted(r["case"] for r in prior["cases"])
    assert prior["exe" if remap else "binary_sha256"] == exe_hash
    mark = time.perf_counter()

    def shard(i):
        names = cases[i::workers]
        start = time.perf_counter()
        folder = root / "_shards" / str(i)
        script = "ddr_lanes_045" if lane else "ddr_mesh_046"
        args = ["--layer", "3"] if lane else []
        if domains:
            script, args = "ddr_domains_048", ["--reference", "REF_DDR"]
        if remap:
            script, args = "ddr_augment_050" if augment else "ddr_remap_049", []
        python(script, "--exe", EXE, "--placements", placements, "--baseline",
               baseline, *args, "--out", folder, "--names", *names)
        data = read(folder / "summary.json")
        if domains:
            assert data["exe"] == exe_hash and data["baseline"] == ref_hash
            assert data["references"] == ["REF_DDR"] and len(data["guards"]) >= (13 if remap else 15)
        else:
            assert data["binary_sha256"] == exe_hash
            assert data["reference_sha256"] == ref_hash and data["layer"] == 3
            assert data["default_replay"] == names[0] and data["guards"]
        assert [r["case"] for r in data["cases"]] == names
        for r in data["cases"]:
            name = r["case"]
            assert r["source_sha256"] == sha(placements/name/"request.json")
            assert len(r["counterexamples"]) == 3
            if augment:
                assert r["delta"] >= 0 and not r["lost"]
                assert r["old_sha256"] == sha(baseline/name/"solution.json")
                for k in ["solution","request"]:
                    assert r[k+"_sha256"]==sha(folder/name/(k+".json"))
            src = folder/name
            dst = root/name
            assert (src.resolve().parent == folder.resolve()
                    and dst.resolve().parent == root.resolve() and not dst.exists())
            assert (src/"solution.json").is_file() and (src/"request.json").is_file()
            src.rename(dst)
        return data, dict(index=i, count=len(names), first=names[0], digest=sha(folder/"summary.json"),
                          seconds=time.perf_counter()-start)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        groups = list(pool.map(shard, range(workers)))
    assert sha(reference) == ref_hash and sha(EXE) == exe_hash
    counts = Counter()
    rows = []
    for data, _ in groups:
        counts.update(data["counts"])
        rows.extend(data["cases"])
    rows.sort(key=lambda r: r["case"])
    assert [r["case"] for r in rows] == cases
    assert counts["better"]+counts["tie"]+counts["worse"] == len(rows)
    assert counts["after_full" if domains else "full"] == sum(r["full"] for r in rows)
    report = dict(groups[0][0], cases=rows, counts=dict(counts),
                  shards=[r for _,r in groups], elapsed_s=time.perf_counter()-mark)
    if augment:
        from ddr_augment_050 import totals
        assert counts == Counter(totals(rows, {r["case"]: r for r in prior["cases"]}, False))
        report["complete_matrix"] = True
    save(root/"summary.json",report)
    print(root, report["counts"], report["elapsed_s"], flush=True)
