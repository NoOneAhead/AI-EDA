"""Independent sweep covering the entire pad bank, then change the copper raster at fixed heat mesh."""

from mesh_021 import OUT, THRESHOLD_K, plan, save, solve


def run(name, steps, pin, radius):
    _, board, q = next(i for i in plan(name) if i[0] == "area")
    results = []
    last = None
    for h, factor, raster in steps:
        config = dict(
            q,
            thermal_um=h,
            raster_um=raster,
            refine=dict(pin=pin, radius_um=radius, factor=factor),
        )
        r = solve(config, board, False)
        row = {
            k: r.get(k)
            for k in (
                "status",
                "critical",
                "metrics",
                "numeric",
                "error",
                "message",
                "observation",
            )
        }
        row.update(thermal_um=h, raster_um=raster, refine=config["refine"])
        if (row.get("numeric") or {}).get("converged"):
            temps = [
                r["metrics"]["max_c"],
                r["observation"]["square_c"],
                r["observation"]["pad_c"],
            ]
            if last:
                row["delta_k"] = [abs(a - b) for a, b in zip(temps, last)]
            last = temps
        else:
            last = None
        print(
            name,
            h,
            factor,
            raster,
            last,
            row.get("delta_k"),
            row["message"],
            flush=True,
        )
        results.append(row)
        save(
            OUT / (name + "-sensitivity.json"),
            dict(threshold_k=THRESHOLD_K, results=results),
        )


if __name__ == "__main__":
    run("p06", [(350, 7, 20), (350, 8, 20), (320, 8, 20), (320, 8, 16)], "U1.CB", 3200)
    run(
        "A",
        [(1100, k, 50) for k in range(5, 9)]
        + [(1075, 8, 50), (1050, 8, 50), (1050, 8, 46)],
        "N0_U2.IN",
        3300,
    )
