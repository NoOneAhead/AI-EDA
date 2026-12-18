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
