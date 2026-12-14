"""Power engineering evidence. Nothing here connects to equipment."""

import json
import os
import subprocess
import time
from pathlib import Path

from common_016 import EXE
from common_017 import digest as digest
from common_017 import read as read

OUT = Path(os.getenv("AIEDA_PWR_OUT", "output/v0.20.0"))
TMP = Path(os.getenv("AIEDA_PWR_WORK", "build/p20"))
LIB = Path("examples/power20")
OLD = Path("output/v0.19.0")


def save(p, v):
    p = Path(p)
    p.parent.mkdir(exist_ok=True, parents=True)
    p.write_bytes(
        json.dumps(
            v, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
        + b"\n"
    )


def call(*args, data=None, strict=True, exe=EXE):
    args = [
        json.dumps(a, separators=(",", ":")) if isinstance(a, dict) else str(a)
        for a in args
    ]
    x = subprocess.run(
        [exe, *args],
        input=None if data is None else json.dumps(data).encode(),
        capture_output=True,
        timeout=1600,
    )
    try:
        r = json.loads(x.stdout)
    except ValueError:
        raise RuntimeError(args[:2], x.returncode, x.stderr[-420:], x.stdout[:240])
    if strict and (x.returncode or r.get("error")):
        raise RuntimeError(args[:2], str(r)[:510])
    return r


def solve(q, board=None, strict=True, exe=EXE):
    return call(
        *(("physics", board, "-") if board else ("field", "-")),
        data=q,
        strict=strict,
        exe=exe,
    )


def timed(q, board=None):
    t = time.perf_counter()
    r = solve(q, board)
    print(
        q["op"],
        r.get("status"),
        r.get("metrics"),
        round(time.perf_counter() - t, 3),
        flush=True,
    )
    return r
