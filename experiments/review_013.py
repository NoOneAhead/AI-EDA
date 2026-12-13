"""Engine requests, independent readers and durable records for 0.13. Run from the repo root."""

import hashlib
import json
import os
import subprocess
import tempfile as tempfile
import time as time
from pathlib import Path

if not __debug__:
    raise RuntimeError("Assertions required")
ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("AIEDA_EXE", ROOT / "target/release/aieda.exe"))
if not EXE.exists():
    EXE = ROOT / "dist/aieda.exe"
OUT = Path("output/v0.13.0")
V12 = Path("output/v0.12.0")


def load(path):
    return json.loads(Path(path).read_bytes())


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf8",
        newline="\n",
    )


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def review(fail=False, **q):
    p = subprocess.run(
        [EXE, "review", "-"],
        input=json.dumps(q).encode(),
        capture_output=True,
        cwd=ROOT,
    )
    if not p.stdout or bool(p.returncode) != fail:
        raise RuntimeError((p.returncode, p.stdout[:480], p.stderr[:480], str(q)[:220]))
    return json.loads(p.stdout)


def cam(name):
    return (V12 / "cam" / name).as_posix()


def job(name):
    return (V12 / "jobs" / name).as_posix()


def revision(base):
    return review(op="snapshot", base=base)["revision"]


def side(name):
    return dict(job=job(name), cam=cam(name))


def edit(path, value=None):
    return dict(
        path=path, **(dict(set=value) if value is not None else dict(remove=True))
    )


def branch(*edits):
    return dict(patch=list(edits))


def decision(out):
    path = Path(out) / "decision.json"
    assert sha(path) == (path.parent / "review.sha256").read_text()
    return load(path)
