"""Verified Windows runtime with the model libraries, current examples and no archived trials."""

from pack_021 import ROOT, archive, sha
from package_windows import BIN, VERSION
from pathlib import Path
import subprocess, tempfile, os, json
from zipfile import ZipFile


def slim():
    assert VERSION == "0.28.0"
    dest = ROOT / "dist" / f"AI-EDA-slim-v{VERSION}-windows-x64.zip"
    dest.parent.mkdir(exist_ok=True)
    binary = Path(
        os.environ.get("AIEDA_PACKAGE_EXE", ROOT / "target/release/aieda.exe")
    )
    data = {BIN.as_posix(): binary.read_bytes()}
    tracked = set(
        subprocess.check_output(["git", "ls-files", "-z", "library"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    for pattern in [
        "library/**/*",
        "docs/*-027.md",
        "docs/*-028.md",
        "examples/repair28/*.json",
        "examples/system27/*.json",
        "README.md",
        "CHANGELOG.md",
    ]:
        for p in ROOT.glob(pattern):
            if not p.is_file():
                continue
            assert not p.is_symlink() and p.resolve().is_relative_to(ROOT)
            assert p.suffix in (
                ".txt",
                ".json",
                ".circuit",
                ".sqlite",
                ".svg",
                ".a3lib",
                ".sha256",
                ".md",
            ) and not p.name.startswith(".")
            if pattern.startswith("library"):
                assert p.relative_to(ROOT).as_posix() in tracked, p
            data[p.relative_to(ROOT).as_posix()] = (
                p.read_bytes()
                if p.suffix != ".md"
                else p.read_bytes().replace(b"\r\n", b"\n")
            )
    with (
        tempfile.TemporaryDirectory(dir=dest.parent) as td,
        tempfile.TemporaryDirectory() as clean,
    ):
        path = Path(td) / dest.name
        archive(path, data)
        other = Path(td) / "next.zip"
        archive(other, data)
        assert other.read_bytes() == path.read_bytes()
        with ZipFile(path) as z:
            assert z.testzip() is None and all(
                z.read(n) == data[n] for n in z.namelist()
            )
            z.extractall(clean)
        cwd = Path(clean)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("AIEDA", "CARGO", "PYTHON"))
        }
        env["PATH"] = str(Path(env["SYSTEMROOT"]) / "System32")

        def run(*args):
            return subprocess.check_output(
                [cwd / BIN, *args], cwd=cwd, env=env, timeout=150
            )

        assert run("-V").decode().strip() == "aieda " + VERSION
        for key in ["A-RC", "field-stage", "assembly", "budget", "faults"]:
            v = json.loads(run("hdi", f"examples/system27/{key}.json"))
            if key == "faults":
                assert v["pass"] < v["total"] and not v["qualified"]
            else:
                assert v["ok"]
        for k in ["tree", "qualify", "faults", "regen", "assembly", "repair", "record"]:
            z = json.loads(run("hdi", f"examples/repair28/{k}.json"))
            assert z["ok"]
            if k == "qualify":
                assert z["summary"]["status"] != "PASS"
        assert json.loads(run("component", '{"op":"audit"}'))["sha256"] == sha(
            data["library/components/index.sqlite"]
        )
        print(dest.name, len(data), sha(path.read_bytes()), path.stat().st_size)
        path.replace(dest)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    slim()
