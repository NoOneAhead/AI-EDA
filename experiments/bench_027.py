"""Pinned, alternating cold and retained-answer MCP measurements, entire JSON-RPC envelope."""

from common_024 import EXE
from cycles_027 import *
from common_017 import Probe
from bench_024 import stats
import platform, psutil, json


def main():
    old = Path(os.environ.get("AIEDA_026", "build/s27/base.exe")).resolve()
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
        d = read(P / "A-three.json")
        corner = read(O / "B/7/12/request.json")
        for i in range(5):
            for j in [0, 1][:: 1 - 2 * (i % 2)]:
                for label, q in [("dpt", c), ("pcb", read("examples/power24/C.json"))]:
                    rpc(f"v{j + 26}-{label}", dict(q, detail=False), j)
            for label, q in [
                ("axial", read(P / "field-pair.json")),
                ("budget", read(P / "budget.json")),
                ("fault", read(P / "faults.json")),
                ("period", d),
            ]:
                rpc(label, dict(q, detail=False))
            v = rpc("open", dict(op="study_open", request=d))
            for n in range(10):
                rpc(
                    "page",
                    dict(
                        op="pulse_read",
                        view="item",
                        path="/cycle/ledger/branches/H0",
                        key=v["key"],
                    ),
                )
            if i < 3:
                rpc("assembly", dict(read(P / "assembly.json"), detail=False))
                rpc("cycle7", dict(corner, detail=False))
                v = rpc("full_point", dict(op="study_open", request=corner))
                rpc(
                    "snubber",
                    dict(
                        op="pulse_read",
                        view="item",
                        path="/cycle/ledger/branches/snub_r",
                        key=v["key"],
                    ),
                )
            print(i, flush=True)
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
