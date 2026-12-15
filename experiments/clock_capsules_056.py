"""Verified common capsules remove duplicated copper from tube-energy bounds."""

from argparse import ArgumentParser
from copy import deepcopy
from itertools import combinations
from pathlib import Path
from math import ceil, isqrt
import json
import sys

sys.path.append("experiments")
from clock_feedback_053 import packet, need, sha  # noqa: E402
from clock_si_053 import replay, d_clock, verify_d  # noqa: E402

STEP = 256
PI_MIN = 3.141592653589


def inside(shape, point, r):
    """Do all erosion tests on exact integer coordinates, x STEP."""
    _, (kind, w, h), (x, y), end = shape
    a, b = point[0] - x * STEP, point[1] - y * STEP
    if kind == "R":
        return (
            2 * (abs(a) + STEP * r) <= w * STEP and 2 * (abs(b) + STEP * r) <= h * STEP
        )
    need(kind == "C" and w == h and end is not None, "capsule geometry")
    if 2 * r > w:
        return False
    dx, dy = (end[0] - x) * STEP, (end[1] - y) * STEP
    dot = a * dx + b * dy
    sq = dx * dx + dy * dy
    need(sq > 0, "zero line")
    limit2 = ((w - 2 * r) * STEP) ** 2
    if dot <= 0:
        return 4 * (a * a + b * b) <= limit2
    if dot >= sq:
        return 4 * ((a - dx) ** 2 + (b - dy) ** 2) <= limit2
    return 4 * (a * dy - b * dx) ** 2 <= limit2 * sq


def weight(edge):
    (a, b), (c, d), r = edge["a"], edge["b"], edge["r_um"]
    length = isqrt((a - c) ** 2 + (b - d) ** 2) / STEP
    return (2 * length + 2 * PI_MIN * r) / 1e3, (2 * length * r + PI_MIN * r * r) / 1e6


def candidate(shapes, i, j):
    pair = [shapes[i], shapes[j]]
    best = None
    for m, n in [pair, pair[::-1]]:
        if m[1][0] != "C":
            continue
        _, (_, w, h), start, end = m
        for r in sorted({1, w // 4, w // 2}):
            if r <= 0 or r * 2 > w:
                continue
            fit = []
            for t in range(STEP + 1):
                p = [(STEP - t) * x + t * y for x, y in zip(start, end, strict=True)]
                if inside(n, p, r):
                    fit.append(p)
            if not fit:
                continue
            e = dict(i=i, j=j, r_um=r, a=fit[0], b=fit[-1])
            if best is None or weight(e) > weight(best):
                best = e
    return best


def bounds(shapes, tree, features):
    roots = list(range(len(shapes)))
    count = features["count"]
    area = features["sum_area_mm2"]
    perim = features["sum_perimeter_mm"]
    need(count == len(roots), "primitive scope")
    for e in tree:
        i, j = e["i"], e["j"]
        need(
            0 <= i < j < len(roots) and roots[i] != roots[j],
            "cycle or invalid primitive",
        )
        need(
            all(type(k) is int for k in e["a"] + e["b"] + [e["r_um"]])
            and e["r_um"] > 0
            and all(
                inside(shapes[t], e[p], e["r_um"]) for t in [i, j] for p in ["a", "b"]
            ),
            "invalid common capsule",
        )
        roots = [roots[i] if r == roots[j] else r for r in roots]
        p, s = weight(e)
        count -= 1
        area -= s
        perim -= p
    need(perim > 0 and area > 0 and count == len(set(roots)), "overdraw")

    def up(v):
        return ceil((v + 1e-8) * 1e8) * 1e-8

    return dict(
        features, count=count, sum_area_mm2=up(area), sum_perimeter_mm=up(perim)
    )


def grow(shapes, f):
    edges = [candidate(shapes, i, j) for i, j in combinations(range(len(shapes)), 2)]
    tree = []
    roots = list(range(len(shapes)))
    for e in sorted(filter(None, edges), key=weight, reverse=True):
        i, j = e["i"], e["j"]
        if roots[i] != roots[j]:
            roots = [roots[i] if r == roots[j] else r for r in roots]
            tree.append(e)
    return tree, bounds(shapes, tree, f)


def reject(shapes, tree, f):
    if not tree:
        return []
    failures = []
    for name, edit in {
        "cycle": lambda t: t.append(t[0].copy()),
        "radius": lambda t: t[0].update(r_um=999999),
        "off_trace": lambda t: t[0].update(b=[-99999999, 0]),
        "foreign": lambda t: t[0].update(j=len(shapes)),
    }.items():
        t = deepcopy(tree)
        edit(t)
        try:
            bounds(shapes, t, f)
        except ValueError:
            failures.append(name)
        else:
            raise AssertionError(name)
    return failures


def pressure_test(shapes, features, limit):
    # An unrelated polygonal implementation checks offsets and tube growth.
    # Samples are diagnostics, never used to tighten an analytic inequality.
    from shapely import union_all
    from math import pi

    models = [replay.core(s) for s in shapes]
    cases = []
    for j in range(11):
        r = limit * j / 10
        obj = union_all(
            [g.buffer(t + r, quad_segs=128) if t + r else g for g, t in models]
        )
        mm = r / 1000
        enclosure = (
            features["sum_area_mm2"]
            + features["sum_perimeter_mm"] * mm
            + pi * features["count"] * mm**2
        )
        length = features["sum_perimeter_mm"] + 2 * pi * features["count"] * mm
        need(
            obj.area / 1e6 <= enclosure + 1e-9 and obj.length / 1e3 <= length + 1e-9,
            "offset counterexample",
        )
        cases.append(
            dict(
                radius_um=r,
                area_mm2=obj.area / 1e6,
                perimeter_mm=obj.length / 1e3,
                area_limit_mm2=enclosure,
                perimeter_limit_mm=length,
            )
        )
    return cases


def solve(package):
    d, identity = packet(package)
    old = replay.reduce(d, package, Path("library"))
    new = deepcopy(old)
    refs = []
    for i, n in enumerate(d["timing"]["copper"]["nets"]):
        shapes = replay.lines(d, n)
        f = old["features"][i]
        tree, after = grow(shapes, f)
        refs.append(
            dict(
                net=n,
                tree=tree,
                before=f,
                after=after,
                negative=reject(shapes, tree, f),
                sampled=pressure_test(
                    shapes, after, min(old["pair_gap_um"] / 2, after["clearance_um"])
                ),
            )
        )
        new["features"][i] = after
    modes = [
        (1.0, 0.0),
        (3.5, 20.0),
        (4.45, 20.0),
        (4.45, 40.0),
        (5.0, 60.0),
        (4.45, 3000.0),
        (5.0, 3000.0),
    ]
    cases = []
    for er, mask in modes:
        case = dict(mask_er=er, cover_um=mask)
        for name, model in [("before", old), ("after", new)]:
            rows = []
            for level in (4, 8):
                v = d_clock.bound(model, level, er, mask)
                cross = verify_d.energy(model, case, v)
                need(abs(cross - v["upper_pf"]) < 1e-10, "independent energy")
                v["quadrature_pf"] = cross
                rows.append(v)
            case[name] = rows
        cases.append(case)
    ceilings = {
        k: ceil(1e6 * (max(c[k][-1]["upper_pf"] for c in cases) + 1e-10)) / 1e6
        for k in ("before", "after")
    }
    return dict(
        identity=identity,
        script=sha(Path(__file__)),
        feature_step=STEP,
        trees=refs,
        cases=cases,
        ceilings_pf=ceilings,
        model_sha256={
            m.__name__: sha(Path(m.__file__)) for m in [replay, d_clock, verify_d]
        },
        scope="PCB-only model with assumed ideal conductors and dielectrics; no packages, leads, connector, mask profile or mounted guarantee.",
        guaranteed=False,
        measured=False,
    )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = solve(args.package)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(result["identity"]["revision"][:8], result["ceilings_pf"])
    print([x["after"] for x in result["trees"]])
