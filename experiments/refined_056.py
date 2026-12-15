"""Reconstruct support and hotspot indices from released geometry, without matrix export."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from common_024 import enc, run, save, sha
from thermal_corner_053 import bind
from thermal_gate_055 import need, number, compare, read, sample

CASES = ((500, 7), (250, 7), (200, 7), (200, 6))


def boxes(board, power):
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
                and pad["rect"]
                and not part["bottom"]
                and not pad.get("pth_um")
                and a % 2 == b % 2 == 0
                and part["rot"] in (0, 90, 180, 270),
                "heat land",
            )
            seen.add(pin)
            for _ in range(part["rot"] // 90):
                x, y = -y, x
                a, b = b, a
            u, v = part["at"]
            yield u + x - a // 2, v + y - b // 2, u + x + a // 2, v + y + b // 2
    need(seen == {k for k, v in power.items() if v > 0}, "heat sites")


def knots(low, step, edges):
    mandatory = {low, low + step} | {x for x in edges if low < x < low + step}
    cuts = sorted(
        mandatory
        | {
            x
            for x in range(low + 50, low + step, 50)
            if all(abs(x - u) >= 8 for u in mandatory)
        }
    )
    need(min(b - a for a, b in pairwise(cuts)) >= 8, "thin subcell")
    return list(pairwise(cuts))


def mesh(source, c):
    """Use circle convexity. A tile is absent iff all its corners lie inside a bore."""
    board = source["board"]
    step = c["pitch_um"]
    nx, ny = (x // step for x in board["size"])
    need(nx * ny * len(board["copper"]) <= 300000, "mesh budget")
    parts = defaultdict(list)
    active = set()
    holes = defaultdict(list)

    def cover(a, b, u, v):
        for i in range(max(0, a // step), min(nx, (u - 1) // step + 1)):
            for j in range(max(0, b // step), min(ny, (v - 1) // step + 1)):
                yield i, j

    for rect in boxes(board, c["watts"]):
        a, b, u, v = rect
        for cell in cover(*rect):
            parts[cell].append(rect)
        active.update(cover(a - step, b - step, u + step, v + step))
    for r in source["routes"]:
        for via in r["vias"]:
            x, y = via["at"]
            d = via["finished"]
            need(
                via["drill"] == "through" and not via["filled"] and 0 < d < via["tool"],
                "aperture",
            )
            for cell in cover(x - d, y - d, x + d, y + d):
                holes[cell].append((x, y, d * d))
    ordered = []
    empty = 0
    for j in range(ny):
        for i in range(nx):
            pos = i, j
            x, y = i * step, j * step
            if pos in active:
                xx = knots(x, step, (v for r in parts[pos] for v in r[::2]))
                yy = knots(y, step, (v for r in parts[pos] for v in r[1::2]))
            else:
                xx, yy = [(x, x + step)], [(y, y + step)]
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
                        for m, n, dd in holes.get(pos, ())
                    ):
                        ordered.append((a, b, u, v))
            empty += len(ordered) == before
    return ordered, len(active), empty


def validate(q, key, answer, grid):
    cond = q["conditions"]
    p = answer["refined"]
    rects, active, empty = grid
    step = cond["pitch_um"]
    shape = [d // step for d in q["board"]["size"]]
    layers = len(q["board"]["copper"])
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


def controls(q, key, answer, grid):
    rejected = []
    for label, path in {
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
    }.items():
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
