"""Same-subject copper study, independent of main-board acceptance credit."""

from common_024 import read, save, sha
from thermal_gate_055 import need
from thermal_corner_053 import bind
from fit_fab_057 import digest
import offset_cam_060 as mask
import spread_replay_060 as replay
import control_sweep_060 as sweep
import candidate_guard_060 as fixed
from controller_060 import fit


def checks(key, board, routes, conditions, domains):
    shared = dict(board=board, routes=routes, detail=True)
    for p in (500, 400):
        yield (
            str(p),
            key,
            dict(
                op="rail_envelope",
                **shared,
                domains=domains,
                copper_c=75.0,
                max_drop_fraction=0.015,
                pitch_um=p,
                plane_refinement=4,
                polar_sheet=True,
                matrices=True,
            ),
        )
    for mode in ("refined", "wall"):
        c = dict(conditions, heat_model="refined")
        if mode == "wall":
            c.update(face_copper=True, wall_anchor=True)
        yield mode, key, bind(dict(op="rail_audit", **shared, conditions=c))


def comparison(folder, queries, execute):
    if execute is not None:
        for name, _, q in queries:
            replay.evaluate(execute, folder / "sensitivity" / name, q)
    return sweep.validate_requests(folder, queries)["rows"]


def screen(pkg, work, index, engine, execute):
    source = read(pkg / "source.json")
    doc, cases = fit(work, source, index)
    name = "parent" if index is None else str(index)
    branch = None if index is None else work / "branches" / name
    folder = work / "spread" / name
    need(execute is None or sha(execute) == engine, "different thermal tool")
    q = replay.request(doc, cases)
    v, fingerprint = replay.evaluate(execute, folder, q)
    history = replay.confirm(doc, q, v, folder / "trace", execute)
    result = dict(
        fingerprint=fingerprint,
        review=history,
        board=doc["key"],
        candidate=index,
        source=sha(pkg / "source.json"),
        adopted=False,
        qualified=False,
        measured=False,
        scope="Engineering branch. Convection sensitivity with declared stress loads only. No load certification, error bound or final-board acceptance.",
    )
    if not history["changes"] or not history["complete"]:
        return dict(result, holds=[history["status"]])
    runs = v["routes"]
    key = digest(runs)
    selected = dict(
        op="rail_audit",
        board=doc["board"],
        routes=runs,
        conditions=q["conditions"],
        detail=True,
    )
    import thermal_spread_060 as linear

    pairs = []
    for n, row in enumerate(history["results"]):
        if row["copper"] != key:
            continue
        location = folder / "trace" / str(n)
        req, ans = location / "request.json", location / "answer.json"
        need(
            row["request"] == sha(req) and row["answer"] == sha(ans),
            "different final heat evidence",
        )
        pairs.append((read(req), read(ans)))
    subject = dict(board=doc["board"], routes=runs, key=doc["key"])
    seal = linear.inputs(subject, pairs)
    result["grid"] = linear.spread(subject, pairs, expected=seal)
    result["linear_rejections"] = linear.controls(subject, pairs, expected=seal)
    artifact = folder / "manufacture"
    check = mask.review(pkg, branch, selected, artifact, engine, execute=execute)
    need(
        key == check["route_sha256"] == history["history"][-1],
        "changed copper during export",
    )
    if execute is not None:
        save(folder / "fabrication.json", check)
    need(
        mask.same(read(folder / "fabrication.json"), check),
        "spread manufacturing replay",
    )
    result["manufacturing"] = mask.row(check)
    result["cam_controls"] = mask.controls(pkg, branch, selected, artifact)
    if branch is None:
        root = pkg.parents[2]
        fixed_grids = [read(root / str(p) / "request.json") for p in (500, 400)]
        domains = fixed_grids[0]["domains"]
        need(
            all(
                f["domains"] == domains
                and f["board"] == doc["board"]
                and f["routes"] == doc["routes"]
                for f in fixed_grids
            ),
            "wrong initial rail inputs",
        )
    else:
        domains = read(branch / "pressure.json")["assumptions"]["stress_domains"]
    more = comparison(
        folder,
        list(checks(doc["key"], doc["board"], runs, q["conditions"], domains)),
        execute,
    )
    result["sensitivity"] = more
    rows = []
    for i, case in enumerate(cases):
        query = bind(dict(selected, conditions=case["conditions"]))
        answer, proof = replay.evaluate(execute, folder / "loads" / str(i), query)
        sample = fixed.pressure(query, answer, doc["key"])
        rows.append(dict(case=case["id"], **proof, **sample))
    result["declared"] = rows
    peak = [r["rise_k"] for r in history["results"] if r["copper"] == key]
    peak.extend(r["rise_k"] for r in more if "rise_k" in r)
    # This spread is an observed model difference only. Even a small spread
    # cannot prove an upper bound for an unresolved physical domain.
    result["observed_span_k"] = max(peak) - min(peak)
    result["sample_margin_k"] = q["conditions"]["max_rise_c"] - max(peak)
    holds = list(check["holds"])
    holds.extend(row["test"] for row in more if not row["ok"])
    holds.extend(row["case"] for row in rows if not row["ok"])
    if not check["zero_window_uplift"]:
        holds.append("wetting_review")
    if result["observed_span_k"] > result["sample_margin_k"]:
        holds.append("spread_exceeds_sample_margin")
    holds.extend(
        ["thermal_model_uncertainty", "load_envelope", "order_and_contact_bounds"]
    )
    need(execute is None or sha(execute) == engine, "stale screen executable")
    return dict(result, holds=holds)


def studies(pkg, work, decision, engine, execute):
    from functools import partial

    selected = decision["preferred"]
    return [
        partial(screen, pkg, work, i, engine, execute)
        for i in ([None] if selected is None else [None, selected])
    ]
