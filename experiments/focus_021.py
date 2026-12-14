"""Additional mesh sweep around the actual limiting pad. Same heat sources, threshold and readback."""

from mesh_021 import OUT, THRESHOLD_K, plan, save, solve, time


def run(name):
    big = name == "A"
    _, f, q = next((a for a in plan(name) if a[0] == "area"))
    # Prior p06 hotspot lies by CB, outside the fine cell strip around VIN. Span all six lands.
    sweep = (
        [(1000, k, 3000) for k in range(4, 9)]
        if big
        else [
            (h, k, 3200)
            for h, k in [
                (400, 2),
                (400, 3),
                (400, 4),
                (400, 5),
                (400, 6),
                (400, 7),
                (400, 8),
                (350, 6),
                (350, 7),
            ]
        ]
    )
    a = []
    prev = None
    streak = 0
    for h, k, radius in sweep:
        z = dict(
            q,
            thermal_um=h,
            refine=dict(pin="N0_U2.IN" if big else "U1.CB", radius_um=radius, factor=k),
        )
        start = time.perf_counter()
        r = solve(z, f, False)
        item = {
            i: r.get(i)
            for i in (
                "metrics",
                "critical",
                "observation",
                "numeric",
                "status",
                "message",
                "error",
            )
        }
        item.update(
            thermal_um=h, refine=z["refine"], seconds=time.perf_counter() - start
        )
        if r.get("numeric", {}).get("converged"):
            temps = [
                r["metrics"]["max_c"],
                r["observation"]["square_c"],
                r["observation"]["pad_c"],
            ]
            if prev:
                delta = [round(abs(x - y), 8) for x, y in zip(prev, temps)]
                streak = streak + 1 if max(delta) <= THRESHOLD_K else 0
                item.update(delta_k=delta, streak=streak)
            prev = temps
        else:
            streak = 0
        a.append(item)
        print(name, h, k, str(prev), item.get("delta_k"), item["message"], flush=True)
        save(
            OUT / (name + "-focus.json"), dict(q=q, threshold_k=THRESHOLD_K, results=a)
        )


if __name__ == "__main__":
    for key in ["p06", "A"]:
        run(key)
