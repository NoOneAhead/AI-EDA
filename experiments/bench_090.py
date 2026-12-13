"""Measurements only. All synthetic databases and synthetic PDF stay in temporary directories."""

import math
import platform
import statistics
import struct
import sys
import tempfile
import time
from pathlib import Path

import psutil
import pymupdf
from bench_040 import Probe, ROOT

sys.path.insert(0, str(ROOT / "knowledge"))
from sheet import ingest, load, sha, dump
from qualify import fixture, geometry
from parts import mlcc
import store


def stats(rows):
    t = sorted(r["ms"] for r in rows)
    return dict(
        n=len(t),
        p50_ms=statistics.median(t),
        p95_ms=t[math.ceil(0.95 * len(t)) - 1],
        worst_ms=max(t),
        peak_working_bytes=max(r["peak"] for r in rows),
        samples=rows,
    )


def measure(action, n=21):
    rows = []
    proc = psutil.Process()
    for i in range(n):
        start = time.perf_counter_ns()
        cpu = time.process_time_ns()
        info = action(i)
        ns = time.perf_counter_ns() - start
        cpu_ns = time.process_time_ns() - cpu
        mem = proc.memory_info()
        rows.append(
            dict(ms=ns / 1e6, cpu_ns=cpu_ns, peak=getattr(mem, "peak_wset", mem.rss))
            | info
        )
    return stats(rows)


def synthetic(folder, scale):
    fp = folder / f"isolated-{scale}.sqlite"
    db = store.connect(fp)

    def row(i):
        return dict(
            family="synthetic",
            category="fixture" + str(i % 3),
            manufacturer="simulation",
            package="S" + str(i % 5),
            lifecycle="unknown",
            status="synthetic",
            sha256=str(i),
            capabilities=["benchmark"],
            params=dict(x=i % 997, y=i % 47),
        )

    def fill(_):
        with db:
            for i in range(scale):
                store.upsert(db, f"SYN{i:09}", row(i))
        return dict(rows=scale)

    results = {"build": measure(fill, 1), "sqlite_bytes": fp.stat().st_size}

    def look(i):
        hits = store.search(db, {"mpn": f"SYN{(i * 797 + 209) % scale:09}"})
        assert len(hits) == 1
        return dict(rows=1)

    results["exact"] = measure(look, 51)

    def filt(i, legacy=False):
        hits = store.search(
            db,
            dict(
                category="fixture1",
                package="S2",
                ranges={"x": [i, i + 70], "y": [13, 31]},
                limit=8,
            ),
            materialize=legacy,
        )
        return dict(returned=[h[0] for h in hits])

    results["filter"] = measure(filt, 31)
    results["range_join"] = measure(lambda i: filt(i, True), 31)
    assert [v["returned"] for v in results["filter"]["samples"]] == [
        v["returned"] for v in results["range_join"]["samples"]
    ]

    def update(i):
        with db:
            store.upsert(db, f"SYN{i:09}", row(i + 1))
        return dict(updated=1)

    results["update"] = measure(update)
    db.close()
    # Fixed-width key directory only; unlike SQLite it has no field index.
    keys = folder / f"{scale}.keys"
    keys.write_bytes(
        b"".join(struct.pack("<12sI", f"SYN{i:09}".encode(), i) for i in range(scale))
    )
    results["key_only_bytes"] = keys.stat().st_size

    def binary(i):
        key = f"SYN{(i * 797 + 209) % scale:09}".encode()
        with keys.open("rb") as f:
            low, high = 0, scale
            while low < high:
                pos = (low + high) // 2
                f.seek(16 * pos)
                k, _ = struct.unpack("<12sI", f.read(16))
                if k == key:
                    return dict(rows=1)
                if k < key:
                    low = pos + 1
                else:
                    high = pos
        raise RuntimeError("binary lookup")

    results["key_only"] = measure(binary, 51)
    return results


def main(exe, raw, out, old):
    lib = ROOT / "library/knowledge"
    data = dict(
        machine=platform.processor(),
        os=platform.platform(),
        pdf=pymupdf.VersionBind,
        python=platform.python_version(),
        engine=sha(exe.read_bytes()),
        exe_bytes=exe.stat().st_size,
        old_bytes=old.stat().st_size,
        old_sha256=sha(old.read_bytes()),
        ai_calls=0,
        ai_tokens=0,
        record_bytes=sum(p.stat().st_size for p in (lib / "records").glob("*.json")),
        release_index_bytes=(lib / "index.json").stat().st_size,
        source_bytes=sum(
            s["size"] for s in load(ROOT / "knowledge/sources.json").values()
        ),
    )
    with tempfile.TemporaryDirectory() as w:
        tmp = Path(w)
        data["synthetic"] = {n: synthetic(tmp, n) for n in [1000, 10000, 100000]}
        pdf = tmp / "1000.pdf"
        with pymupdf.open() as writer:
            for n in range(1000):
                writer.new_page().insert_text((40, 55), f"Generated test page {n + 1}")
            writer.save(pdf, deflate=True)
        data["pdfs"] = {}
        for name, path, ns in [
            ("10", raw / "TLV9002IDR", range(1, 11)),
            ("100", raw / "TLV9002IDR", range(1, 101)),
            ("1000_sparse_synthetic", pdf, [1, 500, 1000]),
            ("1_table", raw / "TLV9002IDR", [17]),
        ]:

            def parse(i):
                d = ingest(path, tmp / f"{name}-{i}", ns, tables=name == "1_table")
                return dict(
                    hits=d["cache_hits"],
                    pages=len(d["pages"]),
                    tables=sum(len(p.get("tables", [])) for p in d["pages"]),
                )

            cold = measure(parse, 3)
            warm = measure(lambda i: parse(0), 5)
            data["pdfs"][name] = dict(bytes=path.stat().st_size, cold=cold, warm=warm)
        meta = load(ROOT / "knowledge/sources.json")["C0805C103F5GACTU"]
        d = ingest(raw / "C0805C103F5GACTU", tmp, [1])
        c = mlcc(meta, d)
        data["document_to_fixture"] = measure(
            lambda _: dict(value=fixture(mlcc(meta, d))[1])
        )
        data["land_rule"] = measure(lambda _: dict(pattern=geometry(c)))
        data["file_lookup"] = measure(
            lambda _: dict(status=load(lib / "records/C0805C103F5GACTU.json")["status"])
        )
    cases = dict(
        mpn=dict(mpn="ERA6AEB104V"),
        field=dict(op="explain_parameter", mpn="TLV9002IDR", field="vos_max"),
        find=dict(op="find_alternative", mpn="ERA6AEB104V"),
        filter=dict(
            op="catalog_search",
            category="amplifier",
            supply_v=3.3,
            common_mode_v=[0.1, 3.2],
            ranges={"channels": [2, 2], "vos_max": [0, 0.002]},
        ),
    )
    for key, query in cases.items():
        p = Probe(exe)
        try:

            def invoke(i):
                t = p.monitor.cpu_times()
                result, wire = p.call("inspect", topic="component", query=query)
                tt = p.monitor.cpu_times()
                assert wire["ok"]
                return dict(
                    server_ms=wire["server_us"] / 1000,
                    cpu_s=tt.user + tt.system - t.user - t.system,
                    sent=wire["in_bytes"],
                    received=wire["out_bytes"],
                    server_peak=p.rss,
                )

            data[key] = measure(invoke, 31)
        finally:
            p.close()
    # Same board, alternating order, compare server time. Retain slow/failed samples.
    history = {}
    for name in ("filter40", "sensor", "tiny"):
        x = load(ROOT / f"examples/intent/{name}.intent")
        series = {"v080": [], "v090": []}
        for i in range(7):
            for key, binpath in [("v080", old), ("v090", exe)][:: (-1 if i % 2 else 1)]:
                p = Probe(binpath)
                try:
                    r, w = p.call(
                        "inspect",
                        topic="design",
                        query={"intent": x, "budget": {"candidates": 1}},
                    )
                    series[key].append(
                        dict(
                            ms=w["server_us"] / 1000,
                            peak=p.rss,
                            status=r["status"],
                            id=r.get("best"),
                        )
                    )
                finally:
                    p.close()
        history[name] = {k: stats(v) for k, v in series.items()}
    data["paired"] = history
    dump(out, data)
    print(
        "MCP",
        [
            (
                k,
                statistics.median(x["server_ms"] for x in data[k]["samples"]),
                max(x["received"] for x in data[k]["samples"]),
            )
            for k in cases
        ],
    )
    print(
        "PDF",
        [
            (k, v["cold"]["p50_ms"], v["warm"]["p50_ms"])
            for k, v in data["pdfs"].items()
        ],
    )
    print(
        "SQLite",
        [
            (k, v["exact"]["p50_ms"], v["filter"]["p50_ms"])
            for k, v in data["synthetic"].items()
        ],
    )
    print(
        "Paired",
        [(k, v["v080"]["p50_ms"], v["v090"]["p50_ms"]) for k, v in history.items()],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    main(*(Path(k).resolve() for k in sys.argv[1:]))
