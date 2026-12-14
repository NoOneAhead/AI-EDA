"""Publish the component, array and power model libraries."""

import json
import tempfile
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile
from pack_021 import archive, sha, ROOT, BIN, DATA


def run():
    binary = Path(os.getenv("AIEDA_PACKAGE_EXE", BIN))
    lib = ROOT / "library"
    dest = ROOT / "dist/AI-EDA-components-v0.28.0.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    entries = {
        f.relative_to(ROOT).as_posix(): f.read_bytes()
        for f in [
            DATA / "index.sqlite",
            DATA / "index.sha256",
            DATA / "pack.json",
            lib / "supply/LICENSE.txt",
            lib / "hdi/index.json",
            lib / "hdi/index.sha256",
            lib / "hdi/parts23.json",
            lib / "hdi/parts23.sha256",
            *sorted((lib / "power").glob("*/*.json")),
            *sorted((lib / "power").glob("*/*.sha256")),
            *sorted((lib / "materials").glob("*.json")),
            *sorted((lib / "materials").glob("*.sha256")),
        ]
    }
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        td = Path(td)
        a = td / "a.zip"
        b = td / "b.zip"
        archive(a, entries)
        archive(b, entries)
        assert a.read_bytes() == b.read_bytes()
        with ZipFile(a) as z:
            assert z.testzip() is None and set(z.namelist()) == set(entries)
            z.extractall(td)

        def call(**q):
            return json.loads(
                subprocess.check_output(
                    [binary, "component", json.dumps(q)],
                    cwd=td,
                    env=dict(
                        os.environ,
                        AIEDA_LIBRARY=str(td / "library"),
                        AIEDA_COMPONENTS=str(td / "library/components/index.sqlite"),
                    ),
                )
            )

        assert call(op="audit")["sha256"] == sha(
            entries["library/components/index.sqlite"]
        )
        for name, count in [
            ("STM32F103VBH6", 100),
            ("TCA6416AZQSR", 24),
            ("TMP108AIYFFR", 6),
            ("TMP75AIDR", 8),
        ]:
            assert (
                sum(s[2] != "missing" for s in call(op="array", mpn=name)["sites"])
                == count
            )
        for f in (td / "library/power/models24").glob("*.json"):
            assert f.with_suffix(".sha256").read_text().strip() == sha(f.read_bytes())
            q = json.dumps(dict(op="power_model", mpn=f.stem)).encode()
            value = json.loads(
                subprocess.check_output(
                    [binary, "hdi", "-"],
                    input=q,
                    cwd=td,
                    env=dict(os.environ, AIEDA_LIBRARY=str(td / "library")),
                )
            )
            assert value == json.loads(f.read_bytes())
        seen = set()
        for f in (td / "library/power/dynamic25").glob("*.json"):
            assert f.with_suffix(".sha256").read_text().strip() == sha(f.read_bytes())
            query = json.dumps(
                dict(op="dynamic_model", mpn=f.stem, detail=True)
            ).encode()
            reply = json.loads(
                subprocess.check_output(
                    [binary, "hdi", "-"],
                    input=query,
                    cwd=td,
                    env=dict(os.environ, AIEDA_LIBRARY=str(td / "library")),
                )
            )
            assert reply["ok"] and reply["sha"] == sha(f.read_bytes())
            seen.add(f.stem)
        assert len(seen) >= 6
        for k, count in [
            ("dynamic26", 6),
            ("package26", 2),
            ("servo27", 3),
            ("repair28", 5),
        ]:
            paths = sorted((td / "library/power" / k).glob("*.json"))
            assert len(paths) >= count
            for f in paths:
                assert f.with_suffix(".sha256").read_text().strip() == sha(
                    f.read_bytes()
                )
                if k == "dynamic26":
                    for mode in ("graph", "charge"):
                        data = json.dumps(
                            dict(
                                op="model_audit", mpn=f.stem, compact=mode, detail=True
                            )
                        ).encode()
                        result = json.loads(
                            subprocess.check_output(
                                [binary, "hdi", "-"],
                                input=data,
                                cwd=td,
                                env=dict(os.environ, AIEDA_LIBRARY=str(td / "library")),
                            )
                        )
                        assert (
                            result["ok"]
                            and result["package"]["package"]
                            == json.loads(f.read_bytes())["package"]
                        )
        print(dest.name, sha(a.read_bytes()))
        a.replace(dest)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions enabled")
    run()
