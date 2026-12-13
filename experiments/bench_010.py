"""Retain every measured call, including the first. Synthetic index is local and temporary."""

import sys
import time
import platform
import mmap
import struct
import tempfile
import statistics
import math
import psutil
from pathlib import Path
from bench_040 import Probe
from oracle_010 import fixture
from io_supply import ROOT, sha, load, save, lock, check, board_bom
import index


def stats(raw):
    return dict(
        n=len(raw),
        p50=statistics.median(raw),
        p95=sorted(raw)[math.ceil(0.95 * len(raw)) - 1],
        worst=max(raw),
        ms=raw,
    )


def peak():
    m = psutil.Process().memory_info()
    return getattr(m, "peak_wset", m.rss)


def timings(runs, fn):
    raw = []
    t = time.process_time()
    for i in range(runs):
        start = time.perf_counter_ns()
        answer = fn(i)
        raw.append((time.perf_counter_ns() - start) * 1e-6)
        check(answer, "unexpected empty result")
    return dict(cpu_s=time.process_time() - t, **stats(raw))


def catalog(size, tmp):
    dbfile = Path(tmp) / "catalog.db"
    start = time.perf_counter()
    cpu = time.process_time()
    db = index.connect(dbfile)

    def key(i):
        return f"SYN{i:08d}"

    with db:
        db.executemany(
            index.INSERT,
            (
                (
                    "X",
                    str(i),
                    "Test" + str(i % 201),
                    key(i),
                    "P" + str(i % 11),
                    "C" + str(i % 7),
                    "unknown",
                    i % 1000,
                    i % 251 + 1,
                    "USD",
                    1,
                    "synthetic",
                )
                for i in range(size)
            ),
        )
    index.optimize(db)
    result = dict(
        rows=size,
        bytes=dbfile.stat().st_size,
        seconds=time.perf_counter() - start,
        cpu_s=time.process_time() - cpu,
    )
    for cache in (256, 8192):
        db.execute(f"PRAGMA cache_size=-{cache}")
        db.execute("PRAGMA shrink_memory")
        result["exact_" + str(cache)] = timings(
            101, lambda i: index.lookup(db, dict(mpn=key((i * 99317) % size)))
        )
    result["filter"] = timings(
        101,
        lambda i: index.lookup(
            db,
            dict(
                category="C" + str(i % 7),
                package="P" + str(i % 11),
                currency="USD",
                ranges=dict(stock=[5, 999], price_micro=[1, 230]),
            ),
        ),
    )
    result["substring"] = timings(
        9, lambda i: index.lookup(db, dict(contains=key(size - i - 1)[3:]))
    )
    db.close()
    start = time.perf_counter()
    path = Path(tmp) / "flat.bin"
    fmt = struct.Struct("<12sI")
    with path.open("wb") as out:
        for i in range(size):
            out.write(fmt.pack(key(i).encode(), i % 1000))
    result.update(
        flat_bytes=path.stat().st_size, flat_seconds=time.perf_counter() - start
    )

    def find(file, i):
        lo, hi = 0, size
        idx = i * 99317 % size
        target = key(idx).encode()
        while lo < hi:
            mid = (lo + hi) // 2
            file.seek(mid * fmt.size)
            k, stock = fmt.unpack(file.read(fmt.size))
            if k.rstrip(b"\0") == target:
                return stock == idx % 1000
            if k < target:
                lo = mid + 1
            else:
                hi = mid
        return False

    with path.open("rb") as f:
        result["flat"] = timings(101, lambda i: find(f, i))
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mem:
            result["mmap"] = timings(101, lambda i: find(mem, i))
    result["peak_process_bytes"] = peak()
    return result


def probe(exe, expanded=False):
    p = Probe(exe)
    result = dict(
        binary_bytes=exe.stat().st_size, sha256=sha(exe.read_bytes()), init_bytes=p.rss
    )

    def run(name, n, topic, q):
        wire = []
        t = p.monitor.cpu_times()
        for _ in range(n):
            v, r = p.call("inspect", topic=topic, query=q)
            check(r["ok"], str(r))
            wire.append({k: r[k] for k in ("ms", "server_us", "in_bytes", "out_bytes")})
        stop = p.monitor.cpu_times()
        result[name] = dict(
            stats=stats([r["ms"] for r in wire]),
            cpu_s=stop.user + stop.system - t.user - t.system,
            peak_bytes=p.rss,
            wire=wire,
            status=v["status"],
            id=v.get("best"),
            search=v.get("search"),
            optimality=v.get("optimality"),
        )

    try:
        run(
            "default_design",
            7,
            "design",
            dict(
                intent=load(ROOT / "examples/intent/sensor.intent"),
                budget=dict(candidates=1),
            ),
        )
        if expanded:
            for n in (100, 1000):
                q, d = fixture(n)
                run(f"lines{n}", 31, "supply", dict(q, snapshot=lock(d), detail=False))
            q = dict(
                snapshot="market", as_of=1797168660, policy=dict(allow_estimates=True)
            )
            for op in ["price_lookup", "stock_check"]:
                run(op, 51, "supply", dict(q, op=op, mpn="ERA6AEB104V"))
            items = board_bom(
                next((ROOT / "output/v0.9.0/sensor_gain").glob("*/bom.csv")).parent,
                load(ROOT / "library/supply/market.json")["data"]["catalog"],
            )
            for n in [10, 100, 10000]:
                run(
                    f"project{n}",
                    21,
                    "supply",
                    dict(q, op="procurement", boards=n, items=items),
                )
    finally:
        p.close()
    return result


if __name__ == "__main__":
    old, exe, out = map(Path, sys.argv[1:])
    result = dict(
        platform=platform.platform(),
        python=platform.python_version(),
        cpu=platform.processor(),
        sqlite=index.sqlite3.sqlite_version,
        synthetic=[],
        v09=probe(old),
        v10=probe(exe, True),
    )
    check(
        result["v09"]["default_design"]["id"] == result["v10"]["default_design"]["id"],
        "candidate mismatch",
    )
    for size in [1000, 10000, 100000, 1000000]:
        with tempfile.TemporaryDirectory() as tmp:
            item = catalog(size, tmp)
            print(size, item["exact_8192"]["p50"], item["filter"]["p50"], flush=True)
            result["synthetic"].append(item)
    save(out / "performance.json", result, True)
