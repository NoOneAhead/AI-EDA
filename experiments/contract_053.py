"""Bind the six software gates to one complete cold-start package.

Use the independent electrical and geometry oracles, not the ranking of a
candidate. Verification cost and generation cost are separate.
"""

from hashlib import sha256
import json
from math import isfinite, isclose
from pathlib import Path
import re

from cam_022 import verify
from common_024 import read, sha, enc
from contract_051 import PASS, FAIL, need, replay
from contract_052 import prepare, budget, status, ledger
import mcu_erc_053 as erc_check
import mcu_origin_053 as origin_check
import mcu_supply_f0 as power
import mcu_card_053 as cards

LIB = Path(__file__).resolve().parents[1] / "library"


def latest_generation():
    """Current minor bounds the available v0.x evidence readers."""
    import tomllib

    text = (LIB.parent / "Cargo.toml").read_text("utf8")
    version = tomllib.loads(text)["package"]["version"]
    major, minor, patch = map(int, version.split("."))
    need(major == 0 and patch == 0, "unrecognized release series")
    return minor


def digest(value):
    return sha256(enc(value)).hexdigest()


def one_trial(idx, routes):
    (t,) = [
        x
        for record in idx["earlier_attempts"]
        if record["stage"] == "copper"
        and record.get("ok")
        and record["revision"] == idx["board"]
        for x in record["trials"]
        if x.get("ok") and x["route_sha256"] == routes
    ]
    return t


def mesh(
    folder, key, exe, package, src, report, pitch, routes, trial, *, reinforced=False
):
    raw = folder / "answer.json"
    data = raw.read_bytes()
    q = read(folder / "request.json")
    request = power.verify_saved(src, data, raw)
    need(
        report["engine"] == exe
        and report["board"] == key
        and report["source_sha256"] == sha(package / "source.json")
        and report["routes_sha256"] == routes
        and request == report["request_sha256"]
        and sha(raw) == report["matrix_sha256"]
        and q["pitch_um"] == report["grid_um"] == pitch
        and q["plane_refinement"] == 4
        and q["contact_refine_max"] == 5
        and q["max_drop_fraction"] == 0.015,
        "matrix identity",
    )
    answer = json.loads(data)
    extra = {}

    def inspect_transfer(pairs, rows, residual):
        from transfer_check_054 import check

        extra["transfer"] = check(
            src, trial, answer, pitch, solved=(pairs, rows, residual)
        )

    fresh = power.audit(
        src, answer, transfer_hook=inspect_transfer if reinforced else None
    )
    need(
        report
        == dict(
            fresh,
            engine=exe,
            source_sha256=sha(package / "source.json"),
            matrix_sha256=sha(raw),
            routes_sha256=routes,
            request_sha256=request,
            faults=power.faults(src),
        ),
        "DC evidence drift",
    )
    term = report["terminal_voltage"]
    independent = {r["id"]: r for r in term["cases"]}
    names = {row["id"] for row in src["physical"]["cases"]}
    need(
        len(independent) == len(term["cases"])
        and names <= independent.keys()
        and report["faults"]
        and 0 <= report["residual_a"] <= 1e-7,
        "DC coverage or KCL",
    )
    search = trial["ordered_ports"]
    if reinforced:
        actual = trial["reinforcement"]["final"]["after"]
    elif search.get("thermal_ok"):
        step = search["attempts"][search["selected"]]
        need(step["route_sha256"] == routes, "different feed tree")
        actual = step["after"]
    else:
        need(search["before_sha256"] == routes, "stale feed tree")
        actual = search["before"]
    (mesh_log,) = [x for x in actual if x["pitch_um"] == pitch]
    mapping = {
        p[0]: name for name, p in src["supply_audit"]["supply_groups"]["pairs"].items()
    }
    expected = {(k, "VDDA", j) for k in names for j in ("VDD_1", "VDD_2")}
    dev = []
    for row in mesh_log["rows"]:
        tag = (row["case"], mapping[row["higher"]], mapping[row["lower"]])
        need(tag in expected, "duplicate or missing voltage constraint")
        expected.remove(tag)
        ref = independent[tag[0]]["terminal_difference_mv"][f"{tag[1]}_minus_{tag[2]}"]
        dev.append(abs(ref * 1000 - row["margin_uv"]))
    need(
        not expected
        and max(dev) < 0.001
        and mesh_log["copper_c"] == 75
        and mesh_log["refinement"] == report["refine"]
        and mesh_log["solver"]["residual_a"] < 1e-7,
        "reciprocal DC comparison",
    )
    worst = min((independent[name]["VDDA_margin_mv"], name) for name in names)
    need(
        isclose(worst[0] * 1000, mesh_log["minimum_uv"], abs_tol=0.001),
        "incorrect pin bound",
    )
    if reinforced:
        from feed_graph_054 import compare

        extra["separator"] = compare(src, trial, answer, routes, pitch)
    return dict(
        **extra,
        pitch_um=pitch,
        refinement=report["refine"],
        residual_a=report["residual_a"],
        worst=worst[1],
        samples_min_uv=1000 * worst[0],
        max_difference_uv=max(dev),
        independent_split_min_uv=1000
        * min(t["minimum_VDDA_mv"] for t in term["bounds"].values()),
        rail_margin_mv=min(
            report[name]["margin_mv"] for name in ("domains", "declared_domains")
        ),
        unresolved=report["unknown"],
        conflicts=report["conflicts"],
    )


def thermal(folder, heat, idx, src, trial, exe, routes):
    need(
        heat["engine"] == exe
        and heat["design"] == idx["entries"]["design.json"]
        and heat["routes_sha256"] == routes
        and heat["revision"] == idx["revision"]
        and heat["case"] == trial["stress"]
        and len(heat["rows"]) == 7,
        "heat identity",
    )
    (basis,) = [
        t["conditions"] for t in src["physical"]["cases"] if t["id"] == heat["case"]
    ]
    need(heat["basis"] == basis and len(trial["assess"]) == 4, "heat source changed")
    from check_mcu_export_053 import check_answer

    expected = [
        (500, "slices"),
        (500, "point"),
        (250, "slices"),
        (200, "slices"),
        (250, "point"),
        (200, "point"),
        (250, "slices"),
    ]
    need(heat["qualified"] is False, "thermal claim")
    margins = []
    for i, x in enumerate(heat["rows"]):
        file = folder / f"{i}.json"
        row = read(file)
        pitch, model = expected[i]
        h = 7 if i == 6 else basis["h_w_m2k"]
        conditions = dict(
            basis, pitch_um=pitch, heat_model=model, plane_refinement=1, h_w_m2k=h
        )
        need(
            row["pitch_um"] == x["pitch_um"] == pitch
            and row.get("heat_model", "point") == x["distribution"] == model
            and x["original"] is (i < 4)
            and x["ambient_c"] == conditions["ambient_c"]
            and x["h"] == h
            and x["balance_w"] == row["balance_w"]
            and x["margin_k"] == row["thermal_margin_k"]
            and x["error"] is None
            and isfinite(x["runtime_s"])
            and x["runtime_s"] >= 0,
            "substituted thermal case",
        )
        from thermal_corner_053 import bind

        check_answer(
            bind(
                dict(
                    op="rail_audit",
                    board=src["board"],
                    routes=src["routes"],
                    conditions=conditions,
                )
            ),
            row,
            idx["board"],
        )
        need(
            i == x["name"]
            and sha(file) == x["sha256"]
            and row["board"] == idx["board"] == x["key"]
            and x["converged"]
            and row["converged"]
            and abs(row["balance_w"]) < 1e-5
            and isfinite(row["max_rise_k"])
            and row["max_rise_k"] == x["rise_k"],
            "thermal balance",
        )
        if i < 4:
            ref = trial["assess"][i]
            need(
                x["original"]
                and (x["pitch_um"], x["distribution"])
                == (ref["pitch_um"], ref["model"])
                and abs(x["rise_k"] - ref["rise_k"]) < 1e-6
                and x["h"] == basis["h_w_m2k"],
                "thermal trial mismatch",
            )
        margins.append(basis["max_rise_c"] - row["max_rise_k"])
    return margins


def verify_report(live, stored, *, legacy=False, generation=53):
    # The native parser returns the rejected field and lists the allowed keys.
    # Match the reason for each mutation, not just the presence of ten labels.
    original = "E_HDI project accepts only original intent"
    bounds = "E_HDI unsupported physical requirements or resource bounds"
    absent = "not enough values to unpack (expected 1, got 0)"
    reasons = dict(
        manual=original,
        shape=original,
        coordinates="E_HDI_INPUT unknown field `board`, expected one of "
        "`op`, `brief`, `common`, `books`, `detail`",
        unbudgeted=bounds,
        wrong_rule=bounds,
        signoff="E_HDI_INPUT unknown field `certified`, expected one of "
        "`ambient_c`, `outline`, `solder_mask`, `finish`, `max_temperature_rise_c`, "
        "`minimum_trace_gap_mm`, `min_finished_via_mm`, `dc_path_drop_fraction_max`, "
        "`interface`, `manufacture`, `budget`",
        foreign_copper=absent,
        duplicate_match="too many values to unpack (expected 1)",
        different_board=absent,
        false_success=absent,
    )
    # The schema comes from the independent replay, never the claimed
    # error. Do not accept a previous parser's reply for a newer project.
    if generation >= 72 and not legacy:
        reasons["coordinates"] += ", `diagnostic`"
    if legacy:
        for kind in ("foreign_copper", "duplicate_match", "different_board", "false_success"):
            del reasons[kind]
        reasons.update(
            same_board_foreign_routes="clock route mismatch",
            program="wrong program, query or reply",
            revision="different receipt revision",
            candidate="foreign revision or copper",
            coverage="evidence register",
        )
    need(stored.get("rejections") == reasons, "missing or wrong negative control")

    def canonical(row):
        # Normalize group keys across JSON without accepting true == 1.
        return json.dumps(json.loads(enc(row)), sort_keys=True, allow_nan=False)

    need(
        canonical(dict(live, rejections=reasons)) == canonical(stored),
        "altered contract report",
    )
    return live


def edit_recipe(recipe, summary, switched, request, edit):
    preview, commit = summary["preview"], summary["updated"]
    delta = commit["delta"]
    need(
        recipe
        == dict(
            op="review_replay",
            package=request,
            moves=switched["moves"],
            expected=edit["child"],
        )
        and preview["ok"] is commit["ok"] is True
        and preview["committed"] is False
        and commit["committed"] is True
        and preview["status"] == "candidate"
        and commit["status"] == "updated"
        and preview["head"] == edit["parent"]
        and preview["revision"] == commit["revision"] == commit["head"] == edit["child"]
        and preview["manifest_sha256"]
        == commit["manifest_sha256"]
        == switched["entries"]["cam/manifest.json"]
        and preview["delta"] == delta
        and 0 < delta["segments_retained"] < delta["segments_old"]
        and sorted(delta["touched"]) == sorted(edit["changed"])
        and delta["retained"] == edit["unchanged"]
        and all(
            preview[k] is commit[k] is False
            for k in ("qualified", "measured", "production")
        ),
        "invalid mutation replay request or response",
    )


def cold_reply(out, run, idx):
    r = out["receipt"]
    need(
        r == idx
        and out["evidence_gaps"] == r["evidence_gaps"]
        and out["engine"] == r["engine"]
        and out["ok"] is out["written"] is run["written"] is True
        and out["status"] == run["result"] == "review_only"
        and r["board"] == out["board"] == run["board"] == idx["board"]
        and r["revision"] == out["revision"] == run["revision"] == idx["revision"]
        and r["source_key"] == out["source_key"] == idx["board"]
        and out["signal_check"] == r["signal_check"] == idx["signal_check"]
        and all(
            out[k] is r[k] is False for k in ("qualified", "measured", "production")
        ),
        "inconsistent cold response",
    )


def audit(root, manifest, *, generation=53):
    inputs = {}

    def proof(k):
        file = root / manifest[k]
        need(file.resolve().is_relative_to(root.resolve()), "evidence path")
        inputs[k] = sha(file)
        return read(file)

    cold, exe, q, pkg, idx, key, revision, d, src, stats = prepare(
        root, manifest, proof
    )
    need(type(generation) is int and 53 <= generation <= latest_generation(), "unsupported hardware generation")
    prior = generation - 1
    previous = read(f"output/v0.{prior}.0/project{prior}/contract.json")
    baseline = read("output/v0.52.0/project52/cold/cold.json")
    need(
        cold["public"] == baseline["public"]
        and cold["contract"] == baseline["contract"],
        "changed frozen inputs",
    )
    routes = digest(d["routes"])
    trial = one_trial(idx, routes)
    from tempfile import TemporaryDirectory
    from project_053 import signal_review, si_interval
    from clock_si_053 import replay as si, verify_d

    # Do not trust a claimed clock or port margin with intact board hashes.
    with TemporaryDirectory() as name:
        tmp = Path(name)
        signal_review(pkg, tmp)
        for file in tmp.glob("*.json"):
            need(
                read(file) == proof(file.stem), "signal or factory replay " + file.stem
            )
    signal_audit, aggregate, field = proof("si"), proof("si_input"), proof("si_result")
    card, lineage = si.packet(pkg)
    derived = si.reduce(card, pkg, LIB)
    derived.update(revision=lineage["revision"], routes_sha256=lineage["routes_sha256"])
    path = root / manifest["si_input"]
    need(
        aggregate == json.loads(enc(derived))
        and signal_audit["inputs"] == lineage
        and signal_audit["input_sha256"] == inputs["si_input"]
        and signal_audit["report_sha256"] == inputs["si_result"]
        and signal_audit["script_sha256"] == field["script_sha256"]
        and signal_audit["measured"] is False
        and signal_audit["guaranteed"] is False
        and [r["grid"] for r in field["cases"][0]["levels"]] == [4, 8, 16, 32, 64]
        and signal_audit["max_decimal_error_pf"]
        == verify_d.examine(path, aggregate, field)
        and signal_audit["rejected"] == si.mutations(aggregate, field, path),
        "clock geometry and energy",
    )
    with TemporaryDirectory() as name:
        for label, gm in (("interval", None), ("si_stress", 20)):
            file = Path(name) / (label + ".json")
            si_interval(path.parent, file, gm)
            need(read(file) == proof(label), "conditional oscillator interval")
    from mcu_header_fit_053 import audit as post_check
    from mcu_factory_053 import audit as factory_check

    need(
        proof("mcu_header_fit") == post_check(pkg, True)
        and proof("mcu_factory") == factory_check(pkg, True),
        "factory or post alignment",
    )
    erc = proof("electrical")
    fab = proof("fabrication")
    win = proof("window")
    origin = proof("origin")
    need(
        origin
        == origin_check.audit(
            pkg, True, root / manifest["fabrication"], root / manifest["window"]
        )
        and erc == json.loads(enc(erc_check.audit(pkg)))
        and proof("cards") == cards.verify(LIB, None),
        "revision audit changed",
    )
    need(
        origin["binding"] == PASS
        and origin["routes_sha256"] == routes
        and fab["package_sha256"]
        == inputs["receipt"]
        == erc["receipt"]
        == win["receipt_sha256"]
        and origin["board"] == fab["key"] == erc["key"] == key
        and erc["revision"] == win["revision"] == revision
        and all(stats[k] == fab["parts"][k] for k in stats),
        "incompatible evidence",
    )
    lib = read(LIB / "hdi/index.json")["entries"] | read(LIB / "hdi/parts23.json")
    cam = verify(pkg / "cam", d["board"], d["routes"], lib)
    edit = replay((root / manifest["edit"]).parent, idx, d, exe, lib)
    branch_dir = (root / manifest["edit"]).parent
    need(manifest["edit"] == "branch/summary.json", "branch summary path")
    edit_recipe(
        read(branch_dir / "replay.json"),
        proof("edit"),
        read(branch_dir / "cold/receipt.json"),
        q,
        edit,
    )
    if generation >= 60:
        import transport_060 as wire

        edit["transport"] = wire.audit(branch_dir, pkg, q, generation=generation)
    margins = thermal(
        (root / manifest["heat"]).parent, proof("heat"), idx, src, trial, exe, routes
    )
    thermal_proof = {}
    reinforced = generation >= 54
    if generation >= 55:
        from thermal_gate_055 import verify as verify_heat

        qualification = verify_heat(pkg, root / "heat", root / "exposure", exe)
        reinforced = qualification["selection"] == "reinforced"
        thermal_proof["spatial"] = qualification
    samples = []
    for pitch in (500, 400):
        dest = (root / manifest[str(pitch)]).parent
        samples.append(
            mesh(
                dest,
                key,
                exe,
                pkg,
                src,
                proof(str(pitch)),
                pitch,
                routes,
                trial,
                reinforced=reinforced,
            )
        )
    import thermal_corner_053 as corner_check
    import mcu_load_053 as load
    import mcu_partition_053 as partition

    paths = [(root / manifest[str(pitch)]).parent for pitch in (500, 400)]
    source = pkg / "source.json"
    loads = proof("loads")
    splits = proof("partition")
    exposure = proof("exposure")
    need(
        loads == json.loads(enc(load.assess(source, paths)))
        and splits
        == json.loads(enc(partition.assess(source, root / manifest["loads"], paths)))
        and exposure
        == corner_check.audit(pkg, (root / manifest["exposure"]).parent, exe),
        "load, partition or thermal evidence drift",
    )
    extra = {}
    if reinforced:
        from reinforcement_054 import verify as verify_reinforcement

        extra["reinforcement"] = verify_reinforcement(pkg, src, trial, routes, exposure)
    conditional = proof("export")
    need(
        conditional
        == json.loads(
            enc(
                corner_check.compare_export(
                    pkg, (root / manifest["exposure"]).parent, exe
                )
            )
        ),
        "conditional outside-load heat replay",
    )
    proof_inputs = dict(
        board=key,
        revision=revision,
        routes_sha256=routes,
        receipt_sha256=inputs["receipt"],
        source_sha256=sha(pkg / "source.json"),
        request_sha256=sha(pkg / "request.json"),
    )
    clock, line, io, port = [
        proof(name)
        for name in ("clock_feedback", "clock_copper", "mcu_io", "clock_witness")
    ]
    need(
        all(
            x["inputs"] == proof_inputs and x["rejected"]
            for x in (clock, line, io, port, proof("clock_startup"))
        )
        and src["timing"]["routes_sha256"] == routes
        and src["timing"]["parent"] == key
        and idx["signal_check"] == src["signal_check"],
        "clock or port lineage",
    )
    need(
        src["stock_provenance"]["sha256"] == sha(LIB / "laminate/choices.json")
        and src["laminate"] in read(LIB / "laminate/choices.json")["choices"],
        "laminate or lot",
    )
    conditions = {}
    if generation >= 56:
        from controller_056 import generate

        evidence = proof("diagnostics")
        need(
            manifest["diagnostics"] == "physical/summary.json"
            and evidence == json.loads(enc(generate(pkg, root, exe, generation=generation)))
            and evidence["revision"] == revision
            and evidence["routes_sha256"] == routes,
            "physical review drift",
        )
        extra["diagnostics"] = evidence
        conditions = evidence["conditional"]
        thermal_proof["local_refinement"] = conditions["mesh"]
        if generation >= 59:
            thermal_proof["channels"] = conditions["channels"]
        if generation >= 57:
            thermal_proof["heat_transport"] = conditions["transport"]
        need(
            conditions["leakage"]["unknown"] == loads["load_unknown"],
            "direct rail mismatch",
        )
    action = {}

    def gate(k, passed, failed, scope, **extra):
        action[k] = dict(status=status(passed, failed), scope=scope, evidence=extra)

    rules = q["common"]
    brief = q["brief"]
    design = d["board"]
    same = (
        len(design["copper"]) == brief["layers"]
        and design["size"] == [int(v * 1000) for v in brief["size_mm"]]
        and src["source"]["text"] == brief["text"]
    )
    limits = [r["conditions"] for r in d["physical"]["cases"]]
    need(
        all(
            t["max_rise_c"] == rules["max_temperature_rise_c"]
            and t["max_drop_fraction"] == rules["dc_path_drop_fraction_max"]
            for t in limits
        )
        and sorted({t["ambient_c"] for t in limits}) == rules["ambient_c"],
        "relaxed test",
    )
    gate(
        "M01",
        bool(
            stats["nets"]
            and src["changes"]
            and idx["projection"]["pages"]
            and idx["earlier_attempts"]
        ),
        not same,
        "Autonomous from the original brief and frozen project conditions",
        **stats,
    )
    el = erc["m02"]
    pending = [
        dict(reference=k, mpn=v["mpn"], requires=v["conditions"]["requires"])
        for k, v in el["ratings"]["parts"].items()
        if v["conditions"].get("requires")
    ]
    need(
        pending == el["unresolved"]
        and {
            k: v["mpn"]
            for k, v in el["ratings"]["parts"].items()
            if v["conditions"] and v["source"]
        }
        == d["schematic"]["bom"],
        "incomplete component record",
    )
    mating = {}
    if generation >= 55 and src.get("header_design"):
        from m20_pair_055 import study
        from test_m20_pair_055 import challenges

        fit = study(src, legacy=generation == 55)
        need(fit["board"] == key and fit["qualified"] is False, "mating identity")
        mating.update(mating=fit, mating_controls=challenges(src))
    rating_failed = False
    if generation >= 58:
        from application_058 import audit as application
        resolved = application(pkg, el, rules)
        need(resolved["binding"]["receipt"] == inputs["receipt"], "application revision")
        mating["application"] = resolved
        pending = [row for row in pending if row["reference"] in resolved["missing"]]
        rating_failed = bool(resolved["failed"])
    gate(
        "M02",
        not pending,
        rating_failed
        or not el["erc"]
        or not fab["nominal_geometry_ok"]
        or cam["status"] != "consistent",
        "Independent ERC, PCB and package mapping with separate application ratings",
        cam=cam,
        **mating,
        **({"interface": conditions["interface"]} if conditions else {}),
        unresolved=pending,
        bom=origin["bom_sha256"],
        pins=stats["pins"],
    )
    checks = src["supply_audit"]["checks"]
    upper = checks["actual_active_upper_ma"]
    demand = src["supply_audit"].get("demand")
    if generation >= 54:
        need(demand is not None, "missing operating current ledger")
    if demand is not None:
        from mcu_demand_054 import verify as verify_demand

        demand = verify_demand(src)
        need(loads.get("load_unknown") == demand["output_missing"], "missing loads")
    load_gaps = demand["output_missing"] if demand else loads["unknown"]
    gate(
        "M03",
        upper is not None
        and 0 < upper
        and isfinite(upper)
        and loads["operating_load_max_ma"] == upper
        and not load_gaps
        and checks["regulator_capacity"],
        not checks["regulator_capacity"],
        "A bounded demand needs the application load and peripheral currents",
        upper_ma=upper,
        unknown=load_gaps,
        **({"ground_budget": conditions["ground_budget"]} if generation >= 59 else {}),
        **({"probe_profile": conditions["probe"]} if generation >= 57 else {}),
        **({"leakage": conditions["leakage"]} if conditions else {}),
    )
    from mcu_declared_053 import declared, mutations, classify_controls

    operating = declared(src, idx)
    need(
        d["physical"]["all_screens_met"]
        is src["physical"]["all_screens_met"]
        is operating["ok"],
        "unsubstantiated physical summary",
    )
    negative = mutations(src, idx)
    positive = classify_controls(src, idx) if operating["ok"] else None
    bad_dc = any(x["rail_margin_mv"] < 0 or x["samples_min_uv"] < 0 for x in samples)
    cleared = set()
    if generation >= 55:
        need(
            demand is not None
            and "accuracy" in src["supply_audit"]
            and "accuracy_evidence" in loads,
            "missing current-generation accuracy evidence",
        )
        cleared = set(loads["accuracy_evidence"]["cleared"])
        need(
            cleared <= {"ramp_and_sequence_unknown", "package_heat_partition_unknown"}
            and (not cleared or loads["regulator_output_accuracy_verified"] is True),
            "unjustified M04 clearance",
        )
    corner = all(
        x["independent_split_min_uv"] >= 0
        and not (set(x["unresolved"]) - cleared)
        and (generation < 55 or not x["conflicts"])
        for x in samples
    )
    resolved = {}
    matrix_ok = loads["mesh_convergence_established"]
    if generation >= 59:
        resolved = conditions["resolution"]
        if generation >= 60:
            from controller_060 import margins as signed_margins

            resolved = signed_margins(resolved,conditions["rail_order"])
            thermal_proof["conditional_heat"] = conditions["conditional_heat"]
            thermal_proof["separate_trials"] = conditions["spread_candidates"]
        matrix_ok = resolved["covered"] and resolved["chosen"] is not None
        # A numerical refinement cannot erase an operating conflict or a
        # failure of the original model. Retain every independent sample.
        corner = corner and all(
            row.get("graph_minimum_signed_uv", row["minimum_signed_uv"]) >= 0
            and not row["conflicts"]
            and not (set(row["remaining"] if generation >= 60 and "remaining" in row else row["pending"]) - cleared)
            for row in resolved["screens"]
        )
    gate(
        "M04",
        corner
        and checks["full_rating_accuracy"] is True
        and loads["regulator_output_accuracy_verified"]
        and matrix_ok,
        bad_dc
        or operating["m04_negative"]
        or not all(
            checks[k]
            for k in (
                "line",
                "loaded",
                "unloaded",
                "temperature_class",
                "nominal_capacitance",
            )
        ),
        "VDDA ordering and total rail delivery. Independent current partitions are bounds, not measured die demand.",
        grids=samples,
        **({"resolution": resolved} if resolved else {}),
        declared=operating,
        declared_rejections=negative,
        classification_controls=positive,
        **({"supply_trials": conditions["alternate"]} if conditions else {}),
        current_distribution_known=splits["actual_distribution_known"],
        operating_bound=splits["operating_bound"],
        **({"accuracy": loads["accuracy_evidence"]} if generation >= 55 else {}),
    )
    gate(
        "M05",
        upper is not None
        and min(margins) >= 0
        and exposure["minimum_margin_k"] >= 0
        and (
            not conditions
            or (
                not conditions["mesh"]["surface_exceeded"]
                and all(t["passed"] for t in conditions["mesh"]["samples"])
            )
        )
        and (
            thermal_proof["spatial"]["status"] == PASS
            if generation >= 55
            else all(
                read(root / "heat" / f"{n}.json").get("mesh_qualified") is True
                for n in range(len(margins))
            )
        ),
        operating["m05_negative"]
        or min(margins[:4]) < 0
        or (generation >= 55 and thermal_proof["spatial"]["status"] == FAIL),
        "Peak injection, spatial refinement and additional contact or convection sensitivities",
        **thermal_proof,
        case=trial["stress"],
        declared_minimum_k=operating["minima"]["thermal_margin_k"],
        first_four_margins_k=margins[:4],
        extra_margins_k=margins[4:],
        sensitivity=exposure["rows"],
        sensitivity_minimum_k=exposure["minimum_margin_k"],
        conditional_export_margins_k=[
            pair["conditional"]["delta_to_limit_k"] for pair in conditional["pairs"]
        ],
    )
    from clock_fitted_055 import audit as fitted_clock

    fitted = fitted_clock(src, required=generation >= 55)
    osc = line["load"]
    drive = osc["drive_limit_verified"]
    gain = clock["original"]["minimum_large_signal_gain"]
    gate(
        "M06",
        fitted is not None
        and fitted["m06"]["status"] == PASS
        and osc["actual_hz"] is not None
        and drive is True
        and gain is not None
        and gain > 5,
        drive is False or (gain is not None and gain <= 5),
        "Physical startup and drive require a valid fitted amplitude and gain bound",
        **({"shunts": conditions["shunts"]} if conditions else {}),
        capacitance_pf=osc["estimated_pf"],
        frequency=osc["actual_hz"],
        drive=drive,
        min_gain=gain,
        board_only_upper_pf=max(t["levels"][-1]["upper_pf"] for t in field["cases"]),
        trials=field["trials"],
        conditional_ratio_lower=proof("interval")["ratio_lower_floor"],
        conditional_ratio_lower_at_20ms=proof("si_stress")["ratio_lower_floor"],
        energy_crosscheck_pf=signal_audit["max_decimal_error_pf"],
    )

    def number(pattern):
        (s,) = re.findall(pattern, brief["text"])
        return float(s)

    target = number(r"([0-9.]+)\s*kHz") * 1e3
    bus_pf = number(r"总负载\s*([0-9.]+)\s*pF")
    rise = number(r"上升时间\s*≤\s*([0-9.]+)\s*ns") - max(clock["bus"]["rise_30_70_ns"])
    signal = idx["signal_check"]
    service = signal["service"]
    tree = src["timing"]["contract"]["clock_tree"]["selected"]
    speed = target - clock["original"]["bound_if_settled_hz"]
    need(
        port["static_model_hz"]
        == service["target_hz"]
        == target
        == src["timing"]["contract"]["limits"]["bus_hz"]
        and bus_pf == clock["bus"]["bus_pf"] == src["timing"]["conditions"]["bus_pf"]
        and abs(rise - signal["rise_margin_ns"]) < 1e-5
        and abs(speed - signal["rate_margin_hz"]) < 1e-5
        and tree["nominal_hz"] == service["nominal_counter_hz"]
        and tree["fast_hz"] == service["settled_release_high_hz"]
        and tree["upper_hz_if_slope_zero"] == service["ideal_edge_high_hz"],
        "clock bound or stimulus",
    )
    service_known = (
        clock["physical_service_hz"] == service["guaranteed_hz"] == target
        and clock["original"]["physical_rate_confirmed"]
    )
    # Clause 6 keeps unperformed hardware measurements separate from
    # the software evidence. Every missing electrical bound still blocks.
    required_clock = [
        k for k in signal["unverified"] if generation == 53 or k != "hardware"
    ]
    gate(
        "M07",
        fitted is not None
        and fitted["m07"]["status"] == PASS
        and service_known
        and not required_clock,
        bool(signal["failures"])
        or min(rise, speed, tree["high_margin_ns"], tree["low_margin_ns"]) < 0
        or tree["nominal_hz"] != target,
        "Counter rate, passive upper rate and externally driven finite-edge witness have different scopes. No guaranteed service from a conditional witness.",
        **({"service_audit": conditions["service"]} if conditions else {}),
        **({"clock_subject": conditions["clock_subject"]} if generation >= 57 else {}),
        frequency_margin_hz=speed,
        rise_margin_ns=rise,
        external=port["status"],
        **({"release": conditions["release"]} if generation >= 59 else {}),
        service=service,
        model_interval_hz=tree["an4235_hz"],
        missing=signal["unverified"],
    )
    contacts = io["contacts"]
    reference = {}
    if generation >= 54:
        need(contacts["reference_difference_assumed_v"] == 0.05, "reference pressure")
        reference["signed_ground"] = [
            dict(pitch=x["grid_um"], **x["bias_return"]) for x in loads["dc"]
        ]
        need(len(reference["signed_ground"]) == 2, "missing signed return")
    static = [
        row[condition]
        for row in contacts["states"]
        for condition in ("nominal_leads", "bias_copper_pressure")
    ]
    need(
        io["search"]["verified_log"]
        and io["search"]["best"] == io["search"]["installed"],
        "bias not independently reproduced",
    )
    remaining = contacts["unresolved"] + io["ports"]["unresolved"]
    io_pass = io["qualification"] == PASS and not remaining
    io_fail = io["qualification"] == FAIL
    if generation >= 58:
        if generation >= 60:
            import mcu_io_060 as endpoints
        else:
            import mcu_io_058 as endpoints

        active = endpoints.audit(pkg, inputs["receipt"])
        endpoint = endpoints.summary(active)
        identity = endpoint["identity"]
        need(identity["revision"] == revision and identity["routes_sha256"] == routes, "peer binding")
        reference["endpoints"] = endpoint
        reference["earlier_conditions"] = remaining
        remaining = active["review"]["pending"]
        io_pass = endpoint["status"] == PASS and not remaining and endpoint["review_sha256"] is not None
        io_fail = io_fail or endpoint["status"] == FAIL
        if generation >= 60:
            from contact_path_060 import audit as contact_path
            from shared_pclk_060 import audit as clock_pair

            shared = clock_pair(pkg, inputs["receipt"])
            need(shared["identity"] == identity
                 and shared["review_sha256"] == endpoint["review_sha256"],
                 "USART evidence belongs to different terminals")
            reference["shared_clock"] = shared
            io_pass = io_pass and shared["status"] == PASS
            io_fail = io_fail or shared["status"] == FAIL
            path_check = contact_path(pkg, inputs["receipt"])
            need(path_check["identity"] == identity
                 and path_check["review_sha256"] == endpoint["review_sha256"],
                 "contact series evidence belongs to different terminals")
            reference["contact_path"] = path_check
            io_pass = io_pass and path_check["status"] == PASS
            io_fail = io_fail or path_check["status"] == FAIL
    gate(
        "M08",
        io_pass
        and (not conditions or conditions["reference_contact"]["pass_static"])
        and all(
            x["coverage_margin_mv"] >= 0 for x in reference.get("signed_ground", [])
        ),
        io_fail
        or any(
            row[k] is False
            for row in static
            for k in (
                "supply_voltage_screen",
                "contact_voltage_screen",
                "input_voltage_screen",
                "contact_resistive_current_screen",
            )
        ),
        "Static switch limits and port conditions are separate from external endpoint behavior",
        **reference,
        **({"contact_audit": conditions["reference_contact"]} if conditions else {}),
        bias=io["search"],
        remaining=remaining,
    )
    build = fab["fab"]
    cp = fab["copper"]
    process = read(pkg / "cam/process.json")
    m = rules["minimum_trace_gap_mm"]
    # Distances are reconstructed using floating point segments, in micrometres.
    # Subtract only the numerical round-off of a coordinate at the board scale.
    from math import ulp

    tol = 8 * ulp(float(max(design["size"])))
    physical = (
        cp["min_trace_um"] >= m[0] * 1000
        and cp["min_copper_clear_um"] + tol >= m[1] * 1000
        and cp["via_finished_um"] >= rules["min_finished_via_mm"] * 1000
        and rules["finish"] in process["sequence"].split(" / ")
        and all(f"cam/Mask{k}.gbr" in idx["entries"] for k in (1, brief["layers"]))
        and process["copper_um"] == design["copper"]
        and process["dielectric_um"] == design["dielectric"]
    )
    window = win["process"]
    need(
        win["conditions"]["project"] == cold["project"]
        and window["mutations"]
        and fab["counterexamples"],
        "manufacturing controls",
    )
    artwork = {}
    insufficient_ring = False
    if generation >= 55 and "drill_design" in src:
        profile = proof("mcu_factory")["profiles"]["artwork_target"]
        tol_model = profile["hypotheses"]
        target = src["drill_design"]
        need(
            tol_model
            == dict(
                position_axis_um=target["position_axis_um"],
                tool_over_um=target["tool_plus_um"],
                bore_error_um=target["finished_plus_um"],
                pad_loss_per_edge_um=target["edge_loss_um"],
            )
            and profile["holes"] == len(process["drill_table"]),
            "drill window not applied to the released copper",
        )
        insufficient_ring = profile["ring_and_bore_model"] != "WITHIN"
        artwork.update(artwork_target=profile)
    gate(
        "M09",
        build["checked_nominal"]
        and window["nominal_design"] == PASS
        and not window["unresolved"]
        and (generation < 60 or not build["missing_evidence"]),
        bool(build["blockers"]) or not physical or insufficient_ring,
        "Process and remaining fabrication tolerances",
        **artwork,
        physical_bounds_met=physical,
        unverified=window["unresolved"],
        missing=build["missing_evidence"],
        nominal=window["nominal_design"],
        roundoff_um=tol,
        unrounded_gap_um=cp["min_copper_clear_um"],
    )
    mark = fab["assembly"]
    parts = read(pkg / "assembly.json")["parts"]
    marked = [x for x in parts if x["header"] or x["polar"]]
    labels = sum(1 + len(x["pins"]) for x in marked)
    headers = sum(x["header"] for x in parts)
    correct = (
        mark["ok"]
        and mark["pin_positions"] == stats["pins"]
        and len(parts) == stats["parts"]
        and mark["legend_rows"] == labels
        and headers == mark["verified_headers"]
        and 0 < headers < len(marked)
    )
    if generation >= 55:
        from assembly_guard_055 import check_drawing

        check_drawing(
            (pkg / "assembly.svg").read_bytes(), d, read(pkg / "assembly.json")
        )
    gate(
        "M10",
        correct,
        not correct,
        "Orientation and legend independently decoded",
        orientation=mark,
    )
    access = fab["dft"]
    fixture = win["probe"]
    contacts = fixture["coverage"]["contacts"]
    complete = set(contacts) == set(access["required"]) == set(access["covered"])
    gaps = {k: v["minimum_margin_um"] for k, v in contacts.items()}
    gate(
        "M11",
        access["geometry_ok"]
        and fixture["m11"] == PASS
        and correct
        and complete
        and bool(fixture["mutations"]),
        bool(idx["access"]["missing"])
        or not complete
        or any(x < 0 for x in gaps.values()),
        "Physical power access, simultaneous window only",
        minimum_margin_um=gaps,
        excluded=win["excluded"],
    )
    gate(
        "M12",
        bool(edit["changed"]) and edit["unchanged"] > 0,
        False,
        "Local change, cold comparison, denied changes and undo",
        **edit,
    )
    parent = (root / manifest["cold"]).parent
    stable = budget(cold, parent, q, idx, exe)
    if generation >= 60:
        stable = wire.strict_cost(cold, parent, q, exe) and stable
    for run, name in zip(cold["runs"], ("initial", "repeat"), strict=True):
        folder = parent / name
        cold_reply(read(folder / "stdout.json"), run, idx)
        need(
            run["usage"]["request_bytes"] == (folder / "input.json").stat().st_size
            and run["usage"]["reply_bytes"] == (folder / "stdout.json").stat().st_size,
            "cold byte counts",
        )
    gate(
        "M13",
        stable,
        not stable,
        "Two budgeted cold starts with zero manual edits",
        usage=[v["usage"] for v in cold["runs"]],
    )
    dec = erc["m14"]
    gate(
        "M14",
        dec["status"] == PASS and not dec["missing"] and checks["required_st_bypass"],
        dec["status"] == FAIL,
        "Per-pad decoupling multiplicity and complete connections",
        contacts=len(dec["rows"]),
    )
    return dict(
        ledger(action, previous["records"]),
        **extra,
        project=cold["project"],
        engine=exe,
        board=key,
        revision=revision,
        routes_sha256=routes,
        files=inputs,
        paths=manifest,
        production=None,
        hardware=None,
        certification=None,
    )
