"""Summarize the preserved v0.16 regression run with the current engine."""

import common_016
from common_017 import EXE, OUT, digest, example, read, write


def main():
    engine = digest(EXE)
    old = common_016.OUT
    assert old.resolve() != type(OUT)("output/v0.16.0").resolve(), (
        "Use a fresh AIEDA_OUT directory"
    )
    previous = read(old / "validation.json")
    more = read(old / "regression.json")
    assert (
        more["engine"] == engine
        and previous["counts"]["passed"] == previous["counts"]["cases"] == 154
    )
    for name in ["cases", "performance", "eco", "incremental", "products"]:
        r = read(OUT / (name + ".json"))
        assert r.get("engine", r.get("exe", r.get("sha256"))) == engine
    write(
        OUT / "development.json",
        dict(
            engine=engine,
            early=example("observations"),
            historical=previous,
            regressions=more,
            faults=read(old / "faults.json"),
        ),
    )


if __name__ == "__main__":
    main()
