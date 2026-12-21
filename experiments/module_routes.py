"""Route budgets and independent readback for declarative module assemblies.

Reuse both existing size surveys. A small witness set retains full packages,
ordinary constraint transactions, cold replays and rollback evidence.
"""

from collections import Counter
from copy import deepcopy

from common_024 import read, save, sha
import module_clearance as clearance
import module_layers as layers
import module_probe as probe
import module_ranges as ranges


def inputs():
    two = clearance.sweep_inputs()
    four = layers.outlines()[0]
    assert two.keys().isdisjoint(four)
    return two | four


def witnesses(jobs):
    # Only the outline and stack change within each family.
    families = {
        "direct_40_32": (
            "direct_36_30",
            "direct_32_40",
            "direct_44_34",
            "tight_direct_28x28",
            "tight_direct_28x24",
        ),
        "micro_38_34": (
            "micro_32_30",
            "micro_44_34",
            "micro_52_36",
            "micro_42_34",
            "micro_42_30",
            "micro_54_40",
            "tight_micro_28x28",
        ),
        "tight_y_direct_io_36x28": (
            "tight_y_direct_io_32x24",
            "tight_y_direct_io_32x28",
            "tight_y_direct_io_32x32",
        ),
    }
    cases = {}
    edits = {}
    for parent, children in families.items():
        cases[parent] = jobs[parent]
        for name in children:
            q = jobs[name]
            delta = {
                k: q["brief"][k]
                for k in ("size_mm", "layers")
                if q["brief"][k] != cases[parent]["brief"][k]
            }
            assert q == layers.change(cases[parent], **delta)
            cases[name] = q
            edits[name] = (parent, layers.constraints(**delta))
    misses = {
        "small": ("micro_38_34", layers.constraints(size_mm=[12, 12]), "E_AUTO"),
        "crowd": ("direct_40_32", layers.constraints(size_mm=[12, 12]), "E_AUTO"),
    }
    return cases, edits, misses


def prepare(root, api, before):
    assert __debug__ and not root.exists()
    jobs = inputs()
    save(
        root / "freeze.json",
        dict(
            route_review=True,
            before=api.fingerprint(before),
            layer_sizes={k: layers.patterns.digest(q) for k, q in jobs.items()},
        ),
    )
    return layers.sweep(root, api, {}, before, jobs=jobs, prior=True)


def negotiate(row, board, nets):
    trials = row.get("negotiated", [])
    if not trials:
        assert "initial_expanded" not in row
        return 0, 0
    assert row["bypass"]
    assert row["expanded"] == row["initial_expanded"] + sum(
        t["expanded"] for t in trials
    )
    accepted = False
    failed = 0
    for i, trial in enumerate(trials):
        if trial.get("retry_after_displacement"):
            assert i > 0 and i == len(trials) - 1
            prior = trials[i - 1]
            assert not prior.get("retry_after_displacement")
            assert len(prior["open"]) == 1 and prior["open"][0] not in trial["start"]
            assert set(trial["protected"]) - set(prior["protected"]) == set(prior["open"])
            assert set(prior["protected"]) <= set(trial["protected"])
            assert trial["mutable_rails"] and prior["mutable_rails"]
            assert trial["limit"] <= board["budget"]
            for key in ("conflict_price", "step_um"):
                assert trial[key] == prior[key]
        assert not accepted
        assert trial["start"] == trials[0]["start"]
        assert 1 <= len(trial["start"]) <= 6
        assert set(trial["start"]) <= nets
        frozen = set(board["planes"].values()) | set(trial["protected"])
        assert frozen.isdisjoint(trial["start"])
        assert 0 <= trial["expanded"] <= trial["limit"] <= 60000
        assert 0 < len(trial["steps"]) <= 32
        counts = Counter()
        settled = set()
        for event in trial["steps"]:
            net = event["net"]
            assert net in nets and net not in frozen
            assert 0 <= event["used"] <= board["budget"]
            counts[net] += event["used"]
            if "displaced" in event:
                assert 0 < event["after"] < event["start"]
                changed = set(event["displaced"])
                assert changed <= nets and not changed & (frozen | settled | {net})
                settled.add(net)
            else:
                assert event["after"] == event["start"] and "failed" in event
        assert counts == trial["counts"]
        assert sum(counts.values()) == trial["expanded"]
        assert max(counts.values()) <= board["budget"] == 30000
        accepted = trial["accepted"]
        assert accepted == (trial.get("open") == [])
        if not accepted:
            failed += trial["expanded"]
    if accepted:
        assert row["open"] == []
    return row["expanded"] - row["initial_expanded"], failed


def ledger(src):
    """Independently sum all attempts, including discarded placement and copper."""
    board = src["board"]
    nets = set(src["schematic"]["nets"])
    assert src["ok"] and not src["open"] and src["nets"] == len(nets)
    assert {r["net"] for r in src["routes"]} == nets
    attempts = src["candidates"]
    positions, charged = 1200000, 0
    keys = {}
    stats = Counter()
    for row in attempts:
        left = row["positions_remaining"]
        assert 0 <= left <= positions
        if "blocked" in row:
            assert row["tried"] == positions - left > 0
            positions = left
            stats["blocked"] += 1
            continue
        key = row["key"]
        if key not in keys:
            assert left < positions
            assert row.get("placement_tried", positions - left) == positions - left
            keys[key] = row
            assert not row.get("reused_expanded", 0)
        else:
            assert left == positions
            count = row["reused_expanded"]
            assert (
                0 <= count <= keys[key].get("initial_expanded", keys[key]["expanded"])
            )
            stats["reused"] += count
        positions = left
        if "blocked_bypass" in row:
            link = row["blocked_bypass"]
            assert not link["ok"] and not row["bypass"]
            assert link["trace_um"] is None or link["trace_um"] > link["trace_limit_um"]
            stats["bypass"] += 1
        if "guide" in row:
            assert any(
                a.get("blocked_bypass")
                and [a["blocked_bypass"][p] for p in ("from", "to")] == row["guide"]
                for a in keys.values()
                if a["key"] != key
            )
            stats["guided"] += 1
        spent, wasted = negotiate(row, board, nets)
        stats["negotiated"] += spent
        stats["discarded"] += wasted
        stats["repairs"] += sum(r["accepted"] for r in row.get("negotiated", []))
        assert spent <= row["expanded"]
        charged += row["expanded"]
    assert charged == src["expanded"] <= 350000
    assert attempts[-1]["bypass"] and not attempts[-1]["open"]
    assert 1 <= stats["blocked"] + len(keys) <= 3
    assert stats["repairs"] <= 1
    return dict(stats, positions=1200000 - positions, expanded=charged)


def controls(src):
    """Tampered logs must fail even if final artwork still passes."""
    ledger(src)
    checks = []
    for field in ("expanded", "ok", "open"):
        copy = deepcopy(src)
        copy[field] = {"expanded": src["expanded"] + 1, "ok": False, "open": ["?"]}[
            field
        ]
        checks.append(copy)
    rows = src["candidates"]
    for i, row in enumerate(rows):
        copy = deepcopy(src)
        copy["candidates"][i]["positions_remaining"] = 1200001
        checks.append(copy)
        if "reused_expanded" in row:
            copy = deepcopy(src)
            copy["candidates"][i]["reused_expanded"] = 350001
            checks.append(copy)
        for j, trial in enumerate(row.get("negotiated", [])):
            for field in (
                "counts",
                "accepted",
                "expanded",
                "protected",
                "used",
                "displaced",
            ):
                copy = deepcopy(src)
                alt = copy["candidates"][i]["negotiated"][j]
                if field == "used":
                    alt["steps"][0][field] += 1
                elif field == "displaced":
                    alt["steps"][0][field] = ["?"]
                else:
                    alt[field] = {
                        "accepted": not trial["accepted"],
                        "counts": {"?": 1},
                        "expanded": trial["expanded"] + 1,
                        "protected": trial["start"],
                    }[field]
                checks.append(copy)
    for copy in checks:
        try:
            ledger(copy)
        except AssertionError:
            continue
        raise AssertionError("accepted damaged work history")
    return len(checks)


def compare(jobs, a, b, old, new):
    kept, stable = 0, 0
    changed, unresolved = {}, {}
    for name in jobs:
        start, end = old[name], new[name]
        if a[name] != b[name]:
            changed[name] = [a[name], b[name]]
        if b[name] != "PASS":
            r = end["reply"]
            unresolved[name] = dict(
                result=b[name], open=r.get("open"), terminal=r.get("location")
            )
        if start["reply"].get("written"):
            if start["receipt_sha256"] == end.get("receipt_sha256"):
                stable += 1
            if a[name] == b[name] == "PASS":
                kept += 1
    return dict(
        original=clearance.totals({k: a[k] for k in jobs}),
        current=clearance.totals({k: b[k] for k in jobs}),
        kept=kept,
        same_receipts=stable,
        changes=changed,
        unresolved=unresolved,
        before_cost=probe.cli(old[k]["cost"] for k in jobs),
        after_cost=probe.cli(new[k]["cost"] for k in jobs),
        before_review_s=sum(
            old[k].get("independent", {}).get("seconds", 0) for k in jobs
        ),
        after_review_s=sum(
            new[k].get("independent", {}).get("seconds", 0) for k in jobs
        ),
    )


def inventory(root, api, jobs, before, after, programs=None):
    """For changed receipts, re-open both builds and compare the delivered bytes."""
    import gzip
    import json
    from hashlib import sha256
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from time import perf_counter

    import hardware_037
    from common_024 import enc, run

    plan = read(root / "freeze.json")
    changed = [
        k
        for k in jobs
        if before[k]["reply"].get("written")
        and after[k]["reply"].get("written")
        and before[k]["receipt_sha256"] != after[k]["receipt_sha256"]
    ]
    steps, entries = {}, {}
    for key, survey in (("before", before), ("frozen", after)):
        path = root / (key + "-receipts.json.gz")
        if programs:
            exe = programs[key]
            assert api.fingerprint(exe) == plan[key] and not path.exists()
            rows = {}
            bpe = hardware_037.tokenizer()
            with TemporaryDirectory(dir="build") as temp:
                for k in changed:
                    dest = Path(temp) / k
                    wire = []
                    start = perf_counter()
                    reply = run(jobs[k], dest, False, exe, wire=wire)
                    cost = dict(seconds=perf_counter() - start, **api.cost(wire, bpe))
                    receipt = (dest / "receipt.json").read_bytes().decode()
                    assert sha(dest / "receipt.json") == survey[k]["receipt_sha256"]
                    assert reply["revision"] == survey[k]["reply"]["revision"]
                    files = json.loads(receipt)["entries"]
                    assert all(sha(dest / name) == sig for name, sig in files.items())
                    rows[k] = dict(cost=cost, receipt=receipt)
            assert api.fingerprint(exe) == plan[key]
            path.write_bytes(gzip.compress(enc(rows), mtime=0))
        rows = json.loads(gzip.decompress(path.read_bytes()))
        assert set(changed) == rows.keys()
        entries[key] = {}
        for k, row in rows.items():
            assert (
                sha256(row["receipt"].encode()).hexdigest()
                == survey[k]["receipt_sha256"]
            )
            assert row["cost"]["seconds"] < jobs[k]["common"]["budget"]["time_s"]
            book = json.loads(row["receipt"])
            assert book["revision"] == survey[k]["reply"]["revision"]
            entries[key][k] = book["entries"]
        steps[key] = probe.cli(v["cost"] for v in rows.values())
    delta = {}
    for k in changed:
        a, b = entries["before"][k], entries["frozen"][k]
        delta[k] = sorted(
            name for name in a.keys() | b.keys() if a.get(name) != b.get(name)
        )
    return dict(cost=steps, delta=delta)


def pilot(root, api, jobs, a, b):
    """Optional first-build survey and the original single-board regression."""
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from common_024 import enc

    trial = root / "first"
    plan = read(trial / "freeze.json")
    freeze = read(root / "freeze.json")
    assert plan["before"] == freeze["before"]
    assert plan["frozen"]["library_json"] == freeze["before"]["library_json"]
    assert plan["frozen"]["executable"] == freeze["first_executable"]
    c = layers.sweep(trial, api, {}, jobs=jobs)
    regressions = [k for k in jobs if a[k] == "PASS" and c[k] != "PASS"]
    (name,) = regressions
    assert b[name] == "PASS"
    for label, path in (
        ("initial", root / "sizes-before.json"),
        ("trial", trial / "sizes.json"),
    ):
        folder = trial / label
        row = read(path)[name]
        assert sha(folder / "package/receipt.json") == row["receipt_sha256"]
        with TemporaryDirectory(dir="build") as tmp:
            report = Path(tmp) / "report.json"
            result = json.loads(enc(api.audit(folder / "package", report)))
            assert read(report) == read(folder / "report.json")
        for original in (row["independent"], read(folder / "audit.json")):
            assert dict(result, seconds=original["seconds"]) == original
    return dict(
        executable=freeze["first_executable"],
        totals=clearance.totals(c),
        regression=regressions,
        gaps=c[name]["M09"]["gaps"],
        cost=probe.cli(row["cost"] for row in read(trial / "sizes.json").values()),
    )


def recheck(root, api, before, exe):
    return inventory(
        root,
        api,
        inputs(),
        read(root / "sizes-before.json"),
        read(root / "sizes.json"),
        {"before": before, "frozen": exe},
    )


def summary(root, api):
    jobs = inputs()
    plan = read(root / "freeze.json")
    assert __debug__ and plan["route_review"]
    assert plan["frozen"]["executable"] != plan["before"]["executable"]
    assert plan["frozen"]["library_json"] == plan["before"]["library_json"]
    a = layers.sweep(root, api, {}, jobs=jobs, prior=True)
    b = layers.sweep(root, api, {}, jobs=jobs)
    old, new = [read(root / name) for name in ("sizes-before.json", "sizes.json")]
    sizes = {
        str(n): compare(
            [k for k, q in jobs.items() if q["brief"]["layers"] == n],
            a,
            b,
            old,
            new,
        )
        for n in (2, 4)
    }
    cases, edits, misses = witnesses(jobs)
    suite = root / "projects"
    record = read(suite / "summary.json")
    assert record["frozen"] == plan["frozen"]
    replay = ranges.verify(suite, api, cases, edits, misses)
    assert all(set(v.values()) == {"PASS"} for v in replay["checks"].values())
    work = {}
    rejected = 0
    for name in cases:
        package = suite / name / "package"
        assert b[name] == "PASS"
        assert sha(package / "receipt.json") == new[name]["receipt_sha256"]
        src = read(package / "source.json")
        work[name] = ledger(src)
        rejected += controls(src)
        access = read(package / "review.json")["candidate"]
        assert access["checks"] <= access["budget"] == 120000
        work[name]["contacts"] = access["checks"]
    return dict(
        before=plan["before"],
        frozen=plan["frozen"],
        layers=sizes,
        work=work,
        first=pilot(root, api, jobs, a, b) if "first_executable" in plan else None,
        inventory=inventory(root, api, jobs, old, new),
        rejected_log_mutations=rejected,
        cases=len(cases),
        edits=len(edits),
        denied=len(misses),
        checks=sum(len(v) for v in replay["checks"].values()),
        direct_cold_files=replay["cold_files"],
        edit_cold_files=sum(row["files"] + 1 for row in record["edits"].values()),
        mcp=probe.accumulate(v["mcp"] for v in record["edits"].values()),
        cold=probe.cli(v["cold"] for v in record["edits"].values()),
        scope="Development only. The size sweep retains one audit per delivered revision. Cold, restoration and independent replay apply to the named witnesses.",
    )


def freeze(root, api, exe):
    plan = read(root / "freeze.json")
    target = api.fingerprint(exe)
    assert plan.get("frozen", target) == target
    assert target["library_json"] == plan["before"]["library_json"]
    save(root / "freeze.json", dict(plan, frozen=target))


def study(root, api, exe, before):
    prepare(root, api, before)
    freeze(root, api, exe)
    jobs = inputs()
    layers.sweep(root, api, {}, exe, jobs=jobs)
    recheck(root, api, before, exe)
    ranges.execute(root / "projects", api, exe, *witnesses(jobs))
    report = summary(root, api)
    save(root / "summary.json", report)
    return report


def audit(root, api):
    report = summary(root, api)
    assert read(root / "summary.json") == report
    return report
