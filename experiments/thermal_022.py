"""Keep the v021 observation and 0.5 K threshold. Both independent axes must pass."""

from mesh_021 import plan, solve, save, THRESHOLD_K
from pathlib import Path
from os import getenv

out = Path(getenv("HDI_OUT", "output/v0.22.0"))
_, board, q = next(z for z in plan("A") if z[0] == "area")
rows = []
for radius, h, factor, pixel in [(3300, x, 8, 46) for x in (1100, 1075, 1050, 1025)] + [
    (3000, 1000, 7, 46),
    (3300, 1050, 8, 48),
    (3000, 1000, 7, 48),
]:
    cfg = dict(
        q,
        thermal_nodes=450000,
        thermal_um=h,
        raster_um=pixel,
        refine=dict(pin="N0_U2.IN", factor=factor, radius_um=radius),
    )
    a = solve(cfg, board, False)
    t = None
    if (a.get("numeric") or {}).get("converged"):
        t = [
            a["metrics"]["max_c"],
            a["observation"]["square_c"],
            a["observation"]["pad_c"],
        ]
    change = (
        [abs(v - w) for v, w in zip(t, rows[-1]["temps"])]
        if rows and t and rows[-1]["temps"]
        else None
    )
    rows.append(
        dict(
            h=h,
            factor=factor,
            raster=pixel,
            radius=radius,
            temps=t,
            delta=change,
            simulation=a,
        )
    )
    print(h, pixel, t, change, flush=True)
    save(
        out / "thermal.json",
        dict(
            threshold_K=THRESHOLD_K,
            rows=rows,
            passed=len(rows) == 7
            and all(r["delta"] and max(r["delta"]) <= THRESHOLD_K for r in rows[1:]),
        ),
    )
