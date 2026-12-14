"""Fixed observation locations chosen from the archived v020 deck before running this solver."""

import sys
import time

from common_020 import Path, read, save, solve

BASE = Path("output/v0.20.0")
OUT = Path("output/v0.21.0/thermal")
THRESHOLD_K = 0.5


# A grid passes only after three consecutive transitions inside the absolute tolerance.
def plan(name):
    big = name == "A"
    f = (
        Path("output/v0.19.0/cluster/A/system.board")
        if big
        else BASE / "supplies/p06/source.board"
    )
    q = (
        read(BASE / "cluster/A/peak.json")["request"]
        if big
        else read(f.parent / "request.json")
    )
    q.update(
        detail=False,
        field=False,
        deposits=False,
        observe="N0_U2" if big else "U1",
        side_um=2000,
    )
    old = [3000, 1000] if big else [1000, 200]
    for s in ["center", "pads"]:
        for h in old:
            yield s, f, dict(q, spread=s, thermal_um=h)
    seq = (
        [
            (3000, 1),
            (2000, 1),
            (1250, 1),
            (1250, 2),
            (1250, 3),
            (1250, 4),
            (1250, 5),
            (1250, 6),
            (1250, 7),
            (1250, 8),
        ]
        if big
        else [
            (1000, 1),
            (500, 1),
            (250, 1),
            (200, 1),
            (200, 2),
            (200, 3),
            (200, 4),
            (200, 5),
            (200, 6),
            (200, 7),
            (200, 8),
        ]
    )
    for h, k in seq:
        z = dict(
            q,
            thermal_um=h,
            spread="area",
            raster_um=50 if big else 20,
            copper_faces=True,
        )
        if k > 1:
            z["refine"] = dict(
                pin="N0_U2.IN" if big else "U1.VIN",
                radius_um=4000 if big else 1200,
                factor=k,
            )
        yield "area", f, z
    for k in [2, 3, 4, 5, 6, 7, 8] if big else [2, 3, 4, 5, 6]:
        z = dict(
            q,
            thermal_um=1400 if big else 250,
            spread="area",
            raster_um=50 if big else 20,
            copper_faces=True,
            refine=dict(
                pin="N0_U2.IN" if big else "U1.VIN",
                radius_um=5000 if big else 1600,
                factor=k,
            ),
        )
        yield "independent", f, z


def run(name):
    results = []
    prev = None
    streak = 0
    for method, f, q in plan(name):
        x = {
            k: q[k]
            for k in [
                "spread",
                "thermal_um",
                "raster_um",
                "refine",
                "copper_faces",
                "side_um",
                "observe",
            ]
            if k in q
        }
        t = time.perf_counter()
        r = solve(q, f, strict=False)
        row = dict(
            diagnostic=r.get("message")
            or r.get("reason")
            or (r if "metrics" not in r else None),
            method=method,
            q=x,
            elapsed_s=time.perf_counter() - t,
            **{
                k: r.get(k)
                for k in [
                    "status",
                    "critical",
                    "metrics",
                    "numeric",
                    "observation",
                    "error",
                ]
            },
        )
        if (
            r.get("status") == "computed"
            and method in ("area", "independent")
            and r["numeric"]["converged"]
        ):
            temps = [
                r["metrics"]["max_c"],
                r["observation"]["square_c"],
                r["observation"]["pad_c"],
            ]
            if prev:
                row["delta_k"] = [round(abs(a - b), 8) for a, b in zip(temps, prev)]
                if method == "area":
                    streak = streak + 1 if max(row["delta_k"]) <= THRESHOLD_K else 0
                    row["streak"] = streak
                else:
                    row["vs_last_area_k"] = row.pop("delta_k")
            if method == "area":
                prev = temps
        elif method == "area":
            row["last_valid_streak"] = streak
            streak = 0
        print(
            name,
            method,
            x["thermal_um"],
            x.get("refine", {}).get("factor", 1),
            row["status"],
            (row["metrics"] or {}).get("max_c"),
            row["error"],
            row.get("delta_k"),
            round(row["elapsed_s"], 2),
            flush=True,
        )
        results.append(row)
        save(
            OUT / f"{name}.json",
            dict(threshold_k=THRESHOLD_K, base=str(f), results=results),
        )


if __name__ == "__main__":
    for name in sys.argv[1:] or ["p06", "A"]:
        run(name)
