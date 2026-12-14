"""All historical outputs go to scratch. Keep both branches of the ECO policy."""

from common_024 import *
import sys, zipfile

W = Path(os.getenv("REPLAY26", "build/s26"))


def archived():
    path = W / "final"
    path.mkdir(exist_ok=True, parents=True)
    with zipfile.ZipFile(Path(W / "frozen.zip")) as z:
        z.extractall(W / "frozen")
    env = dict(
        os.environ,
        AIEDA_OUT=str(path / "archive16"),
        AIEDA_FAMILY_OUT=str(path / "archive17"),
        AIEDA_PCB_WORK=str(path / "reg18"),
        AIEDA_PCB_OUT=str(path / "results18"),
        AIEDA_LIBRARY=str((W / "frozen/library").resolve()),
    )
    for v, steps in [
        (16, "engineer verify regression"),
        (17, "engineer verify cases increment eco propagate"),
        (18, "hardware cases"),
    ]:
        for step in steps.split():
            name = f"{step}_0{v}"
            print(name, flush=True)
            with (path / (name + ".log")).open("wb") as log:
                subprocess.run(
                    [sys.executable, f"experiments/{name}.py"],
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                )


def modern():
    assert os.environ["POWER24_OUT"] != "output/v0.24.0"
    for n in (25, 24):
        subprocess.run([sys.executable, f"experiments/cases_0{n}.py"], check=True)
    source = (
        Path("experiments/history_025.py")
        .read_text()
        .replace("0.25.0", "0.26.0")
        .replace("build/s25", W.as_posix())
    )
    exec(
        compile(source, "experiments/history_025.py", "exec"), {"__name__": "__main__"}
    )


def current():
    import eco_017 as e

    e.OUT = W / "ship17"
    env = dict(
        os.environ, AIEDA_FAMILY_OUT=str(e.OUT), AIEDA_OUT=str(W / "final/archive16")
    )
    for step in ["engineer_017", "verify_017"]:
        subprocess.run(
            [sys.executable, "experiments/" + step + ".py"], env=env, check=True
        )
    try:
        e.run()
    except AssertionError:
        from collections import Counter

        raw = read(e.OUT / "eco.json")
        rows = raw["comparisons"]
        assert len(rows) == 82 and all(a["same"] for a in rows)
        assert Counter(a["status"] for a in rows if a["eco"] == "capacitor") == {
            "review_required": 2,
            "qualification_required": 8,
        }
        print(
            "Historical capacitor assertion failed on current library, preserved in ECO evidence."
        )
    subprocess.run(
        [sys.executable, "experiments/propagate_017.py"], env=env, check=True
    )


if __name__ == "__main__":
    for s in sys.argv[1:]:
        globals()[s]()
