"""Real module timing, MCP increment and synthetic two-pad networks."""

from common_016 import EXE, OUT, read, write, freeze, product, measured
from bench_040 import Probe, percentile
from hashlib import sha256
import platform
import math


def stress(n):
    # Independent two-terminal nets. Each group stays free to auto-place in
    # a disjoint cell. This measures geometry scaling, not system complexity.
    side = math.ceil(math.sqrt(n // 2))
    size = side * 8
    lines = [
        f"board stress = rect({size}mm,{size}mm) | layers(2)",
        "rules grid=0.25mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced",
    ]
    for i in range(n // 2):
        x, y = i % side * 8, i // side * 8
        for j in (0, 1):
            lines.append(
                f'R{2 * i + j} = device("CRCW08051K00FKEA") | auto({x}mm,{y}mm,{x + 8}mm,{y + 8}mm)'
            )
        lines.append(f"net L{i} = [R{2 * i}.1,R{2 * i + 1}.1]")
        lines.append(f"net H{i} = [R{2 * i}.2,R{2 * i + 1}.2]")
    return "\n".join(lines) + "\n"


def main():
    freeze()
    target = OUT / "performance.json"
    perf = dict(
        sha256=sha256(EXE.read_bytes()).hexdigest(),
        exe_bytes=EXE.stat().st_size,
        os=platform.platform(),
        architecture=platform.machine(),
        real={},
        synthetic={},
    )
    gen = read(OUT / "engineering.json")
    for k in "ABCE":
        probe = Probe(EXE)
        try:
            req = product(k)
            ops = []
            for j in range(11):
                result, row = probe.call(
                    "inspect", topic="system", query=dict(product=req, op="budget")
                )
                assert row["ok"] and result["status"] == "candidate", result
                ops.append(dict(row, **result["time_us"]))
            r = read(OUT / k / "system.json")
            t = r["trials"][r["verification"]["selected"]]
            stats = {
                key: percentile(ops[1:], key)
                for key in [
                    "architecture",
                    "electrical",
                    "allocation",
                    "compose",
                    "total",
                    "ms",
                    "out_bytes",
                ]
            }
            perf["real"][k] = dict(
                placed=t["geometry"]["parts"],
                assembly_us=r["verification"]["assembly_us"],
                place_parse_us=t["place_us"],
                route_check_us=t["route_us"],
                attempts=r["verification"]["selected"] + 1,
                export=gen[k]["cost"],
                mcp=stats,
                peak_bytes=probe.rss,
            )
            if k == "A":
                data = []
                for i in range(3):
                    p = product(k)
                    if i:
                        p["input"]["source_ohm"] = 15
                    query = dict(
                        op="solve", incremental=i == 1, product=p, field="/verification"
                    )
                    solved, item = probe.call("inspect", topic="system", query=query)
                    assert item["ok"], solved
                    geom = solved["geometry"]
                    data.append(
                        dict(
                            ms=item["ms"],
                            reused=geom["reused_nets"],
                            nets=geom["nets"],
                            geometry=geom["constraints"],
                            voltage=solved["power"]["metrics"]["min_load_v"],
                            dc=solved["electrical"]["dc"]["metrics"],
                        )
                    )
                assert (
                    data[1]["geometry"] == data[2]["geometry"]
                    and data[1]["dc"] == data[2]["dc"]
                )
                perf["edit"] = data
        finally:
            probe.close()
        write(target, perf)
    for n in (50, 100, 250, 500, 1000):
        board = stress(n)
        outcome = {}
        for stage in ("place", "eval"):
            v, info = measured([stage, "-"], board.encode(), timeout=60)
            if v:
                info.update(
                    parts=len(v["parts"]) if stage == "place" else v["parts"],
                    nets=v["nets"],
                    status=v.get("status", "placed"),
                )
            outcome[stage] = info
            if v is None:
                break
        perf["synthetic"][n] = outcome
        print(n, outcome, flush=True)
        write(target, perf)


if __name__ == "__main__":
    main()
