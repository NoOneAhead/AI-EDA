"""Offline-only v0.15 harness, no live adapters. Run from checkout or package root."""

from pathlib import Path
import json
import hashlib
import os
import subprocess
from assembly_014 import ROOT, EXE, read, save

if not __debug__:
    raise RuntimeError("assertions required")
EX = Path("examples/experiment")
OUT = Path(os.environ.get("AIEDA_OUT", "build/verify-015"))
P = EX / "protocol.json"
SEAL = "e9cb96cb4d135997a8faadb7fead955c1f694e283366d6faa1a8d24fa1ec5373"
assert hashlib.sha256(P.read_bytes()).hexdigest() == SEAL
SPEC = read(P)
DUT = (EX / "edge.json").as_posix()
CONDITIONS = dict(
    stimulus="frozen DC",
    bias_v=1.65,
    source_ohm=10,
    supply_v=5,
    load_ohm=100000,
    reference="GND",
    temp_c=25,
    probe_load="ideal",
    window_s=[0, 0.063],
    model_scope="nominal linear DC",
)


def run(q, fail=False, tool="experiment"):
    raw = json.dumps(q, ensure_ascii=False, default=str, allow_nan=False).encode()
    p = subprocess.run(
        [EXE, tool, "-"], input=raw, capture_output=True, cwd=ROOT, timeout=300
    )
    assert p.returncode == int(fail), (
        p.returncode,
        p.stdout[:900],
        p.stderr[:300],
        raw[:350],
    )
    return json.loads(p.stdout)


def lab(op, **kw):
    return run({"op": op, **kw})


def channel(net="OUT", **kw):
    return dict(
        dict(
            net=net, id=net, unit="V", sigma=0.001, low=-1, high=1, min_pulse_s=0.0002
        ),
        **kw,
    )


def capture(file, dst, **kw):
    return dict(
        dict(
            op="import",
            dut=DUT,
            format="f64le",
            implicit_time=True,
            file=str(file),
            out=str(dst),
            channels=[channel()],
            rate_hz=8192,
            bandwidth_hz=2000,
            trigger="free",
            conditions=CONDITIONS,
            instrument={"id": "virtual", "calibration": "none"},
            acquired_at="synthetic-t0",
            evidence_source="synthetic",
        ),
        **kw,
    )


def dump(path, value):
    save(path, json.loads(json.dumps(value, default=str, allow_nan=False)))
    return value
