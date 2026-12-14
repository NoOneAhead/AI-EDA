"""Rebuild actual 3D frames. Keep missing dimensions as engineering review."""

from common_019 import OUT, call, read, save


def main():
    results = {}
    for key in "ABCDE":
        folder = OUT / "cluster" / key
        model = call(
            "assembly",
            "-",
            data=dict(
                op="check",
                design=dict(unit="um", board=(folder / "system.board").as_posix()),
            ),
            strict=False,
        )
        b = model["pcb"]
        assert (
            b["placed"] == 532
            and b["probe_targets"] == 96
            and b["size_um"]
            == [200000, 160000, read(folder / "validation.json")["stack"]["height"]]
        )
        assert model["counts"]["fail"] == 0
        results[key] = model
    save(OUT / "assembly.json", results)


if __name__ == "__main__":
    main()
