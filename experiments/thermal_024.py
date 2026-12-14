"""Frozen 32-channel board and targets. Independent refinement bands and held-out family."""

from concurrent.futures import ThreadPoolExecutor
from mesh_021 import plan, solve, save, THRESHOLD_K
from pathlib import Path
import os
import sys
import hashlib
from common_020 import EXE

out = Path(os.getenv("POWER24_OUT", "output/v0.24.0"))
_, board, q = next(z for z in plan("A") if z[0] == "area")
families = {
    "fixed": [
        (3300, h, 8, r) for r in (46, 48) for h in (1100, 1075, 1050, 1025, 1000)
    ],
    "boundary": [
        (r, h, k, px)
        for r, k, px in ((3000, 7, 24), (3300, 8, 48), (4000, 7, 72))
        for h in (1100, 1050, 1000)
    ],
    "cross": [(3300, h, 8, 46) for h in (1100, 1075, 1050, 1025)]
    + [(3000, 1000, 7, 46), (3300, 1050, 8, 48), (3000, 1000, 7, 48)],
    "independent": [
        (r, h, k, px)
        for r, k, px in ((3800, 7, 50), (4100, 8, 44))
        for h in (1100, 1075, 1050, 1025)
    ],
}


def run(spec):
    r, h, k, px = spec
    opts = dict(
        q,
        detail=True,
        thermal_nodes=500000,
        integrate="polygon",
        thermal_um=h,
        raster_um=px,
        refine=dict(anchored=True, pin="N0_U2.IN", factor=k, radius_um=r),
    )
    if name == "boundary":
        opts.update(arc_density=px // 12, raster_um=46)
    if os.getenv("CONTACT24"):
        opts["refine"]["contact_um"] = int(os.getenv("CONTACT24"))
    a = solve(opts, board, False)
    if not a.get("numeric", {}).get("converged"):
        print(spec, str(a)[:240], flush=True)
        return dict(spec=spec, error=a)
    temps = [
        a["metrics"]["max_c"],
        a["observation"]["square_c"],
        a["observation"]["pad_c"],
    ]
    print(spec, temps, flush=True)
    return dict(
        spec=spec,
        temps=temps,
        metrics=a["metrics"],
        numeric=a["numeric"],
        paths=a["paths"],
        critical=a["critical"],
    )


if __name__ == "__main__":
    for name in sys.argv[1:] or families:
        with ThreadPoolExecutor(int(os.getenv("POWER24_JOBS", 3))) as pool:
            rows = list(pool.map(run, families[name]))
        spread = (
            [max(a) - min(a) for a in zip(*(x["temps"] for x in rows))]
            if all("temps" in x for x in rows)
            else None
        )
        save(
            out / f"thermal-{name}.json",
            dict(
                board=hashlib.sha256(board.read_bytes()).hexdigest(),
                engine=hashlib.sha256(Path(EXE).read_bytes()).hexdigest(),
                threshold_K=THRESHOLD_K,
                contact_um=os.getenv("CONTACT24"),
                method="polygon integral. Last column is circle segments in boundary set and inactive raster pitch otherwise",
                spread_k=spread,
                passed=bool(spread and max(spread) <= THRESHOLD_K),
                rows=rows,
            ),
        )
