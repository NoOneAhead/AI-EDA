"""Additional gate values screened under two charge surfaces. Hold geometry and dead time fixed."""

from system_027 import design, deliver, plans, read, save, run, revised, O, P, feedback
from common_024 import ThreadPoolExecutor, Path
from engineering_027 import execute, heat
from copy import deepcopy

BASE = O / "E/stress"


def proposal(g):
    r = read(P / "requirements.json")
    c = next(
        c
        for c in plans(r)["choices"]
        if c["gate_ohm"] == 56
        and c["width_mm"] == 0.4
        and c["copper_mm"] == 0.07
        and c["cap_count"] == 1
    )
    c.update(id=f"gate-{g}", gate_ohm=g)
    system = design(r, c)
    assert system["boards"][0]["text"] == read(P / "assembly.json")["boards"][0][
        "text"
    ].replace('"56")', '"' + str(g) + '")')
    return system, revised(
        system["boards"][0]["text"], g, r["external_emf_factor"], r["external_dead_ns"]
    )


def study(args):
    g, mode, vdc = args
    d = BASE / str(g) / f"{mode}-{vdc}"
    s, q = proposal(g)
    q.update(compact=mode, bus_v=vdc)
    execute(q, d, False)
    v = read(d / "result.json")
    r = dict(ohm=g, mode=mode, bus=vdc, ok=False, error=v.get("error"))
    if v.get("cycle", {}).get("ok"):
        job = heat(q, v)
        t = run(job, strict=False)
        save(d / "heat-input.json", job)
        save(d / "thermal.json", t)
        if t.get("ok"):
            assert t["revision"] == v["revision"]
            a = t["results"][0]["metrics"]
            p = max(v["peaks_v"])
            r.update(
                peak_v=p,
                rise_k=a["rise_k"],
                ok=bool(
                    v["ok"]
                    and p <= 58
                    and a["rise_k"] <= 55
                    and a["max_drop_v"] <= 0.05
                    and max(v["gates_v"]) < 15
                ),
            )
        else:
            r.update(error=t.get("error"))
    print(r, flush=True)
    return r


def screen():
    jobs = [
        (g, m, v)
        for g in (59, 62, 65, 68)
        for m, v in (("charge", 24), ("graph", 24), ("charge", 25.2))
    ]
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(study, jobs))
    save(BASE / "screen.json", rows)


if __name__ == "__main__":
    screen()


def close():
    from optimize_027 import summarize

    candidates = read(BASE / "screen.json")
    groups = {
        g: [x for x in candidates if x["ohm"] == g]
        for g in sorted(set(x["ohm"] for x in candidates))
    }
    good = [g for g, v in groups.items() if len(v) == 3 and all(x["ok"] for x in v)]
    if not good:
        save(BASE / "decision.json", dict(feasible=[], qualified=False))
        return

    def score(g):
        return max(max(v["rise_k"] / 55, v["peak_v"] / 58) for v in groups[g])

    g = min(good, key=score)
    p = BASE / "replay"
    system, q = proposal(g)
    save(p / "system.json", system)
    save(
        BASE / "choice.json",
        dict(
            selected=g,
            objective="minimum worst normalized rise and peak",
            fractions={str(r): score(r) for r in good},
        ),
    )

    def one(arg):
        mode, vdc, factor = arg
        name = f"{mode}-{vdc}-{factor}"
        base = BASE / str(g) / f"{mode}-{vdc}"
        seed = base if factor == 1 and base.exists() else None
        path = p / name / str(g)
        a = deepcopy(q)
        a.update(compact=mode, bus_v=vdc)
        for item in a["phases"]:
            item["emf_v"] *= factor
        hist = feedback(a, path, prior=seed)
        s = summarize(path)
        s.update(name=name)
        return s

    jobs = [
        ("graph", 24, 1),
        ("charge", 24, 1),
        ("charge", 25.2, 1),
        ("graph", 25.2, 1),
        ("charge", 24, 1.47),
        ("graph", 24, 1.47),
    ]
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, jobs))
    save(
        BASE / "decision.json",
        dict(
            ohm=g,
            rows=rows,
            qualified=False,
            power_all=all(x["pass_power"] for x in rows),
        ),
    )
    ref = next((x for x in rows if "revision" in x), None)
    if ref:
        deliver(system, p, Path(ref["path"]), O / "D")


def refine():
    from optimize_027 import summarize

    # Project the bracket midpoint onto the nearest declared precision option.
    state = read(BASE / "decision.json")
    rows = read(BASE / "screen.json")
    low = max(r["ohm"] for r in rows if r["ok"] and r["ohm"] < state["ohm"])
    target = (low + state["ohm"]) / 2
    g = min((59, 60.4, 61.9), key=lambda v: abs(v - target))
    p = BASE / "refined"
    system, q = proposal(g)
    save(p / "system.json", system)

    def one(arg):
        mode, vdc, factor = arg
        name = f"{mode}-{vdc}-{factor}"
        path = p / name / str(g)
        a = deepcopy(q)
        a.update(compact=mode, bus_v=vdc)
        for item in a["phases"]:
            item["emf_v"] *= factor
        feedback(a, path)
        s = summarize(path)
        s.update(name=name)
        return s

    jobs = [
        (m, v, f)
        for v, f in [(24, 1), (25.2, 1), (24, 1.47), (25.2, 1.47), (22.8, 1.034)]
        for m in ("graph", "charge")
    ]
    with ThreadPoolExecutor(7) as pool:
        trials = list(pool.map(one, jobs))
    save(
        p / "decision.json",
        dict(
            ohm=g,
            bracket=[low, state["ohm"]],
            rows=trials,
            qualified=False,
            power_all=all(x["pass_power"] for x in trials),
        ),
    )
    ref = next((x for x in trials if "revision" in x), None)
    if ref:
        deliver(system, p, Path(ref["path"]), O / "D")
