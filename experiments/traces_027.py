"""Preserve every generated waveform. Store intermediate trials in a separate deterministic ZIP."""

from pathlib import Path
import os
from zipfile import ZipFile, ZipInfo, ZIP_STORED
from common_024 import sha, save
from hashlib import sha256
from tempfile import NamedTemporaryFile
import shutil
from pack_021 import ROOT

O = ROOT / "output/v0.27.0"
W = ROOT / "build/s27/evidence"
pkg = ROOT / "dist/AI-EDA-traces-v0.27.0.zip"
keep = {
    "E/stress/thick/graph-24-1/60.4/2",
    "E/stress/refined/graph-24-1/60.4/2",
    "B/7/12",
    "B/27/12",
    "C/conditioned/0",
    "C/conditioned/7",
    "E/mid/56/2",
    "F/feedback/2",
}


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
    assert keep <= {Path(k).parent.as_posix() for k in manifests}
    with NamedTemporaryFile(dir=pkg.parent, suffix=".zip", delete=False) as temp:
        path = Path(temp.name)
    with ZipFile(path, "w") as z:
        for name in sorted(manifests):
            p = O / name if (O / name).exists() else W / name
            i = ZipInfo((O / name).relative_to(ROOT).as_posix())
            i.external_attr = 0x20
            i.create_system = 0
            z.writestr(i, p.read_bytes(), compress_type=ZIP_STORED)
    with ZipFile(path) as z:
        assert z.testzip() is None and len(z.namelist()) == len(manifests)
        for name, item in manifests.items():
            assert (
                sha256(z.read((O / name).relative_to(ROOT).as_posix())).hexdigest()
                == item["sha256"]
            )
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
    save(O / "traces.json", dict(asset=pkg.name, sha256=sha(pkg), files=manifests))
    print(pkg, len(manifests), pkg.stat().st_size, sha(pkg))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    separate()
