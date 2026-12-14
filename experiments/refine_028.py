"""A-posteriori re-anchor to the component with highest measured terminal temperature.
Keep every preceding mesh family and recompute current and losses in each new pass.
"""

from complete_028 import *


def refine():
    p = O / "F/revised"
    output = p / "hotspot"
    summary = read(p / "report.json")
    if summary["span"] <= 0.5:
        return
    drivers = [n for n, _ in records()]
    bind = read(p / "system.json")["boards"][0]

    def one(job):
        name, mesh, target = job
        prev = p / "cases" / name
        z = read(end(prev) / "thermal.json")
        score = z["temperature_c"]
        ref = max(score, key=score.get)
        # Largest terminal is the natural anchor. Conformal axis includes every land of its part.
        geo = read(p / "power/cam/physical.json")
        area = {
            t: w * h
            for t, _, _, _, [w, h], _, _ in geo["pads"]
            if t.split(".")[0] == ref
        }
        port = max(area, key=area.get)
        prior = prev / "0"
        q = read(prior / "request.json")
        assert q["text"] == bind["text"]
        return feedback(
            q, output / target, "ideal", (*mesh, port), aux_losses, prior=prior
        )

    jobs = [
        (n, m, "cases/" + n if m == meshes[1] else "mesh/" + str(m[0]))
        for n in [
            drivers[0],
            max(summary["rows"], key=lambda x: x["history"]["metrics"]["rise_k"])[
                "name"
            ],
        ]
        for m in meshes
        if n == drivers[0] or m == meshes[1]
    ]
    jobs.extend(
        (n, meshes[1], "cases/" + n) for n in drivers if n not in {z[0] for z in jobs}
    )
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, jobs))
    assert all(x[-1].get("converged") for x in rows)
    save(output / "system.json", read(p / "system.json"))
    save(output / "erc.json", read(p / "erc.json"))
    collect(output)


if __name__ == "__main__":
    refine()
