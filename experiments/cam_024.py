"""Independent RS-274X region parser, Excellon parser, net reconstruction and geometry audit."""

from common_024 import read, sha
from shapely.geometry import Point, Polygon, box
from shapely import STRtree, union_all
from collections import Counter, defaultdict
import re
import sys


def regions(path):
    raw = path.read_text()
    if not raw.startswith("%FSLAX46Y46*%\n%MOMM*%") or not raw.endswith("M02*\n"):
        raise ValueError("header or EOF")
    polarity = True
    pieces = []
    poly = None
    for line in raw.splitlines():
        if line in (
            "%FSLAX46Y46*%",
            "%MOMM*%",
            "%ADD10C,0.010*%",
            "G01*",
            "D10*",
            "M02*",
        ):
            continue
        if line in ("%LPD*%", "%LPC*%"):
            polarity = "LPD" in line
            continue
        if line == "G36*":
            assert poly is None
            poly = []
            continue
        if line == "G37*":
            assert len(poly) >= 4 and poly[0] == poly[-1]
            face = Polygon(poly)
            assert face.is_valid and face.area > 0
            pieces.append((polarity, face))
            poly = None
            continue
        x, y, d = re.fullmatch(r"X(-?\d+)Y(-?\d+)D0([12])\*", line).groups()
        assert d == ("2" if not poly else "1")
        poly.append((int(x) / 1000, int(y) / 1000))
    assert poly is None
    # Regions are nested by area, apply clear polarity to every previously dark island.
    from itertools import groupby

    board = Polygon()
    for is_dark, part in groupby(pieces, key=lambda v: v[0]):
        blob = union_all([f for _, f in part])
        board = board.union(blob) if is_dark else board.difference(blob)
    return board


def read_drills(path):
    holes = []
    for p in path.glob("*.drl"):
        kind, lo, hi = re.fullmatch(r"(\w+)_L(\d+)-L(\d+).drl", p.name).groups()
        rows = p.read_text().splitlines()
        assert (
            rows[:2] == ["M48", "METRIC"]
            and rows[-1] == "M30"
            and rows.index("G90") < rows.index("%")
        )
        tools = {}
        for row in rows[2:-1]:
            if row in ("G90", "%", "M71"):
                continue
            if row.startswith("T"):
                tool = row.split("C")[0]
                if "C" in row:
                    tools[tool] = round(1000 * float(row.split("C")[1]))
                continue
            x, y = re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", row).groups()
            holes.append(
                (
                    kind,
                    int(lo),
                    int(hi),
                    round(float(x) * 1000),
                    round(float(y) * 1000),
                    tools[tool],
                )
            )
    return holes


def audit(path):
    g = read(path / "physical.json")
    layers = g["layers"]
    for f, h in read(path / "manifest.json")["sha256"].items():
        assert sha(path / f) == h, f
    expected = [
        (d["kind"], d["first"], d["last"], *d["at"], d["tool"])
        for values in g["drills"].values()
        for d in values
    ]
    expected.extend(("NPTH", 1, layers, *p, d) for p, d in g["mechanical"])
    holes = read_drills(path)
    assert Counter(holes) == Counter(expected)
    copper = {}
    index = {}
    ds = {}
    areas = []

    def root(a):
        while ds[a] != a:
            ds[a] = ds[ds[a]]
            a = ds[a]
        return a

    def touch(l, p):
        matches = index[l].query(p, predicate="intersects")
        assert len(matches) == 1, (l, p, len(matches))
        return root((l, int(matches[0])))

    def join(a, b):
        ds[root(a)] = root(b)

    for l in range(1, layers + 1):
        cu = regions(path / f"L{l}.gbr")
        areas.append(cu.area * 1e-6)
        ref = 0
        for k, n, rings in g["films_10nm"]:
            if l == k:
                ref += (
                    abs(
                        sum(
                            sum(
                                x * v - y * u
                                for (x, y), (u, v) in zip(p, p[1:] + p[:1])
                            )
                            for p in rings
                        )
                    )
                    / 20000
                )
        assert abs(ref - cu.area) < 1e-4 + 1e-10 * ref, (l, ref, cu.area)
        bores = [
            Point(*v["at"]).buffer(v["bore"] / 2, quad_segs=6)
            for group in g["drills"].values()
            for v in group
            if v["first"] <= l <= v["last"]
        ]
        for p, d in g["mechanical"]:
            assert not cu.intersects(Point(p).buffer(d / 2))
        cu = cu.difference(union_all(bores))
        parts = [cu] if cu.geom_type == "Polygon" else list(cu.geoms)
        copper[l] = parts
        index[l] = STRtree(parts)
        ds.update({(l, i): (l, i) for i in range(len(parts))})
    for group in g["drills"].values():
        for v in group:
            p = Point(*v["at"]).buffer(v["bore"] / 2 + 1)
            ports = [touch(l, p) for l in range(v["first"], v["last"] + 1)]
            for z in ports[1:]:
                join(ports[0], z)
    nets = defaultdict(set)
    counts = Counter()
    for key, n, p, l, size, circle, drill in g["pads"]:
        # A laser microvia may occupy the exact centre of a nominal SMD pad.
        # Intersect the pad interior with drilled metal; never infer links by net name.
        dx, dy = [w / 2 - 1 for w in size]
        footprint = (
            Point(p).buffer(dx, quad_segs=6)
            if circle
            else box(p[0] - dx, p[1] - dy, p[0] + dx, p[1] + dy)
        )
        node = touch(l, footprint)
        nets[n or "~" + key].add(node)
        counts[n] += 1
    assert all(len(v) == 1 for v in nets.values()), [
        (n, len(s)) for n, s in nets.items() if len(s) != 1
    ]
    assert len(nets) == len({next(iter(x)) for x in nets.values()}), "short"
    return dict(
        status="consistent",
        nets=g["nets"],
        terminals=len(g["pads"]),
        holes=len(holes),
        area_mm2=areas,
        source=sha(path / "physical.json"),
        manufacturing_qualified=False,
        scope="independent polygon and drill parser, nominal mask geometry excluded",
    )


if __name__ == "__main__":
    from pathlib import Path

    for p in sys.argv[1:]:
        print(p, audit(Path(p)))
