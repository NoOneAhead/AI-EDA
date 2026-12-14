"""Preserve every generated waveform. Store intermediate trials in a separate deterministic ZIP."""

from pathlib import Path
import os
from zipfile import ZipFile, ZipInfo, ZIP_STORED
from common_024 import sha, save, read
from hashlib import sha256
from tempfile import NamedTemporaryFile
import shutil
from pack_021 import ROOT

O = ROOT / "output/v0.28.0"
W = ROOT / "build/s28/evidence"
pkg = ROOT / "dist/AI-EDA-traces-v0.28.0.zip"
keep = {"C/ideal/1050/2", "F/voltage/71.5", "F/cases/charge-25.2-1.47/2", "B/fast"}
for folder in [
    O / "F/follow/cases/charge-25.2-1.47",
    O / "F/revised/cases/graph-24-1",
    O / "F/revised/cases/charge-25.2-1.47",
    *list((O / "G/cases").glob("*")),
]:
    if (folder / "history.json").exists():
        keep.add(
            folder.relative_to(O).as_posix()
            + "/"
            + str(len(read(folder / "history.json")) - 1)
        )


def separate():
    assert __debug__ and O.resolve() == O and W.resolve() == W
    pkg.parent.mkdir(exist_ok=True)
    manifests = {}
    for base in (W, O):
        for p in sorted(base.rglob("trace.npz")):
            rel = p.relative_to(base)
            assert p.is_file() and p.resolve() == p and p.is_relative_to(base)
            name = rel.as_posix()
            whether = rel.parent.as_posix() in keep
            item = dict(bytes=p.stat().st_size, sha256=sha(p), included_in_full=whether)
            if name in manifests:
                assert item == manifests[name]
            manifests[name] = item
    # After staging, members come from two roots. Only canonical relative
    # paths may define their order in manifests and compressed companion JSON.
    manifests = dict(sorted(manifests.items()))
    previous = O / "traces.json"
    if previous.exists():
        assert set(read(previous)["files"]) <= set(manifests), (
            "Missing archived captures"
        )
    assert keep <= {Path(k).parent.as_posix() for k in manifests}
    with NamedTemporaryFile(dir=pkg.parent, suffix=".zip", delete=False) as temp:
        path = Path(temp.name)
    index = {}
    for name in manifests:
        folder = O / Path(name).parent
        v = read(folder / "result.json")
        index[name] = dict(
            columns=v["columns"],
            sensor=v.get("sampling", {}).get("columns"),
            request=sha(folder / "request.json"),
            result=sha(folder / "result.json"),
            revision=v["revision"],
            sha256=manifests[name]["sha256"],
        )
    save(
        O / "wave-index.json",
        dict(
            format="npz. power uses columns. fN_pM uses sensor for filter N phase M. Time in s.",
            rows=index,
        ),
    )
    companion = {}
    for rel in (
        "A/audit.json",
        "A/accuracy.json",
        "C/ideal/1050/history.json",
        "D/fmea.json",
        "D/summary.json",
        "E/long.json",
        "F/report.json",
        "F/revised/report.json",
        "F/revised/faults.json",
        "F/revised/points.json",
        "F/follow/report.json",
        "F/follow/faults.json",
        "F/follow/points.json",
        "F/revised/hotspot/report.json",
        "wave-index.json",
        "G/choice.json",
        "G/samples.json",
    ):
        companion[rel] = sha(O / rel)
    with ZipFile(path, "w") as z:
        for rel in sorted(companion):
            i = ZipInfo((O / rel).relative_to(ROOT).as_posix())
            i.create_system = 0
            i.external_attr = 0x20
            z.writestr(i, (O / rel).read_bytes(), compress_type=8)
        for name in sorted(manifests):
            p = O / name if (O / name).exists() else W / name
            i = ZipInfo((O / name).relative_to(ROOT).as_posix())
            i.external_attr = 0x20
            i.create_system = 0
            z.writestr(i, p.read_bytes(), compress_type=ZIP_STORED)
    with ZipFile(path) as z:
        assert z.testzip() is None and len(z.namelist()) == len(manifests) + len(
            companion
        )
        assert all(
            sha256(z.read((O / k).relative_to(ROOT).as_posix())).hexdigest() == v
            for k, v in companion.items()
        )
        for name, item in manifests.items():
            assert (
                sha256(z.read((O / name).relative_to(ROOT).as_posix())).hexdigest()
                == item["sha256"]
            )
    assert path.stat().st_size < 2**31
    os.replace(path, pkg)
    for name, item in manifests.items():
        p = O / name
        d = W / name
        if not item["included_in_full"] and p.is_file():
            assert (
                p.resolve() == p
                and d.resolve() == d
                and p.is_relative_to(O)
                and d.is_relative_to(W)
            )
            d.parent.mkdir(parents=True, exist_ok=True)
            if not d.exists():
                shutil.move(p, d)
            elif sha(d) != item["sha256"]:
                raise ValueError("scratch file differs, preserved both")
            else:
                raise FileExistsError(
                    "Duplicate in working tree: move to clean scratch first"
                )
    save(
        O / "traces.json",
        dict(asset=pkg.name, sha256=sha(pkg), files=manifests, companion=companion),
    )
    print(pkg, len(manifests), pkg.stat().st_size, sha(pkg))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    separate()
