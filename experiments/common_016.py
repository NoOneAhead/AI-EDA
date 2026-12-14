"""Shared I/O for the frozen system experiments. No instrument adapters."""

from pathlib import Path
from hashlib import sha256
import json
import subprocess
import os
import time
import psutil

EXE = Path(os.getenv("AIEDA_EXE", "target/release/aieda.exe"))
OUT = Path(os.getenv("AIEDA_OUT", "output/v0.16.0"))
ROOT = Path("examples/system")
FILES = dict(A="controller", B="economy", C="expand", D="industrial", E="holdout")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def freeze():
    for entry in (ROOT / "freeze.sha256").read_text().splitlines():
        digest, name = entry.split()
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    return read(ROOT / "acceptance.json")


def product(name):
    return read(ROOT / (FILES[name] + ".json"))


def system(p, op="inspect", **kw):
    q = json.dumps(dict(product=p, op=op, **kw), default=str)
    proc = subprocess.run(
        [EXE, "system", "-"],
        input=q,
        text=True,
        capture_output=True,
        encoding="utf-8",
        timeout=240,
    )
    if proc.returncode:
        raise ValueError(proc.stderr + proc.stdout[:512])
    return json.loads(proc.stdout)


def measured(args, payload, timeout=120):
    start = time.perf_counter()
    with subprocess.Popen(
        [EXE, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        node = psutil.Process(proc.pid)
        peak = 0
        while True:
            try:
                mem = node.memory_info()
                peak = max(peak, getattr(mem, "peak_wset", mem.rss))
            except psutil.Error:
                pass
            try:
                out, err = proc.communicate(payload, timeout=0.025)
                break
            except subprocess.TimeoutExpired:
                payload = None
                if time.perf_counter() - start > timeout:
                    proc.kill()
                    proc.communicate()
                    return None, dict(timeout=timeout, peak_bytes=peak)
    info = dict(
        ms=(time.perf_counter() - start) * 1000,
        peak_bytes=peak,
        output_bytes=len(out),
        exit=proc.returncode,
    )
    if proc.returncode:
        info["error"] = (err + out).decode(errors="replace")[:520]
        return None, info
    return json.loads(out), info
