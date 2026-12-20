"""Audit standard resistor ratings in real hardware projects and edit branches."""

from copy import deepcopy
from math import sqrt, isclose
from pathlib import Path

from common_024 import read, save, sha
import module_access as access
import module_layers as layers
import module_patterns as patterns
import module_probe as probe
import module_ranges as ranges
import module_trials as trials
import readback_034 as rb


BOOK = Path("library/system/passive_ratings.json")
FEED = "CRCW080533R0FKEA"


def circuit(number=FEED, bias=3.0, mode="nominal"):
    q = deepcopy(ranges.inputs()[0]["ladder"])
    b = q["brief"]
    b["instances"] = [
        b["instances"][0],
        dict(id="feed", mpn=number, bind={"1": "IN", "2": "OUT"}),
        dict(id="shunt", mpn="CRCW08051K00FKEA", bind={"1": "OUT", "2": "GND"}),
    ]
    b["electrical"] = dict(
        input="IN",
        output="OUT",
        bias_v=bias,
        source_ohm=2,
        load_ohm=5,
        dc_v=[0.0, 1.0],
        tolerance=mode,
    )
    return q


def original():
    return {k: circuit(mode=k) for k in ("nominal", "corners", "interval")}


def vary(**delta):
    return [dict(op="constrain", electrical=delta)]


def series():
    from catalog_029 import nominal

    book = rb.reference(BOOK)
    for mpn in book["parts"]:
        spec = rb.reference(Path("library") / (mpn + ".json"))
        value = spec["parameters"]["value"]
        r = float(value[:-1]) if value.endswith("R") else nominal(value)[0]
        yield f"r{int(r)}", mpn, r


def inputs():
    cases, edits, misses = {}, {}, {}
    for k, mpn, r in series():
        # Equal target dissipation across the family, with the actual 5 ohm load
        # in parallel with the 1 kOhm shunt. No change of part mode in the input.
        span = r + 2 + 1 / (1 / 5 + 1 / 1000)
        cases[k] = circuit(mpn, span * sqrt(0.117 / r))
        moves = ranges.change("interval")
        if k != "r1000":
            edits[k] = (
                "r1000",
                [
                    ranges.set_part("feed", mpn),
                    *vary(bias_v=cases[k]["brief"]["electrical"]["bias_v"]),
                ],
            )
        cases[k + "_range"] = trials.patched(cases[k], [moves])
        edits[k + "_range"] = (k, [moves])
        high = 3.0 if mpn == FEED else span * sqrt(0.18 / r)
        misses[k + "_over"] = (k, vary(bias_v=high), "E_MODULE_LIMIT")
    cases["marginal"] = circuit(bias=2.455)
    cases["divider"] = trials.patched(ranges.divider(), [ranges.change("corners")])
    for mode in ("corners", "interval"):
        misses["previous_" + mode] = (
            "r33",
            vary(bias_v=3.0, tolerance=mode),
            "E_MODULE_LIMIT",
        )
        misses["marginal_" + mode] = (
            "marginal",
            vary(tolerance=mode),
            "E_MODULE_LIMIT",
        )
    misses["interior"] = ("divider", vary(tolerance="interval"), "E_MODULE_LIMIT")
    old = ranges.divider(standard=False)["brief"]["electrical"]["bias_v"]
    misses["previous_peak"] = ("divider", vary(bias_v=old), "E_MODULE_LIMIT")
    misses["override"] = ("r33", vary(p70="extended"), "E_MODULE_MODEL")
    bank, steps, _ = access.inputs()
    for name in (
        "ladder",
        "tap",
        "tap_both",
        "tap_bottom",
        "gain",
        "filtered",
        "three",
        "three_bottom",
        "mixed_bottom",
    ):
        cases[name] = bank[name]
        if name in steps and steps[name][0] in cases:
            edits[name] = steps[name]
    for k, (parent, changes) in edits.items():
        assert cases[k] == trials.patched(cases[parent], changes)
    for k, q in original().items():
        p, move, _ = misses["r33_over" if k == "nominal" else "previous_" + k]
        assert trials.patched(cases[p], move) == q
    return cases, edits, misses


def scan(cases, misses):
    jobs = {k: cases[k] for k, _, _ in series()}
    jobs.update(
        ladder=cases["ladder"],
        tap_bottom=cases["tap_bottom"],
        gain=cases["gain"],
        filtered=cases["filtered"],
        mixed_bottom=cases["mixed_bottom"],
    )
    for k, (parent, changes, _) in misses.items():
        jobs[k] = trials.patched(cases[parent], changes)
    return jobs


def prepare(root, api, before):
    cases, _, misses = inputs()
    jobs = scan(cases, misses)
    base = api.fingerprint(before)
    plan = dict(
        before=base,
        dissipation=True,
        book=sha(BOOK),
        layer_sizes={k: patterns.digest(q) for k, q in jobs.items()},
    )
    assert not (root / "freeze.json").exists()
    save(root / "freeze.json", plan)
    return layers.sweep(root, api, {}, before, jobs=jobs, prior=True)


def altered(source):
    device = source["source"]["transfer"]["devices"]
    mpn = next(k for k in device if "p70" in device[k])
    ref = next(
        k
        for k, v in source["source"]["composition"]["ir"]["bom"].items()
        if v["mpn"] == mpn
    )
    for keys, value in [
        (["devices", mpn, "p70", "mode"], "extended"),
        (["devices", mpn, "p70", "book_sha256"], "0" * 64),
        (["devices", mpn, "p70", "pdf_sha256"], "1" * 64),
        (["devices", mpn, "p70", "standard_w"], 0.25),
        (["dc_p70", "limit_w"], 0.25),
        (["dc_p70", "count"], 10000),
        (["dissipation", "nominal", ref, "dc_w"], -1),
        (["dissipation", "nominal", ref, "margin_w"], 1),
    ]:
        d = deepcopy(source)
        obj = d["source"]["transfer"]
        for k in keys[:-1]:
            obj = obj[k]
        obj[keys[-1]] = value
        yield keys[-1], d
    d = deepcopy(source)
    tr = d["source"]["transfer"]
    for key in ("dc_p70", "dissipation"):
        tr.pop(key)
    for value in tr["devices"].values():
        value.pop("p70", None)
    yield "stripped", d


def guard(root, api, exe=None):
    import hardware_037
    import module_catalog
    import module_readback

    frozen = read(root / "freeze.json")["frozen"]
    rows = {}
    if exe:
        bpe = hardware_037.tokenizer()
        assert api.fingerprint(exe) == frozen
    else:
        rows = read(root / "evidence-checks.json")
    count = 0
    for k in ("r33_range", "tap_bottom", "r3300", "r3900", "r6800"):
        p = root / "projects" / k / "package"
        d = read(p / "design.json")
        idx = read(p / "receipt.json")
        brief = read(p / "request.json")
        for name, design in [("unchanged", d), *altered(d)]:
            key = k + "_" + name
            req = dict(
                op="fabrication_review",
                design=design,
                fixture=d["fixture"],
                repair=False,
            )
            if exe:
                if name == "unchanged":
                    reply, cost = api.measure(exe, req, None, bpe)
                    rows[key] = dict(
                        input_sha256=patterns.digest(req), reply=reply, cost=cost
                    )
                else:
                    rows[key] = module_catalog.blocked(
                        exe, req, root / "invalid" / key, api, bpe
                    )
            count += 1
            row = rows[key]
            assert row["input_sha256"] == patterns.digest(req)
            result = row["reply"]
            if name == "unchanged":
                assert result["ok"] and not result["production"]
                module_readback.inspect(brief, design, idx)
                continue
            assert "module source or evidence mismatch" in result[
                "error"
            ] and not result.get("written")
            try:
                module_readback.inspect(brief, design, idx)
            except AssertionError:
                continue
            raise AssertionError(key)
    assert count == len(rows)
    if exe:
        assert api.fingerprint(exe) == frozen
        save(root / "evidence-checks.json", rows)
    return dict(
        positive=5,
        refused=count - 5,
        cost=probe.cli(row["cost"] for row in rows.values()),
    )


def study(root, api, exe, before):
    if not root.exists():
        prepare(root, api, before)
    plan = read(root / "freeze.json")
    assert api.fingerprint(before) == plan["before"] and plan["book"] == sha(BOOK)
    frozen = api.fingerprint(exe)
    assert plan["before"]["library_json"] == frozen["library_json"]
    assert not (root / "projects").exists()
    plan["frozen"] = frozen
    for key, file in (
        ("prior", "prior/summary.json"),
        ("envelope", "envelope/sizes-before.json"),
        ("decimal", "decimal/sizes.json"),
        ("global", "decimals/global.json"),
    ):
        if (root / file).exists():
            plan[key] = sha(root / file)
    save(root / "freeze.json", plan)
    snapshot(root, "before", before)
    snapshot(root, "wire", exe)
    cases, edits, misses = inputs()
    results = layers.sweep(root, api, {}, exe, jobs=scan(cases, misses))
    print(results, flush=True)
    for k, (h, c, code) in misses.items():
        assert results[k] == code
    ranges.execute(root / "projects", api, exe, cases, edits, misses, standard_p70=True)
    guard(root, api, exe)
    interleave(root, api, [before, exe])
    data = summary(root, api)
    save(root / "summary.json", data)
    return data


def history(root, api, plan, jobs, previous):
    report = {}
    if "prior" in plan:
        p = root / "prior"
        assert sha(p / "summary.json") == plan["prior"]
        original_run = read(p / "freeze.json")["frozen"]
        assert original_run["executable"] == plan["before"]["executable"]
        replay = ranges.verify(p, api, original(), {}, {})
        assert len(replay["checks"]) == 3 and all(
            set(row.values()) == {"PASS"} for row in replay["checks"].values()
        )
        for name in original():
            key = "r33_over" if name == "nominal" else "previous_" + name
            assert previous[key]["receipt_sha256"] == sha(
                p / name / "package/receipt.json"
            )
        report["earlier"] = dict(frozen=original_run, cold_files=replay["cold_files"])
    if "envelope" in plan:
        p = root / "envelope"
        assert sha(p / "sizes-before.json") == plan["envelope"]
        before = read(p / "freeze.json")["before"]
        assert before["executable"] == plan["before"]["executable"]
        results = layers.sweep(p, api, {}, jobs=jobs, prior=True)
        initial = read(p / "sizes-before.json")
        restored = []
        for k, state in results.items():
            if state == "E_MISSING":
                assert "component envelope" in initial[k]["reply"]["error"]
                assert previous[k]["reply"]["written"]
                restored.append(k)
            elif state == "PASS":
                assert previous[k]["receipt_sha256"] == initial[k]["receipt_sha256"]
            else:
                assert previous[k]["reply"]["code"] == state
        report["envelope"] = dict(frozen=before, restored=restored)
    if "decimal" in plan:
        folder = root / "decimal"
        assert plan["decimal"] == sha(folder / "sizes.json")
        previous_run = read(folder / "freeze.json")
        assert plan["layer_sizes"] == previous_run["layer_sizes"]
        assert previous_run["frozen"]["library_json"] == plan["frozen"]["library_json"]
        states = layers.sweep(folder, api, {}, jobs=jobs)
        before = read(folder / "sizes.json")
        base = folder / "projects/r1000"
        assert states["r1000"] == "PASS"
        assert read(base / "input.json") == jobs["r1000"]
        assert sha(base / "package/receipt.json") == before["r1000"]["receipt_sha256"]
        requested = jobs["r1000"]["brief"]
        received = read(base / "package/request.json")
        a, b = [x["electrical"]["bias_v"] for x in (requested, received)]
        from math import ulp

        assert a - b == ulp(a)
        assert read(root / "projects/r1000/package/request.json") == requested
        report["decimal"] = dict(frozen=previous_run["frozen"], requested=a, received=b)
    return report


def interleave(root, api, executables=None):
    """Rotate execution order and retain the original cold-start outlier."""
    from tempfile import TemporaryDirectory
    from time import perf_counter
    from statistics import median

    import hardware_037
    from common_024 import run, enc

    manifest = read(root / "freeze.json")
    originals = [read(root / name) for name in ("sizes-before.json", "sizes.json")]
    cases, _, misses = inputs()
    jobs = {k: q for k, q in scan(cases, misses).items() if k in cases}
    file = root / "alternating.json"
    if executables:
        assert not file.exists()
        for exe, key in zip(executables, ("before", "frozen"), strict=True):
            assert api.fingerprint(exe) == manifest[key]
        bpe = hardware_037.tokenizer()
        rows = []
        with TemporaryDirectory(dir="build") as scratch:
            base = Path(scratch).resolve().relative_to(Path.cwd())
            for i in range(4):
                for j, (k, q) in enumerate(jobs.items()):
                    first = (i + j) % 2
                    for slot in (first, 1 - first):
                        dest = base / str(len(rows))
                        wire = []
                        start = perf_counter()
                        reply = run(q, dest, False, executables[slot], wire=wire)
                        cost = dict(
                            seconds=perf_counter() - start, **api.cost(wire, bpe)
                        )
                        rows.append(
                            dict(
                                key=k,
                                slot=slot,
                                reply=reply,
                                receipt=sha(dest / "receipt.json"),
                                cost=cost,
                            )
                        )
        for exe, key in zip(executables, ("before", "frozen"), strict=True):
            assert api.fingerprint(exe) == manifest[key]
        save(file, rows)
    rows = read(file)
    count = len(jobs)
    assert len(rows) == 8 * count
    totals = [[], []]
    for i in range(4):
        costs = [[], []]
        for j, k in enumerate(jobs):
            for order in (0, 1):
                row = rows[2 * (count * i + j) + order]
                slot = (i + j + order) % 2
                ref = originals[slot][k]
                assert row["slot"] == slot and row["key"] == k
                assert row["receipt"] == ref["receipt_sha256"]
                assert (
                    row["reply"]["written"]
                    and row["reply"]["revision"] == ref["reply"]["revision"]
                )
                assert (
                    row["cost"]["input_bytes"]
                    == ref["cost"]["input_bytes"]
                    == len(enc(jobs[k]))
                )
                costs[slot].append(row["cost"])
        for slot in (0, 1):
            totals[slot].append(probe.cli(costs[slot]))
    return [dict(rounds=r, median_s=median(d["seconds"] for d in r)) for r in totals]


def exchanges(projects, suite):
    """Check component-only edits against actual CAM files and compiled IR."""
    import csv

    def load(k):
        base = projects / k / "package"
        design = read(base / "design.json")
        ir = design["source"]["composition"]["ir"]
        files = {
            f.relative_to(base).as_posix(): sha(f)
            for f in base.rglob("*")
            if f.is_file() and f.name != "receipt.json"
        }
        with (base / "cam/BOM.csv").open(encoding="utf8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert sorted((r["ref"], r["part"]) for r in rows) == sorted(
            (k, v["mpn"]) for k, v in ir["bom"].items()
        )
        feed = next(c for c in design["board"]["parts"] if c["id"] == "feed")
        return (
            files,
            ir,
            design["routes"],
            {k: v["mask"] for k, v in feed["package"]["lands"].items()},
        )

    before, base, routes, masks = load("r1000")
    changes = {}
    for key, mpn, _ in series():
        if key == "r1000":
            continue
        after, ir, wires, apertures = load(key)
        assert ir["nets"] == base["nets"] and routes == wires
        assert ir["bom"]["feed"]["mpn"] == mpn != base["bom"]["feed"]["mpn"]
        assert before.keys() == after.keys()
        changed = sorted(k for k in after if after[k] != before[k])
        impact = suite["edits"][key]["impact"]
        assert impact["bom"] == ["feed"] and impact["nets"] == []
        assert impact["routes_unchanged"] and impact["artifacts"]["changed"] == changed
        expected = {"cam/BOM.csv", "cam/manifest.json", "cam/process.json"}
        if masks != apertures:
            expected.add("cam/Mask1.gbr")
        assert {k for k in changed if k.startswith("cam/")} == expected
        assert {"schematic.json", "design.json", "review.json"}.issubset(changed)
        changes[key] = dict(
            mpn=mpn,
            mask_changed=masks != apertures,
            changed=len(changed),
            unchanged=len(before) - len(changed),
        )
    return changes


def summary(root, api):
    cases, edits, misses = inputs()
    jobs = scan(cases, misses)
    plan = read(root / "freeze.json")
    assert __debug__ and plan["dissipation"] and plan["book"] == sha(BOOK)
    assert cases["r33_range"] == read("examples/composition/standard-dissipation.json")
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    old = layers.sweep(root, api, {}, jobs=jobs, prior=True)
    new = layers.sweep(root, api, {}, jobs=jobs)
    previous, current = [
        read(root / name) for name in ("sizes-before.json", "sizes.json")
    ]
    p = root / "projects"
    suite = read(p / "summary.json")
    assert suite["frozen"] == plan["frozen"]
    replay = ranges.verify(p, api, cases, edits, misses)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in replay["checks"].values()
    )
    history_run = history(root, api, plan, jobs, previous)
    history_run["compatibility"] = snapshots(root, plan)
    assert all(old[k] == new[k] == "PASS" for k in jobs if k in cases)
    for k in set(jobs) & set(cases):
        assert current[k]["receipt_sha256"] == sha(p / k / "package/receipt.json")
    assert (
        previous["mixed_bottom"]["receipt_sha256"]
        == current["mixed_bottom"]["receipt_sha256"]
    )
    conflicts = {}
    for k, _, r in series():
        base = p / k
        measured = read(base / "package/source.json")["source"]["transfer"]
        row = measured["dissipation"]["nominal"]["feed"]
        bound = read(p / (k + "_range") / "package/source.json")["source"]["transfer"][
            "corners"
        ]["interval"]["power"]["feed"]
        assert (
            isclose(row["dc_w"], 0.117, abs_tol=1e-11)
            and row["limit_w"] == bound["limit_w"] == 0.125
        )
        assert 0.117 < bound["peak_w"] < 0.125
        assert (
            not measured["rating_conflicts"]
            and measured["dc_p70"]["mode"] == "standard"
        )
        if previous[k]["reply"]["transfer"]["rating_conflicts"]:
            conflicts[k] = previous[k]["reply"]["transfer"]["rating_conflicts"]
    refused = {}
    for k, (parent, changes, code) in misses.items():
        assert new[k] == code
        reply = current[k]["reply"]
        assert {key: v for key, v in reply.items() if key != "elapsed_us"} == {
            key: v
            for key, v in read(p / "refused" / (k + "-direct.json"))["reply"].items()
            if key != "elapsed_us"
        }
        if code == "E_MODULE_LIMIT":
            metric = reply["violation"]
            assert metric["basis"] == "standard_p70" and metric["range"][1] == 0.125
            assert metric["metric"].startswith("power_w:") and metric["actual"] > 0.125
            refused[k] = dict(
                old=old[k], watts=metric["actual"], location=reply["location"]
            )
    assert "corner" in current["marginal_corners"]["reply"]
    assert "interior" in current["interior"]["reply"]
    assert isclose(refused["interior"]["watts"], 0.12500025, abs_tol=1e-12)
    assert suite["cases"]["marginal"]["written"]

    def costs(keys):
        return [probe.cli(z[k]["cost"] for k in keys) for z in (previous, current)]

    return dict(
        before=plan["before"],
        frozen=plan["frozen"],
        book=plan["book"],
        history=history_run,
        earlier_conflicts=conflicts,
        exchanges=exchanges(p, suite),
        refused=refused,
        added_blocks=sum(r["old"] == "PASS" for r in refused.values()),
        cases=len(cases),
        edits=len(edits),
        denied=len(misses),
        checks=sum(len(v) for v in replay["checks"].values()),
        direct_cold_files=replay["cold_files"],
        edit_cold_files=sum(v["files"] + 1 for v in suite["edits"].values()),
        guard=guard(root, api),
        alternating=interleave(root, api),
        same_inputs=costs([k for k in jobs if k in cases]),
        rejections=costs(misses),
        mcp=probe.accumulate(v["mcp"] for v in suite["edits"].values()),
        direct=probe.cli(v["cost"] for v in suite["cases"].values()),
        detail=probe.cli(v["detail"] for v in read(p / "cold.json").values()),
        replay=probe.cli(v["cold"] for v in suite["edits"].values()),
        independent_s={
            k: sum(v["independent_s"] for v in suite[k].values())
            for k in ("cases", "edits")
        },
        scope="Standard P70 under nominal DC bias. No film temperature, drift, AC heating, pulse, production or bench qualification.",
    )


def audit(root, api):
    report = summary(root, api)
    assert report == read(root / "summary.json")
    return report


def snapshot(root, label, exe=None):
    """Replay a sealed v0.12 review alongside the new declaration input."""
    import json
    import subprocess

    q = read("examples/review/edge-conflict.json")
    dest = root / "decimals" / (label + ".json")
    if exe:

        def review(query, ok=True):
            result = subprocess.run(
                [exe, "review", "-"],
                input=json.dumps(query).encode("utf8"),
                stdout=subprocess.PIPE,
                check=False,
            )
            assert result.returncode == (0 if ok else 1)
            return json.loads(result.stdout)

        key = dict(op="snapshot", base=q["base"])
        save(
            dest,
            dict(
                executable=sha(exe),
                request=q,
                revision=review(key)["revision"],
                objects=review(dict(key, view="objects")),
                merge=review(q, label != "global"),
            ),
        )
    row = read(dest)
    assert q == row["request"]
    if label == "global":
        assert (
            row["revision"] != q["revision"]
            and "stale baseline" in row["merge"]["error"]
        )
    else:
        assert row["revision"] == q["revision"] and row["merge"]["status"] == "conflict"
    return row


def snapshots(root, plan):
    import math

    old = snapshot(root, "before")
    final = snapshot(root, "wire")
    assert old["executable"] == plan["before"]["executable"]
    assert final["executable"] == plan["frozen"]["executable"]
    assert old["objects"] == final["objects"] and old["merge"] == final["merge"]
    result = dict(revision=old["revision"], merge=old["merge"]["status"])
    if "global" in plan:
        assert sha(root / "decimals/global.json") == plan["global"]
        other = snapshot(root, "global")

        def changes(a, b):
            assert type(a) is type(b)
            if isinstance(a, list):
                return sum(changes(x, y) for x, y in zip(a, b, strict=True))
            if isinstance(a, dict):
                assert a.keys() == b.keys()
                return sum(changes(v, b[k]) for k, v in a.items())
            if a == b:
                return 0
            assert isinstance(a, float) and abs(a - b) == math.ulp(a)
            return 1

        result.update(
            discarded=other["executable"],
            stale=other["revision"],
            changed=changes(old["objects"], other["objects"]),
        )
        assert result["changed"] > 0
    return result
