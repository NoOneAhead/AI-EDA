"""Fresh PSS and nested contact feedback. No engineering overrides."""

from search_028 import *
from system_027 import deliver


def build(d, k, state, r=R):
    b, ctrl = board(**state)
    s = assemble_pair(r, b, ctrl)
    s["assembly"].update(
        mounting_holes=state["fixture"],
        installation="M3 scenario, through board, shared hole coordinates; case and service heights pending",
        clearance_mm=3,
    )
    save(d / "system.json", s)
    erc = run(s)
    save(d / "erc.json", erc)
    assert erc["ok"], erc
    return s


def full():
    d = O / "F"
    winner = read(d / "choice.json")
    k = winner["id"]
    state = winner["state"]
    s = build(d, k, state)
    path = d / "search" / k
    x = read(path / "result.json")

    def one(entry):
        name, mesh, index = entry
        q = convert(
            read(D / name / "60.4/0/request.json"),
            s["boards"][0]["text"],
            state["sense"],
        )
        if name == "graph-24-1":
            q["pss"]["initial"] = read(path / "request.json")["pss"]["initial"]
        else:
            q["pss"]["initial"] = initial(x)
        return feedback(q, d / index, state["entry"], mesh, aux_losses, prior=path)

    jobs = [(name, meshes[1], "cases/" + name) for name, _ in records()] + [
        ("graph-24-1", m, "mesh/" + str(m[0])) for m in (meshes[0], meshes[2])
    ]
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(one, jobs))
    print("closure", sum(h[-1].get("converged", False) for h in rows), len(rows))
    collect()


def end(p):
    return p / str(len(read(p / "history.json")) - 1)


def collect(d=O / "F"):
    points = []
    table = []
    temperatures = []
    for name, _ in records():
        a = d / "cases" / name
        t = read(a / "history.json")[-1]
        if name == "graph-24-1":
            temperatures.append(t["metrics"]["rise_k"])
        v = read(end(a) / "result.json")
        points += list(samples(name, v))
        tests = v["sampling"]["filters"][0]["tests"]
        table.append(
            dict(
                name=name,
                history=t,
                peak=max(v["peaks_v"]),
                bandwidth=v["sampling"]["filters"][0]["bw_hz"],
                power_w=v["cycle"]["ledger"]["heat_w"],
                current=max(
                    v["cycle"]["ledger"]["branches"][str(i) + "phase"]["peak_a"]
                    for i in range(3)
                ),
                cm_misses=sum(x["outside_cm_steps"] for x in tests),
                min_window_s=min(x["schedule"]["min_window_s"] or 0 for x in tests),
                max_blind_s=max(x["schedule"]["unobservable_s"] for x in tests),
            )
        )
    for m in [1200, 900]:
        temperatures.append(read(d / f"mesh/{m}/history.json")[-1]["metrics"]["rise_k"])
    a = audit(points, 1080)
    independent = tally(points)
    for key in ["valid", "combined", "simultaneous", "groups", "rejected"]:
        assert a["summary"][key] == independent[key]
    save(d / "points.json", points)
    save(d / "samples.json", a)
    save(
        d / "report.json",
        dict(
            points=independent,
            rows=table,
            mesh=temperatures,
            span=max(temperatures) - min(temperatures),
        ),
    )
    print(independent, temperatures)


def package():
    d = O / "F"
    deliver(read(d / "system.json"), d, d / "cases/graph-24-1", d / "control")


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
