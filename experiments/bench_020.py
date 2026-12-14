"""Latency in a live MCP session, wall time and peak working set in fresh processes."""

import math
import os
import statistics
from pathlib import Path

from common_018 import Probe, cli, hardware
from common_020 import EXE, LIB, OLD, OUT, TMP, digest, read, save, solve


def stats(w):
    v = sorted(x["ms"] for x in w)
    return dict(
        n=len(v),
        p50=statistics.median(v),
        p95=v[math.ceil(0.95 * len(v)) - 1],
        worst=max(v),
        max_bytes=max(x.get("out_bytes", x.get("output_bytes", 0)) for x in w),
        samples=w,
    )


def main():
    base = Path(os.getenv("AIEDA_POWER_BASE", TMP / "base.exe"))
    assert digest(base) == read(OLD / "bench.json")["engine"]
    bench = dict(
        engine=digest(EXE),
        previous=digest(base),
        machine=hardware(),
        size=EXE.stat().st_size,
        previous_size=base.stat().st_size,
        mcp={},
        cli={},
        scope="wall ms including JSON, shared unpinned workstation, no exclusions",
    )
    qs = read(LIB / "models.json")["cases"]
    checks = {k: solve(q) for k, q in qs.items()}
    save(OUT / "models.json", dict(input=digest(LIB / "models.json"), result=checks))
    b = OUT / "supplies/p06"
    q = dict(read(b / "request.json"), field=False, deposits=False, detail=False)
    tree = q["tree"]
    p = Probe(EXE)
    try:
        init, cost = p.call("eval", code=(b / "source.board").read_text())
        assert cost["ok"], init
        bench["startup"] = cost

        def run(k, request, n=7, topic="physics"):
            ws = []
            for i in range(n):
                x = request(i) if callable(request) else request
                a, w = p.call("inspect", topic=topic, query=x)
                assert w["ok"], str(a)[:270]
                ws.append(
                    dict(
                        w,
                        status=a.get("status"),
                        reuse=a.get("numeric", {}).get("reuse"),
                        heat_w=a.get("metrics", {}).get("heat_w"),
                        valid=a.get("valid"),
                        failed=a.get("failed"),
                    )
                )
            bench["mcp"][k] = stats(ws)
            print(k, bench["mcp"][k]["p50"], bench["mcp"][k]["max_bytes"], flush=True)

        run("loss", qs["gate"])
        run("tree", dict(tree, detail=False))
        run("average", qs["rectifier"])
        run("switch", dict(qs["step"], detail=False))
        run(
            "steady",
            dict(
                op="thermal",
                plating_um=20,
                ambient_c=30,
                thermal_um=1000,
                raster_um=100,
                h_w_m2k=10,
                watts={"U1": 0.2},
            ),
        )
        run("cold", dict(q, cold=True), 3)
        run("joule", dict(q, one_way=True), 3)
        run("coupled", q, 3)
        run("local", lambda i: dict(q, watts={"CB": 0.001 * (i + 1)}), 4)
        run(
            "cycle",
            dict(
                q,
                step_s=0.25,
                schedule=[dict(seconds=0.2, scale=1.0), dict(seconds=0.8, scale=0.0)],
            ),
            3,
        )
        for k, nets in [("reroute", ["FB"]), ("compare", ["SW", "FB", "VIN"])]:
            run(
                k,
                dict(
                    op="compare",
                    objectives=["0.rise_k", "0.max_drop_v", "length_um"],
                    candidates=[dict(reroute=[x]) for x in nets],
                    physics=[q],
                ),
                3,
                "pcb",
            )
        bench["peak_mcp_bytes"] = p.rss
    finally:
        p.close()
    save(OUT / "bench.json", bench)
    file = OLD / "cluster/A"
    query = read(file / "pi.json")["request"]
    for name, engine in [("prior", base), ("current", EXE)]:
        item = cli(engine, "physics", file / "system.board", query)
        r = item["result"]
        assert r, item["cost"]
        bench["cli"][name] = dict(
            cost=item["cost"],
            metrics=r["metrics"],
            status=r["status"],
            steps=r["stable_steps"],
            request=digest(file / "pi.json"),
        )
        print(name, item["cost"], flush=True)
        save(OUT / "bench.json", bench)


if __name__ == "__main__":
    main()
