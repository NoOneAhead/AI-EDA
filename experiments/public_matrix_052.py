"""Account for every original question once. No best-of or item-wise mixing."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from cold_052 import request
from hashlib import sha256
from common_024 import enc, read, sha
from contract_051 import GROUPS, STATES, combine, need, PASS, UNKNOWN, FAIL

PUBLIC = Path("examples/acceptance/public.json")
TERMS = Path("docs/acceptance-v1.md")


def public_summary(public):
    return {k: public[k] for k in ("passed", "total", "counts", "changed")}


def project_summary(proof):
    fields = ("revision", "board", "status", "groups", "counts",
              "remaining", "changes", "regressions")
    return {k: proof[k] for k in fields}


def original(root, engine, *, archive_files=None):
    """Score brief-only entries. Published subsets retain hashes for the large reviews."""
    def digest(file):
        if archive_files is None:
            return sha(file)
        key = "results/" + file.relative_to(root).as_posix()
        value = archive_files.get(key)
        need(value and (not file.is_file() or sha(file) == value), "stale " + key)
        return value

    directory = root / "briefs"
    matrix = read(directory / "matrix.json")
    prompts = read(PUBLIC)
    ids = [str(x["id"]) for x in prompts["projects"]]
    need(
        matrix["public"] == sha(PUBLIC) and matrix["engine"] == engine,
        "wrong input or build",
    )
    need(
        len(set(ids)) == len(ids) and set(ids) == set(matrix["results"]),
        "denominator changed",
    )
    data = {}
    for k in ids:
        row = matrix["results"][k]
        need(row["status"] in STATES, "invalid status")
        if row["status"] == "UNSUPPORTED":
            need(bool(row.get("error")), "absent rejection")
            data[k] = dict(
                status=row["status"], error=row["error"], entry="hardware_brief"
            )
            continue
        folder = directory / k
        need(
            row["request"] == request(int(k), prompts)["brief"]
            and row["engine"] == engine
            and row["result"] == digest(folder / "review.json")
            and row["brief"] == digest(folder / "summary.json"),
            "stale review",
        )
        need(type(row["exported"]) is bool, "non-boolean export")
        if archive_files is None or (folder / "review.json").is_file():
            result = read(folder / "review.json")
            need(
                result["spec_sha256"] == row["spec"]
                and result["ok"]
                == row["exported"]
                == (result["artifact"]["status"] == "review_export"),
                "inconsistent export",
            )
        # This adapter has no complete six-group evidence. It can disprove an
        # item on an independent check, but an export alone cannot pass.
        state = UNKNOWN if row["exported"] else FAIL
        evidence = {"result": row["result"], "summary": row["brief"]}
        check = folder / "crosscheck.json"
        if archive_files is not None:
            need(
                check.is_file() == (f"results/briefs/{k}/crosscheck.json" in archive_files),
                "missing or extra independent check",
            )
        if check.is_file():
            detail = read(check)
            need(
                detail["engine"] == engine
                and detail["source"] == row["result"]
                and detail["status"] in STATES,
                "unbound crosscheck",
            )
            evidence["independent"] = digest(check)
            state = combine((state, detail["status"]))
        data[k] = dict(
            status=state,
            entry=row["request"]["op"],
            hashes=evidence,
            holds=row["holds"],
        )
    return data


def replace_one(base, proof, cold, receipt, engine):
    """New runs fully replace a predeclared question even if the grade worsens."""
    key = str(cold["project"])
    need(key in base and proof["project"] == cold["project"], "unregistered project")
    need(
        cold["public"] == sha(PUBLIC)
        and cold["contract"] == sha(TERMS)
        and cold["engine"] == proof["engine"] == engine,
        "mixed inputs",
    )
    need(
        proof["revision"] == receipt["revision"]
        and proof["board"] == receipt["board"]
        and receipt["execution"]["brief"]
        == request(cold["project"], read(PUBLIC))["brief"]
        and receipt["execution"]["common"] == read(PUBLIC)["common"],
        "mixed revision",
    )
    records = proof["records"]
    need(set(records) == set().union(*GROUPS.values()), "incomplete evidence")
    groups = {
        str(n): combine(records[k]["status"] for k in names)
        for n, names in GROUPS.items()
    }
    need(
        proof["groups"] == groups and combine(groups.values()) == proof["status"],
        "inconsistent grade",
    )
    current = deepcopy(base)
    current[key] = dict(
        entry=receipt["execution"]["op"],
        status=proof["status"],
        revision=proof["revision"],
        routes_sha256=proof["routes_sha256"],
        groups=groups,
        unresolved=sorted(k for k, r in records.items() if r["status"] != PASS),
    )
    return current


def report(root, project, engine, *, generation=None):
    """Standalone scoring always replays the selected version from its inputs."""
    need(generation is not None, "specify the independent contract generation")
    if generation == 52:
        from contract_052 import audit
    else:
        import contract_053

        def audit(folder, inputs):
            return contract_053.audit(folder, inputs, generation=generation)

    _, public = _replay(root, project, engine, audit, legacy=generation == 52, generation=generation)
    return public


def bind(project, live, proof, receipt, *, legacy=False):
    """Bind the independently recalculated grade and the actual delivered copper."""
    from contract_053 import verify_report

    if legacy:
        # Reconstruct both additional diagnostic fields in the 0.52 schema.
        path = project / "modes.json"
        modes = read(path)["scenarios"]
        need(
            len(modes) == 3
            and {r["mode"] for r in modes} == {
                "source_test_current", "source_cmos_split", "capacitive"
            }
            and all(
                r["runs"] and all(
                    t["solved"]["board"] == live["board"]
                    and t["solved"]["converged"] is True for t in r["runs"]
                )
                for r in modes
            ),
            "legacy modes",
        )
        live = dict(live, modes_sha256=sha(path), mode_sensitivity={
            r["mode"]: [t["solved"]["max_rise_k"] for t in r["runs"]]
            for r in modes
        })
    verify_report(live, proof, legacy=legacy)
    for name in ("source.json", "design.json"):
        f = project / "cold/initial/package" / name
        need(sha(f) == receipt["entries"][name], "altered " + name)
        data = read(f)
        need(
            data["key"] == proof["board"]
            and sha256(enc(data["routes"])).hexdigest() == proof["routes_sha256"],
            "unbound copper",
        )


def _replay(root, project, engine, checker, *, legacy, generation):
    """Compute once with the release checker. Never take a caller-supplied grade."""
    live = checker(project, read(project / "inputs.json"))
    base = original(root, engine)
    cold = read(project / "cold/cold.json")
    receipt = read(project / "cold/initial/package/receipt.json")
    proof = read(project / "contract.json")
    need(
        proof["files"]["cold"] == sha(project / "cold/cold.json")
        and proof["files"]["receipt"]
        == sha(project / "cold/initial/package/receipt.json"),
        "wrong artifacts",
    )
    bind(project, live, proof, receipt, legacy=legacy)
    current = replace_one(base, proof, cold, receipt, engine)
    rejects = {}
    for issue, change in {
        "candidate": dict(revision=""),
        "program": dict(engine=""),
        "coverage": dict(records={}),
        "foreign": dict(project=-1),
        "summary_only": dict(status=PASS if proof["status"] != PASS else UNKNOWN),
        "empty_groups": dict(groups={}),
    }.items():
        try:
            replace_one(base, proof | change, cold, receipt, engine)
        except ValueError as err:
            rejects[issue] = str(err)
        need(issue in rejects, "accepted incomplete grade")
    counts = Counter(v["status"] for v in current.values())
    public = dict(
        engine=engine,
        public=sha(PUBLIC),
        contract=sha(TERMS),
        legacy_sha256=sha(root / "briefs/matrix.json"),
        project_sha256=sha(project / "contract.json"),
        results=current,
        original={k: v["status"] for k, v in base.items()},
        changed={
            k: [base[k]["status"], v["status"]]
            for k, v in current.items()
            if base[k]["status"] != v["status"]
        },
        counts={k: counts[k] for k in STATES},
        passed=counts[PASS],
        total=len(current),
        rejected=rejects,
        blind=None,
        production=None,
        hardware=None,
        certification=None,
    )
    if generation >= 61:
        import peer_061
        public = peer_061.replay(project, public, generation=generation)
    return live,public
