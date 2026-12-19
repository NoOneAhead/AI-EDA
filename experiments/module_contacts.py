"""Contact-grid tests for the existing four-layer module studies."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import module_heat as heat
import module_trials as trials
import refined_056
from common_024 import enc, read, save, sha

STUDIES = Path("output/composition-modules")
PRIOR = STUDIES / "portfolio-study"
STRESSES = STUDIES / "variation-study"
CORPUS = STUDIES / "contact-study"


def check_sweep(root, api, exe=None):
    """Rebuild the old mesh requests, including original failures and extra boundary cases."""
    frozen = read(root / "freeze.json")["frozen"]
    if exe:
        assert frozen == api.fingerprint(exe)
    bpe = api.hardware_037.tokenizer()
    scenarios = read(STRESSES / "cooling/input.json")["stress_cases"]
    summary = []
    for name in ("combo", "small", "reserve"):
        folder = PRIOR / name / "package"
        live, source, receipt, _ = heat.geo.package(folder)
        _, geo = heat.geo.topology(live, heat.geo.rb.contents(folder / "cam"))
        idx = source["thermal_sensitivity"]["case"]
        before = read(STRESSES / "references" / name / "contacts.json")
        assert before["revision"] == receipt["revision"] and before["case"] == idx
        for old in before["rows"]:
            h, ch = old["pitch_um"], old["child_pitch_um"]
            tests = {"nominal": None}
            if h <= live["mixed_cases"]["cases"][idx]["conditions"]["pitch_um"]:
                tests["joint"] = scenarios[0]
                if name == "reserve":
                    tests["weak"] = scenarios[1]
            for label, spec in tests.items():
                grid = dict(pitch_um=h, child_pitch_um=ch, plane_refinement=2)
                q = heat.request(live, idx, grid, spec)
                digest = sha256(enc(q)).hexdigest()
                path = root / label / name / f"{h}-{ch}.json"
                if exe:
                    wire = []
                    start = perf_counter()
                    x = api.run(q, exe=exe, strict=False, wire=wire)
                    save(
                        path,
                        dict(
                            case=idx,
                            name=name,
                            input_sha256=digest,
                            scenario=spec,
                            pitch_um=h,
                            child_pitch_um=ch,
                            seconds=perf_counter() - start,
                            **api.cost(wire, bpe),
                            reply=x,
                        ),
                    )
                entry = read(path)
                assert (
                    entry["input_sha256"] == digest
                    and entry["case"] == idx
                    and entry["scenario"] == spec
                )
                x = entry["reply"]
                if not spec:
                    assert digest == old["input_sha256"]
                    if old.get("ok"):
                        assert (
                            x["max_rise_k"] == old["max_rise_k"]
                            and x["hotspot"] == old["hotspot"]
                        )
                    key = live["key"]
                else:
                    ref = read(STRESSES / "references" / name / "joint.json")
                    key = ref["native"]["board"]
                check = heat.check_contact(q, key, x, geo["holes"])
                legacy = len(geo["holes"]) * check["cells"]
                summary.append(
                    dict(
                        name=name,
                        condition=label,
                        child_pitch_um=ch,
                        revision=receipt["revision"],
                        before=old["status"] if not spec else None,
                        all_pairs=legacy,
                        **check,
                    )
                )
    assert len(summary) == 32
    if exe:
        save(root / "checked.json", summary)
    else:
        assert summary == read(root / "checked.json")
    return summary


def coupon(exe, root):
    """A shifted contact mesh small enough for complete matrix export."""
    import refined_coupon_056 as cp
    from face_coupon_059 import checked_barrels

    q = cp.fixture(250, phase=25)
    q["conditions"].update(
        plane_refinement=2, face_copper=True, wall_anchor=True, child_pitch_um=125
    )
    for part in q["board"]["parts"]:
        part.update(rot=0, bottom=False)
    x = cp.solve(exe, q)
    meta = {}
    mesh = refined_056.mesh(q, q["conditions"], partition=meta)
    refined_056.validate(q, x["board"], x, mesh)
    m = cp.build(q)
    coverage = checked_barrels(q, x, m)
    z = cp.independent(q, m)
    report = cp.compare(q, x, m, z)
    # Preserve total power but corrupt its bin-to-cell distribution.
    copy = deepcopy(x)
    row = next(
        v
        for v in copy["refined"]["parent_to_fine_xy"]
        if len(v) > 1 and min(e[1] for e in v) > 0.001
    )
    row[0][1] += 0.001
    row[1][1] -= 0.001
    try:
        cp.compare(q, copy, m, z)
    except ValueError as reason:
        assert str(reason) == "projection"
    else:
        raise AssertionError("changed projection accepted")
    save(
        root / "coupon.json",
        dict(
            executable=sha(exe),
            request=q,
            partition=meta,
            coverage=coverage,
            report=report,
            rejected_projection=True,
            scope="Independent clipped area, bin weights, through stack, load and solve. Native lateral conductances checked against geometric bounds.",
        ),
    )


def check_search(exe, root, name, api, *, replay=True):
    path = root / name
    q = read(path / "input.json")
    brief = read(path / "brief.json")
    cost = read(path / "cost.json")
    assert (
        api.fingerprint(exe) == cost["frozen"] == read(root / "freeze.json")["frozen"]
    )
    assert cost["input_sha256"] == sha256(enc(q)).hexdigest()
    assert (
        not brief["qualified"]
        and not brief["mesh_qualified"]
        and not brief["production"]
    )
    if not brief["written"]:
        (t,) = brief["evidence"]["trials"]
        assert (
            t["status"] == "UNKNOWN"
            and t["reason"] == "incomplete_contact"
            and t["error"] == "E_REFINED child budget"
        )
        assert (
            not brief["ok"]
            and not brief["artifacts"]
            and not (path / "package").exists()
        )
        return
    folder = path / "package"
    report = api.audit(folder, path / "independent.json")
    assert all(v["status"] == "PASS" for v in report["checks"].values())
    save(path / "audit.json", report)
    save(path / "rejected.json", trials.stack_history_checks(path, report))
    history = read(folder / "stack.json")
    prior = {
        read(p)["board"]: p.parent
        for p in PRIOR.glob("*/package/receipt.json")
        if p.parents[1].name in ("small", "reserve", "combo")
    }
    for k, digest in read(folder / "receipt.json")["entries"].items():
        if k != "stack.json":
            assert sha(prior[report["board"]] / k) == digest
    if replay:
        for t in history["trials"]:
            if t.get("contacts"):
                j = t["choice"]
                source = folder if j == history["selected"] else prior[t["key"]]
                save(
                    path / f"replay{j}.json",
                    heat.replay_contacts(exe, source, history, j, api),
                )


def regression(exe, root, api, before):
    invalid = {}
    for name, grids in (
        ("duplicate", [[500, 250]] * 2),
        ("tiny", [[500, 5]]),
        ("uneven", [[251, 125]]),
        ("nondivisor", [[500, 105]]),
        ("oversized", [[250, 125], [300, 150], [400, 200], [500, 250], [720, 120]]),
        ("wrong_type", [dict(pitch_um=500)]),
        ("override", [[500, 250, 999]]),
    ):
        q = dict(read(STRESSES / "small_control/input.json"), contact_grids_um=grids)
        x = api.run(q, exe=exe, strict=False)
        assert x.get("error") and not x.get("written")
        invalid[name] = x["error"]
    checks = dict(after=sha(exe), invalid=invalid)
    if before:
        import refined_coupon_056 as cp
        import wall_coupon_059 as wall

        legacy = cp.solve(before, read(root / "coupon.json")["request"])
        assert legacy["error"] == "E_REFINED unresolved land boundary"
        checks.update(before=sha(before), legacy=legacy, wall=wall.review(exe, before))
        for name in ("small", "reserve", "combo"):
            old = heat.contact_probe(before, PRIOR / name / "package", api)
            ref = read(STRESSES / "references" / name / "contacts.json")
            for a, b in zip(old["rows"], ref["rows"], strict=True):
                assert all(a[k] == v for k, v in b.items() if k != "seconds")
            save(root / "before" / (name + ".json"), old)
    save(root / "regression.json", checks)


def study(exe, root, api, *, before=None):
    if not __debug__ or root.exists():
        raise ValueError("enable assertions and supply a new directory")
    frozen = api.fingerprint(exe)
    save(root / "freeze.json", dict(frozen=frozen))
    check_sweep(root, api, exe)
    coupon(exe, root)
    regression(exe, root, api, before)
    for source in sorted(CORPUS.glob("*/input.json")):
        p = root / source.parent.name
        x = trials.run_stack(
            exe, p, read(source), api, api.hardware_037.tokenizer(), frozen
        )
        check_search(exe, root, p.name, api)
        assert x["trials"] == read(source.parent / "brief.json")["trials"]
        if x["written"]:
            assert sha(p / "package/receipt.json") == sha(
                source.parent / "package/receipt.json"
            )
    assert frozen == api.fingerprint(exe)


def timing_run(exe, root, api, names=("bus", "pressure")):
    """Run one build at a time. Keep independent audit work outside the timing."""
    if not __debug__ or root.exists():
        raise ValueError("enable assertions and supply a new directory")
    frozen = api.fingerprint(exe)
    bpe = api.hardware_037.tokenizer()
    save(root / "freeze.json", dict(frozen=frozen))
    for name in names:
        q = read(CORPUS / name / "input.json")
        trials.run_stack(exe, root / name, q, api, bpe, frozen)


def timing_check(exe, root, api, names=("bus", "pressure")):
    """Normalize elapsed time and output directory, then verify every package byte."""
    report = dict(frozen=api.fingerprint(exe), cases={})
    assert report["frozen"] == read(root / "freeze.json")["frozen"]
    for name in names:
        path, prior = root / name, CORPUS / name
        meta = read(path / "cost.json")
        assert (path / "input.json").read_bytes() == (prior / "input.json").read_bytes()
        briefs = [read(p / "brief.json") for p in (path, prior)]
        for b in briefs:
            b.pop("elapsed_us")
            if b["written"]:
                if b is briefs[0]:
                    assert Path(b["next"][-1]) == path / "package"
                b["next"][-1] = "<package>"
        assert briefs[0] == briefs[1]
        start = perf_counter()
        check_search(exe, root, name, api, replay=False)
        item = dict(input_sha256=meta["input_sha256"], calls=1, cost=meta["cost"],
                    brief_sha256=sha256(enc(briefs[0])).hexdigest(), written=briefs[0]["written"])
        if item["written"]:
            folder = path / "package"
            receipt = read(folder / "receipt.json")
            expected = set(receipt["entries"]) | {"receipt.json"}
            for p in (folder, prior / "package"):
                assert {f.relative_to(p).as_posix() for f in p.rglob("*") if f.is_file()} == expected
                assert all(sha(p / f) == sha(folder / f) for f in expected)
            audit = read(path / "audit.json")
            item.update(
                receipt=sha(folder / "receipt.json"),
                files=len(expected),
                revision=receipt["revision"],
                checks={k: v["status"] for k, v in audit["checks"].items()},
                tamper_rejected=read(path / "rejected.json"),
                cases=audit["cases"],
            )
        item["check_seconds"] = perf_counter() - start
        report["cases"][name] = item
    save(root / "timing.json", report)
    return report


def expand_inputs(q, api):
    project = api.second_bank(q["package"])
    project["brief"].update(copper_um=q["choices"][0]["copper_um"])
    return project


def project_try(exe, root, q, api, bpe, frozen):
    if root.exists() or not __debug__:
        raise ValueError("use a fresh destination and enable assertions")
    save(root / "input.json", q)
    answer, cost = api.measure(exe, q, root / "package", bpe)
    save(root / "build.json", dict(reply=answer, cost=cost, frozen=frozen))
    assert api.fingerprint(exe) == frozen
    if not answer["written"]:
        assert not (root / "package").exists() and not answer["artifacts"]
    return answer


def select_trials(exe, root, api, limit=3):
    """Use only the failed design's port projection to rank legal CS permutations."""
    frozen = api.fingerprint(exe)
    bpe = api.hardware_037.tokenizer()
    q = read(root / "input.json")
    first = read(root / "build.json")
    assert not first["reply"]["written"] and first["reply"]["open"]
    assert first["frozen"] == frozen
    pins = api.host_ports(q)["CS"]
    ports = dict(q, diagnostic=dict(view="ports", nets=pins))
    answer = project_try(exe, root / "ports", ports, api, bpe, frozen)
    assert answer["open"] == first["reply"]["open"]
    retry, ranked = api.select_retry(q, answer)
    save(root / "ranked.json", dict(original=pins, ranked=ranked))
    orders = [list(order) for _, order in ranked if list(order) != pins]
    assert api.host_ports(retry)["CS"] == orders[0]
    for i, order in enumerate(orders[:limit]):
        attempt = deepcopy(q)
        api.host_ports(attempt)["CS"] = order
        dest = root / f"try{i}"
        result = project_try(exe, dest, attempt, api, bpe, frozen)
        print(dest, order, result.get("revision"), result.get("open"), result.get("holds"), flush=True)
        if result["written"]:
            return dest
    return None


def verify_pair(root, api):
    """Re-read two cold projects, binding the observed difference to a single foil edit."""
    frozen = read(root / "freeze.json")["frozen"]
    reports = {}
    requests = []
    for name in ("heavy", "standard"):
        path = root / name
        meta = read(path / "build.json")
        assert meta["frozen"] == frozen
        q = read(path / "input.json")
        pkg = path / "package"
        assert q["brief"] == read(pkg / "request.json")
        assert q["common"] == read(pkg / "receipt.json")["execution"]["common"]
        request = deepcopy(q)
        copper = request["brief"].pop("copper_um")
        requests.append(request)
        report = api.audit(pkg)
        assert report["checks"] == read(path / "audit.json")["checks"]
        assert report["revision"] == meta["reply"]["revision"]
        assert report["cases"] == 2 * len(report["ports"])
        assert report["attachment"] and report["can"]
        assert not report["measured"] and not report["qualified"]
        design = read(pkg / "design.json")
        assert design["board"]["copper"] == copper
        assert len(design["board"]["parts"]) == len(design["schematic"]["bom"])
        assert set(design["schematic"]["nets"]) == {r["net"] for r in design["routes"]}
        reports[name] = dict(
            revision=report["revision"], board=report["board"], copper_um=copper,
            parts=len(design["board"]["parts"]), nets=len(design["schematic"]["nets"]),
            vias=sum(len(r.get("vias", [])) for r in design["routes"]),
            cases=report["cases"], channels=len(report["ports"]),
            checks={k: v["status"] for k, v in report["checks"].items()},
        )
    assert requests[0] == requests[1]
    assert reports["heavy"]["copper_um"] != reports["standard"]["copper_um"]
    assert reports["heavy"]["board"] != reports["standard"]["board"]
    for name in reports:
        path = root / name
        if (path / "edit").exists():
            result = api.audit_edit(path)
            assert result["lineage"] == read(path / "edited-independent.json")["lineage"]
    return reports


def reject_edits(exe, api, q):
    """Test the additional converter against the unchanged host and ground."""
    out = {}
    bpe = api.hardware_037.tokenizer()
    for kind, reason in [
        ("duplicate_cs", "select conflict"),
        ("omit_selection", "select count"),
        ("wrong_ground", "power binding"),
        ("stale_version", "no compatible"),
        ("injected_route", "module declaration"),
        ("rail_mismatch", "identical channel parameters"),
    ]:
        bad = deepcopy(q)
        selects = api.host_ports(bad)["CS"]
        (bank,) = [x for x in bad["brief"]["instances"] if x["id"] == "extra"]
        if kind == "duplicate_cs":
            selects[-1] = selects[0]
        elif kind == "omit_selection":
            selects.pop()
        elif kind == "wrong_ground":
            bank["bind"]["GND"] = bank["bind"]["VIN"]
        elif kind == "stale_version":
            bank["requires"] = "=99.0.0"
        elif kind == "injected_route":
            bank["routes"] = []
        else:
            bank["params"]["supply_v"] = 5
        wire = []
        start = perf_counter()
        reply = api.run(bad, exe=exe, strict=False, wire=wire)
        elapsed = perf_counter() - start
        assert not reply.get("ok") and not reply.get("written") and not reply.get("artifacts")
        assert reason in reply["error"], reply
        out[kind] = dict(error=reply["error"], seconds=elapsed, **api.cost(wire, bpe))
    return out


def check_exchanges(source, *, locality):
    """Replay private exchanges and accepted reductions, including unsuccessful passes."""
    sol = source["solution"]
    pins = source["schematic"]["nets"]
    attempts = 0
    expanded = 0
    events = []
    moves = []
    for index, step in enumerate(sol["history"]):
        if "repair" not in step:
            continue
        p = step["repair"]
        committed = opened = p["initial"]["open"]
        seen = {tuple(opened)}
        rows = p["trials"]
        start = 0
        while start < len(rows):
            assert rows[start]["order"] == opened and not rows[start]["narrow"]
            stop = start
            while stop < len(rows) and rows[stop]["order"][:len(opened)] == opened:
                row = rows[stop]
                order, counts = row["order"], row["counts"]
                assert row["board"] == step["board"] and len(order) == len(set(order))
                assert set(order) == set(counts) and set(row["open"]) <= set(order)
                assert all(type(n) is int and 0 <= n <= sol["board"]["budget"] for n in counts.values())
                assert sum(counts.values()) == row["expanded"] <= 350000
                assert row["narrow"] == bool((stop-start) % 2)
                if row["narrow"]:
                    assert order == rows[stop-1]["order"]
                attempts += 1
                expanded += row["expanded"]
                stop += 1

            def rank(t):
                new = t["open"]
                return (len(set(new)-set(opened)) if locality else 0, sum(len(pins[k]) for k in new))

            choices = rows[start:stop]
            won = [t for t in choices if len(t["open"]) < len(opened)]
            lateral = [t for t in choices if len(t["open"]) == len(opened) and tuple(t["open"]) not in seen]
            assert len(won) <= 1 and (not won or won[0] is choices[-1])
            expected = won[0] if won else min(lateral, key=rank, default=None)
            for t in choices:
                assert t["accepted"] is (t is expected and bool(won))
                assert t.get("exchange", False) is (t is expected and not won)
            if expected is None:
                assert stop == len(rows)
                break
            new = expected["open"]
            events.append(dict(step=index, trial=rows.index(expected, start, stop)+1, before=opened, after=new,
                               accepted=bool(won), displaced=sorted(set(new)-set(opened)), pins=rank(expected)[1]))
            if won:
                committed = new
            elif step is sol["history"][-1]:
                moves.append(dict(before=opened, first=lateral[0]["open"], chosen=new,
                                  first_pins=rank(lateral[0])[1], chosen_pins=rank(expected)[1]))
            seen.add(tuple(new))
            opened = new
            start = stop
        assert step["open"] == committed
    assert attempts <= 96
    return dict(attempts=attempts, expanded=expanded, decisions=events, moves=moves)


def repair_trace(source, *, locality=False):
    """Retain the legacy summary for archived trials with the earlier pin-count tie-break."""
    s = source["solution"]
    report = check_exchanges(source, locality=locality)
    assert s["ok"] and not s["open"] and not s["missed"]
    if not s.get("repairs"):
        return dict(attempts=report["attempts"], moves=[])
    assert s["history"][-1]["repair"] == dict(initial=s["initial"], trials=s["repairs"])
    assert report["decisions"][-1]["after"] == []
    return {k: report[k] for k in ("attempts", "moves", "expanded")}


def compare_exchanges(blocked, package):
    """Locate the first changed choice with the declarations, board and candidate set frozen."""
    old = blocked["design"]
    new = read(package/"source.json")
    index = read(package/"receipt.json")
    assert not blocked["written"] and not blocked["artifacts"] and blocked["open"]
    assert old["open"] == blocked["open"] and not new["open"] and new["ok"]
    assert all(old[k] == new[k] for k in ("request", "schematic", "source", "selection", "pin_map", "key"))
    a, b = old["solution"], new["solution"]
    assert all(a[k] == b[k] for k in ("board", "key", "alignment"))
    before = check_exchanges(old, locality=False)
    after = check_exchanges(new, locality=True)
    assert repair_trace(new, locality=True)["attempts"] == after["attempts"]
    i = next(i for i, (x, y) in enumerate(zip(a["history"], b["history"])) if x != y)
    x, y = a["history"][i], b["history"][i]
    assert all(x[k] == y[k] for k in ("board", "priority", "placement_step_um", "search_grid_um", "attempt"))
    assert x["repair"]["initial"] == y["repair"]["initial"]

    def initial_group(record):
        trials = record["repair"]["trials"]
        opened = record["repair"]["initial"]["open"]
        first = []
        for row in trials:
            if row["order"][:len(opened)] != opened:
                break
            first.append({k: v for k, v in row.items() if k != "exchange"})
        return first

    group = initial_group(x)
    assert group and group == initial_group(y)
    first, second = [next(t for t in report["decisions"] if t["step"] == i) for report in (before, after)]
    assert not first["accepted"] and not second["accepted"]
    assert len(second["displaced"]) < len(first["displaced"])
    assert all(sha(package/k) == v for k, v in index["entries"].items())
    return dict(before=before, after=after, same_prefix=i, same_trials=len(group), board=index["board"],
                revision=index["revision"], entries=len(index["entries"]), receipt=sha(package/"receipt.json"))


def verify_locality(root, api):
    """Replay the archived exchange decisions and audit regenerated delivery files without routing."""
    import json
    import shutil
    from tempfile import TemporaryDirectory

    records = read(root/"summary.json")
    frozen = read(root/"freeze.json")["frozen"]["executable"]
    templates = {k: Path(v["template"]) for k, v in records.items()}
    dual = read(templates["dual"])
    assert read(templates["quad"]) == api.second_bank(dual)
    assert read(templates["can"]) == api.with_bus(dual)
    failed = read(root/"history/detail/result.json")
    before = read(root/"history/blocked/result.json")
    assert before["open"] == failed["open"] and not before["written"]
    initial = read(root/"history/initial/result.json")
    assert initial == dict(before, elapsed_us=initial["elapsed_us"])
    base = read(templates["quad"])
    assert read(root/"history/detail/input.json") == dict(base, detail=True)
    assert read(root/"history/ports/input.json") == dict(base, **before["next"]["retry_patch"])
    for label in ("initial", "blocked", "detail", "ports", "retry"):
        folder = root/"history"/label
        bill = read(folder/"cost.json")
        assert bill["input_sha256"] == sha(templates["quad"] if "input" in bill else folder/"input.json")
    retry, _ = api.select_retry(base, read(root/"history/ports/result.json"))
    assert retry == read(root/"history/retry/input.json")
    assert api.audit(root/"history/retry/package")["checks"] == read(root/"history/retry/audit.json")["checks"]

    for name, rec in records.items():
        template = templates[name]
        folder = root/name
        bill, reply = read(folder/"cost.json"), read(folder/"result.json")
        assert bill["engine"] == frozen and sha(template) == bill["input_sha256"]
        assert reply["written"] and reply["independent_review"] == "UNKNOWN"
        assert reply["revision"] == rec["revision"] and reply["receipt_sha256"] == rec["receipt"]
        assert not any(reply[k] for k in ("measured", "qualified", "production"))
        original = template.parent/"package"
        with TemporaryDirectory() as tmp:
            package = Path(tmp)/"package"
            shutil.copytree(original, package)
            if rec["changed_files"]:
                # Only the attempt history can differ from this archived design.
                assert rec["changed_files"] == ["source.json"]
                for file in ("source.json", "receipt.json"):
                    shutil.copyfile(folder/file, package/file)
                a, b = (read(p/"source.json") for p in (original, package))
                for source in (a, b):
                    for sol in [source["solution"], *source["variants"]]:
                        sol.pop("history")
                assert a == b
            assert sha(package/"receipt.json") == rec["receipt"]
            index = read(package/"receipt.json")
            live = read(package/"design.json")
            assert len(index["entries"]) == rec["entries"] and not live["open"]
            assert len(live["board"]["parts"]) == rec["parts"] and len(live["routes"]) == rec["nets"]
            assert read(template)["brief"]["layers"] == len(rec["copper_um"])
            assert live["board"]["copper"] == rec["copper_um"]
            proof = json.loads(enc(api.audit(package)))
            recorded = read(folder/"audit.json")
            proof.pop("seconds")
            recorded.pop("seconds")
            assert proof == recorded, name
            assert all(v["status"] == "PASS" for v in proof["checks"].values())
            if "repairs" in rec:
                assert check_exchanges(read(package/"source.json"), locality=True) == rec["repairs"]
            if name == "quad":
                assert compare_exchanges(failed, package) == read(root/"restore.json")
                # The parent and edited copper already exist in the earlier study.
                # Bind those bytes to this executable's new edit transcript.
                target = Path(tmp)/name
                target.mkdir()
                shutil.copyfile(root/"freeze.json", Path(tmp)/"freeze.json")
                shutil.copyfile(template, target/"input.json")
                shutil.copytree(package, target/"package")
                shutil.copytree(template.parent/"edit", target/"edit")
                shutil.copyfile(folder/"edit/summary.json", target/"edit/summary.json")
                transaction = read(folder/"transaction.json")
                assert transaction["frozen"] == transaction["frozen_after"] == read(root/"freeze.json")["frozen"]
                proof = api.edit_proof(read(template), target, api.hardware_037.tokenizer())
                assert json.loads(enc(proof)) == dict(transaction["edit"], seconds=None)
                assert read(target/"edited-independent.json") == read(folder/"edited-independent.json")
    return {name: info["revision"] for name, info in records.items()}


def verify_routing(root, api):
    """Recheck the copper split, the reduced declarations and the initial hold."""
    frozen = read(root / "freeze.json")["frozen"]
    outputs = verify_pair(root, api)
    for name, channels in (("dual", 2), ("dual5", 2), ("quad5", 4), ("dual_remap", 2)):
        path = root / name
        meta = read(path / "build.json")
        assert meta["frozen"] == frozen
        pair = read(path / "input.json")
        if name in ("dual", "dual5"):
            parent = "heavy" if name == "dual" else "quad5"
            assert api.second_bank(pair) == read(root / parent / "input.json")
        if name == "dual_remap":
            original = deepcopy(pair)
            api.host_ports(original)["CS"].reverse()
            assert original == read(root / "dual/input.json")
        pkg = path / "package"
        if not meta["reply"]["written"]:
            assert name == "quad5" and meta["reply"]["open"]
            assert not pkg.exists() and not meta["reply"]["artifacts"]
            continue
        assert pair["brief"] == read(pkg / "request.json")
        assert pair["common"] == read(pkg / "receipt.json")["execution"]["common"]
        report = api.audit(pkg)
        assert report["checks"] == read(path / "audit.json")["checks"]
        assert report["revision"] == meta["reply"]["revision"]
        assert len(report["ports"]) == channels and report["cases"] == 2 * channels
        if (path / "edit").exists():
            result = api.audit_edit(path)
            assert result["lineage"] == read(path / "edited-independent.json")["lineage"]
        outputs[name] = dict(revision=report["revision"],
                             checks={k: v["status"] for k, v in report["checks"].items()})
    for name, out in outputs.items():
        path = root / name
        out["repairs"] = repair_trace(read(path / "package/source.json"))
        if (path / "reference.json").exists():
            rec = read(path / "reference.json")
            assert rec["revision"] == out["revision"] and rec["executable"] == frozen["executable"]
            assert rec["receipt_sha256"] == sha(path / "package/receipt.json")
            assert rec["same_discretization"] == "matched"
            assert abs(rec["reference"][0]["peak_k"] - rec["native"]["max_rise_k"]) < 1e-5
    return outputs


def verify_cooling(root, api):
    """Check the same dual/quad requests, historical failure, repaired package and edit."""
    from math import isclose
    import module_readback

    if not __debug__:
        raise ValueError("enable assertions for the cooling review")
    frozen = read(root / "freeze.json")["frozen"]
    controls = read(root / "controls.json")
    assert controls["frozen"] == frozen and set(controls["cases"]) == {"dual5", "heavy", "dual"}
    for name, row in controls["cases"].items():
        baseline = root.parent / name
        package = baseline / "package"
        assert row["input_sha256"] == sha(baseline / "input.json")
        assert row["receipt_sha256"] == sha(package / "receipt.json")
        assert row["checks"] == read(baseline / "audit.json")["checks"]
        index = read(package / "receipt.json")
        assert row["revision"] == index["revision"] and row["written"]
        assert all(sha(package / k) == v for k, v in index["entries"].items())
    path = root / "quad5"
    pkg = path / "package"
    prior = root.parent / "quad5"
    q = read(path / "input.json")
    assert q == read(prior / "input.json") == api.second_bank(read(root.parent / "dual5/input.json"))
    assert read(prior / "audit.json")["checks"]["M09"]["gaps"] == ["ENCLOSED_SAME_NET_CAVITY"]
    assert read(prior / "build.json")["reply"]["thermal_sensitivity"]["status"] == "FAIL"
    live, source, receipt, _ = heat.geo.package(pkg)
    review = read(pkg / "review.json")
    assert q["brief"] == read(pkg / "request.json") and q["common"] == receipt["execution"]["common"]
    original = read(prior / "package/design.json")
    assert live["board"]["parts"] == original["board"]["parts"]
    assert live["mixed_cases"] == original["mixed_cases"]
    assert live["schematic"] == original["schematic"]
    assert live["routes"] != original["routes"]
    assert source["thermal_search"]["initial_mesh"]["status"] == "FAIL"
    report = api.audit(pkg)
    assert report["checks"] == read(path / "audit.json")["checks"]
    meta = read(path / "build.json")
    assert meta["frozen"] == frozen and meta["reply"]["revision"] == report["revision"]
    assert all(v["status"] == "PASS" for v in report["checks"].values())
    assert report["cases"] == 8 and not report["qualified"] and not report["measured"]
    probe = source["thermal_sensitivity"]
    assert probe["status"] == "screened" and not probe["mesh_qualified"]
    by_pitch = {r["pitch_um"]: r for r in probe["rows"]}
    checked = {}
    for name in ("reference", "other_grid"):
        proof = read(path / (name + ".json"))
        h = proof["grid"]["pitch_um"]
        assert h in by_pitch and h not in checked
        assert proof["receipt_sha256"] == sha(pkg / "receipt.json")
        assert proof["revision"] == report["revision"] and proof["executable"] == frozen["executable"]
        assert proof["case"] == probe["case"] and proof["same_discretization"] == "matched"
        request = heat.request(live, probe["case"], by_pitch[h])
        assert proof["input_sha256"] == sha256(enc(dict(request, joule_map=True))).hexdigest()
        check = proof["reference"][0]
        assert check["revision"] == report["revision"] and check["board"] == live["key"]
        assert check["hotspot"] == by_pitch[h]["hotspot"][:2]
        assert check["same_cell"] and check["subdivisions"] == 8 and abs(check["balance_w"]) < 1e-7
        assert abs(check["peak_k"] - by_pitch[h]["max_rise_k"]) < 1e-5
        checked[h] = check["peak_k"]

    cases = live["mixed_cases"]["cases"]
    samples = read(path / "corners.json")
    assert samples["revision"] == report["revision"] and samples["board"] == live["key"]
    assert samples["executable"] == frozen["executable"] and not samples["mesh_qualified"]
    pairs = {(i, h) for i in range(len(cases)) for h in checked}
    assert samples["calls"] == len(samples["rows"]) == len(pairs)
    for row in samples["rows"]:
        i, h = row["index"], row["pitch_um"]
        pairs.remove((i, h))
        query = heat.request(live, i, by_pitch[h])
        assert row["input_sha256"] == sha256(enc(query)).hexdigest()
        assert (row["channel"], row["corner"]) == (cases[i]["channel"], cases[i]["corner"])
        assert row["plane_refinement"] == 2 and row["converged"] and abs(row["balance_w"]) < 1e-7
        assert isclose(row["hotspot"][2] - query["conditions"]["ambient_c"], row["max_rise_k"])
        if i == probe["case"]:
            assert row["replay_agrees"] and abs(checked[h] - row["max_rise_k"]) < 1e-5
        assert row["status"] == "screened" and row["max_rise_k"] <= probe["limit_k"]
    assert not pairs and samples["status"] == "screened"
    edit = api.audit_edit(path)
    assert edit["lineage"] == read(path / "edited-independent.json")["lineage"]
    assert read(path / "transaction.json")["frozen"] == frozen
    rejected = []
    for kind in ("omit_grid", "replace_copper", "case", "peak", "omit_initial", "nominal", "cold"):
        bad = deepcopy(source)
        log = bad["thermal_search"]
        first = log["initial_mesh"]
        final = log["trials"][-1]
        if kind == "omit_grid":
            first["rows"].pop()
        elif kind == "replace_copper":
            first["after_access"] = final["after_access"]
        elif kind == "case":
            first["case"] += 1
        elif kind == "peak":
            log["initial_max_rise_k"] += 1
        elif kind == "omit_initial":
            log.pop("initial_mesh")
        elif kind == "nominal":
            first["nominal_k"] = probe["limit_k"] + 1
        else:
            final["mesh"]["rows"][0]["max_rise_k"] += 1
        try:
            module_readback.thermal_readback(q["brief"], live, bad, review)
        except (AssertionError, KeyError):
            rejected.append(kind)
        else:
            raise AssertionError(kind)
    return dict(revision=report["revision"], repairs=repair_trace(source),
                checked_k={str(k): v for k, v in checked.items()}, calls=samples["calls"],
                maximum_k=max(r["max_rise_k"] for r in samples["rows"]), rejected=rejected,
                edit=edit["lineage"], measured=False, qualified=False)
