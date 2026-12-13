"""Optional second-parser smoke test for the example CAM bundles."""
from collections import Counter
import csv
from importlib.metadata import version
import json
from pathlib import Path
import sys

from gerbonara import ExcellonFile, GerberFile


def check_example(base, w, h, holes, paste):
    films = {f.stem: GerberFile.open(f) for f in sorted(base.glob("*.gbr"))}
    drill = ExcellonFile.open(base / "PTH.drl")
    counts = {n: len(g.objects) for n, g in films.items()}
    counts["PTH"] = len(drill.objects)
    required = {"F_Cu", "B_Cu", "F_Paste", "F_Mask", "B_Mask", "Edge_Cuts"}
    if json.loads((base / "manifest.json").read_bytes())["format"] == 2:
        required.add("F_Silk")
        assert all(o.polarity_dark and hasattr(o, "x1") for o in films["F_Silk"].objects)
    assert set(films) == required, base
    assert counts["PTH"] == holes and counts["F_Paste"] == paste, counts
    outline = films["Edge_Cuts"].objects
    corners = {(0, 0), (w, 0), (w, h), (0, h)}
    assert len(outline) == 4
    assert {(o.x1, o.y1) for o in outline} == corners
    assert {(o.x2, o.y2) for o in outline} == corners
    for side in ("F_Cu", "B_Cu"):
        centers = {(p.x, p.y) for p in films[side].objects if hasattr(p, "x")}
        assert all((o.x, o.y) in centers for o in drill.objects), (base, side)
    # Check physical plotter strokes with a separate parser, including
    # diagonal tracks and fill. These five fixtures have 0.2 mm trace width.
    geom = json.loads((base / "routes.json").read_text(encoding="utf-8"))
    expected = Counter(tuple(seg) for route in geom["routes"].values() for seg in route["segments"])
    if "pour" in geom:
        area = geom["pour"]
        assert area["width_um"] == 200
        expected.update((*s, area["layer"]) for s in area["strokes"])
    actual = Counter()
    for layer, name in enumerate(("F_Cu", "B_Cu"), start=1):
        for line in films[name].objects:
            if not hasattr(line, "x1"):
                continue
            assert line.polarity_dark and abs(line.aperture.diameter - 0.2) < 1e-9
            coords = [round(x * 1000) for x in (line.x1, line.y1, line.x2, line.y2)]
            dx, dy = abs(coords[0] - coords[2]), abs(coords[1] - coords[3])
            assert dx == 0 or dy == 0 or dx == dy
            actual[(*coords, layer)] += 1
    assert actual == expected, (base, len(actual), len(expected))
    counts["checked_strokes"] = sum(actual.values())
    if base.name == "mcu":
        check_microcontroller(base, films)
        counts["verified_mcu_pads"] = 8
    return counts


def check_microcontroller(base, films):
    # Independent fixture expectations, in micrometres. DS40002287A §5 and
    # Microchip C04-2057-SN. No use of the Rust part model or footprint code.
    with (base / "placement.csv").open(newline="", encoding="utf-8") as fh:
        ic = next(r for r in csv.DictReader(fh) if r["Ref"] == "M_U")
    assert ic["Side"] == "Top" and ic["Angle_ccw"] == "0"
    x, y = [round(float(ic[col]) * 1000) for col in ("X_mm", "Y_mm")]
    expected = [(x - 2700, y + 1905 - i * 1270) for i in range(4)]
    expected += [(x + 2700, y - 1905 + i * 1270) for i in range(4)]
    for key, add in (("F_Cu", 0), ("F_Paste", 0), ("F_Mask", 100)):
        pads = [(round(o.x * 1000), round(o.y * 1000)) for o in films[key].objects
                if hasattr(o, "x") and hasattr(o.aperture, "w")
                and round(o.aperture.w * 1000) == 1550 + add
                and round(o.aperture.h * 1000) == 600 + add]
        assert pads == expected, (key, pads, expected)
    report = json.loads((base / "erc.json").read_text(encoding="utf-8"))
    terminals = [(p["name"], p["net"]) for p in report["pins"] if p["pin"].startswith("M_U.")]
    assert terminals == [("VDD", "VCC"), ("PA6", "TXD"), ("PA7", "RXD"),
                         ("PA1", "SDA"), ("PA2", "SCL"), ("PA0", "UPDI"),
                         ("PA3", None), ("GND", "GND")], terminals


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("This check needs assertions. Run without -O.")
    root = Path(__file__).resolve().parents[1]
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "output/v0.3.0"
    cases = {
        "filter": (40, 26, 12, 8),
        "filter4": (40, 26, 12, 16),
        "crossing": (20, 20, 2, 0),
    }
    if source.name != "v0.1.0":
        cases.update(analog=(30, 20, 9, 14), quad=(32, 32, 46, 40))
    if source.name not in ("v0.1.0", "v0.2.0"):
        cases.update(mcu=(30, 22, 14, 14))
    counts = {name: check_example(source / name, *spec) for name, spec in cases.items()}
    print(json.dumps(dict(parser="Gerbonara " + version("gerbonara"), counts=counts), indent=2))
