"""Predeclared public runs. Keep the earlier export matrix and every failed attempt."""

from collections import Counter
import json
from pathlib import Path

import cold_052
from common_024 import read, run, enc, save, sha
from contract_051 import FAIL, UNKNOWN, PASS, STATES, GROUPS, combine, need
from peer_origin_061 import audit as origin, digest, electrical_model
from public_matrix_052 import replace_one, PUBLIC, TERMS
from contract_051 import UNSUPPORTED

# Only scheduling knows the public IDs. The solver only sees the original brief.
REGISTERED = {61: (1,), 62: (1, 6), 63: (1, 6, 5, 3), 64: (1, 6, 5, 3, 4), 65: (1, 6, 5, 3, 4, 9, 12), 66: (1, 6, 5, 3, 4, 9, 12, 15, 11)}

# Mandatory transactions stay mandatory even if a run fails or files vanish.
REQUIRE_EDIT = {"analog_capture": True, "can485_design": True, "usb_uart": False, "precision": False, "buck_layout": False, "bga_controller": False, "phase_bridge": False, "ether_controller": False, "ddr_controller": False}


def edit_gap(report, generation=None):
    family = report["family"]
    need(family in REQUIRE_EDIT, "undeclared edit capability")
    if family == "precision" and generation is not None and generation >= 72:
        return UNKNOWN if report["engineering_hold"] else None
    if report["engineering_hold"] and family != "precision":
        return UNKNOWN
    return None if REQUIRE_EDIT[family] else UNSUPPORTED


def needs_edit(directory, report, generation=None):
    from os.path import lexists

    gap = edit_gap(report, generation)
    if not gap:
        return True
    need(
        not any(lexists(directory / name) for name in ("branch", "edit.json")),
        "unexpected edit under hold" if gap == UNKNOWN else "unreported edit attempt",
    )
    return False


def registered(generation):
    """Select a frozen schedule before inspecting any artifacts."""
    need(type(generation) is int and generation > 0, "missing release generation")
    since = max((n for n in REGISTERED if n <= generation), default=None)
    return REGISTERED.get(since, ())


def verify_schedule(project, generation, hashes):
    """A missing folder and a missing digest must not remove the same run."""
    expected = {str(n) for n in registered(generation)}
    folder = project / "peers"
    present = {p.name for p in folder.iterdir() if p.is_dir()} if folder.exists() else set()
    valid = hashes is None
    if expected:
        valid = (
            isinstance(hashes, dict)
            and set(hashes) == expected
            and all(isinstance(v, str) and len(v) == 64 for v in hashes.values())
        )
    need(present == expected and valid, "missing or unregistered peer runs")
    return expected


def operating_row(missing, pressure, margins=None):
    """Keep signed capability margins separate from hypothetical stresses."""
    from math import isfinite

    hard = margins or {}
    need(
        all(
            type(v) in (int, float) and isfinite(v)
            for r in [hard, pressure]
            for v in r.values()
        ),
        "invalid operating margin",
    )
    failed = sorted(k for k, v in hard.items() if v < 0)
    return dict(
        status=FAIL if failed else UNKNOWN if missing or not hard else PASS,
        margins=hard,
        failed=failed,
        requires=missing,
        pressure=pressure,
        pressure_exceeded=sorted(k for k, v in pressure.items() if v < 0),
    )


def assembly_bom(design):
    """Include required off-board hardware without adding false placements."""
    parts = dict(design["schematic"]["bom"])
    if "required_cable" in design:
        cable = design["required_cable"]
        ref = cable["reference"]
        need(ref not in parts and cable["accessory_count"] == 1
             and parts.get(cable["mates"]) == cable["mpn"], "accessory BOM")
        parts[ref] = cable["accessory"]
    return parts


def ratings(app, bom):
    parts = app["components"]
    need({k: v["mpn"] for k, v in parts.items()} == bom, "rating coverage")
    failed, missing = set(), set()
    for ref, part in parts.items():
        if part["violations"]:
            failed.add(ref)
            expected = FAIL
        elif part["requires"]:
            missing.add(ref)
            expected = UNKNOWN
        else:
            expected = PASS
        need(part["status"] == expected, "rating conflict " + ref)
    need(
        sorted(app["failed"]) == sorted(failed)
        and sorted(app["missing"]) == sorted(missing)
        and app["status"] == combine(p["status"] for p in parts.values()),
        "rating records",
    )
    return app["status"]


def edit_evidence(directory, pkg, receipt, design, engine, exe, root, generation=None):
    """The same live MCP sequence and independent cold replay as the controller."""
    import transport_060 as wire
    from contract_051 import replay as audit_child
    from contract_053 import edit_recipe

    b = directory / "branch"
    req = read(directory / "cold/initial/input.json")
    if exe is not None:
        need(sha(exe) == engine and not b.exists(), "new edit branch required")
        wire.exercise(req, b, exe)
    library = root / "library/hdi"
    lib = read(library / "index.json")["entries"] | read(library / "parts23.json")
    child = read(b / "cold/receipt.json")
    need(
        all(
            (b / "cold" / k).resolve().is_relative_to((b / "cold").resolve())
            for k in child["entries"]
        ),
        "foreign replay file",
    )
    data = audit_child(b, receipt, design, engine, lib)
    if "max_input_error_mv" in receipt["design_spec"]:
        from precision_edit import audit as audit_precision

        data["post_edit"] = audit_precision(b, pkg, engine, exe, root)
    elif "dc_budget" in design:
        edited = read(b / "cold/design.json")
        board = read(b / "cold/review.json")
        need(
            edited["dc_budget"] == design["dc_budget"]
            and edited["physical"]["cases"] == design["physical"]["cases"],
            "edited operating envelope",
        )
        from capture_heat import edit_power

        data["post_edit"] = edit_power(b, design, edited, board, engine, exe)
    edit_recipe(read(b / "replay.json"), read(b / "summary.json"), child, req, data)
    transport = wire.audit(b, pkg, req, generation=generation)
    need(
        transport["restored"] == data["parent"]
        and transport["edited"] == data["child"],
        "wrong rollback target",
    )
    return dict(
        **data,
        transport=transport,
        files={
            p.relative_to(b).as_posix(): sha(p)
            for p in sorted(b.rglob("*"))
            if p.is_file()
        },
    )


def score(items, origin_report, electrical, manufacturing, geometry, edit=None, *, generation=None):
    connected = manufacturing["l2"]["status"]
    need((connected == PASS) == manufacturing["connected"], "connection grade")
    app = electrical["application"]
    part_state = ratings(app, items)
    erc = electrical["status"]
    need(erc != PASS or electrical["erc"] is True, "ERC discrepancy")
    # Only explicit, per-reference application questions can be deferred to L4.
    structural = combine(
        [
            erc,
            geometry["status"],
            connected,
            manufacturing["geometry_drc"]["status"],
            manufacturing["cam"]["status"],
            FAIL if part_state == FAIL else PASS,
        ]
    )
    records = {}

    def record(k, state, source, reason):
        need(state in STATES and k not in records, "grade")
        records[k] = dict(status=state, source=source, reason=reason)

    record(
        "M01",
        PASS,
        "origin",
        "Editable pin partition, visible drawings, orderable BOM and raw query",
    )
    record(
        "M02",
        combine([structural, part_state]),
        "electrical",
        "ERC, DRC, CAM and component ratings",
    )
    for k, gap in [
        ("M03", "Simultaneous application current envelopes"),
        ("M04", "DC supply and return at all operating corners"),
        ("M05", "Thermal boundaries and model uncertainty"),
        ("M06", "Device transfer and tolerance corners"),
        ("M07", "External loading, settling and electrical timing"),
        ("M08", "Operating modes, startup and transient behavior"),
    ]:
        detail = electrical.get("operating", {}).get(k)
        if k == "M05" and "heat_margins_k" in origin_report.get("usb", {}):
            need(detail and detail["requires"]
                 and detail["margins"] == origin_report["usb"]["heat_margins_k"],
                 "missing or changed USB heat cases")
        # A screening pass alone cannot become operating qualification.
        if not detail:
            state = UNKNOWN
        else:
            need(
                operating_row(detail["requires"], detail["pressure"], detail["margins"])
                == detail,
                "operating evidence drift",
            )
            state = detail["status"]
        record(k, state, "electrical", gap)
    for k in ("M09", "M10", "M11"):
        check = manufacturing["checks"][k]
        need(
            check["status"]
            == (FAIL if check["failures"] else UNKNOWN if check["gaps"] else PASS),
            "factory grade",
        )
        record(k, check["status"], "manufacturing", check["failures"] + check["gaps"])
    gap = edit_gap(origin_report, generation)
    need((edit is None) == bool(gap), "edit does not match declared capability")
    if gap == UNSUPPORTED:
        record("M12", gap, "origin", "review_open does not support this electrical model")
    elif gap == UNKNOWN:
        record("M12", UNKNOWN, None, "No verified incremental and rollback pair")
    else:
        need(
            not origin_report["engineering_hold"]
            and edit["parent"] == origin_report["revision"]
            and edit["transport"]["restored"] == edit["parent"]
            and edit["transport"]["edited"] == edit["child"]
            and edit["parent"] != edit["child"]
            and edit["changed"]
            and edit["unchanged"] > 0,
            "edit does not match this project",
        )
        if origin_report["family"] == "precision":
            post = edit["post_edit"]
            need(
                post["status"] == "conditional"
                and post["parent"]["revision"] == edit["parent"]
                and post["child"]["revision"] == edit["child"]
                and all(post[k] == PASS for k in ("structural", "bypass", "manufacturing")),
                "incomplete precision replay",
            )
        record(
            "M12",
            PASS,
            "edit",
            "MCP preview, rejection, edit, cold CAM replay and full rollback",
        )
    record(
        "M13",
        PASS if origin_report["consistent"] and origin_report["within"] else FAIL,
        "origin",
        "Two Windows cold starts",
    )
    record("M14", electrical["m14"]["status"], "electrical", "Bypass connectivity")
    groups = {
        str(k): combine(records[i]["status"] for i in members)
        for k, members in GROUPS.items()
    }
    return dict(
        records=records,
        groups=groups,
        status=combine(groups.values()),
        structural=structural,
        connected=connected,
    )


def route_summary(c):
    """Project the complete failure lists independently for a compact reply."""
    from hashlib import sha256
    from struct import pack
    from wire_guard_060 import integer
    rest = c.copy()
    opened, physical, failed = (rest.pop(k) for k in ("open", "physical_open", "failed_pair_index_delta_um"))
    need(all(type(v) is list for v in [opened,physical,failed]) and
         all(type(s) is str and s for s in [*opened,*physical]) and
         len(set(opened)) == len(opened) and len(set(physical)) == len(physical)
         and set(physical) <= set(opened), "invalid disconnected set")
    need(all(integer(c[k]) for k in ("connected","physical_connected","nets","length_rules",
         "length_failed","length_checked","length_not_checked"))
         and c["connected"] + len(opened) == c["physical_connected"] + len(physical) == c["nets"]
         and len(failed) == c["length_failed"] <= c["length_checked"]
         and c["length_checked"] + c["length_not_checked"] == c["length_rules"]
         and all(integer(i) and i < c["length_rules"] and type(d) in (int,float) for i,d in failed)
         and len({i for i,d in failed}) == len(failed), "invalid route counts")
    delta = [[i,int.from_bytes(pack(">d",d),"big")] for i,d in failed]
    raw = json.dumps([opened,physical,delta], separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    return dict(rest,issues=dict(open=len(opened),physical_open=len(physical),
        first_open=next(iter(physical or opened),None),
        worst_pair_index_delta_um=min(failed,key=lambda p:(-abs(p[1]),p[0]),default=None),
        sha256=sha256(raw).hexdigest()))


def blocked_record(reply, *, detail, max_us, project_lists=False, prior=None):
    """Bind a diagnostic refusal, never a package or a passing revision."""
    from hashlib import sha256
    from wire_guard_060 import integer, same

    flags = {"ok", "written", "measured", "production", "qualified"}
    keys = {"engine", "holds", "status", "reason", "previous", "attempts", "elapsed_us", "route_screen"}
    need(set(reply) == flags | keys | ({"design"} if detail else set())
         and all(reply[k] is False for k in flags) and reply["status"] == "blocked"
         and integer(reply["elapsed_us"]) and reply["elapsed_us"] <= max_us
         and integer(reply["previous"]) and isinstance(reply["engine"],str) and reply["engine"]
         and isinstance(reply["reason"],str) and reply["reason"]
         and isinstance(reply["holds"],list) and reply["holds"]
         and all(isinstance(x,str) and x for x in reply["holds"])
         and isinstance(reply["route_screen"],dict) and reply["route_screen"], "invalid blocked diagnostic")
    if detail:
        d, r = reply["design"], reply["route_screen"]
        need(isinstance(reply["attempts"],list) and len(reply["attempts"]) == reply["previous"]
             and d["ok"] is d["measured"] is d["qualified"] is False
             and same(d["holds"],reply["holds"]) and same(d["hard_failures"],r["hard_failures"])
             and same(d["screen"]["clock"],r["clock"])
             and same(d["strict_length_rules"],r["strict_length_rules"]), "inconsistent blocked detail")
        if "copper" in r:
            c, solution = r["copper"], d["solution"]
            need(c["board"] == solution["key"] and all(same(c[k],solution[k]) for k in
                 ("revision","open","connected","nets","expanded","geometry_drc")), "different blocked copper")
    else:
        need(reply["attempts"] is None, "unexpected compact attempts")
    if prior is not None:
        # Compact failures omit the copper and search debit. Bind the unprojected
        # replies, allowing only the outer process timer to differ.
        need(detail and same(prior, dict(reply, elapsed_us=prior["elapsed_us"])),
             "blocked design drift")
    projected = dict(reply, attempts=None)
    if detail and project_lists and "copper" in reply["route_screen"]:
        projected["route_screen"] = dict(r,copper=route_summary(c))
    projected.pop("elapsed_us")
    projected.pop("design",None)
    raw = json.dumps(projected,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return dict(family=reply["engine"], holds=reply["holds"], compact_sha256=sha256(raw).hexdigest())


def check_blocked_compact(proof, reply, destination, max_us):
    from os.path import lexists
    evidence = blocked_record(reply,detail=False,max_us=max_us)
    need(proof["status"] == FAIL and proof["revision"] is None and not lexists(destination)
         and [r["run"] for r in proof["failure"]] == ["initial","repeat"]
         and all(r.get("diagnostic") == evidence and r["reason"] == reply["reason"]
                 for r in proof["failure"]), "blocked replay drift")


def outcome(directory, project, engine, *, generation=None):
    """A verifier mismatch aborts. A reproducible solver refusal is graded instead."""
    folder = directory / "cold"
    log = read(folder / "cold.json")
    need(
        log["project"] == project
        and log["engine"] == engine
        and len(log["runs"]) == 2
        and log["public"] == sha(PUBLIC)
        and log["contract"] == sha(TERMS),
        "wrong failure history",
    )
    from wire_guard_060 import project_cost

    query = cold_052.request(project, read(PUBLIC))
    reasons = []
    prior = None
    for r, label in zip(log["runs"], ("initial", "repeat"), strict=True):
        p = folder / label
        use = read(p / "cost.json")
        need(
            use == r["usage"] and type(r["written"]) is bool, "failed request integrity"
        )
        project_cost(p, use, query, engine)
        receipt = p / "package/receipt.json"
        if r["written"]:
            need(not use["expiry"] and sha(receipt) == r["receipt"], "partial run")
            continue
        answer = {} if use["expiry"] else read(p / "stdout.json")
        need(
            not answer.get("written") and not receipt.exists(), "unacknowledged design"
        )
        reason = (
            "time_limit"
            if use["expiry"]
            else answer.get("reason", answer.get("error", answer.get("status")))
        )
        need(r["result"] == reason and reason, "missing failure")
        reasons.append(
            dict(
                run=label,
                reason=reason,
                code=answer.get("code"),
                within=use["within_budget"],
            )
        )
        if generation is not None and generation >= 66 and (
            "route_screen" in answer or answer.get("engine") == "ddr_controller"
        ):
            from wire_guard_060 import parse
            need(use["code"] == 0 and not (p / "package").exists(), "invalid blocked output")
            reply = parse((p / "stdout.json").read_bytes())
            reasons[-1]["diagnostic"] = blocked_record(
                reply, detail=True, max_us=use["seconds"]*1e6,
                project_lists=generation>=67, prior=prior)
            if generation >= 69:
                prior = reply
    if not reasons:
        return None
    status = (
        UNSUPPORTED
        if len(reasons) == 2
        and all(v["code"] == "E_UNSUPPORTED" and v["within"] for v in reasons)
        else FAIL
    )
    return dict(
        project=project,
        engine=engine,
        status=status,
        entry=query["op"],
        cold_sha256=sha(folder / "cold.json"),
        failure=reasons,
        revision=None,
        hardware=None,
        certification=None,
        production=None,
    )


def check_reopen(directory, pkg, d, report, engine, exe, generation):
    """The board key does not identify routed copper. Bind the actual reopened candidate."""
    path = directory / "recheck.json"
    query = dict(op="fabrication_review", design=d, repair=False, detail=True)
    memory = report.get("family") == "ddr_controller"
    controller = memory or report.get("family") == "ether_controller"
    failed_usb = report.get("family") == "usb_uart" and d["physical"]["all_screens_met"] is False
    # The BGA source carries one explicit, re-solvable DC/thermal case.
    # Require fresh power even on a screened board. Legacy replay remains
    # byte-comparable to its archived pre-68 contract.
    rail = report.get("family") == "bga_controller" and (
        generation is None or generation >= 68
    )
    strict = controller or (generation is not None and generation >= 64)
    stored = read(pkg / "review.json")["candidate"] if controller else d

    def binding(candidate):
        row = dict(
            engine=engine, revision=report["revision"], receipt_sha256=report["receipt"],
            manifest_sha256=report["manifest"], design_sha256=sha(pkg / "design.json"),
            request_sha256=digest(query), routes_sha256=digest(candidate["routes"]),
            access_sha256=digest([candidate[k] for k in ("key", "board", "open", "fixture", "contacts")]),
        )
        if controller:
            from wire_guard_060 import same

            check = candidate["verification"]
            link = check["link"]
            conditions = d["link"]
            expected_nets = d["required_access"]
            if memory:
                from math import nextafter

                expected_nets = d["board"]["probes"]
                need(candidate["fixture"] == d["fixture"]
                     and set(d["required_access"]) <= set(expected_nets)
                     and candidate["drill_pressure_audit"] == stored["drill_pressure_audit"]
                     and not candidate["missing"] and not candidate["blocked"]
                     and (candidate is stored or not candidate["added"]),
                     "invalid memory fixture replay")
                row["pressure_sha256"] = digest(candidate["drill_pressure_audit"])
                # The native decimal reader may tighten the upper limit by one ULP
                # (100*1.1 -> 110). Never allow relaxation or normalize metrics.
                actual = candidate["link"]["max_ohm"]
                if actual != conditions["max_ohm"]:
                    need(actual == nextafter(conditions["max_ohm"], 0),
                         "changed memory link limit")
                    conditions = dict(conditions, max_ohm=actual)
            need(candidate["ok"] is check["ok"] is link["ok"] is True
                 and candidate["open"] == check["open"] == []
                 and (memory or candidate["added"] == [])
                 and candidate["nets"] == expected_nets
                 and candidate["key"] == d["key"] == link["board_key"]
                 and same(candidate["link"], conditions) and same(link["conditions"], conditions)
                 and link["routes_sha256"] == report["routes"] == row["routes_sha256"]
                 and link["measured"] is link["protocol"] is link["qualified"] is False,
                 "invalid controller link replay")
            row["link_sha256"] = digest(dict(link, conditions=d["link"]) if memory else link)
        return row

    if exe is not None:
        need(sha(exe) == engine, "wrong recheck program")
        answer = run(query, exe=exe)
        row = {k: answer[k] for k in (
            "board", "ok", "holds", "artifact", "measured", "production", "qualified"
        )}
        if failed_usb or rail:
            row["power"] = answer["power"]
        if strict or generation is None:
            row["binding"] = binding(answer["candidate"])
            need(row["binding"] == binding(stored), "stale recheck copper")
            if memory:
                row["replayed_max_ohm"] = answer["candidate"]["link"]["max_ohm"]
        save(path, row)
    review = read(path)
    # Direct legacy inspection can omit the generation. Scheduled releases never do.
    if strict or "binding" in review:
        need(review.get("binding") == binding(stored), "stale recheck copper")
    need(
        review["board"] == d["key"]
        and review["ok"] is False
        and "upstream" in review["holds"]
        and review["artifact"] == {"status": "blocked"}
        and all(review[k] is False for k in ("measured", "production", "qualified")),
        "lost upstream hold",
    )
    if memory:
        from math import nextafter

        upper = d["link"]["max_ohm"]
        need(review["replayed_max_ohm"] in (upper, nextafter(upper, 0))
             and review["holds"] == d["holds"] == ["upstream"], "memory recheck drift")
    if failed_usb:
        from wire_guard_060 import same
        need(review["holds"] == ["upstream", "power_or_thermal"]
             and same(review.get("power"), read(pkg / "review.json")["power"]),
             "lost USB rail replay")
    if rail:
        from wire_guard_060 import same
        archived = read(pkg / "review.json")
        need("recommended_conditions" in d
             and same(review.get("power"), archived["power"])
             and review["holds"] == archived["holds"] == d["holds"],
             "lost BGA rail replay")
    return review


ROUTED_ERC = ("usb_uart", "precision", "buck_layout", "bga_controller", "phase_bridge", "ether_controller", "ddr_controller")


def replay_types(check):
    need(
        type(check.get("ok")) is bool
        and type(check.get("geometry_drc")) is bool
        and isinstance(check.get("open"), list),
        "invalid geometry replay",
    )


def reject_drift(directory, engine, generation):
    """Offline, fail fast on inconsistent claims. Never supply evidence to the scorer."""
    replay_types(read(directory / "replay.json")["check"])
    pkg = directory / "cold/initial/package"
    receipt = read(pkg / "receipt.json")
    family = electrical_model(receipt)
    if family not in ROUTED_ERC and not receipt.get("engineering_hold"):
        return
    design = read(pkg / "design.json")
    routes = digest(design["routes"])
    if receipt.get("engineering_hold"):
        identity = dict(family=family, routes=routes, revision=receipt["revision"],
                        receipt=sha(pkg / "receipt.json"), manifest=receipt["entries"]["cam/manifest.json"])
        check_reopen(directory, pkg, design, identity, engine, None, generation)
    if family in ROUTED_ERC:
        saved = read(directory / "electrical.json")
        need(saved.get("application", {}).get("binding", {}).get("routes_sha256") == routes, "stale electrical")
        if family == "usb_uart":
            need(saved.get("signal", {}).get("evidence", {}).get("routes_sha256") == routes, "stale electrical")


def assess(directory, project, engine, *, exe=None, root=Path("."), generation=None):
    """Obtain evidence from package bytes. Only a live run produces new files."""
    import general_fab_061 as factory

    refusal = outcome(directory, project, engine, generation=generation)
    if refusal:
        if exe is not None:
            save(directory / "contract.json", refusal)
        need(read(directory / "contract.json") == refusal, "changed solver failure")
        return refusal
    if exe is None:
        reject_drift(directory, engine, generation)
    report = origin(directory / "cold", project, engine, root=root)
    pkg = directory / "cold/initial/package"
    receipt = read(pkg / "receipt.json")
    d = read(pkg / "design.json")
    family = report["family"]
    if family == "analog_capture":
        from capture_erc_061 import audit
    elif family == "precision":
        from precision_erc import audit
    elif family == "buck_layout":
        from buck_erc import audit
    elif family == "bga_controller":
        from bga_erc import audit
    elif family == "ddr_controller":
        from ddr_erc import audit
    elif family == "ether_controller":
        from ether_erc import audit, bypass_status
    elif family == "phase_bridge":
        from phase_erc import audit
        if generation is not None and generation >= 66:
            need(isinstance(read(pkg / "source.json").get("stock"), dict),
                 "missing heavy stack in phase project")
    elif family == "can485_design":
        from interface_erc_062 import audit, transfer, record_transfer
    elif family == "usb_uart":
        from usb_erc import audit
        stock_usb = read(pkg / "source.json")["electrical"].get("topology") == "bus_ldo_io"
        if not stock_usb:
            import usb_mixed as factory
    else:
        raise ValueError("missing family auditor")
    files = {}

    def bind(key, val):
        path = directory / (key + ".json")
        if exe is not None:
            save(path, val)
        need(read(path) == json.loads(enc(val)), "stale " + key)
        files[key] = sha(path)

    bind("origin", report)
    elec = audit(pkg, mutate=True, root=root)
    binding = elec["application"]["binding"]
    need(
        all(binding[k] == report[k] for k in ("board", "revision", "receipt")),
        "mixed ERC",
    )
    if family == "can485_design":
        data = transfer(
            d,
            read(pkg / "source.json"),
            elec,
            receipt,
            engine,
            directory / "transfer.json",
            exe,
        )
        bind("transfer", data)
        elec = record_transfer(elec, data)
        need(elec["transfer_sha256"] == files["transfer"], "stale pressure binding")
    elif family in ROUTED_ERC:
        need(binding["routes_sha256"] == report["routes"], "mixed ERC copper")
        if family == "ddr_controller":
            need(all(elec[k] == report["memory"][k] for k in ("circuit", "placement", "clock"))
                 and elec["operating"]["M07"]["status"] in (UNKNOWN, FAIL),
                 "stale memory evidence or unverified timing claim")
        if family == "ether_controller":
            need(elec["evidence"] == report["ether"]
                 and elec["operating"]["M06"]["status"] in (UNKNOWN, FAIL)
                 and elec["m14"]["status"] == bypass_status(elec["m14"]),
                 "stale controller evidence or unverified operating claim")
        if family == "usb_uart":
            signal = elec["signal"]
            ids = signal["evidence"]
            need(
                signal["geometry_checked"] is True
                and ids["board_sha256"] == digest(d["board"])
                and ids["routes_sha256"] == report["routes"]
                and ids["revision"] == report["revision"]
                and ids["receipt_sha256"] == report["receipt"]
                and ids["design_sha256"] == receipt["entries"]["design.json"]
                and ids["source_sha256"] == receipt["entries"]["source.json"]
                and ids["book_sha256"] == report["usb"]["book"],
                "mixed signal evidence",
            )
        # Native heat cases, where supplied, remain conditional.
        need(elec.get("operating", {}).get("M05", {}).get("status", UNKNOWN) in (UNKNOWN, FAIL),
             "conditional rail screens cannot qualify thermal limits")
    else:
        from capture_heat import review as heat_review

        heat = heat_review(
            pkg,
            exe,
            electrical=elec,
            folder=directory / "capture_heat",
            engine=engine,
            root=root,
        )
        bind("thermal", heat)
    bind("electrical", elec)

    def manufacturing():
        options = {
            "usb_uart": dict(require_pressure=True, require_chamfer=True),
            "precision": dict(require_pressure=True),
            "buck_layout": dict(require_pressure=True),
            "bga_controller": dict(require_pressure=True),
            "phase_bridge": dict(require_pressure=True),
            "ether_controller": dict(require_pressure=True),
            "ddr_controller": dict(require_pressure=True),
        }.get(family, {})
        if family == "usb_uart" and stock_usb:
            options = dict(require_pressure=True)
        fab = factory.audit(pkg, mutate=True, root=root, **options)
        identity = fab["identity"]
        need(
            identity["board"] == report["board"]
            and identity["receipt_sha256"] == report["receipt"]
            and identity["revision"] == report["revision"]
            and identity["manifest_sha256"] == report["manifest"]
            and identity["routes_sha256"] == report["routes"],
            "mixed CAM",
        )
        bind("manufacturing", fab)
        return fab

    # Keep the live generation order. Offline, reject inconsistent replays
    # before parsing artwork. No score can use a stored manufacturing result.
    files["manufacturing"] = None  # Reserve the original serialization order until bind().
    if exe is not None:
        fab = manufacturing()
    if report["engineering_hold"]:
        # Reopening the standalone design must preserve upstream rejection.
        review = check_reopen(directory, pkg, d, report, engine, exe, generation)
        bind("recheck", review)
    req = read(pkg / "request.json")
    board_query = dict(op="check", board=d["board"], routes=d["routes"])
    replay = directory / "replay.json"
    if exe is not None:
        need(sha(exe) == engine, "wrong executable")
        typed = run(req | dict(stage="compile"), exe=exe)
        fresh = run(board_query, exe=exe)
        save(
            replay,
            dict(
                spec=typed["spec"],
                policy=typed["policy_sha256"],
                check={k: fresh[k] for k in ("ok", "geometry_drc", "open")},
                board=report["board"],
                manifest=report["manifest"],
                engine=engine,
            ),
        )
    test = read(replay)
    need(
        test["spec"] == receipt["base_spec"]
        and test["policy"] == receipt["policy_digest"]
        and test["engine"] == engine
        and test["board"] == report["board"]
        and test["manifest"] == report["manifest"],
        "stale engine replay",
    )
    files["replay"] = sha(replay)
    check = test["check"]
    replay_types(check)
    drc = dict(
        status=PASS
        if check["ok"] and check["geometry_drc"] and not check["open"]
        else FAIL
    )
    edit = None
    if needs_edit(directory, report, generation):
        edit = edit_evidence(directory, pkg, receipt, d, engine, exe, root, generation)
        bind("edit", edit)
    if exe is None:
        fab = manufacturing()
    result = score(assembly_bom(d), report, elec, fab, drc, edit, generation=generation)
    proof = dict(
        project=project,
        engine=engine,
        files=files,
        revision=report["revision"],
        board=report["board"],
        routes_sha256=report["routes"],
        **result,
        hardware=None,
        production=None,
        certification=None,
    )
    if exe is not None:
        save(directory / "contract.json", proof)
    need(proof == read(directory / "contract.json"), "inconsistent peer grades")
    return proof


def inspect_calls(raw):
    """Count and bind the full inspect stream while consuming its calls in order."""
    from transport_060 import pair
    from wire_guard_060 import Transfer, offline, positive, integer

    it = enumerate(zip(raw["frames"], raw["rows"], strict=True), 1)
    meter = Transfer(offline())

    def invoke(q, error=False, *, denial=None):
        entry = next(it, None)
        need(entry is not None, "missing MCP frame")
        number, (frames, row) = entry
        item = pair(number, frames, q, error, row, denial=denial)
        need(
            row["op"] == q["op"]
            and row["error"] is error
            and positive(row["ms"])
            and item["rev"] == 0
            and integer(item["us"])
            and item["us"] <= row["ms"] * 1000,
            "invalid MCP row",
        )
        meter.count(
            [s.encode() for s in frames],
            [row.get(k) for k in ("query_tokens", "reply_tokens")],
        )
        return item

    return invoke, it


def fabrication_action(package):
    return [
        "python", "-B", "experiments/general_fab_061.py",
        str(package), str(package.with_suffix(".fabrication.json")),
    ]


def recorded_action(package, trace):
    # The archive can move as one project. Bind its original --out argument
    # to the capture and keep the same project, peer and package when moved.
    from pathlib import PureWindowsPath

    if "cli_output" not in trace:
        return fabrication_action(package)
    original = PureWindowsPath(trace["cli_output"])
    if original != PureWindowsPath(package):
        need(
            len(original.parts) >= 5
            and ".." not in original.parts
            and original.parts[-5:] == PureWindowsPath(package).parts[-5:],
            "different archived CLI target",
        )
    return fabrication_action(original)


def project_messages(raw, job, summary, idx, package, engine, *, audit_all=False):
    """Replay the actual inspect stream; file details do not count as a normal call."""
    from peer_origin_061 import semantic_signature
    from wire_guard_060 import parse, same, integer
    from hashlib import sha256

    need(raw["engine"] == engine, "foreign MCP trace")
    if idx.get("engine") == "ether_controller":
        from peer_origin_061 import controller_summary, reply_register

        need(job.get("detail", False) is False and reply_register(summary, idx, job), "invalid compact controller reply")
        controller_summary(summary, idx, job)
    invoke, it = inspect_calls(raw)
    opened = invoke(job)
    digest = opened["receipt_sha256"]
    reader = dict(
        op="project_read",
        revision=idx["revision"],
        receipt_sha256=digest,
        file="receipt.json",
    )
    # Check the receipt binding before any engine-specific follow-up. A
    # corrupted summary digest must not be diagnosed as a bad next action.
    need(same(opened["evidence"]["read"], reader), "MCP summary differs from CLI")

    if "BOM-accessories.csv" in idx["entries"]:
        from peer_origin_061 import reply_register

        kit = read(package / "design.json")["required_cable"]
        need(idx["engine"] == "usb_uart" and reply_register(summary, idx, job)
             and summary["next"] == recorded_action(package, raw)
             and same(opened["next"], reader)
             and opened["independent_review"] == "UNKNOWN"
             and opened["required_cable"] == kit["accessory"]
             and "BOM-accessories.csv" in opened["artifacts"]
             and all(k in idx["entries"] for k in opened["artifacts"]),
             "cable project actions")
        summary = dict(summary, next=reader)
    if idx["engine"] == "ddr_controller":
        from peer_origin_061 import reply_register

        # Both channels supply an executable next action. Only the CLI has
        # a filesystem package. MCP must read the exact in-memory receipt.
        need(not job.get("detail") and reply_register(summary, idx, job)
             and summary["next"] == recorded_action(package, raw)
             and same(opened["next"], reader)
             and opened["independent_review"] == "UNKNOWN"
             and same(opened["signal_check"], idx["signal_check"])
             and same(opened["blockers"], idx["holds"]), "memory project actions")
        summary = dict(summary, next=reader)

    process = "cam/process.json"
    if process in idx["entries"]:
        deck = read(package / process)
        checks = {"artwork_inspection", "through_inspection"}.intersection(deck)
        if checks:
            from peer_origin_061 import reply_register
            limit = ("standard_tolerances_insufficient" if "artwork_inspection" in checks
                     else "special_tooling_required")
            required = (["IPC-6012F Class 3","fine_pitch_agreement","joint_inspection"]
                        if "artwork_inspection" in checks
                        else ["xray_alignment","tight_panel_tooling","green_ldi"])
            need(len(checks) == 1 and reply_register(summary, idx, job)
                 and summary.get("next") == (reader if idx["engine"] == "ddr_controller" else recorded_action(package, raw))
                 and same(opened.get("next"), reader)
                 and opened.get("independent_review") == "UNKNOWN"
                 and same(opened.get("fabrication"), dict(drawing=process, registration=limit,
                                                           requires=required, joint_capability="UNKNOWN",
                                                           supplier_approval=None, lot_inspected=None))
                 and {"design.json","schematic.json","cam/BOM.csv","cam/placement.csv",
                      "cam/manifest.json"} <= set(opened["artifacts"]) <= set(idx["entries"]),
                 "manufacturing drawing actions")
            if idx["engine"] != "ddr_controller":
                summary = dict(summary, next=reader)
        else:
            need("fabrication" not in opened, "unbound manufacturing drawing")

    def stable(o):
        return {
            k: v
            for k, v in o.items()
            if k
            not in ("evidence", "receipt_sha256", "written", "elapsed_us", "rev", "us")
        }

    need(
        integer(opened["elapsed_us"])
        and opened["elapsed_us"] <= raw["rows"][0]["ms"] * 1000
        and opened["written"] is False
        and opened["evidence"]["stored"] is True
        and same(stable(opened), stable(summary))
        and all(v == opened["evidence"][k] for k, v in summary["evidence"].items()),
        "MCP summary differs from CLI",
    )
    reader = opened["evidence"]["read"]  # Preserve actual key order on the wire.
    invoke(dict(reader, file="../receipt.json"), True)

    def contents(file, sha):
        buf = bytearray()
        for _ in range(128):
            r = invoke(dict(reader, file=file, offset=len(buf), limit=32768))
            start = len(buf)
            buf.extend(r["content"].encode())
            need(
                r["ok"] is True
                and r["status"] == "file"
                and r["written"] is False
                and r["risk"] == opened["risk"]
                and r["project_status"] == opened["status"]
                and all(r[k] is False for k in ("production", "qualified", "measured"))
                and r["offset"] == start
                and r["file"] == file
                and r["sha256"] == sha
                and r["revision"] == idx["revision"]
                and r["receipt_sha256"] == digest
                and 0 < len(buf) - start <= 32768
                and len(buf) <= r["bytes"] <= 4_000_000
                and r["next_offset"] == (len(buf) if len(buf) < r["bytes"] else None),
                "MCP content does not match the requested chunk",
            )
            if r["next_offset"] is None:
                need(sha256(buf).hexdigest() == sha, "file checksum")
                return bytes(buf)
        raise ValueError("excessive reply fragmentation")

    index = parse(contents("receipt.json", digest))
    need(
        index["entries"] == idx["entries"]
        and semantic_signature(None, index) == semantic_signature(None, idx),
        "different MCP design",
    )
    for bom in ("cam/BOM.csv", "BOM-accessories.csv"):
        if bom == "cam/BOM.csv" or bom in index["entries"]:
            need(contents(bom, index["entries"][bom]) == (package / bom).read_bytes(),
                 "MCP evidence drift")
    if "fabrication" in opened:
        need(contents(process, index["entries"][process]) == (package / process).read_bytes(),
             "MCP process drawing drift")
    if audit_all:
        # A full independent transfer audit is deliberately separate from
        # the default brief and its evidence cost. Compare every chunk with
        # the CLI output, including shared spans and both ends of the file.
        remaining = set(index["entries"]) - {"cam/BOM.csv", "BOM-accessories.csv"}
        if "fabrication" in opened:
            remaining.remove(process)
        for name in sorted(remaining):
            need(contents(name, index["entries"][name]) == (package / name).read_bytes(),
                 f"MCP full-package drift {name}")
    need(next(it, None) is None, "MCP evidence drift")
    return raw["rows"]


def capture_project(exe, folder, q, *, audit_all=False):
    from transport_060 import Recorder, branch
    import subprocess
    import psutil

    index = read(folder / "package/receipt.json")
    proc = psutil.Process()
    saved = proc.cpu_affinity()
    proc.cpu_affinity(sorted(saved)[: q["common"]["budget"]["logical_cpus"]])
    try:
        with subprocess.Popen(
            [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as p:
            recorder = Recorder(p)
            client = branch.Client(recorder)
            try:
                opened = client.call(q)
                reader = opened["evidence"]["read"]
                client.call(dict(reader, file="../receipt.json"), True)
                names = ["receipt.json", "cam/BOM.csv"]
                if "BOM-accessories.csv" in opened.get("artifacts", []):
                    names.append("BOM-accessories.csv")
                if "fabrication" in opened:
                    names.append("cam/process.json")
                if audit_all:
                    names.extend(sorted(set(index["entries"]).difference(names)))
                for name in names:
                    offset = 0
                    for _ in range(128):
                        part = client.call(
                            dict(reader, file=name, offset=offset, limit=32768)
                        )
                        offset = part["next_offset"]
                        if offset is None:
                            break
            finally:
                p.stdin.close()
        need(p.returncode == 0, "project read exit")
    finally:
        proc.cpu_affinity(saved)
    data = dict(rows=client.rows, frames=recorder.frames, engine=sha(exe))
    if index["engine"] == "ddr_controller" or "BOM-accessories.csv" in index["entries"] or "fabrication" in opened:
        data["cli_output"] = (read(folder / "mcp.json")["cli_output"] if audit_all
                              else str(folder / "package"))
    if not audit_all:
        save(folder / "mcp.json", data)
    project_messages(
        data,
        q,
        read(folder / "stdout.json"),
        index,
        folder / "package",
        data["engine"],
        audit_all=audit_all,
    )
    if audit_all:
        need(opened["receipt_sha256"] == sha(folder / "package/receipt.json"),
             "MCP full receipt drift")
        rows = client.rows[2:]
        return dict(revision=index["revision"], engine=data["engine"], files=len(names),
                    receipt=opened["receipt_sha256"], verified_bytes=sum(
                        (folder / "package" / name).stat().st_size for name in names
                    ), open=client.rows[0], denied=client.rows[1], reads=len(rows),
                    transfer={k: sum(r[k] for r in rows) if all(k in r for r in rows) else None
                              for k in ("ms", "query_bytes", "reply_bytes", "query_tokens", "reply_tokens")})


def generate_peer(p, n, exe, *, generation=None):
    """Run the same cold pair, audits and controls in isolation or in a release."""
    cold_052.run(n, exe, p / "cold")
    proof = assess(p, n, sha(exe), exe=exe, generation=generation)
    if (
        not proof.get("failure")
        and proof["connected"] == PASS
        and proof["structural"] == PASS
    ):
        from peer_controls_061 import controls, reopen_controls, factory_controls

        tests = controls(p, generation=generation)
        tests["reopen"] = reopen_controls(p / "cold/initial/package", exe)
        tested = factory_controls(p / "cold/initial/package", read(p / "manufacturing.json"))
        save(p / "negative.json", dict(tests, factory=tested))


def measure_project(p, exe):
    req = read(p / "cold/initial/input.json")
    req.pop("detail")
    cold_052.cold(exe, req, p / "compact")
    if all(r["written"] for r in read(p / "cold/cold.json")["runs"]):
        from peer_controls_061 import project_control

        compact = p / "compact"
        capture_project(exe, compact, req)
        save(compact / "controls.json", project_control(compact, req, sha(exe)))


def generate(folder, exe, *, generation, include_primary=True):
    schedule = registered(generation)
    for n in schedule:
        p = folder / "peers" / str(n)
        generate_peer(p, n, exe, generation=generation)
    if include_primary:
        measure_project(folder, exe)
    for n in schedule:
        measure_project(folder / "peers" / str(n), exe)


def replay(folder, public, *, generation):
    base = public["results"]
    peers = {}
    for n in registered(generation):
        p = folder / "peers" / str(n)
        proof = assess(p, n, public["engine"], generation=generation)
        peers[str(n)] = sha(p / "contract.json")
        if proof.get("failure"):
            base = {**base, str(n): proof}
            continue
        base = replace_one(
            base,
            proof,
            read(p / "cold/cold.json"),
            read(p / "cold/initial/package/receipt.json"),
            public["engine"],
        )
    verify_schedule(folder, generation, peers)
    counts = Counter(v["status"] for v in base.values())
    return dict(
        public,
        results=base,
        peer_sha256=peers,
        counts={k: counts[k] for k in STATES},
        passed=counts[PASS],
        changed={
            k: [public["original"][k], r["status"]]
            for k, r in base.items()
            if public["original"][k] != r["status"]
        },
    )


def review_subset(folder, projects, engine, *, generation, write=False):
    """Check a preselected development subset with the release audits. No release grade."""
    import acceptance_stages as stages
    from peer_controls_061 import verify_controls

    need(__debug__ and projects and len(set(projects)) == len(projects)
         and set(projects) <= set(registered(generation)), "unregistered public peer")
    paths = {str(n): folder / str(n) for n in projects}
    need({p.name for p in folder.iterdir() if p.is_dir()} == set(paths), "peer subset drift")
    results = {}
    for key, root in paths.items():
        proof = assess(root, int(key), engine, generation=generation)
        result = dict(contract=sha(root / "contract.json"))
        if not proof.get("failure"):
            verify_controls(root, read(root / "negative.json"), proof, read(root / "manufacturing.json"),
                            read(root / "cold/initial/cost.json"), generation=generation)
            result.update(
                revision=proof["revision"], board=proof["board"], routes=proof["routes_sha256"],
                levels=stages.levels(proof["records"], proof["connected"], proof["structural"]),
                controls=sha(root / "negative.json"),
            )
        else:
            result["failure"] = proof["failure"]
        results[key] = result
    report = dict(
        scope="Targeted public recheck only. No change to official coverage.",
        generation=generation, engine=engine, public=sha(PUBLIC), terms=sha(TERMS),
        projects=results, cost=stages.project_costs(paths, read, generation=generation),
        hardware=None, production=None, certification=None,
    )
    summary = folder / "summary.json"
    if write:
        need(not summary.exists(), "existing development subset")
        save(summary, report)
    need(report == read(summary), "unbound development subset")
    return report


def edit_study(folder, *, write=False):
    """Targeted development replay. Reuse public protocols without issuing a release grade."""
    import acceptance_stages as stages
    import precision_edit
    from contract_052 import budget
    from peer_controls_061 import verify_controls
    from peer_origin_061 import inventory

    need(__debug__, "enabled independent checks")
    plan = read(folder / "freeze.json")
    engine = plan["frozen"]["executable"]
    prior = read("output/composition-modules/transfer/freeze.json")["frozen"]
    need(plan["previous"] == prior and plan["frozen"]["library_json"] == prior["library_json"]
         and plan["frozen"]["library_files"] == prior["library_files"], "unmatched libraries")
    generation = 72
    paths = {str(n): folder / str(n) for n in (1, 2, 3)}
    previous = Path("output/v0.71.0/project71")
    original = {"1": previous / "peers/1", "2": previous, "3": previous / "peers/3"}
    results = {}
    for key, root in paths.items():
        cold = root / "cold"
        runs = read(cold / "cold.json")
        job = cold_052.request(int(key), read(PUBLIC))
        pkg = cold / "initial/package"
        receipt = read(pkg / "receipt.json")
        need(
            runs["engine"] == engine and str(runs["project"]) == key
            and runs["public"] == sha(PUBLIC) and runs["contract"] == sha("docs/acceptance-v1.md")
            and runs["within_budget"] is runs["repeated"] is True
            and budget(runs, cold, job, receipt, engine), "edit study budget or cold runs",
        )
        need(
            receipt["revision"] == read(original[key] / "cold/initial/package/receipt.json")["revision"]
            and inventory(pkg) == inventory(cold / "repeat/package") == receipt["entries"],
            "parent changed or cold files differ",
        )
        detail = read(root / "edit.json")
        result = dict(cold_files=len(receipt["entries"]), edit_sha256=sha(root / "edit.json"),
                      parent=detail["parent"], child=detail["child"], changed=detail["changed"],
                      unchanged=detail["unchanged"])
        if key == "2":
            # The primary controller has a separate six-group procedure.
            # Repeat its M12 transaction here without copying forward its grades.
            proof = edit_evidence(root, pkg, receipt, read(pkg / "design.json"), engine,
                                  None, Path("."), generation)
            need(detail == json.loads(enc(proof)), "unbound controller transaction")
        else:
            proof = assess(root, int(key), engine, generation=generation)
            need(proof["records"]["M12"]["status"] == PASS, "missing edit")
            verify_controls(root, read(root / "negative.json"), proof, read(root / "manufacturing.json"),
                            runs["runs"][0]["usage"], generation=generation)
            result["levels"] = stages.levels(proof["records"], proof["connected"], proof["structural"])
        result["M12"] = PASS
        results[key] = result
    screen = read(paths["3"] / "edit.json")["post_edit"]
    cost = stages.totals(
        [row["matrix"]["cost"] for k in ("parent", "child") for row in screen[k]["meshes"]],
        "request_bytes", "reply_bytes", "input_tokens", "output_tokens", "wall_s",
    )
    report = dict(
        scope="Development transactions on three public inputs. No change to release counts.",
        engine=engine, projects=results,
        cost=stages.project_costs(paths, read, generation=generation),
        historical_cost=stages.project_costs(original, read, generation=71),
        independent_mesh_export=cost,
        guards=precision_edit.guards(folder / "guards", paths["3"], engine, prior["executable"]),
        hardware=None, production=None, certification=None,
    )
    if write:
        need(not (folder / "summary.json").exists(), "existing transaction archive")
        save(folder / "summary.json", report)
    need(report == read(folder / "summary.json"), "transaction archive replay")
    return report


def capture_edit_study(folder, exe, before):
    """Use one build for both peer projects and the primary controller transaction."""
    import composition
    import precision_edit

    need(__debug__ and not folder.exists(), "fresh development folder")
    plan = dict(
        frozen=composition.fingerprint(exe), previous=composition.fingerprint(before),
        scope="Targeted transaction study on three unmodified public requests. No release or blind grades.",
    )
    save(folder / "freeze.json", plan)
    engine = plan["frozen"]["executable"]
    for n in (3, 1, 2):
        root = folder / str(n)
        if n == 2:
            cold_052.run(n, exe, root / "cold")
            pkg = root / "cold/initial/package"
            evidence = edit_evidence(
                root, pkg, read(pkg / "receipt.json"), read(pkg / "design.json"),
                engine, exe, Path("."), 72,
            )
            save(root / "edit.json", evidence)
        else:
            generate_peer(root, n, exe, generation=72)
        measure_project(root, exe)
        need(composition.fingerprint(exe) == plan["frozen"], "project executable or data changed")
    precision_edit.guards(folder / "guards", folder / "3", engine, sha(before), exe=exe, before=before)
    return edit_study(folder, write=True)
