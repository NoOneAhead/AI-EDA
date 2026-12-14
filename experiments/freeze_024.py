"""Seal all native code and development device inputs before choosing a new transistor."""

from common_024 import EXE, OUT, sha, read, save, Path
from legs_024 import DB
import sys


def freeze(mode):
    p = OUT / "freeze-before.json"
    if mode == "before":
        assert not p.exists(), "Do not rewrite the pre-selection seal"
        model_files = sorted(DB.glob("*.*"))
    else:
        model_files = [
            Path(k) for k in read(p)["files"] if k.startswith(DB.as_posix() + "/")
        ]
    files = (
        list(Path("src").rglob("*.rs"))
        + list(Path("tests").rglob("*.rs"))
        + list(Path("library/power/devices").glob("*.*"))
        + model_files
        + [
            Path(k)
            for k in (
                "Cargo.toml",
                "Cargo.lock",
                "experiments/legs_024.py",
                "experiments/common_024.py",
                "experiments/optimization_024.py",
                "library/materials/standard.json",
            )
        ]
    )
    doc = dict(
        files={f.as_posix(): sha(f) for f in sorted(files)},
        engine=sha(EXE),
        base="e45cf096ab6da6f6d9dde8147aeec3bf87738ed3",
    )
    if mode == "after":
        assert doc == read(p)
    save(OUT / ("freeze-" + mode + ".json"), doc)
    print(mode, len(files), sha(OUT / ("freeze-" + mode + ".json")))


if __name__ == "__main__":
    assert sys.argv[1] in ("before", "after")
    freeze(sys.argv[1])
