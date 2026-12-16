"""Identify same-grid changes due to direct contact with plated annuli."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import math

from face_coupon_059 import coupon, check, checked_barrels
from face_adjoint_059 import explain


def trial(exe, pitch, phase, prior=None):
    q = coupon.fixture(pitch, phase=phase)
    q["conditions"]["face_copper"] = True
    before = coupon.solve(exe, q)
    if prior is not None:
        check(before == coupon.solve(prior, q), "legacy face path")
    new = deepcopy(q)
    new["conditions"]["wall_anchor"] = True
    after = coupon.solve(exe, new)
    check("refined" in after, str(after)[:160])
    s = after["refined"]["face_copper"]
    anchor = s["wall_anchor"]
    check(
        0 <= anchor["retained_arms"] <= anchor["candidate_arms"]
        and anchor["added_port_um"] >= 0,
        "branch count",
    )
    check(
        before["converged"]
        and after["converged"]
        and after["refined"]["cells"] <= 60000,
        "unconverged",
    )
    for field in (
        "xy_rectangles_um",
        "parent_to_fine_xy",
        "max_wall_relative_error",
        "heat_mapping_error_w",
    ):
        check(before["refined"][field] == after["refined"][field], "changed support")
    vertices = after["refined"]["xy_rectangles_um"]
    stride = len(vertices)
    via = [v for r in new["routes"] for v in r["vias"]]

    def apparent(rect):
        return any(
            math.hypot(
                max(rect[0] - v["at"][0], v["at"][0] - rect[2], 0),
                max(rect[1] - v["at"][1], v["at"][1] - rect[3], 0),
            )
            < v["tool"] / 2
            for v in via
        )

    reduced = 0
    improved = 0
    for (a, b, g0), (i, j, g1) in zip(
        before["heat_system"]["edges"], after["heat_system"]["edges"], strict=True
    ):
        check((a, b) == (i, j), "edge set")
        if g1 == g0:
            continue
        check(
            i // stride == j // stride
            and any(apparent(vertices[k % stride]) for k in (i, j)),
            "vertical or remote change",
        )
        reduced += int(g1 < g0 - 1e-12)
        improved += int(g1 > g0 + 1e-12)
    model = coupon.build(new)
    c0 = checked_barrels(q, before, model)
    c1 = checked_barrels(new, after, model)
    thermal = coupon.compare(new, after, model, coupon.independent(new, model))
    change = explain(new, before, after)
    return dict(
        pitch=pitch,
        phase=phase,
        coverage_prior=c0,
        coverage_next=c1,
        anchors=anchor,
        diminished=reduced,
        improved=improved,
        same_vertical=True,
        thermal=thermal,
        change=change,
        missed_wall_cells=s["no_wall_strip"],
        prior_missed=before["refined"]["face_copper"]["no_wall_strip"],
    )


def review(exe, prior):
    digest = sha256(exe.read_bytes()).hexdigest()
    q = coupon.fixture()
    q["conditions"]["wall_anchor"] = True
    check("error" in coupon.solve(exe, q), "anchor without strip")
    q["conditions"]["face_copper"] = True
    q["conditions"]["wall_anchor"] = "yes"
    check("error" in coupon.solve(exe, q), "type")
    q["conditions"]["wall_anchor"] = False
    unmodified = coupon.solve(exe, q)
    q["conditions"].pop("wall_anchor")
    check(unmodified == coupon.solve(exe, q), "explicit disabled")
    branches = []
    for pitch, offset in [
        (500, 0),
        (250, 0),
        (200, 0),
        (125, 0),
        (250, 60),
        (250, 125),
    ]:
        r = trial(exe, pitch, offset, prior)
        print(
            pitch,
            offset,
            r["change"]["delta_k"],
            r["improved"],
            r["diminished"],
            flush=True,
        )
        branches.append(r)
    q["conditions"].update(flux_parents=24, wall_anchor=True)
    adaptive = coupon.solve(exe, q)
    check(
        adaptive["flux_refinement"]["applied"]
        and adaptive["refined"]["face_copper"]["wall_anchor"]
        and adaptive["flux_refinement"]["baseline"]["max_rise_k"]
        == branches[1]["change"]["next"],
        "adaptive witness",
    )
    check(digest == sha256(exe.read_bytes()).hexdigest(), "binary drift")
    return dict(
        engine=digest,
        prior=sha256(prior.read_bytes()).hexdigest() if prior else None,
        samples=branches,
        adaptive_nodes=adaptive["refined"]["cells"],
        qualified=False,
        scope="Synthetic fixed coupon. Independent bounds and per-edge changes. SciPy solve uses exported lateral conductances. Branch contribution uses the post-change peak adjoint. No measurement.",
    )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    args.out.write_text(
        json.dumps(review(args.exe, args.prior), allow_nan=False, indent=2),
        encoding="utf8",
    )
