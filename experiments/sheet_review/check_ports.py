"""Re-evaluate an archived sheet pair without rerunning the area discretizer."""

from pathlib import Path
import argparse
from fractions import Fraction
import json
from hashlib import sha256

from sheet_review.intervals import sweep
from sheet_review.rational import Exact

if __package__:
    from .port_bound import assemble, need, rounded
else:
    from port_bound import assemble, need, rounded


def check(project, file, expected):
    data = (project / "cold/initial/package/source.json").read_bytes()
    mesh = file.read_bytes()
    need(sha256(mesh).hexdigest() == expected, "mesh digest differs")
    src = json.loads(data)
    row = json.loads(mesh)
    need(row["source"] == sha256(data).hexdigest(), "source differs")
    audit = {}
    model = assemble(src, row["planes"], 75, audit=audit)
    result = {}
    for structural in (False, True):
        values = sweep(src, model, structural=structural, kind=Exact)
        result["cuts" if structural else "free"] = dict(
            count=len(values),
            width_uv=max(
                rounded(Fraction(float(b)) - Fraction(float(a)), True)
                for a, _, b in values.values()
            ),
            vdda_uv=values["margin/vdda/domains"].tolist(),
        )
    return dict(
        source=row["source"],
        mesh=sha256(mesh).hexdigest(),
        n=row["n"],
        celsius=75,
        proof=audit,
        pressure=result,
        qualified=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("mesh", type=Path)
    parser.add_argument("--expect-sha256", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            check(args.project, args.mesh, args.expect_sha256), indent=2, allow_nan=False
        )
    )
