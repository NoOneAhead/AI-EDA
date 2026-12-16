"""Offline, clamped to the supplied public BGA directory. No CLI or native executable."""
import json
from pathlib import Path
import shutil
import tempfile

import bga_origin as bg
from common_024 import save, sha
from usb_parts_032 import rejects, require


def check(folder, revised):
    folder, revised = Path(folder), Path(revised)
    result = bg.audit(folder)
    review = bg.delivery.read(folder / "review.json")
    original, other = review["design"], bg.delivery.read(revised)
    require(original["schematic"] == other["schematic"]
            and original["solution"]["routes"] == other["solution"]["routes"]
            and original["key"] != other["key"], "expected the same-netlist historical control")
    # Never use a different board's power or projection as evidence.
    reason = rejects(lambda: bg.inspect(other, review["review"], review["spec"], mutate=False))
    require(reason == "unbound candidate or incomplete routing", "did not reach revision check")
    result["controls"]["same_routes_other_revision"] = reason
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "public"
        base.mkdir()
        for name in ("record.json", "compile.json", "summary.json", "review.json"):
            shutil.copyfile(folder / name, base / name)
        shutil.copytree(folder / "review", base / "review")
        # Rebind all outer hashes so a substitution must be caught by the actual BOM audit.
        cam = base / "review"
        bom = cam / "BOM.csv"
        missing = bg.pins.LDO.encode()
        require(bom.read_bytes().count(missing) == 1, "LDO count")
        bom.write_bytes(bom.read_bytes().replace(missing, b"SUBSTITUTED"))
        manifest = cam / "manifest.json"
        save(manifest, bg.delivery.read(manifest) | {"BOM.csv":sha(bom)})
        record = bg.delivery.read(base / "record.json")
        for name, field in (("review.json","result"), ("summary.json","brief")):
            p = base / name
            doc = bg.delivery.read(p)
            doc["artifact"]["manifest_sha256"] = sha(manifest)
            if "review" in doc:
                doc["review"]["artifact"]["manifest_sha256"] = sha(manifest)
            save(p, doc)
            record[field] = sha(p)
        save(base / "record.json", record)
        proof = bg.delivery.audit(base / "review.json", cam, Path("examples/acceptance/public.json"))
        require(proof["issues"][0]["code"] == "BOM_PART", "wrong rejection stage")
        result["controls"]["rehashed_bom_substitution"] = rejects(lambda: bg.audit(base, mutate=False))
    json.dumps(result, allow_nan=False)
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_folder", type=Path)
    parser.add_argument("other_revision", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.review_folder, args.other_revision), allow_nan=False))
