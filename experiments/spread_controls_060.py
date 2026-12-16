"""Real budget-cut, invalid-request and obsolete-matrix tests for thermal_spread."""

from common_024 import read
from fit_fab_057 import digest
from thermal_gate_055 import need
from offset_cam_060 import same
from spread_graph_060 import inspect
from spread_replay_060 import evaluate


def budgets(work, execute):
    first = work / "spread/parent"
    q = read(first / "request.json")
    trace = read(first / "answer.json")["trace"]
    p = q["pitches_um"][0]
    tests = [
        ("empty", dict(pitches_um=[]), "ascending distinct"),
        ("duplicate", dict(pitches_um=[p, p]), "ascending distinct"),
        (
            "out_of_order",
            dict(pitches_um=list(reversed(q["pitches_um"]))),
            "ascending distinct",
        ),
        ("too_many", dict(evaluations=13), "bounded budget"),
        ("override", dict(answer=True), "unknown field"),
        ("wrong_first", dict(pitches_um=q["pitches_um"][1:]), "first slice pitch"),
    ]
    rejected = {}
    for name, change, reason in tests:
        v, _ = evaluate(execute, work / "limits" / name, dict(q, **change))
        need(
            v.get("status") == "error"
            and v["code"] in ("E_HDI", "E_HDI_INPUT")
            and reason in v["error"]
            and "routes" not in v,
            "accepted invalid thermal request",
        )
        rejected[name] = v["code"]
    a, proof = evaluate(execute, work / "limits/once", dict(q, evaluations=1))
    expected = [{k: x for k, x in trace[0].items() if k != "attempts"}]
    ok = trace[0]["ok"]
    need(
        same(a["trace"], expected)
        and a["budget"] == a["evaluations"] == 1
        and a["changes"] == 0
        and a["final_checked"] == int(ok)
        and a["initial"] == a["final"] == digest(q["routes"])
        and same(a["routes"], q["routes"])
        and a["ok"] is a["qualified"] is a["adopted"] is False
        and a["status"] == "evaluation_limit",
        "short run reused a later solve",
    )
    return dict(rejected=rejected, single=proof, unchanged_route=a["final"])


def previous(work, study):
    evidence = []
    for r in study:
        who = r["candidate"]
        if who is None or not r["review"]["complete"] or not r["review"]["changes"]:
            continue
        for name in ("500", "400"):
            old = work / "sensitivity" / f"{who}-{name}"
            final = work / "spread" / str(who) / "sensitivity" / name
            fresh, prior = (read(d / "request.json") for d in (final, old))
            need(
                fresh["routes"] != prior["routes"]
                and same(dict(fresh, routes=prior["routes"]), prior),
                "obsolete matrix negative control must differ only in route",
            )
            original = read(old / "answer.json")
            inspect(prior, original)
            try:
                inspect(fresh, original)
            except ValueError as problem:
                evidence.append(
                    dict(
                        candidate=who,
                        pitch=int(name),
                        old=digest(prior["routes"]),
                        new=digest(fresh["routes"]),
                        obsolete_matrix=digest(original["conductors"]),
                        reason=str(problem),
                    )
                )
            else:
                raise ValueError("old matrix accepted for altered supply geometry")
    return evidence


def fraud_controls(doc, query, step):
    """Changing the conductor and its digest together must still fail."""
    from copy import deepcopy
    from spread_change_060 import verify

    bad = []

    def reject(tag, change):
        attempt = deepcopy(step)
        last = attempt["attempts"][-1]
        change(last)
        edits = {r["net"]: r for r in last["changed"]}
        last["after"] = digest([edits.get(r["net"], r) for r in query["routes"]])
        try:
            verify(doc, query, attempt)
        except ValueError as exc:
            need("E_SPREAD_CHANGE" in str(exc), "unrelated witness failure")
            bad.append(tag)
            return
        raise ValueError("resealed false edit accepted " + tag)

    def shift(last):
        last["changed"][-1]["lines"][0][0][0] += doc["board"]["grid"]

    reject("endpoint_and_new_digest", shift)
    a = step["attempts"][-1]
    if a["option"] == 1:

        def narrow(last):
            note = last["change"]
            j = next(
                i
                for i, ((k, w), suggested) in enumerate(
                    zip(note["original"], note["width_um"], strict=True)
                )
                if suggested > w
            )
            k = note["original"][j][0]
            note["width_um"][j] -= 2
            last["changed"][0]["width_um"][str(k)] = note["width_um"][j]

        reject("narrow_and_new_digest", narrow)
    return bad


def slit_controls():
    import shapely as sh
    from spread_change_060 import strip

    a = sh.LineString([(0, 0), (0, 1000)])
    b = sh.LineString([(200, 0), (200, 1000)])
    strip(a, 50, b, 50, [sh.box(50, 0, 150, 1000)])
    rejected = []
    for label, fill in [
        ("interior", [sh.box(50, 0, 150, 499), sh.box(50, 501, 150, 1000)]),
        ("end", [sh.box(50, 0, 150, 970)]),
    ]:
        try:
            strip(a, 50, b, 50, fill)
        except ValueError as exc:
            need("E_SPREAD_CHANGE" in str(exc), "unexpected slot failure")
            rejected.append(label)
        else:
            raise ValueError("uncovered same-net gap")
    return rejected
