"""Paired complete vs incremental runs. Python 3.11+, psutil for the OS peak RSS.
All requested trials are retained, including failures and warmup outcomes."""
import argparse
import json
import math
import platform
import statistics
import subprocess
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]


def percentile(rows, key):
    xs = sorted(row[key] for row in rows)
    return dict(n=len(xs), p50=round(statistics.median(xs), 5),
                p95=round(xs[math.ceil(0.95 * len(xs)) - 1], 5))


def metrics(exe, board, count):
    rows = []
    for _ in range(count):
        result = subprocess.run([exe, 'profile', board], capture_output=True, check=True)
        profile = json.loads(result.stdout)
        rows.append({k.replace('_ns', '_ms'): v / 1e6 for k, v in profile["metrics"].items()})
    return dict(raw_ms=rows, stats_ms={k: percentile(rows, k) for k in rows[0]})


class Probe:
    def __init__(self, exe, cwd=None):
        self.p = subprocess.Popen([exe, "mcp"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.monitor = psutil.Process(self.p.pid)
        self.counter = 0
        self.rss = 0
        self.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                               "clientInfo": {"name": "bench040", "version": "1"}})
        self.p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')

    def rpc(self, method, params):
        self.counter += 1
        raw = json.dumps(dict(jsonrpc="2.0", id=self.counter, method=method, params=params),
                         separators=(",", ":")).encode() + b"\n"
        t = time.perf_counter_ns()
        self.p.stdin.write(raw)
        self.p.stdin.flush()
        reply = self.p.stdout.readline()
        ns = time.perf_counter_ns() - t
        info = self.monitor.memory_info()
        self.rss = max(self.rss, getattr(info, 'peak_wset', info.rss))
        return json.loads(reply)["result"], dict(ms=ns / 1e6, in_bytes=len(raw), out_bytes=len(reply))

    def call(self, tool, **args):
        block, item = self.rpc("tools/call", dict(name=tool, arguments=args))
        data = json.loads(block['content'][0]['text'])
        item.update(ok=not block["isError"], server_us=data["us"])
        for key in ("cost", "code", "error", "constraints", "erc", "delta"):
            if key in data and not (key == "code" and not block["isError"]):
                item[key] = data[key]
        return data, item

    def close(self):
        self.p.stdin.close()
        assert self.p.wait(timeout=10) == 0


def edited_code(code, edits):
    lines = [f"pose {e['id']} = {e['at_um'][0]/1000:.3f}mm,{e['at_um'][1]/1000:.3f}mm,{e['rot']}"
             for e in edits]
    return code.rstrip() + "\n" + "\n".join(lines) + "\n"


def compare(probe, code, rev, variant, edits, name, count):
    # Both paths see the very same intent, including orientation. Both run
    # full-board DRC and do not mutate the baseline or use the explore cache.
    source = edited_code(code, edits)
    trials = []
    for i in range(count):
        trial = {}
        for mode in (["inc", "full"] if i % 2 == 0 else ["full", "inc"]):
            arg = dict(edits=edits) if mode == "inc" else dict(code=source, variant=variant)
            result, item = probe.call("eval", base=rev, preview=True, delta=True, **arg)
            assert result["rev"] == rev
            if item["ok"]:
                assert result["constraints"]["hard"] == "pass"
                assert result["erc"] in ("pass", "unmodeled")
                assert set(e["id"] for e in edits).issubset(result["delta"]["parts"])
                if mode == "full":
                    assert result["cost"]["mode"] == "full" and not result["cost"]["reused"]
            trial[mode] = item
        trials.append(trial)
        print(name, i + 1, [(k, x.get('code', 'ok'), round(x['ms'], 2)) for k, x in trial.items()], flush=True)
    stats = {}
    for mode in ("inc", "full"):
        rows = [t[mode] for t in trials]
        stats[mode] = {k: percentile(rows, k) for k in ("ms", "in_bytes", "out_bytes")}
        stats[mode]["passes"] = sum(r["ok"] for r in rows)
    if all(stats[m]["passes"] == count for m in stats):
        stats["speedup"] = round(stats["full"]["ms"]["p50"] / stats["inc"]["ms"]["p50"], 2)
        stats["reuse_pct"] = round(statistics.mean(
            t["inc"]["cost"]["reused"] / t["inc"]["cost"]["total"] * 100 for t in trials), 2)
    return dict(name=name, edits=edits, stats=stats, trials=trials)


def run(exe, board, cases, count, stages):
    code = board.read_text(encoding="utf-8")
    report = dict(fixture=board.name, stages=metrics(exe, board, stages))
    probe = Probe(exe)
    try:
        snap, initial = probe.call("eval", code=code)
        assert initial["ok"]
        rev = snap["rev"]
        report["initial"] = initial
        for operation, tool, args in [
            ("catalog", "inspect", dict(topic="catalog", mpn="STM32F103C8T6", field="pin.PA6")),
            ("erc", "erc", dict(code=code, base=rev))]:
            items = [probe.call(tool, **args)[1] for _ in range(33)]
            assert all(x["ok"] for x in items)
            report[operation] = dict(warmup=3, raw=items, stats={key: percentile(items[3:], key)
                                       for key in ("ms", "in_bytes", "out_bytes", "server_us")})
        report["pairs"] = []
        for name, offsets in cases:
            edits = []
            for ref, dx, dy in offsets:
                part, _ = probe.call("inspect", target=ref)
                x, y = part["center_um"]
                edits.append(dict(id=ref, at_um=[x + dx, y + dy], rot=part["angle"]))
            report["pairs"].append(compare(probe, code, rev, snap.get("variant", 0), edits, name, count))
        report["peak_working_set_bytes"] = probe.rss
        status, _ = probe.call("inspect", topic="source")
        assert status["code"] == code and status["rev"] == rev
    finally:
        probe.close()
    return report


def main():
    args = argparse.ArgumentParser()
    args.add_argument("exe", type=Path)
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--count", type=int, default=5)
    args.add_argument("--stages", type=int, default=5)
    a = args.parse_args()
    if not __debug__ or min(a.count, a.stages) < 1:
        args.error("requires assertions and positive trial counts")
    exe = a.exe.resolve()
    machine = dict(system=platform.system(), machine=platform.machine(), cpu=platform.processor(),
                   logical_cpus=psutil.cpu_count(), executable_bytes=exe.stat().st_size,
                   solver=subprocess.check_output([exe, "-V"], text=True).strip())
    report = dict(machine=machine, units="MCP round trip ms, UTF-8 JSON-RPC bytes including newline",
                  trials="Alternate path order. Unchanged session base. Count all failures. No warmup discarded on pairs.")
    tests = [
        ("filter4", [("move_R1", [("R1", 2000, 0)])], 30),
        ("stm32", [("led", [("D2", 0, 500)]), ("uart", [("R12", 500, 0)]),
                   ("batch", [("R12", 500, 0), ("D2", 0, 500)]),
                   ("reset", [("S1", -500, 0)]), ("bypass", [("C1", 375, 0)])], a.count),
    ]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    for name, cases, count in tests:
        report[name] = run(exe, ROOT / f"examples/{name}.board", cases, count, a.stages)
        a.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
