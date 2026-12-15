"""Independent geometric quadrature and binding checks for per-part PCB temperature."""

import argparse
from copy import deepcopy
from hashlib import sha256
from math import fsum, isfinite
from pathlib import Path

from common_024 import EXE, enc, read, run, save, sha
from contract_051 import need
from thermal_corner_053 import bind
from thermal_gate_055 import sample

# Check weak convection with two copper refinements and adverse heat transfer.
CASES = ((500, 7, 2), (250, 7, 2), (200, 7, 2), (500, 6, 1), (250, 6, 1), (200, 6, 1))


def courtyard(part):
    pkg = part["package"]
    x, y = part["at"]
    u, v = pkg.get("body_offset") or (0, 0)
    if part.get("bottom"):
        u = -u
    a, b = pkg["body"]
    rot = part.get("rot", 0)
    need(
        rot in (0, 90, 180, 270) and a > 0 and b > 0 and not (a % 2 or b % 2),
        "package axes",
    )
    for _ in range(rot // 90):
        u, v = -v, u
        a, b = b, a
    x += u
    y += v
    gap = pkg["tolerance"] + pkg["court"]
    return [[x - a // 2 - gap, y - b // 2 - gap], [x + a // 2 + gap, y + b // 2 + gap]]


def cell_cover(side, lo, hi, h):
    # 1D intersection by scanning stripes, independent of kernel index formulas.
    for origin in range(0, side, h):
        dx = min(hi, origin + h) - max(origin, lo)
        if dx > 0:
            yield origin + h // 2, dx


def close(a, b):
    need(
        type(a) in (float, int) and isfinite(a) and abs(a - b) < 1e-8,
        "temperature mismatch",
    )


def verify_window(row, part, board, pitch, global_peak):
    face = len(board["copper"]) if part.get("bottom") else 1
    box = courtyard(part)
    (x, y), (X, Y) = box
    w, h = board["size"]
    cut = [max(x, 0), max(y, 0), min(X, w), min(Y, h)]
    need(
        row["layer"] == face
        and row["courtyard_um"] == box
        and row["on_board_um"] == cut,
        "wrong surface",
    )
    expected = {
        (i, j): dx * dy
        for i, dx in cell_cover(w, x, X, pitch)
        for j, dy in cell_cover(h, y, Y, pitch)
    }
    cells = row["cells"]
    need(len(cells) == len(expected) == row["count"] > 0, "missing or extra cell")
    area = (cut[2] - cut[0]) * (cut[3] - cut[1])
    need(area == sum(expected.values()) == row["area_um2"] > 0, "lost area")
    for center, a, t in cells:
        need(
            a > 0
            and expected.pop(tuple(center), None) == a
            and isfinite(t)
            and t <= global_peak + 1e-8,
            "invalid cell",
        )
    peak = max(t for _, _, t in cells)
    close(row["max_c"], peak)
    close(row["mean_c"], fsum(t * a for _, a, t in cells) / area)
    close(row["min_c"], min(t for _, _, t in cells))
    need(
        any(k == row["hotspot_cell_um"] and temp == peak for k, _, temp in cells),
        "missed hotspot",
    )
    return {k: v for k, v in row.items() if k != "cells"}


def selection(s):
    contacts = s["supply_audit"]["contacts"]
    switches = {r["switch"] for r in contacts["legs"]}
    refs = (
        switches | {s["mux"]["controller"]} | {h["id"] for h in s["headers"].values()}
    )
    refs.update(d["source"][0].rsplit(".", 1)[0] for d in s["supply_audit"]["domains"])
    parts = {p["id"]: p for p in s["board"]["parts"] if p["id"] in refs}
    spec = contacts["conditions"]
    need(
        parts.keys() == refs
        and switches
        and all(
            parts[k]["mpn"] == spec["mpn"] == s["schematic"]["bom"][k] for k in switches
        ),
        "unbound reference",
    )
    return parts, switches, spec


def challenge(row, part, board, h, peak):
    faults = {
        "wrong_layer": lambda r: r.update(layer=0),
        "wrong_mean": lambda r: r.update(mean_c=r["mean_c"] + 0.001),
        "stale_hotspot": lambda r: r.update(hotspot_cell_um=[-1, -1]),
        "omission": lambda r: r["cells"].pop(),
        "duplicate": lambda r: r["cells"].append(r["cells"][0]),
        "area": lambda r: r["cells"][0].__setitem__(1, r["cells"][0][1] + 1),
        "peak": lambda r: r["cells"][0].__setitem__(2, peak + 1),
    }
    rejected = {}
    for name, mutate in faults.items():
        stale = deepcopy(row)
        mutate(stale)
        try:
            verify_window(stale, part, board, h, peak)
        except ValueError as exc:
            rejected[name] = str(exc)
        need(name in rejected, "invalid surface accepted")
    return rejected


def review(pkg, root, engine, execute=None):
    idx = read(pkg / "receipt.json")
    s = read(pkg / "source.json")
    key = s["key"]
    board = s["board"]
    need(
        key == idx["board"]
        and sha(pkg / "source.json") == idx["entries"]["source.json"],
        "unbound board",
    )
    if execute is not None:
        need(sha(execute) == engine, "different solver")
        root.mkdir(parents=True)
    parts, switches, spec = selection(s)
    stress = max(
        s["physical"]["cases"], key=lambda k: sum(k["conditions"]["watts"].values())
    )
    records = []
    counter = {}
    for p, h, k in CASES:
        c = dict(
            stress["conditions"],
            pitch_um=p,
            h_w_m2k=h,
            plane_refinement=k,
            heat_model="slices",
        )
        surface = dict(parts=sorted(parts), cells=True)
        q = bind(
            dict(
                op="rail_audit",
                board=board,
                routes=s["routes"],
                conditions=c,
                surface=surface,
            )
        )
        path = root / f"{p}-{h}-{k}.json"
        if execute is not None:
            save(path, run(q, exe=execute, strict=False))
        result = read(path)
        values = sample(board, key, q["conditions"], result)
        out = result["surface"]
        need(
            out["status"] == "sampled"
            and not out["qualified"]
            and not out["measured"]
            and out["pitch_um"] == p
            and out["ambient_c"] == c["ambient_c"]
            and out["parts"].keys() == parts.keys(),
            "incomplete surface",
        )
        peak = c["ambient_c"] + values["rise_k"]
        samples = {
            ref: verify_window(out["parts"][ref], part, board, p, peak)
            for ref, part in parts.items()
        }
        if not counter:
            ref = min(switches)
            counter = challenge(out["parts"][ref], parts[ref], board, p, peak)
        records.append(
            dict(
                **values,
                parts=samples,
                answer=path.name,
                sha256=sha(path),
                request_sha256=sha256(enc(q)).hexdigest(),
                passed=result["ok"],
            )
        )
    return dict(
        board=key,
        revision=idx["revision"],
        engine=engine,
        method_sha256=sha(__file__),
        routes_sha256=sha256(enc(s["routes"])).hexdigest(),
        stress=stress["id"],
        samples=records,
        rejected=counter,
        ambient_rating_c=spec["rated_ambient_c"],
        source=spec["source"],
        switch_max_board_c={
            ref: max(row["parts"][ref]["max_c"] for row in records)
            for ref in sorted(switches)
        },
        failures=[r["answer"] for r in records if not r["passed"]],
        local_ambient_c=None,
        qualified=False,
        measured=False,
        scope="Converged model sampled under component courtyards on mounting face. Switch ratings apply to surrounding air, not these board cells. No package, humidity, convection guarantee, or operating power bound.",
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--exe", type=Path, default=EXE)
    a = cli.parse_args()
    result = review(a.package, a.out, sha(a.exe), a.exe)
    save(a.out / "summary.json", result)
    print(result["switch_max_board_c"], result["failures"])
