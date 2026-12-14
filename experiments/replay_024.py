"""Verify the frozen examples without modifying their inputs or evidence."""

from tempfile import TemporaryDirectory
from common_024 import EXE, SRC, Path, sha, read, run
from cam_024 import audit


def main():
    original = Path("output/v0.24.0")
    manifest = read(original / "inventory.json")
    for name, digest in manifest["files"].items():
        assert sha(original / name) == digest, name
    print("identical release binary", sha(EXE) == manifest["engine"], flush=True)
    for k in "ABCDEF":
        with TemporaryDirectory() as t:
            expected = original / k
            d = Path(t) / "review"
            value = run(read(SRC / (k + ".json")), d)
            ref = read(expected / "report.json")
            assert (
                value["ok"]
                and not value["qualified"]
                and value["revision"] == ref["revision"]
            )
            assert read(d / "manifest.json") == read(expected / "cam/manifest.json")
            assert audit(d) == read(expected / "verified.json")
            values = (
                read(expected / "envelope.json")["rows"]
                if k == "A"
                else [ref["summary"]]
            )
            assert len(values) == len(value["results"])
            for a, b in zip(values, value["results"]):
                assert a["metrics"] == b["metrics"] and b["numeric"]["converged"]
            print(k, len(values), "point(s) and independent CAM verified", flush=True)
    for k in "BC":
        v = run(read(SRC / (k + "-search.json")))
        assert (
            v["ok"]
            and v["trials"][v["selected"]]["revision"]
            == read(original / k / "report.json")["revision"]
        )
    print("both optimizations reproduced")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    main()
