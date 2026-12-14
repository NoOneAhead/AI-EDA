"""Assemble a separately updatable, deterministic library artifact. Standard library only."""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "library/components"
BIN = ROOT / "target/release/aieda.exe"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(dest, entries):
    with ZipFile(dest, "w") as z:
        for name, content in sorted(entries.items()):
            member = ZipInfo(name)
            member.create_system = 0
            member.external_attr = 0x20
            z.writestr(member, content, compress_type=ZIP_DEFLATED, compresslevel=9)


def run():
    info = json.loads((DATA / "pack.json").read_bytes())
    destination = (
        ROOT / "dist" / ("AI-EDA-components-v" + info["data_version"] + ".zip")
    )
    destination.parent.mkdir(exist_ok=True)
    entries = {
        f.relative_to(ROOT).as_posix(): f.read_bytes()
        for f in [
            DATA / "index.sqlite",
            DATA / "index.sha256",
            DATA / "pack.json",
            ROOT / "library/supply/LICENSE.txt",
        ]
    }
    assert info["sha256"] == sha(entries["library/components/index.sqlite"])
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        p = Path(tmp)
        a = p / "a.zip"
        b = p / "b.zip"
        archive(a, entries)
        archive(b, entries)
        assert a.read_bytes() == b.read_bytes()
        with ZipFile(a) as z:
            assert z.testzip() is None and set(z.namelist()) == set(entries)
            z.extractall(p)
        env = dict(
            os.environ,
            AIEDA_COMPONENTS=str(p / "library/components/index.sqlite"),
            AIEDA_LIBRARY=str(p / "library"),
        )

        def call(**q):
            return json.loads(
                subprocess.check_output(
                    [BIN, "component", "-"],
                    input=json.dumps(q).encode(),
                    cwd=p,
                    env=env,
                    timeout=60,
                )
            )

        audit = call(op="audit")
        assert audit["sha256"] == info["sha256"] and audit["parts"] == info["parts"]
        assert call(op="inspect", mpn="LMR54410DBVR")["category"] == "sync"
        assert (
            call(op="curve", mpn="TLV75533PDBVR", id="TLV755P-5-13-3", x="250 mA")[
                "guaranteed"
            ]
            is False
        )
        assert call(op="verify", mpn="IHLP2525CZER100M01")["digests"]["devices"]
        print(destination.name, a.stat().st_size, sha(a.read_bytes()))
        a.replace(destination)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions enabled")
    run()
