"""Conductor sampling at constant cell pitch, outside the public set."""

from common_024 import read, sha
import module_feed_trials as feeds
import module_ranges as ranges
import module_screen as screen
import module_trials as trials


def plan():
    upstream = feeds.plan()[0]
    cases = dict(base=upstream["cooled"], single=screen.inputs()[0]["single"])

    def set_counts(parent, counts):
        s = parent["brief"]["electrical"]["rail_screen"]
        new = dict(s, slice_counts=counts)
        return [dict(op="constrain", electrical=dict(rail_screen=new))]

    edits = dict(
        cooled=("base", set_counts(cases["base"], [8, 32, 64])),
        dense=("single", set_counts(cases["single"], [8, 16, 32, 64])),
    )
    for k, (parent, changes) in edits.items():
        cases[k] = trials.patched(cases[parent], changes)
    for k in ["pair", "near"]:
        q = upstream[k]
        cases[k] = trials.patched(q, set_counts(q, [8, 32, 64]))
    invalid = dict(
        empty=[],
        only=[8],
        missing=[16, 32],
        reversed=[8, 64, 32],
        duplicate=[8, 16, 16],
        unknown=[8, 24],
    )
    misses = {
        k: ("single", set_counts(cases["single"], bad), "E_MODULE_MODEL")
        for k, bad in invalid.items()
    }
    return cases, edits, misses


def reference(root, api, exe=None):
    rows = {}
    points = {
        "dense": [4, 5, 6, 7],
        "cooled": [6, 7, 8],
        "pair": [6, 7, 8],
        "near": [6, 7, 8],
    }
    points["small"] = [4, 5, 6, 7]
    for name, indices in points.items():
        folder = root / "two" if name == "small" else root
        cases = read(folder / name / "package/review.json")["power"]["cases"]
        for i in indices:
            n = cases[i]["conditions"]["slice_samples"]
            item = screen.reference_point(folder, name, i, [n], api, exe)
            assert item["same_discretization"] == "matched", (name, i, item)
            assert (
                abs(item["peak_k"] - cases[i]["rise_k"]) < 1e-5
                and item["balance_w"] < 1e-6
            )
            rows[f"{name}-{i}"] = item
    return rows


def compare(root, api, exe=None, before=None):
    import hardware_037
    from common_024 import save
    from tempfile import TemporaryDirectory
    from pathlib import Path

    path = root / "timing.json"
    current = read(root / "freeze.json")["frozen"]
    if exe:
        previous = api.fingerprint(before)
        assert previous["library_json"] == current["library_json"]
        assert previous["executable"] != current["executable"]
        runs = []
        with TemporaryDirectory() as tmp:
            for i, (program, fingerprint) in enumerate(
                [(before, previous), (exe, current), (exe, current), (before, previous)]
            ):
                assert api.fingerprint(program) == fingerprint
                row = {}
                for k in ["single", "base"]:
                    pkg = Path(tmp) / str(i) / k
                    pkg.parent.mkdir(exist_ok=True)
                    q = read(root / k / "input.json")
                    reply, cost = api.measure(program, q, pkg, hardware_037.tokenizer())
                    assert reply["written"]
                    # Keep measured wire cost, omit the local temporary output path.
                    reply.pop("next")
                    row[k] = dict(
                        receipt_sha256=sha(pkg / "receipt.json"), reply=reply, cost=cost
                    )
                assert api.fingerprint(program) == fingerprint
                runs.append(dict(frozen=fingerprint, cases=row))
        save(path, dict(previous=previous, runs=runs))
    report = read(path)
    prior = report["previous"]
    assert (
        prior["library_json"] == current["library_json"]
        and prior["executable"] != current["executable"]
    )
    times = []
    for record, expected in zip(
        report["runs"], [prior, current, current, prior], strict=True
    ):
        assert record["frozen"] == expected
        for name in ["single", "base"]:
            data = record["cases"][name]
            assert data["receipt_sha256"] == sha(root / name / "package/receipt.json")
            ref = read(root / name / "build.json")["reply"]
            v = data["reply"]
            assert "next" not in v and v["written"]
            for k in [
                "revision",
                "rail_screen",
                "board",
                "receipt_sha256",
                "risk",
                "status",
                "ok",
            ]:
                assert ref[k] == v[k], k
        times.append(sum(v["cost"]["seconds"] for v in record["cases"].values()))
    return times


def small_board():
    q = screen.inputs()[0]["two_low"]
    q["brief"]["electrical"]["rail_screen"]["slice_counts"] = [8, 16, 32, 64]
    return dict(small=q)


def mutations(root):
    from copy import deepcopy

    path = root / "pair/package"
    d, src, review, receipt = (
        read(path / (k + ".json")) for k in ("design", "source", "review", "receipt")
    )
    screen.verify_review(d, src, review, receipt)
    errors = (
        lambda x: x["cases"][7]["conditions"].update(slice_samples=64),
        lambda x: x["cases"][6]["solved"].update(slice_samples=32),
        lambda x: x["cases"].pop(),
        lambda x: x["rail_screen"]["hottest"].update(slice_samples=32),
        lambda x: x["rail_screen"]["integration"].update(limit_crossings=0),
        lambda x: x["rail_screen"]["integration"].update(max_span_k=0.0),
        lambda x: x["rail_screen"].update(status="screened"),
    )
    for damage in errors:
        v, r = deepcopy(review), deepcopy(receipt)
        damage(v["power"])
        r["power"]["rail_screen"] = deepcopy(v["power"]["rail_screen"])
        try:
            screen.verify_review(d, src, v, r)
        except (AssertionError, ValueError):
            continue
        raise AssertionError("accepted a modified sampling report")
    return len(errors)


def audit(root, api):
    cases, edits, misses = plan()
    result = ranges.verify(root, api, cases, edits, misses)
    small = small_board()
    assert (
        read(root / "freeze.json")["frozen"] == read(root / "two/freeze.json")["frozen"]
    )
    two = ranges.verify(root / "two", api, small, {}, {})
    checks = {**result["checks"], **two["checks"]}
    assert len(checks) == len(cases) + len(edits) + len(small)
    assert all(len(v) == 6 and set(v.values()) == {"PASS"} for v in checks.values())
    statuses = screen.review_cases(root, cases, edits, baseline={})
    statuses.update(screen.review_cases(root / "two", small, {}, baseline={}))
    for name, status in statuses.items():
        fail = name in ("pair", "near")
        assert status == ("FAIL" if fail else "screened")
        folder = root / "two" if name == "small" else root
        summary = read(folder / name / "build.json")["reply"]["rail_screen"]
        if name in ("base", "single"):
            assert "integration" not in summary
            continue
        span = summary["integration"]
        assert span["groups"] == span["complete_groups"]
        assert span["limit_crossings"] == int(fail)
        assert span["max_span_k"] > 0
    for name, (parent, _) in edits.items():
        a, b = [
            read(root / k / "package/review.json")["power"]["cases"]
            for k in (parent, name)
        ]
        coarse = [r for r in b if r["conditions"]["slice_samples"] == 8]
        for old, new in zip(a, coarse, strict=True):
            assert old["solved"] == {
                k: v for k, v in new["solved"].items() if k != "slice_samples"
            }
        impact = read(root / name / "edit/session.json")["preview"]["impact"]
        assert impact["routes_unchanged"] and not impact["nets"] and not impact["bom"]
        assert not any(f.startswith("cam/") for f in impact["artifacts"]["changed"])
    return dict(
        **result,
        two_layer=two["checks"],
        states=statuses,
        samples=reference(root, api),
        timing=compare(root, api),
        mutations=mutations(root),
    )


def study(root, api, exe, before):
    ranges.execute(root, api, exe, *plan(), thermal_integration=True)
    ranges.execute(root / "two", api, exe, small_board(), {}, {}, two_layer_grid=True)
    reference(root, api, exe)
    compare(root, api, exe, before)
    return audit(root, api)
