"""Pinned, paired comparisons and MCP transport sizes."""

from common_024 import read, save, sha, EXE, Path, enc, SRC
from common_017 import Probe
from bench_024 import stats
from engineering_025 import P, OUT
import psutil
import json
import os
import platform


def main():
    base = Path(os.getenv("AIEDA_024", "build/s25/base.exe")).resolve()
    assert sha(base) == read("output/v0.24.0/inventory.json")["engine"]
    p = psutil.Process()
    cores = p.cpu_affinity()
    p.cpu_affinity([cores[-1]])
    data = {}
    old = Probe(base)
    new = Probe(EXE)

    def rpc(key, q, app=new):
        block, s = app.rpc(
            "tools/call", dict(name="inspect", arguments=dict(topic="hdi", query=q))
        )
        a = json.loads(block["content"][0]["text"])
        s.update(bytes=len(enc(a)), error=block["isError"])
        data.setdefault(key, []).append(s)
        return a

    try:
        c = read(P / "C.json")
        b = read(P / "B.json")
        for i in range(5):
            for name, app in [("v24", old), ("v25", new)][:: 1 - 2 * (i % 2)]:
                q = read(SRC / "C.json")
                v = rpc(name, dict(q, detail=False), app)
                assert (
                    v["ok"]
                    and v["revision"]
                    == read("output/v0.24.0/C/report.json")["revision"]
                )
            for name, q in [
                ("model", dict(op="dynamic_model", mpn=b["mpn"])),
                ("em", dict(c, op="peec", detail=False)),
                ("B", b),
                ("C", dict(c, detail=False)),
                ("open", dict(b, op="pulse_open")),
            ]:
                a = rpc(name, q)
                assert a.get("numeric", {"converged": True})["converged"]
            w = rpc(
                "read",
                dict(
                    op="pulse_read",
                    view="wave",
                    key=a["key"],
                    **{"from": 1.3e-6, "to": 1.46e-6},
                    stride=5,
                    limit=3,
                ),
            )
            assert len(w["rows"]) == 3 and all(
                1.3e-6 <= r[0] <= 1.46e-6 for r in w["rows"]
            )
            for k in ("metrics", "events", "parts", "spectrum"):
                result = rpc(k, dict(op="pulse_read", key=a["key"], view=k, limit=2))
                assert "data" in result or "rows" in result
            assert "error" in rpc(
                "stale", dict(op="pulse_read", view="events", key="old")
            )
            assert (
                rpc("recovered", dict(op="pulse_read", key=a["key"], view="metrics"))[
                    "data"
                ]
                == a["metrics"]
            )
        save(
            OUT / "bench.json",
            dict(
                engine=sha(EXE),
                baseline=sha(base),
                size=[base.stat().st_size, EXE.stat().st_size],
                peak_rss=[old.rss, new.rss],
                cpu=platform.processor(),
                cores=len(cores),
                ram=psutil.virtual_memory().total,
                affinity=cores[-1],
                samples=data,
                stats={
                    k: {
                        f: stats([r[f] for r in a])
                        for f in ["ms", "bytes", "out_bytes", "in_bytes"]
                    }
                    for k, a in data.items()
                },
            ),
        )
    finally:
        old.close()
        new.close()
        p.cpu_affinity(cores)


if __name__ == "__main__":
    main()
