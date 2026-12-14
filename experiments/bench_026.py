"""Pinned, alternating cold and retained-answer MCP measurements, entire JSON-RPC envelope."""

from robust_026 import *
from common_017 import Probe
from bench_024 import stats
import platform, psutil, json


def main():
    old = Path(os.environ.get("AIEDA_025", "build/s26/base.exe")).resolve()
    assert sha(old) == read(B / "inventory.json")["engine"]
    proc = psutil.Process()
    cores = proc.cpu_affinity()
    proc.cpu_affinity([cores[-1]])
    apps = [Probe(old), Probe(EXE)]
    rows = {}

    def rpc(name, q, j=1):
        block, stat = apps[j].rpc(
            "tools/call", dict(name="inspect", arguments=dict(topic="hdi", query=q))
        )
        v = json.loads(block["content"][0]["text"])
        stat.update(process_peak=apps[j].rss, error=block["isError"])
        rows.setdefault(name, []).append(stat)
        if "error" in v and name != "stale":
            raise ValueError((name, v))
        return v

    try:
        c = read("examples/pulse25/C.json")
        f = dict(c, op="distributed", mesh_um=1050, detail=False)
        a = read(P / "A.json")
        for i in range(5):
            for j in range(2) if i % 2 == 0 else reversed(range(2)):
                for label, q in [
                    ("peec", dict(c, op="peec", detail=False)),
                    ("DPT", dict(c, detail=False)),
                    ("board", dict(read("examples/power24/C.json"), detail=False)),
                ]:
                    rpc(f"v{j + 25}-{label}", q, j)
            for name, z in [
                ("audit", dict(op="model_audit", mpn=c["mpn"])),
                ("bar_pair", dict(a, detail=False)),
                ("volume", f),
                (
                    "newDPT",
                    dict(
                        f, op="dpt", distributed=True, compact="graph", package_corner=1
                    ),
                ),
                ("cached", dict(op="study_open", request=a)),
            ]:
                v = rpc(name, z)
            assert (
                len(
                    rpc(
                        "frequency",
                        dict(
                            op="pulse_read",
                            key=v["key"],
                            view="array",
                            path="/network/rows",
                            offset=i,
                        ),
                    )["rows"]
                )
                == 1
            )
            assert "error" in rpc(
                "stale",
                dict(
                    op="pulse_read", key="expired", view="array", path="/network/rows"
                ),
            )
            print(i, flush=True)
        d = read(P / "D.json")
        for i in range(3):
            v = rpc("joint", dict(op="study_open", request=d))
            for key, path in [
                ("sense", "/sampling/traces/0/wave"),
                ("window", "/sampling/traces/0/windows"),
                ("error_budget", "/sampling/filters/0/tests"),
            ]:
                r = rpc(
                    key,
                    dict(
                        op="pulse_read",
                        key=v["key"],
                        view="array",
                        path=path,
                        offset=i,
                        limit=1,
                    ),
                )
                assert len(r["rows"]) == 1
        data = {
            k: dict(
                **stats([r["ms"] for r in a]),
                rx=max(r["in_bytes"] for r in a),
                tx=max(r["out_bytes"] for r in a),
            )
            for k, a in rows.items()
        }
        save(
            O / "bench.json",
            dict(
                engine=sha(EXE),
                baseline=sha(old),
                host=platform.processor(),
                logical=psutil.cpu_count(),
                pinned=cores[-1],
                memory=psutil.virtual_memory().total,
                size=[old.stat().st_size, EXE.stat().st_size],
                peak=[a.rss for a in apps],
                unit="ms",
                report=data,
                raw=rows,
            ),
        )
        print(data)
    finally:
        for app in apps:
            app.close()
        proc.cpu_affinity(cores)


if __name__ == "__main__":
    main()
