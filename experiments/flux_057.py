"""Verify each cold-start flux refinement against its independent unrefined pilot.

Full board ranking is a native observation. The synthetic coupon independently
reconstructs the ranking. No matrix or full field is assumed for board review.
"""

from argparse import ArgumentParser
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from common_024 import enc, run, save, sha
import refined_056 as coarse
from thermal_corner_053 import bind
from thermal_gate_055 import need, number, read

CASES = ((500, 7), (250, 7), (200, 7), (200, 6))
PARENTS = 386
FIELDS = (
    "ok",
    "status",
    "iterations",
    "hotspot",
    "max_rise_k",
    "thermal_margin_k",
    "terminals",
    "copper_w",
    "balance_w",
    "converged",
    "mesh_qualified",
)


def digest(v):
    return sha256(
        json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def source(pkg):
    rec = read(pkg / "receipt.json")
    src = read(pkg / "source.json")
    d = read(pkg / "design.json")
    need(
        src["key"] == d["key"] == rec["board"]
        and src["board"] == d["board"]
        and src["routes"] == d["routes"]
        and digest(src["routes"]) == src["timing"]["routes_sha256"]
        and all(
            sha(pkg / k) == rec["entries"][k] for k in ("source.json", "design.json")
        ),
        "flux receipt",
    )
    peak = max(
        src["physical"]["cases"],
        key=lambda row: sum(row["conditions"]["watts"].values()),
    )
    need("flux_parents" not in peak["conditions"], "pilot already adaptive")
    return src, rec, peak


def requests(src, peak, pitch, h):
    cond = dict(
        peak["conditions"],
        pitch_um=pitch,
        h_w_m2k=h,
        heat_model="refined",
        plane_refinement=1,
    )
    q = dict(
        op="rail_audit",
        board=src["board"],
        routes=src["routes"],
        conditions=cond,
        detail=True,
    )
    return bind(q), bind(dict(q, conditions=dict(cond, flux_parents=PARENTS)))


def expanded(src, conditions, grid, ids):
    step = conditions["pitch_um"]
    rects, active, empty = grid
    w, h = src["board"]["size"]
    nx, ny = w // step, h // step
    todo = set(ids)
    need(
        len(todo) == len(ids) and all(type(i) is int and 0 <= i < nx * ny for i in ids),
        "invalid flux address",
    )
    via_map = defaultdict(list)
    for route in src["routes"]:
        for v in route["vias"]:
            x, y = v["at"]
            d = v["finished"]
            for i in range(max(0, (x - d) // step), min(nx, (x + d) // step + 1)):
                for j in range(max(0, (y - d) // step), min(ny, (y + d) // step + 1)):
                    if i + nx * j in todo:
                        via_map[i + nx * j].append((x, y, d * d))
    out = []
    for rect in rects:
        a, b, u, v = rect
        index = a // step + nx * (b // step)
        if index not in todo:
            out.append(rect)
            continue
        need(u - a == v - b == step, "already split")
        todo.remove(index)
        start = len(out)
        for y, j in coarse.knots(b, step, []):
            for x, i in coarse.knots(a, step, []):
                if not any(
                    4
                    * (
                        max(abs(cx - x), abs(cx - i)) ** 2
                        + max(abs(cy - y), abs(cy - j)) ** 2
                    )
                    <= dd
                    for cx, cy, dd in via_map.get(index, ())
                ):
                    out.append((x, y, i, j))
        need(len(out) > start, "empty flux refinement")
    need(not todo, "missing parent")
    return out, active + len(ids), empty


def check_selection(src, q, answer, old, grid):
    c = q["conditions"]
    f = answer["flux_refinement"]
    need(
        answer["basis"] == c["basis"]
        and f["applied"] is True
        and all(type(f[k]) is int for k in ("selected", "requested", "node_cap"))
        and f["requested"] == c["flux_parents"] == PARENTS,
        "flux request",
    )
    p = f["baseline"]
    layers = len(src["board"]["copper"])
    expected = {k: old[k] for k in FIELDS}
    expected.update(cells=layers * len(grid[0]), active=grid[1])
    need(digest(p) == digest(expected), "flux pilot mismatch")
    holes = sum(len(r["vias"]) for r in src["routes"])
    cap = min(300000, 32000000 // max(holes, 1))
    cost = ((c["pitch_um"] + 49) // 50) ** 2 * layers
    bound = min(PARENTS, (cap - p["cells"]) // cost)
    ids = f["xy_indices"]
    need(
        f["node_cap"] == cap
        and type(ids) is list
        and all(type(i) is int for i in ids)
        and len(set(ids)) == len(ids) == f["selected"]
        and 0 < len(ids) <= bound
        and p["cells"] < answer["refined"]["cells"] <= cap,
        "flux budget",
    )
    top = f["top_xy_index_and_w"]
    need(
        len(top) == min(8, len(ids))
        and all(
            type(i) is int and i == ids[j] and number(w) > 0
            for j, (i, w) in enumerate(top)
        )
        and top == sorted(top, key=lambda t: (-t[1], t[0])),
        "top rank",
    )
    need(
        number(answer["max_rise_k"]) >= 0
        and abs(answer["max_rise_k"] - p["max_rise_k"] - number(f["delta_k"])) < 1e-10,
        "flux delta",
    )
    need(
        answer["iteration_log"][0]["warm"] is False
        and old["iteration_log"][0]["warm"] is False,
        "flux cold restart",
    )
    return bound


def screen(answer):
    ok = (
        answer["thermal_margin_k"] >= 0
        and min(v["drop_margin_mv"] for v in answer["terminals"]) >= 0
    )
    need(
        answer["ok"] is ok
        and answer["status"] == ("screened" if ok else "limit_exceeded"),
        "screen claim",
    )


def controls(q, src, answer, old, grid):
    rejected = []
    for label, path, value in (
        ("pilot_peak", ("flux_refinement", "baseline", "max_rise_k"), -1),
        ("pilot_promotion", ("flux_refinement", "baseline", "mesh_qualified"), True),
        ("budget", ("flux_refinement", "node_cap"), 300001),
        ("other_request", ("flux_refinement", "requested"), PARENTS + 1),
        ("declined", ("flux_refinement", "applied"), False),
        (
            "duplicate",
            ("flux_refinement", "xy_indices"),
            answer["flux_refinement"]["xy_indices"]
            + [answer["flux_refinement"]["xy_indices"][0]],
        ),
        ("rank", ("flux_refinement", "top_xy_index_and_w", 0, 0), -1),
        ("score", ("flux_refinement", "top_xy_index_and_w", 0, 1), -1),
        ("delta", ("flux_refinement", "delta_k"), 1e9),
        ("warm", ("iteration_log", 0, "warm"), True),
        ("new_status", ("ok",), not answer["ok"]),
        ("parent_outside", ("flux_refinement", "xy_indices", -1), -1),
    ):
        v = deepcopy(answer)
        t = v
        for k in path[:-1]:
            t = t[k]
        t[path[-1]] = value
        try:
            check_selection(src, q, v, old, grid)
            expanded(src, q["conditions"], grid, v["flux_refinement"]["xy_indices"])
            screen(v)
        except ValueError:
            rejected.append(label)
        else:
            raise ValueError("accepted " + label)
    return rejected


def verify(src, pilot, q, old, answer):
    key = src["key"]
    need(
        "flux_refinement" not in old and "flux_parents" not in pilot["conditions"],
        "adaptive pilot",
    )
    grid = coarse.mesh(src, pilot["conditions"])
    first = coarse.validate(pilot, key, old, grid)
    screen(old)
    limit = check_selection(src, q, answer, old, grid)
    f = answer["flux_refinement"]
    fine = expanded(src, q["conditions"], grid, f["xy_indices"])
    after = coarse.validate(q, key, answer, fine)
    screen(answer)
    checks = coarse.controls(q, key, answer, fine) + controls(q, src, answer, old, grid)
    return dict(
        **after,
        baseline=first,
        requested=PARENTS,
        selected=f["selected"],
        selected_limit=limit,
        node_cap=f["node_cap"],
        delta_k=f["delta_k"],
        pilot_status=old["status"],
        status=answer["status"],
        top=f["top_xy_index_and_w"],
        xy_indices_sha256=digest(f["xy_indices"]),
        controls=checks,
    )


def review(pkg, folder, engine, exe=None):
    src, receipt, peak = source(pkg)
    need(
        len(engine) == 64 and all(c in "0123456789abcdef" for c in engine),
        "engine digest",
    )
    baseline = folder.parent / "fine"
    if exe is not None:
        need(sha(exe) == engine, "flux executable")
        folder.mkdir()
    rows = []
    for pitch, h in CASES:
        pilot, q = requests(src, peak, pitch, h)
        name = f"{pitch}-{h}.json"
        first = baseline / name
        path = folder / name
        old = read(first)
        if exe is not None:
            save(path, run(q, exe=exe, strict=False))
        result = verify(src, pilot, q, old, read(path))
        rows.append(
            dict(
                **result,
                pilot_request_sha256=sha256(enc(pilot)).hexdigest(),
                pilot_sha256=sha(first),
                request_sha256=sha256(enc(q)).hexdigest(),
                answer_sha256=sha(path),
            )
        )
    data = [x["rise_k"] for x in rows if x["h_w_m2k"] == 7]
    return dict(
        schema="FluxGrid/1",
        engine=engine,
        board=src["key"],
        revision=receipt["revision"],
        routes_sha256=src["timing"]["routes_sha256"],
        method_sha256=sha(Path(__file__)),
        refined_method_sha256=sha(Path(coarse.__file__)),
        stress=peak["id"],
        flux_parents=PARENTS,
        data=rows,
        observed_7_k=[min(data), max(data)],
        span_k=max(data) - min(data),
        qualified=False,
        measured=False,
        mesh_qualified=False,
        scope="Same-board steady stress. Independent baseline binding, grid support, heat and hotspot checks. Ranking beyond the reported prefix and full fields are not independently reconstructed here. The observed span is not an error bound.",
    )


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("package", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--exe", type=Path)
    p.add_argument("--engine")
    args = p.parse_args()
    token = args.engine or (sha(args.exe) if args.exe else "")
    print(
        json.dumps(
            review(args.package, args.folder, token, args.exe),
            indent=2,
            allow_nan=False,
        )
    )
