"""Frozen hardware_project experiments for independent component tolerances."""

from copy import deepcopy
from hashlib import sha256
from math import isclose, sqrt
from pathlib import Path

import hardware_037
import module_catalog as catalog
import module_trials as trials
from common_024 import enc, read, save, sha


def change(mode):
    return dict(op="constrain", electrical=dict(tolerance=mode))


def set_part(name, number):
    return dict(op="set", id=name, param="mpn", value=number)


def unfold(q, stage):
    """Keep the module immutable. Reuse its terminal map and the same physical refs."""
    literal = catalog.expand(deepcopy(q), [stage])
    edits = [dict(op="remove", id=stage)]
    for item in literal["brief"]["instances"]:
        if item["id"].startswith(stage + "_"):
            if item["id"] == stage + "_R1":
                item["mpn"] = "ERA6AEB103V"
            edits.append(dict(op="add", instance=item))
    return edits


def divider(*, standard=True):
    q = read(Path("examples/composition/ladder.json"))
    t = q["brief"]
    t["instances"] = [
        t["instances"][0],
        dict(id="R1", mpn="CRCW080533R0FKEA", bind={"1": "IN", "2": "OUT"}),
    ]
    t["electrical"] = dict(
        input="IN",
        output="OUT",
        bias_v=sqrt(4 * 33.165 * (0.12500025 if standard else 0.2500005)),
        source_ohm=16.0,
        load_ohm=17.165,
        dc_v=[1.0, 2.0],
    )
    return q


def inputs(*, standard=True):
    cases, _ = catalog.measured()
    edits, misses = {}, {}
    fixes = {
        "cascade": [set_part("R1", "ERA6AEB472V")],
        "gain": [set_part("R2", "ERA6AEB103V")],
        "three": unfold(cases["three"], "slow"),
    }
    for before, q in list(cases.items()):
        patch = [change("interval")]
        if before in fixes:
            misses[before] = (before, list(patch), "E_MODULE_LIMIT")
            patch.extend(fixes[before])
        key = before + "_range"
        cases[key] = trials.patched(q, patch)
        edits[key] = before, patch
    misses["last"] = (
        "three",
        [change("interval"), *unfold(cases["three"], "last")],
        "E_MODULE_LIMIT",
    )
    for k, q in [
        ("notch", read(Path("examples/composition/twin-t.json"))),
        ("divider", divider(standard=standard)),
    ]:
        cases[k] = trials.patched(q, [change("corners")])
        misses[k] = k, [change("interval")], "E_MODULE_LIMIT"
    if standard:
        old = divider(standard=False)["brief"]["electrical"]["bias_v"]
        misses["previous_divider"] = (
            "divider", [dict(op="constrain", electrical=dict(bias_v=old))], "E_MODULE_LIMIT"
        )
    misses["injected"] = (
        "ladder",
        [dict(op="constrain", electrical={"tolerance": {"R1": 0.001}})],
        "E_MODULE_MODEL",
    )
    # A lower bound within the numerical guard cannot be declared safe.
    marginal = deepcopy(cases["ladder"]["brief"]["electrical"]["ac"])
    marginal[0]["gain_db"][0] = -10.908474369
    misses["numeric"] = (
        "ladder",
        [dict(op="constrain", electrical=dict(tolerance="interval", ac=marginal))],
        "E_MODULE_UNRESOLVED",
    )
    return cases, edits, misses


def controls(folder, api, frozen, cases, misses, exe=None):
    denied = {}
    for key, (parent, changes, code) in misses.items():
        source = folder / parent
        step = {
            "from": read(source / "package/receipt.json")["revision"],
            "changes": changes,
        }
        output = folder / "refused" / (key + ".json")
        q = trials.patched(cases[parent], changes)
        denied[key] = sha256(enc(q)).hexdigest()
        path = folder / "refused" / key
        if exe:
            row = catalog.blocked(exe, q, path, api, hardware_037.tokenizer())
            save(folder / "refused" / (key + "-direct.json"), row)
        row = read(folder / "refused" / (key + "-direct.json"))
        assert not path.exists() and row["input_sha256"] == denied[key]
        trials._reject_preview(
            source, step, output, frozen, api, exe, target=None, expected=code
        )
        live = read(output)["rejected"]
        direct = row["reply"]
        assert live["diagnostic"] == {k: v for k, v in direct.items() if k != "error"}
        assert live["rejection"] == direct["error"] and direct["code"] == code
        if code == "E_MODULE_LIMIT":
            counterexample(cases[parent], q, direct, source)
    return denied


def execute(folder, api, exe, cases, edits, misses, **metadata):
    assert __debug__ and not folder.exists()
    frozen = api.fingerprint(exe)
    bpe = hardware_037.tokenizer()
    plan = dict(
        frozen=frozen,
        inputs={k: sha256(enc(q)).hexdigest() for k, q in cases.items()},
        catalog_edits=edits,
        misses=misses,
        **metadata,
        tokenizer=bpe.name if bpe else None,
    )
    save(folder / "freeze.json", plan)
    results = {
        k: trials._two_face_project(exe, folder / k, q, api, bpe, frozen)
        for k, q in cases.items()
    }
    denied = controls(folder, api, frozen, cases, misses, exe)
    moves = {}
    for key, (parent, changes) in edits.items():
        moves[key] = trials.exchange(
            exe, folder / parent, folder / key, dict(changes=changes), bpe, api
        )
        assert api.fingerprint(exe) == frozen
    save(
        folder / "summary.json",
        dict(cases=results, edits=moves, frozen=frozen, denied=denied),
    )
    repeat(folder, api, cases, results, exe)
    assert api.fingerprint(exe) == frozen


def study(folder, api, exe, before=None):
    cases, edits, misses = inputs()
    execute(folder, api, exe, cases, edits, misses, standard_p70=True)
    substitution(folder, api, cases, exe)
    assert api.fingerprint(exe) == read(folder / "freeze.json")["frozen"]
    if before:
        price(folder, api, exe, before)
    return audit(folder, api)


def counterexample(parent, q, reply, source):
    from math import log10
    import module_readback as rb
    import module_transfer as tx

    t = q["brief"]["electrical"]
    board = read(source / "package/design.json")
    index = read(source / "package/receipt.json")
    data = rb.inspect(parent["brief"], board, index)
    cards, _, roles, _, logical = rb.declarations(parent["brief"], board)
    pins = rb.rb.assign(logical)
    if q["brief"]["instances"] != parent["brief"]["instances"]:
        old, new = parent["brief"]["instances"], q["brief"]["instances"]
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        if len(old) == len(new) and all(
            "mpn" in a and dict(a, bind=b["bind"]) == b for a, b in changed
        ):
            # Rebuild the failed pad map, before any fabrication step. Restrict
            # this witness to passive edits without a supply or topology change
            # outside the changed device's terminal assignment.
            assert q == dict(parent, brief=dict(parent["brief"], instances=new))
            for a, b in changed:
                assert a.keys() == {"id", "bind", "mpn"}
                card = cards[a["id"]]
                assert all(p["role"] == "passive" for p in card["pins"])
                before, after = (rb._catalog_part(t)["pins"] for t in (a, b))
                for i, (x, y) in enumerate(zip(before, after, strict=True), 1):
                    k = f"{a['id']}.{i}"
                    assert x == pins[k] and y in logical["nets"]
                    pins[k] = y
        else:
            assert q == trials.patched(
                parent, [change("interval"), *unfold(parent, "last")]
            )
            cards["last_R1"] = rb.device("ERA6AEB103V")[0]
    ledger = {}
    _, _, _, nodes, fixed, parts, amps, tol = tx.network(
        t, board["source"], cards, pins, roles, data["supplies_mv"], regulated=ledger
    )
    metric = reply["violation"]
    if metric["metric"].startswith("demand_a:"):
        ident = metric["metric"].split(":", 1)[1]
        results = []
        tx._solve(nodes, fixed, parts, amps, t, 0, results)
        rows = tx.rail_conditions(ledger, results[0][1], parts, amps, t, overload=ident)
        (rail,) = [row for row in rows.values() if row["id"] == ident]
        assert metric["range"] == [0.0, rail["limit_ma"] / 1000.0]
        assert isclose(metric["actual"], rail["modeled_ma"] / 1000.0, abs_tol=1e-10)
        return
    y, bounds = metric["actual"], metric["range"]
    if metric["metric"].startswith("input_v:"):
        from module_feeds import draws

        ident = metric["metric"].split(":", 1)[1]
        (reg,) = [v for v in ledger["outputs"].values() if v["id"] == ident]
        assert reply["location"] == ident
        assert bounds == [mv / 1000 for mv in cards[ident]["supply_mv"]]
        feeds = board["board"]["rules"]["series_feed_from"]
        assert reg["cp"] in feeds and q["brief"]["instances"] == parent["brief"]["instances"]
        if "corner" in reply:
            hit = reply["corner"]
            axis = [r[0] for r in sorted(parts, key=lambda x: (x[3],x[0]))]
            assert 0 <= hit["mask"] < (1 << len(axis))
            for sign, key in ((True,"high"),(False,"low")):
                assert hit[key] == [n for j,n in enumerate(axis) if bool(hit["mask"] & (1 << j)) == sign]
            parts = [
                (ref, p, n, kind, v * (1 + tol[ref] * (1 if ref in hit["high"] else -1)), limits)
                for ref,p,n,kind,v,limits in parts
            ]
        # Use the independent amplifier output KCL before applying the load
        # to the private node. Its resulting voltage must violate the card.
        log = []
        tx._solve(nodes, fixed, parts, amps, t, 0, log)
        demand = draws(feeds, ledger, tx.rail_conditions(ledger, log[-1][1], parts, amps, t))
        tx._solve(nodes, fixed, parts, amps, t, 0, log, input_loads=demand)
        actual = log[-1][1][reg["cp"]].real
        assert not bounds[0] <= actual <= bounds[1]
        assert isclose(actual, y, rel_tol=1e-11, abs_tol=1e-12)
        return
    if metric["metric"].startswith("power_w:"):
        ident = metric["metric"].split(":", 1)[1]
        overrides = {}
        if "corner" in reply:
            hit = reply["corner"]
            assert set(hit["low"]).isdisjoint(hit["high"])
            assert set(hit["low"] + hit["high"]) == set(tol)
            for i, name in enumerate(sorted(tol)):
                assert bool(hit["mask"] & (1 << i)) == (name in hit["high"])
            overrides = {
                k: v * (1 + tol[k] * (1 if k in hit["high"] else -1))
                for k, _, _, _, v, _ in parts if k in tol
            }
        if "interior" in reply:
            assert not overrides
            info = reply["interior"]
            overrides = info["values_si"]
            assert set(overrides) <= set(tol) and info["unspecified"] == "nominal"
            assert any(0 < abs(overrides[k] / v - 1) < tol[k]
                       for k, _, _, _, v, _ in parts if k in overrides)
        used = []
        for k, p, n, kind, v, limit in parts:
            x = overrides.get(k, v)
            assert abs(x/v-1) <= tol.get(k, 0) + 1e-12
            used.append((k, p, n, kind, x, {}))
        results = []
        tx._solve(nodes, fixed, used, amps, t, 0, results)
        voltages = results[0][1]
        (_, p, n, kind, x, _), = [row for row in used if row[0] == ident]
        assert kind == "R"
        actual = abs(voltages[p] - voltages[n])**2 / x
        rating, = [row[-1]["rated_w"] for row in parts if row[0] == ident]
        assert bounds[0] in (None, 0) and bounds[1] == rating
        assert actual > rating and isclose(y, actual, abs_tol=1e-12, rel_tol=1e-7)
        if len(parts) == 1 and "interior" in reply and "load_ohm" in t:
            assert isclose(x, t["source_ohm"] + t["load_ohm"])
            assert isclose(y, x * (t["bias_v"] / (x + t["source_ohm"] + t["load_ohm"])) ** 2)
        return
    assert not bounds[0] <= y <= bounds[1]
    if "outputs" in t:
        net = reply["location"]
        assert net in t["outputs"]
        t = dict(t, output=net, **t["outputs"][net])
    assert reply["location"] == t["output"]
    dc = metric["metric"] == "dc_v"
    if "interior" not in reply:
        assert dc or metric["metric"] == "gain_db"
        assert bounds == (t["dc_v"] if dc else next(
            r["gain_db"] for r in t["ac"] if r["hz"] == metric["hz"]
        ))
        if "corner" not in reply:
            value = tx._solve(
                nodes, fixed if dc else dict.fromkeys(fixed, 0.0), parts, amps,
                t, 0 if dc else metric["hz"]
            )
            assert isclose(value.real if dc else 20 * log10(abs(value)), y, abs_tol=1e-8)
            return
    if "corner" in reply:
        hit = reply["corner"]
        axes, rows = tx.endpoints(
            parts,
            tol,
            lambda ps, f: tx._solve(
                nodes, dict.fromkeys(fixed, 0.0) if f else fixed, ps, amps, t, f
            ),
            [] if dc else [metric["hz"]],
        )
        low, high = (
            [a["id"] for i, a in enumerate(axes) if bool(hit["mask"] & (1 << i)) == bit]
            for bit in [False, True]
        )
        assert (low, high) == (hit["low"], hit["high"])
        col = 0 if dc else 1
        assert isclose(rows[hit["mask"]][col], y, abs_tol=1e-8)
        possible = {
            a["id"]: rows[hit["mask"] ^ (1 << i)][col] for i, a in enumerate(axes)
        }
        alt = hit["largest_step"]
        delta = max(abs(v - y) for v in possible.values())
        assert isclose(alt["alternate"], possible[alt["id"]], abs_tol=1e-8)
        assert isclose(abs(y - alt["alternate"]), delta, abs_tol=1e-8)
    else:
        witness = reply["interior"]
        values = witness["values_si"]
        assert set(values) <= tol.keys() and witness["unspecified"] == "nominal"
        used = []
        for ref, p, n, kind, v, rating in parts:
            x = values.get(ref, v)
            assert abs(x / v - 1.0) <= tol[ref] + 1e-12
            used.append((ref, p, n, kind, x, {}))
        assert any(
            0 < abs(values[k] / v - 1.0) < tol[k]
            for k, _, _, _, v, _ in parts
            if k in values
        )
        assert metric["metric"] == "gain_v_per_v"
        assert 0 < witness["evaluations"] <= 256
        actual = abs(
            tx._solve(nodes, dict.fromkeys(fixed, 0.0), used, amps, t, metric["hz"])
        )
        expected = next(b["gain_db"] for b in t["ac"] if b["hz"] == metric["hz"])
        assert all(
            isclose(20 * log10(x), db)
            for x, db in zip(bounds, expected, strict=True)
        )
        assert isclose(y, actual, abs_tol=1e-12, rel_tol=1e-7)


def fault_checks(folder, cases):
    import module_readback as rb

    rejected = 0
    for k, q in cases.items():
        if q["brief"]["electrical"].get("tolerance") != "interval":
            continue
        pkg = folder / k / "package"
        d = read(pkg / "design.json")
        rec = read(pkg / "receipt.json")
        rated = next(iter(d["source"]["transfer"]["corners"]["interval"]["power"]))
        for path, bad in (
            (["axes", 0, "tolerance"], 0.5),
            (["dc_solves"], 0),
            (["vertices"], 1),
            (["masks", "dc_v", 0], -1),
            (["gain_db", 0, 1], 100.0),
            (["interval", "dc_fixed_sign"], False),
            (["interval", "power", rated, "peak_w"], 0.3),
            (["interval", "ac", 0, "numerator_axis"], [0.0, 0.0]),
            (["interval", "ac", 0, "denominator_axis"], [0.0, 0.0]),
            (["interval", "ac", 0, "gain_db", 0], -70.0),
        ):
            changed = deepcopy(d)
            target = changed["source"]["transfer"]["corners"]
            for part in path[:-1]:
                target = target[part]
            target[path[-1]] = bad
            try:
                rb.inspect(q["brief"], changed, rec)
            except AssertionError:
                rejected += 1
            else:
                raise AssertionError((k, path))
    return rejected


def verify(folder, api, cases, edits, misses):
    import json

    assert __debug__
    plan = read(folder / "freeze.json")
    summary = read(folder / "summary.json")
    frozen = plan["frozen"]
    assert summary["frozen"] == frozen
    assert summary["cases"].keys() == cases.keys() == plan["inputs"].keys()
    assert set(edits) == set(summary["edits"]) == set(plan["catalog_edits"])
    assert json.loads(enc(misses)) == plan["misses"]
    checks = trials._audit_projects(
        folder, api, [(k, q, summary["cases"][k], frozen) for k, q in cases.items()]
    )
    catalog.check_edits(
        folder, api, summary, plan, edits, checks, allow_constraints=True
    )
    measured = {k: q for k, q in cases.items() if "electrical" in q["brief"]}
    catalog.verify_measurements(
        folder, measured, {k: v for k, v in edits.items() if k in measured}
    )
    assert controls(folder, api, frozen, cases, misses) == summary["denied"]
    return dict(checks=checks, cold_files=repeat(folder, api, cases, summary["cases"]))


def audit(folder, api):
    cases, edits, misses = inputs(standard=read(folder/"freeze.json").get("standard_p70", False))
    if (folder / "cost.json").exists():
        price(folder, api)
    return dict(
        verify(folder, api, cases, edits, misses),
        tampered=fault_checks(folder, cases),
        contrast=substitution(folder, api, cases),
    )


def repeat(folder, api, cases, expected, exe=None):
    rows = {}
    if exe:
        bpe = hardware_037.tokenizer()
        for k, q in cases.items():
            base = folder / k
            rev = expected[k]["revision"]
            rows[k] = api.cold_run(exe, q, base, bpe, rev)
        save(folder / "cold.json", rows)
    log = read(folder / "cold.json")
    assert set(log) == set(cases)
    for k, q in cases.items():
        index, report = api.compare_cold(folder / k)
        assert index["revision"] == expected[k]["revision"] and report == log[k]["cold"]
        assert log[k]["detail"]["seconds"] < q["common"]["budget"]["time_s"]
        assert sha(folder / k / "package" / "receipt.json") == sha(
            folder / k / "cold" / "receipt.json"
        )
    return sum(1 + v["cold"]["entries"] for v in log.values())


def substitution(folder, api, cases, exe=None):
    """Separate the declaration expansion from the geometry change and the tighter check."""
    source = cases["three"]
    changes = unfold(source, "slow")
    rewritten = trials.patched(source, changes)
    control = deepcopy(rewritten)
    physical = {r["id"]: r for r in control["brief"]["instances"]}
    physical["slow_R1"]["mpn"] = "CRCW080510K0FKEA"
    checks = {}
    parent = read(folder / "three/package/design.json")
    child = read(folder / "three_range/package/design.json")
    for k, q, reference in [
        ("expanded", control, parent),
        ("precision", rewritten, child),
    ]:
        base = folder / "contrast" / k
        if exe:
            answer = trials._two_face_project(
                exe, base, q, api, hardware_037.tokenizer(), api.fingerprint(exe)
            )
            save(base / "result.json", answer)
        live = read(base / "package/design.json")
        assert all(live[f] == reference[f] for f in ("board", "schematic", "routes"))
        report = api.audit(base / "package")
        assert read(base / "input.json") == q
        assert (
            read(base / "build.json")["frozen"]
            == read(folder / "freeze.json")["frozen"]
        )
        checks[k] = report["revision"]
    assert parent["routes"] != child["routes"]
    return checks


def price(folder, api, exe=None, before=None):
    """Time identical, complete CLI requests before/after. Also price the new condition separately."""
    cases, edits, _ = inputs()
    targets = {k: k + "_range" for k in cases if k + "_range" in edits}
    return compare_cost(folder, api, cases, targets, "interval", exe, before)


def compare_cost(folder, api, cases, targets, flag, exe=None, before=None):
    """Compare original calls twice per binary and opt-in calls twice on the new one."""
    from tempfile import TemporaryDirectory

    root = folder / "cost.json"
    frozen = read(folder / "freeze.json")["frozen"]
    deck = {k: cases[k] for k in targets}
    if exe:
        assert before and api.fingerprint(exe) == frozen
        other = api.fingerprint(before)
        assert other["library_json"] == frozen["library_json"]
        bpe = hardware_037.tokenizer()
        blocks = []
        for binary, stricter in [
            (before, False),
            (exe, False),
            (exe, True),
            (exe, True),
            (exe, False),
            (before, False),
        ]:
            group = {}
            with TemporaryDirectory(dir="build") as tmp:
                for k in deck:
                    name = targets[k] if stricter else k
                    job = cases[name]
                    dest = Path(tmp).resolve().relative_to(Path.cwd()) / k
                    answer, cost = api.measure(binary, job, dest, bpe)
                    package = folder / name / "package"
                    assert (
                        answer["revision"] == read(package / "receipt.json")["revision"]
                    )
                    assert sha(dest / "receipt.json") == sha(package / "receipt.json")
                    for key, digest in read(package / "receipt.json")[
                        "entries"
                    ].items():
                        assert sha(dest / key) == digest
                    group[k] = dict(
                        cost=cost,
                        input_sha256=sha256(enc(job)).hexdigest(),
                        revision=answer["revision"],
                        receipt=sha(dest / "receipt.json"),
                    )
            blocks.append({"engine": sha(binary), flag: stricter, "cases": group})
        assert other == api.fingerprint(before) and frozen == api.fingerprint(exe)
        save(root, dict(before=other, after=frozen, blocks=blocks))
    study = read(root)
    assert (
        study["after"] == frozen
        and study["before"]["library_json"] == frozen["library_json"]
    )
    for record, program, strict in zip(
        study["blocks"],
        ["before", "after", "after", "after", "after", "before"],
        [False, False, True, True, False, False],
        strict=True,
    ):
        assert (
            record["engine"] == study[program]["executable"]
            and record[flag] is strict
        )
        assert record["cases"].keys() == deck.keys()
        for k, r in record["cases"].items():
            name = targets[k] if strict else k
            path = folder / name / "package/receipt.json"
            assert r["input_sha256"] == sha256(enc(cases[name])).hexdigest()
            assert r["revision"] == read(path)["revision"] and r["receipt"] == sha(path)
            assert r["cost"]["input_bytes"] == len(enc(cases[name]))
    return study
