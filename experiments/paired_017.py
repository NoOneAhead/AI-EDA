"""Alternate execution order to reduce bias. Keep unpaired measurements too."""

import os
from pathlib import Path

import common_016 as old
from bench_040 import percentile
from common_017 import EXE, OUT, Probe, digest, family, go, read, write


def run():
    report = read(OUT / "performance.json")
    before = Path(os.getenv("AIEDA_BASE", "build/v017/old.exe"))
    assert digest(before) == report["comparison"]["old"]["binary"]
    assert digest(EXE) == report["exe"]
    probes = [Probe(before), Probe(EXE)]
    measured = {}
    try:
        for key in "ABCE":
            data = [[], []]
            req = dict(op="budget", product=old.product(key))
            for i in range(13):
                for idx in [0, 1] if i % 2 == 0 else [1, 0]:
                    body, t = probes[idx].call("inspect", topic="system", query=req)
                    assert t["ok"] and body["status"] == "candidate"
                    data[idx].append(t["ms"])
            measured[key] = [
                dict(raw_ms=x, after_first=percentile([{"ms": a} for a in x[1:]], "ms"))
                for x in data
            ]
        p = probes[-1]
        d = dict(product=old.product("A"), case_um=11000, probe_um=400)
        a, w = family(p, op="build", design=d, physical=True)
        assert w["ok"]
        trials = []
        for i in range(10):
            q = dict(op="build", design=dict(d, case_um=11200 + 10 * i), physical=True)
            if i % 2 == 0:
                cold, c = go(q)
            warm, v = family(p, **q, base=a["rev"], preview=True)
            if i % 2 != 0:
                cold, c = go(q)
            assert (
                v["ok"]
                and cold
                and all(
                    cold[k] == warm[k]
                    for k in ("rev", "geometry", "status", "pi", "nets", "vias")
                )
            )
            assert "pi" in warm["hits"] and "routing" in warm["hits"]
            trials.append(
                dict(
                    warm_ms=v["ms"],
                    cold_ms=c["ms"],
                    ratio=c["ms"] / v["ms"],
                    hits=warm["hits"],
                    executed=warm["executed"],
                    equal=True,
                    estimated_bytes=warm["estimated_bytes"],
                )
            )
        report["alternating"] = dict(
            budget=measured,
            case_um=trials,
            statistics={
                k: percentile(trials, k) for k in ["warm_ms", "cold_ms", "ratio"]
            },
            scope="MCP warm build vs CLI fresh process with PI. No enclosure export or physical assembly pass.",
        )
        write(OUT / "performance.json", report)
        print(report["alternating"]["statistics"])
    finally:
        for p in probes:
            p.close()


if __name__ == "__main__":
    run()
