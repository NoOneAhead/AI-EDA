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


def paired(root, api, cases, before=None):
    """Build the exact same declarations with the previous engine and the same library."""
    keys = ("load10", "load20", "quad10", "split10", "lite10")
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


def thermal(root, api, exe=None):
    """All channel and corner combinations on the final artwork, including the cold grid."""
    import module_screen as screens
    import module_heat as heat

    frozen = read(root / "freeze.json")["frozen"]
    if exe:
        assert api.fingerprint(exe) == frozen
    result = {}
    for k in ("lite30", "heavy30"):
        pkg = root / k / "package"
        d = read(pkg / "design.json")
        index = read(pkg / "receipt.json")
        identity = dict(revision=index["revision"], board=d["key"])
        cases = d["mixed_cases"]["cases"]
        assert len(cases) == 4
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
        for check in source["rows"]:
            ref = data[source["case"], check["pitch_um"]]
            screens.close(ref["max_rise_k"], check["max_rise_k"], 1e-6)
            assert ref["hotspot"][:2] == check["hotspot"][:2]
        same = [
            screens.reference_point(
                root, k, peaks[p]["index"], (8, 16, 32), api, exe, mesh=peaks[p]
            )
            for p in (200, 250)
        ]
        assert all(r["same_discretization"] == "matched" for r in same)
        result[k] = dict(
            peaks={p: r["max_rise_k"] for p, r in peaks.items()}, reference=same
        )
    assert (
        max(result["lite30"]["peaks"].values())
        > 30
        > max(result["heavy30"]["peaks"].values())
    )
    return result


def compact(root, api, exe=None):
    """Confirm receipt and risk exactly across both forms of the five-call edit."""
    import module_review_cost as review

    cases, edits, _, _ = inputs(api)
    frozen = read(root / "freeze.json")["frozen"]
    bpe = hardware_037.tokenizer()
    costs = {}
    if exe:
        assert api.fingerprint(exe) == frozen
    for k in ("quad10", "heavy10"):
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


def same_artwork(root, api, exe=None):
    """Vary foil and complementary core thickness only. Do not fabricate this sensitivity."""
    import module_heat as heat
    import module_screen as screens

    key = "lite30"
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
