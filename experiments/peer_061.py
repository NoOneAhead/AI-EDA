"""Predeclared public runs. Keep the earlier export matrix and every failed attempt."""

from collections import Counter
import json
from pathlib import Path

import cold_052
from common_024 import read, run, enc, save, sha
from contract_051 import FAIL, UNKNOWN, PASS, STATES, GROUPS, combine, need
from peer_origin_061 import audit as origin, digest
from public_matrix_052 import replace_one, PUBLIC, TERMS
from contract_051 import UNSUPPORTED

# Only scheduling knows the public IDs. The solver only sees the original brief.
REGISTERED = {61: (1,), 62: (1, 6), 63: (1, 6, 5, 3), 64: (1, 6, 5, 3, 4), 65: (1, 6, 5, 3, 4, 9, 12)}

# Mandatory transactions stay mandatory even if a run fails or files vanish.
REQUIRE_EDIT = {"analog_capture": True, "can485_design": True, "usb_uart": False, "precision": False, "buck_layout": False, "bga_controller": False, "phase_bridge": False}


def edit_gap(report):
    family = report["family"]
    need(family in REQUIRE_EDIT, "undeclared edit capability")
    if report["engineering_hold"] and family != "precision":
        return UNKNOWN
    return None if REQUIRE_EDIT[family] else UNSUPPORTED


def needs_edit(directory, report):
    from os.path import lexists

    gap = edit_gap(report)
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


def edit_evidence(directory, pkg, receipt, design, engine, exe, root):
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
    if "dc_budget" in design:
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
    transport = wire.audit(b, pkg, req)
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


def score(items, origin_report, electrical, manufacturing, geometry, edit=None):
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
    gap = edit_gap(origin_report)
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


def outcome(directory, project, engine):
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
    strict = generation is not None and generation >= 64

    def binding(candidate):
        return dict(
            engine=engine, revision=report["revision"], receipt_sha256=report["receipt"],
            manifest_sha256=report["manifest"], design_sha256=sha(pkg / "design.json"),
            request_sha256=digest(query), routes_sha256=digest(candidate["routes"]),
            access_sha256=digest([candidate[k] for k in ("key", "board", "open", "fixture", "contacts")]),
        )

    if exe is not None:
        need(sha(exe) == engine, "wrong recheck program")
        answer = run(query, exe=exe)
        row = {k: answer[k] for k in (
            "board", "ok", "holds", "artifact", "measured", "production", "qualified"
        )}
        if strict or generation is None:
            row["binding"] = binding(answer["candidate"])
            need(row["binding"] == binding(d), "stale recheck copper")
        save(path, row)
    review = read(path)
    # Direct legacy inspection can omit the generation. Scheduled releases never do.
    if strict or "binding" in review:
        need(review.get("binding") == binding(d), "stale recheck copper")
    need(
        review["board"] == d["key"]
        and review["ok"] is False
        and "upstream" in review["holds"]
        and review["artifact"] == {"status": "blocked"}
        and all(review[k] is False for k in ("measured", "production", "qualified")),
        "lost upstream hold",
    )
    return review


def assess(directory, project, engine, *, exe=None, root=Path("."), generation=None):
    """Obtain evidence from package bytes. Only a live run produces new files."""
    import general_fab_061 as factory

    refusal = outcome(directory, project, engine)
    if refusal:
        if exe is not None:
            save(directory / "contract.json", refusal)
        need(read(directory / "contract.json") == refusal, "changed solver failure")
        return refusal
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
    elif family == "phase_bridge":
        from phase_erc import audit
    elif family == "can485_design":
        from interface_erc_062 import audit, transfer, record_transfer
    elif family == "usb_uart":
        from usb_erc import audit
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
    elif family in ("usb_uart", "precision", "buck_layout", "bga_controller", "phase_bridge"):
        need(binding["routes_sha256"] == report["routes"], "mixed ERC copper")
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
        }.get(family, {})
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
    need(
        type(check.get("ok")) is bool
        and type(check.get("geometry_drc")) is bool
        and isinstance(check.get("open"), list),
        "invalid geometry replay",
    )
    drc = dict(
        status=PASS
        if check["ok"] and check["geometry_drc"] and not check["open"]
        else FAIL
    )
    edit = None
    if needs_edit(directory, report):
        edit = edit_evidence(directory, pkg, receipt, d, engine, exe, root)
        bind("edit", edit)
    if exe is None:
        fab = manufacturing()
    result = score(d["schematic"]["bom"], report, elec, fab, drc, edit)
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


def project_messages(raw, job, summary, idx, package, engine):
    """Replay the actual inspect stream; file details do not count as a normal call."""
    from peer_origin_061 import semantic_signature
    from transport_060 import pair
    from wire_guard_060 import Transfer, offline, parse, same, positive, integer
    from hashlib import sha256

    need(raw["engine"] == engine, "foreign MCP trace")
    it = enumerate(zip(raw["frames"], raw["rows"], strict=True), 1)
    meter = Transfer(offline())

    def invoke(q, error=False):
        entry = next(it, None)
        need(entry is not None, "missing MCP frame")
        number, (frames, row) = entry
        item = pair(number, frames, q, error, row)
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

    opened = invoke(job)
    digest = opened["receipt_sha256"]
    reader = dict(
        op="project_read",
        revision=idx["revision"],
        receipt_sha256=digest,
        file="receipt.json",
    )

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
        and same(opened["evidence"]["read"], reader)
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
    bom = "cam/BOM.csv"
    need(
        contents(bom, index["entries"][bom]) == (package / bom).read_bytes()
        and next(it, None) is None,
        "MCP evidence drift",
    )
    return raw["rows"]


def capture_project(exe, folder, q):
    from transport_060 import Recorder, branch
    import subprocess
    import psutil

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
                for name in ("receipt.json", "cam/BOM.csv"):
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
    save(folder / "mcp.json", data)
    project_messages(
        data,
        q,
        read(folder / "stdout.json"),
        read(folder / "package/receipt.json"),
        folder / "package",
        data["engine"],
    )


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
