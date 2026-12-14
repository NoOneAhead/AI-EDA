"""Use immutable inputs. Every generated historical output is redirected to scratch."""

from baseline_028 import *
import subprocess, shutil
from common_024 import EXE

W = Path(os.getenv("WORK28", str(W)))
W.mkdir(parents=True, exist_ok=True)


def call(script, *args, **env):
    print(script, args, flush=True)
    subprocess.run(
        [sys.executable, f"experiments/{script}.py", *args],
        env=dict(os.environ, **{k: str(v) for k, v in env.items()}),
        check=True,
    )


def older():
    subprocess.run(
        ["git", "archive", "-o", str(W / "frozen.zip"), "v0.17.0", "library"],
        check=True,
    )
    call("history_027", "archived", "current", REPLAY27=W)


def modern():
    for i in [25, 24]:
        call(f"cases_0{i}", POWER24_OUT=W / "reg24", POWER25_OUT=W / "reg25")
    work = W / "reg24"
    os.environ["POWER24_OUT"] = str(work)
    import history_025 as h

    h.OUT = work
    # Only the version assertion and scratch path change. All expected counts remain frozen.
    src = (
        Path("experiments/history_025.py")
        .read_text()
        .replace("0.25.0", "0.28.0")
        .replace("build/s25", W.as_posix())
    )
    import common_024

    common_024.OUT = work
    exec(compile(src, "history_025.py", "exec"), {"__name__": "__main__"})


def recent():
    for n in (26, 27):
        to = W / f"reg{n}"
        files = ["A", "B", "C/screen.json", "D"] if n == 26 else ["A"]
        for f in files:
            origin = Path(f"output/v0.{n}.0") / f
            if origin.is_dir():
                shutil.copytree(
                    origin,
                    to / f,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.npz", "*.svg", "*.html"),
                )
            else:
                (to / f).parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(origin, to / f)
        call(f"cases_0{n}", **{f"POWER{n}_OUT": to})


def routing():
    call("route_024", "paired", "stress", POWER24_OUT=O / "routing")


def heat():
    for contact, k in [
        ("90", ["cross", "independent", "fixed"]),
        ("100", ["boundary"]),
    ]:
        call("thermal_024", *k, POWER24_OUT=O / "history32", CONTACT24=contact)
    call("engineering_025", "thermal", POWER25_OUT=O)


def legacy():
    import validate_027 as v

    v.O = O
    v.legacy()
    v.screen()


if __name__ == "__main__":
    for i in sys.argv[1:]:
        globals()[i]()
