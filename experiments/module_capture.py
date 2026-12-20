"""Two-face acquisition. Reuse declaration, routing, branch and CAM evidence paths."""

from hashlib import sha256

from common_024 import enc, read, save
import hardware_037
import module_ranges as ranges
import module_trials as trials


def inputs(api):
    dual = trials.two_face_inputs()["dual"]
    loads = trials._two_face_loads(dual)
    more = trials._two_face_topologies(dual, api, with_loads=True)
    (cpu,) = [r["id"] for r in dual["brief"]["instances"] if r["module"] == "spi_host"]
    uart = [dict(op="set", id=cpu, param="uart", value=1)]
    heavy = [dict(op="constrain", copper_um=[70, 70])]
    cases = {k: loads[k] for k in ("load10", "load20")}
    edits = {}
    for ma in (10, 20):
        parent, key = f"load{ma}", f"quad{ma}"
        cases[key] = more[key]
        edits[key] = parent, trials._bank_step(cases[parent], cases[key])["changes"]
    cases["split10"] = more["split10"]
    for ma in (10, 20, 30):
        source = trials.patched(
            dual, [dict(op="set", id=cpu, param="external_ma", value=ma)]
        )
        simple, thick = f"lite{ma}", f"heavy{ma}"
        cases[simple] = trials.patched(source, uart)
        cases[thick] = trials.patched(cases[simple], heavy)
        if ma == 10:
            edits[simple] = f"load{ma}", uart
        if ma != 30:
            edits[thick] = simple, heavy
    misses = {
        name: ("lite10", [dict(op="constrain", copper_um=foil)], "E_MODULE_BOARD")
        for name, foil in [("unstated", [105, 105]), ("layers", [70] * 4)]
    }
    held = dict(load80=dual, heavy_pair=trials.patched(cases["load10"], heavy))
    return cases, edits, misses, held


def study(root, api, exe, before=None):
    cases, edits, misses, held = inputs(api)
    ranges.execute(
        root,
        api,
        exe,
        cases,
        edits,
        misses,
        capture_foil=True,
        held={k: sha256(enc(q)).hexdigest() for k, q in held.items()},
    )
    refusals(root, api, cases, held, exe)
    thermal(root, api, exe)
    same_artwork(root, api, exe)
    compact(root, api, exe)
    if before:
        paired(root, api, cases, before)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return audit(root, api)


def refusals(root, api, cases, held, exe=None):
    plan = read(root / "freeze.json")
    frozen = plan["frozen"]
    assert plan["held"] == {k: sha256(enc(q)).hexdigest() for k, q in held.items()}
    bpe = hardware_037.tokenizer() if exe else None
    if exe:
        assert api.fingerprint(exe) == frozen
        for k, q in held.items():
            row = trials._two_face_project(exe, root / k, q, api, bpe, frozen)
            save(root / k / "result.json", row)
    can, can_row = trials._two_face_interface(root, api, exe, bpe)
    groups = [(k, q, read(root / k / "result.json"), frozen) for k, q in held.items()]
    groups.append(("can", can, can_row, frozen))
    assert all(not row["written"] for _, _, row, _ in groups)
    assert groups[-1][2]["failure"] == "power_or_thermal"
    rows = trials._audit_projects(root, api, groups)
    parent = root / "load10"
    (cpu,) = [
        r["id"]
        for r in cases["load10"]["brief"]["instances"]
        if r["module"] == "spi_host"
    ]
    step = {
        "changes": [dict(op="set", id=cpu, param="external_ma", value=80)],
        "from": read(parent / "package/receipt.json")["revision"],
    }
    trials._reject_preview(
        parent,
        step,
        root / "load80/rejected.json",
        frozen,
        api,
        exe,
        target=root / "load80",
    )
    traces = trials._tree_evidence(root, dict(cases, **held, can=can))
    if exe:
        save(root / "continuity.json", traces)
    assert traces == read(root / "continuity.json")
    assert rows["heavy_pair"]["open"] and not rows["load80"]["open"]
    return rows


def paired(
    root,
    api,
    cases,
    before=None,
    *,
    keys=("load10", "load20", "quad10", "split10", "lite10"),
):
    """Build the exact same declarations with the previous engine and the same library."""
    out = root / "before"
    if before:
        old = api.fingerprint(before)
        save(
            out / "freeze.json",
            dict(
                frozen=old, inputs={k: sha256(enc(cases[k])).hexdigest() for k in keys}
            ),
        )
        bpe = hardware_037.tokenizer()
        results = {}
        for k in keys:
            results[k] = trials._two_face_project(
                before, out / k, cases[k], api, bpe, old
            )
            assert api.fingerprint(before) == old
        save(out / "summary.json", dict(cases=results, frozen=old))
    previous = read(out / "summary.json")
    old = previous["frozen"]
    assert read(out / "freeze.json") == dict(
        frozen=old, inputs={k: sha256(enc(cases[k])).hexdigest() for k in keys}
    )
    frozen = read(root / "freeze.json")["frozen"]
    assert (
        old["library_json"] == frozen["library_json"]
        and old["executable"] != frozen["executable"]
    )
    assert set(keys) == set(previous["cases"])
    return trials._audit_projects(
        out, api, [(k, cases[k], previous["cases"][k], old) for k in keys]
    )


def thermal(root, api, exe=None, *, keys=None, reference=(200, 250)):
    """All channel and corner combinations on the final artwork, including the cold grid."""
    import module_screen as screens
    import module_heat as heat

    frozen = read(root / "freeze.json")["frozen"]
    if exe:
        assert api.fingerprint(exe) == frozen
    result = {}
    for k in keys if keys is not None else ("lite30", "heavy30"):
        pkg = root / k / "package"
        d = read(pkg / "design.json")
        index = read(pkg / "receipt.json")
        identity = dict(revision=index["revision"], board=d["key"])
        cases = d["mixed_cases"]["cases"]
        assert (
            len(cases) in (4, 8) and len(cases) == 2 * d["source"]["analog"]["channels"]
        )
        data = {}
        for pitches in [(200, 250), (400, 500)]:
            path = root / k / f"mesh-{pitches[0]}.json"
            if exe:
                save(path, api.replay_meshes(exe, pkg, identity, pitches=pitches))
            check = read(path)
            assert check["executable"] == frozen["executable"]
            assert all(check[key] == v for key, v in identity.items())
            assert not check["mesh_qualified"] and not check["measured"]
            assert check["calls"] == len(check["rows"]) == len(cases) * len(pitches)
            for row in check["rows"]:
                i, pitch = row["index"], row["pitch_um"]
                assert (
                    i in range(len(cases))
                    and pitch in pitches
                    and row["plane_refinement"] == 2
                )
                assert (
                    (i, pitch) not in data
                    and row["converged"]
                    and abs(row["balance_w"]) < 1e-7
                )
                assert all(row[key] == cases[i][key] for key in ("channel", "corner"))
                q = heat.request(d, i, row)
                assert row["input_sha256"] == sha256(enc(q)).hexdigest()
                rise = row["max_rise_k"]
                screens.close(row["hotspot"][2] - q["conditions"]["ambient_c"], rise)
                assert row["status"] == (
                    "FAIL" if rise > q["conditions"]["max_rise_c"] else "screened"
                )
                data[i, pitch] = row
            assert check["status"] == (
                "FAIL"
                if any(r["status"] == "FAIL" for r in check["rows"])
                else "screened"
            )
        peaks = {
            p: max(
                (data[i, p] for i in range(len(cases))), key=lambda x: x["max_rise_k"]
            )
            for p in (200, 250, 400, 500)
        }
        source = read(pkg / "source.json")["thermal_sensitivity"]
        for sample in [source, *source.get("other_cases", [])]:
            for check in sample["rows"]:
                ref = data[sample["case"], check["pitch_um"]]
                screens.close(ref["max_rise_k"], check["max_rise_k"], 1e-6)
                assert ref["hotspot"][:2] == check["hotspot"][:2]
        same = [
            screens.reference_point(
                root, k, peaks[p]["index"], (8, 16, 32), api, exe, mesh=peaks[p]
            )
            for p in reference
        ]
        assert all(r["same_discretization"] == "matched" for r in same)
        result[k] = dict(
            peaks={p: r["max_rise_k"] for p, r in peaks.items()}, reference=same
        )
    if keys is None:
        assert (
            max(result["lite30"]["peaks"].values())
            > 30
            > max(result["heavy30"]["peaks"].values())
        )
    return result


def compact(root, api, exe=None):
    """Confirm receipt and risk exactly across both forms of the five-call edit."""
    import module_review_cost as review

    plan = read(root / "freeze.json")
    if plan.get("thermal_profiles"):
        cases, edits, _ = thermal_plan(api)
        keys = ("quad25",)
    else:
        cases, edits, _, _ = inputs(api)
        keys = ("quad10", "heavy10")
    frozen = plan["frozen"]
    bpe = hardware_037.tokenizer()
    costs = {}
    if exe:
        assert api.fingerprint(exe) == frozen
    for k in keys:
        parent, changes = edits[k]
        path = root / k / "wire"
        ref = read(root / k / "edit/session.json")
        old = read(root / parent / "package/receipt.json")
        new = read(root / k / "edit/cold/receipt.json")
        costs[k] = {}
        for label in ("detail", "brief"):
            q = cases[parent]
            if label == "detail":
                q = dict(q, detail=True)
            if exe:
                with review.capture(exe, path, label) as stream:
                    review.session(stream, q, changes, explicit=False, diff=False)
            wire = review.Record(path, label, bpe)
            log = review.session(wire, q, changes, explicit=False, diff=False)
            wire.done()
            assert len(wire.rows) == 5
            costs[k][label] = api.pipe_cost(wire.rows)
            for tag in review.SCENES:
                full = review.content(ref[tag])
                live = log[tag]
                if label == "detail":
                    assert review.content(live) == full
                    continue
                child = tag in ("preview", "committed")
                target = new if child else old
                head = new if tag == "committed" else old
                review.check_compact(live, full, target, head["revision"])
                reply = read(root / (k if child else parent) / "build.json")["reply"]
                for field in ("port", "thermal_sensitivity"):
                    assert live[field] == reply[field] == full[field]
                if tag == "preview":
                    assert live["next"]["step"] == "preview"
                    delta = dict(full["impact"].get("port", {}))
                    if "roles" in delta:
                        delta["roles"] = sorted(delta["roles"])
                    assert live["impact"].get("port", {}) == delta
    if exe:
        assert api.fingerprint(exe) == frozen
        save(root / "wire.json", costs)
    assert read(root / "wire.json") == costs
    return costs


def same_artwork(root, api, exe=None, *, key="lite30"):
    """Vary foil and complementary core thickness only. Do not fabricate this sensitivity."""
    import module_heat as heat
    import module_screen as screens

    folder = root / key
    d = read(folder / "package/design.json")
    frozen = read(root / "freeze.json")["frozen"]
    assert d["board"]["copper"] == [35, 35]
    if exe:
        assert api.fingerprint(exe) == frozen
        bpe = hardware_037.tokenizer()
    worst = {}
    for grid in (200, 400):
        for row in read(folder / f"mesh-{grid}.json")["rows"]:
            i, pitch = row["index"], row["pitch_um"]
            request = heat.request(d, i, row)
            assert sha256(enc(request)).hexdigest() == row["input_sha256"]
            request["foil_sensitivity_um"] = [70, 105]
            path = folder / "foil" / f"{i}-{pitch}.json"
            digest = sha256(enc(request)).hexdigest()
            if exe:
                r, cost = api.measure(exe, request, None, bpe)
                save(path, dict(frozen=frozen, input_sha256=digest, reply=r, cost=cost))
            result = read(path)
            assert result["frozen"] == frozen and result["input_sha256"] == digest
            reply = result["reply"]
            assert reply["board"] == d["key"] and reply["hotspot"] == row["hotspot"]
            assert reply["max_rise_k"] == row["max_rise_k"]
            sensitivity = reply["foil_sensitivity"]
            assert sensitivity["manufacturing"] == "UNKNOWN"
            assert not sensitivity["qualified"] and not sensitivity["measured"]
            for gauge, item in zip((70, 105), sensitivity["rows"], strict=True):
                assert item["foil_um"] == gauge and item["core_um"] == 1600 - 2 * gauge
                assert item["converged"] and abs(item["balance_w"]) < 1e-7
                rise = item["max_rise_k"]
                screens.close(
                    item["hotspot"][2] - request["conditions"]["ambient_c"], rise
                )
                by_grid = worst.setdefault(gauge, {})
                by_grid[pitch] = max(by_grid.get(pitch, 0), rise)
    if exe:
        assert api.fingerprint(exe) == frozen
    return worst


def verify_ports(root, cases, edits):
    projects = {}
    for k, q in cases.items():
        pkg = root / k / "package"
        d = read(pkg / "design.json")
        source = read(pkg / "source.json")
        reply = read(root / k / "build.json")["reply"]
        b = d["board"]
        mat = source["source"]["material"]["laminate"]
        foil = q["brief"].get("copper_um", [35, 35])
        assert mat["copper_um"] == b["copper"] == foil
        assert mat["dielectric_um"] == b["dielectric"]
        rule = {35: 150, 70: 180}[foil[0]]
        assert b["line"] == b["gap"] == rule
        if "copper_um" in q["brief"]:
            assert reply["stock"] == dict(
                copper_um=foil, line_gap_um=[rule, rule], supplier_verified=False
            )
        p = d["port"]
        assert p == source["port"] and reply["port"] == {
            f: p[f] for f in ("unit", "config", "hz")
        }
        for role in p["roles"].values():
            assert role["terminal"] in d["schematic"]["nets"][role["net"]]
        channels = 2 * sum(r["module"] == "sar_pair" for r in q["brief"]["instances"])
        assert reply["channels"] == channels
        probe = reply["thermal_sensitivity"]
        assert not probe["mesh_qualified"] and not any(
            reply[f] for f in ("measured", "production", "qualified")
        )
        assert reply["risk"] == (
            "thermal_mesh_limit_exceeded" if k == "lite30" else "application_unverified"
        )
        assert probe["status"] == ("FAIL" if k == "lite30" else "screened")
        projects[k] = p
    for k, (parent, _) in edits.items():
        a, b = projects[parent], projects[k]
        impact = read(root / k / "edit/session.json")["preview"]["impact"]
        delta = {
            f: dict(before=a[f], after=b[f])
            for f in ("unit", "config", "hz")
            if a[f] != b[f]
        }
        roles = {}
        for f in a["roles"].keys() | b["roles"].keys():
            old, new = a["roles"].get(f), b["roles"].get(f)
            if old != new:
                roles[f] = dict(before=old, after=new)
        if roles:
            delta["roles"] = roles
        assert impact.get("port", {}) == delta
        if k.startswith("heavy"):
            assert not impact["bom"] and not impact["routes_unchanged"]
            if k == "heavy10":
                assert a["unit"] != b["unit"] and roles and impact["nets"]
    report = read(root / "load20/build.json")["reply"]["thermal_search"]
    assert report["adopted"] and report["widened_segments"] > 0
    moves = read(root / "load10/package/source.json")["solution"]["process_search"][
        "edits"
    ]
    assert any("removed_via" in row and "shared_via" in row for row in moves)


def audit(root, api):
    cases, edits, misses, held = inputs(api)
    proof = ranges.verify(root, api, cases, edits, misses)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in proof["checks"].values()
    )
    verify_ports(root, cases, edits)
    proof["held"] = refusals(root, api, cases, held)
    proof["wire"] = compact(root, api)
    if (root / "before").exists():
        proof["before"] = paired(root, api, cases)
    proof["thermal"] = thermal(root, api)
    proof["fixed"] = same_artwork(root, api)
    return proof


def thermal_plan(api):
    """Only load, channel count or catalog foil changes between parent and child."""
    base, _, _, _ = inputs(api)

    def load(q, ma):
        (cpu,) = [m["id"] for m in q["brief"]["instances"] if m["module"] == "spi_host"]
        return [dict(op="set", id=cpu, param="external_ma", value=ma)]

    samples = {k: base[k] for k in ("lite30", "heavy30")}
    for k, ma in [
        ("load20", 25),
        ("quad20", 25),
        ("quad20", 30),
        ("heavy30", 35),
        ("split10", 30),
    ]:
        samples[k[:-2] + str(ma)] = trials.patched(base[k], load(base[k], ma))
    edits = {
        "quad25": (
            "load25",
            trials._bank_step(samples["load25"], samples["quad25"])["changes"],
        ),
        "quad30": ("quad25", load(samples["quad25"], 30)),
        "heavy30": ("lite30", [dict(op="constrain", copper_um=[70, 70])]),
        "heavy35": ("heavy30", load(samples["heavy30"], 35)),
    }
    for key, (parent, patch) in edits.items():
        assert trials.patched(samples[parent], patch) == samples[key]
    over = load(samples["lite30"], 40)
    return samples, edits, over


def thermal_runs(root, api, exe):
    samples, edits, over = thermal_plan(api)
    blocked = trials.patched(samples["lite30"], over)
    ranges.execute(
        root,
        api,
        exe,
        samples,
        edits,
        {},
        thermal_profiles=True,
        held={"lite40": sha256(enc(blocked)).hexdigest()},
    )


def thermal_refusal(root, api, exe=None):
    cases, _, over = thermal_plan(api)
    parent = root / "lite30"
    denied = trials.patched(cases[parent.name], over)
    folder = root / "lite40"
    plan = read(root / "freeze.json")
    frozen = plan["frozen"]
    assert plan["held"] == {folder.name: sha256(enc(denied)).hexdigest()}
    if exe:
        assert api.fingerprint(exe) == frozen
        row = trials._two_face_project(
            exe, folder, denied, api, hardware_037.tokenizer(), frozen
        )
        save(folder / "result.json", row)
    row = read(folder / "result.json")
    assert (
        not row["written"] and not row["open"] and row["failure"] == "power_or_thermal"
    )
    trials._audit_projects(root, api, [(folder.name, denied, row, frozen)])
    assert not (folder / "package").exists()
    step = dict(
        changes=over, **{"from": read(parent / "package/receipt.json")["revision"]}
    )
    trials._reject_preview(
        parent, step, folder / "rejected.json", frozen, api, exe, target=folder
    )
    d = read(folder / "blocked.json")["design"]
    search = d["thermal_search"]
    assert not search["adopted"] and search["limit_k"] == 30
    assert all(trial["ok"] is False for trial in search["trials"])
    assert (
        row["power"]["max_rise_k"] == search["initial_max_rise_k"] > search["limit_k"]
    )
    final = search["trials"][-1]
    assert (
        final["profiles"]
        and final["max_rise_k"] <= 30
        and final["mesh"]["status"] == "FAIL"
    )
    return row


def profile_compare(root, api, cases, before=None):
    """Compare just the original copper, then replay the old grid failures."""
    import module_readback as rb
    from carrier_physical_061 import canonical
    from math import dist, isclose

    keys = ("lite30", "quad25", "quad30", "heavy35")
    paired(root, api, cases, before, keys=keys)
    result = {}
    for key in keys:
        base = root / "before" / key
        old, new = [
            read(folder / "package/source.json") for folder in [base, root / key]
        ]
        left, right = [
            read(folder / "package/design.json") for folder in [base, root / key]
        ]
        assert {
            k for k in left.keys() | right.keys() if left.get(k) != right.get(k)
        } == {"contacts", "routes"}
        trigger = new["thermal_search"]
        assert trigger.get("previous") == old.get("thermal_search")
        assert (
            trigger["initial_mesh"]["after_access"]
            == old["thermal_sensitivity"]["after_access"]
            == canonical(left["routes"])
        )
        assert rb.undo_profiles(new["solution"], trigger) == old["solution"]["routes"]
        assert old["solution"]["board"] == new["solution"]["board"]
        accepted = trigger["trials"][-1]
        assert accepted["after_access"] == canonical(right["routes"])
        assert all(not r["ok"] and r.get("error") for r in trigger["trials"][:-1])
        moved = {}
        for a, b in zip(left["routes"], right["routes"], strict=True):
            assert a["net"] == b["net"] and a["vias"] == b["vias"]
            if a.get("probe") != b.get("probe"):
                assert a["probe"][1] == b["probe"][1]
                moved[a["net"]] = dist(a["probe"][0], b["probe"][0])
        # Four native grids on the *old* CAM. The newer trigger may stop
        # early on the first failed corner, not the absolute peak.
        checks = thermal(
            root / "before",
            api,
            before,
            keys=[key],
            reference=(200,) if key == "quad25" else (),
        )[key]
        data = {
            (r["index"], r["pitch_um"]): r
            for h in (200, 400)
            for r in read(base / f"mesh-{h}.json")["rows"]
        }
        sample = trigger["initial_mesh"]
        for v in rb.probe_order(sample, len(left["mixed_cases"]["cases"])):
            for r in v["rows"]:
                native = data[v["case"], r["pitch_um"]]
                assert isclose(native["max_rise_k"], r["max_rise_k"], abs_tol=1e-6)
                assert r["hotspot"][:2] == native["hotspot"][:2]
        verdict = old["thermal_sensitivity"]["status"]
        assert max(checks["peaks"].values()) > trigger["limit_k"]
        if key == "quad25":
            assert (
                verdict == "screened"
                and checks["peaks"][200] > 30
                and checks["peaks"][250] < 30
            )
        else:
            assert verdict == "FAIL"
        result[key] = dict(
            before=checks,
            reported=verdict,
            trigger_k=trigger["initial_max_rise_k"],
            moved_um=moved,
            uniform=len(
                trigger.get("previous", {}).get("trials", [{}])[-1].get("widths", [])
            ),
            profiled=len(accepted["profiles"]),
            pieces=sum(len(x["parts"]) for x in accepted["profiles"]),
        )
    return result


def screen_controls(root):
    """Corrupt both copies when a source report also occurs in the retry log."""
    from copy import deepcopy
    import module_readback as rb

    pkg = root / "quad25/package"
    original = read(pkg / "source.json")
    brief, live, review = [
        read(pkg / (k + ".json")) for k in ("request", "design", "review")
    ]

    def inspect(src):
        return rb.thermal_readback(brief, live, src, review)

    assert inspect(original)["sensitivity"]["status"] == "screened"

    def hotter(p):
        p["rows"][0]["hotspot"][2] += 40
        p["rows"][0]["max_rise_k"] += 40

    def update_peak(p):
        # A physically inconsistent verdict cannot be hidden below a cooler headline.
        hotter(p["other_cases"][0])

    def alter_count(p):
        p["declared_cases"] -= 1
        p["other_cases"].pop()

    def alter_winner(p):
        # Swap the limiting case with a real complete row. Preserve each row's
        # values, identities and copper so only the headline order is wrong.
        other = p["other_cases"][0]
        p["other_cases"] = [*p["other_cases"][1:], {k: p[k] for k in other}]
        p.update(other)

    failures = []
    for key, change in {
        "grid_missing": lambda p: p["rows"].pop(),
        "last_missing": lambda p: p["other_cases"].pop(),
        "count": alter_count,
        "winner": alter_winner,
        "wrong_case": lambda p: p["other_cases"][2].update(case=1),
        "hidden_hot": update_peak,
        "status": lambda p: p["other_cases"][0].update(status="FAIL"),
        "not_balanced": lambda p: p["other_cases"][-1]["rows"][0].update(balance_w=1.0),
        "reordered": lambda p: p["other_cases"].reverse(),
        "altered_mesh": lambda p: p["other_cases"][0]["rows"][-1].update(pitch_um=400),
        "other_access": lambda p: p["other_cases"][0].update(after_access="0" * 64),
        "base_corner": lambda p: p.update(nominal_case=0),
        "false_qualification": lambda p: p["other_cases"][0].update(
            mesh_qualified=True
        ),
    }.items():
        src = deepcopy(original)
        probe = src["thermal_sensitivity"]
        change(probe)
        src["thermal_search"]["trials"][-1]["mesh"] = deepcopy(probe)
        try:
            inspect(src)
        except AssertionError:
            failures.append(key)
        else:
            raise AssertionError(key)
    for key, change in {
        "old_trace": lambda e, t, p: e.update(original="0" * 64),
        "stale_spread": lambda e, t, p: e["previous"]["trials"][-1].update(
            after_access="0" * 64
        ),
        "stale_peak": lambda e, t, p: e.update(initial_max_rise_k=90),
        "altered_initial": lambda e, t, p: e["initial_mesh"]["rows"].pop(),
        "width": lambda e, t, p: p["parts"][0].update(width=5000),
        "start": lambda e, t, p: p["from"]["a"].__setitem__(0, p["from"]["a"][0] + 1),
        "boundary": lambda e, t, p: p.update(append=0),
        "missing_segment": lambda e, t, p: t["profiles"].pop(),
        "stale_access": lambda e, t, p: t.update(after_access=e["original"]),
    }.items():
        src = deepcopy(original)
        event = src["thermal_search"]
        trial = event["trials"][-1]
        change(event, trial, trial["profiles"][-1])
        try:
            inspect(src)
        except AssertionError:
            failures.append(key)
        else:
            raise AssertionError(key)
    return failures


def check_screens(root, cases, edits):
    """All channels, not just the worst nominal operating point, must be represented."""
    from math import isclose
    import module_readback as rb

    out = {}
    for key, q in cases.items():
        folder = root / key
        pkg = folder / "package"
        src = read(pkg / "source.json")
        reply = read(folder / "build.json")["reply"]
        nominal = read(pkg / "review.json")["power"]["cases"]
        rows = src["thermal_sensitivity"]
        summary = reply["thermal_sensitivity"]
        declared = len(nominal)
        assert (
            declared
            == 2 * reply["channels"]
            == summary["sampled_cases"]
            == summary["declared_cases"]
        )
        assert summary["grids"] == 3 and len(rows["other_cases"]) == declared - 1
        assert summary["status"] == rows["status"] == "screened"
        assert (
            reply["independent_review"] == "UNKNOWN"
            and reply["risk"] == "application_unverified"
        )
        assert "thermal_mesh_convergence_unverified" in reply["evidence_gaps"]
        assert (
            not summary["mesh_qualified"]
            and summary["limit_k"] == q["common"]["max_temperature_rise_c"] == 30
        )
        assert rows["case"] == summary["case"]
        peak = max(
            r["max_rise_k"] for v in rb.probe_order(rows, declared) for r in v["rows"]
        )
        assert peak == summary["max_rise_k"] < summary["limit_k"]
        if "thermal_search" in src:
            event = src["thermal_search"]
            log = reply["thermal_search"]
            assert log["adopted"] and log["attempts"] == len(event["trials"])
            assert log["initial_rise_k"] == event["initial_max_rise_k"]
            trial = event["trials"][-1]
            assert len(trial.get("profiles", [])) == log.get("profiled_segments", 0)
            assert log["widened_segments"] == len(trial["widths"]) + log.get(
                "profiled_segments", 0
            )
        out[key] = dict(summary=summary, nominal=max(v["rise_k"] for v in nominal))
    for key, (parent, _) in edits.items():
        log = read(root / key / "edit/session.json")
        for position, which in (("before", parent), ("after", key)):
            screen = log["preview"]["impact"]["screen"][position]
            assert screen["thermal_sensitivity"] == out[which]["summary"]
            assert isclose(screen["max_rise_k"], out[which]["nominal"], abs_tol=1e-10)
    return out


def thermal_study(root, api, exe, before=None):
    thermal_runs(root, api, exe)
    cases, _, _ = thermal_plan(api)
    thermal_refusal(root, api, exe)
    compact(root, api, exe)
    thermal(root, api, exe, keys=cases)
    same_artwork(root, api, exe)
    if before:
        profile_compare(root, api, cases, before)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return thermal_audit(root, api)


def thermal_audit(root, api):
    cases, edits, _ = thermal_plan(api)
    result = ranges.verify(root, api, cases, edits, {})
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(row) == 6 and set(row.values()) == {"PASS"}
        for row in result["checks"].values()
    )
    result["refused"] = thermal_refusal(root, api)
    result["tampered"] = screen_controls(root)
    result["screens"] = check_screens(root, cases, edits)
    result["mesh"] = thermal(root, api, keys=cases)
    for k, row in result["mesh"].items():
        assert max(row["peaks"].values()) < cases[k]["common"]["max_temperature_rise_c"]
    result["wire"] = compact(root, api)
    result["foil"] = same_artwork(root, api)
    if (root / "before").exists():
        result["paired"] = profile_compare(root, api, cases)
    return result


def bridge_plan(api):
    import module_catalog as catalog

    base = inputs(api)[0]["lite10"]
    first = [catalog.resistor("bleed", "VCC", "GND", "CRCW08051K00FKEA")]
    first[0]["instance"]["bind"] = {"A": "VCC", "B": "GND"}
    second = [dict(op="constrain", copper_um=[70, 70])]
    cases = {"base": base, "loaded": trials.patched(base, first)}
    cases["thick"] = trials.patched(cases["loaded"], second)
    edits = {"loaded": ("base", first), "thick": ("loaded", second)}
    bad = {
        "power": (
            "loaded",
            [catalog.resistor("another", "GND", "VCC", "CRCW080533R0FKEA")],
            "E_MODULE_POWER",
        )
    }
    return cases, edits, bad


def verify_bridge(root, api, *, prior=False):
    import module_readback as oracle
    from math import isclose

    cases, edits, bad = bridge_plan(api)
    report = ranges.verify(root, api, cases, edits, bad)
    for name, checks in report["checks"].items():
        expected = {k: "PASS" for k in ("M09", "M10", "M11", "l2", "geometry", "cam")}
        if prior and name in ("loaded", "edit/loaded"):
            expected["M09"] = "UNKNOWN"
        assert checks == expected, (name, checks)
    profiles = check_screens(root, cases, edits)
    shunts = {}
    totals = {}
    boards = {}
    for key, q in cases.items():
        folder = root / key
        d = boards[key] = read(folder / "package/design.json")
        src = read(folder / "package/source.json")
        brief = read(folder / "build.json")["reply"]
        if key == "base":
            assert "rail_shunts" not in brief and "rail_shunts" not in d["port"]
        else:
            loads = oracle.passive_network(q["brief"], d, src)
            assert set(loads) == {"bleed"}
            e = loads["bleed"]
            stats = shunts[key] = brief["rail_shunts"]
            assert stats["count"] == 1 and stats["film_temperature"] == "UNKNOWN"
            assert (
                "rail_shunt_film_temperature_drift_and_pulses" in brief["evidence_gaps"]
            )
            assert isclose(e["amps"], 3.399 / (1000 * 0.99), abs_tol=1e-12)
            assert isclose(e["power_w"], e["amps"] * 3.399, abs_tol=1e-12)
            for field in ("power_w", "amps"):
                assert isclose(e[field], stats[field], abs_tol=1e-12)
            base = boards["base"]
            assert d["schematic"]["bom"] == base["schematic"]["bom"] | {
                "bleed": "CRCW08051K00FKEA"
            }
            assert d["schematic"]["nets"].keys() == base["schematic"]["nets"].keys()
            for z, y in zip(
                d["mixed_cases"]["cases"], base["mixed_cases"]["cases"], strict=True
            ):
                assert isclose(
                    z["conditions"]["loads"][0]["amps"]
                    - y["conditions"]["loads"][0]["amps"],
                    e["amps"],
                    abs_tol=1e-12,
                )
            log = read(folder / "edit/session.json")
            parent, changes = edits[key]
            for point in ("opened", "restored"):
                assert log[point].get("rail_shunts") == shunts.get(parent)
                assert log[point]["thermal_sensitivity"] == profiles[parent]["summary"]
            for point in ("preview", "committed", "cold"):
                assert log[point]["rail_shunts"] == stats
                assert log[point]["thermal_sensitivity"] == profiles[key]["summary"]
            screen = log["preview"]["impact"]["screen"]
            assert screen["before"].get("rail_shunts") == shunts.get(parent)
            assert screen["after"]["rail_shunts"] == stats
        totals[key] = dict(
            components=len(d["schematic"]["bom"]),
            nets=len(d["schematic"]["nets"]),
            foil=d["board"]["copper"],
            revision=brief["revision"],
            thermal=profiles[key],
        )
    # Foil can change the selected serial peripheral and pin mapping.
    a, b = [boards[k] for k in ("loaded", "thick")]
    assert a["schematic"]["bom"] == b["schematic"]["bom"]
    left, right = [v["schematic"]["nets"] for v in (a, b)]
    assert left.keys() == right.keys()
    changed = {net for net in left if left[net] != right[net]}
    impact = read(root / "thick/edit/session.json")["preview"]["impact"]
    assert set(impact["nets"]) == changed and not impact["bom"]
    assert impact["board"]["copper_um"] == dict(before=None, after=[70, 70])
    if changed:
        assert set(impact["port"]["roles"]) == changed
        assert impact["port"]["unit"] == dict(
            before=a["port"]["unit"], after=b["port"]["unit"]
        )
        for net in changed:
            roles = impact["port"]["roles"][net]
            assert roles == dict(
                before=a["port"]["roles"][net], after=b["port"]["roles"][net]
            )
            assert set(left[net]) - set(right[net]) == {roles["before"]["terminal"]}
            assert set(right[net]) - set(left[net]) == {roles["after"]["terminal"]}
    delivery = read(root / "loaded/build.json")["reply"]
    assert delivery["surface_estimate"]["pending_nets"] == int(prior)
    fab = read(root / "loaded/independent.json")["fabrication"]["checks"]["M09"]
    slits = fab["geometry"]["open_slits"]
    holes = fab["geometry"]["cavities"]
    if prior:
        assert set(fab["gaps"]) == {"SAME_NET_VOID_REVIEW", "ENCLOSED_SAME_NET_CAVITY"}
        assert slits and holes
    else:
        assert not slits and not holes
    report["ports"] = impact.get("port")
    report["surface"] = dict(slits=slits, holes=holes)
    assert shunts["loaded"] == shunts["thick"]
    assert totals["thick"]["foil"] == [70, 70] and totals["loaded"]["foil"] == [35, 35]
    reply = read(root / "refused/power-direct.json")["reply"]
    assert (
        reply["hint"]
        and reply["stress"]["demand_w"] > reply["stress"]["standard_p70_w"] == 0.125
    )
    return dict(report, loads=shunts, boards=totals)


def bridge_runs(root, api, exe):
    cases, edits, bad = bridge_plan(api)
    ranges.execute(root, api, exe, cases, edits, bad, two_sheet_shunts=True)


def bridge_study(root, api, exe, before):
    bridge_runs(root, api, exe)
    bridge_runs(root / "before", api, before)
    bridge_heat(root, api, exe)
    return bridge_audit(root, api)


def bridge_heat(root, api, exe=None):
    meshes = thermal(root, api, exe, keys=("loaded", "thick"))
    for record in meshes.values():
        assert max(record["peaks"].values()) <= 30
    return dict(meshes=meshes, foil=same_artwork(root, api, exe, key="loaded"))


def bridge_audit(root, api):
    from common_024 import sha

    old = root / "before"
    for path in (root, old):
        assert read(path / "freeze.json")["two_sheet_shunts"] is True
    before = verify_bridge(old, api, prior=True)
    report = verify_bridge(root, api)
    left, right = [read(p / "freeze.json") for p in (old, root)]
    assert left["frozen"]["executable"] != right["frozen"]["executable"]
    assert (
        left
        | {"frozen": left["frozen"] | {"executable": right["frozen"]["executable"]}}
        == right
    )
    changes = {}
    for key in bridge_plan(api)[0]:
        a, b = [p / key / "package" for p in (old, root)]

        def files(folder):
            return {
                path.relative_to(folder).as_posix(): sha(path)
                for path in folder.rglob("*")
                if path.is_file()
            }

        x, y = files(a), files(b)
        assert x.keys() == y.keys()
        changes[key] = sorted(f for f in x if x[f] != y[f])
        prior, now = [read(p / "design.json") for p in (a, b)]
        assert prior["schematic"] == now["schematic"]
        assert prior["board"]["parts"] == now["board"]["parts"]
        if key == "loaded":
            original, corrected = [
                {r["net"]: r for r in d["routes"]} for d in (prior, now)
            ]
            assert original.keys() == corrected.keys()
            altered = sorted(net for net in original if original[net] != corrected[net])
            solution = read(b / "source.json")["solution"]["process_search"]
            assert not solution["after"]
            # The defect witness is taken from independent CAM, never injected into the design.
            missed = {s["net"] for s in before["surface"]["slits"]}
            joint = [e for e in solution["edits"] if "removed_via" in e]
            assert {e["net"] for e in joint} == missed
            for e in joint:
                net = e["net"]
                old_vias, new_vias = [
                    {tuple(v["at"]) for v in r[net]["vias"]}
                    for r in (original, corrected)
                ]
                assert tuple(e["removed_via"]) in old_vias - new_vias
                assert tuple(e["shared_via"]) in old_vias & new_vias
                assert len(old_vias) == len(new_vias) + 1
            report["rerouted"] = altered
    if (root / "regression").is_dir():
        report["regression"] = bridge_regression(root, api)
    return dict(report, before=before, changed_files=changes, **bridge_heat(root, api))


def bridge_regression(root, api):
    """Recheck changed thermal candidates and the inventory of companion builds."""
    from pathlib import Path
    from common_024 import sha

    folder = root / "regression"
    summary = read(folder / "summary.json")
    frozen = read(root / "freeze.json")["frozen"]
    assert frozen == summary["frozen"] == read(folder / "freeze.json")["frozen"]
    cases = thermal_plan(api)[0]
    rows = summary["rows"]
    assert {
        k.split("/", 1)[1] for k in rows if k.startswith("thermal/")
    } == cases.keys()
    changes = {}
    rerouted = []

    def inventory(pkg):
        return {
            p.relative_to(pkg).as_posix(): sha(p) for p in pkg.rglob("*") if p.is_file()
        }

    for key, row in rows.items():
        group, name = key.split("/")
        if group == "examples":
            q = read(Path("examples/composition") / (name + ".json"))
        elif group == "four":
            q = read(root.parent / "rail-shunts" / name / "input.json")
        else:
            assert group == "thermal"
            q = cases[name]
        assert sha256(enc(q)).hexdigest() == row["input"]
        assert len(row["checks"]) == 6 and set(row["checks"].values()) == {"PASS"}
        if not row["changed"]:
            continue
        assert group == "thermal"
        old = root.parent / "thermal-copper" / name / "package"
        after = folder / name
        new = after / "package"
        a, b = inventory(old), inventory(new)
        assert a.keys() == b.keys() and len(a) == row["files"]
        assert sorted(k for k in a if a[k] != b[k]) == row["changed"]
        run = read(after / "build.json")
        control = read(after / "control.json")
        assert run["frozen"] == frozen and run["cost"] == row["cost"]
        assert control["frozen"] == read(root / "before/freeze.json")["frozen"]
        assert control["reply"]["receipt_sha256"] == a["receipt.json"]
        assert run["reply"]["receipt_sha256"] == b["receipt.json"]
        assert read(new / "request.json") == q["brief"]
        assert read(new / "receipt.json")["execution"]["common"] == q["common"]
        audit = api.audit(new)
        assert row["revision"] == audit["revision"] == run["reply"]["revision"]
        assert {k: v["status"] for k, v in audit["checks"].items()} == row["checks"]
        x, y = [read(p / "design.json") for p in (old, new)]
        for field in ("schematic", "board", "mixed_cases"):
            assert x[field] == y[field]
        left, right = [{r["net"]: r for r in d["routes"]} for d in (x, y)]
        assert left.keys() == right.keys()
        changes[name] = sorted(net for net in left if left[net] != right[net])
        if changes[name]:
            rerouted.append(name)
    assert len(rows) == 34 and len(changes) == 3 and len(rerouted) == 2
    samples = thermal(folder, api, keys=rerouted)
    for name in rerouted:
        assert (
            max(samples[name]["peaks"].values())
            <= cases[name]["common"]["max_temperature_rise_c"]
        )
    return dict(recorded=len(rows), changed=changes, thermal=samples)
