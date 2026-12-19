"""Fixed-pin motion and opposite-face test access on frozen declarations."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from common_024 import read, save, sha
import hardware_037
import module_layers as layers
import module_probe as probe
import module_supply as supply
import module_trials as trials


PRIOR = Path("output/composition-modules/probe-motion")
BOUNDS = (
    (30, 28),
    (32, 30),
    (34, 28),
    (36, 30),
    (38, 30),
    (38, 34),
    (40, 32),
    (42, 30),
    (42, 34),
    (44, 34),
    (46, 30),
    (46, 36),
    (48, 36),
    (50, 32),
    (50, 36),
    (52, 36),
    (54, 40),
    (56, 42),
    (36, 46),
    (32, 40),
)


def sweep_inputs():
    cases = supply.inputs()[0]
    return {
        f"{k}_{w}_{h}": layers.change(cases[k], size_mm=[w, h])
        for k in (
            "sources",
            "shunt",
            "filtered",
            "resistive",
            "direct",
            "micro",
            "single",
            "precision",
        )
        for w, h in BOUNDS
    }


def prepare(root, api, before):
    assert __debug__ and not root.exists()
    original = read(PRIOR / "freeze.json")
    prior = api.fingerprint(before)
    assert prior["library_json"] == original["frozen"]["library_json"]
    jobs = sweep_inputs()
    save(
        root / "freeze.json",
        dict(
            before=prior,
            layer_sizes={k: layers.patterns.digest(q) for k, q in jobs.items()},
            prior_moves=sha(PRIOR / "frozen.json"),
            inputs=original["inputs"],
            steps=probe.STEPS,
            fixture_review=True,
        ),
    )
    layers.sweep(root, api, {}, before, jobs=jobs, prior=True)
    assert api.fingerprint(before) == prior


def start(root, api, exe):
    plan = read(root / "freeze.json")
    assert "frozen" not in plan and (root / "sizes-before.json").is_file()
    plan["frozen"] = api.fingerprint(exe)
    assert plan["frozen"]["library_json"] == plan["before"]["library_json"]
    assert plan["frozen"]["executable"] != plan["before"]["executable"]
    save(root / "freeze.json", plan)


def scan_moves(root, api, exe):
    plan = read(root / "freeze.json")
    program = plan["frozen"]
    assert api.fingerprint(exe) == program
    bpe = hardware_037.tokenizer()
    prior = read(PRIOR / "frozen.json")
    jobs = probe.inputs()
    rows = {}
    for key, q in jobs.items():
        folder = root / key
        result = trials._two_face_project(exe, folder, q, api, bpe, program)
        session = probe.inspect_sessions(q, exe, api, result["revision"])
        save(folder / "session.json", session)
        old = prior[key]
        if old["direct"]["ok"]:
            trials._same_files(folder / "package", PRIOR / key / "package")
        events = {}
        for i, trial in enumerate(session["previews"]):
            if not trial["reply"]["ok"]:
                continue
            if old["direct"]["ok"]:
                a = old["session"]["previews"][i]["reply"]
                if a["ok"] and trial["reply"]["revision"] == a["revision"]:
                    continue
            step = dict(trial["step"])
            step.pop("from")
            label = f"shift_{i}"
            events[label] = trials.exchange(exe, folder, folder, step, bpe, api, label)
        rows[key] = dict(result=result, events=events)
    save(root / "moves.json", rows)
    assert api.fingerprint(exe) == program


def generate(root, api, exe, before):
    plan = read(root / "freeze.json")
    old = read(root / "sizes-before.json")
    now = read(root / "sizes.json")
    bpe = hardware_037.tokenizer()
    docs = {}
    for key, q in sweep_inputs().items():
        if old[key]["reply"].get("failure") != "access_or_geometry":
            continue
        folder = root / "access" / key
        prior = root / "prior" / (key + ".json")
        if not prior.exists():
            first, cost = api.measure(before, dict(q, detail=True), None, bpe)
            save(prior, dict(reply=first, cost=cost))
        assert read(prior)["reply"]["failure"] == old[key]["reply"]["failure"]
        if now[key]["reply"].get("written"):
            fresh = trials._two_face_project(exe, folder, q, api, bpe, plan["frozen"])
            assert fresh["revision"] == now[key]["reply"]["revision"]
            docs[key] = fresh
    save(root / "access.json", docs)
    assert (
        api.fingerprint(before) == plan["before"]
        and api.fingerprint(exe) == plan["frozen"]
    )


def bind_exit(parent, before, after, old, new):
    """Rebuild the three affected strokes without invoking the Rust generator."""
    record = new["impact"]["surface_estimate"]
    (action,) = record["repairs"]
    assert action["kind"] == "pad_exit"
    assert new["surface_estimate"] == dict(
        exit_repairs=1, probe_repairs=0, pending_nets=0
    )
    assert action["tested"] == record["tried"] and 0 < action["tested"] <= 32
    assert old["impact"]["surface_estimate"]["pending"][action["net"]]["slits"] > 0
    assert (
        new["expanded"] - record["tried"]
        == old["expanded"] - old["impact"]["surface_estimate"]["tried"]
    )
    assert {k: v for k, v in before.items() if k not in ("key", "routes")} == {
        k: v for k, v in after.items() if k not in ("key", "routes")
    }

    def net(runs):
        (row,) = [r for r in runs if r["net"] == action["net"]]
        return row

    orig = net(parent["routes"])
    runs = deepcopy(before["routes"])
    current = net(runs)
    assert current["probe"] == orig["probe"] and current["vias"] == orig["vias"]
    indices = action["indices"]
    assert len(set(indices)) == 3 and indices[1] == indices[0] + 1
    a, b, host = action["old"]
    x, y, short = action["new"]
    assert host in orig["lines"] and a not in orig["lines"] and b not in orig["lines"]
    assert a[0] == x[0] and a[1] == b[0] and x[1] == y[0]
    assert b[1] in host[:2] and y[1] in short[:2]
    assert all(line[2] == host[2] for line in (a, b, x, y, short))
    index = host.index(b[1])
    assert host[1 - index] == short[1 - index] and short[index] == y[1]
    (same,) = [k for k in (0, 1) if host[0][k] == host[1][k]]
    assert short[index][same] == host[index][same]
    lo, hi = sorted([p[1 - same] for p in host[:2]])
    assert lo < short[index][1 - same] < hi
    for i, deleted, added in zip(indices, action["old"], action["new"], strict=True):
        assert 0 <= i < len(current["lines"]) and current["lines"][i] == deleted
        current["lines"][i] = added
    assert runs == after["routes"]
    delta = deepcopy(old["delta"])
    delta["segments_added"] += 1
    delta["segments_retained"] -= 1
    assert new["delta"] == delta


def retained(root, api, exe):
    """Confirm all byte-identical previews again on the new program."""
    from tempfile import TemporaryDirectory
    from shutil import copytree

    plan = read(root / "freeze.json")
    assert plan["frozen"] == api.fingerprint(exe)
    prior = read(PRIOR / "frozen.json")
    bpe = hardware_037.tokenizer()
    saved = {}
    with TemporaryDirectory(dir="build") as scratch:
        scratch = Path(scratch).resolve().relative_to(Path.cwd())
        for key, parent in prior.items():
            if "session" not in parent:
                continue
            folder = scratch / key
            copytree(root / key / "package", folder / "package")
            current = read(root / key / "session.json")
            for idx, (a, b) in enumerate(
                zip(parent["session"]["previews"], current["previews"], strict=True)
            ):
                if (
                    not b["reply"]["ok"]
                    or a["reply"]["revision"] != b["reply"]["revision"]
                ):
                    continue
                step = dict(b["step"])
                step.pop("from")
                label = f"frozen_{idx}"
                result = trials.exchange(exe, root / key, folder, step, bpe, api, label)
                trials._same_files(
                    PRIOR / key / label / "cold", folder / label / "cold"
                )
                saved[key + "/" + label] = dict(
                    result=result, session=read(folder / label / "session.json")
                )
            print("confirmed", key, len(saved), flush=True)
    assert plan["frozen"] == api.fingerprint(exe)
    save(root / "retained.json", saved)


def motions(root, api):
    confirmed = read(root / "retained.json")
    plan = read(root / "freeze.json")
    jobs = probe.inputs()
    base = read(PRIOR / "frozen.json")
    first = read(PRIOR / "edits.json")
    slots = read(root / "moves.json")
    assert slots.keys() == jobs.keys() == base.keys()
    assert (
        plan["prior_moves"] == sha(PRIOR / "frozen.json")
        and plan["steps"] == probe.STEPS
    )
    parents = trials._audit_projects(
        root, api, [(k, q, slots[k]["result"], plan["frozen"]) for k, q in jobs.items()]
    )
    assert all(set(c.values()) == {"PASS"} for c in parents.values())
    stats = Counter()
    cost = []
    extra = []
    events = []
    new_results = {}
    failed = {}
    repaired = {}
    for k, row in slots.items():
        path = root / k
        original = base[k]
        head = row["result"]["revision"]
        session = read(path / "session.json")
        probe.session(session, api, path, head)
        todo = set(row["events"])
        if "session" in original:
            trials._same_files(path / "package", PRIOR / k / "package")
            cost.extend(session["transport"])
            stats["matched_parents"] += 1
        else:
            extra.extend(session["transport"])
            stats["added_parents"] += 1
        for idx, now in enumerate(session["previews"]):
            v = now["reply"]
            label = f"shift_{idx}"
            tag = f"{k}/frozen_{idx}"
            comparable = "session" in original
            prior = original["session"]["previews"][idx] if comparable else None
            old = prior["reply"] if comparable else {}
            if comparable:
                assert prior["step"] == now["step"]
                if not old["ok"]:
                    assert not v["ok"]
                    stats["retained_rejects"] += 1
                    if old["rejection"] != v["rejection"]:
                        stats["specific_reasons"] += 1
                else:
                    checks = first[tag]["checks"]
                    stats["prior_accepted"] += 1
                    stats["prior_pass"] += int(set(checks.values()) == {"PASS"})
            if not v["ok"]:
                if not comparable:
                    stats["new_parent_rejected"] += 1
                if v["rejection"] == "E_HDI fixed probe clearance":
                    assert (
                        not v["candidate"]["written"]
                        and not v["candidate"]["artifacts"]
                    )
                    issue = v["candidate"]["probe_conflict"]
                    assert issue["net"] == v["blocked"] and issue["margin_um"] < 0
                    assert v["candidate"]["risk"] == "fixture_conflict"
                    suggested = v["next"]
                    assert suggested["op"] == "review_move" and suggested["preview"]
                    smaller = [int(a / 2) for a in now["step"]["shifts"][0]["delta_um"]]
                    assert suggested["step"] == probe.step(head, smaller)
                    (match,) = [
                        r for r in session["previews"] if r["step"] == suggested["step"]
                    ]
                    if old.get("ok"):
                        contact = read(PRIOR / tag / "independent.json")["fabrication"][
                            "checks"
                        ]["M11"]["contacts"][issue["net"]]
                        assert list(contact["at_um"]) == issue["at_um"]
                        assert contact["nominal"]["minimum_um"] == issue["margin_um"]
                        assert contact["nominal"]["feature"] == "part/" + issue["part"]
                        assert first[tag]["checks"]["M11"] == "FAIL"
                        assert match["reply"]["ok"]
                        failed[tag] = dict(
                            issue=issue, retry=match["reply"]["revision"]
                        )
                elif old.get("ok"):
                    raise AssertionError((tag, v["rejection"]))
                continue
            if comparable:
                stats["accepted"] += 1
            if comparable and not probe.changed(prior, now):
                receipt = confirmed.pop(tag)
                saved = receipt["result"]
                probe.inspect_child(
                    PRIOR / k,
                    f"frozen_{idx}",
                    now,
                    saved,
                    api,
                    log=receipt["session"],
                    parent_root=root,
                )
                assert saved["checks"] == first[tag]["checks"]
                events.append(saved)
                stats["retained_files"] += saved["files"] + 1
                assert saved["revision"] == v["revision"]
                assert saved["checks"]["M11"] == "PASS"
                assert v.get("surface_estimate") == old.get("surface_estimate")
                stats["retained_heads"] += 1
            else:
                saved = row["events"][label]
                todo.remove(label)
                proof = probe.inspect_child(path, label, now, saved, api)
                events.append(saved)
                stats["cold_files"] += saved["files"] + 1
                if comparable:
                    before = read(PRIOR / tag / "cold/design.json")
                    after = read(path / label / "cold/design.json")
                    original_board = read(path / "package/design.json")
                    bind_exit(original_board, before, after, old, v)
                    assert (
                        first[tag]["checks"]["M09"] == "UNKNOWN"
                        and proof["status"] == "PASS"
                    )
                    repaired[tag] = dict(
                        paths=v["impact"]["surface_estimate"]["tried"],
                        old_paths=old["impact"]["surface_estimate"]["tried"],
                    )
                else:
                    new_results[tag] = saved["checks"]
            success = set(saved["checks"].values()) == {"PASS"}
            stats["pass" if comparable else "new_parent_pass"] += int(success)
            if not success:
                raise AssertionError((tag, saved["checks"]))
        assert not todo
    assert not confirmed
    assert set(failed) == read(PRIOR / "summary.json")["contact_failures"].keys()
    return dict(
        stats=dict(stats),
        blocked=failed,
        repaired=repaired,
        new_parent_results=new_results,
        sessions=api.pipe_cost(cost),
        extra_sessions=api.pipe_cost(extra),
        baseline=read(PRIOR / "summary.json")["cost"]["frozen"]["preview_session"],
        cold=probe.cli(v["cold"] for v in events),
        confirmation=probe.accumulate(v["mcp"] for v in events),
    )


def back_check(src, design, proof):
    b = src["board"]
    assert not b["probes"] and design["board"] == dict(
        b, probes=proof["board"]["probes"]
    )
    assert not src["open"] and not proof["missing"]
    assert (
        proof["checks"] <= proof["budget"]
        and proof["drill_pressure_audit"]["worst"]["clear"]
    )
    assert proof["key"] == design["key"] and proof["base_key"] == src["key"]
    assert (
        proof["routes"] == design["routes"] and proof["contacts"] == design["contacts"]
    )
    assert proof["search_reserve_um"] == 170
    for r, t in zip(src["routes"], design["routes"], strict=True):
        assert r["net"] == t["net"] and r["vias"] == t["vias"]
        assert r["lines"] == t["lines"][: len(r["lines"])]
    (extra,) = [a for a in proof["added"] if "from_terminal" in a]
    (expected,) = [r for r in design["routes"] if r["net"] == extra["net"]]
    name, pin = extra["from_terminal"].rsplit(".", 1)
    (part,) = [p for p in b["parts"] if p["id"] == name]
    (site,) = [s for s in part["package"]["sites"] if s[0] == pin]
    terminal = part["package"]["lands"][site[4]]
    x, y = site[3]
    if part["bottom"]:
        x = -x
    for _ in range(part["rot"] // 90):
        x, y = -y, x
    assert extra["from"] == [part["at"][0] + x, part["at"][1] + y]
    assert terminal["pth_um"][2] > 0 and part["bind"][pin] == extra["net"]
    assert extra["layer"] == (1 if part["bottom"] else len(b["copper"]))
    assert [extra["at"], extra["layer"]] == expected["probe"]
    assert [extra["from"], extra["at"], extra["layer"]] == expected["lines"][-1]
    assert 0 < extra["added_um"] <= 6000
    return extra


def controls(root, api, exe=None):
    key = "dual_50_36"
    parent = read(PRIOR / key / "blocked.json")["detail"]
    original = parent["review"]["candidate"]
    folder = root / key / "package"
    design = read(folder / "design.json")
    source = read(folder / "source.json")
    result = read(folder / "review.json")["candidate"]
    assert parent["design"] == source
    contact = back_check(source, design, result)
    assert original["missing"] == [contact["net"]]
    assert (
        original["fixture"] == result["fixture"]
        and original["budget"] == result["budget"]
    )
    q = dict(
        op="power_access",
        board=source["board"],
        routes=source["routes"],
        fixture=original["fixture"],
        nets=original["nets"],
        detail=True,
        repair=True,
        search_reserve_um=result["search_reserve_um"],
    )
    cases = {
        "ordinary": q,
        "top": dict(q, fixture=dict(q["fixture"], face="top")),
        "exclude": dict(
            q,
            fixture=dict(
                q["fixture"],
                no_access=[[contact["layer"], contact["from"], [14000, 14000]]],
            ),
        ),
        "budget": dict(q, budget=1),
        "repair_off": dict(q, repair=False),
    }
    file = root / key / "control.json"
    if exe:
        bpe = hardware_037.tokenizer()
        rows = {}
        for name, query in cases.items():
            reply, cost = api.measure(exe, query, None, bpe)
            rows[name] = dict(
                input=layers.patterns.digest(query), reply=reply, cost=cost
            )
        save(file, rows)
    rows = read(file)
    assert rows.keys() == cases.keys()
    for k, query in cases.items():
        row = rows[k]
        assert row["input"] == layers.patterns.digest(query)
        v = row["reply"]
        assert v["checks"] <= v["budget"] and not v["cam"]
        if k == "ordinary":
            for name in (
                "key",
                "base_key",
                "routes",
                "added",
                "contacts",
                "missing",
                "checks",
                "blocked",
                "fixture",
            ):
                assert v[name] == result[name]
        else:
            assert not v["ok"] and v["status"] == "missing_access"
            assert contact["net"] in v["missing"]
            if k == "budget":
                assert v["checks"] == v["budget"] == 1
            if k == "repair_off":
                assert v["checks"] == 0 and v["routes"] == source["routes"]
    return dict(
        contact=contact,
        checks=result["checks"],
        before=original["checks"],
        negative=len(rows) - 1,
        cost=probe.cli(row["cost"] for row in rows.values()),
    )


def totals(summary):
    return dict(
        Counter(
            status if isinstance(status, str) else "+".join(sorted(status))
            for status in summary.values()
        )
    )


def review_boards(root, api):
    plan = read(root / "freeze.json")
    jobs = sweep_inputs()
    a = layers.sweep(root, api, {}, jobs=jobs, prior=True)
    b = layers.sweep(root, api, {}, jobs=jobs)
    old, new = (read(root / name) for name in ("sizes-before.json", "sizes.json"))
    docs = read(root / "access.json")
    records = trials._audit_projects(
        root,
        api,
        [("access/" + k, jobs[k], row, plan["frozen"]) for k, row in docs.items()],
    )
    transitions = Counter()
    common = 0
    extra = {}
    reruns = {}
    denied = {}
    for k, q in jobs.items():
        first, last = old[k]["reply"], new[k]["reply"]
        if a[k] != b[k]:
            transitions[k] = [a[k], b[k]]
        if first.get("written") and last.get("written"):
            common += int(first["receipt_sha256"] == last["receipt_sha256"])
        if not last.get("written"):
            denied[k] = dict(
                reason=b[k], nets=last.get("open"), location=last.get("location")
            )
        if first.get("failure") != "access_or_geometry":
            continue
        folder = root / "access" / k
        detail = read(root / "prior" / (k + ".json"))["reply"]
        candidate = detail["review"]["candidate"]
        assert not detail["written"] and not detail["open"] and candidate["missing"]
        if not last.get("written"):
            assert k not in docs
            continue
        assert records["access/" + k] == docs[k]["checks"]
        package = folder / "package"
        assert sha(package / "receipt.json") == last["receipt_sha256"]
        src = read(package / "source.json")
        assert src == detail["design"]
        proof = read(package / "review.json")["candidate"]
        design = read(package / "design.json")
        assert proof["fixture"] == candidate["fixture"]
        assert proof["budget"] == candidate["budget"]
        extra[k] = back_check(src, design, proof)
        assert extra[k]["net"] in candidate["missing"]
        assert set(docs[k]["checks"].values()) == {"PASS"}
        reruns[k] = [candidate["checks"], proof["checks"]]
    assert extra.keys() == docs.keys()
    return dict(
        original=totals(a),
        current=totals(b),
        common_receipts=common,
        diff=dict(transitions),
        contacts=extra,
        checks=reruns,
        blocked=denied,
        before_cost=probe.cli(z["cost"] for z in old.values()),
        after_cost=probe.cli(z["cost"] for z in new.values()),
        confirmation_cost=probe.cli(z["cost"] for z in docs.values()),
    )


def summary(root, api):
    assert __debug__
    plan = read(root / "freeze.json")
    assert (
        plan["fixture_review"]
        and plan["frozen"]["library_json"] == plan["before"]["library_json"]
    )
    assert plan["frozen"]["executable"] != plan["before"]["executable"]
    return dict(
        frozen=plan["frozen"],
        before=plan["before"],
        boards=review_boards(root, api),
        moves=motions(root, api),
        controls=controls(root, api),
        diagnostic=diagnoses(root, api),
        scope="Development, independent software readback. Fixture forces, stubs, temperature and production not qualified.",
    )


def study(root, api, exe, before):
    prepare(root, api, before)
    start(root, api, exe)
    scan_moves(root, api, exe)
    retained(root, api, exe)
    controls(root, api, exe)
    diagnoses(root, api, exe, before)
    layers.sweep(root, api, {}, exe, jobs=sweep_inputs())
    generate(root, api, exe, before)
    report = summary(root, api)
    save(root / "summary.json", report)
    return report


def audit(root, api):
    report = summary(root, api)
    assert report == read(root / "summary.json")
    return report


def diagnoses(root, api, exe=None, before=None):
    import subprocess
    from branch_048 import Client

    q = sweep_inputs()["direct_32_30"]
    result = {}
    plan = read(root / "freeze.json")
    path = root / "diagnostics.json"
    if exe:
        logs = {}
        for tag, program in (("before", before), ("frozen", exe)):
            assert api.fingerprint(program) == plan[tag]
            with subprocess.Popen(
                [program, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
            ) as proc:
                try:
                    client = Client(proc)
                    blocked = client.call(q)
                    info = client.call(blocked["next"])
                    invalid = dict(blocked["next"], diagnostic_sha256="0" * 64)
                    client.call(invalid, fail=True)
                    logs[tag] = dict(
                        query=layers.patterns.digest(q),
                        blocked=blocked,
                        reply=info,
                        transport=client.rows,
                    )
                finally:
                    proc.stdin.close()
        save(path, logs)
    logs = read(path)
    assert set(logs) == {"before", "frozen"}
    for tag, row in logs.items():
        assert row["query"] == layers.patterns.digest(q)
        blocked = row["blocked"]
        assert (
            not blocked["ok"] and blocked["open"] == ["B1"] and not blocked["artifacts"]
        )
        assert blocked["next"]["op"] == "project_read"
        reply = row["reply"]
        assert (
            reply["project_status"] == "blocked"
            and not reply["artifacts"]
            and not reply["written"]
        )
        assert reply["independent_review"] == "UNKNOWN" and not reply["qualified"]
        info = reply["diagnostic"]
        assert info["diagnostic_sha256"] == blocked["next"]["diagnostic_sha256"]
        assert [x["error"] for x in row["transport"]] == [False, False, True]
        assert [x["op"] for x in row["transport"]] == [
            "hardware_project",
            "project_read",
            "project_read",
        ]
        result[tag] = dict(
            nets=len(info["pads_um_layer"]), cost=api.pipe_cost(row["transport"][:2])
        )
    a, b = (
        logs[k]["reply"]["diagnostic"]["pads_um_layer"] for k in ("before", "frozen")
    )
    assert len(a) > 1 and b == {"B1": a["B1"]}
    return result
