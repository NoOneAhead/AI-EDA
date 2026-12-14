"""Seal the product, general extraction and fitting algorithms before importing F."""

from robust_026 import *


def manifest():
    paths = [*Path("src").rglob("*.rs"), Path("Cargo.toml"), Path("Cargo.lock")]
    for k in [
        "field",
        "models",
        "joint",
        "robust",
        "mixed",
        "external",
        "freeze",
        "oracle",
        "touch",
        "cases",
    ]:
        paths.append(Path(f"experiments/{k}_026.py"))
    for k in ["dynamic25", "dynamic26", "package26", "models24"]:
        paths.extend(p for p in Path("library/power", k).iterdir() if p.is_file())
    paths.extend(f for f in P.glob("*.json") if not f.name.startswith("F"))
    return dict(
        engine=sha(EXE),
        parent=read(O / "baseline.json")["commit"],
        files={p.as_posix(): sha(p) for p in sorted(paths)},
    )


if __name__ == "__main__":
    target = O / "freeze-before.json"
    m = manifest()
    if sys.argv[1] == "before":
        assert not target.exists() and not list(P.glob("F*"))
        save(target, m)
    else:
        assert m == read(target)
        save(O / "freeze-after.json", m)
    print(len(m["files"]), sha(target))
