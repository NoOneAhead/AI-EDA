"""Paired CPU trials. Source generation is excluded. Each capture uses a fresh MCP process."""

import math
import os
import platform
import statistics
import time
import subprocess
import tempfile
import zipfile
import random
from pathlib import Path
import numpy as np
from lab_015 import EXE, OUT, SPEC, SEAL, capture, channel, dump
from accuracy_015 import dataset, CIRCUIT
from bench_040 import Probe
from assembly_014 import sha


def stats(rows):
    a = sorted(rows)
    return dict(
        n=len(a),
        p50=statistics.median(a),
        p95=a[math.ceil(0.95 * len(a)) - 1],
        worst=a[-1],
    )


def ms():
    return time.perf_counter_ns() / 1e6


def call(p, q):
    r, b = p.call("inspect", topic="experiment", query=q)
    assert b["ok"], r
    return r, b


def bandwidth(n, c, folder):
    raw = folder / "input.f64"
    tile = np.arange(8192)[:, None]
    data = np.sin(2 * np.pi * (np.arange(c)[None, :] + 1) * 32 * tile / 8192).astype(
        "<f8"
    )
    with raw.open("wb") as f:
        for start in range(0, n, len(data)):
            data[: n - start].tofile(f)
    rows = []
    for i in range(SPEC["performance"]["runs"]):
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            dst = Path(temp) / "record"
            started = ms()
            p = Probe(EXE)
            handshake = ms() - started
            try:
                query = capture(
                    raw, dst, channels=[channel(id=f"v{j}") for j in range(c)]
                )
                r, imp = call(p, query)
                assert r["samples"] == n
                a, one = call(p, dict(op="inspect", record=str(dst), channel="v0"))
                assert abs(a["metrics"]["rms"] - 0.70711) < 0.01
                _, local = call(
                    p, dict(op="inspect", record=str(dst), start=n - 8, count=8)
                )
                z, fft = call(
                    p,
                    dict(
                        op="spectrum",
                        record=str(dst),
                        channel="v0",
                        fft=SPEC["performance"]["fft"],
                    ),
                )
                assert z["peak"]["hz"] == 32
                replay, verify = call(p, dict(op="replay", record=str(dst)))
                assert replay["status"] == "reproduced"
                rows.append(
                    dict(
                        handshake_ms=handshake,
                        import_stats_ms=imp["ms"],
                        input_MiB_s=raw.stat().st_size * 1000 / (imp["ms"] * 2**20),
                        reread_stats_and_verify_ms=verify["ms"],
                        indexed_stats_ms=one["ms"],
                        last_eight_ms=local["ms"],
                        chunked_fft_ms=fft["ms"],
                        peak_rss_mib=p.rss / 2**20,
                        max_summary_bytes=max(
                            b["out_bytes"] for b in [imp, one, fft, verify]
                        ),
                        file_bytes=raw.stat().st_size,
                        indexed_bytes=(dst / "rows.f64").stat().st_size,
                    )
                )
            finally:
                p.close()
    return dict(
        n=n,
        channels=c,
        trials=rows,
        summary={k: stats([x[k] for x in rows]) for k in rows[0]},
    )


def queries():
    data, _ = dataset("thermal", 1.1, random.Random(SPEC["seed"]))
    result = {}
    for q in [
        dict(op="calibrate", **data),
        dict(op="diagnose", observations=dict(gain=-2.13, bias=1.66), circuit=CIRCUIT),
    ]:
        cold = []
        hot = []
        sizes = []
        for _ in range(7):
            begin = ms()
            p = Probe(EXE)
            try:
                call(p, q)
                cold.append(ms() - begin)
                for _ in range(15):
                    r, b = call(p, q)
                    hot.append(b["ms"])
                    sizes.append(b["out_bytes"])
                    if q["op"] == "calibrate":
                        assert r["status"] == "holdout_pass"
            finally:
                p.close()
        result[q["op"]] = dict(
            cold_ms=stats(cold), warm_ms=stats(hot), reply_bytes=stats(sizes)
        )
    return result


def paired(folder):
    os.environ["AIEDA_LIBRARY"] = str(Path("library").resolve())
    path = Path(os.environ.get("AIEDA_PREVIOUS", "dist/AI-EDA-v0.14.0-windows-x64.zip"))
    prev = folder / "old.exe"
    with zipfile.ZipFile(path) as z:
        prev.write_bytes(z.read("dist/aieda.exe"))
    versions = [("previous", prev), ("current", EXE)]
    times = {
        k: dict(
            version=subprocess.check_output([exe, "-V"]).decode().strip(),
            sha256=sha(exe),
            bytes=exe.stat().st_size,
            profile_ms=[],
            assembly_ms=[],
        )
        for k, exe in versions
    }
    for i in range(11):
        for key, exe in versions[:: 1 if i % 2 == 0 else -1]:
            for m, cmd in [
                ("profile_ms", ["profile", "examples/filter.board"]),
                ("assembly_ms", ["assembly", "examples/assembly/check.json"]),
            ]:
                start = ms()
                subprocess.check_output([exe, *cmd])
                times[key][m].append(ms() - start)
    for tag, _ in versions:
        for k in ["profile_ms", "assembly_ms"]:
            times[tag][k] = stats(times[tag][k])
    return times


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        d = Path(tmp)
        a = paired(d)
        q = queries()
        streams = []
        for n in SPEC["performance"]["samples"]:
            for c in SPEC["performance"]["channels"]:
                item = bandwidth(n, c, d)
                streams.append(item)
                print(
                    n,
                    c,
                    item["summary"]["import_stats_ms"],
                    item["summary"]["max_summary_bytes"],
                    flush=True,
                )
        dump(
            OUT / "performance.json",
            dict(
                protocol=SEAL,
                cpu=platform.processor(),
                platform=platform.platform(),
                paired=a,
                queries=q,
                streams=streams,
            ),
        )


if __name__ == "__main__":
    main()
