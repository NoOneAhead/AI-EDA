"""Solve, select, replay from the selected input and independently read final files."""

from pathlib import Path
from tempfile import TemporaryDirectory
from common_016 import EXE
from library_022 import write, database
from cam_022 import read, verify, sha as sha
from boards_022 import EX, stack
import subprocess
import sys
import json
import time
import shutil
import psutil

OUT22 = Path("output/v0.22.0")


def invoke(q, path=None, exe=EXE):
    data = json.dumps(q, separators=(",", ":")).encode()
    t = time.perf_counter()
    cmd = [exe, "hdi", "-"]
    if path:
        cmd += ["--out", path]
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as child:
        watch = psutil.Process(child.pid)
        peak = 0
        while True:
            try:
                mem = watch.memory_info()
                peak = max(peak, getattr(mem, "peak_wset", mem.rss))
            except psutil.Error:
                pass
            try:
                out, err = child.communicate(data, timeout=0.004)
                break
            except subprocess.TimeoutExpired:
                data = None
                if time.perf_counter() - t > 300:
                    child.kill()
                    child.communicate()
                    raise TimeoutError()
    if not out:
        raise RuntimeError(err[:240])
    return json.loads(out), dict(
        bytes=len(out),
        elapsed_ms=round((time.perf_counter() - t) * 1000, 3),
        peak_sampled=peak,
        exit=child.returncode,
    )


def compare(k):
    q = read(EX / (k + ".json"))
    d = q["board"]
    u = d["parts"][0]
    d["budget"] = 50000 if k in "AC" else 20000
    opts = [
        dict(strategy="peripheral"),
        dict(strategy="peripheral", place={"U1": [u["at"], 90]}),
        dict(strategy="channel", place={"U1": [u["at"], 180]}),
    ]
    if k == "A":
        opts.extend(
            [
                dict(strategy="peripheral", stack=stack(p, n, ["GND", "V33"]))
                for p, n in [("ML", 4), ("ML", 6), ("HDI1", 6)]
            ]
        )
    if k == "B":
        opts.append(dict(strategy="center", stack=stack("HDI1", 4, ["GND", "V33"])))
    if k == "C":
        opts.append(
            dict(
                strategy="peripheral",
                place={"U1": [u["at"], 90], "J2": [[28400, 4000], 0]},
            )
        )
    q.update(op="compare", detail=True, variants=opts)
    return q


def conditions(d, k):
    db = database()
    loads = []
    watts = {}
    for p in d["parts"]:
        if not p["id"].startswith("U"):
            continue
        names = db[p["mpn"]]["sites"]
        grounds = [p["id"] + "." + i for i, _, r, *_ in names if r == "ground"]
        for i, _, role, *_ in names:
            if role != "power":
                continue
            a = p["id"] + "." + i
            loads.append([a, grounds[len(loads) % len(grounds)], 0.005])
            watts[a] = 0.015
    return dict(
        pitch=160 if k == "A" else 200,
        ambient_c=25,
        h_w_m2k=10,
        watts=watts,
        loads=loads,
        basis="Sensitivity per declared supply pin: 5 mA and 15 mW independent perturbations. Not device operating limits.",
    )


def run(k):
    q = compare(k)
    r, t = invoke(q)
    if not r.get("ok"):
        raise RuntimeError(k, str(r)[:450])
    assert all(
        (r["nets"] == s["nets"] and s["balls"] == r["balls"]) for s in r["reports"]
    )
    d = r["board"]
    req = dict(op="solve", board=d, detail=True, conditions=conditions(d, k))
    folder = OUT22 / k
    with TemporaryDirectory() as td:
        p = Path(td) / "cam"
        a, perf = invoke(req, p)
        if not a.get("ok"):
            raise RuntimeError(k, str(a)[:400])
        assert a["routes"] == r["routes"] and a["key"] == r["key"]
        summary, short = invoke(dict(op="solve", board=d))
        assert short["bytes"] <= 2048 and summary["ok"]
        log = verify(p, d, a["routes"])
        dest = folder / "cam"
        if dest.exists():
            assert read(p / "manifest.json") == read(dest / "manifest.json")
        else:
            shutil.copytree(p, dest)
        write(folder / "verified.json", log)
        write(folder / "solve.json", req)
        write(folder / "result.json", a)
        write(
            folder / "comparison.json",
            dict(
                request=q,
                options=r["reports"],
                winner=r["selected"],
                elapsed=t,
                full=perf,
                summary=short,
            ),
        )
        print(
            k,
            r["selected"],
            summary["nets"],
            summary["balls"],
            summary["stack"],
            summary["via"],
            summary["laser"],
            summary["length_um"],
            log["islands"],
            flush=True,
        )


if __name__ == "__main__":
    for k in sys.argv[1:] or "BCEA":
        run(k)
