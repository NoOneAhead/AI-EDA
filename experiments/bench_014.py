"""Single-process CPU timings. Needs psutil and the prior portable ZIP in dist/ for paired 2D runs."""

import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import time
import zipfile
import psutil
from assembly_014 import EXE, OUT, api, save, sha, temp
from bench_040 import Probe


def metrics(items):
    rows = sorted(items)
    return dict(
        n=len(rows),
        p50=statistics.median(rows),
        p95=rows[math.ceil(0.95 * len(rows)) - 1],
        worst=rows[-1],
    )


def now():
    return time.perf_counter_ns() / 1e6


def scene(n):
    cols = math.ceil(math.sqrt(n))
    return dict(
        unit="um",
        clearance=90,
        models=dict(chip=dict(kind="box", size=[900, 900, 600])),
        objects={
            f"U{i}": dict(
                model="chip", tolerance=5, at=[i % cols * 1000, i // cols * 1000, 300]
            )
            for i in range(n)
        },
    )


def measure(folder, n, repeat):
    d = scene(n)
    file = folder / f"{n}.json"
    file.write_bytes(json.dumps(d, separators=(",", ":")).encode())
    src = dict(op="open", design=str(file))
    record = []
    for _ in range(3):
        begin = now()
        p = Probe(EXE)
        ready = now()
        r, _ = p.call("inspect", topic="assembly", query=src)
        end = now()
        p.close()
        assert r["status"] == "pass"
        record.append(dict(ready_ms=ready - begin, cold_open_ms=end - begin))
    p = Probe(EXE)

    def call(**fields):
        r, b = p.call("inspect", topic="assembly", query=fields)
        assert b["ok"], r
        return r, b

    changed = d["objects"]["U0"]
    changed["at"][2] = 400
    cold = api("check", design=d, view="full")
    trials = []
    for _ in range(repeat):
        r, b = call(**src)
        assert r["status"] == "pass" and r["shared_models"] == 1
        stats = r["stats"]
        q, h = call(op="near", id="U0", radius=180)
        assert q["total"] == 3
        u, a = call(
            op="update", revision=r["revision"], changes={"U0": dict(at=changed["at"])}
        )
        assert (
            u["revision"] == cold["revision"]
            and u["status"] == cold["status"] == "pass"
            and not u["counts"]["issues"]
        )
        assert u["stats"]["reused_nodes"] == n - 1
        assert call(op="summary")[0]["revision"] == r["revision"]
        trials.append(
            dict(
                build_ms=stats["build_us"] / 1000,
                index_ms=stats["index_us"] / 1000,
                global_ms=stats["pair_us"] / 1000,
                open_ms=b["ms"],
                near_ms=h["ms"],
                update_ms=a["ms"],
                local_pairs_ms=u["stats"]["pair_us"] / 1000,
                query_bytes=h["out_bytes"],
                open_bytes=b["out_bytes"],
                update_bytes=a["out_bytes"],
                full_pairs=stats["pairs"],
                local_pairs=u["stats"]["pairs"],
            )
        )
    peak = p.rss
    p.close()
    cli = []
    for _ in range(repeat):
        begin = now()
        r = api("near", design=str(file), id="U0", radius=180)
        cli.append(now() - begin)
        assert r["total"] == 3
    stats = {k: metrics([x[k] for x in trials]) for k in trials[0]}
    stats.update({k: metrics([x[k] for x in record]) for k in record[0]})
    stats["cli_near_ms"] = metrics(cli)
    return dict(
        n=n,
        shared_models=1,
        peak_bytes=peak,
        source_bytes=file.stat().st_size,
        summary=stats,
        cold=record,
        trials=trials,
        cli_near_ms=cli,
        full_check_match=True,
    )


def paired(folder, repeat):
    previous = Path(
        os.environ.get("AIEDA_PREVIOUS", "dist/AI-EDA-v0.13.0-windows-x64.zip")
    )
    if previous.suffix.lower() == ".zip":
        old = folder / "previous.exe"
        with zipfile.ZipFile(previous) as z:
            old.write_bytes(z.read("dist/aieda.exe"))
    else:
        old = previous
    assert subprocess.check_output([old, "-V"]).strip() == b"aieda 0.13.0"
    times = {"previous": [], "current": []}
    for i in range(repeat):
        pair = [("previous", old), ("current", EXE)]
        for name, exe in pair[:: 1 if i % 2 == 0 else -1]:
            start = now()
            subprocess.check_output([exe, "-V"])
            ready = now()
            r = json.loads(
                subprocess.check_output([exe, "profile", "examples/filter.board"])
            )
            done = now()
            times[name].append(
                dict(
                    cli_ms=ready - start,
                    profile_ms=done - ready,
                    solver_ms=r["metrics"]["total_ns"] / 1e6,
                )
            )
    return {
        k: dict(
            path_version=subprocess.check_output([exe, "-V"]).decode().strip(),
            sha256=sha(exe),
            bytes=exe.stat().st_size,
            summary={m: metrics([v[m] for v in times[k]]) for m in times[k][0]},
            rows=times[k],
        )
        for k, exe in [("previous", old), ("current", EXE)]
    }


def main():
    machine = dict(
        cpu=os.environ.get("PROCESSOR_IDENTIFIER"),
        logical=psutil.cpu_count(),
        physical=psutil.cpu_count(logical=False),
        os=platform.platform(),
        python=platform.python_version(),
        ram=psutil.virtual_memory().total,
        rust=subprocess.check_output(["rustc", "-V"]).decode().strip()
        if shutil.which("rustc")
        else None,
    )
    if os.name == "nt":
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as k:
            machine["cpu_name"] = winreg.QueryValueEx(k, "ProcessorNameString")[
                0
            ].strip()
    with temp() as t:
        result = dict(machine=machine, paired=paired(Path(t), 21), fixtures=[])
        for n in [100, 1000, 10000]:
            r = measure(Path(t), n, 11)
            result["fixtures"].append(r)
            print(
                n, {k: round(v["p50"], 5) for k, v in r["summary"].items()}, flush=True
            )
        save(OUT / "performance.json", result)


if __name__ == "__main__":
    main()
