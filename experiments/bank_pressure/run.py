"""One process at a time. Refuse pre-existing output paths and ambiguous stage names."""

from argparse import ArgumentParser
from pathlib import Path
import os
import sys
import subprocess

if __package__:
    from .bank import need
    from .extract import cases, read, sha, write
    from .compare import pair
    from .fanout import scan
else:
    from bank import need
    from extract import cases, read, sha, write
    from compare import pair
    from fanout import scan


def run(cmd):
    here = Path(__file__).resolve().parent
    subprocess.run(
        [sys.executable, "-B", str(here / cmd[0]), *map(str, cmd[1:])],
        check=True,
        env={
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        },
    )


def main(source, trials, lib, exe, out, stage, reuse):
    need(stage in ("initial", "repair"), "stage required")

    if not reuse:
        out.mkdir(parents=True, exist_ok=False)
    else:
        need(out.is_dir(), "no saved run")
    write(out / "fanout.json", scan(read(trials)))
    cases(source, trials, lib, stage)
    manifest = dict(
        fanout_sha256=sha(out / "fanout.json"),
        source=sha(source),
        trials=sha(trials),
        solver=sha(exe),
        stage=stage,
        summaries={},
    )
    for pitch in (500, 400):
        target = out / str(pitch)
        if not (target / "receipt.json").exists():
            run(["extract.py", source, trials, lib, exe, target, pitch, stage])
        receipt = read(target / "receipt.json")
        need(
            receipt["stage"] == stage
            and receipt["exe"] == sha(exe)
            and receipt["pitch_um"] == pitch
            and receipt["source"] == sha(source)
            and receipt["trials"] == sha(trials),
            "wrong cached geometry",
        )
        if not (target / "summary.json").exists():
            run(["evaluate.py", source, trials, lib, target])
        if not (target / "primal.json").exists():
            run(["proof.py", source, trials, lib, target])
        manifest["summaries"][pitch] = sha(target / "summary.json")
    result = out / "report.json"
    pair(source, trials, lib, out / "500", out / "400", result)
    manifest["report"] = sha(result)
    write(out / "evidence.json", manifest)


if __name__ == "__main__":
    parser = ArgumentParser()
    for arg in ["source", "trials", "library", "exe", "output"]:
        parser.add_argument(arg, type=Path)
    parser.add_argument("--stage", choices=["initial", "repair"], required=True)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse completed steps with matching hashes from the same run.",
    )
    args = parser.parse_args()
    main(
        args.source,
        args.trials,
        args.library,
        args.exe,
        args.output,
        args.stage,
        args.resume,
    )
