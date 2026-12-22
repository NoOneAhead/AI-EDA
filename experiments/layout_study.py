"""Replay the development outline and connector experiments on Windows.

Use --case to limit expensive solves. Each call inherits the declared CPU
affinity. Detailed rebuilds, MCP sessions and independent checks are reported
separately from the compact CLI timing. No acceptance case is imported.
"""

import argparse
from pathlib import Path
from time import perf_counter
import os
import subprocess

import psutil
import branch_048
import cold_052
import composition as api
import hardware_037
import layout_quality
import module_trials
from common_024 import EXE, read, save, sha

SOURCE = Path("examples/composition/layout")


def sources():
    variants = read(SOURCE / "variants.json")
    files = {p.stem: read(p) for p in SOURCE.glob("*.json") if p.stem != "variants"}
    assert not files.keys() & variants.keys()
    pending = dict(variants)
    while pending:
        ready = [k for k, v in pending.items() if v["base"] in files]
        if not ready:
            raise ValueError("unresolved or cyclic layout variant")
        for key in ready:
            spec = pending.pop(key)
            files[key] = module_trials.patched(files[spec["base"]], spec["changes"])
    return files


def baseline(root, exe):
    frozen = api.fingerprint(exe)
    dest = root / "freeze.json"
    if dest.exists():
        assert read(dest)["frozen"] == frozen, "exe or part library changed"
    else:
        save(dest, dict(frozen=frozen))
    return frozen


def transition(one, two, a, b):
    """Prove the sole connectivity delta between host revisions."""
    from copy import deepcopy

    old, new = deepcopy(one["brief"]["instances"]), deepcopy(two["brief"]["instances"])
    before = a["schematic"]
    after = b["schematic"]
    debug = b["port"]["swd"]
    header = debug["id"]
    (host,) = [r for r in old if r.get("module") == "spi_host"]
    assert host["requires"] == "=1.1.0"
    host["requires"] = "=2.0.0"
    (point,) = [
        row
        for row in new
        if row.get("module") == "probe" and row["bind"]["P"] == "NRST"
    ]
    new.remove(point)
    assert old == new and debug["nrst_probe_requested"]
    assert set(a["board"]["probes"]) | {"NRST"} == set(b["board"]["probes"])
    assert "NRST" not in a["board"]["probes"]
    cut, spare = [f"{header}.{n}" for n in (5, 6)]
    nets = deepcopy(before["nets"])
    nets["NRST"].remove(cut)
    nc = before["nc"].copy()
    nc.remove(spare)
    from connector_readback import wiring

    assert wiring(after)[1:] == wiring(dict(bom={}, nets=nets, nc=nc))[1:]
    assert debug["nets"][0:2] == ["VCC", "GND"]
    assert all(f"{header}.{n}" in nets[net] for n, net in enumerate(debug["nets"], 1))
    return {
        "header": header,
        "removed": {cut: "NRST", spare: "NC"},
        "extra_probe": "NRST",
        "unchanged_remaining_bindings": True,
        "unchanged_remaining_instances": True,
    }


def compare(first, other):
    a, b = [read(p / "design.json") for p in (first, other)]
    base, test = [x["schematic"] for x in (a, b)]
    from connector_readback import wiring

    same_nets = wiring(base)[1:] == wiring(test)[1:]
    assert base["bom"].keys() == test["bom"].keys()
    replacements = {
        k: [v, test["bom"][k]] for k, v in base["bom"].items() if v != test["bom"][k]
    }
    assert all(
        p["id"] not in replacements or p["package"]["source"].get("mating")
        for p in b["board"]["parts"]
    )
    one, two = [read(p / "receipt.json")["execution"] for p in (first, other)]
    assert one["common"] == two["common"]

    def intent(r):
        return {
            k: v
            for k, v in r["brief"].items()
            if k not in ("size_mm", "sizing", "copper_um", "laminate_entry", "layout")
        }

    upgrade = None
    if not (a.get("port") or {}).get("swd") and (b.get("port") or {}).get("swd"):
        upgrade = transition(one, two, a, b)
        plain = [intent(x) for x in (one, two)]
        for obj in plain:
            obj.pop("instances")
        assert not same_nets and plain[0] == plain[1]
    else:
        assert same_nets and intent(one) == intent(two)
    same_stack = all(a["board"][k] == b["board"][k] for k in ["copper", "dielectric"])
    same_process = (
        all(
            a["board"][k] == b["board"][k]
            for k in ("line", "gap", "through_um", "process")
        )
        and a["laminate"] == b["laminate"]
    )
    same_loads = a.get("mixed_cases") == b.get("mixed_cases")
    if not replacements:
        assert same_stack and same_process and same_loads
    w, h = a["board"]["size"]
    x, y = b["board"]["size"]
    return dict(
        same_nets_nc=same_nets,
        swd_change=upgrade,
        same_common=True,
        same_modules=upgrade is None,
        same_stack=same_stack,
        same_process=same_process,
        same_load_cases=same_loads if "mixed_cases" in a else None,
        changed_parts=replacements,
        area_pct_delta=round(100 * (x * y / (w * h) - 1), 2),
    )


def inspection(report, evidence, receipt):
    """Bind the compact check list to the independent raw verdicts and the actual files."""
    raw = evidence["fabrication"]
    identity = raw["identity"]
    assert report["revision"] == identity["revision"] == receipt["revision"]
    assert report["board"] == identity["board"] == receipt["board"]
    for name, field in [
        ("design.json", "design_sha256"),
        ("request.json", "request_sha256"),
        ("source.json", "source_sha256"),
        ("cam/manifest.json", "manifest_sha256"),
    ]:
        assert identity[field] == receipt["entries"][name]
    assert report["cases"] == len(evidence["solved"])
    assert all(report[key] == value for key, value in evidence["readback"].items())
    assert report.get("layout") == evidence["readback"].get("layout")
    assert all(
        proof[k] is False
        for proof in (raw, report, receipt)
        for k in ("qualified", "measured")
    )
    checks = module_trials._edit_checks(evidence)
    assert set(checks) == {"l2", "geometry", "cam", "M09", "M10", "M11"}
    assert checks == {k: r["status"] for k, r in report["checks"].items()}
    if all(v == "PASS" for v in checks.values()):
        assert raw["connected"] is True
    return checks


def heat_summary(folder, package, mesh, *, edited=False, exe=None):
    import layout_heat

    if mesh["status"] == "screened":
        dest = folder / ("edit/heat.json" if edited else "heat.json")
        if exe or dest.exists():
            return layout_heat.reference(folder, mesh, edited=edited, exe=exe)
        layout_heat.checked_meshes(folder, package, mesh, edited=edited)
    return None


def summary(root, folder, *, heat_exe=None):
    package = folder / "package"
    usage = read(folder / "cost.json")
    assert usage["input_sha256"] == sha(folder / "input.json")
    assert usage["reply_sha256"] == sha(folder / "stdout.json")
    assert usage["engine"] == read(root / "freeze.json")["frozen"]["executable"]
    if not usage["within_budget"]:
        # The watchdog may have interrupted output in the middle of a JSON
        # value. Never parse it, reuse the package, or promote a partial build.
        status = "time_limit" if usage["expiry"] else "over_budget"
        return dict(
            cli=usage,
            status=status,
            ok=False,
            written=False,
            independent_pass=False,
            diagnostic=dict(
                reason=status, partial_receipt=(package / "receipt.json").exists()
            ),
        )
    reply = read(folder / "stdout.json")
    out = dict(
        cli=usage,
        status=reply.get("status"),
        engine=reply.get("engine"),
        written=reply.get("written", False),
        ok=reply.get("ok", False),
    )
    if not out["written"]:
        out["diagnostic"] = {
            k: reply[k]
            for k in (
                "failure",
                "holds",
                "access",
                "error",
                "power",
                "open",
                "reason",
                "sizing",
                "placement",
                "next",
            )
            if k in reply
        }
        return out
    report = read(folder / "audit.json")
    evidence = read(folder / "independent.json")
    raw = evidence["fabrication"]
    result = layout_quality.measure(package, report.get("layout", {}))
    assert result["revision"] == reply["revision"] == report["revision"]
    swd = check_swd(package, reply)
    if swd:
        out["swd"] = swd
    assert reply["receipt_sha256"] == sha(package / "receipt.json")
    receipt = read(package / "receipt.json")
    request = read(folder / "input.json")
    request.setdefault("books", [])  # Match the existing project schema default.
    assert receipt["execution"] == request
    assert receipt["execution"]["brief"] == read(package / "request.json")
    identity = raw["identity"]
    assert (
        identity["revision"] == receipt["revision"]
        and identity["receipt_sha256"] == reply["receipt_sha256"]
    )
    checks = inspection(report, evidence, receipt)
    fab = raw["checks"]["M09"]
    out["manufacturing"] = {
        k: fab.get(k) for k in ["geometry", "contract_margins", "paired_copper"]
    }
    out["manufacturing"]["supplier_margins"] = (fab.get("profile") or {}).get(
        "supplier_nominal_margins"
    )
    out["manufacturing"]["contacts"] = sorted(raw["checks"]["M11"].get("contacts", {}))
    out["independent_pass"] = bool(checks) and all(v == "PASS" for v in checks.values())
    pressure = raw["checks"]["M10"].get("lead_fit", {}).get("headers", {})
    keys = (
        "pages",
        "terminals",
        "parts",
        "nets",
        "open_count",
        "conflict_count",
        "held",
    )
    out.update(
        design=result,
        checks=checks,
        scope=report["scope"],
        receipt=reply["receipt_sha256"],
        projection={k: receipt["projection"][k] for k in keys},
        lead_fit={k: v["rigid_fit_bound"] for k, v in pressure.items()},
        entries=len(receipt["entries"]),
        independent_s=report["seconds"],
        risk=reply.get("risk"),
        gaps=receipt.get("evidence_gaps"),
        qualified=False,
        measured=False,
    )
    if "layout" in report:
        out["layout"] = report["layout"]
    if swd:
        projection = report["layout"]["debug_projection"]
        if swd["nrst_probe_requested"]:
            reset = projection["reset_contact"]
            witness = raw["checks"]["M11"]["contacts"]["NRST"]
            assert (reset["layer"], reset["at"]) == (witness["layer"], witness["at_um"])
    if (package / "sizing.json").exists():
        out["sizing"] = read(package / "sizing.json")
    if (folder / "rebuild.json").exists():
        out["rebuild"] = read(folder / "rebuild.json")
        assert out["rebuild"]["cold"] == api.compare_cold(folder)[1]
    if (folder / "mesh.json").exists():
        replay = read(folder / "mesh.json")
        assert (
            replay["executable"] == usage["engine"]
            and replay["board"] == receipt["board"]
        )
        assert replay["revision"] == result["revision"]
        out["mesh"] = replay
        reference = heat_summary(folder, package, replay, exe=heat_exe)
        if reference:
            out["heat"] = reference
    elif heat_exe is not None:
        out["heat"] = dict(
            status="UNKNOWN",
            scope="No mixed-capture mesh replay available for this board.",
            measured=False,
            qualified=False,
            mesh_qualified=False,
        )
    if (folder / "edit/meshes.json").is_file():
        comparison = read(folder / "edit/meshes.json")
        current = read(folder / "edit/cold/receipt.json")
        assert (
            comparison["revision"] == current["revision"]
            and current["parent"] == result["revision"]
        )
        assert (
            comparison["executable"] == usage["engine"]
            and comparison["board"] == current["board"]
        )
        out["edited_mesh"] = comparison
        reference = heat_summary(
            folder, folder / "edit/cold", comparison, edited=True, exe=heat_exe
        )
        if reference:
            out["edited_heat"] = reference
    control = folder.name.split("_", 1)[0]
    for suffix in ("original", "headers", "fixed", "narrow", "swd", "matched"):
        ref = root / (control + "_" + suffix) / "package"
        if (ref / "receipt.json").is_file() and ref != package:
            if suffix in ("swd", "narrow") and not (
                read(package / "design.json").get("port") or {}
            ).get("swd"):
                continue
            if suffix == "matched" and folder.name not in (
                "serial_side",
                "serial_legend",
            ):
                continue
            if suffix == "fixed" and folder.name.endswith(("_original", "_headers")):
                continue
            out.setdefault("comparison", {})[suffix] = compare(ref, package)
    return out


def design(exe, q, folder):
    start = perf_counter()
    run = cold_052.cold(exe, q, folder)
    print(folder.name, run["result"], round(run["usage"]["seconds"], 2), flush=True)
    if run["usage"]["within_budget"] and run["written"]:
        report = api.audit(folder / "package", folder / "independent.json")
        save(folder / "audit.json", report)
        print("checked", folder.name, round(perf_counter() - start, 2), flush=True)


def follow(exe, q, folder, bpe, detail, mesh):
    if not (folder / "package/receipt.json").exists():
        return
    assert read(folder / "input.json") == q
    info = read(folder / "audit.json")
    if detail and not (folder / "rebuild.json").exists():
        replay = api.cold_run(exe, q, folder, bpe, info["revision"])
        save(folder / "rebuild.json", replay)
        print(folder.name, "identical", replay["cold"]["entries"], flush=True)
    if mesh and "thermal" in info and not (folder / "mesh.json").exists():
        replay = api.replay_meshes(exe, folder / "package", info)
        save(folder / "mesh.json", replay)
        print(folder.name, "mesh", replay["status"], replay["calls"], flush=True)


def check_swd(folder, report):
    d = read(folder / "design.json")
    expected = (d.get("port") or {}).get("swd")
    if expected:
        expected = dict(expected, vtref_v=d["source"]["digital"]["rail_v"])
        assert expected["vtref_v"] > 0 and expected["reference"] == "sense_only"
    assert report.get("swd") == expected
    return expected


def blocked_session(exe, q, folder, frozen):
    """Follow a blocked solve in its own MCP session. No package may be read."""
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as p:
        try:
            client = branch_048.Client(p)
            brief = client.call(q)
            step = brief["next"]
            assert step["op"] == "project_read"
            inspection = client.call(step)
            client.call(dict(step, diagnostic_sha256="0" * 64), fail=True)
            return dict(
                frozen=frozen,
                request=sha(folder / "input.json"),
                brief=brief,
                inspection=inspection,
                calls=client.rows,
                routine=api.pipe_cost(client.rows[:2]),
            )
        finally:
            p.stdin.close()


def check_blocked(row, session, frozen):
    """Bind the compact diagnostic to the failed CLI case and its selector."""
    usage = row["cli"]
    assert usage["within_budget"] and session["request"] == usage["input_sha256"]
    assert session["frozen"] == frozen and not row["written"]
    blocked, response = session["brief"], session["inspection"]
    assert blocked["status"] == row["status"] == response["project_status"] == "blocked"
    assert not blocked["ok"] and response["ok"]
    for msg in (blocked, response):
        assert msg["independent_review"] == "UNKNOWN" and not msg["qualified"]
        assert not msg["artifacts"] and not msg["written"]
    before = row["diagnostic"]
    for k in ("failure", "holds", "power", "open", "access"):
        assert before.get(k) == blocked.get(k)
    step, detail = blocked["next"], response["diagnostic"]
    selector = before["next"]["retry_patch"]["diagnostic"]
    assert step["op"] == "project_read" and step["diagnostic"] == selector
    assert step["diagnostic_sha256"] == detail["diagnostic_sha256"]
    assert detail["view"] == selector["view"]
    if "access" in blocked:
        assert selector["view"] == "ports"
        assert set(selector["nets"]) == set(blocked["access"]["reasons"])
    if "nets" in selector:
        assert set(detail["pads_um_layer"]) == set(selector["nets"])
    calls = session["calls"]
    assert [(c["op"], c["error"]) for c in calls] == [
        ("hardware_project", False),
        ("project_read", False),
        ("project_read", True),
    ]
    assert session["routine"] == api.pipe_cost(calls[:2])


def read_session(exe, q, folder):
    """Use the real MCP pipe. Values are chosen by the submitted declaration."""
    f = folder / "package"
    steps = []
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as p:
        try:
            c = branch_048.Client(p)
            options = c.call(dict(op="module_catalog", layout=True))["layout"]
            L = q["brief"]["layout"]
            assert L["connector_sha256"] == options["connector_sha256"]
            assert set(L["connectors"].values()) <= set(options["connectors"])
            report = c.call(q)
            assert report["receipt_sha256"] == sha(f / "receipt.json")
            assert report["revision"] == read(f / "receipt.json")["revision"]
            swd = check_swd(f, report)
            routine = api.pipe_cost(c.rows)
            for key in ["BOM-harness.csv", "cam/Silk1.gbr", "sizing.json"]:
                if not (f / key).exists():
                    continue
                chunk = c.call(dict(report["evidence"]["read"], file=key))
                assert chunk["sha256"] == sha(f / key)
                assert (
                    chunk["content"].encode()
                    == (f / key).read_bytes()[: len(chunk["content"].encode())]
                )
                steps.append(
                    dict(
                        name=key,
                        digest=chunk["sha256"],
                        prefix_bytes=len(chunk["content"].encode()),
                        bytes=(f / key).stat().st_size,
                    )
                )
            return dict(
                routine=routine,
                swd=swd,
                reads=steps,
                calls=c.rows,
                totals=api.pipe_cost(c.rows),
                revision=report["revision"],
                receipt=report["receipt_sha256"],
            )
        finally:
            p.stdin.close()


def modify(exe, root, bpe, parent, label):
    q = read(parent / "input.json")
    old = q["brief"]["layout"]["labels"]
    labels = {**old, **label}
    assert set(labels) == set(old)
    patch = dict(op="constrain", layout=dict(labels=labels))
    if not root.exists():
        design(exe, module_trials.patched(q, [patch]), root)
    t = module_trials.exchange(exe, parent, root, dict(changes=[patch]), bpe, api)
    assert set(t["checks"].values()) == {"PASS"}
    changed = t["impact"]["artifacts"]["changed"]
    films = [x for x in changed if x.startswith("cam/")]
    compare(parent / "package", root / "package")
    assert "cam/Silk1.gbr" in films and "cam/BOM.csv" not in films
    if t["impact"]["routes_unchanged"]:
        # The fabrication process file includes the board revision key.
        # Require identical settings after independently checking both keys.
        assert set(films) == {"cam/Silk1.gbr", "cam/manifest.json", "cam/process.json"}
        settings = []
        for folder in (parent, root):
            data = read(folder / "package/cam/process.json")
            assert data.pop("key") == read(folder / "package/design.json")["key"]
            settings.append(data)
        assert settings[0] == settings[1]
    save(root / "change.json", t)
    return t


def limits_session(exe, root, bpe):
    """Round-trip fixed, bounded and free declarations through the existing MCP."""
    fixed, bounded, free = (root / k for k in ("serial", "serial_bound", "serial_free"))
    released = root / "serial_unlocked"
    for parent, target, field, value in [
        (fixed, released, "sizing", {}),
        (free, bounded, "sizing", read(bounded / "input.json")["brief"]["sizing"]),
        (bounded, fixed, "size_mm", read(fixed / "input.json")["brief"]["size_mm"]),
    ]:
        step = dict(op="constrain", **{field: value})
        changed = module_trials.patched(read(parent / "input.json"), [step])
        if not target.exists():
            design(exe, changed, target)
        assert changed == read(target / "input.json")
        if (target / "change.json").exists():
            assert read(target / "edit/session.json")["step"]["changes"] == [step]
            continue
        proof = module_trials.exchange(
            exe, parent, target, dict(changes=[step]), bpe, api
        )
        assert set(proof["checks"].values()) == {"PASS"}
        agreement = compare(parent / "package", target / "package")
        assert not agreement["changed_parts"] and agreement["same_stack"]
        save(target / "change.json", proof)
    # Explicitly releasing a constraint and omitting dimensions from the
    # start must produce the same board and manufacturing data.
    a, b = [read(f / "package/receipt.json") for f in (free, released)]
    assert a["board"] == b["board"]
    assert (
        "sizing" not in a["execution"]["brief"]
        and b["execution"]["brief"]["sizing"] == {}
    )
    for k in a["entries"]:
        if k.startswith("cam/") or k in ("design.json", "sizing.json"):
            assert a["entries"][k] == b["entries"][k]
    reject = {}
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as p:
        try:
            c = branch_048.Client(p)
            q = read(fixed / "input.json")
            rev = c.open_detail(q)["revision"]
            for name, fields, reason in [
                ("null", dict(sizing=None), "E_HDI_INPUT"),
                (
                    "conflict",
                    dict(size_mm=q["brief"]["size_mm"], sizing={}),
                    "E_SIZING",
                ),
                ("too_small", dict(sizing={"max_mm": [32, 25]}), "E_LAYOUT"),
                ("unreachable", dict(layout={"banks": []}), "E_LAYOUT"),
            ]:
                step = {"from": rev, "changes": [dict(op="constrain", **fields)]}
                reply = c.call(dict(op="review_move", step=step, preview=True))
                assert (
                    reply["ok"] is False
                    and not reply["committed"]
                    and reply["head"] == rev
                )
                assert reason in reply["rejection"], reply.get("rejection")
                reject[name] = dict(step=step, reason=reply["rejection"])
            branch_048.bound_files(c.get(rev), fixed / "package")
            assert c.call(dict(op="review_close", revision=rev))["status"] == "closed"
            save(
                root / "rejected.json",
                dict(rejected=reject, parent=rev, mcp=api.pipe_cost(c.rows)),
            )
        finally:
            p.stdin.close()


def edited_checks(edit, receipt, digest, witness):
    """Link the independent inspection to the cold child, including its CAM."""
    fab, chain = witness["fabrication"], witness["lineage"]
    identity = fab["identity"]
    assert identity["parent"] == chain["parent"] == receipt["parent"] == edit["undo"]
    assert (
        identity["revision"] == chain["child"] == receipt["revision"] == edit["edited"]
    )
    assert identity["board"] == receipt["board"]
    assert identity["receipt_sha256"] == digest
    assert (
        identity["design_sha256"]
        == chain["cold_digest"]
        == receipt["entries"]["design.json"]
    )
    assert identity["manifest_sha256"] == receipt["entries"]["cam/manifest.json"]
    assert edit["move"] == receipt["moves"]
    assert sorted(edit["nets"]) == sorted(chain["changed"])
    assert edit["unchanged"] == chain["unchanged"]
    assert fab["connected"] is True
    checks = {k: v["status"] for k, v in fab["checks"].items()}
    assert (
        set(checks) == {"M09", "M10", "M11"}
        and checks == edit["independent_process_recheck"]
    )
    for key in ("l2", "geometry_drc", "cam"):
        checks[key] = fab[key]["status"]
    assert set(checks.values()) == {"PASS"}
    return checks


def link_sessions(root, folder, row, frozen):
    """Tie edits, independent replays and undo results to the inspected package."""
    index = read(folder / "package/receipt.json")
    rev = index["revision"]
    if "mcp" in row:
        mcp = row["mcp"]
        assert mcp["revision"] == rev and mcp["receipt"] == row["receipt"]
        assert mcp.get("swd") == row.get("swd")
        assert mcp["totals"] == api.pipe_cost(mcp["calls"])
        for part in mcp["reads"]:
            assert index["entries"][part["name"]] == part["digest"]
    for key, name in [("change", "edit"), ("variant", "variant")]:
        if key not in row:
            continue
        action = row[key]
        session = folder / name
        log = read(session / "session.json")
        parent = root / log["parent"]
        assert parent.resolve().parent == root.resolve()
        before = read(parent / "package/receipt.json")
        after = layout_quality.checked(session / "cold")
        witness = read(session / "independent.json")
        assert witness["identity"] == witness["fabrication"]["identity"]
        identity = witness["identity"]
        assert (
            identity["receipt_sha256"]
            == sha(session / "cold/receipt.json")
            == log["cold"]["receipt_sha256"]
        )
        assert (
            before["revision"]
            == log["step"]["from"]
            == log["restored"]["revision"]
            == action["restored"]
            == after["parent"]
        )
        assert (
            after["revision"]
            == identity["revision"]
            == action["revision"]
            == log["committed"]["head"]
        )
        assert (
            len(index["entries"]) == action["files"]
            and index["entries"] == after["entries"]
        )
        assert action["mcp"] == api.pipe_cost(log["transport"])
        assert witness["fabrication"]["connected"] is True
        assert identity["design_sha256"] == after["entries"]["design.json"]
        assert identity["manifest_sha256"] == after["entries"]["cam/manifest.json"]
        assert action["checks"] == module_trials._edit_checks(witness)
        assert action["checks"] == row["checks"] and all(
            v == "PASS" for v in action["checks"].values()
        )
        action["identical_entries"] = len(after["entries"])
        action["replay_receipt"] = identity["receipt_sha256"]
    if "transaction" in row:
        t = row["transaction"]
        assert frozen == t["frozen"] == t["frozen_after"]
        edit = t["edit"]
        replay = read(folder / "edit/replay.json")
        after = layout_quality.checked(folder / "edit/cold")
        assert edit["undo"] == rev == after["parent"]
        assert edit["edited"] == after["revision"] == replay["expected"]
        assert replay["package"] == index["execution"]
        assert replay["moves"] == edit["move"]
        edit["replay_receipt"] = sha(folder / "edit/cold/receipt.json")
        edit["checks"] = edited_checks(
            edit,
            after,
            edit["replay_receipt"],
            read(folder / "edited-independent.json"),
        )
        edit["replay_entries"] = len(after["entries"])
        if (folder / "move-cost.json").is_file():
            data = read(folder / "move-cost.json")
            assert data["child"] == edit["edited"] and data["restored"] == rev
            for key in ("net", "files"):
                assert data[key]["mcp"] == api.pipe_cost(data[key]["calls"])
            row["move_cost"] = data


def move_cost(exe, source, net, frozen):
    """Compare net selection with fetching both full designs on the same branch."""
    proof = read(source / "transaction.json")
    log = read(source / "edit/summary.json")
    assert proof["frozen_after"] == proof["frozen"] == frozen
    assert proof["on_net"] == net
    costs = {}
    for mode in ("net", "files"):
        folder = source / ("move-" + mode)
        if not (folder / "daily.json").is_file():
            folder.mkdir(exist_ok=True)
            api.daily_move(exe, folder, source, net, compact=mode == "net")
        day = read(folder / "daily.json")
        assert day["frozen"] == day["frozen_after"] == frozen
        assert day["net"] == net
        assert day.get("failed", []) == log["failed"]
        assert [day["step"]] == proof["edit"]["move"]
        assert day["restored"]["revision"] == proof["edit"]["undo"]
        assert day["updated"]["revision"] == proof["edit"]["edited"]
        assert day["mcp"] == api.pipe_cost(day["transport"])
        assert all(not row["error"] for row in day["transport"])
        costs[mode] = dict(mcp=day["mcp"], calls=day["transport"])
        if mode == "net":
            assert api.validate_impact(day, source) == proof["edit"]["edited"]
            costs["negative"] = api.impact_negatives(day, source)
    costs["rejected_previews"] = log["failed"]
    costs["child"] = proof["edit"]["edited"]
    costs["restored"] = proof["edit"]["undo"]
    return costs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--case", dest="names", action="append", choices=sorted(sources()))
    p.add_argument(
        "--detail",
        action="store_true",
        help="cold rebuild selected designs with detail=true",
    )
    p.add_argument(
        "--mesh",
        action="store_true",
        help="cold native replay on all declared thermal cases",
    )
    p.add_argument(
        "--heat-check",
        action="store_true",
        help="Include --mesh and cross-check all mixed capture grids with the CAM thermal network",
    )
    p.add_argument(
        "--mcp",
        action="store_true",
        help="repeat projects with connector declarations via inspect",
    )
    p.add_argument(
        "--edits", action="store_true", help="test two serial-board label edits"
    )
    p.add_argument(
        "--limits",
        action="store_true",
        help="edit outlines and reject invalid changes. Select serial, serial-free and serial-bound",
    )
    p.add_argument(
        "--replay-variant",
        action="append",
        default=[],
        choices=sorted(read(SOURCE / "variants.json")),
        help="apply the declared patch by MCP, compare with a new build, then verify rollback. Select the base as well.",
    )
    p.add_argument("--move", nargs=2, metavar=("CASE", "NET"))
    p.add_argument(
        "--compare-move-cost",
        action="store_true",
        help="Repeat --move via MCP using net selection and complete files",
    )
    a = p.parse_args()
    if a.heat_check:
        a.mesh = True
    if a.compare_move_cost and not a.move:
        p.error("--compare-move-cost requires --move")
    inputs = sources()
    # Leave historical blockers opt-in. Always exercise both board families,
    # including an explicit envelope and an unconstrained outline.
    names = a.names or [
        "control-original",
        "control-headers",
        "control-swd",
        "control-swd-mid",
        "control-swd-guide",
        "serial-headers",
        "serial",
        "serial-bound",
        "serial-free",
        "serial-even",
        "serial-matched",
        "serial-legend",
        "serial-side",
    ]
    selected = set(names)

    def required(flag, *cases):
        if flag and (missing := set(cases) - selected):
            p.error(f"missing --case {', '.join(sorted(missing))}")

    required(a.edits, "serial-free")
    required(a.limits, "serial", "serial-bound", "serial-free")
    if a.move:
        required(True, a.move[0])
    for name in a.replay_variant:
        required(True, name, read(SOURCE / "variants.json")[name]["base"])
    assert os.name == "nt" and __debug__
    os.environ["AIEDA_LIBRARY"] = str(Path("library").resolve())
    root = a.root
    exe = a.exe.resolve()
    frozen = baseline(root, exe)
    bpe = hardware_037.tokenizer()
    session = psutil.Process()
    pool = sorted(session.cpu_affinity())
    failed = set()
    for name in names:
        q = inputs[name]
        session.cpu_affinity(pool[: q["common"]["budget"]["logical_cpus"]])
        folder = root / name.replace("-", "_")
        if not folder.exists():
            design(exe, q, folder)
        assert q == read(folder / "input.json") and frozen == api.fingerprint(exe)
        if not read(folder / "cost.json")["within_budget"]:
            failed.add(name)
            continue
        if not (folder / "package/receipt.json").is_file():
            failed.add(name)
            target = folder / "blocked-session.json"
            if a.mcp and not target.exists():
                brief = read(folder / "stdout.json")
                patch = brief.get("next", {}).get("retry_patch", {})
                if brief.get("status") == "blocked" and "diagnostic" in patch:
                    save(target, blocked_session(exe, q, folder, frozen))
            continue
        follow(exe, q, folder, bpe, a.detail, a.mesh)
        if (
            a.mcp
            and q["brief"].get("layout", {}).get("connectors")
            and (folder / "package/receipt.json").is_file()
            and not (folder / "mcp.json").exists()
        ):
            save(folder / "mcp.json", read_session(exe, q, folder))
        assert frozen == api.fingerprint(exe)
    if a.edits and "serial-free" not in failed:
        for suffix, text in (("short", "5V DC"), ("long", "5V POWER")):
            dest = root / ("serial_" + suffix)
            if not (dest / "change.json").exists():
                modify(exe, dest, bpe, root / "serial_free", {"V5": text})
    if a.limits and not failed.intersection({"serial", "serial-free", "serial-bound"}):
        limits_session(exe, root, bpe)
    for name in a.replay_variant:
        spec = read(SOURCE / "variants.json")[name]
        base = spec["base"]
        assert name in names and base in names
        if name in failed or base in failed:
            continue
        target = root / name.replace("-", "_")
        parent = root / base.replace("-", "_")
        saved = target / "variant.json"
        if not saved.is_file():
            proof = module_trials.exchange(
                exe,
                parent,
                target,
                {"changes": spec["changes"]},
                bpe,
                api,
                session="variant",
            )
            assert set(proof["checks"].values()) == {"PASS"}
            compare(parent / "package", target / "package")
            save(saved, proof)
        log = read(target / "variant/session.json")
        assert log["step"]["changes"] == spec["changes"]
        assert log["step"]["from"] == read(parent / "package/receipt.json")["revision"]
    if a.move and a.move[0] not in failed:
        name, net = a.move
        source = root / name.replace("-", "_")
        assert source.name in {v.replace("-", "_") for v in names}
        if (source / "transaction.json").exists():
            assert read(source / "transaction.json")["on_net"] == net
        else:
            api.transaction(
                exe,
                read(source / "input.json"),
                source,
                bpe,
                net,
                existing=(source / "edit/summary.json").exists(),
                local=True,
            )
        if a.mesh and not (source / "edit/meshes.json").exists():
            module_trials.edit_meshes(exe, source, api)
        if a.compare_move_cost:
            save(source / "move-cost.json", move_cost(exe, source, net, frozen))
    report = dict(
        frozen=frozen,
        tokenizer="o200k_base" if bpe else None,
        measured=False,
        qualified=False,
        official=False,
        cases={},
    )
    for src in sorted(root.glob("*/input.json")):
        folder = src.parent
        heat_exe = (
            exe if a.heat_check and folder.name.replace("_", "-") in selected else None
        )
        row = summary(root, folder, heat_exe=heat_exe)
        for key in ("mcp", "change", "variant", "transaction"):
            if (folder / (key + ".json")).exists():
                row[key] = read(folder / (key + ".json"))
        if row.get("written"):
            link_sessions(root, folder, row, frozen)
        elif (folder / "blocked-session.json").exists():
            row["blocked_session"] = read(folder / "blocked-session.json")
            check_blocked(row, row["blocked_session"], frozen)
        report["cases"][folder.name] = row
    assert frozen == api.fingerprint(exe)
    if (root / "rejected.json").exists():
        report["negative"] = read(root / "rejected.json")
    save(root / "study.json", report)
    bad = {
        k: {
            **v.get("checks", v.get("diagnostic", {})),
            **{
                name: v[name]["status"]
                for name in ("mesh", "edited_mesh", "heat", "edited_heat")
                if name in v
            },
        }
        for k, v in report["cases"].items()
        if not v.get("independent_pass")
        or any(
            v.get(name, {}).get("status", "screened") != "screened"
            for name in ("mesh", "edited_mesh", "heat", "edited_heat")
        )
        or v.get("design", {}).get("thermal")
        and v["design"]["thermal"]["status"] != "screened"
    }
    if bad:
        raise SystemExit(f"Unresolved cases in study.json: {bad}")


if __name__ == "__main__":
    main()
