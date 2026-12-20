"""Recompile layer and outline edits under one program and one project budget."""

from copy import deepcopy
from pathlib import Path
import hardware_037
import module_catalog as catalog
import module_patterns as patterns
import module_ranges as ranges
import module_readback as readback
import module_supply as supply
import module_trials as trials
from common_024 import read, save, sha

# Three original placement refusals, nine original manufacturing failures.
FIRST = (
    "sources",
    "single",
    "precision",
    "filtered",
    "micro",
    "direct",
    "shunt",
    "literal",
    "gain",
    "cascade",
    "ladder",
    "gain_range",
)
BLOCKED = {"sources", "shunt", "literal"}
PORTRAIT = ("micro", "sources", "filtered", "ladder")
TIGHT = {
    "sources": [[20, 18], [20, 24], [26, 21], [25, 25], [25, 30], [32, 24], [36, 28]],
    "micro": [[25, 25]],
    "direct": [[25, 25]],
}
SMALL = [
    [12, 12],
    [20, 18],
    [20, 24],
    [26, 21],
    [25, 25],
    [25, 30],
    [32, 24],
    [36, 28],
    [28, 38],
    [35, 45],
]
SIZES = ("sources", "micro", "filtered", "direct", "ladder", "gain")


def constraints(**kw):
    return [dict(op="constrain", **kw)]


def change(q, **kw):
    return trials.patched(q, constraints(**kw))


def inputs():
    base, power, _ = supply.inputs()
    analog, adjust, _ = ranges.inputs()
    old = {k: base[k] if k in base else analog[k] for k in FIRST}
    cases = {k: change(v, layers=4) for k, v in old.items()}
    aliases = trials.two_face_inputs()
    for key in (
        "passive",
        "divider",
        "buffer",
        "bus",
        "inverting",
        "noninverting",
        "lowpass",
        "bus_filter",
        "bus_port",
        "bus_filter_port",
    ):
        cases["x_" + key] = change(aliases[key], layers=4)
    cards = catalog.declarations()[0]
    for key in ("link", "terminated", "direct_cpu", "direct_io", "mixed"):
        cases["y_" + key] = change(cards[key], layers=4)
    edits = {k: power[k] for k in ("micro", "shunt", "single", "precision")}
    edits["gain_range"] = adjust["gain_range"]
    for k in PORTRAIT:
        name = "portrait_" + k
        q = cases[k]
        patch = constraints(size_mm=q["brief"]["size_mm"][::-1])
        cases[name] = trials.patched(q, patch)
        edits[name] = (k, patch)
    for k in ("sources", "direct", "filtered", "ladder"):
        name = k + "_two"
        cases[name] = old[k]
        if k == "ladder":
            edits[name] = (k, constraints(layers=2))
        elif k == "filtered":
            edits["portrait_filtered"] = (
                name,
                constraints(layers=4, size_mm=old[k]["brief"]["size_mm"][::-1]),
            )
        else:
            edits[k] = (name, constraints(layers=4))
    # Keep the simultaneous fixture and mechanical edit as its own revision.
    edits["taller"] = (
        "sources_two",
        constraints(
            size_mm=[38, 52],
            layers=4,
            electrical={"rail_load_ma": {"V33": 80, "REF": 6}},
        ),
    )
    cases["taller"] = trials.patched(cases["sources_two"], edits["taller"][1])
    for k, sizes in TIGHT.items():
        for size in sizes:
            name = tight_name(k, size)
            cases[name] = change(cases[k], size_mm=size)
            if size == sizes[0]:
                edits[name] = (k, constraints(size_mm=size))
    misses = {
        "odd": ("sources_two", constraints(layers=3), "E_MODULE_BOARD"),
        "unsupported": ("filtered", constraints(layers=6), "E_MODULE_BOARD"),
        "small": ("micro", constraints(size_mm=[4, 50]), "E_MODULE_BOARD"),
        "crowded": ("sources", constraints(size_mm=[12, 12]), "E_AUTO"),
        "crowded_cpu": ("direct", constraints(size_mm=[20, 18]), "E_AUTO"),
        "overload": (
            "sources_two",
            constraints(layers=4, electrical={"rail_load_ma": {"REF": 12, "V33": 5}}),
            "E_MODULE_LIMIT",
        ),
    }
    for k, (ref, ops) in edits.items():
        assert trials.patched(cases[ref], ops) == cases[k], k
    return cases, edits, misses


def tight_name(k, size):
    return f"tight_{k}_{size[0]}x{size[1]}"


def sizes(cases):
    return {
        tight_name(k, size): change(cases[k], size_mm=size)
        for k in SIZES
        for size in SMALL
    }


def study(root, api, exe, before):
    cases, edits, misses = inputs()
    prior = api.fingerprint(before)
    assert prior["library_json"] == api.fingerprint(exe)["library_json"]
    ranges.execute(
        root,
        api,
        exe,
        cases,
        edits,
        misses,
        layer_edits=True,
        before=prior,
        layer_sizes={k: patterns.digest(q) for k, q in sizes(cases).items()},
    )
    contrast(root, api, cases, exe, before)
    sweep(root, api, cases, exe)
    placements(root, api, cases, exe)
    return audit(root, api)


def contrast(root, api, cases, exe=None, before=None):
    """Frozen 12-request cohort. Keep old rejections and all prior copper."""
    plan = read(root / "freeze.json")
    baseline = root / "prior"
    summary = read(root / "summary.json")["cases"]
    if exe:
        assert (
            api.fingerprint(before) == plan["before"]
            and api.fingerprint(exe) == plan["frozen"]
        )
        bpe = hardware_037.tokenizer()
        old = {}
        for k in FIRST:
            q = cases[k]
            path = baseline / k
            if k in BLOCKED:
                old[k] = catalog.blocked(before, q, path, api, bpe)
            else:
                old[k] = trials._two_face_project(
                    before, path, q, api, bpe, plan["before"]
                )
        save(root / "prior.json", old)
        assert api.fingerprint(before) == plan["before"]
    rows = read(root / "prior.json")
    assert set(rows) == set(FIRST)
    assert plan["frozen"]["library_json"] == plan["before"]["library_json"]
    assert plan["frozen"]["executable"] != plan["before"]["executable"]
    groups = []
    for k in FIRST:
        current = summary[k]
        assert set(current["checks"].values()) == {"PASS"}
        prev = rows[k]
        assert prev["cost"]["input_bytes"] == current["cost"]["input_bytes"]
        assert prev["cost"]["seconds"] < cases[k]["common"]["budget"]["time_s"]
        if k in BLOCKED:
            assert not (baseline / k).exists() and prev[
                "input_sha256"
            ] == patterns.digest(cases[k])
            assert prev["reply"]["code"] == "E_AUTO" and not prev["reply"].get(
                "artifacts"
            )
        else:
            groups.append(("prior/" + k, cases[k], prev, plan["before"]))
            assert prev["checks"]["M09"] == "FAIL"
            assert (
                "INNER_COPPER"
                in read(baseline / k / "audit.json")["checks"]["M09"]["failures"]
            )
            assert all(v == "PASS" for m, v in prev["checks"].items() if m != "M09")
            a, b = [read(p / k / "package/design.json") for p in (baseline, root)]
            assert (
                a["schematic"] == b["schematic"]
                and a["board"]["planes"] != b["board"]["planes"]
            )
    return trials._audit_projects(root, api, groups)


def sweep(root, api, cases, exe=None, *, jobs=None, prior=False):
    """The larger size grid is a separate, single-start manufacturing survey."""
    from tempfile import TemporaryDirectory
    from time import perf_counter
    from common_024 import run

    if jobs is None:
        jobs = sizes(cases)
    path = root / ("sizes-before.json" if prior else "sizes.json")
    base = root / "prior" if prior else root
    target = "before" if prior else "frozen"
    plan = read(root / "freeze.json")
    assert plan["layer_sizes"] == {k: patterns.digest(q) for k, q in jobs.items()}
    if exe:
        assert plan[target] == api.fingerprint(exe)
        bpe = hardware_037.tokenizer()
        rows = {}
        with TemporaryDirectory(dir="build") as scratch:
            for k, q in jobs.items():
                dest = Path(scratch).resolve().relative_to(Path.cwd()) / k
                wire = []
                started = perf_counter()
                result = run(q, dest, False, exe, wire=wire)
                cost = dict(seconds=perf_counter() - started, **api.cost(wire, bpe))
                row = dict(input_sha256=patterns.digest(q), cost=cost, reply=result)
                if result.get("written"):
                    report = api.audit(dest)
                    assert result["revision"] == report["revision"]
                    row["independent"] = report
                    row["receipt_sha256"] = sha(dest / "receipt.json")
                else:
                    assert not dest.exists() and not result.get("artifacts")
                rows[k] = row
        assert plan[target] == api.fingerprint(exe)
        save(path, rows)
    rows = read(path)
    assert rows.keys() == jobs.keys()
    results = {}
    for k, q in jobs.items():
        budget = q["common"]["budget"]
        row = rows[k]
        assert row["input_sha256"] == patterns.digest(q)
        assert row["cost"]["seconds"] < budget["time_s"]
        r = row["reply"]
        if r.get("written"):
            independent = row["independent"]
            assert (
                independent["revision"] == r["revision"]
                and r["independent_review"] == "UNKNOWN"
            )
            assert r["receipt_sha256"] == row["receipt_sha256"]
            assert set(independent["checks"]) == {
                "l2",
                "geometry",
                "cam",
                "M09",
                "M10",
                "M11",
            }
            bad = {
                m: v for m, v in independent["checks"].items() if v["status"] != "PASS"
            }
            results[k] = bad or "PASS"
            if k in cases:
                assert (
                    q == cases[k]
                    and sha(base / k / "package/receipt.json") == row["receipt_sha256"]
                )
                assert read(base / k / "audit.json")["checks"] == independent["checks"]
        else:
            results[k] = r.get("code", r.get("failure"))
            assert results[k] and not r.get("artifacts")
            if results[k] == "E_AUTO" and r.get("error", "").startswith("E_AUTO board check E_HDI pad/bridge "):
                assert r["location"] and r["location"] in r["error"] and not r.get("placement")
            elif results[k] == "E_AUTO" and {"capacity", "pair"} & r.get("placement", {}).keys():
                # An analytical area conflict is checked separately from an
                # exhausted placement search, and only in a declared study.
                assert plan.get("courtyard_limits")
                from module_edge import conflict
                conflict(q, r)
            elif results[k] == "E_AUTO":
                assert (
                    0 < r["placement"]["tried"] <= 1200000
                    and r["placement"]["attempts"] == 3
                )
                assert r["location"] and "size_mm" in r["hint"]
    if not prior:
        for k in jobs.keys() & cases.keys():
            assert results[k] == "PASS"
    return results


def placements(root, api, cases, exe=None):
    """Bind pre-probe search history to the final routed and probed projects."""
    names = (
        "sources",
        "tight_sources_20x18",
        "tight_micro_25x25",
        "x_divider",
        "x_buffer",
        "x_bus_filter",
    )
    plan = read(root / "freeze.json")
    path = root / "placement.json"
    rows = {}
    if exe:
        assert api.fingerprint(exe) == plan["frozen"]
        bpe = hardware_037.tokenizer()
        for k in names:
            q = dict(cases[k]["brief"], detail=True)
            v, cost = api.measure(exe, q, None, bpe)
            pkg = root / k / "package"
            assert v["review"] == read(pkg / "review.json")
            d = v["design"]
            final = read(pkg / "design.json")
            assert d["schematic"] == final["schematic"]
            assert all(
                final[f] == v["review"]["candidate"][f] for f in ("board", "routes")
            )
            bridge = d["cleanup"]["surface"]["bridge"]
            rows[k] = dict(
                input_sha256=patterns.digest(q),
                cost=cost,
                key=d["key"],
                candidates=d.get("candidates"),
                bridge={f: bridge[f] for f in ("width_um", "before", "after")},
            )
        save(path, rows)
        assert api.fingerprint(exe) == plan["frozen"]
    rows = read(path)
    assert set(rows) == set(names)
    for k, row in rows.items():
        q = dict(cases[k]["brief"], detail=True)
        assert row["input_sha256"] == patterns.digest(q)
        assert row["cost"]["seconds"] < cases[k]["common"]["budget"]["time_s"]
        pkg = root / k / "package"
        assert row["key"] == read(pkg / "design.json")["base_key"]
        candidate = read(pkg / "review.json")["candidate"]
        assert candidate["base_key"] == row["key"]
        assert candidate["checks"] <= candidate["budget"]
        remaining = 1200000
        history = row["candidates"]
        if history is None:
            assert not read(pkg / "design.json").get("bypass")
            history = []
        else:
            assert 1 <= len(history) <= 3
            assert history[-1]["open"] == []
        for entry in history:
            if entry.get("solver") == "quality":
                assert entry["bypass"] is False
                continue
            trials_used = remaining - entry["positions_remaining"]
            assert 0 < trials_used <= remaining
            if "blocked" in entry:
                assert (
                    entry["error"].startswith("E_AUTO")
                    and trials_used == entry["tried"]
                )
            elif "placement_tried" in entry:
                assert trials_used == entry["placement_tried"]
            remaining = entry["positions_remaining"]
        assert sum(e.get("expanded", 0) for e in history) <= 350000
        if k.startswith("tight_"):
            assert "blocked" in history[0] and history[-1]["spread"]
        if k.startswith("x_"):
            assert 0 < row["bridge"]["width_um"] < 1600
    return rows


def faults(root):
    failed = 0
    for k in (
        "sources",
        "x_divider",
        "micro",
        "x_buffer",
        "x_bus_filter",
        "portrait_micro",
        "filtered",
    ):
        pkg = root / k / "package"
        d = read(pkg / "design.json")
        index = read(pkg / "receipt.json")
        request = read(pkg / "request.json")
        checked = readback.inspect(request, d, index)
        assert checked["planes"] == read(root / k / "audit.json")["modules"]["planes"]
        mutations = [
            (["board", "planes", "3"], "INVENTED"),
            (["board", "planes", "2"], "INVENTED"),
            (["board", "rules", "mask_dam_um"], 95),
            (["source", "plane_policy"], "unrecognized"),
        ]
        if "power" in d["board"]["rules"]:
            mutations.extend(
                [
                    (
                        ["board", "rules", "power", "paths", 0, "terminals", 0],
                        "unknown.1",
                    ),
                    (["board", "rules", "power", "spread_max_um"], 2100),
                ]
            )
            i = next(i for i, r in enumerate(d["routes"]) if r.get("width_um"))
            key = next(iter(d["routes"][i]["width_um"]))
            mutations.append((["routes", i, "width_um", key], 1610))
        for path, bad in mutations:
            copy = deepcopy(d)
            obj = copy
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = bad
            try:
                readback.inspect(request, copy, index)
            except AssertionError:
                failed += 1
            else:
                raise AssertionError((k, path))
    return failed


def outlines():
    cases = inputs()[0]
    jobs = sizes(cases)
    for k in ("micro", "direct", "filtered", "y_direct_io"):
        for w in (28, 32, 36, 40, 44):
            for h in (24, 28, 32, 36):
                size = [w, h]
                jobs[tight_name(k, size)] = change(cases[k], size_mm=size)
    selected, edits = {}, {}
    for k in ("micro", "direct"):
        size = [36, 28]
        name = tight_name(k, size)
        selected[k] = cases[k]
        selected[name] = jobs[name]
        edits[name] = (k, constraints(size_mm=size))
    return jobs, selected, edits


def compare_outlines(root, api, exe, before):
    jobs, cases, edits = outlines()
    prior = api.fingerprint(before)
    assert prior["library_json"] == api.fingerprint(exe)["library_json"]
    ranges.execute(
        root,
        api,
        exe,
        cases,
        edits,
        {},
        layer_edits=True,
        before=prior,
        layer_sizes={k: patterns.digest(q) for k, q in jobs.items()},
        outline_comparison=True,
    )
    bpe = hardware_037.tokenizer()
    old = {
        k: trials._two_face_project(
            before, root / "prior" / k, cases[k], api, bpe, prior
        )
        for k in edits
    }
    save(root / "prior.json", old)
    sweep(root, api, {k: cases[k] for k in edits}, before, jobs=jobs, prior=True)
    sweep(root, api, cases, exe, jobs=jobs)
    return audit_outlines(root, api)


def audit_outlines(root, api):
    jobs, cases, edits = outlines()
    plan = read(root / "freeze.json")
    assert plan["frozen"]["library_json"] == plan["before"]["library_json"]
    assert plan["frozen"]["executable"] != plan["before"]["executable"]
    results = ranges.verify(root, api, cases, edits, {})
    assert all(set(c.values()) == {"PASS"} for c in results["checks"].values())
    old = read(root / "prior.json")
    assert old.keys() == edits.keys()
    results["before"] = trials._audit_projects(
        root, api, [("prior/" + k, cases[k], old[k], plan["before"]) for k in edits]
    )
    first = sweep(root, api, {k: cases[k] for k in edits}, jobs=jobs, prior=True)
    final = sweep(root, api, cases, jobs=jobs)
    changed = {k: [first[k], final[k]] for k in jobs if first[k] != final[k]}
    for k in edits:
        assert (
            changed[k][0]["M09"]["gaps"] == ["SAME_NET_VOID_REVIEW"]
            and changed[k][1] == "PASS"
        )
        prev = root / "prior" / k
        now = root / k
        earlier, later = (read(f / "package/design.json") for f in (prev, now))
        for key in ("board", "schematic", "bypass", "fixture"):
            assert earlier[key] == later[key]
        before, after = ({r["net"]: r for r in x["routes"]} for x in (earlier, later))
        assert before.keys() == after.keys()
        (net,) = [n for n in before if before[n] != after[n]]
        assert net in earlier["board"]["planes"].values()
        for folder, pending in ((prev, [net]), (now, [])):
            assert (
                read(folder / "build.json")["reply"]["surface_estimate"]["pending_nets"]
                == pending
            )
        first_vias, last_vias = (r[net]["vias"] for r in (before, after))
        a, b = next(
            (a, b) for a, b in zip(first_vias, last_vias, strict=True) if a != b
        )
        assert sum(x != y for x, y in zip(first_vias, last_vias, strict=True)) == 1
        assert dict(a, at=b["at"]) == b
        x, y = [p - q for p, q in zip(a["at"], b["at"])]
        assert 0 < max(abs(x), abs(y)) <= earlier["board"]["gap"]
        assert x == 0 or y == 0 or abs(x) == abs(y)
    return dict(
        results,
        changed=changed,
        original=sum(v == "PASS" for v in first.values()),
        current=sum(v == "PASS" for v in final.values()),
        total=len(jobs),
    )


def audit(root, api):
    assert __debug__
    plan = read(root / "freeze.json")
    if plan.get("outline_comparison"):
        return audit_outlines(root, api)
    cases, edits, misses = inputs()
    assert plan["layer_sizes"] == {
        k: patterns.digest(q) for k, q in sizes(cases).items()
    }
    assert plan["layer_edits"] and plan["inputs"] == {
        k: patterns.digest(q) for k, q in cases.items()
    }
    check = ranges.verify(root, api, cases, edits, misses)
    assert all(set(c.values()) == {"PASS"} for c in check["checks"].values())
    for k, q in cases.items():
        if q["brief"]["layers"] == 2:
            continue
        pkg = root / k / "package"
        d = read(pkg / "design.json")
        if d["source"]["op"] == "module_assembly":
            assert d["source"]["plane_policy"] == "bypass"
            assert set(d["board"]["planes"]) == {"2", "3"}
            assert d["board"]["rules"]["mask_dam_um"] == 100
            screen = read(pkg / "review.json")["surface_screen"]
            brief = read(root / k / "build.json")["reply"]["surface_estimate"]
            assert brief["planes"] == d["board"]["planes"]
            assert brief["pending_nets"] == sorted(screen["openings"])
            assert brief["outer_balance"] == screen["balance"]["all_within_15"]
            assert all(
                type(brief[f]) is int and brief[f] >= 0 for f in ("repairs", "bridges")
            )
        else:
            assert k == "y_mixed" and d["source"]["op"] == "mixed_capture"
        for file in (
            "cam/L1.gbr",
            "cam/L2.gbr",
            "cam/L3.gbr",
            "cam/L4.gbr",
            "cam/PTH_L1-L4.drl",
        ):
            assert (pkg / file).is_file()
    for k, (parent, ops) in edits.items():
        impact = read(root / k / "edit/session.json")["preview"]["impact"]
        if "board" in impact:
            assert (
                not impact["bom"]
                and not impact["nets"]
                and not impact["routes_unchanged"]
            )
            a, b = (read(root / n / "package/design.json") for n in (parent, k))
            assert a["schematic"] == b["schematic"]
            assert (
                a["board"]["size"] != b["board"]["size"]
                or a["board"]["copper"] != b["board"]["copper"]
            )
            if "layers" in impact["board"]:
                assert "cam/L4.gbr" in impact["artifacts"]["changed"]
                assert "cam/L3.gbr" in impact["artifacts"]["changed"]
    placements(root, api, cases)
    return dict(
        check,
        before=contrast(root, api, cases),
        grid=sweep(root, api, cases),
        tampered=faults(root),
    )
