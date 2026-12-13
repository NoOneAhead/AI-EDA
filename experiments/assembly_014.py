"""Common v0.14 harness. Run from the repository / extracted package root."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

if not __debug__:
    raise RuntimeError("Run without -O")

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(
    os.environ.get(
        "AIEDA_EXE",
        ROOT
        / (
            "target/release/aieda.exe"
            if (ROOT / "target/release/aieda.exe").exists()
            else "dist/aieda.exe"
        ),
    )
).resolve()
OUT = Path(os.environ.get("AIEDA_OUT", "build/verify-014"))
EXAMPLES = Path("examples/assembly")


def temp():
    OUT.mkdir(exist_ok=True, parents=True)
    return tempfile.TemporaryDirectory(dir=OUT)


def read(path):
    return json.loads(Path(path).read_bytes())


def save(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def design(name):
    return read(EXAMPLES / (name + ".json"))


def api(op, cmd="assembly", error=None, **fields):
    p = subprocess.run(
        [EXE, cmd, "-"],
        input=json.dumps(dict(op=op, **fields)).encode(),
        capture_output=True,
    )
    r = json.loads(p.stdout)
    if error is not None:
        assert p.returncode == 1 and error in str(r), (op, error, r)
    else:
        assert p.returncode == int(r.get("status") == "fail") and "error" not in r, (
            op,
            p.returncode,
            str(r)[:800],
        )
    return r


def box(dim=(2, 2, 2), at=(0, 0, 0), **kw):
    return dict(shape=dict(kind="box", size=dim), at=at, **kw)


def base(d):
    return dict(base=d, revision=api("summary", design=d)["revision"])


def check(d):
    return api("check", design=d, view="full")
