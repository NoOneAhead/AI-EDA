"""Run the unchanged 468 cases with the current binary and historical freeze inputs."""

import os
import subprocess
import shutil
import sys
import tempfile
from pathlib import Path
from common_016 import EXE
from library_022 import write
import json
import zipfile


def run():
    root = Path.cwd()
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        archive = folder / "baseline.zip"
        subprocess.run(
            [
                "git",
                "archive",
                "-o",
                archive,
                "v0.21.0",
                "src",
                "tests",
                "Cargo.lock",
                "Cargo.toml",
            ],
            check=True,
        )
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)
        for p in ["examples/component21", "output/v0.21.0"]:
            shutil.copytree(p, folder / p)
        env = dict(
            os.environ,
            AIEDA_EXE=str(Path(EXE).resolve()),
            AIEDA_LIBRARY=str(root / "library"),
            PYTHONPATH=os.pathsep.join(
                [
                    str(root / "experiments"),
                    str(root / "knowledge"),
                    os.getenv("PYTHONPATH", ""),
                ]
            ),
        )
        subprocess.run(
            [sys.executable, root / "experiments/cases_021.py"],
            check=True,
            cwd=folder,
            env=env,
        )
        v = json.loads((folder / "output/v0.21.0/cases.json").read_bytes())
        assert v["passed"] == v["total"] == 468
        write(Path("output/v0.22.0/regression21.json"), v)


if __name__ == "__main__":
    run()
