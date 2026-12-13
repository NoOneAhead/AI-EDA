"""Paired cold manufacturing-base rebuild and per-revision process reuse. Python 3.11+, psutil."""

import sys
import platform
import json
import math
from pathlib import Path
from bench_040 import Probe
from boards_011 import ROOT, DESIGNS, save


def dist(rows, key):
    x = sorted(r[key] for r in rows)
    return dict(
        p50=x[(len(x) - 1) // 2], p95=x[math.ceil(0.95 * len(x)) - 1], worst=x[-1]
    )


def measure(exe, src, pad=None):
    probe = Probe(str(exe.resolve()))
    report = {}
    source = src.read_text(encoding="utf-8")

    def issue(q):
        data, row = probe.call("inspect", topic="manufacturing", query=q)
        assert row["ok"], data
        row.update(
            copper=data.pop("reuse_copper"),
            reuse=data.pop("reuse_base"),
            elapsed_us=data.pop("elapsed_us"),
        )
        for k in ("us", "rev"):
            data.pop(k, None)
        return data, row

    try:
        _, baseline = probe.call("eval", code=source)
        assert baseline["ok"]
        report.update(eval_ms=baseline["ms"])
        tasks = {
            "full": lambda i: dict(op="manufacturing_check", profile="economy"),
            "point": lambda i: dict(
                op="testpoint", test=dict(mode="bed", face="top" if i % 2 else "bottom")
            ),
            "panel": lambda i: dict(
                op="panelize",
                quantity=1000 + i,
                panel=dict(method="route", max_count=12, max=[240000, 240000]),
            ),
            "mask": lambda i: dict(op="dfm", mask_um=40 + 10 * (i % 2)),
        }
        if pad:
            tasks = {
                "local": lambda i: dict(
                    op="dfm", mask={pad: dict(expand=40 + 10 * (i % 2))}
                )
            }
        for k, task in tasks.items():
            samples = []
            cache = {}
            for i in range(21):
                query = task(i)
                if k == "full" or i == 0:
                    issue({"profile": "fine"})
                data, row = issue(query)
                assert row["copper"] == (k != "full" and i > 0)
                assert row["reuse"] == (k in ["point", "panel"] and i > 0)
                samples.append(row)
                key = json.dumps(query, sort_keys=True)
                assert cache.setdefault(key, data) == data
            # Always force a separate base reconstruction for each distinct warm request.
            for q, expected in cache.items():
                issue(dict(profile="fine"))
                fresh, row = issue(json.loads(q))
                assert not row["reuse"] and fresh == expected
            report[k] = dict(
                wire_ms=dist(samples, "ms"),
                server_us=dist(samples, "elapsed_us"),
                bytes=dist(samples, "out_bytes"),
                reused=sum(v["reuse"] for v in samples),
                copper_reuse=sum(v["copper"] for v in samples),
                n=len(samples),
                primitives=data["primitives"],
                checks=data["dfm"]["checks"] + data["dfa"]["checks"],
                errors=sum(data[t]["counts"].get("error", 0) for t in ("dfm", "dfa")),
                raw=samples,
            )
        report["peak_bytes"] = probe.rss
    finally:
        probe.close()
    return report


if __name__ == "__main__":
    exe, base, out = map(Path, sys.argv[1:4])
    result = {
        "environment": platform.platform(),
        "cpu": platform.processor(),
        "exe_bytes": exe.stat().st_size,
        "v010_bytes": base.stat().st_size,
        "cases": {},
    }
    for name, src in {
        **{s: DESIGNS[s] for s in ("mcu", "stm32", "stm32-4", "f405")},
        "industrial": ROOT / "examples/industrial.board",
        "sense": ROOT / "examples/sense.board",
    }.items():
        if "--extend" in sys.argv:
            if not result["cases"]:
                result = json.loads((out / "performance.json").read_bytes())
            row = result["cases"][name]
        else:
            row = measure(exe, src)
        pad = {"mcu": "M_U.1", "sense": "D1.1"}.get(name, "U1.1")
        row["pad"] = pad
        row["local"] = measure(exe, src, pad)["local"]
        result["cases"][name] = row
        save(out / "performance.json", result)
        print(name, row["full"]["wire_ms"], flush=True)
