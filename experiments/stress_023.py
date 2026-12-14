"""Immutable v022 input generator, launch for paired bench, no writes to historical evidence."""

from pathlib import Path
import hashlib
import json
import os
import sys
import subprocess
import time
import psutil
from concurrent.futures import ThreadPoolExecutor
import stress_022 as historic
from run_022 import read, sha, EXE

ROOT = Path("output/v0.23.0")
WORK = Path("build/s23")
OLD = Path("output/v0.22.0/stress.json")


def save(path, v):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(
        json.dumps(
            v,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def encode(v):
    return json.dumps(v, separators=(",", ":")).encode()


def requests():
    class Capture(Exception):
        pass

    def capture(q):
        raise Capture(q)

    original = historic.invoke
    try:
        historic.invoke = capture
        for s in read(OLD):
            key = (s["type"], s["layers"], s["search_budget"])
            try:
                historic.stress(key)
            except Capture as exc:
                yield key, exc.args[0], s
    finally:
        historic.invoke = original


def call(q, exe=EXE, path=None):
    payload = encode(q)
    start = time.perf_counter()
    with subprocess.Popen(
        [exe, "hdi", "-"] + (["--out", path] if path else []),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as p:
        proc = psutil.Process(p.pid)
        peak = 0
        cpu = 0.0
        while True:
            try:
                mem = proc.memory_info()
                peak = max(peak, getattr(mem, "peak_wset", mem.rss))
                z = proc.cpu_times()
                cpu = max(cpu, z.user + z.system)
            except psutil.Error:
                pass
            try:
                out, err = p.communicate(payload, timeout=0.008)
                break
            except subprocess.TimeoutExpired:
                payload = None
                if time.perf_counter() - start > (
                    1500 if q.get("op") == "optimize" else 300
                ):
                    p.kill()
                    p.communicate()
                    raise TimeoutError()
    elapsed = time.perf_counter() - start
    if not out:
        raise RuntimeError(p.returncode, err[:400])
    return json.loads(out), dict(
        ms=round(elapsed * 1e3, 3),
        peak_bytes=peak,
        cpu_sample_s=cpu,
        core_percent=round(100 * cpu / elapsed, 1),
        bytes=len(out),
        exit=p.returncode,
    )


def run(mode):
    old = mode == "base"
    exe = Path(os.environ["AIEDA_022"] if old else EXE)
    if old:
        assert sha(exe) == read(OLD.parent / "inventory.json")["engine"]
    items = list(requests())
    assert len(items) == 70

    def one(row):
        (name, n, budget), q, s = row
        digest = hashlib.sha256(encode(q)).hexdigest()
        if not old:
            assert frozen[name, n, budget] == digest
        # Only instrumentation and the algorithm mode change. The deck stays byte-identical.
        args = {} if old else dict(solver=mode)
        if mode == "matched":
            args["board_limit"] = s["summary"]["expanded"]
        r, t = call(dict(q, detail=True, **args), exe)
        if mode == "matched":
            assert r["expanded"] <= args["board_limit"]
        if "nets" not in r:
            raise RuntimeError(name, n, budget, str(r)[:250])
        if old:
            for k in [
                "key",
                "connected",
                "nets",
                "length_um",
                "layer_um",
                "expanded",
                "via",
                "rip_wins",
            ]:
                assert r[k] == s["summary"][k], (name, n, k)
        per = {k: dict(reason=v) for k, v in r["errors"].items()}
        for a in r["routes"]:
            per.setdefault(a["net"], {}).update(
                layers=sorted({layer[2] for layer in a["lines"]}), vias=len(a["vias"])
            )
        summary = {
            k: v
            for k, v in r.items()
            if k
            not in [
                "reports",
                "pins",
                "routes",
                "board",
                "physics",
                "errors",
                "diagnostic",
            ]
        }
        record = dict(
            type=name, layers=n, budget=budget, digest=digest, perf=t, summary=summary
        )
        path = ROOT / "A" / mode / f"{name}-{n}-{budget}.json"
        save(
            path,
            dict(
                per_net=per,
                diagnostic=r.get("diagnostic"),
                routes=r["routes"],
                **record,
            ),
        )
        print(name, n, budget, r["connected"], r["nets"], t["ms"], flush=True)
        return record

    if not old:
        frozen = {
            (r["type"], r["layers"], r["budget"]): r["digest"]
            for r in read(ROOT / "A/base.json")["cases"]
        }
    stamp = time.perf_counter()
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(one, items))
    seconds = time.perf_counter() - stamp
    summary = {}
    for g in (1200, 20000):
        a = [z["summary"] for z in rows if z["budget"] == g]
        summary[g] = dict(
            total=sum(x["nets"] for x in a),
            connected=sum(x["connected"] for x in a),
            solved=sum(x["ok"] for x in a),
            expanded=sum(x["expanded"] for x in a),
        )
    save(
        ROOT / "A" / (mode + ".json"),
        dict(
            workers=3,
            wall_s=seconds,
            engine=sha(exe),
            history_sha256=sha(OLD),
            summary=summary,
            cases=rows,
        ),
    )
    print(summary)


if __name__ == "__main__":
    run(sys.argv[1])
