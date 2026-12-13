"""Measure MCP exploration and selection on the real compact board fixtures."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_engine import EXE, ROOT, call, rpc, stats


def measure(name, runs):
    src = (ROOT / "examples" / f"{name}.board").read_text(encoding="utf-8")
    search, select, rebuild = [], [], []
    rev, expected = 0, None
    with subprocess.Popen([EXE, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            rpc(proc, "initialize", dict(protocolVersion="2025-11-25", capabilities={},
                clientInfo=dict(name="search-bench", version="1")), 1)
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            for i in range(runs + 2):
                first = 2 + 3 * i
                report, t1, size = call(proc, "explore", dict(base=rev, code=src, count=8), first)
                assert report["rev"] == rev and report["best"] is not None
                top = report["candidates"][0]
                if expected is None:
                    expected = top
                assert top == expected
                pick, t2, _ = call(proc, "eval", dict(base=rev, batch=report["batch"],
                                                       variant=top["variant"]), first + 1)
                assert pick["from_explore"] and pick["rev"] == rev + 1
                cold, t3, _ = call(proc, "eval", dict(base=pick["rev"], code=src,
                                                      variant=top["variant"]), first + 2)
                assert not cold.get("from_explore") and cold["rev"] == rev + 2
                for key in ("vias", "length_um"):
                    assert cold[key] == pick[key] == top[key]
                rev = cold["rev"]
                if i >= 2:
                    search.append(t1)
                    select.append(t2)
                    rebuild.append(t3)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    return dict(best=expected, route_solves=report["route_solves"], failed=len(report["failures"]),
                explore_8=stats(search), select_cached=stats(select), rebuild=stats(rebuild),
                last_result_bytes=size)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    print(json.dumps({name: measure(name, 12) for name in ("filter4", "analog", "quad")}, indent=2))
