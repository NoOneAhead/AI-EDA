"""Independent finer grids after the fixed 1 mm sweep hit its 300k-cell cap."""

from mesh_021 import OUT, THRESHOLD_K, plan, read, save, solve


def run():
    base = read(OUT / "A-focus.json")
    _, f, q = next(i for i in plan("A") if i[0] == "area")

    def values(r):
        return [
            r["metrics"]["max_c"],
            r["observation"]["square_c"],
            r["observation"]["pad_c"],
        ]

    ref = next(r for r in reversed(base["results"]) if r["status"] == "computed")
    results = []
    for h in [1100, 1050]:
        z = dict(q, thermal_um=h, refine=dict(ref["refine"], factor=8))
        r = solve(z, f, False)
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
        row.update(thermal_um=h, refine=z["refine"])
        if r.get("numeric", {}).get("converged"):
            row["delta_from_last_valid_k"] = [
                abs(u - v) for u, v in zip(values(ref), values(r))
            ]
        results.append(row)
        print(h, row.get("delta_from_last_valid_k"), row["message"], flush=True)
        save(
            OUT / "A-confirm.json",
            dict(reference=ref, threshold_k=THRESHOLD_K, results=results),
        )


if __name__ == "__main__":
    run()
