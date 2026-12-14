"""Shared, local-only v0.17 runner. Measurements include process launch."""

import hashlib
import json
import os
from pathlib import Path

import common_016 as old
from bench_040 import Probe as Probe

if not __debug__:
    raise RuntimeError("verification needs assertions")
EXE = old.EXE
ROOT = Path("examples/family")
OUT = Path(os.getenv("AIEDA_FAMILY_OUT", "output/v0.17.0"))
read = old.read
write = old.write


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def frozen():
    old.freeze()
    for entry in (ROOT / "freeze.sha256").read_text().splitlines():
        h, name = entry.split()
        assert digest(ROOT / name) == h, name
    return read(ROOT / "acceptance.json")


def example(k):
    return read(ROOT / f"{k}.json")


def definition(k, v="1.0.0"):
    return read(Path("library/modules") / k / f"{v}.json")


def go(q, cmd="family", timeout=240):
    return old.measured(
        [cmd, "-"],
        json.dumps(q, default=str, allow_nan=False).encode(),
        timeout=timeout,
    )


def result(q, cmd="family"):
    v, m = go(q, cmd)
    assert v is not None, (m, q.get("op"))
    return v


def family(probe, **q):
    return probe.call("inspect", topic="family", query=q)
