"""Read-only verification of the published evidence and deterministic native replay."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import numpy as np
from common_024 import EXE, Path, read, run, sha

ROOT = Path("output/v0.25.0")


def replay(folder):
    q, expected = read(folder / "request.json"), read(folder / "result.json")
    actual = run(q, strict=False)
    if "error" in expected:
        assert "wave" not in actual and actual.get("error") == expected["error"], folder
        return "solver_error"
    for key in (
        "key",
        "ok",
        "outside_rating",
        "numeric",
        "metrics",
        "events",
        "columns",
    ):
        assert actual[key] == expected[key], (folder, key)
    with np.load(folder / "trace.npz", allow_pickle=False) as rows:
        assert np.array_equal(rows["si"], actual["wave"]), folder
    return "ok" if actual["ok"] else "flagged"


def main():
    if not __debug__:
        raise RuntimeError("requires assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="repeat every DPT request")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    args = parser.parse_args()
    evidence = read(ROOT / "inventory.json")
    assert sha(EXE) == evidence["engine"], "use the released executable"
    for name, digest in evidence["files"].items():
        path = (ROOT / name).resolve()
        assert path.is_relative_to(ROOT.resolve()) and sha(path) == digest, name
    for mpn, model in read(ROOT / "models.json").items():
        assert run(dict(op="dynamic_model", mpn=mpn))["sha"] == model["sha"], mpn
    folders = sorted(p.parent for p in ROOT.rglob("check.json"))
    if not args.all:
        folders = [
            ROOT / name
            for name in (
                "B/tol-1",
                "C/optimized",
                "D/leg0",
                "F/CSD18533Q5A-12",
                "F/CSD18534Q5A-24",
                "causal/driver/0",
            )
        ]
    with ThreadPoolExecutor(args.jobs) as pool:
        outcomes = list(pool.map(replay, folders))
    print(
        json.dumps(
            dict(
                identical=len(folders),
                verified_files=len(evidence["files"]),
                flagged=outcomes.count("flagged"),
                solver_errors=outcomes.count("solver_error"),
                qualified=False,
            )
        )
    )


if __name__ == "__main__":
    main()
