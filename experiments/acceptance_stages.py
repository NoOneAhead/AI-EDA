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
    l2 = combine([l1, PASS if connected else FAIL])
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


def assess(project, index):
    """Consume the same sealed public row and package that the release gate audited."""
    root = project.parent

    def checked(path, expected=None):
        name = "results/" + path.relative_to(root).as_posix()
        digest = index["files"][name]
        need(sha(path) == digest and expected in (None, digest), "stale " + name)
        return read(path)

    manifest()  # Public commitments only. No access to the private inputs.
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
    return dict(
        summarize(public, {key: detail}),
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
        ),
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
