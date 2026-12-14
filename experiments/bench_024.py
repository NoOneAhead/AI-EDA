"""Paired release builds, same affinity, whole frozen group. Wall clock includes process start."""

from common_024 import OUT, SRC, EXE, Path, read, save, sha, base
from stress_023 import requests, call, encode
from common_017 import Probe
import psutil
import os
import statistics
import hashlib
import math
import platform
import json


def stats(a):
    return dict(
        p50=statistics.median(a),
        p95=sorted(a)[math.ceil(0.95 * len(a)) - 1],
        worst=max(a),
        count=len(a),
    )


def performance():
    old = Path(os.getenv("AIEDA_023", "build/s24/base.exe")).resolve()
    assert sha(old) == read("output/v0.23.0/inventory.json")["engine"]
    proc = psutil.Process()
    cores = proc.cpu_affinity()
    rows = []
    boards = {}
    try:
        proc.cpu_affinity([cores[-1]])
        decks = [(key, q) for key, q, _ in requests() if key[-1] == 20000]
        assert len(decks) == 35
        for rep in range(3):
            for i, (key, q) in enumerate(decks):
                both = {}
                for mode, exe in [("old", old), ("new", EXE)][
                    :: 1 - 2 * ((rep + i) % 2)
                ]:
                    a, b = call(q, exe)
                    both[mode] = dict(
                        **b,
                        **{
                            k: a[k]
                            for k in ["ok", "connected", "expanded", "search_us"]
                        },
                    )
                rows.append(
                    dict(
                        key=key,
                        repetition=rep,
                        sha=hashlib.sha256(encode(q)).hexdigest(),
                        **both,
                    )
                )
            print("paired", rep, flush=True)
        for tag in "ABCDEF":
            q = base() if tag == "A" else read(SRC / f"{tag}.json")
            values = []
            for i in range(3):
                a, b = call(dict(q, detail=False), EXE)
                assert (
                    a["ok"]
                    and a["revision"] == read(OUT / tag / "report.json")["revision"]
                )
                values.append(
                    {
                        **b,
                        "solver_us": a["compute_us"],
                        "total_us": a["total_us"],
                        "cells": a["results"][0]["numeric"]["cells"],
                    }
                )
            boards[tag] = dict(values=values, ms=stats([v["ms"] for v in values]))
        probe = Probe(EXE)
        try:

            def rpc(q):
                v, s = probe.rpc(
                    "tools/call",
                    dict(name="inspect", arguments=dict(topic="hdi", query=q)),
                )
                assert not v["isError"]
                a = json.loads(v["content"][0]["text"])
                assert a["ok"]
                return a, s

            q = dict(read(SRC / "C.json"), detail=False)
            q.pop("loops")
            opened, cost = rpc(dict(q, op="power_open"))
            hot = []
            cold = []
            for i in range(7):
                z = dict(q["conditions"], ambient_c=30 + i)
                x, s = rpc(
                    dict(op="power_query", revision=opened["revision"], conditions=z)
                )
                y, t = rpc(dict(q, conditions=z))
                assert all(
                    math.isclose(
                        y["results"][0]["metrics"][k], w, rel_tol=1e-6, abs_tol=1e-8
                    )
                    for k, w in x["results"][0]["metrics"].items()
                )
                hot.append(s)
                cold.append(t)
            live = dict(
                open=cost,
                hot=hot,
                cold=cold,
                peak_bytes=probe.rss,
                warm_ms=stats([v["ms"] for v in hot]),
                cold_ms=stats([v["ms"] for v in cold]),
            )
        finally:
            probe.close()
    finally:
        proc.cpu_affinity(cores)
    info = dict(
        old=sha(old),
        engine=sha(EXE),
        size=[old.stat().st_size, EXE.stat().st_size],
        cpu=platform.processor(),
        logical=len(cores),
        affinity=cores[-1],
        memory=psutil.virtual_memory().total,
        rows=rows,
        boards=boards,
        live=live,
    )
    for mode in ("old", "new"):
        summaries = []
        for rep in range(3):
            r = [v[mode] for v in rows if v["repetition"] == rep]
            summaries.append(
                dict(
                    total_ms=sum(v["ms"] for v in r),
                    search_us=sum(v["search_us"] for v in r),
                    peak_bytes=max(v["peak_bytes"] for v in r),
                    connected=sum(v["connected"] for v in r),
                    expanded=sum(v["expanded"] for v in r),
                    passed=sum(v["ok"] for v in r),
                )
            )
        info[mode + "_profile"] = dict(
            runs=summaries, per_board_ms=stats([v[mode]["ms"] for v in rows])
        )
        print(mode, summaries)
    save(OUT / "bench.json", info)


if __name__ == "__main__":
    performance()
