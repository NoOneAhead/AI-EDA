"""Reconstruct support and hotspot indices from released geometry, without matrix export."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from common_024 import enc, run, save, sha
from thermal_corner_053 import bind
from thermal_gate_055 import need, number, compare, read, sample

CASES = ((500, 7), (250, 7), (200, 7), (200, 6))


def boxes(board, power, *, round_pins=None):
    seen = set()
    for part in board["parts"]:
        pkg = part["package"]
        for name, _, _, (x, y), key in pkg["sites"]:
            pin = part["id"] + "." + name
            if not power.get(pin):
                continue
            pad = pkg["lands"][key]
            a, b = pad["size"]
            need(
                pin not in seen
                and (pad["rect"] or (round_pins is not None and a == b and a > 0))
                and not part["bottom"]
                and not pad.get("pth_um")
                and a % 2 == b % 2 == 0
                and part["rot"] in (0, 90, 180, 270),
                "heat land",
            )
            if not pad["rect"]:
                round_pins.add(pin)
            seen.add(pin)
            for _ in range(part["rot"] // 90):
                x, y = -y, x
                a, b = b, a
            u, v = part["at"]
            yield u + x - a // 2, v + y - b // 2, u + x + a // 2, v + y + b // 2
    need(seen == {k for k, v in power.items() if v > 0}, "heat sites")


def knots(low, step, edges, spacing=50):
    mandatory = {low, low + step} | {x for x in edges if low < x < low + step}
    cuts = sorted(
        mandatory
        | {
            x
            for x in range(low + spacing, low + step, spacing)
            if all(abs(x - u) >= 8 for u in mandatory)
        }
    )
    need(min(b - a for a, b in pairwise(cuts)) >= 8, "thin subcell")
    return list(pairwise(cuts))


def mesh(source, c, *, plated=None, partition=None):
    """Use circle convexity. A tile is absent iff all its corners lie inside a bore."""
    board = source["board"]
    step = c["pitch_um"]
    nx, ny = (x // step for x in board["size"])
    need(nx * ny * len(board["copper"]) <= 300000, "mesh budget")
    parts = defaultdict(list)
    active = set()
    holes = defaultdict(list)

    round_pins = set()
    powered = list(boxes(board, c["watts"], round_pins=round_pins))
    align = c.get("face_copper", False) and "child_pitch_um" in c
    axes = [list(range(0, d + 1, step)) for d in board["size"]]
    moves = []
    if align:
        for axis, edges in enumerate(axes):
            nearest = {}
            for rect in powered:
                for x in rect[axis::2]:
                    k = round(x / step)
                    if 0 < k < len(edges) - 1 and abs(x - k * step) < 8:
                        nearest[k] = min(nearest.get(k, (8, 0)), (abs(x - k * step), x))
            for k, (_, v) in sorted(nearest.items()):
                if v != edges[k]:
                    moves.append([axis, edges[k], v])
                    edges[k] = v

    def cover(a, b, u, v):
        for i in range(
            max(0, bisect_right(axes[0], a) - 1), min(nx, bisect_left(axes[0], u))
        ):
            for j in range(
                max(0, bisect_right(axes[1], b) - 1), min(ny, bisect_left(axes[1], v))
            ):
                yield i, j

    spacing = c.get("child_pitch_um", 50)
    if "child_pitch_um" in c:
        need(
            type(spacing) is int and 8 <= spacing < step and step % spacing == 0,
            "child pitch",
        )
    for rect in powered:
        a, b, u, v = rect
        for cell in cover(*rect):
            parts[cell].append(rect)
        active.update(cover(a - step, b - step, u + step, v + step))
    need(not round_pins or not c.get("face_copper", False), "round face heat")
    drills = (
        plated
        if plated is not None
        else (v for r in source["routes"] for v in r["vias"])
    )
    for via in drills:
        x, y = via["at"]
        d = via["finished"]
        need(
            via["drill"] == "through"
            and not via.get("filled")
            and 0 < d < via["tool"],
            "aperture",
        )
        r = (via["tool"] + 1) // 2
        for cell in cover(x - r, y - r, x + r, y + r):
            holes[cell].append((x, y, d * d, via["tool"] ** 2))

    def contacts(pos, x, y, u, v):
        return sum(
            4 * (max(x - m, 0, m - u) ** 2 + max(y - n, 0, n - v) ** 2) < tool2
            for m, n, _, tool2 in holes.get(pos, ())
        )

    ordered = []
    empty = 0
    separated = 0
    for j, (y, t) in enumerate(pairwise(axes[1])):
        for i, (x, z) in enumerate(pairwise(axes[0])):
            pos = i, j
            if align and pos not in active and contacts(pos, x, y, z, t) > 1:
                active.add(pos)
                separated += 1
            if pos in active:
                xx = knots(x, z - x, (v for r in parts[pos] for v in r[::2]), spacing)
                yy = knots(y, t - y, (v for r in parts[pos] for v in r[1::2]), spacing)
            else:
                xx, yy = [(x, z)], [(y, t)]
            before = len(ordered)
            for b, v in yy:
                for a, u in xx:
                    if not any(
                        4
                        * (
                            max(abs(m - a), abs(m - u)) ** 2
                            + max(abs(n - b), abs(n - v)) ** 2
                        )
                        <= dd
                        for m, n, dd, _ in holes.get(pos, ())
                    ):
                        if align and partition is not None:
                            need(contacts(pos, a, b, u, v) <= 1, "shared barrel cell")
                        ordered.append((a, b, u, v))
                        need(
                            len(ordered) * len(board["copper"]) <= 300000,
                            "child budget",
                        )
            empty += len(ordered) == before
    if partition is not None:
        partition.update(thermal_edges_um=moves, separated_parents=separated)
    return ordered, len(active), empty


def check_grid(q, key, answer, grid):
    cond = q["conditions"]
    p = answer["refined"]
    rects, active, empty = grid
    step = cond["pitch_um"]
    shape = [d // step for d in q["board"]["size"]]
    layers = len(q["board"]["copper"])
    round_pins = set()
    # Count actual powered circles from package sites, not the solver's report.
    list(boxes(q["board"], cond["watts"], round_pins=round_pins))
    need(
        type(p.get("round_sources", 0)) is int
        and p.get("round_sources", 0) == len(round_pins)
        and ("child_pitch_um" in cond) == ("child_pitch_um" in p)
        and type(p.get("child_pitch_um", 50)) is int
        and p.get("child_pitch_um") == cond.get("child_pitch_um"),
        "source shape or child pitch",
    )
    fields = [
        "coarse_pitch_um",
        "cells",
        "void_xy_parents",
        "refined_xy_parents",
        "hotspot_fine_index",
    ]
    need(
        all(type(p[name]) is int for name in fields)
        and p["coarse_shape"] == shape
        and p["coarse_pitch_um"] == step
        and p["cells"] == layers * len(rects) <= 300000
        and p["void_xy_parents"] == empty
        and p["refined_xy_parents"] == active
        and 0 <= p["hotspot_fine_index"] < p["cells"],
        "refined shape",
    )
    layer, i = divmod(p["hotspot_fine_index"], len(rects))
    a, b, u, v = rects[i]
    midpoint = [(a + u) / 2, (b + v) / 2]
    need(
        p["hotspot_region_um"] == [a, b, u, v]
        and p["hotspot_xy_um"] == midpoint
        and answer["hotspot"][:2] == [[int(x) for x in midpoint], layer + 1],
        "peak address",
    )
    need(
        0
        <= number(p["heat_mapping_error_w"])
        <= 1e-10 * max(1, sum(cond["watts"].values()))
        and 0 <= number(p["max_wall_relative_error"]) < 1e-7,
        "refined conservation",
    )
    data = sample(q["board"], key, cond, answer, subcell=(a, b, u, v))
    return dict(
        **data,
        region_um=[a, b, u, v],
        cells=p["cells"],
        active=active,
        vacant=empty,
        heat_error_w=p["heat_mapping_error_w"],
        wall_error=p["max_wall_relative_error"],
        passed=answer["ok"],
    )


def validate(q, key, answer, grid):
    data = check_grid(q, key, answer, grid)
    steps = answer["iteration_log"]
    need(
        len(steps) == answer["iterations"]
        and all(t["i"] == j + 1 for j, t in enumerate(steps)),
        "iteration count",
    )
    for j, t in enumerate(steps):
        dt = number(t["change_k"])
        di = number(t["change_a"]) if j else None
        need(
            dt >= 0
            and ((di is None and t["change_a"] is None) if j == 0 else di >= 0)
            and (dt < 0.01 and di is not None and di < 1e-6) == (j == len(steps) - 1),
            "convergence trace",
        )
    for field, target in (
        ("rise_k", "max_rise_k"),
        ("copper_w", "copper_w"),
        ("heat_error_w", "balance_w"),
    ):
        need(compare(steps[-1][field], answer[target]), "iteration mismatch")
    return data


def controls(q, key, answer, grid):
    rejected = []
    faults = {
        "missing_cell": ("refined", "cells"),
        "missing_patch": ("refined", "refined_xy_parents"),
        "bore": ("refined", "void_xy_parents"),
        "hotspot": ("refined", "hotspot_fine_index"),
        "footprint": ("refined", "hotspot_region_um", 0),
        "centre": ("refined", "hotspot_xy_um", 1),
        "layer": ("hotspot", 1),
        "wall": ("refined", "max_wall_relative_error"),
        "heat": ("refined", "heat_mapping_error_w"),
        "convergence": ("iteration_log", -1, "change_k"),
        "loss": ("iteration_log", -1, "copper_w"),
        "balance": ("balance_w",),
    }
    for name in ("child_pitch_um", "round_sources"):
        if name in answer["refined"]:
            faults[name] = ("refined", name)
    for label, path in faults.items():
        fake = deepcopy(answer)
        node = fake
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] += 1
        try:
            validate(q, key, fake, grid)
        except ValueError:
            rejected.append(label)
        else:
            raise ValueError("accepted " + label)
    return rejected


def review(pkg, folder, engine, exe=None):
    src = read(pkg / "source.json")
    receipt = read(pkg / "receipt.json")
    need(
        src["key"] == receipt["board"]
        and sha(pkg / "source.json") == receipt["entries"]["source.json"],
        "design binding",
    )
    if exe is not None:
        need(sha(exe) == engine, "refined executable")
        folder.mkdir()
    peak = max(
        src["physical"]["cases"], key=lambda v: sum(v["conditions"]["watts"].values())
    )
    rows = []
    for pitch, h in CASES:
        c = dict(
            peak["conditions"],
            pitch_um=pitch,
            heat_model="refined",
            plane_refinement=1,
            h_w_m2k=h,
        )
        q = bind(
            dict(
                op="rail_audit",
                board=src["board"],
                routes=src["routes"],
                conditions=c,
                detail=True,
            )
        )
        path = folder / f"{pitch}-{h}.json"
        if exe is not None:
            save(path, run(q, exe=exe, strict=False))
        r = read(path)
        grid = mesh(src, c)
        proof = validate(q, src["key"], r, grid)
        rows.append(
            dict(
                **proof,
                controls=controls(q, src["key"], r, grid),
                request_sha256=sha256(enc(q)).hexdigest(),
                answer_sha256=sha(path),
            )
        )
    interval = [
        min(x["rise_k"] for x in rows if x["h_w_m2k"] == 7),
        max(x["rise_k"] for x in rows if x["h_w_m2k"] == 7),
    ]
    return dict(
        schema="ContactGrid/1",
        engine=engine,
        board=src["key"],
        revision=receipt["revision"],
        routes_sha256=src["timing"]["routes_sha256"],
        method_sha256=sha(Path(__file__)),
        stress=peak["id"],
        data=rows,
        observed_7_k=interval,
        span_k=interval[1] - interval[0],
        qualified=False,
        measured=False,
        scope="Steady pressure cases. Independent source projection, bore and fine index checks. Observed span is not a guaranteed error bound.",
    )


def sensitivity(pkg, folder, engine, pitches, *, exe=None, expected=None):
    """Rebuild support, electrical and thermal checks for each mesh of one revision.

    Supply (parent_um, child_um) pairs. None retains the solver's default
    subdivision. Only numerical budget rejections are valid negative outcomes.
    Offline replays also require the complete previously recorded row and file digests.
    The screening run, pass/fail and qualification never replace the original.
    """
    d = read(pkg / "design.json")
    receipt = read(pkg / "receipt.json")
    need(receipt["entries"]["design.json"] == sha(pkg / "design.json")
         and d["key"] == receipt["board"]
         and (expected is not None if exe is None else sha(exe) == engine), "study source")
    rows = []
    seen = set()
    for coarse, child in pitches:
        need(type(coarse) is int and 100 <= coarse <= 1500
             and (child is None or
                  (type(child) is int and 8 <= child < coarse and coarse % child == 0))
             and (coarse, child) not in seen, "distinct refinement pitches")
        seen.add((coarse, child))
        conditions = dict(d["recommended_conditions"], pitch_um=coarse, heat_model="refined")
        conditions.pop("child_pitch_um", None)
        if child is not None:
            conditions["child_pitch_um"] = child
        q = bind(dict(op="rail_audit", board=d["board"], routes=d["routes"],
                      detail=True, conditions=conditions))
        path = folder / f"{coarse}-{child or 'default'}.json"
        if exe is not None:
            need(not path.exists(), "study result exists")
            save(path, run(q, exe=exe, strict=False))
        r = read(path)
        row = dict(parent_um=coarse, child_um=child, request_sha256=sha256(enc(q)).hexdigest(),
                   answer_sha256=sha(path))
        if r.get("status") == "error":
            need(r.get("error") in ("E_REFINED child budget", "E_HDI refined aperture work budget"),
                 "unexpected refinement failure")
            row.update(rejected=r["error"])
        else:
            grid = mesh(d, conditions)
            t = r["thermal"]
            need(type(t["nodes"]) is int and t["nodes"] == r["refined"]["cells"]
                 and 0 <= number(t["residual_inf"]) < 1e-8, "thermal matrix")
            row.update(validate(q, d["key"], r, grid),
                       controls=controls(q, d["key"], r, grid),
                       rounds=r["refined"].get("round_sources", 0),
                       residual=t["residual_inf"])
        rows.append(row)
    need(any("rise_k" in row for row in rows), "no completed refinement")
    result = dict(schema="LandSensitivity/1", engine=engine, board=d["key"],
                receipt=sha(pkg / "receipt.json"), revision=receipt["revision"],
                method=sha(Path(__file__)), rows=rows, measured=False, qualified=False,
                scope="Refined same-package sensitivity. Coarse pitch also changes the rail discretization. No bound on physical error.")
    if expected is not None:
        need(enc(result) == enc(expected), "study provenance or result mismatch")
    return result
