"""Optional second decoder, using Gerbonara on actual emitted files."""

from pathlib import Path
import sys
import warnings
import json
from importlib.metadata import version
from gerbonara import GerberFile, ExcellonFile
from verify_011 import gerber, nc, mm, verify
from boards_011 import save


def external(file):
    parse = ExcellonFile if file.suffix == ".drl" else GerberFile
    decoded = parse.open(file)
    out = []
    for obj in decoded.objects:
        a = obj.aperture
        if hasattr(obj, "x1"):
            xy = (obj.x1, obj.y1, obj.x2, obj.y2)
            k = "L"
        else:
            xy = (obj.x, obj.y, obj.x, obj.y)
            k = "R" if hasattr(a, "w") or hasattr(a, "width") else "C"
        if k == "R":
            w, h = (a.w, a.h) if hasattr(a, "w") else (a.width, a.height)
        else:
            w = h = a.diameter
        out.append((k, *[mm(str(x)) for x in (*xy, w, h)]))
    return out


def compare(folder):
    functions = json.loads((folder / "job.gbrjob").read_bytes())
    expected = {x["Path"]: x["FileFunction"] for x in functions["FilesAttributes"]}
    counts = {}
    with warnings.catch_warnings(record=True) as events:
        warnings.simplefilter("always")
        for path in sorted(folder.iterdir()):
            if path.suffix not in (".drl", ".gbr"):
                continue
            own = (
                nc(path) if path.suffix == ".drl" else gerber(path, expected[path.name])
            )
            decoded = external(path)
            assert own == decoded, (path, len(own), len(decoded))
            counts[path.name] = len(own)
    return dict(
        objects=counts, warnings=[str(x.message).split('": ')[-1] for x in events]
    )


if __name__ == "__main__":
    root = Path(sys.argv[1])
    report = {
        "gerbonara": version("gerbonara"),
        "shapely": version("shapely"),
        "cases": {},
    }
    for board in sorted(root.glob("*/manifest.json")):
        folder = board.parent
        data = compare(folder)
        data["independent"] = verify(folder)
        report["cases"][folder.name] = data
        print(
            folder.name,
            sum(data["objects"].values()),
            len(data["warnings"]),
            flush=True,
        )
    assert len(report["cases"]) >= 13
    save(root / "cross.json", report)
