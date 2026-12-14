"""Repeat the complete frozen v0.19 engineering pipeline, isolated results per executable."""

import os
import subprocess
import sys
import time
from pathlib import Path

from common_020 import EXE, OLD, OUT, TMP, digest, read, save


def main():
    result = {}
    for k, exe in [
        ("current", EXE),
        ("prior", Path(os.getenv("AIEDA_POWER_BASE", TMP / "base.exe"))),
    ]:
        d = TMP / k / "full"
        env = dict(os.environ, AIEDA_EXE=str(exe.resolve()), AIEDA_EM_OUT=str(d))
        start = time.perf_counter()
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys;sys.path.insert(0,'experiments');from systems_019 import examine,Path;examine(Path('output/v0.19.0/cluster/A/system.board'),'A')",
            ],
            check=True,
            env=env,
        )
        wall = time.perf_counter() - start
        a = d / "cluster/A"
        r = read(a / "validation.json")
        pi = read(a / "pi.json")
        assert (
            r["board"] == digest(OLD / "cluster/A/system.board")
            and digest(exe) == r["engine"]
        )
        result[k] = dict(
            engine=digest(exe),
            seconds=wall,
            before_dc_s=r["seconds_before_dc"],
            pi=pi["metrics"],
            status=pi["status"],
            em=r["em"],
            manufacture=r["manufacture"]["status"],
            board=r["board"],
            cam=r["cam"],
            readback=r.get("external", {}).get("cam_verified"),
        )
        save(OUT / "replay.json", result)
        print(k, wall, flush=True)


if __name__ == "__main__":
    main()
