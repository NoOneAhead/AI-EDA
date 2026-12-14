"""Rules propose independent forks. The stored before image is never mutated."""

from loop_028 import *
from common_024 import sha

BASE = dict(
    sense="low",
    entry="series",
    aux="external",
    caps=1,
    fixture=False,
    branch=0.4,
    weight=0.105,
    cin=1,
    cout=1000,
    v=4,
)


def binding(
    key,
    module,
    category,
    method,
    unit,
    artifact,
    pointer,
    *,
    label=None,
    parts=(),
    ports=(),
    hard=True,
    model="declared scenario",
    requires=(),
    causes=(),
    condition="declared electrical envelope",
    source="examples/system27/requirements.json",
):
    return dict(
        id=label or key,
        key=key,
        module=module,
        type=category,
        method=method,
        unit=unit,
        artifact=artifact,
        pointer=pointer,
        hard=hard,
        source=source,
        parts=parts,
        ports=ports,
        model=model,
        condition=condition,
        requires=requires,
        causes=causes,
    )


def verify(requirements, evidence, bindings):
    return dict(
        op="verify_system",
        requirements=requirements,
        evidence=evidence,
        bindings=bindings,
        detail=True,
    )


def proposal(state, facts, rules=None):
    return dict(
        op="repair",
        state=state,
        verification=facts,
        rules=rules or read(P / "rules.json"),
        dependencies=read(P / "dependencies.json"),
        detail=True,
    )


def rules():
    tree = {"/" + k: ["circuit", "power_tree"] for k in BASE}
    for k in ["v", "fixture", "weight", "branch"]:
        tree["/" + k] = ["pcb"]
    tree.update(
        circuit=["erc", "pcb", "bom", "protection"],
        pcb=["cam", "mechanical", "parasitics", "thermal"],
        parasitics=["pss"],
        pss=["thermal", "sampling", "protection", "rating", "power_tree"],
        thermal=["pss"],
        power_tree=["thermal", "rating"],
    )
    save(P / "dependencies.json", tree)
    rules = []

    def fork(id, when, operation, estimate, risk, **kw):
        rules.append(
            dict(
                id=id,
                when=when,
                operation=operation,
                estimate=estimate,
                risk=risk,
                edits=[dict(path="/" + k, to=x) for k, x in kw.items()],
            )
        )

    for z in ["dual", "bus", "inline", "hall", "fast"]:
        fork(
            z,
            "observability",
            "replace_module",
            "change direct current paths",
            "retune fault chain and ADC",
            sense=z,
        )
    for z in ["tab", "ideal"]:
        fork(
            z,
            "temperature",
            "replace_topology",
            "change concentrated dissipation",
            "regeneration blocked, review start and reverse dynamics",
            entry=z,
        )
    fork(
        "internal",
        "source",
        "synthesize_tree",
        "remove both external rails",
        "startup, module heat and ripple",
        aux="internal",
    )
    for nc in range(2, 5):
        fork(
            "bank" + str(nc),
            "storage",
            "add_part",
            f"{nc}x nominal C, 1/{nc} ESR",
            "inrush and precharge energy",
            caps=nc,
        )
    fork(
        "mount",
        "mechanics",
        "add_holes",
        "reserve four screw cylinders",
        "board clearance",
        fixture=[[4, 4], [118, 16], [4, 47], [118, 62]],
    )
    for j, (w, t, c, o, v) in enumerate(
        [
            (0.65, 0.105, 1, 1000, 4),
            (0.65, 0.105, 3.3, 100, 5),
            (0.8, 0.14, 2.2, 220, 4),
            (0.6, 0.175, 1, 100, 4),
            (0.65, 0.21, 0.47, 100, 1),
            (0.8, 0.21, 1.5, 220, 3),
        ]
    ):
        fork(
            f"feed{j}",
            "density",
            "change_stack_route_filter",
            f"straight section {3 / (w * t):.3f} A/mm2, excludes necks",
            "unconfirmed heavy copper spacing and assembly",
            **{
                k: x
                for k, x in dict(branch=w, weight=t, cin=c, cout=o, v=v).items()
                if x != BASE[k]
            },
        )
    save(P / "rules.json", rules)


def apply(prev, branch):
    def commit(s, t):
        return run(dict(op="repair", state=s, transaction=t, detail=True))["state"]

    state = commit(prev, branch["transaction"])
    assert state == branch["state"] and commit(state, branch["rollback"]) == prev
    return state


def audit(points, expected=None):
    x = run(
        dict(
            op="sample_audit",
            accuracy_a=R["sensor_accuracy_a"],
            expected=expected or len(points),
            points=points,
            detail=True,
        )
    )
    for t in points:
        if "budget_a" in t:
            assert abs(sum(t["budget_a"].values()) - t["phase_error_a"]) < 1e-9
    return x


def question(facts):
    r = dict(
        coverage=1,
        rise_k=R["rise_k"],
        internal=1,
        holes=4,
        density_a_mm2=R["density_a_mm2"],
    )
    f = [
        ("coverage", "sense", "observability", "min", "fraction"),
        ("rise_k", "input", "temperature", "max", "K"),
        ("internal", "aux", "source", "min", "count"),
        ("holes", "mount", "mechanics", "min", "count"),
        ("density_a_mm2", "power", "density", "max", "A/mm2"),
    ]
    return verify(
        {k: r[k] for k in facts},
        dict(metrics=facts),
        [binding(*x, "metrics", "/" + x[0]) for x in f if x[0] in facts],
    )


def select(path, options, axes):
    req = dict(op="compare_repairs", candidates=options, minimize=axes, detail=True)
    result = run(req)
    save(path, dict(request=req, result=result))
    return result["summary"]["selected"]


def scenarios():
    rules()
    original = read(O / "A/audit.json")
    s = BASE
    history = []
    for name, fact, axes in [
        (
            "B",
            dict(coverage=original["thick"]["combined"] / original["thick"]["total"]),
            ["miss", "simultaneous_miss", "worst_error"],
        ),
        ("C", dict(rise_k=original["heat_peak"]), ["rise", "span"]),
        ("E", dict(internal=0), None),
        ("mount", dict(holes=0), None),
    ]:
        req = proposal(s, question(fact))
        result = run(req)
        menu = {b["candidate"]: b for b in result["branches"]}
        options = []
        for k in menu:
            branch = apply(s, menu[k])
            b, ctrl = board(**branch)
            if name == "B":
                path = O / name / k
                v = read(path / "result.json")
                assert read(path / "request.json")["text"] == b.text()
                rows = list(samples(k, v))
                a = audit(rows, 108)
                save(path / "samples.json", a)
                w = a["summary"]
                options.append(
                    dict(
                        id=k,
                        verification=question(dict(coverage=w["combined"] / 108)),
                        metrics=dict(
                            miss=108 - w["combined"],
                            simultaneous_miss=36 - w["simultaneous"],
                            worst_error=w["worst_valid"] or 1e6,
                        ),
                    )
                )
            if name == "C":
                rows = [
                    read(O / name / k / str(h) / "history.json")[-1]
                    for h, _, _ in meshes
                ]
                assert all(x.get("converged") for x in rows)
                assert (
                    read(O / name / k / "system.json")["boards"][0]["text"] == b.text()
                )
                ts = [x["metrics"]["rise_k"] for x in rows]
                options.append(
                    dict(
                        id=k,
                        verification=question(dict(rise_k=max(ts))),
                        metrics=dict(rise=max(ts), span=max(ts) - min(ts)),
                    )
                )
        pick = (
            select(O / name / "rank.json", options, axes) if axes else next(iter(menu))
        )
        state = apply(s, menu[pick])
        print(name, pick, state, flush=True)
        history.append(dict(request=req, result=result, pick=pick))
        s = state
    rows = [
        read(O / "C" / s["entry"] / str(h) / "history.json")[-1] for h, _, _ in meshes
    ]
    req = proposal(
        s, question(dict(density_a_mm2=max(x["metrics"]["peak_a_mm2"] for x in rows)))
    )
    actual = run(req)
    save(O / "F/branches.json", dict(history=history, request=req, result=actual))
    return {x["candidate"]: apply(s, x) for x in actual["branches"]}


def solve(item):
    name, state = item
    d = O / "F/search" / name
    start = time.perf_counter()
    b, c = board(**state)
    s = assemble_pair(R, b, c)
    s["assembly"]["mounting_holes"] = state["fixture"]
    save(d / "system.json", s)
    erc = run(s, strict=False)
    save(d / "erc.json", erc)
    if not erc.get("ok"):
        print(name, erc.get("error"), flush=True)
        return
    q = convert(read(D / "graph-24-1/60.4/0/request.json"), b.text(), state["sense"])
    q["pss"]["initial"] = initial(read(O / "B" / state["sense"] / "result.json"))
    if not (d / "result.json").exists() or q != read(d / "request.json"):
        execute(q, d, True)
    v = read(d / "result.json")
    if not v.get("cycle", {}).get("ok"):
        return
    a = thermal(q, v, state["entry"], meshes[0], 30, 3, aux_losses(v))
    save(d / "initial-heat.json", a)
    r = run(a, strict=False)
    save(d / "cold.json", r)
    if not r.get("ok"):
        print(name, r.get("error"), flush=True)
        return
    w = audit(list(samples(name, v)), 108)["summary"]
    stats = r["results"][0]["metrics"]
    z = dict(
        coverage=w["combined"] / 108,
        rise_k=stats["rise_k"],
        density_a_mm2=stats["peak_a_mm2"],
    )
    print(name, z, flush=True)
    return dict(
        id=name,
        verification=question(z),
        metrics=dict(
            missed=108 - w["combined"],
            density=z["density_a_mm2"],
            rise=z["rise_k"],
            loss=stats["heat_w"],
        ),
        s=time.perf_counter() - start,
    )


def aux_losses(v):
    i = -v["cycle"]["ledger"]["branches"]["drive_supply"]["mean_a"] + 0.003
    return dict(
        PS5=0.1775 * 5 * (1 / 0.88 - 1) + 0.048,
        PS12=(i + 0.01) * 12 * (1 / 0.90 - 1) + 0.048,
        REG=i * 2 + 0.12,
    )


def screen():
    choices = scenarios()
    with ThreadPoolExecutor(6) as pool:
        options = list(filter(None, pool.map(solve, choices.items())))
    k = select(O / "F/rank.json", options, ["missed", "density", "rise", "loss"])
    save(O / "F/choice.json", dict(id=k, state=choices[k]))


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
