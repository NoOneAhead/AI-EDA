"""Resistance changes on live branches, with two independent cold programs."""

from common_024 import read, sha
import module_ranges as ranges


def plan():
    import module_catalog as catalog
    import module_trials as trials

    def swap(part, mpn):
        return dict(op="set", id=part, param="mpn", value=mpn)

    all_cases = catalog.rail_plan()[0]
    cases = {k: all_cases[k] for k in ("flip", "loaded", "parallel")}
    edits = {
        "lower": ("flip", [swap("sense", "CRCW08051K00FKEA")]),
        "higher": ("loaded", [swap("sense", "CRCW08052K20FKEA")]),
        "both": (
            "parallel",
            [swap("sense", "CRCW08053K30FKEA"), swap("second", "CRCW08051K80FKEA")],
        ),
        "reversed": (
            "loaded",
            [
                dict(op="bind", id="sense", port="A", net="GND"),
                dict(op="bind", id="sense", port="B", net="VCC"),
            ],
        ),
    }
    for name, (parent, steps) in edits.items():
        cases[name] = trials.patched(cases[parent], steps)
    misses = {
        "overload": ("flip", [swap("sense", "CRCW080533R0FKEA")], "E_MODULE_POWER"),
        "unrated": ("loaded", [swap("sense", "CRCW0805120RFKEA")], "E_MODULE_MODEL"),
    }
    return cases, edits, misses


def series_changes():
    import module_series as series
    import module_trials as trials

    source, updates, _ = series.plan()

    def change(name, value):
        return dict(op="set", id=name, param="mpn", value="CRCW0805" + value + "FKEA")

    cases = {k: source[k] for k in ("group", "three", "second")}
    edits = {
        "revalue": updates["revalue"],
        "change_two": ("three", [change("top", "2K20"), change("section", "1K80")]),
        "change_both": ("second", [change("bottom", "3K30"), change("lead", "2K20")]),
    }
    for k, (parent, steps) in edits.items():
        cases[k] = trials.patched(cases[parent], steps)
    misses = {
        "unrated": ("second", [change("top", "120R")], "E_MODULE_MODEL"),
        "overload": (
            "three",
            [
                change("top", "33R0"),
                dict(op="bind", id="top", port="2", net="GND"),
                dict(op="remove", id="section"),
                dict(op="remove", id="bottom"),
            ],
            "E_MODULE_POWER",
        ),
    }
    return cases, edits, misses


def files(folder):
    return {
        p.relative_to(folder).as_posix(): sha(p)
        for p in folder.rglob("*")
        if p.is_file()
    }


def audit(root, api):
    before = root / "before"
    frozen, current = [read(r / "freeze.json") for r in (before, root)]
    series = frozen.get("series_values", False)
    if series is True:
        assert "component_values" not in frozen
    else:
        assert "series_values" not in frozen and frozen["component_values"] is True
    cases, edits, misses = series_changes() if series else plan()
    assert frozen["frozen"] != current["frozen"]
    assert (
        frozen
        | {"frozen": frozen["frozen"] | {"executable": current["frozen"]["executable"]}}
        == current
    )
    old, new = [ranges.verify(r, api, cases, edits, misses) for r in (before, root)]
    assert old == new and len(old["checks"]) == len(cases) + len(edits)
    assert all(
        len(row) == 6 and set(row.values()) == {"PASS"}
        for row in old["checks"].values()
    )
    for k in cases:
        assert files(root / k / "package") == files(before / k / "package")
    result = {}
    for k, (parent, changes) in edits.items():
        a, b = [read(root / t / "package/design.json") for t in (parent, k)]
        old_source, new_source = [
            read(root / t / "package/source.json")["solution"] for t in (parent, k)
        ]
        assert a["mixed_cases"] != b["mixed_cases"] and not b["open"]
        reused = k != "reversed"
        assert (a["schematic"]["nets"] == b["schematic"]["nets"]) is reused
        assert (a["routes"] == b["routes"]) is reused
        assert (a["schematic"]["bom"] != b["schematic"]["bom"]) is reused
        assert (old_source["routes"] == new_source["routes"]) is reused
        assert old_source["key"] != new_source["key"]
        if reused:
            assert [
                (r["id"], r["at"], r["rot"], r["bottom"]) for r in a["board"]["parts"]
            ] == [
                (r["id"], r["at"], r["rot"], r["bottom"]) for r in b["board"]["parts"]
            ]
            earlier, later = [files(root / v / "package/cam") for v in (parent, k)]
            assert earlier.keys() == later.keys()
            assert {name for name in earlier if earlier[name] != later[name]} == {
                "BOM.csv",
                "manifest.json",
                "process.json",
            }
            for row in old_source["history"]:
                assert row["board"] not in str(new_source)
        assert files(root / k / "edit/cold") == files(before / k / "edit/cold")
        x, y = [read(r / k / "edit/session.json") for r in (before, root)]
        assert x["step"] == y["step"] and x["step"]["changes"] == changes
        for field in ("opened", "preview", "committed", "restored", "cold"):
            assert "layout_reused" not in x[field]
            assert y[field].get("layout_reused", False) is (
                reused and field in ("preview", "committed")
            )
            assert x[field]["revision"] == y[field]["revision"]
        for p, q in zip(x["transport"], y["transport"], strict=True):
            assert p["op"] == q["op"] and p["query_bytes"] == q["query_bytes"]
        assert x["preview"]["impact"] == y["preview"]["impact"]
        assert y["preview"]["impact"]["routes_unchanged"] is reused
        result[k] = dict(
            reused=reused,
            attempts=len(old_source["history"]),
            before_ms=x["transport"][1]["ms"],
            after_ms=y["transport"][1]["ms"],
        )
    new["pairs"] = verified_pairs(root, edits)
    if series:
        import module_series

        earlier, latest = [
            module_series.currents(p, api, cases) for p in (before, root)
        ]
        assert earlier == latest
        for key, (parent, _) in edits.items():
            assert len(latest[key]) == len(latest[parent]) == 4
            for x, y in zip(latest[key], latest[parent], strict=True):
                assert x["nets"] == y["nets"] == 2 and x["copper_w"] != y["copper_w"]
        new["current_cases"] = sum(map(len, latest.values()))
    return dict(new, edits=result)


def study(root, api, exe, before, *, series=False):
    tests = series_changes() if series else plan()
    metadata = {"series_values": True} if series else {"component_values": True}
    for dest, binary in [(root, exe), (root / "before", before)]:
        ranges.execute(dest, api, binary, *tests, **metadata)
        if series:
            import module_series

            module_series.currents(dest, api, tests[0], binary)
    preview_pairs(
        api,
        dict(before=root / "before", after=root),
        dict(before=before, after=exe),
        root / "pairs",
        tests,
    )
    return audit(root, api)


def preview_pairs(api, inputs, engines, dest, tests):
    from contextlib import ExitStack
    import branch_048
    import subprocess
    import psutil
    from common_024 import save

    plan_inputs, changes, _ = tests
    dest.mkdir(exist_ok=True, parents=True)

    def seconds(task):
        cpu = task.cpu_times()
        return cpu.user + cpu.system

    for name, (parent, _) in changes.items():
        target = dest / (name + ".json")
        if target.exists():
            continue
        q = plan_inputs[parent]
        sessions = {
            kind: read(d / name / "edit/session.json") for kind, d in inputs.items()
        }

        def check():
            for label, exe in engines.items():
                assert (
                    api.fingerprint(exe)
                    == read(inputs[label] / "freeze.json")["frozen"]
                )

        check()
        stats = []
        with ExitStack() as stack:
            clients = {}
            for label, exe in engines.items():
                p = stack.enter_context(
                    subprocess.Popen(
                        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
                    )
                )
                stack.callback(p.stdin.close)
                c = branch_048.Client(p)
                start = c.open_detail(q)
                assert start["revision"] == sessions[label]["opened"]["revision"]
                clients[label] = c, psutil.Process(p.pid)
            for label in ["before", "after", "after", "before"]:
                c, task = clients[label]
                origin = sessions[label]
                prev = seconds(task)
                reply = c.call(
                    dict(op="review_move", step=origin["step"], preview=True)
                )
                elapsed = seconds(task) - prev
                expected = origin["preview"]
                for key in [
                    "ok",
                    "head",
                    "revision",
                    "receipt_sha256",
                    "impact",
                    "committed",
                    "layout_reused",
                ]:
                    assert reply.get(key) == expected.get(key), key
                stats.append(
                    dict(
                        c.rows[-1],
                        cpu_s=elapsed,
                        kind=label,
                        revision=reply["revision"],
                        reused=reply.get("layout_reused", False),
                        receipt=reply["receipt_sha256"],
                    )
                )
                print(
                    name,
                    label,
                    round(elapsed, 2),
                    round(c.rows[-1]["ms"] * 0.001, 2),
                    flush=True,
                )
            for label, (c, _) in clients.items():
                assert (
                    c.call(
                        dict(
                            op="review_close",
                            revision=sessions[label]["opened"]["revision"],
                        )
                    )["status"]
                    == "closed"
                )
        check()
        save(target, stats)


def verified_pairs(root, edits):
    from statistics import mean

    result = {}
    for key in edits:
        steps = read(root / "pairs" / (key + ".json"))
        for row, kind in zip(
            steps, ("before", "after", "after", "before"), strict=True
        ):
            d = root if kind == "after" else root / "before"
            log = read(d / key / "edit/session.json")
            expected = log["preview"]
            assert row["kind"] == kind and row["revision"] == expected["revision"]
            assert row["receipt"] == expected["receipt_sha256"] and row[
                "reused"
            ] is expected.get("layout_reused", False)
            assert (
                row["op"] == "review_move"
                and not row["error"]
                and row["cpu_s"] > 0
                and row["ms"] > 0
            )
            for field in ("query_bytes", "query_tokens"):
                assert row[field] == log["transport"][1][field] == steps[0][field]
        result[key] = {
            k: {
                f: mean(row[f] for row in steps if row["kind"] == k)
                for f in (
                    "query_bytes",
                    "reply_bytes",
                    "query_tokens",
                    "reply_tokens",
                    "cpu_s",
                    "ms",
                )
            }
            for k in ("before", "after")
        }
    return result
