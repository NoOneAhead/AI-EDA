"""Read-only PCB milestones derived from a verified release, never a replacement grade."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from common_024 import enc, read, sha
from contract_051 import FAIL, GROUPS, PASS, STATES, UNKNOWN, UNSUPPORTED, combine, need
from contract_052 import budget, prepare
from holdout_v1 import manifest
from public_matrix_052 import (
    PUBLIC,
    TERMS,
    original,
    project_summary,
    public_summary,
    replace_one,
)

LEVELS = ("L1", "L2", "L3", "L4")


def structure(record, electrical, fab):
    """Defer only a documented application rating gap. Never edit M02 itself."""
    evidence = record["evidence"]
    app = evidence["application"]
    parts = app["components"]
    if (
        app["failed"]
        or any(p["violations"] or p["status"] == FAIL for p in parts.values())
        or electrical["erc"] is not True
        or fab["nominal_geometry_ok"] is not True
        or evidence["cam"]["status"] != "consistent"
    ):
        return FAIL
    if set(parts) != {r["reference"] for r in electrical["unresolved"]}:
        return combine([record["status"], UNKNOWN])
    pending = evidence["unresolved"]
    missing = {k for k, p in parts.items() if p["status"] != PASS}
    if not pending and not app["missing"] and not missing:
        return record["status"]
    refs = {row["reference"] for row in pending}
    if (
        record["status"] == UNKNOWN
        and refs
        and len(refs) == len(pending) == len(app["missing"])
        and refs == set(app["missing"]) == missing
        and all(parts[k]["status"] == UNKNOWN for k in refs)
        and all(
            row in electrical["unresolved"]
            and row["requires"]
            and all(parts[row["reference"]][k] == row[k] for k in ("mpn", "requires"))
            for row in pending
        )
    ):
        return PASS
    return combine([record["status"], UNKNOWN])


def levels(records, connected, structural):
    need(set(records) == set().union(*GROUPS.values()), "incomplete register")
    scores = {k: r["status"] for k, r in records.items()}
    l1 = combine([scores["M01"], scores["M13"]])
    if type(connected) is bool:
        connected = PASS if connected else FAIL
    need(connected in STATES, "invalid connectivity evidence")
    l2 = combine([l1, connected])
    l3 = combine([l2, structural, *(scores[k] for k in ("M09", "M10", "M11", "M14"))])
    l4 = combine([l3, *scores.values()])
    return dict(L1=l1, L2=l2, L3=l3, L4=l4)


def clarifications(records):
    """Group external questions only. Component and solver gaps stay with engineering."""
    pending = {k: r["evidence"] for k, r in records.items() if r["status"] == UNKNOWN}
    questions = {}
    parts = pending.get("M02", {})
    plugs = set(parts.get("mating", {}).get("fit", {}))
    missing = sorted(
        plugs.intersection(parts.get("application", {}).get("missing", []))
    )
    if missing:
        questions["M02"] = (
            "、".join(missing) + " 实际配对件、同时负载和降额条件是什么？"
        )
    demand = pending.get("M03", {})
    probe = demand.get("probe_profile", {}).get("port", {})
    if probe.get("branch") in demand.get("unknown", []):
        questions["M03"] = "调试器参考端的最大取电和反灌电流是多少？"
    if {"remote_endpoint", "external_endpoint_leakage"}.intersection(
        pending.get("M07", {}).get("missing", [])
    ):
        questions["M07"] = "总线对端的器件型号、驱动和漏电范围是什么？"
    if any(k.endswith("/rh_pct") for k in pending.get("M08", {}).get("remaining", [])):
        questions["M08"] = "开关的使用湿度范围及凝露条件是什么？"
    return questions


def summarize(public, assessed):
    """Only independently bound projects can earn a stage. Keep all failures visible."""
    rows = public["results"]
    need(assessed.keys() <= rows.keys(), "unregistered project")
    projects = {}
    for key, row in rows.items():
        status = row["status"]
        if key in assessed:
            detail = assessed[key]
            need(detail["levels"]["L4"] == status, "inconsistent offline grade")
        else:
            need(status != PASS, "unassessed pass")
            stages = dict.fromkeys(LEVELS, UNKNOWN)
            if status in (FAIL, UNSUPPORTED):
                stages["L4"] = status
            detail = dict(levels=stages)
        projects[key] = dict(official=status, **detail)
    return dict(
        schema="PCBDevelopmentAcceptance/1",
        total=len(rows),
        official_counts=public["counts"],
        official_passed=public["passed"],
        passed={
            k: sum(p["levels"][k] == PASS for p in projects.values()) for k in LEVELS
        },
        unassessed=[i for i in rows if i not in assessed],
        projects=projects,
        blind=public["blind"],
        production=public["production"],
        hardware=public["hardware"],
        certification=public["certification"],
    )


def totals(samples, *fields):
    """Report observed calls only. A missing counter makes that total unknown."""
    result = dict(recorded_calls=sum(row is not None for row in samples))
    for field in fields:
        values = [(row or {}).get(field) for row in samples]
        complete = values and all(
            type(v) in (int, float) and isfinite(v) and v >= 0 for v in values
        )
        result[field] = sum(values) if complete else None
    return result


def brief(report):
    """Group unassessed boards without losing their original failure states."""
    projects = report["projects"]
    pending = {k: projects[k]["official"] for k in report["unassessed"]}
    return dict(
        report,
        schema="PCBDevelopmentSummary/1",
        projects={k: v for k, v in projects.items() if k not in pending},
        unassessed=pending,
    )


def replay_cli_cost(audit, recipe, receipt, generation=None):
    """Bind the cold replay bytes to the same branch as the committed MCP edit."""
    from wire_guard_060 import COMMON, STATE, REPORT, offline, parse, same, state

    request_text, response_text = audit["replay_cli"]
    response = parse(response_text)
    updated = audit["updated"]
    fields = (STATE - COMMON) | {"written", "ok", "status"}
    if generation is not None and generation >= 72:
        extra = REPORT.copy()
        if "max_input_error_mv" in receipt["design_spec"]:
            extra.add("precision")
        if "rail_cases" in updated:
            extra.add("rail_cases")
        fields |= extra
        need(isinstance(response, dict)
             and all(k in response and same(response.get(k), updated.get(k)) for k in extra),
             "changed edit replay fields")
    need(
        same(parse(request_text), recipe)
        and recipe["expected"] == receipt["revision"]
        and updated["status"] == "updated"
        and updated["committed"] is True
        and updated["ok"] is True
        and isinstance(response, dict)
        and set(response) == fields
        and response["status"] == "replayed"
        and response["written"] is True
        and response["ok"] is True,
        "invalid edit replay data",
    )
    state(updated, receipt)
    state(response, receipt)
    bpe = offline()
    return dict(
        request_bytes=len(request_text.encode()),
        reply_bytes=len(response_text.encode()),
        input_tokens=len(bpe.encode_ordinary(request_text)) if bpe else None,
        output_tokens=len(bpe.encode_ordinary(response_text)) if bpe else None,
    )


def project_costs(paths, checked, *, generation=None):
    """Same binary, same input and same operating revision, separate CLI scopes."""
    from cold_052 import request
    from peer_origin_061 import inventory, semantic_signature

    fields = (
        "request_bytes",
        "reply_bytes",
        "input_tokens",
        "output_tokens",
        "seconds",
    )
    all_calls = {"default": [], "detail": []}
    edit_calls = []
    replay_calls = []
    rpc = {
        "hardware_project_mcp_default": [],
        "project_read_mcp": [],
        "project_read_rejections": [],
    }
    edit_fields = ("query_bytes", "reply_bytes", "query_tokens", "reply_tokens", "ms")
    result = {}
    for key, directory in paths.items():
        job = request(int(key), read(PUBLIC))
        job.pop("detail")
        cold = checked(directory / "cold/cold.json")
        need(str(cold["project"]) == key and len(cold["runs"]) == 2, "mixed project cost")
        folder = directory / "compact"
        use = checked(folder / "cost.json")
        from wire_guard_060 import project_cost

        project_cost(folder, use, job, cold["engine"])
        samples = dict(default=[use], detail=[run["usage"] for run in cold["runs"]])
        result[key] = {k: totals(v, *fields) for k, v in samples.items()}
        summary = directory / "branch/summary.json"
        audit = checked(summary) if summary.exists() else None
        edits = audit["mcp"] if audit else []
        if audit:
            from wire_guard_060 import positive

            need(positive(audit["cold_s"]), "invalid edit replay duration")
            replay = dict(seconds=audit["cold_s"])
            if "replay_cli" in audit:
                replay.update(
                    replay_cli_cost(
                        audit,
                        checked(directory / "branch/replay.json"),
                        checked(directory / "branch/cold/receipt.json"),
                        generation,
                    )
                )
            result[key]["edit_replay_cli"] = totals([replay], *fields)
            replay_calls.append(replay)
        result[key]["edit_mcp"] = totals(edits, *edit_fields) if edits else None
        edit_calls.extend(edits)
        for k, v in samples.items():
            all_calls[k].extend(v)
        if not all(run["written"] for run in cold["runs"]):
            if generation is not None and generation >= 66:
                from peer_061 import check_blocked_compact
                from wire_guard_060 import parse

                result[key].update(dict.fromkeys(rpc))
                failure = checked(directory / "contract.json")
                if any("diagnostic" in r for r in failure["failure"]):
                    need(not use["expiry"] and use["code"] == 0 and not audit
                         and not (folder / "mcp.json").exists()
                         and not (folder / "controls.json").exists(), "unexpected blocked artifacts")
                    checked(folder / "stdout.json")
                    check_blocked_compact(failure, parse((folder / "stdout.json").read_bytes()),
                                          folder / "package", use["seconds"] * 1e6)
            continue
        entries = inventory(folder / "package")
        idx = checked(folder / "package/receipt.json")
        reply = checked(folder / "stdout.json")
        first = cold["runs"][0]
        detail = checked(directory / "cold/initial/stdout.json")
        brief = checked(folder / "input.json")
        need(
            brief == job
            and use["code"] == 0
            and use["within_budget"]
            and reply.get("written") is True
            and "receipt" not in reply
            and "control_alternatives" not in reply
            and reply.get("sheet_held")
            == detail.get("sheet_held")
            == idx["projection"]["held"]
            and reply["evidence"]["index"] == "receipt.json"
            and reply["risk"]
            == (
                "engineering_hold"
                if idx.get("engineering_hold")
                else "application_unverified"
            )
            and reply["receipt_sha256"] == sha(folder / "package/receipt.json")
            and reply["revision"] == idx["revision"] == first["revision"]
            and reply["board"] == idx["board"] == first["board"]
            and idx["execution"] == detail["receipt"]["execution"]
            and all(
                reply.get(k) == detail.get(k)
                for k in (
                    "status",
                    "ok",
                    "adc_mpn",
                    "conditional_rise_k",
                    "engine",
                    "source_key",
                    "nets",
                    "terminals",
                    "pages",
                    "cam_files",
                    "previous",
                    "signal_policy",
                    "holds",
                    "measured",
                    "production",
                    "qualified",
                )
            )
            and {
                k: v
                for k, v in idx["entries"].items()
                if k not in {"source.json", "review.json"}
            }
            == first["stable"]
            and entries == idx["entries"],
            "unmatched ordinary CLI",
        )
        if "signal_check" in idx:
            expected = dict(idx["signal_check"])
            if isinstance(expected.get("scope"), str):
                del expected["scope"]
            need(
                reply["signal_check"] == expected
                and detail["signal_check"] == idx["signal_check"],
                "missing signal limit or uncertainty",
            )
        gaps = idx["evidence_gaps"]
        if isinstance(gaps, list) and len(enc(gaps)) > 384:
            import re

            codes = [
                x
                for x in gaps
                if isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", x)
            ]
            need(
                reply["evidence_gap_count"] == len(gaps)
                and reply["evidence_gaps"] == codes
                and reply["evidence"]["register"] == "receipt.evidence_gaps",
                "missing issue codes",
            )
        else:
            need(reply.get("evidence_gaps") == gaps, "unreported evidence")
        from peer_061 import project_messages

        data = checked(folder / "mcp.json")
        stream = project_messages(
            data, job, reply, idx, folder / "package", cold["engine"]
        )
        from peer_controls_061 import project_control

        need(
            checked(folder / "controls.json")
            == project_control(folder, job, cold["engine"]),
            "MCP control evidence drift",
        )
        for tag, rows in zip(rpc, (stream[:1], stream[2:], stream[1:2]), strict=True):
            result[key][tag] = totals(rows, *edit_fields)
            rpc[tag].extend(rows)
        if idx["engine"] != "mcu_carrier":
            need(
                semantic_signature(checked(folder / "package/source.json"), idx)
                == checked(directory / "origin.json")["semantic"],
                "origin or review changed",
            )
    return {
        "hardware_project_cli_" + k: totals(v, *fields) for k, v in all_calls.items()
    } | dict(
        by_project=result,
        **{
            tag: totals(rows, *edit_fields) if rows else None
            for tag, rows in rpc.items()
        },
        edit_mcp=totals(edit_calls, *edit_fields) if edit_calls else None,
        edit_replay_cli=totals(replay_calls, *fields) if replay_calls else None,
    )


def peer_detail(directory, key, checked, current, verify_file, *, generation):
    from peer_061 import assess as audit_peer, edit_gap
    from peer_origin_061 import electrical_model

    contract = checked(directory / "contract.json", current["peer_sha256"][key])
    # Re-read raw evidence, not grades. This also detects re-signed reports.
    facts = audit_peer(directory, int(key), current["engine"], generation=generation)
    need(facts == contract, "different peer contract")
    rows = current["results"]
    if facts.get("failure"):
        need(contract == rows[key], "different failure")
        return dict(
            levels=dict.fromkeys(LEVELS, contract["status"]),
            revision=None,
            failure=contract["failure"],
            regressions=["L4"] if current["original"][key] == PASS else [],
        )
    docs = {
        name: checked(directory / (name + ".json"), digest)
        for name, digest in facts["files"].items()
    }
    report = docs["origin"]
    edit = facts["records"]["M12"]
    need(
        edit["status"] == (edit_gap(report, generation) or PASS)
        and ("edit" in docs) == (edit["status"] == PASS),
        "inconsistent transaction evidence",
    )
    maker = docs["manufacturing"]
    cold = checked(directory / "cold/cold.json", report["cold"])
    receipt = checked(
        directory / "cold/initial/package/receipt.json", report["receipt"]
    )
    need(report["family"] == electrical_model(receipt), "transaction model changed")
    checked(
        directory / "cold/initial/package/design.json",
        receipt["entries"]["design.json"],
    )
    for i, case in enumerate(docs.get("thermal", {}).get("cases", [])):
        verify_file(
            directory / "capture_heat" / f"{i}.json.gz", case["matrix"]["sha256"]
        )
    if facts["connected"] == facts["structural"] == PASS:
        from peer_controls_061 import verify_controls

        verify_controls(
            directory,
            checked(directory / "negative.json"),
            facts,
            maker,
            cold["runs"][0]["usage"],
            generation=generation,
        )
    for name, digest in docs.get("edit", {}).get("files", {}).items():
        verify_file(directory / "branch" / name, digest)
    need(
        replace_one(rows, contract, cold, receipt, current["engine"]) == rows,
        "peer grade drift",
    )
    grades = levels(facts["records"], facts["connected"], facts["structural"])
    return dict(
        revision=contract["revision"],
        routes_sha256=report["routes"],
        levels=grades,
        structural_m02=facts["structural"],
        **({"edit_scope": edit} if edit["status"] == UNSUPPORTED else {}),
        regressions=[]
        if current["original"][key] != PASS or facts["status"] == PASS
        else ["L4"],
        open_items={
            k: r["status"] for k, r in facts["records"].items() if r["status"] != PASS
        },
        clarify={},
        engineering_hold=report["engineering_hold"],
        factory_issues={
            k: r["failures"] + r["gaps"]
            for k, r in maker["checks"].items()
            if r["status"] != PASS
        },
    )


def assess(project, index, *, generation=None):
    """Consume the same sealed public row and package that the release gate audited."""
    root = project.parent

    def verify_file(path, expected=None):
        name = "results/" + path.relative_to(root).as_posix()
        digest = index["files"][name]
        need(sha(path) == digest and expected in (None, digest), "stale " + name)

    def checked(path, expected=None):
        verify_file(path, expected)
        return read(path)

    manifest()  # Public commitments only. No access to the private inputs.
    # Offline archives have no global version field. Select their own indexed
    # project, never today's schedule or a subset of surviving peer folders.
    if generation is None:
        generation = int(project.name.removeprefix("project"))
    need(project.name == f"project{generation}", "release project mismatch")
    public = checked(root / "current_public.json")
    matrix = checked(root / "briefs/matrix.json", public["legacy_sha256"])
    rows = public["results"]
    ids = [str(item["id"]) for item in read(PUBLIC)["projects"]]
    counts = Counter(row["status"] for row in rows.values())
    need(
        len(ids) == len(rows) == public["total"]
        and set(ids) == set(rows) == set(matrix["results"])
        and matrix["public"] == public["public"] == sha(PUBLIC)
        and public["contract"] == sha(TERMS)
        and matrix["engine"] == public["engine"] == index["engine"]
        and set(counts) <= set(STATES)
        and public["counts"] == {s: counts[s] for s in STATES}
        and public["passed"] == counts[PASS]
        and index["current_public"] == public_summary(public),
        "inconsistent public batch",
    )
    proof = checked(project / "contract.json", public["project_sha256"])
    paths = proof["paths"]

    def evidence(key):
        path = project / paths[key]
        need(path.resolve().is_relative_to(project.resolve()), "foreign evidence")
        return checked(path, proof["files"][key])

    cold, exe, request, pkg, receipt, board, revision, design, _, stats = prepare(
        project, paths, evidence
    )
    key = str(proof["project"])
    records = proof["records"]
    need(
        replace_one(rows, proof, cold, receipt, index["engine"]) == rows
        and index["autonomous_controller"] == project_summary(proof),
        "different public result",
    )
    origin = evidence("origin")
    erc = evidence("electrical")
    fab = evidence("fabrication")
    electrical = erc["m02"]
    m02 = records["M02"]["evidence"]
    binding = m02["application"]["binding"]
    need(
        origin["binding"] == PASS
        and origin["public_sha256"] == public["public"]
        and origin["board"] == erc["key"] == fab["key"] == board
        and origin["revision"] == erc["revision"] == binding["revision"] == revision
        and binding["source"] == receipt["entries"]["source.json"]
        and origin["receipt_sha256"]
        == erc["receipt"]
        == fab["package_sha256"]
        == binding["receipt"]
        == proof["files"]["receipt"]
        and origin["routes_sha256"]
        == binding["routes"]
        == proof["routes_sha256"]
        == sha256(enc(design["routes"])).hexdigest()
        and origin["bom_sha256"] == binding["bom"] == m02["bom"]
        and stats == records["M01"]["evidence"]
        and all(fab["parts"][k] == v for k, v in stats.items())
        and {k: v["mpn"] for k, v in electrical["ratings"]["parts"].items()}
        == design["schematic"]["bom"],
        "mixed board or application evidence",
    )
    if records["M13"]["status"] == PASS:
        need(budget(cold, pkg.parent.parent, request, receipt, exe), "budget or replay")
    nets = design["schematic"]["nets"]
    links = electrical["network"]["centerline_connectivity"]
    connected = (
        bool(nets)
        and not design["open"]
        and set(links) == set(nets)
        and all(
            link["disconnected"] == [] and link["terminals"] == len(nets[net])
            for net, link in links.items()
        )
        and m02["cam"]["status"] == "consistent"
        and m02["cam"]["nets"] == len(nets)
    )
    structural = structure(records["M02"], electrical, fab)
    detail = dict(
        revision=revision,
        routes_sha256=proof["routes_sha256"],
        levels=levels(records, connected, structural),
        structural_m02=structural,
        regressions=proof["regressions"],
        open_items={k: r["status"] for k, r in records.items() if r["status"] != PASS},
        clarify=clarifications(records),
    )
    usage = {}
    assessed = {key: detail}
    from peer_061 import verify_schedule

    keys = verify_schedule(project, generation, public.get("peer_sha256"))
    if keys:
        need(key not in keys and keys <= set(rows), "overlapping or foreign runs")

        usage = project_costs(
            {key: project} | {i: project / "peers" / i for i in sorted(keys)}, checked,
            generation=generation,
        )
        for peer in sorted(keys):
            assessed[peer] = peer_detail(
                project / "peers" / peer, peer, checked, public, verify_file, generation=generation
            )
    # Recreate unassessed rows from the immutable export matrix and any
    # independent failures. A re-signed summary cannot confer a new pass.
    baseline = original(root, public["engine"], archive_files=index["files"])
    need(
        public["original"] == index["engineering"]
        == {k: row["status"] for k, row in baseline.items()}
        and all(row == baseline[k] for k, row in rows.items() if k not in assessed)
        and public["changed"] == {
            k: [baseline[k]["status"], rows[k]["status"]]
            for k in assessed
            if baseline[k]["status"] != rows[k]["status"]
        },
        "unverified public changes",
    )
    return dict(
        summarize(public, assessed),
        current_public_sha256=sha(root / "current_public.json"),
        interface_cost=dict(
            tokenizer=matrix.get("tokenizer"),
            hardware_brief_mcp=totals(
                [row.get("mcp") for row in matrix["results"].values()],
                "input_bytes",
                "reply_bytes",
                "input_tokens",
                "reply_tokens",
                "cold_ms",
            ),
            hardware_project_cli_default=None,
            hardware_project_cli_detail=totals(
                [run["usage"] for run in cold["runs"]],
                "request_bytes",
                "reply_bytes",
                "input_tokens",
                "output_tokens",
                "seconds",
            ),
        )
        | usage,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument(
        "--detail",
        action="store_true",
        help="Print every public project's full stage record.",
    )
    args = parser.parse_args()
    project = args.project
    index = read(project.parent / "validation.json")
    report = assess(project, index)
    need(index.get("development_acceptance", report) == report, "stage report drift")
    print(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.detail
        else enc(brief(report)).decode()
    )
