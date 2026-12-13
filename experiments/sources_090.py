"""Find local PDF originals by digest. No network or reliance on download names."""

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def collect(folder, dest):
    pending = {}
    for name in ("sources", "holdout"):
        manifest = json.loads((ROOT / "knowledge" / (name + ".json")).read_bytes())
        for key, row in manifest.items():
            if "snapshot" in row:
                raw = (
                    ROOT / "knowledge" / "facts" / Path(row["snapshot"]).name
                ).read_bytes()
                if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                    raise ValueError("local snapshot mismatch " + key)
                continue
            if Path(key).name != key or key in ("", ".", ".."):
                raise ValueError("source key")
            pending[row["sha256"]] = (key, row["url"], row["size"])
    dest.mkdir(parents=True, exist_ok=True)
    count = len(pending)
    sizes = {v[-1] for v in pending.values()}
    for file in folder.iterdir():
        if file.is_symlink() or not file.is_file() or file.stat().st_size not in sizes:
            continue
        data = file.read_bytes()
        if not data.startswith(b"%PDF-"):
            continue
        match = pending.pop(hashlib.sha256(data).hexdigest(), None)
        if match:
            target = dest / match[0]
            if target.exists() and target.read_bytes() == data:
                continue
            with target.open("xb") as f:
                f.write(data)
    return dict(found=count - len(pending), expected=count, missing=pending)


if __name__ == "__main__":
    report = collect(*map(Path, sys.argv[1:]))
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(int(bool(report["missing"])))
