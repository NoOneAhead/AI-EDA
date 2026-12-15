"""Reduce an F072/ABM7 package and verify a variational copper bound."""

import sys
from pathlib import Path
from argparse import ArgumentParser
from math import dist, pi
import json
from collections import Counter
from shapely import Point, LineString, box

# Prefer the project's sibling readers. The second location permits running
# an isolated experiment from the repository root before integration.
_parent = Path(__file__).resolve().parent.parent
for _base in [_parent, Path.cwd() / "experiments"]:
    if (_base / "clock_feedback_053.py").is_file() and (_base / "cam_022.py").is_file():
        sys.path.insert(1, str(_base))
        break
from clock_copper_053 import artwork, inspect, trans  # noqa: E402
from clock_feedback_053 import one, packet, need, wire, catalogs, reconstruction  # noqa: E402


def core(m):
    _, (kind, a, b), p, q = m
    if kind == "C" and a == b:
        return (LineString([p, q]) if q else Point(p), a / 2)
    need(kind == "R" and not q, "unsupported top primitive")
    return box(p[0] - a / 2, p[1] - b / 2, p[0] + a / 2, p[1] + b / 2), 0.0


def distance(a, b):
    x, r = core(a)
    y, s = core(b)
    return x.distance(y) - r - s


def lines(d, name):
    parts = []
    copper = d["board"]
    path = one(q for q in d["routes"] if q["net"] == name)
    need(not path["vias"] and not path["probe"], "no barrel on crystal")
    for i, (p, q, level) in enumerate(path["lines"]):
        width = path.get("width_um", {}).get(
            str(i), copper["rules"]["width_um"].get(name, copper["line"])
        )
        need(level == 1, "top traces")
        parts.append((False, ("C", width, width), tuple(p), tuple(q)))
    for part in copper["parts"]:
        pkg = part["package"]
        for pin, _, _, local, g in pkg["sites"]:
            if part["bind"].get(pin) != name:
                continue
            need(
                not part["bottom"]
                and pkg["lands"][g]["rect"]
                and not pkg["lands"][g].get("pth_um"),
                "surface rectangle",
            )
            dims = pkg["lands"][g]["size"]
            if part["rot"] % 180:
                dims = dims[::-1]
            parts.append((False, ("R", *dims), trans(part, *local), None))
    return parts


def reduce(d, delivery, lib):
    reconstruction(d, catalogs(lib, None))
    top, inner = artwork(delivery)
    copper = inspect(d, top, inner)
    need(
        d["timing"]["contract"]["crystal"] == "ABM7-8.000MHZ-D2Y-T"
        and copper["load"]["rated_pf"] == 18,
        "unmodeled crystal",
    )
    nets = d["timing"]["copper"]["nets"]
    active = [lines(d, n) for n in nets]
    applied = Counter(x for row in active for x in row)
    need(not (applied - top), "missing Gerber marks")
    alien = list((top - applied).elements())
    need(all(m[1][0] == "C" and not m[3] for m in inner[1:]), "L2 openings")
    exposed = [m for m in inner[1:] if m[0]]
    rim, _ = core(inner[0])
    need(all(rim.contains(core(x)[0]) for row in active for x in row), "outside plane")
    between = min(distance(u, v) for u in active[0] for v in active[1])
    unit = []
    for row in active:
        other = min(distance(u, v) for u in row for v in alien)
        edge = min(rim.boundary.distance(core(x)[0]) - core(x)[1] for x in row)
        cut = min(distance(x, m) for x in row for m in exposed)
        need(min(other, between, edge) > 0 and cut >= 0, "projection")
        area = 0.0
        perimeter = 0.0
        for _, (kind, w, h), a, b in row:
            if kind == "C":
                length = dist(a, b)
                area += w * length + pi * (w / 2) ** 2
                perimeter += 2 * length + pi * w
            else:
                area += w * h
                perimeter += 2 * (w + h)
        unit.append(
            dict(
                count=len(row),
                sum_area_mm2=area / 1e6,
                sum_perimeter_mm=perimeter / 1e3,
                clearance_um=other,
                rim_um=edge,
                l2_void_clearance_um=cut,
            )
        )
    t = d["timing"]
    capacitance = one(c for c in t["trials"] if c["mpn"] == t["current"]["mpn"])
    return dict(
        schema="D-clock/1",
        features=unit,
        pair_gap_um=between,
        face_um=d["laminate"]["face_um"],
        face_er=d["laminate"]["face_er"],
        copper_um=d["board"]["copper"][0],
        t0_copper_ohm=sum(wire(d, n, 75) for n in nets),
        plate_delta_pf=copper["load"]["plate_change_per_side_pf"],
        cap_endpoints_pf=capacitance["cap_corners_pf"],
        anchor_pf=copper["load"]["assumed_anchor_pf"],
        frequency_hz=t["contract"]["limits"]["hse_hz"],
        rated_positive_ppm=t["contract"]["positive_ppm"],
        max_esr_ohm=t["drive"]["esr_max_ohm"],
        gm_ma_v=t["startup_at_rated_load"]["gm_min_ma_v"],
    )


def mutations(source, report, path):
    from copy import deepcopy
    if __package__:
        from .verify_d import examine
    else:
        from verify_d import examine

    controls = {
        "revision": lambda row: row.update(revision="bad"),
        "routes": lambda row: row.update(route_sha256="bad"),
        "identity": lambda row: row.update(input_sha256="bad"),
        "missing": lambda row: row["cases"].pop(),
        "energy": lambda row: row["cases"][0]["levels"][0].update(upper_pf=0.0),
        "claim": lambda row: row.update(guaranteed=True),
        "allocation": lambda row: row["negative_resistance_scan"].pop(),
    }
    rejected = {}
    for k, edit in controls.items():
        test = deepcopy(report)
        edit(test)
        try:
            examine(path, source, test)
        except ValueError as exc:
            rejected[k] = str(exc)
        else:
            raise AssertionError(k)
    return rejected


def save(path, value):
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def main():
    from verify_d import examine, digest
    import subprocess

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new results directory")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--levels", default="4,8,16")
    parser.add_argument("--mutate", action="store_true")
    a = parser.parse_args()
    need(not (a.prepare_only and a.mutate), "mutations require solver results")
    d, proof = packet(a.package)
    source = reduce(d, a.package, a.library)
    source["revision"] = proof["revision"]
    source["routes_sha256"] = proof["routes_sha256"]
    a.out.mkdir(parents=True, exist_ok=False)
    path = a.out / "input.json"
    save(path, source)
    print(source["revision"], digest(path), flush=True)
    if a.prepare_only:
        return
    solver = Path(__file__).with_name("d_clock.py")
    report_path = a.out / "result.json"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(solver),
            "--input",
            str(path),
            "--out",
            str(report_path),
            "--levels",
            a.levels,
            "--workers",
            str(a.workers),
        ],
        check=True,
    )
    report = json.loads(report_path.read_bytes())
    error = examine(path, source, report)
    save(
        a.out / "audit.json",
        dict(
            inputs=proof,
            input_sha256=digest(path),
            script_sha256=digest(solver),
            report_sha256=digest(report_path),
            max_decimal_error_pf=error,
            measured=False,
            guaranteed=False,
            rejected=mutations(source, report, path) if a.mutate else {},
            scope="File-chain and energy calculation check. No operating assurance.",
        ),
    )


if __name__ == "__main__":
    main()
