"""Promote no design without full verification. Retain first-generation CAM and losses."""

from voltage_028 import *


def converge():
    d = O / "F/revised"
    parent = O / "F"
    winner = read(parent / "voltage/choice.json")
    x = winner["state"]
    s = build(d, winner["id"], x)

    def one(job):
        name, m, p = job
        before = end(parent / "cases" / name)
        q = convert(
            read(D / name / "60.4/0/request.json"), s["boards"][0]["text"], x["sense"]
        )
        src = parent / "voltage" / winner["id"] if name == stress else before
        q["pss"]["initial"] = initial(read(src / "result.json"))
        return feedback(q, d / p, x["entry"], m, aux_losses)

    jobs = [(name, meshes[1], "cases/" + name) for name, _ in records()] + [
        ("graph-24-1", m, "mesh/" + str(m[0])) for m in (meshes[0], meshes[2])
    ]
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(one, jobs))
    print(
        "revised closures", sum(h[-1].get("converged", False) for h in rows), len(rows)
    )
    collect(d)


if __name__ == "__main__":
    converge()
