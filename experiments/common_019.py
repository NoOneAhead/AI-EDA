"""Versioned EM evidence. Preserve nonzero exit and numerical results."""

import json
import os
import subprocess
from pathlib import Path

from common_018 import BOARDS, EXE, digest, read

OUT = Path(os.getenv("AIEDA_EM_OUT", "output/v0.19.0"))
TMP = Path(os.getenv("AIEDA_EM_WORK", "build/em19"))
DATA = Path("examples/em19")
FROZEN = read(DATA / "oracles.json")
assert (
    digest(DATA / "oracles.json").lower()
    == "92465227630e0275fd55bf65bdeb27e9d02126b16f2fec03ade30ed5bca4d538"
)
CFG = FROZEN["engineering"]
F = BOARDS["f405"]
A = BOARDS["cluster"]
BASE = TMP / "base.exe"
COND = read(A.with_suffix(".json"))["pi"]["conditions"]
DC = {k: v for k, v in COND.items() if k not in ["op", "pitch_um"]}
DC.update(port_diameter_um=CFG["port_diameter_um"])


def encode(x):
    return json.dumps(
        x, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode(data) + b"\n")


def call(cmd, *args, data=None, exe=EXE, strict=True, timeout=600):
    args = [
        str(x) if not isinstance(x, (dict, list)) else encode(x).decode() for x in args
    ]
    p = subprocess.run(
        [exe, cmd, *args],
        input=None if data is None else encode(data),
        capture_output=True,
        timeout=timeout,
    )
    try:
        r = json.loads(p.stdout)
    except Exception:
        raise RuntimeError(cmd, p.returncode, p.stderr[-600:], p.stdout[:300])
    if strict and (p.returncode or r.get("error")):
        raise RuntimeError(cmd, args[:1], str(r)[:640])
    return r


def physics(board, q, strict=True):
    return (
        call("physics", board, "-", data=q, strict=strict)
        if board
        else call("field", "-", data=q, strict=strict)
    )


def refine(file, **kw):
    return physics(
        file,
        dict(
            DC,
            op="converge",
            detail=True,
            pitches_um=CFG["fem_um"],
            all=True,
            target=CFG["max_step"],
            **kw,
        ),
        False,
    )
