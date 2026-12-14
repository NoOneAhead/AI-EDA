"""Hard gates first, expose infeasible sets separately from review preferences."""

from cycles_027 import *


def summarize(d):
    z = read(d / "history.json")
    a = z[-1]
    p = d / str(len(z) - 1)
    if not a.get("converged"):
        return dict(
            path=d.as_posix(),
            pass_power=False,
            block=a.get("failure", "thermal iteration limit"),
            pass_system=False,
        )
    v = read(p / "result.json")
    t = a["metrics"]
    peak = max(max(x["peaks_v"]) for x in z)
    fs = v["sampling"]["filters"][0]
    all_points = [p for j in fs["tests"] for p in j["schedule"]["points"]]
    hits = sum(p["valid"] for p in all_points)
    loss = v["cycle"]["ledger"]["heat_w"] - sum(
        v["cycle"]["ledger"]["branches"][f"{i}load_r"]["w"] for i in range(3)
    )
    criteria = dict(
        period=v["cycle"]["ok"],
        gate=max(v["gates_v"]) < 15,
        volts=peak <= 58,
        drop=t["max_drop_v"] <= 0.05,
        thermal=t["rise_k"] <= read(P / "requirements.json")["rise_k"],
    )
    return dict(
        path=d.as_posix(),
        gate_ohm=float(d.name),
        pass_power=all(criteria.values()),
        checks=criteria,
        pass_system=False,
        valid=hits,
        required=len(all_points),
        peak_v=peak,
        final_v=max(v["peaks_v"]),
        margin_v=58 - peak,
        loss_w=loss,
        rise_k=t["rise_k"],
        drop_v=t["max_drop_v"],
        revision=v["revision"],
    )


def execute():
    results = {
        name: [summarize(d) for d in sorted((O / f"E/{name}").glob("*")) if d.is_dir()]
        for name in ["trials", "long", "mid"]
    }
    axes = ["peak_v", "loss_w", "rise_k", "drop_v"]
    for name, entries in results.items():
        for a in entries:
            a["pareto"] = a["pass_power"] and not any(
                b["pass_power"]
                and all(b[k] <= a[k] for k in axes)
                and any(b[k] < a[k] for k in axes)
                for b in entries
            )
    winner = min(
        [x for x in results["mid"] if x["pareto"]],
        key=lambda x: (x["peak_v"], x["loss_w"]),
    )
    save(
        O / "E/optimization.json",
        dict(
            by_boundary=results,
            axes=axes,
            eligible_systems=[],
            review_candidate=winner,
            reason="Per-boundary constraints across the full thermal iteration history. Prefer voltage margin then loss among 265 ns survivors. Sampling, faults, component, mechanical and safety approval remain separate hard blocks.",
        ),
    )
    save(O / "E/selected.json", winner)
    b = read(O / "B/snubber.json")
    dpt = read(O / "B/dpt.json")
    assert len(dpt) == 16
    x = {i: max(a["pss_w"] for a in b if a["id"] == i) for i in (7, 27)}
    save(
        O / "B/decision.json",
        dict(
            dpt_ok=sum(t["ok"] for t in dpt),
            worst_w=x,
            reduction=1 - x[27] / x[7],
            proposed=27 if all(t["ok"] for t in dpt) and x[27] < x[7] else None,
            production_qualified=False,
        ),
    )
    print(winner)


if __name__ == "__main__":
    execute()
