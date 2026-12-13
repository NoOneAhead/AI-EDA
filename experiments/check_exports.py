"""Optional second-parser smoke test for the three example CAM bundles."""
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
    assert set(films) == {
        "F_Cu", "B_Cu", "F_Paste", "F_Mask", "B_Mask", "Edge_Cuts"
    }, base
    assert counts["PTH"] == holes and counts["F_Paste"] == paste, counts
    outline = films["Edge_Cuts"].objects
    corners = {(0, 0), (w, 0), (w, h), (0, h)}
    assert len(outline) == 4
    assert {(o.x1, o.y1) for o in outline} == corners
    assert {(o.x2, o.y2) for o in outline} == corners
    for side in ("F_Cu", "B_Cu"):
        centers = {(p.x, p.y) for p in films[side].objects if hasattr(p, "x")}
        assert all((o.x, o.y) in centers for o in drill.objects), (base, side)
    return counts


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("This check needs assertions. Run without -O.")
    root = Path(__file__).resolve().parents[1]
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "output/v0.1.0"
    cases = {
        "filter": (40, 26, 12, 8),
        "filter4": (40, 26, 12, 16),
        "crossing": (20, 20, 2, 0),
    }
    counts = {name: check_example(source / name, *spec) for name, spec in cases.items()}
    print(json.dumps(dict(parser="Gerbonara " + version("gerbonara"), counts=counts), indent=2))
