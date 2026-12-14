"""Offline physical-design runner. Original inputs and node limits are immutable."""

import json
import os
import platform
import sys
from pathlib import Path

import common_016 as runner
from common_017 import Probe as Probe
from common_017 import digest as digest
from common_017 import read as read
from common_017 import write as write

ARCH = Path("output/v0.17.0")
DATA = Path("examples/pcb18")
TMP = Path(os.getenv("AIEDA_PCB_WORK", "build/pcb18"))
OUT = Path(os.getenv("AIEDA_PCB_OUT", "output/v0.18.0"))
EXE = runner.EXE
BASE = Path(os.getenv("AIEDA_PREVIOUS", "build/pcb18/base.exe"))
BOARDS = {k: ARCH / k / "system.board" for k in ["4ch", "8ch", "cluster"]} | {
    "f405": Path("examples/f405.board"),
    "tiny": Path("examples/analog.board"),
}
MOVES = [
    ("R5", [85000, 61000, 0]),
    ("R5", [84750, 60750, 0]),
    ("J1", [75750, 13750, 90]),
    ("D2", [88125, 61250, 90]),
]


def run(exe, args, data=None, timeout=360):
    runner.EXE = exe
    return runner.measured(
        list(map(str, args)), data.encode() if isinstance(data, str) else data, timeout
    )


def cli(exe, cmd, *args):
    r, cost = run(
        exe,
        [
            cmd,
            *[
                json.dumps(a, default=str) if isinstance(a, (dict, list)) else a
                for a in args
            ],
        ],
    )
    return dict(result=r, cost=cost)


def hardware():
    return dict(
        os=platform.platform(), cpu=platform.processor(), threads=os.cpu_count()
    )


def bench(exe, target):
    assert exe.is_file()
    if exe == BASE:
        assert digest(exe) == read(ARCH / "products.json")["engine"]
    data = dict(
        machine=hardware(),
        engine=digest(exe),
        size=exe.stat().st_size,
        profiles={},
        local=[],
        power=[],
    )
    for key, path in BOARDS.items():
        rows = []
        for i in range(3):
            trial = cli(exe, "profile", path)
            print(
                key,
                round(trial["cost"]["ms"]),
                trial["cost"].get("error", "")[:140],
                flush=True,
            )
            rows.append(trial)
        data["profiles"][key] = rows
        write(target, data)
    spec = read("examples/system/controller.json")
    design = dict(product=spec, probe_um=400, case_um=11000)
    p = Probe(exe)
    try:

        def query(**q):
            return p.call("inspect", topic="family", query=dict(op="build", **q))

        a, c = query(design=design)
        assert c["ok"], a
        data["base"] = dict(report=a, cost=c)
        for name, pose in MOVES:
            patch = dict(design, moves={name: pose})
            warm = []
            full = []
            for _ in range(3):
                fast, w = query(
                    design=patch,
                    base=a["rev"],
                    preview=True,
                    local=True,
                    **({} if exe == BASE else {"equivalence": "legal"}),
                )
                cold, c = run(
                    exe, ["family", "-"], json.dumps(dict(op="build", design=patch))
                )
                assert (
                    w["ok"]
                    and cold
                    and (not warm or fast["geometry"] == warm[-1]["geometry"])
                )
                warm.append(dict(w, geometry=fast["geometry"]))
                full.append(c)
            w = sorted(warm, key=lambda x: x["ms"])[1]
            c = sorted(full, key=lambda x: x["ms"])[1]
            data["local"].append(
                dict(
                    part=name,
                    pose=pose,
                    fast=fast,
                    warm=w,
                    cold=cold,
                    full=c,
                    warm_samples=warm,
                    full_samples=full,
                )
            )
            print(name, round(w["ms"]), round(c["ms"]), fast.get("reused"), flush=True)
        data["peak_bytes"] = p.rss
    finally:
        p.close()
    write(target, data)
    conditions = read(ARCH / "cluster/system.json")["pi"]["conditions"]
    for pitch in [350, 250, 200]:
        result = cli(
            exe,
            "physics",
            BOARDS["cluster"],
            dict(
                conditions,
                pitch_um=pitch,
                **({} if exe == BASE else {"adaptive": True, "detail": True}),
            ),
        )
        data["power"].append(result)
        print(pitch, str(result["result"])[:130], flush=True)
        write(target, data)


if __name__ == "__main__":
    exe = BASE if "base" in sys.argv else EXE
    bench(exe, TMP / ("previous.json" if exe == BASE else "current.json"))
