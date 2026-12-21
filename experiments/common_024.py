"""Commands use only declared source data. No cached routes are accepted."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from copy import deepcopy as deepcopy
from concurrent.futures import ThreadPoolExecutor as ThreadPoolExecutor

BASE = Path("output/v0.20.0/supplies/p06")
SRC = Path("examples/power24")
OUT = Path(os.getenv("POWER24_OUT", "output/v0.24.0"))
EXE = Path(os.getenv("AIEDA_EXE", "target/release/aieda.exe")).resolve()


def read(p):
    return json.loads(Path(p).read_bytes())


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def enc(x):
    return json.dumps(
        x, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def save(p, x):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(enc(x) + b"\n")


def run(q, path=None, strict=True, exe=EXE, *, wire=None, library=None):
    a = [exe, "hdi", "-"]
    if path:
        a += ["--out", str(path)]
    request = enc(q)
    env = dict(os.environ, AIEDA_LIBRARY=str(library)) if library is not None else None
    p = subprocess.run(a, input=request, capture_output=True, timeout=900, env=env)
    if wire is not None:
        wire.extend([request.decode("utf8"), p.stdout.decode("utf8")])
    try:
        v = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError((p.returncode, p.stdout[:200], p.stderr[:380]))
    if strict and (p.returncode or "error" in v):
        raise RuntimeError(str(v)[:350])
    return v


def power(s, **kw):
    return dict(op="power_board", text=s, plating_um=20, detail=True, **kw)


def base():
    v = read(BASE / "request.json")
    v.update(field=False, detail=True, deposits=False)
    return power((BASE / "source.board").read_text(), conditions=v)


def env(flows, **kw):
    v = dict(
        basis="Declared DC operating scenario, unqualified component and boundary assumptions.",
        ambient_c=30,
        h_w_m2k=10,
        plating_um=20,
        thermal_um=900,
        h_um=850,
        port_diameter_um=200,
        seed_um=700,
        flows=[{"from": a, "to": b, "amps": i} for a, b, i in flows],
    )
    v.update(kw)
    return v


if __name__ == "__main__":
    for tag, q in [
        ("A", base()),
        (
            "coupon",
            power(
                Path("examples/coupon6.board").read_text(),
                conditions=env([("G1.1", "G2.1", 1), ("G2.2", "G1.2", 1)]),
            ),
        ),
        (
            "D23",
            dict(
                op="power_board",
                detail=True,
                board=read("examples/route23/D.json")["board"],
            ),
        ),
    ]:
        v = run(q, strict=False)
        save(OUT / f"{tag}.json", v)
        print(
            tag,
            str(v.get("error", v.get("ok")))[:220],
            v.get("results", [{}])[0].get("metrics"),
            flush=True,
        )
