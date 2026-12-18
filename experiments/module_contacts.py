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


def repair_trace(source):
    """Check the winning route against the logged trials and the schematic pin counts."""
    s = source["solution"]
    nets = source["schematic"]["nets"]
    passes = [h["repair"] for h in s["history"] if "repair" in h]
    total = sum(len(p["trials"]) for p in passes)
    assert total <= 96
    for p in passes:
        for row in p["trials"]:
            counts = row["counts"]
            assert set(counts) == set(row["order"])
            assert all(0 <= c <= s["board"]["budget"] for c in counts.values())
            assert row["expanded"] == sum(counts.values()) <= 350000
    assert s["ok"] and not s["open"] and not s["missed"]
    if not s.get("repairs"):
        return dict(attempts=total, moves=[])
    assert passes[-1] == dict(initial=s["initial"], trials=s["repairs"])
    remaining = list(s["repairs"])
    opened = s["initial"]["open"]
    seen = {tuple(opened)}
    moves = []
    while remaining:
        assert remaining[0]["order"] == opened and not remaining[0]["narrow"]
        group = []
        while remaining and remaining[0]["order"][:len(opened)] == opened:
            group.append(remaining.pop(0))
        (selected,) = [r for r in group if r["accepted"] or r.get("exchange")]
        after = selected["open"]
        if selected["accepted"]:
            assert selected is group[-1] and len(after) < len(opened)
        else:
            candidates = [r for r in group if len(r["open"]) == len(opened)
                          and tuple(r["open"]) not in seen]

            def demand(r):
                return sum(len(nets[net]) for net in r["open"])

            assert selected is min(candidates, key=demand)
            moves.append(dict(before=opened, first=candidates[0]["open"], chosen=after,
                              first_pins=demand(candidates[0]), chosen_pins=demand(selected)))
        seen.add(tuple(after))
        opened = after
        assert opened or not remaining
    assert not opened
    return dict(attempts=total, moves=moves,
                expanded=sum(r["expanded"] for p in passes for r in p["trials"]))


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
