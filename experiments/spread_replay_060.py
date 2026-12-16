"""Replay every heat-triggered route change and its cold slice checks."""

from copy import deepcopy
from math import isclose

from common_024 import enc, read, run, save, sha
from fit_fab_057 import digest
from thermal_gate_055 import GRIDS, need, number
from thermal_corner_053 import bind
from control_sweep_060 import verify_heat
from offset_cam_060 import proposal, same
from spread_change_060 import verify


def request(doc, cases, h=6):
    pressure = max(
        (item["conditions"] for item in cases), key=lambda s: sum(s["watts"].values())
    )
    pitches = sorted({p for p, m in GRIDS if m == "slices"})
    return dict(
        op="thermal_spread",
        board=doc["board"],
        routes=doc["routes"],
        bypass=doc["bypass"],
        pitches_um=pitches,
        evaluations=8,
        detail=True,
        conditions=dict(
            pressure,
            pitch_um=pitches[0],
            heat_model="slices",
            plane_refinement=1,
            h_w_m2k=h,
        ),
    )


def evaluate(exe, folder, q):
    req, ans = folder / "request.json", folder / "answer.json"
    if exe is not None:
        need(not req.exists() and not ans.exists(), "reused study files")
        save(req, q)
        save(ans, run(q, strict=False, exe=exe))
    need(req.read_bytes() == enc(q) + b"\n", "altered request")
    return read(ans), dict(request=sha(req), answer=sha(ans))


def replay(doc, q, v, check, *, witness=verify):
    """Reset pitch coverage on every accepted edit. Require fresh solver evidence."""
    fields = set(
        "adopted board budget changes evaluations final final_checked initial measured ok production qualified routes scope status trace".split()
    )
    need(
        set(v) == fields
        and v["scope"]
        == "Conditional slice model only. Pending independent CAM, assembly, terminal bounds, model and convergence review.",
        "missing or contradictory scope",
    )
    trace = v["trace"]
    need(type(trace) is list, "trace shape")
    pitches = q["pitches_um"]
    runs = q["routes"]
    need(
        v["initial"] == digest(runs) == digest(doc["routes"])
        and v["board"] == doc["key"]
        and same(q["board"], doc["board"])
        and same(q["bypass"], doc["bypass"])
        and v["adopted"] is v["qualified"] is v["production"] is v["measured"] is False
        and type(v["evaluations"]) is type(v["budget"]) is int
        and 0 < len(trace) == v["evaluations"] <= v["budget"] == q["evaluations"],
        "spread input or budget",
    )
    rev = 0
    covered = []
    builds = [digest(runs)]
    results = []
    for i, step in enumerate(trace):
        required = set(
            "balance_w copper hotspot margin_k ok pitch_um revision rise_k".split()
        )
        need(
            type(step) is dict
            and required <= set(step) <= required | {"attempts"}
            and type(step["hotspot"]) is list
            and len(step["hotspot"]) == 3,
            "contradictory step",
        )
        need(
            type(step["revision"]) is int
            and step["revision"] == rev
            and step["copper"] == builds[-1]
            and len(covered) < len(pitches)
            and step["pitch_um"] == pitches[len(covered)],
            "stale copper or pitch",
        )
        pitch = step["pitch_um"]
        c = dict(q["conditions"], pitch_um=pitch)
        query = bind(
            dict(
                op="rail_audit",
                board=doc["board"],
                routes=runs,
                conditions=c,
                detail=True,
            )
        )
        row, evidence = check(i, query)
        need(
            row["ok"] is step["ok"]
            and same(row["hotspot"][:2], step["hotspot"][:2])
            and all(
                isclose(number(a), number(b), abs_tol=eps, rel_tol=1e-10)
                for a, b, eps in [
                    (row["rise_k"], step["rise_k"], 1e-6),
                    (row["margin_k"], step["margin_k"], 1e-6),
                    (step["hotspot"][2], c["ambient_c"] + row["rise_k"], 1e-6),
                    (evidence["balance"], step["balance_w"], 1e-9),
                ]
            ),
            "native and independently solved slice disagree",
        )
        results.append(dict(revision=rev, copper=builds[-1], **row, **evidence))
        if row["ok"]:
            need("attempts" not in step, "changed passing board")
            covered.append(results[-1])
            continue
        eligible = (
            row["margin_k"] < 0
            and step["hotspot"][1] == 1
            and rev < 2
            and i + 1 < v["budget"]
        )
        attempts = step.get("attempts", [])
        need(
            ("attempts" in step) is eligible
            and type(attempts) is list
            and bool(attempts) is eligible,
            "missing or extra attempts",
        )
        need(
            len(attempts) <= 4
            and all(
                type(a["option"]) is int
                and a["option"] == k
                and a["before"] == builds[-1]
                for k, a in enumerate(attempts)
            )
            and all(
                t.get("rejected") and "after" not in t and "changed" not in t
                for t in attempts[:-1]
            ),
            "attempt order",
        )
        if eligible:
            witness(doc, query, step)
        if not attempts or "rejected" in attempts[-1]:
            need(
                i + 1 == len(trace)
                and (not eligible or len(attempts) == 4)
                and all(
                    type(a.get("rejected")) is str and a["rejected"] for a in attempts
                )
                and all("changed" not in a and "after" not in a for a in attempts),
                "continued rejected branch",
            )
            break
        chosen = attempts[-1]
        need(
            row["margin_k"] < 0
            and step["hotspot"][1] == 1
            and rev < 2
            and i + 1 < len(trace)
            and chosen["slots"]["admissible"] is True
            and chosen["slots"]["issues"] == [],
            "unverified thermal edit",
        )
        delta = {r["net"]: r for r in chosen["changed"]}
        need(
            len(delta) == len(chosen["changed"]) > 0
            and set(delta) == set(chosen["slots"]["nets"]),
            "incomplete delta",
        )
        after = [delta.get(run["net"], run) for run in runs]
        _, changed = proposal(dict(doc, routes=runs), doc, dict(query, routes=after))
        need(
            set(changed) == set(delta)
            and digest(after) == chosen["after"]
            and chosen["after"] not in builds,
            "disconnected change history",
        )
        builds.append(chosen["after"])
        rev += 1
        runs = after
        covered.clear()
    ok = len(covered) == len(pitches)
    need(
        same(runs, v["routes"])
        and builds[-1] == v["final"]
        and type(v["changes"]) is type(v["final_checked"]) is int
        and rev == v["changes"]
        and len(covered) == v["final_checked"]
        and v["ok"] is ok,
        "unearned spread coverage",
    )
    expected = (
        ("candidate_requires_review" if rev else "unchanged")
        if ok
        else (
            "evaluation_limit"
            if len(trace) == v["budget"]
            else ("no_legal_change" if "attempts" in trace[-1] else "unresolved")
        )
    )
    need(v["status"] == expected, "wrong stop reason")
    return dict(
        status=expected,
        history=builds,
        complete=ok,
        checked=len(covered),
        changes=rev,
        results=results,
        worst_rise_k=max(r["rise_k"] for r in covered) if ok else None,
    )


def confirm(doc, q, v, where, execute):
    cache = []

    def cold(i, query):
        answer, proof = evaluate(execute, where / str(i), query)
        row = verify_heat(query, answer, doc["key"], None)
        cache.append((digest(query), row, dict(proof, balance=answer["balance_w"])))
        return cache[-1][1:]

    verified = set()

    def witness(source, query, step):
        key = digest([source["board"], source["bypass"], query, step])
        if key not in verified:
            verify(source, query, step)
            verified.add(key)

    report = replay(doc, q, v, cold, witness=witness)

    def lookup(i, query):
        need(i < len(cache) and digest(query) == cache[i][0], "unbound step")
        return cache[i][1:]

    def rejects(name, edit):
        trial = deepcopy(v)
        edit(trial)
        try:
            replay(doc, q, trial, lookup, witness=witness)
        except ValueError:
            return name
        raise ValueError("survived spread mutation " + name)

    negative = [
        rejects("budget", lambda a: a.update(budget=a["budget"] + 1)),
        rejects("false_scope", lambda a: a.update(scope="certified")),
        rejects("false_production", lambda a: a.update(certification=True)),
        rejects("false_step", lambda a: a["trace"][-1].update(adopted=True)),
        rejects("adoption", lambda a: a.update(adopted=True)),
        rejects("stale_copper", lambda a: a["trace"][-1].update(copper="")),
        rejects("forged_peak", lambda a: a["trace"][0].update(rise_k=0.0)),
        rejects("early_pass", lambda a: a.update(final_checked=a["final_checked"] + 1)),
        rejects("missing_slice", lambda a: a["trace"].pop()),
        rejects("false_stop", lambda a: a.update(status="pass")),
        rejects("lost_control", lambda a: a["routes"].pop()),
    ]
    if report["changes"]:
        n = next(
            i
            for i, row in enumerate(v["trace"])
            if any("after" in t for t in row.get("attempts", []))
        )
        negative.extend(
            [
                rejects(
                    "wrong_edit",
                    lambda a: a["trace"][n]["attempts"][-1].update(after=""),
                ),
                rejects(
                    "stale_revision",
                    lambda a: a["trace"][n + 1].update(
                        revision=a["trace"][n]["revision"]
                    ),
                ),
                rejects("mixed_revision", lambda a: a.update(routes=q["routes"])),
                rejects(
                    "omitted_change",
                    lambda a: a["trace"][n]["attempts"][-1]["changed"].pop(),
                ),
            ]
        )

        def stop(a, status):
            step = a["trace"][n]
            if status == "unresolved":
                step.pop("attempts")
            else:
                step["attempts"] = []
            a.update(
                trace=a["trace"][: n + 1],
                evaluations=n + 1,
                status=status,
                changes=0,
                final=digest(q["routes"]),
                routes=q["routes"],
                final_checked=n,
                ok=False,
            )

        negative.extend(
            [
                rejects(
                    "option_bool",
                    lambda a: a["trace"][n]["attempts"][0].update(option=False),
                ),
                rejects(
                    "missing_corner",
                    lambda a: a["trace"][n]["attempts"][-1].pop("change"),
                ),
                rejects(
                    "slot_budget",
                    lambda a: a["trace"][n]["attempts"][-1]["slots"].update(pairs=-1),
                ),
                rejects(
                    "slot_acceptance",
                    lambda a: a["trace"][n]["attempts"][-1]["slots"].update(
                        qualified=True
                    ),
                ),
                rejects("premature_stop", lambda a: stop(a, "unresolved")),
                rejects("empty_search", lambda a: stop(a, "no_legal_change")),
            ]
        )
        for k, step in enumerate(v["trace"]):
            if len(step.get("attempts", [])) < 2 or "after" not in step["attempts"][-1]:
                continue

            def skip(a, pos=k):
                rows = a["trace"][pos]["attempts"]
                rows.pop(0)
                for i, trial in enumerate(rows):
                    trial["option"] = i

            negative.extend(
                [
                    rejects(f"deleted_loss_{k}", skip),
                    rejects(
                        f"loss_reason_{k}",
                        lambda a, j=k: a["trace"][j]["attempts"][0].update(
                            rejected="budget"
                        ),
                    ),
                    rejects(
                        f"fabricated_land_{k}",
                        lambda a, j=k: a["trace"][j]["attempts"][-1]["change"].update(
                            land="MISSING"
                        ),
                    ),
                    rejects(
                        f"replacement_width_{k}",
                        lambda a, j=k: a["trace"][j]["attempts"][-1]["change"].update(
                            width_um=[0]
                        ),
                    ),
                ]
            )
    from spread_controls_060 import fraud_controls

    for k, step in enumerate(v["trace"]):
        if any("changed" in a for a in step.get("attempts", [])):
            query = read(where / str(k) / "request.json")
            need(digest(query) == cache[k][0], "unexpected stored trial")
            negative.extend(f"{tag}_{k}" for tag in fraud_controls(doc, query, step))
    return dict(report, rejected=negative)
