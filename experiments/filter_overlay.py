"""Copy reviewed RC candidates into a separate analog book. No board identity."""

from pathlib import Path
import json
from delivery_042 import digest, match, require, verified


def filter_overlay(library, destination, *, data=Path("examples/adc_data/filter.json")):
    """The trial extends the existing RC arrays with two signed library records."""
    data = Path(data)
    inputs = verified(data)
    match(set(inputs), {"version", "resistor", "capacitor"}, "OVERLAY", "fields")
    match(inputs["version"], 1, "OVERLAY", "unsupported version")
    resistor, capacitor = inputs["resistor"], inputs["capacitor"]
    source = Path(library).resolve()
    path = Path(destination).resolve() / "analog/parts.json"
    original = source / "analog/parts.json"
    require(not path.resolve().is_relative_to(source), "OVERLAY", "separate library")
    book = verified(original)
    match(book["schema"], "AnalogParts/1", "OVERLAY", "analog")
    if path.exists():
        match(verified(path), book, "OVERLAY", "expected clean copy")
    proof = dict(
        version=inputs["version"],
        data_sha256=digest(data),
        base_sha256=digest(original),
        records={},
    )
    for (name, mpn), group, unit, key in (
        (resistor, "resistors", "ohm", "r_ohm"),
        (capacitor, "capacitors", "farad", "c_f"),
    ):
        require(name.isascii() and name.replace("_", "").isalnum(), "OVERLAY", name)
        parent = source / name / "parts.json"
        data = verified(parent)
        part = data["parts"][mpn]
        params = part["parameters"]
        require(
            data["units"] == book["units"] == "um"
            and data["axes"] == book["axes"]
            and part["roles"] == ["passive"] * 2
            and part["pins"] == ["1", "2"]
            and mpn not in book["parts"]
            and params[key] > 0
            and (key != "c_f" or params["dielectric"] == "C0G"),
            "OVERLAY",
            mpn,
        )
        book["parts"][mpn] = part
        book["interfaces"]["filter"][group].append(
            {
                "mpn": mpn,
                unit: params[key],
                "tolerance_pct": params["tolerance_pct"],
                "tcr_ppm_per_k": params["tcr_ppm_per_k"],
            }
        )
        proof["records"][mpn] = dict(
            book=name,
            schema=data["schema"],
            review=data.get("review"),
            parts_sha256=digest(parent),
            source=part["source"],
            locator=part["locator"],
            source_sha256=part.get("source_sha256"),
            land_source=part["land_source"],
            land_sha256=part.get("land_sha256"),
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    for out in (path, path.with_suffix(".sha256")):
        require(
            not out.is_symlink() and (not out.exists() or out.stat().st_nlink == 1),
            "OVERLAY",
            "no links",
        )
    path.write_bytes((json.dumps(book, ensure_ascii=False, indent=2) + "\n").encode())
    proof["overlay_sha256"] = digest(path)
    path.with_suffix(".sha256").write_bytes((proof["overlay_sha256"] + "\n").encode())
    match(verified(path), book, "OVERLAY", "readback")
    return proof
