"""Same-machine paired MCP measurements. Time includes serialization in both directions."""

import os
import platform
import statistics
import math
import tempfile
from pathlib import Path
from common_017 import Probe
from run_022 import invoke, compare, EXE, OUT22, read, sha, write, verify
from copy import deepcopy


def stats(rows):
    ms = sorted(r["ms"] for r in rows)
    return dict(
        n=len(ms),
        p50_ms=statistics.median(ms),
        p95_ms=ms[math.ceil(len(ms) * 0.95) - 1],
        max_ms=ms[-1],
        tx_max=max(r["in_bytes"] for r in rows),
        rx_max=max(r["out_bytes"] for r in rows),
        raw=rows,
    )


def run():
    base = Path(os.getenv("AIEDA_021", "build/h22/base.exe"))
    assert sha(base) == read(Path("output/v0.21.0/inventory.json"))["engine"]
    report = dict(
        host=platform.processor(), cores=os.cpu_count(), samples={}, binary={}
    )
    for label, exe in [("v021", base), ("v022", Path(EXE))]:
        report["binary"][label] = dict(bytes=exe.stat().st_size, sha256=sha(exe))
        p = Probe(exe)

        def sample(n, topic, q, iterations=13):
            rows = []
            for _ in range(iterations):
                v, a = p.call("inspect", topic=topic, query=q)
                assert a["ok"] and v.get("ok", True), v
                rows.append(a)
            report["samples"][n] = stats(rows)
            return v

        try:
            for k in ["TLV75533PDBVR", "LMR54410DBVR"]:
                sample(label + k, "component", dict(op="inspect", mpn=k))
            if label == "v021":
                continue
            r = read(OUT22 / "B/result.json")
            d = deepcopy(r["board"])
            a = next(p for p in d["parts"] if p["id"] == "R1")
            a["at"][0] -= 300
            fix = dict(
                op="repair",
                board=d,
                previous=dict(routes=r["routes"]),
                dirty=["SCL", "V33"],
            )
            cold = dict(op="solve", board=d)
            out = sample("repair", "hdi", fix)
            assert out["retained"] > 0
            sample("cold", "hdi", cold)
            report["retained"] = out["retained"]
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "cam"
                warm, _ = invoke(dict(fix, detail=True), path)
                full, _ = invoke(dict(cold, detail=True))
                assert warm["ok"] and full["ok"] and warm["key"] == full["key"]
                report["identical_per_net"] = {a["net"]: a for a in warm["routes"]} == {
                    a["net"]: a for a in full["routes"]
                }
                report["repair_cam"] = verify(path, d, warm["routes"])
                report["change"] = dict(
                    part="R1",
                    delta_x_um=-300,
                    dirty=fix["dirty"],
                    length=[z["length_um"] for z in (r, warm, full)],
                )
            q = dict(compare("B"), detail=False)
            seq = sample("serial", "hdi", dict(q, serial=True), 5)
            par = sample("parallel", "hdi", q, 5)
            assert seq["selected"] == par["selected"] and seq["key"] == par["key"]
            sample("capacity", "hdi", dict(op="capacity", um=[800, 400, 100, 100]), 30)
            report["process_peak"] = p.rss
        finally:
            p.close()
    for k, v in report["samples"].items():
        print(k, round(v["p50_ms"], 3), v["rx_max"])
    write(OUT22 / "bench.json", report)


if __name__ == "__main__":
    run()
