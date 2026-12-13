"""Run on Windows with psutil. The 0.4.0 and 0.5.0 exes are separate inputs.
The earlier version runs the very same F103 input and local movement offsets.
Keep failed trials. Do not count a rejected edit as a speedup.
"""
import argparse
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import statistics
import subprocess
import time

import psutil

from bench_040 import ROOT, Probe, compare

CASES = ("stm32", "stm32-4", "f405", "coupon6", "coupon8")


def stats(samples):
    a = sorted(samples)
    if not a:
        return None
    return dict(n=len(a), p50=round(statistics.median(a), 6),
                p95=round(a[math.ceil(.95*len(a))-1], 6), worst=round(a[-1], 6))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cli(exe, *args):
    start = time.perf_counter_ns()
    proc = subprocess.run([exe, *args], capture_output=True)
    ms = (time.perf_counter_ns() - start) / 1e6
    data = json.loads(proc.stdout or proc.stderr)
    return dict(ok=not proc.returncode, response=data, process_ms=ms,
                out_bytes=len(proc.stdout) + len(proc.stderr))


def session(exe, board, count, baseline):
    code = board.read_text(encoding="utf-8")
    name = board.stem
    p = Probe(exe)
    data = {}
    try:
        snap, first = p.call("eval", code=code)
        data.update(status=snap, initial=first, initial_peak_bytes=p.rss)
        if not first["ok"]:
            return data
        rev = snap["rev"]
        if not baseline:
            for op, query in [
                ("net", dict(net="H" if name.startswith("coupon") else "DM" if name == "f405" else "SCK")),
                ("region", dict(net="GND", box_um=[0, 0, 5000, 5000], pitch_um=250))]:
                _, data[op] = p.call("inspect", topic="space", query=dict(op=op, **query))
        if name.startswith("coupon"):
            return data
        tx = "R1" if name == "f405" else "R12"
        offsets = [("led", [("D2", 0, 500)]), ("uart", [(tx, 500, 0)]),
                   ("batch", [(tx, 500, 0), ("D2", 0, 500)]), ("reset", [("S1", -500, 0)]),
                   ("bypass", [("C1", 375, 0)])]
        data["pairs"] = []
        for what, moves in offsets:
            edits = []
            for part, dx, dy in moves:
                target, _ = p.call("inspect", target=part)
                x, y = target["center_um"]
                edits.append(dict(id=part, at_um=[x+dx, y+dy], rot=target["angle"]))
            pair = compare(p, code, rev, snap["variant"], edits, what, count)
            for mode in ("inc", "full"):
                trials = [row[mode] for row in pair["trials"]]
                for k in ("ms", "server_us", "in_bytes", "out_bytes"):
                    pair["stats"][mode][k] = stats([x[k] for x in trials])
                pair["stats"][mode]["accepted_ms"] = stats([x["ms"] for x in trials if x["ok"]])
            data["pairs"].append(pair)
        current, _ = p.call("inspect", topic="source")
        assert current["code"] == code and current["rev"] == rev
        return data
    finally:
        data["peak_bytes"] = p.rss
        p.close()


def run(args):
    old, new = (p.resolve() for p in (args.baseline, args.exe))
    os.environ["AIEDA_LIBRARY"] = str(ROOT / "library")
    binaries = []
    for exe, ver in [(old, "0.4.0"), (new, "0.5.0")]:
        assert subprocess.check_output([exe, "-V"], text=True).strip() == "aieda " + ver
        binaries.append(dict(version=ver, sha256=digest(exe), bytes=exe.stat().st_size))
    boards = dict(v040=(old, ROOT / "examples/stm32.board"))
    boards.update({k: (new, ROOT / f"examples/{k}.board") for k in CASES})
    assert digest(boards["stm32"][1]) == "869538e7654dd6a4a815d86068616a59d300bb660690e57920e56b2435d7ef14"
    report = dict(binaries=binaries, os=platform.platform(), arch=platform.machine(),
                  cpu=platform.processor(), threads=psutil.cpu_count(),
                  memory="peak working set (Windows), RSS sample otherwise",
                  method="median, nearest-rank P95, maximum. Profile in fresh processes, no warmups. "
                         "Pairs alternate order, no mutation. Bytes include JSON-RPC framing.",
                  profiles={name: dict(input_sha256=digest(file), samples=[])
                            for name, (_, file) in boards.items()}, sessions={}, explore={})
    args.out.parent.mkdir(exist_ok=True, parents=True)

    def save():
        args.out.write_text(json.dumps(report, indent=2)+"\n", encoding="utf8", newline="\n")

    for trial in range(args.count):
        for key in list(boards)[::(-1 if trial % 2 else 1)]:
            exe, board = boards[key]
            row = cli(exe, "profile", board)
            report["profiles"][key]["samples"].append(row)
            print("profile", key, trial, row["ok"], round(row["process_ms"], 1), flush=True)
        save()
    for name, block in report["profiles"].items():
        ok = [row["response"] for row in block["samples"] if row["ok"]]
        block["passed"] = len(ok)
        block["wall_ms"] = stats([row["process_ms"] for row in block["samples"]])
        if ok:
            block["stages_ms"] = {k[:-3]: stats([s["metrics"][k]/1e6 for s in ok]) for k in ok[0]["metrics"]}
            block["work"] = {k: stats([s["result"]["cost"][k] for s in ok])
                             for k in ("ripped", "attempts", "nodes", "searches")}
        out = ROOT / "output" / ("v0.4.0/stm32" if name == "v040" else "v0.5.0/"+name)
        if (out / "manifest.json").is_file():
            block["export_bytes"] = sum(x.stat().st_size for x in out.iterdir() if x.is_file())
            block["cam_bytes"] = sum(x.stat().st_size for x in out.iterdir() if x.suffix in (".gbr", ".drl"))
    save()
    for key, (exe, board) in boards.items():
        print("MCP", key, flush=True)
        report["sessions"][key] = session(exe, board, args.count, key == "v040")
        save()
    for key, (exe, board) in list(boards.items())[:4]:
        print("explore", key, flush=True)
        report["explore"][key] = cli(exe, "explore", board, "8")
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=5)
    options = parser.parse_args()
    if options.count <= 0 or not __debug__:
        parser.error("need assertions and a positive count")
    run(options)
