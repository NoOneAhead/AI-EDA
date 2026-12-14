"""Keep the v021 observation and 0.5 K threshold. Both independent axes must pass."""

from mesh_021 import plan, solve, save, THRESHOLD_K
from pathlib import Path
from os import getenv

out = Path(getenv("HDI_OUT", "output/v0.23.0"))
_, board, q = next(z for z in plan("A") if z[0] == "area")
rows = []
legacy = getenv("CROSS23") == "1"
plan0 = [(3300, x, 8, 46) for x in (1100, 1075, 1050, 1025)] + [
    (3000, 1000, 7, 46),
    (3300, 1050, 8, 48),
    (3000, 1000, 7, 48),
]
if not legacy:
    plan0 = [
        (3300, h, 8, px) for px in (46, 48) for h in (1100, 1075, 1050, 1025, 1000)
    ]
for radius, h, factor, pixel in plan0:
    cfg = dict(
        q,
        thermal_nodes=450000,
        thermal_um=h,
        raster_um=pixel,
        refine=dict(anchored=True, pin="N0_U2.IN", factor=factor, radius_um=radius),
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
        if rows and t and rows[-1]["temps"] and (legacy or rows[-1]["raster"] == pixel)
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
        out / ("thermal-cross.json" if legacy else "thermal-fixed.json"),
        dict(
            threshold_K=THRESHOLD_K,
            rows=rows,
            passed=len(rows) == len(plan0)
            and all(
                r["delta"] and max(r["delta"]) <= THRESHOLD_K
                for i, r in enumerate(rows[1:], 1)
                if legacy or i != 5
            ),
        ),
    )
