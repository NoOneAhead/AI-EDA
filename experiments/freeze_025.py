"""Seal source and development records before selecting the transfer cases."""

from common_024 import save, sha, read, Path
import sys
import os

OUT = Path(os.getenv("POWER25_OUT", "output/v0.25.0"))


def freeze(stage):
    before = OUT / "freeze-before.json"
    if stage == "before":
        assert not before.exists()
    db = Path("library/power/dynamic25")
    files = list(Path("src").rglob("*.rs")) + list(Path("tests").rglob("*.rs"))
    files += [
        Path("Cargo.toml"),
        Path("Cargo.lock"),
        Path("experiments/curves_025.py"),
        Path("examples/pulse25/calibration.json"),
        Path("examples/pulse25/B.json"),
        Path("examples/pulse25/F.json"),
        Path("examples/pulse25/optimization.json"),
        Path("library/materials/standard.json"),
    ]
    for name in read("examples/pulse25/calibration.json"):
        files.extend(sorted(db.glob(name + ".*")))
    seal = dict(
        base="cf236a2ded30926aa10ff4e756df9f621628f41f",
        files={x.as_posix(): sha(x) for x in sorted(files)},
    )
    if stage == "after":
        assert seal == read(before)
    dest = OUT / ("freeze-" + stage + ".json")
    save(dest, seal)
    print(stage, len(files), sha(dest))


if __name__ == "__main__":
    assert sys.argv[1] in ("before", "after")
    freeze(sys.argv[1])
