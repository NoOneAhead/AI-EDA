"""Independent E follow-up after the frozen migration. Use the same demand with thicker copper."""

from robust_027 import (
    BASE,
    read,
    save,
    run,
    Path,
    design,
    plans,
    revised,
    feedback,
    deliver,
    ThreadPoolExecutor,
    deepcopy,
    P,
    O,
)
from optimize_027 import summarize
from margin_027 import check_one


def evaluate():
    r = read(P / "requirements.json")
    prior = read(BASE / "refined/decision.json")
    g = prior["ohm"]
    option = read(P / "F-options.json")
    q = plans(r)
    c = next(
        v
        for v in q["choices"]
        if v["width_mm"] == 0.4
        and v["gate_ohm"] == 56
        and v["cap_count"] == 1
        and v["copper_mm"] == 0.07
    ).copy()
    c.update(
        id="E-thick",
        copper_mm=option["choice"]["copper_mm"],
        gate_ohm=g,
        edge_s=g * 1e-9,
    )
    q["choices"].append(c)
    s = design(r, c)
    trial = dict(
        op="hardware_synthesize",
        budget=q,
        variants=[dict(id=c["id"], system=s)],
        requirements=r,
        detail=True,
    )
    p = BASE / "thick"
    v = run(trial, strict=False)
    save(p / "compile.json", dict(request=trial, result=v))
    assert v.get("ok"), str(v)[:200]
    save(p / "system.json", s)

    def one(t):
        source = Path(t["path"]) / "0/request.json"
        a = read(source)
        a["text"] = s["boards"][0]["text"]
        path = p / t["name"] / str(g)
        feedback(a, path)
        z = summarize(path)
        z["name"] = t["name"]
        return z

    with ThreadPoolExecutor(7) as pool:
        trials = list(pool.map(one, prior["rows"]))
    save(
        p / "decision.json",
        dict(
            ohm=g,
            rows=trials,
            qualified=False,
            power_all=all(t["pass_power"] for t in trials),
        ),
    )
    ref = next((x for x in trials if "revision" in x), None)
    if ref:
        deliver(s, p, Path(ref["path"]), O / "D")
        worst = Path(max(trials, key=lambda x: x.get("rise_k", 0))["path"])
        last = worst / str(len(read(worst / "history.json")) - 1)
        with ThreadPoolExecutor(4) as pool:
            meshes = list(
                pool.map(
                    check_one,
                    [
                        (last, h)
                        for h in (1450, 1200, 1050, 900, 750, 650, 550, 500, 450, 400)
                    ],
                )
            )
        save(p / "meshes.json", meshes)


if __name__ == "__main__":
    evaluate()
