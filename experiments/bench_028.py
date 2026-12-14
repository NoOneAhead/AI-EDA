"""Alternating engine order. Log complete MCP wire bytes, including error envelopes."""

from complete_028 import *
from common_017 import Probe
from bench_024 import stats
import platform, psutil


def main():
    old = Path(os.environ.get("AIEDA_027", W / "base.exe")).resolve()
    assert sha(old) == read(B / "inventory.json")["engine"]
    proc = psutil.Process()
    cores = proc.cpu_affinity()
    proc.cpu_affinity([cores[-1]])
    clients = [Probe(old), Probe(EXE)]
    raw = {}

    def rpc(name, q, j=1):
        block, row = clients[j].rpc(
            "tools/call", dict(name="inspect", arguments=dict(topic="hdi", query=q))
        )
        v = json.loads(block["content"][0]["text"])
        assert not block["isError"], str(v)[:100]
        row.update(process_peak=clients[j].rss)
        raw.setdefault(name, []).append(row)
        return v

    try:
        for i in range(7):
            for j in [0, 1][:: 1 - 2 * (i % 2)]:
                for key, f in [
                    ("dpt", "pulse25/C"),
                    ("pcb", "power24/C"),
                    ("logic", "system27/faults"),
                ]:
                    rpc(
                        f"v{27 + j}-{key}",
                        dict(read(f"examples/{f}.json"), detail=False),
                        j,
                    )
            for k in ["qualify", "repair", "tree", "regen", "record", "faults"]:
                rpc(k, dict(read(P / f"{k}.json"), detail=False))
            v = rpc("open", dict(op="study_open", request=read(P / "qualify.json")))
            for _ in range(7):
                rpc(
                    "summary",
                    dict(
                        op="pulse_read",
                        view="item",
                        key=v["key"],
                        path="/summary/status",
                    ),
                )
            print(i, flush=True)
        data = {
            k: dict(
                **stats([s["ms"] for s in a]),
                rx=max(s["in_bytes"] for s in a),
                tx=max(s["out_bytes"] for s in a),
            )
            for k, a in raw.items()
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
                peak=[c.rss for c in clients],
                unit="ms",
                report=data,
                raw=raw,
            ),
        )
        print(data)
    finally:
        for x in clients:
            x.close()


if __name__ == "__main__":
    main()
