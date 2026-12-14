"""Hash the complete Rust source, dependency manifest and lock before independent intake."""

import sys
from datetime import datetime, timezone

from component21 import Path, digest, dump, read, require, save, sha

BASE = Path("output/v0.21.0/freeze")


def core():
    files = sorted(
        [
            *Path("src").rglob("*.rs"),
            *Path("tests").rglob("*.rs"),
            Path("Cargo.toml"),
            Path("Cargo.lock"),
        ]
    )
    items = {f.as_posix(): digest(f) for f in files}
    return dict(files=items, sha256=sha(dump(items)))


def stamp(stage):
    rec = core()
    path = BASE / (stage + ".json")
    if stage == "before":
        require(not path.exists(), "preserve original freeze")
    else:
        require(
            rec["files"] == read(BASE / "before.json")["files"],
            "core modified, holdout invalidated",
        )
    rec.update(stage=stage, utc=datetime.now(timezone.utc).isoformat())
    save(path, rec)
    print(stage, len(rec["files"]), rec["sha256"])


if __name__ == "__main__":
    stamp(sys.argv[1])
