"""Measure electrical preflight and a complete cold solve over the same MCP pipe."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_engine import ROOT, EXE, call, rpc, stats


def main():
    code = (ROOT / "examples/mcu.board").read_text(encoding="utf-8")
    checks, full = [], []
    with subprocess.Popen([EXE, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            rpc(proc, "initialize", dict(protocolVersion="2025-11-25", capabilities={},
                clientInfo=dict(name="erc-bench", version="1")), 1)
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            rev = 0
            for i in range(110):
                data, t1, n = call(proc, "erc", dict(base=rev, code=code), 2 * i + 2)
                assert data["status"] == "pass" and data["rev"] == rev and not data["physical_checked"]
                result, t2, _ = call(proc, "eval", dict(base=rev, code=code, variant=4), 2 * i + 3)
                assert result["erc"] == "pass" and result["reused_nets"] == 0 and "from_explore" not in result
                rev = result["rev"]
                if i >= 10:
                    checks.append(t1)
                    full.append(t2)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    print(json.dumps(dict(fixture="mcu.board", warmup=10, mcp_erc=stats(checks),
                          mcp_eval_variant4=stats(full), erc_bytes=n), indent=2))


if __name__ == "__main__":
    main()
