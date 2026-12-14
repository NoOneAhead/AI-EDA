"""Check release files or rerun from source into a fresh evidence directory. No publication."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from common_020 import EXE, LIB, OLD, OUT, digest, read


def inventory():
    manifest = read(OUT / "inventory.json")
    assert (
        manifest["engine"]
        == digest(EXE if EXE.is_file() else Path("dist/aieda.exe"))
        == read(OUT / "verification.json")["engine"]
    )
    assert digest(LIB / "oracles.json") == read(OUT / "cases.json")["frozen"]
    paths = {p.relative_to(OUT).as_posix() for p in OUT.rglob("*") if p.is_file()}
    assert paths == set(manifest["files"]) | {"inventory.json"}
    for name, sha in manifest["files"].items():
        assert digest(OUT / name) == sha, name
    print(
        "Matched executable and", len(manifest["files"]), "evidence files", flush=True
    )


def rebuild(a):
    assert digest(a.v017) == read(OLD.parent / "v0.17.0/products.json")["engine"]
    assert digest(a.v019) == read(OLD / "bench.json")["engine"]
    Path("build").mkdir(exist_ok=True)
    work = (
        Path(tempfile.mkdtemp(prefix="power-", dir="build"))
        .resolve()
        .relative_to(Path.cwd())
    )
    print("Work directory", work, flush=True)
    history = work / "final"
    history.mkdir()
    env = dict(
        os.environ,
        AIEDA_EXE=str(Path("target/release/aieda.exe").resolve()),
        AIEDA_LIBRARY=str(Path("library").resolve()),
        AIEDA_PWR_OUT=str(work / "evidence"),
        AIEDA_PWR_WORK=str(work),
        AIEDA_PREVIOUS=str(a.v017.resolve()),
        AIEDA_POWER_BASE=str(a.v019.resolve()),
        AIEDA_OUT=str(history / "archive16"),
        AIEDA_FAMILY_OUT=str(history / "archive17"),
        AIEDA_PCB_WORK=str(history / "reg18"),
        AIEDA_PCB_OUT=str(history / "results18"),
        AIEDA_EM_OUT=str(work / "reg19"),
        PYTHONUTF8="1",
    )

    def run(k, args):
        print(k, flush=True)
        with (work / (k + ".log")).open("wb") as log:
            subprocess.run(
                args, env=env, check=True, stdout=log, stderr=subprocess.STDOUT
            )

    run("fmt", ["cargo", "fmt", "--check"])
    run(
        "clippy",
        ["cargo", "clippy", "--locked", "--all-targets", "--", "-D", "warnings"],
    )
    run("debug", ["cargo", "test", "--locked", "--all-targets"])
    run("release", ["cargo", "build", "--release", "--locked"])
    run("optimized", ["cargo", "test", "--release", "--locked", "--all-targets"])
    for suffix, steps in [
        ("016", "engineer verify regression"),
        ("017", "engineer verify cases increment eco propagate"),
        ("018", "hardware cases"),
        ("019", "cases reference coupons"),
        (
            "020",
            "freeze cases cluster mapping supply coupons levels corners distribution independent refine pads bench baseline report offline verify",
        ),
    ]:
        for step in steps.split():
            k = step + "_" + suffix
            run(k, [sys.executable, "-u", "experiments/" + k + ".py"])
    print("Fresh software report", work / "evidence/verification.json")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not disable verification assertions")
    p = argparse.ArgumentParser()
    p.add_argument("--v017", type=Path)
    p.add_argument("--v019", type=Path)
    a = p.parse_args()
    if a.v017 and a.v019:
        rebuild(a)
    elif not a.v017 and not a.v019:
        inventory()
    else:
        p.error("both archived binaries are required for historical replay")
