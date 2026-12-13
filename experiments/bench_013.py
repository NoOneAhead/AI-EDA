"""Offline MCP process measurements. All wall times and OS peaks included. No network calls."""

import platform
import statistics
import math
import shutil
import re
import zipfile
from bench_040 import Probe
from review_013 import (
    EXE,
    OUT,
    Path,
    review,
    load,
    save,
    sha,
    revision,
    job,
    cam,
    branch,
    edit,
    tempfile,
    time,
)


def dist(xs):
    ordered = sorted(xs)
    return dict(
        n=len(xs),
        p50=statistics.median(xs),
        p95=ordered[math.ceil(len(xs) * 0.95) - 1],
        max=max(xs),
    )


def sample(q, count=13):
    p = Probe(EXE)
    rows = []
    try:
        start = p.monitor.cpu_times()
        for _ in range(count):
            data, row = p.call("inspect", topic="review", query=q)
            assert row["ok"], data
            rows.append(
                {k: row[k] for k in ["ms", "server_us", "in_bytes", "out_bytes"]}
            )
        stop = p.monitor.cpu_times()
        return dict(
            first_ms=rows[0]["ms"],
            steady_ms=dist([r["ms"] for r in rows[1:]]),
            wall_ms=dist([r["ms"] for r in rows]),
            cpu_ms=(stop.user + stop.system - start.user - start.system) * 1000,
            peak_bytes=p.rss,
            request=rows[0]["in_bytes"],
            responses=dist([r["out_bytes"] for r in rows]),
            changes=data.get("changed"),
            objects=data.get("objects"),
            required=len(data.get("revalidate", [])),
            reused=int(data.get("reused", False)),
            raw=rows,
        )
    finally:
        p.close()


def directory_size(path):
    return sum(x.stat().st_size for x in Path(path).rglob("*") if x.is_file())


def benchmark(tmp):
    target = tmp / "change.board"
    tiny = Path("examples/filter.board")
    target.write_text(
        tiny.read_text("utf8").replace("1k", "3k", 1), encoding="utf8", newline="\n"
    )
    f = Path(cam("probe-stm32")) / "source.board"
    edited = tmp / "f103.board"
    edited.write_text(
        f.read_text("utf8").replace("CRCW08054K70FKEA", "CRCW080510K0FKEA", 1),
        encoding="utf8",
        newline="\n",
    )
    a = Path(cam("probe-f405"))
    # Loss of a single real inner copper flash in a private copy. Lock recomputed to test geometric work.
    b = tmp / "defect"
    shutil.copytree(a, b)
    file = b / "In1_Cu.gbr"
    text = file.read_text("ascii")
    modified, hit = re.subn(r"D\d+\*\nX[0-9]+Y[0-9]+D03\*\n", "", text, count=1)
    assert hit == 1
    file.write_text(modified, encoding="ascii", newline="\n")
    manifest = load(b / "manifest.json")
    manifest["sha256"][file.name] = sha(file)
    save(b / "manifest.json", manifest)
    query = dict(
        base=a.as_posix(),
        candidate=b.as_posix(),
        op="geometry_diff",
        areas=True,
        step_um=5,
    )
    check = review(**query, view="full")
    assert check["summary"]["blocking"] and not check["geometry"]["same_sets"]
    count = sum(x["primitive_count"][0] for x in check["geometry"]["files"].values())
    lock = job("tiny-economy")
    revision_key = revision(lock)
    ledger = (tmp / "activity").as_posix()
    doc = dict(base=tiny.as_posix(), candidate=target.as_posix())
    review(**doc, op="record", dir=ledger, revision=0)
    merge = dict(
        base=f.as_posix(),
        a=branch(edit("/board/part~1R5/device", 'device("CRCW080510K0FKEA")')),
        b=branch(edit("/board/part~1R6/device", 'device("CRCW080510K0FKEA")')),
        op="merge",
    )
    tasks = {
        "status": dict(op="review_status", dir=ledger),
        "small": doc,
        "f103": dict(base=f.as_posix(), candidate=edited.as_posix()),
        "f405": dict(query, view="summary"),
        "impact": dict(doc, op="impact", target="R1"),
        "merge_no_verification": merge,
    }
    metrics = {}
    for k, q in tasks.items():
        launches = []
        for _ in range(5):
            start = time.perf_counter()
            value = review(**q)
            launches.append((time.perf_counter() - start) * 1e3)
            if k in ("small", "f103", "f405"):
                assert value["changed"] > 0
            if k == "status":
                assert value["rev"] == 1
            if k == "merge_no_verification":
                assert not value["accepted"] and value["status"] == "needs_revalidation"
        metrics[k] = sample(q, 7 if k == "f405" else 21)
        metrics[k]["cli_process_ms"] = dist(launches)
        metrics[k]["cli_samples_ms"] = launches
        print(k, metrics[k]["wall_ms"], flush=True)
    metrics["f405"]["primitives"] = count
    cold = []
    fresh = []
    reuse = []
    for i in range(5):
        path = tmp / f"isolated{i}"
        s = time.perf_counter()
        v = review(
            op="revalidate", base=lock, revision=revision_key, out=path.as_posix()
        )
        assert v["accepted"]
        fresh.append((time.perf_counter() - s) * 1e3)
        q = dict(
            op="evidence", base=lock, dir=path.as_posix(), trusted_digest=v["record"]
        )
        start = time.perf_counter()
        answer = review(**q)
        reuse.append((time.perf_counter() - start) * 1e3)
        assert answer["reused"]
        start = time.perf_counter()
        c = review(**q, cold=True)
        cold.append((time.perf_counter() - start) * 1e3)
        assert c["cold"]["match"] and c["state"] == answer["state"]
    metrics["evidence"] = sample(q)
    prev = Path("dist/AI-EDA-v0.12.0-windows-x64.zip")
    prev_bytes = (
        zipfile.ZipFile(prev).getinfo("dist/aieda.exe").file_size
        if prev.exists()
        else None
    )
    result = dict(
        processor=platform.processor(),
        platform=platform.platform(),
        exe_bytes=EXE.stat().st_size,
        previous_bytes=prev_bytes,
        samples=metrics,
        full_ms=fresh,
        verified_input_lookup_ms=reuse,
        lookup_and_cold_rebuild_ms=cold,
        full_project_bytes=directory_size(a),
        summary_bytes=metrics["f405"]["responses"]["p50"],
        reduction=1 - metrics["f405"]["responses"]["p50"] / directory_size(a),
    )
    save(OUT / "performance.json", result)
    print("verification", dist(fresh), dist(reuse), dist(cold))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        benchmark(Path(d))
