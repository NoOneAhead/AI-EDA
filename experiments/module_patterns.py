"""Cold A/B layout, artwork and edit controls across matching land patterns."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import hardware_037
import module_ranges as ranges
import module_trials as trials
from common_024 import enc, read, save, sha


def digest(obj):
    return sha256(enc(obj)).hexdigest()


def inputs():
    cases, moves, rejects = ranges.inputs()
    band = read(Path("examples/composition/bandpass.json"))
    swap = [ranges.set_part("R1", "ERA6AEB103V")]
    cases.update(band=band, band_edit=trials.patched(band, swap))
    names = ["three_range", "gain_range", "cascade_range"]
    edits = {k: moves[k] for k in names}
    edits["band_edit"] = ("band", swap)
    primary = {k: cases[k] for k in [*(p for p, _ in edits.values()), *edits]}
    controls = {k: rejects[k] for k in ("three", "last", "gain", "cascade")}
    return primary, edits, controls


def variants():
    cases, _, _ = ranges.inputs()
    for name in ("ladder", "notch", "gain"):
        parent = cases[name]
        for part in parent["brief"]["instances"]:
            if part.get("mpn") == "CRCW080510K0FKEA":
                ref = part["id"]
                yield name, parent, ref, [ranges.set_part(ref, "ERA6AEB103V")]
    for name, stages in (("two", ["slow"]), ("three", ["slow", "last"])):
        for stage in stages:
            yield name, cases[name], stage, ranges.unfold(cases[name], stage)
    primary, edits, _ = inputs()
    for w, h in ((36, 26), (30, 20), (26, 22), (28, 36), (40, 28), (32, 25), (24, 24)):
        base = deepcopy(primary["band"])
        base["brief"]["size_mm"] = [w, h]
        yield f"band{w}x{h}", base, "R1", edits["band_edit"][1]


def sweep():
    jobs, edits = {}, {}
    for parent, q, suffix, changes in variants():
        name = parent + "_" + suffix
        assert jobs.setdefault(parent, q) == q and name not in jobs
        jobs[name] = trials.patched(q, changes)
        edits[name] = parent
    return jobs, edits


def snapshot(package):
    index = read(package / "receipt.json")
    design = read(package / "design.json")
    return dict(
        receipt=sha(package / "receipt.json"),
        revision=index["revision"],
        seats={
            p["id"]: [p["at"], p["rot"], p["bottom"]] for p in design["board"]["parts"]
        },
        nets={r["net"]: digest(r) for r in design["routes"]},
        artwork={
            name: key
            for name, key in index["entries"].items()
            if name.endswith((".gbr", ".drl"))
        },
    )


def delta(parent, child):
    assert parent["revision"] != child["revision"]

    def changed(k):
        assert parent[k].keys() == child[k].keys()
        return sorted(ref for ref, val in parent[k].items() if child[k][ref] != val)

    return {k: changed(k) for k in ("seats", "nets", "artwork")}


def one_pass(api, engine, jobs, bpe, prior):
    costs = {}
    with TemporaryDirectory(dir="build") as t:
        for name, q in jobs.items():
            dest = Path(t).resolve().relative_to(Path.cwd()) / name
            reply, cost = api.measure(engine, q, dest, bpe)
            assert reply["written"] and reply["independent_review"] == "UNKNOWN"
            assert cost["seconds"] < q["common"]["budget"]["time_s"]
            assert (
                cost.get("peak_rss_sampled", 0)
                < q["common"]["budget"]["rss_mib"] * 2**20
            )
            rec = snapshot(dest)
            assert reply["revision"] == rec["revision"]
            assert all(
                sha(dest / k) == val
                for k, val in read(dest / "receipt.json")["entries"].items()
            )
            if name not in prior:
                checked = api.audit(dest)
                assert checked["revision"] == rec["revision"]
                prior[name] = dict(
                    board=rec,
                    checks={k: v["status"] for k, v in checked["checks"].items()},
                    audit_s=checked["seconds"],
                )
            else:
                assert prior[name]["board"] == rec
            costs[name] = dict(
                cost=cost, input_sha256=digest(q), receipt=rec["receipt"]
            )
    return dict(engine=sha(engine), cases=costs)


def study(root, api, exe, before):
    jobs, pairs = sweep()
    prior = api.fingerprint(before)
    assert prior["library_json"] == api.fingerprint(exe)["library_json"]
    ranges.execute(
        root,
        api,
        exe,
        *inputs(),
        before=prior,
        pattern_edits=pairs,
        pattern_jobs={k: digest(q) for k, q in jobs.items()},
    )
    compare(root, api, exe, before)
    return audit(root, api)


def compare(root, api, exe, before, jobs=None):
    if jobs is None:
        jobs, _ = sweep()
    plan = read(root / "freeze.json")
    assert plan["before"] == api.fingerprint(before) and plan[
        "frozen"
    ] == api.fingerprint(exe)
    bpe = hardware_037.tokenizer()
    records = {"before": {}, "frozen": {}}
    blocks = []
    for key, binary in (
        ("before", before),
        ("frozen", exe),
        ("frozen", exe),
        ("before", before),
    ):
        blocks.append(one_pass(api, binary, jobs, bpe, records[key]))
        assert api.fingerprint(binary) == plan[key]
    save(root / "comparison.json", dict(records=records, blocks=blocks))


def check_comparison(root, jobs):
    plan = read(root / "freeze.json")
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    comparison = read(root / "comparison.json")
    groups = comparison["records"]
    assert set(groups) == {"before", "frozen"}
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    for block, key in zip(
        comparison["blocks"], ["before", "frozen", "frozen", "before"], strict=True
    ):
        assert block["engine"] == plan[key]["executable"]
        assert block["cases"].keys() == groups[key].keys() == jobs.keys()
        for name, request in jobs.items():
            expense = block["cases"][name]
            assert expense["input_sha256"] == digest(request)
            assert expense["cost"]["input_bytes"] == len(enc(request))
            budget = request["common"]["budget"]
            assert expense["cost"]["seconds"] < budget["time_s"]
            assert (
                expense["cost"].get("peak_rss_sampled", 0) < budget["rss_mib"] * 2**20
            )
            rec = groups[key][name]
            assert expense["receipt"] == rec["board"]["receipt"]
            assert all(rec["board"][f] for f in ("nets", "seats", "artwork"))
            assert rec["checks"].keys() == {
                "M09",
                "M10",
                "M11",
                "l2",
                "geometry",
                "cam",
            }
            assert set(rec["checks"].values()) == {"PASS"}
    return groups


def audit(root, api):
    assert __debug__
    cases, edits, misses = inputs()
    result = ranges.verify(root, api, cases, edits, misses)
    plan = read(root / "freeze.json")
    assert plan["frozen"]["library_json"] == plan["before"]["library_json"]
    jobs, pairs = sweep()
    assert pairs == plan["pattern_edits"]
    assert plan["pattern_jobs"] == {k: digest(q) for k, q in jobs.items()}
    groups = check_comparison(root, jobs)
    differences = {}
    for child, parent in pairs.items():
        assert groups["before"][parent]["board"] == groups["frozen"][parent]["board"]
        for key in ("before", "frozen"):
            data = groups[key]
            dif = delta(data[parent]["board"], data[child]["board"])
            differences.setdefault(key, {})[child] = dif
            if key == "frozen":
                assert not any(dif.values()), (child, dif)
    assert any(d["nets"] for d in differences["before"].values())
    for edited, (parent, _) in edits.items():
        a, b = [snapshot(root / k / "package") for k in (parent, edited)]
        diff = delta(a, b)
        assert not diff["seats"] and not diff["nets"]
        assert diff["artwork"] == (
            ["cam/Mask1.gbr"] if edited == "cascade_range" else []
        )
        assert read(root / edited / "edit/session.json")["preview"]["impact"][
            "routes_unchanged"
        ]
        for filename in (
            "assembly.json",
            "cam/BOM.csv",
            "design.json",
            "schematic.json",
        ):
            assert sha(root / parent / "package" / filename) != sha(
                root / edited / "package" / filename
            )
        for name in (edited, parent):
            for k, q in jobs.items():
                if q == cases[name]:
                    assert (
                        snapshot(root / name / "package")
                        == groups["frozen"][k]["board"]
                    )
    return dict(result, differences=differences)
