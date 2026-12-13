"""Price locked BOMs, then search isolated alternatives under the unchanged intent."""

from decimal import Decimal as D
from pathlib import Path
from io_supply import check, load, save, engine, tables, digest
from workflow import plan, snapshot, summary, transaction, money


def compare(old, new, parts):
    a, b = old["trace"], new["trace"]
    refs = sorted(set(a["parts"]) | set(b["parts"]))
    edits = []
    for ref in refs:
        x, y = [v["parts"].get(ref, {}).get("mpn") for v in (a, b)]
        if x == y:
            continue
        u, v = [parts.get(id, {}) for id in (x, y)]
        edits.append(
            dict(
                ref=ref,
                before=x,
                after=y,
                package=[u.get("package"), v.get("package")],
                pins=[u.get("pins"), v.get("pins")],
                parameters=[u.get("attributes"), v.get("attributes")],
                grade=[u.get("grade"), v.get("grade")],
            )
        )
    changed = {e["ref"] for e in edits}
    nets = {
        k: [a["nets"].get(k), b["nets"].get(k)]
        for k in sorted(set(a["nets"]) | set(b["nets"]))
        if a["nets"].get(k) != b["nets"].get(k)
        or any(i.split(".")[0] in changed for i in b["nets"].get(k, []))
    }
    return edits, nets


def front(rows):
    valid = [r for r in rows if r.get("accepted")]
    if not valid:
        return [], {}
    keys = [
        k for k in valid[0]["goals"] if all(r["goals"][k] is not None for r in valid)
    ]

    def loss(r, key):
        return D(str(r["goals"][key])) * (-1 if key in ("margin", "inventory") else 1)

    def better(a, b):
        return all(loss(a, k) <= loss(b, k) for k in keys) and any(
            loss(a, k) < loss(b, k) for k in keys
        )

    pareto = [r for r in valid if not any(better(v, r) for v in valid)]

    def best(k):
        return min(pareto, key=lambda r: (loss(r, k), loss(r, "cash")))["id"]

    winners = {k: best(k) for k in keys}

    def distance(r):
        scores = []
        for k in keys:
            values = [loss(s, k) for s in pareto]
            if min(values) < max(values):
                scores.append((loss(r, k) - min(values)) / (max(values) - min(values)))
        return sum(scores)

    winners["balanced"] = min(pareto, key=distance)["id"]
    return [r["id"] for r in pareto], winners


def explore(exe, q):
    folder = Path(q["base"])
    check(
        engine(exe, "designcheck", folder)["status"] == "verified", "base not verified"
    )
    old = load(folder / "search.json")["candidates"][0]
    source = folder / "source.intent"
    sealed = snapshot(q["snapshot"])
    check(q.get("expected", sealed["sha256"]) == sealed["sha256"], "snapshot pin")
    data = sealed["data"]
    parts = data["catalog"]
    sourcing = dict(
        snapshot=sealed, boards=q["boards"], as_of=q["as_of"], policy=q["policy"]
    )

    def price(path, policy):
        return plan(
            exe,
            dict(
                snapshot=sealed,
                as_of=q["as_of"],
                policy=policy,
                projects=[dict(folder=path, name="PCB", quantity=q["boards"])],
                rules=q.get("rules"),
            ),
        )["result"]

    initial = price(folder / old["id"], q["policy"])
    baseline = initial["cost"]
    paths = q.get("branches", [dict(objective=q["policy"].get("objective", "cash"))])
    check(0 < len(paths) <= 32, "branch count")
    tried = []
    with transaction(q["out"]) as out:
        save(out / "snapshot.json", sealed)
        save(out / "original.json", initial)
        for i, branch in enumerate(paths):
            policy = q["policy"] | dict(objective=branch.get("objective", "cash"))
            policy["blocked"] = sorted(
                set(policy.get("blocked", [])) | set(branch.get("exclude", []))
            )
            query = dict(
                catalog="qualified",
                corners=True,
                budget=q.get("budget", dict(parameters=5000000, candidates=1, beam=6)),
                sourcing=sourcing | dict(policy=policy),
            )
            if branch.get("reference"):
                query.update(reference=branch["reference"])
            path = out / str(i)
            entry = dict(branch=i, strategy=branch, accepted=False)
            tried.append(entry)
            if branch.get("keep"):
                check(set(branch) == {"keep"}, "keep accepts original policy only")
                if not baseline:
                    entry.update(status="blocked")
                    continue
                report = engine(exe, "designcheck", folder)
                check(
                    report["status"] == "verified"
                    and engine(exe, "verify", folder / old["id"])["status"] == "pass",
                    "preserved design checks",
                )
                m = old["metrics"]
                reasons = []
                if q.get("saving_ppm", 0) > 0:
                    reasons.append("savings")
                if (
                    q.get("min_margin") is not None
                    and m.get("margin", -1) < q["min_margin"]
                ):
                    reasons.append("margin")
                if q.get("max_production") is not None and (
                    not initial.get("production_cash")
                    or D(initial["production_cash"]) > D(q["max_production"])
                ):
                    reasons.append("production")
                entry.update(
                    status="preserved",
                    id=old["id"],
                    replay=report,
                    accepted=not reasons,
                    unmet=reasons,
                    edits=[],
                    nets={},
                    cash_delta="0.000000",
                    risk_delta=0,
                    goals=dict(
                        cash=baseline["cash"],
                        production=initial.get("production_cash"),
                        material=baseline["material_cost"],
                        inventory=initial["coverage"]["used"],
                        risk=baseline["risk_score"],
                        vendors=baseline["suppliers"],
                        changes=0,
                        **{k: m.get(k) for k in ("margin", "power", "area", "bom")},
                    ),
                )
                continue
            try:
                report = engine(exe, "generate", source, "-", "--out", path, body=query)
            except ValueError as e:
                if "E_" not in str(e):
                    raise
                entry.update(error=str(e), status="generation_error")
                continue
            state = engine(exe, "designcheck", path)
            check(state["status"] == "verified", "design replay failed")
            check(
                source.read_bytes() == (path / "source.intent").read_bytes(),
                "intent drift",
            )
            entry.update(status=report["status"], replay=state)
            if report["status"] != "feasible":
                continue
            new = load(path / "search.json")["candidates"][0]
            name = new["id"]
            board = path / name
            m = new["metrics"]
            check(
                name == report["best"]
                and new["status"] == "feasible"
                and m.get("corner_misses", 0) == 0,
                "hard check",
            )
            check(engine(exe, "verify", board)["status"] == "pass", "CAM verification")
            actual = price(board, policy)
            expected = new["trace"]["sourcing"]
            for k in ("orders", "snapshot", "cost", "coverage", "status"):
                check(actual[k] == expected[k], "exported BOM mismatch " + k)
            save(out / (str(i) + "-cost.json"), actual)
            edits, nets = compare(old, new, parts)
            cost = actual["cost"]

            def poses(p):
                return {r["Ref"]: r for r in tables(p / "placement.csv")}

            a, b = poses(folder / old["id"]), poses(board)
            cash_delta = (
                money(D(cost["cash"]) - D(baseline["cash"])) if baseline else None
            )
            reasons = []
            if edits and q.get("allow_substitution") is False:
                reasons.append("part changes prohibited")
            if (
                q.get("min_margin") is not None
                and m.get("margin", -1) < q["min_margin"]
            ):
                reasons.append("margin")
            if q.get("saving_ppm") is not None:
                threshold = q["saving_ppm"]
                check(
                    type(threshold) == int and 0 <= threshold <= 1000000,
                    "invalid savings target",
                )
                if not baseline or D(cost["cash"]) * 1000000 > D(baseline["cash"]) * (
                    1000000 - threshold
                ):
                    reasons.append("savings")
            if q.get("max_production") is not None and (
                not actual.get("production_cash")
                or D(actual["production_cash"]) > D(q["max_production"])
            ):
                reasons.append("production")
            entry.update(
                id=name,
                accepted=not reasons,
                unmet=reasons,
                edits=edits,
                nets=nets,
                topology=[old["topology"], new["topology"]],
                pose_changes=sorted(
                    k for k in a.keys() | b.keys() if a.get(k) != b.get(k)
                ),
                delta={
                    k: m[k] - old["metrics"][k]
                    for k in (
                        "length",
                        "vias",
                        "area",
                        "power",
                        "margin",
                        "gain",
                        "bias_v",
                        "cutoff_hz",
                    )
                    if isinstance(m.get(k), (int, float))
                    and isinstance(old["metrics"].get(k), (int, float))
                },
                cash_delta=cash_delta,
                risk_delta=cost["risk_score"] - baseline["risk_score"]
                if baseline
                else None,
                goals=dict(
                    cash=cost["cash"],
                    production=actual.get("production_cash"),
                    material=cost["material_cost"],
                    inventory=actual["coverage"]["used"],
                    risk=cost["risk_score"],
                    vendors=cost["suppliers"],
                    changes=len(edits),
                    **{k: m.get(k) for k in ("margin", "power", "area", "bom")},
                ),
                unmodeled=new["unmodeled"],
            )
        ids, picks = front(tried)
        report = dict(
            base=old["id"],
            intent=digest(load(source)),
            snapshot=sealed["sha256"],
            boards=q["boards"],
            as_of=q["as_of"],
            policy=q["policy"],
            pareto=ids,
            winners=picks,
            attempts=tried,
            original=summary(initial),
            scope="candidate only, bounded search, nominal and declared corners, no additional stress or commercial approval",
        )
        save(out / "comparison.json", report)
    if q.get("detail"):
        return report
    return dict(
        base=old["id"],
        snapshot=sealed["sha256"],
        candidates=len(ids),
        winners=picks,
        shortages=initial["shortages"][:4],
        status="review" if ids else "no_verified_alternative",
        scope=report["scope"],
    )
