"""Header-level rigid registration and adversarial through-hole geometry."""

import argparse
from itertools import combinations, product
import json
import math
from pathlib import Path
import re

import mcu_smt_055 as smt
from mcu_factory_053 import STANDARD, TIGHT, SOURCES
from mcu_origin_053 import packet, provenance, check, window


def corners(center, side):
    return [
        (center[0] + x * side / 2, center[1] + y * side / 2)
        for x, y in product((-1, 1), repeat=2)
    ]


def rigid_shift(posts, bores, side):
    """Return a common translation, or None when no translation is possible.

    Axis-aligned square posts, circular holes, dimensions in um. Each corner
    imposes a closed disk on the allowed translation. A nonempty intersection
    of finite disks contains a center or a pair of intersecting boundaries.
    """
    check(
        type(side) in (float, int)
        and math.isfinite(side)
        and side > 0
        and 0 < len(posts) <= 128
        and set(posts) == set(bores),
        "E_HEADER_INPUT",
    )
    disks = set()
    for ref in posts:
        x, y = posts[ref]
        u, v, d = bores[ref]
        check(
            all(type(c) in (float, int) and math.isfinite(c) for c in (x, y, u, v, d))
            and d > 0,
            "E_HEADER_COORDINATES",
        )
        for xx, yy in corners((u - x, v - y), side):
            disks.add((xx, yy, d / 2))
    disks = sorted(disks)

    def fits(a, b):
        return all(math.hypot(a - x, b - y) <= r + 1e-8 for x, y, r in disks)

    for x, y, r in [(0, 0, 0), *disks]:
        if fits(x, y):
            return [x, y]
    for (x, y, r), (x2, y2, r2) in combinations(disks, 2):
        dist = math.hypot(x2 - x, y2 - y)
        if dist > r + r2 + 1e-8:
            return None
        if dist < abs(r - r2) - 1e-8 or dist == 0:
            continue
        # Radical axis and circle intersection, including exact tangency.
        u, v = (x2 - x) / dist, (y2 - y) / dist
        s = (r * r - r2 * r2 + dist * dist) / (2 * dist)
        h = math.sqrt(max(0, r * r - s * s))
        for a, b in [
            (x + u * s - v * h, y + v * s + u * h),
            (x + u * s + v * h, y + v * s - u * h),
        ]:
            if fits(a, b):
                return [a, b]
    return None


def opposition(posts, minimum_bore, side, e):
    """A witness that defeats any in-plane rigid translation AND rotation.

    Select two corner material points, one on each of two posts, and move
    the holes apart to opposite corners of their allowed per-axis boxes.
    A solution requires the distance between material points plus the two
    hole radii to reach the distance separating the hole centers.
    """
    check(
        math.isfinite(e)
        and e >= 0
        and math.isfinite(minimum_bore)
        and minimum_bore > 0
        and math.isfinite(side)
        and side > 0
        and 2 <= len(posts) <= 128,
        "E_WITNESS",
    )
    pairs = []
    for a, b in combinations(sorted(posts), 2):
        x, y = posts[a]
        u, v = posts[b]
        dx, dy = (e if u >= x else -e), (e if v >= y else -e)
        holes = [[x - dx, y - dy], [u + dx, v + dy]]
        bound = min(
            math.dist(c, d)
            for c in corners((x, y), side)
            for d in corners((u, v), side)
        )
        required = math.dist(*holes) - bound
        pairs.append(
            dict(
                pair=[a, b],
                stressed_hole_centers_um=holes,
                material_point_separation_um=bound,
                necessary_minimum_bore_um=required,
                diameter_shortfall_um=required - minimum_bore,
            )
        )
    return max(pairs, key=lambda x: x["diameter_shortfall_um"])


def screen(posts, nominal, error, shift, side):
    check(
        len(posts) >= 2 and len(set(map(tuple, posts.values()))) == len(posts),
        "E_PITCH",
    )
    check(
        math.isfinite(error)
        and 0 <= error < nominal
        and math.isfinite(shift)
        and shift >= 0,
        "E_HEADER_TOLERANCE",
    )
    low = nominal - error
    current = {k: [*at, nominal] for k, at in posts.items()}
    common = {k: [x + shift, y - shift, low] for k, (x, y) in posts.items()}
    w = opposition(posts, low, side, shift)
    opposite = {k: [*at, low] for k, at in posts.items()}
    for k, at in zip(w["pair"], w["stressed_hole_centers_um"]):
        opposite[k] = [*at, low]
    witness_shift = rigid_shift(posts, opposite, side)
    necessary = w["necessary_minimum_bore_um"]
    sufficient = math.sqrt(2) * (side + 2 * shift)
    check(necessary <= sufficient + 1e-7, "E_BOUNDS")
    if w["diameter_shortfall_um"] > 1e-7:
        check(witness_shift is None, "E_WITNESS_CONFLICT")
        answer = "COUNTEREXAMPLE"
    elif low >= sufficient:
        check(witness_shift is not None, "E_BOUND_CONFLICT")
        answer = "WITHIN_REFERENCE_MODEL"
    else:
        answer = "UNRESOLVED"
    return dict(
        nominal_shift_um=rigid_shift(posts, current, side),
        common_error_fit_shift_um=rigid_shift(posts, common, side),
        adversarial_translation_um=witness_shift,
        rigid_fit_bound=answer,
        minimum_bore_um=low,
        position_axis_bound_um=shift,
        max_uncorrelated_axis_error_for_centered_fit_um=(low / math.sqrt(2) - side) / 2,
        sufficient_minimum_bore_um=sufficient,
        worst_pair=w,
    )


def inspect(p, base):
    d = p["design"]
    headers = [h for h in p["assembly"]["parts"] if h["header"]]
    check(headers, "E_HEADERS")
    parts = {p["id"]: p for p in d["board"]["parts"]}
    check(
        len(headers) == len({h["id"] for h in headers})
        and {p["id"] for p in headers}
        == {
            p["id"]
            for p in parts.values()
            if p["mpn"] in smt.MATCH or re.fullmatch(r"TSW-1\d\d-07-G-D", p["mpn"])
        },
        "E_HEADER_CENSUS",
    )
    ids = [v["id"] for h in headers for v in h["pins"]]
    drilled = [v["id"] for h in headers if h["mpn"] not in smt.MATCH for v in h["pins"]]
    table = [
        row for row in p["cam/process"]["drill_table"] if row.get("component_terminal")
    ]
    holes = {row["component_terminal"]: row["hole"] for row in table}
    check(
        len(table) == len(holes) == len(drilled) and sorted(drilled) == sorted(holes),
        "E_HEADER_MAP",
    )
    results = []
    for h in headers:
        ref = h["id"]
        mpn = d["schematic"]["bom"][ref]
        check(h["mpn"] == parts[ref]["mpn"] == mpn, "E_HEADER_RECORD")
        if mpn in smt.MATCH:
            results.append(smt.nominal(h, parts[ref]))
            continue
        match = re.fullmatch(r"TSW-1(\d\d)-07-G-D", mpn)
        check(match and int(match.group(1)) * 2 == len(h["pins"]), "E_HEADER_PROFILE")
        positions = {pin["id"]: pin["at"] for pin in h["pins"]}
        check(
            all(
                holes[k]["at"] == pos and holes[k]["finished"] == 1020
                for k, pos in positions.items()
            ),
            "E_HEADER_BORE",
        )
        for a, b in combinations(positions.values(), 2):
            check(all((i - j) % 2540 == 0 for i, j in zip(a, b)), "E_PITCH")
        groups = {}
        for name, model in (("standard", STANDARD), ("dedicated", TIGHT)):
            bound = model["position_axis_um"]
            err = model["bore_error_um"]
            groups[name] = screen(positions, 1020, err, bound, 640)
        results.append(dict(id=ref, mpn=mpn, positions_um=positions, models=groups))
    return dict(
        revision=base["revision"],
        board=base["board"],
        profiles=results,
        controller=base["selection"]["controller"],
        source=SOURCES,
        post_ref_um=640 if drilled else None,
        plated_header_pins=len(drilled),
        smt_header_pins=len(ids) - len(drilled),
        smt_sources=smt.DOCS if len(ids) > len(drilled) else {},
        header_pins=len(ids),
        status="UNKNOWN" if drilled else "NOT_APPLICABLE",
        scope="PTH rigid pin insertion. SMT contacts are checked in profiles at their solder and mating positions.",
        assumptions=[]
        if not drilled
        else [
            "640 um is a reference square, not a maximum material tolerance. Zero sway, no lead or PCB deformation, exact post pitch.",
            "A common rigid shift is allowed. The opposing pair bound, when violated, excludes any in-plane rigid rotation as well.",
            "Each hole has independent per-axis position error relative to the nominal lattice. A correlated datum shift alone is less restrictive.",
            "The result is conditional on the guide inputs. No production yield, mating compatibility or physical insertion is inferred.",
        ],
    )


def tests():
    p = {"A": [-1270, -1270], "B": [1270, 1270], "C": [-1270, 1270], "D": [1270, -1270]}
    ref = 640
    limit = math.sqrt(2) * (ref + 60)
    x = screen(p, 1020, 76, 30, ref)
    check(
        x["common_error_fit_shift_um"] is not None
        and x["adversarial_translation_um"] is None
        and x["rigid_fit_bound"] == "COUNTEREXAMPLE",
        "E_COMMON",
    )
    check(
        math.isclose(x["worst_pair"]["necessary_minimum_bore_um"], limit, abs_tol=1e-8),
        "E_ANALYTIC",
    )
    for delta in (-1e-3, 0, 1e-3):
        r = screen(p, limit + delta, 0, 30, ref)
        check(
            (r["adversarial_translation_um"] is not None) == (delta >= 0), "E_THRESHOLD"
        )
        check(
            (r["rigid_fit_bound"] == "WITHIN_REFERENCE_MODEL") == (delta >= 0),
            "E_LIMIT",
        )
    rot = {k: [77777 - y, 23456 + x] for k, (x, y) in p.items()}
    r = screen(rot, 1020, 76, 30, ref)
    check(
        math.isclose(
            r["worst_pair"]["diameter_shortfall_um"],
            x["worst_pair"]["diameter_shortfall_um"],
            abs_tol=1e-8,
        ),
        "E_INVARIANCE",
    )
    # Concentric disks and unequal holes. Directly test the reported shift.
    shifted = {
        k: [x + 45, y + 45, 944 + 10 * j] for j, (k, (x, y)) in enumerate(p.items())
    }
    u, v = rigid_shift(p, shifted, ref)
    check(
        all(
            math.hypot(a + u - shifted[k][0], b + v - shifted[k][1])
            <= shifted[k][2] / 2 + 1e-7
            for k, pos in p.items()
            for a, b in corners(pos, ref)
        ),
        "E_SHIFT_CHECK",
    )
    # A square post is wider across its diagonal than its side.
    check(rigid_shift({"A": [0, 0]}, {"A": [0, 0, 700]}, ref) is None, "E_CORNER")
    failed = {}
    for name, fn, expected in (
        ("missing_bore", lambda: rigid_shift(p, {}, ref), "E_HEADER_INPUT"),
        ("duplicate", lambda: screen(dict(p, B=p["A"]), 1020, 76, 30, ref), "E_PITCH"),
        ("bad_side", lambda: rigid_shift(p, shifted, 0), "E_HEADER_INPUT"),
        ("negative_shift", lambda: screen(p, 1020, 76, -1, ref), "E_HEADER_TOLERANCE"),
        (
            "nonfinite",
            lambda: screen(p, 1020, float("nan"), 30, ref),
            "E_HEADER_TOLERANCE",
        ),
        (
            "collapsed_bore",
            lambda: screen(p, 1020, 1020, 30, ref),
            "E_HEADER_TOLERANCE",
        ),
        (
            "invalid_bore",
            lambda: rigid_shift(p, dict(shifted, A=[0, 0, -1]), ref),
            "E_HEADER_COORDINATES",
        ),
    ):
        try:
            fn()
        except ValueError as exc:
            check(str(exc) == expected, "E_MUTATION")
            failed[name] = expected
        else:
            raise AssertionError(name)
    return dict(
        rejected=failed,
        rotation_invariance=True,
        analytic_threshold_um=limit,
        threshold_offsets_um=[-1e-3, 0, 1e-3],
        unequal_bores=True,
        common_offset=True,
    )


def audit(package, mutate=False):
    p, sha = packet(package)
    base = provenance(p)
    win = window.audit(package)
    check(
        win["receipt_sha256"] == sha
        and win["board"] == base["board"]
        and win["revision"] == base["revision"],
        "E_REVIEW",
    )
    result = inspect(p, base)
    result.update(
        receipt_sha256=sha,
        method_sha256=window.sha(Path(__file__).read_bytes()),
        production="UNKNOWN",
        measured=False,
        tests=tests() if mutate else {},
    )
    check(packet(package)[1] == sha, "E_REVISION_CHANGED")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    report = audit(args.package, args.mutate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(
        report["revision"],
        len(report["profiles"]),
        report["header_pins"],
        report["status"],
        len(report["tests"].get("rejected", {})),
    )
