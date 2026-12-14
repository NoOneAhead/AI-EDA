"""Synthetic, unqualified cases, all site nets terminate at real exposed pads."""

from concurrent.futures import ThreadPoolExecutor
from library_022 import pkg, land, write
from boards_022 import board, part, EX
from run_022 import invoke, OUT22


def array(side, kind):
    sites = []
    for y in range(side):
        for x in range(side):
            k = "ABCDEFGHJKLMNPRTUVWY"[y] + str(x + 1)
            missing = kind == "missing" and 2 < x < side - 3 and 2 < y < side - 3
            jitter = 50 if kind == "irregular" and (x + y) % 3 == 0 else 0
            sites.append(
                [
                    k,
                    "absent" if missing else k,
                    "missing" if missing else "signal",
                    [(2 * x - side + 1) * 400 + jitter, (side - 1 - 2 * y) * 400],
                    "a",
                ]
            )
    return pkg(
        "BGA",
        side * 800,
        side * 800,
        1300,
        {"a": land(400)},
        sites,
        {"synthetic": True},
    )


def stress(case):
    name, n, budget = case
    side = int(name) if name.isdigit() else 8 if name == "dual" else 12
    d = board(56000, 36000, n, [], False)
    d.update(strategy="peripheral", budget=budget)
    for i, x in enumerate([15000, 41000] if name == "dual" else [28000]):
        fp = array(side, name)
        bind = {k: f"S{i}_{k}" for k, _, r, _, _ in fp["sites"] if r == "signal"}
        part(d, f"U{i + 1}", f"ART_{name}", x, 18000, bind, fp)
        d["probes"].extend(bind.values())
    summary, perf = invoke(dict(op="solve", board=d))
    assert "nets" in summary, summary
    print(
        name,
        n,
        summary["connected"],
        summary["nets"],
        round(perf["elapsed_ms"]),
        flush=True,
    )
    return dict(search_budget=budget, type=name, layers=n, summary=summary, perf=perf)


if __name__ == "__main__":
    plan = dict(
        arrays=["8", "12", "16", "20", "missing", "irregular", "dual"],
        layers=[4, 6, 8, 10, 12],
        budget_per_search=[1200, 20000],
        signals="one physical probe per site, no planes",
    )
    write(EX / "D.json", plan)
    with ThreadPoolExecutor(3) as pool:
        rows = []
        for v in pool.map(
            stress,
            [
                (a, n, b)
                for b in plan["budget_per_search"]
                for a in plan["arrays"]
                for n in plan["layers"]
            ],
        ):
            rows.append(v)
            write(OUT22 / "stress.json", rows)
