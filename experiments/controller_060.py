"""Join edits, fit diagnostics and electrothermal evidence without adopting trials."""

from common_024 import enc, sha, read, save, run
from sheet_review.plane import need
import feedback_060 as loop
import order_review_060 as ordering
import control_decision_060 as choose


def compact(report):
    rows = []
    for item in report["candidates"]:
        r = item["routing"]
        rows.append(
            dict(
                **{k: item[k] for k in ("limited", "exposed", "reset", "drop")},
                **{
                    k: r.get(k)
                    for k in (
                        "key",
                        "connected",
                        "error",
                        "selected",
                        "attempts_sha256",
                    )
                },
            )
        )
    return dict(report, candidates=rows)


def fit(folder, src, chosen):
    if chosen is None:
        return src, src["supply_audit"]["cases"]
    directory = folder / "branches" / str(chosen)
    access = read(directory / "repair_res.json")["access"]
    edits = read(directory / "query.json")
    cases = read(directory / "pressure.json")["cases"]
    return dict(
        src,
        schematic=edits["schematic"],
        **{k: access[k] for k in ("board", "key", "routes")},
    ), cases


def electrothermal(src, work, screen, execute):
    import thermal_bound_060 as heat

    chosen = screen["decision"]["preferred"]
    samples = []
    for trial in [None] + ([] if chosen is None else [chosen]):
        name = "parent" if trial is None else str(trial)
        doc, cases = fit(work, src, trial)
        for h in (6, 7):
            dest = work / "feedback" / name / str(h)
            q = loop.request(doc, cases, h)
            before = dest / "request.json"
            after = dest / "answer.json"
            if execute is not None:
                save(before, q)
                save(after, run(q, strict=False, exe=execute))
            need(before.read_bytes() == enc(q) + b"\n", "unbound electrothermal query")
            v = read(after)
            row = loop.answer(doc, q, v)
            need(row["board"] == doc["key"], "electrothermal board identity")
            samples.append(
                dict(
                    label=name,
                    query_file=sha(before),
                    reply_file=sha(after),
                    analysis=row,
                    rejections=loop.controls(doc, q, v),
                    thermal=heat.reference(doc, q, v),
                    thermal_controls=heat.controls(doc, q, v),
                )
            )
    return samples


def margins(resolution, check):
    """Consume only independently proved lower bounds from the same two matrices."""
    if not check["applied"]:
        return resolution
    screens = []
    for row, proof in zip(resolution["screens"], check["rows"], strict=True):
        need(
            row["pitch_um"] == proof["pitch_um"]
            and row["graph_identity"] == proof["matrix"]
            and row["pending"] == proof["raw_pending"],
            "different signed grid",
        )
        screens.append(
            dict(
                row,
                order_in_model=proof["order_in_model"],
                remaining=proof["remaining"],
            )
        )
    return dict(resolution, screens=screens)


def review_control(root, engine, execute, bind, *, parallel=False):
    import installation_pressure_060 as mating
    import clock_host_060 as clock
    import header_axes_060 as headers

    pkg = root / "cold/initial/package"
    receipt = sha(pkg / "receipt.json")
    source = read(pkg / "source.json")
    erc = root / "audit/electrical.json"
    bind("header_axes", headers.review(pkg, receipt, erc, sha(erc)))
    work = root / "physical" / "controls"
    # controller_059.extend just independently regenerated and bound this study.
    resolved = ordering.bind(root, read(root / "physical/dc_resolution.json"))
    bind("rail_order", resolved)
    from choice_060 import report as alternatives
    from clock_renesas_060 import assess

    bind(
        "regulator_screen",
        alternatives((pkg / "source.json").read_bytes(), sha(pkg / "source.json")),
    )
    bind("alternative_clock", assess(pkg, receipt))
    host = clock.audit(pkg, receipt)
    bind("host_timing", host)
    import clock_hse_060 as resonator

    limits = resonator.audit(pkg, receipt)
    bind("resonator_limits", limits)
    bind("resonator_controls", resonator.controls(limits))
    from clock_shunt_060 import study as parallel_pull
    from clock_ramp_060 import audit as edges

    bind("open_drain_edges", edges(pkg, receipt))
    bind("parallel_pulls", parallel_pull(pkg, receipt))
    study = choose.screening(
        pkg, work, execute, execute=execute is not None, expected=engine
    )
    need(study["engine"] == engine, "wrong generation of control search")
    automatic = compact(read(work / "branches/search.json"))
    for label in ("initial", "repeat"):
        answer = read(root / "cold" / label / "stdout.json")
        need(
            answer.get("control_alternatives") == automatic,
            "cold control circuit disagreement",
        )
    bind("control_search", study)
    import control_sweep_060 as sweep

    from functools import partial
    from audit_batch import ordered
    from spread_study_060 import studies

    def pressure():
        if execute is not None:
            sweep.solve(work, study, execute)
        return sweep.validate(work, study)

    # All tasks read the verified branch choice. No branch may replace the
    # parent. Sensitivity, feedback and each layout own separate directories.
    sensitivity, samples, *thermal = ordered(
        [
            pressure,
            partial(electrothermal, source, work, study, execute),
            *studies(pkg, work, study["decision"], engine, execute),
        ],
        parallel=parallel and execute is not None,
    )
    bind("control_sensitivity", sensitivity)
    if all(b["connected"] for b in study["branches"]):
        external = mating.review(pkg, work / "branches", receipt)
    else:
        external = dict(
            status="UNKNOWN",
            qualified=False,
            measured=False,
            reason="A routing failure prevents the paired installation study",
            failures=[
                dict(index=i, detail=b["failed"])
                for i, b in enumerate(study["branches"])
                if not b["connected"]
            ],
        )
    bind("installation", external)
    bind("load_lines", samples)
    from crimp_candidate_060 import review as crimp

    bind("spread", thermal)
    import spread_controls_060 as guard

    bind(
        "spread_controls",
        dict(
            requests=guard.budgets(work, execute),
            slits=guard.slit_controls(),
            prior=guard.previous(work, thermal),
        ),
    )
    preferred = study["decision"]["preferred"]
    mating_path = None if preferred is None else work / "branches" / str(preferred)
    bind(
        "crimp",
        crimp(pkg, read(root / "cold/initial/input.json"), receipt, mating_path),
    )
    return dict(
        spread_candidates=[
            dict(
                branch=r["candidate"],
                board=r["board"],
                copper=r["review"]["history"][-1],
                status=r["review"]["status"],
                rise_k=r["review"]["worst_rise_k"],
                holds=r["holds"],
                qualified=False,
                adopted=False,
            )
            for r in thermal
        ],
        rail_order=resolved,
        control_search=study["decision"],
        candidate_holds=[
            dict(test=v["test"], reason=v.get("status", "rail_limit"))
            for v in sensitivity["rows"]
            if not v["ok"]
        ],
        conditional_heat=[
            dict(
                label=v["label"],
                board=v["analysis"]["board"],
                h=v["analysis"]["h"],
                rise_k=v["analysis"]["native"]["rise_k"],
                margin_k=v["analysis"]["thermal_margin_k"],
                rise_interval_k=v["thermal"]["rise_interval_k"],
                qualified=False,
            )
            for v in samples
        ],
    )


def controls(root):
    import consistency_controls_060 as consistency
    import transport_controls_060 as transport
    import wire_controls_060 as wire
    import clock_renesas_controls_060 as alternatives
    import link_guard_060
    import candidate_guard_060
    import orientation_060

    cold = root / "cold/initial"
    pkg = cold / "package"
    work = root / "physical/controls"
    search = read(work / "branches/search.json")
    counterexamples = []
    for index, trial in enumerate(search["candidates"]):
        if not trial["routing"]["connected"]:
            continue
        directory = work / "branches" / str(index)
        leaf = work / "screens" / str(index) / "0"
        edited = read(directory / "repair_res.json")
        counterexamples.append(
            dict(
                index=index,
                search=orientation_060.controls(trial, read(pkg / "source.json")),
                links=link_guard_060.controls(read(directory / "query.json"), edited),
                energy=candidate_guard_060.controls(
                    read(leaf / "request.json"),
                    read(leaf / "answer.json"),
                    edited["access"]["key"],
                ),
            )
        )
    return dict(
        candidate_rejections=counterexamples,
        clocks=alternatives.controls(pkg, sha(pkg / "receipt.json")),
        application=consistency.review(
            root, sha(pkg / "receipt.json"), sha(root / "audit/electrical.json")
        ),
        ordering=ordering.controls(root),
        detail=wire.replay(
            root / "branch", pkg, read(cold / "input.json"), read(cold / "cost.json")
        ),
        ranking=choose.controls(read(root / "physical/control_search.json")),
        transaction=transport.replay(
            root / "branch", pkg, read(cold / "input.json"), read(cold / "cost.json")
        ),
    )
