"""Exercise simultaneous connector terminations on the existing project path."""

from copy import deepcopy
from pathlib import Path


from common_024 import read, save, sha
import module_ranges as ranges
import module_trials as trials


def target(ohm, dc, *bands):
    row = dict(load_ohm=ohm, dc_v=list(dc))
    if bands:
        row["ac"] = [dict(hz=hz, gain_db=[lo, hi]) for hz, lo, hi in bands]
    return row


def inputs():
    examples = Path("examples/composition")
    cases, edits, denied = {}, {}, {}
    invalid = "E_MODULE_MODEL"
    limit = "E_MODULE_LIMIT"

    def change(name, parent, action=(), *, code=None, **fields):
        steps = list(action)
        if fields:
            steps.append(dict(op="constrain", electrical=fields))
        if code:
            denied[name] = (parent, steps, code)
        else:
            cases[name] = trials.patched(cases[parent], steps)
            edits[name] = (parent, steps)

    bridge = read(examples / "shared-filter.json")
    solo = cases["single"] = deepcopy(bridge)
    t = solo["brief"]["electrical"]
    pair = t.pop("outputs")
    t.update(
        output="A",
        **target(
            100000, (0.96, 1), (100, -0.25, 0), (1000, -0.6, -0.4), (10000, -4, -3.5)
        ),
    )
    change("bridge", "single", outputs=pair)
    assert cases["bridge"] == bridge

    def modify(name, net, *, parent="bridge", code=None, **fields):
        updated = deepcopy(cases[parent]["brief"]["electrical"]["outputs"])
        updated[net].update(fields)
        change(name, parent, outputs=updated, code=code)

    change(
        "heavy",
        "bridge",
        outputs={
            "A": target(
                100000, (0.75, 0.81), (100, -2.4, -2), (1000, -2.5, -2), (10000, -4, -3)
            ),
            "B": target(
                1000, (0.12, 0.15), (100, -18, -17), (2000, -18, -17), (10000, -21, -19)
            ),
        },
    )
    change(
        "split",
        "bridge",
        [dict(op="remove", id="R3")],
        outputs={
            "A": target(
                100000,
                (0.94, 0.96),
                (100, -0.55, -0.35),
                (1000, -0.7, -0.45),
                (10000, -2.6, -2.1),
            ),
            "B": target(
                22000,
                (0.64, 0.68),
                (100, -3.9, -3.4),
                (2000, -6.8, -6),
                (10000, -19, -18),
            ),
        },
    )
    change(
        "first_only",
        "bridge",
        outputs={"A": {k: v for k, v in t.items() if k in ("load_ohm", "dc_v", "ac")}},
    )
    change(
        "return_single",
        "bridge",
        **{k: v for k, v in t.items() if k in ("output", "load_ohm", "dc_v", "ac")},
    )
    assert cases["return_single"] == solo
    change("nominal", "bridge", tolerance="nominal")
    change("vertices", "bridge", tolerance="corners")
    change(
        "dc",
        "bridge",
        outputs={k: target(v["load_ohm"], v["dc_v"]) for k, v in pair.items()},
    )
    change(
        "sweep",
        "dc",
        outputs={
            k: target(v["load_ohm"], v["dc_v"], *((f, -20, 0) for f in range(1, 17)))
            for k, v in pair.items()
        },
    )

    cases["buffered"] = read(examples / "buffer-fanout.json")
    modify("drive", "BUFFERED", parent="buffered", load_ohm=1000)
    change("regulated", "buffered", rail_load_ma={"V33": 499})
    change("low_supply", "drive", rail_load_ma={"V33": 499}, code=limit)

    cases["probed"] = read(examples / "signal-access.json")
    change(
        "taps",
        "probed",
        tolerance="interval",
        outputs={
            "OUT": target(
                100000,
                (0.22, 0.24),
                (100, -13, -12),
                (1000, -13.4, -12),
                (10000, -20, -19),
            ),
            "MID": target(47000, (0.27, 0.29)),
            "SLOW": target(10000, (0.13, 0.15), (1000, -18.5, -17), (10000, -35, -33)),
        },
    )

    base = cases["feed"] = read(examples / "standard-dissipation.json")
    b = base["brief"]
    b["instances"].extend(
        [
            dict(
                id="other",
                module="header",
                requires="=1.0.0",
                bind=dict(P="AUX", Q="OUT", GND="GND"),
            ),
            dict(id="R3", mpn="CRCW080533R0FKEA", bind={"1": "OUT", "2": "AUX"}),
        ]
    )
    b["electrical"].update(bias_v=2.44, tolerance="nominal")
    change(
        "sense",
        "feed",
        outputs={"OUT": target(5, (0.27, 0.33)), "AUX": target(1000, (0.25, 0.32))},
    )
    modify("overload", "AUX", parent="sense", load_ohm=1, code=limit)

    modify("coupled", "B", load_ohm=1000, code=limit)
    modify("dc_corner", "A", dc_v=[0.928, 0.945], code=limit)
    modify("ac_corner", "B", ac=[dict(hz=10000, gain_db=[-13.82, -12])], code=limit)
    modify("ac_nominal", "B", ac=[dict(hz=2000, gain_db=[-3, 0])], code=limit)
    for alias in ("GND", "IN", "NODE", "OPEN"):
        change(
            "port_" + alias,
            "bridge",
            outputs={"A": pair["A"], alias: pair["B"]},
            code=invalid,
        )
    change(
        "regulated_port",
        "buffered",
        outputs={"V33": target(1000, (3, 4))},
        code=invalid,
    )
    change("mixed", "single", outputs=pair, output="B", code=invalid)
    change("empty", "bridge", outputs={}, code=invalid)
    modify("reversed", "B", dc_v=[1, 0.8], code=invalid)
    modify("bad_load", "B", load_ohm=-1000, code=invalid)
    modify(
        "budget",
        "B",
        ac=[dict(hz=f, gain_db=[-100, 1]) for f in range(1, 17)],
        code=invalid,
    )
    modify("unknown", "A", qualified=True, code=invalid)
    modify("repeated", "A", ac=[dict(hz=100, gain_db=[-1, 0])] * 2, code=invalid)
    change("missing", "bridge", outputs={"A": dict(load_ohm=1000)}, code=invalid)
    change("ambiguous", "bridge", load_ohm=1000, code=invalid)
    # All vertices fit but there is insufficient margin for the enclosure.
    modify(
        "guard",
        "B",
        ac=[dict(hz=10000, gain_db=[-13.993699535, -13])],
        code="E_MODULE_UNRESOLVED",
    )
    return cases, edits, denied


def _check_edits(root, edits, results):
    def receipt(k):
        return read(root / k / "package/receipt.json")

    files = 0
    for k, (parent, _) in edits.items():
        target = receipt(k)
        cold = read(root / k / "edit/cold/receipt.json")
        # The branch identifies its ancestry. The full artifact set and
        # every physical and electrical digest must agree with direct delivery.
        # trials.audit_edit verifies the branch hash over all four extra fields.
        assert set(cold) == set(target) | {
            "library_sha256",
            "moves",
            "parent",
            "physical_revision",
        }
        assert cold["physical_revision"] == target["revision"]
        assert {f for f, v in target.items() if cold[f] != v} <= {
            "schema",
            "scope",
            "revision",
        }
        session = read(root / k / "edit/session.json")
        assert session["committed"]["preview_reused"] is True
        assert (
            cold["revision"]
            == session["committed"]["revision"]
            == results[k]["revision"]
        )
        assert results[k]["restored"] == receipt(parent)["revision"]
        files += len(cold["entries"])
        delta = results[k]["impact"]
        previous = receipt(parent)
        changed = {
            f for f, v in target["entries"].items() if previous["entries"].get(f) != v
        }
        if k == "split":
            assert delta["nets"] == ["A", "B"] and delta["bom"] == ["R3"]
            assert {"cam/L1.gbr", "cam/L2.gbr", "cam/BOM.csv"} <= changed
        else:
            assert not delta["nets"] and not delta["bom"]
            assert not any(f.startswith("cam/") for f in changed)
        assert delta["routes_unchanged"] is (k != "split")
        assert (target["board"] == previous["board"]) == (k != "split")
    assert sha(root / "single/package/receipt.json") == sha(
        root / "return_single/package/receipt.json"
    )
    return files


def _responses(root):
    def model(k):
        return read(root / k / "package/design.json")["source"]["transfer"]

    one, alias, bridge, heavy, split = map(
        model, ("single", "first_only", "bridge", "heavy", "split")
    )
    assert one["eir_sha256"] == alias["eir_sha256"] != bridge["eir_sha256"]
    for f in ("dc_v", "ac"):
        assert one[f] == alias["outputs"]["A"][f]
    for f in ("dc_v", "gain_db", "masks"):
        assert one["corners"][f] == alias["corners"]["outputs"]["A"][f]
    assert one["corners"]["interval"]["ac"] == alias["corners"]["interval"]["ac"]["A"]
    assert (
        heavy["outputs"]["A"]["dc_v"]
        < bridge["outputs"]["A"]["dc_v"]
        < split["outputs"]["A"]["dc_v"]
        < one["dc_v"]
    )
    assert model("dc")["fixture_solves"]["ac"] == 0
    assert model("sweep")["corners"]["ac_solves"] == 16 * bridge["corners"]["vertices"]
    assert (
        model("drive")["rails"]["V33"]["amp_draw_ma"]
        > model("buffered")["rails"]["V33"]["amp_draw_ma"]
    )
    assert model("feed")["dc_p70"]["dc_w"] < model("sense")["dc_p70"]["dc_w"]
    guard = read(root / "refused/guard-direct.json")["reply"]
    assert guard["location"] == "B" and "violation" not in guard
    assert (
        bridge["corners"]["interval"]["ac"]["B"][-1]["gain_db"][0]
        < -13.993699535
        < bridge["corners"]["outputs"]["B"]["gain_db"][-1][0]
    )


def _tampered(root, cases):
    import module_readback as rb

    rejected = 0
    for k, faults in (
        (
            "bridge",
            [
                ("outputs.A.dc_v", 0.98),
                ("outputs.B.ac.1.phase_deg", 0.0),
                ("outputs.B.ac.2.gain_db", -13.0),
                ("outputs.A.ac.1.hz", 2000.0),
                ("outputs.B.ac", []),
                ("fixture_solves.dc", True),
                ("fixture_solves.ac", 6),
                ("corners.dc_solves", 64),
                ("corners.ac_solves", 384),
                ("corners.outputs.A.masks.dc_v.0", -1),
                ("corners.outputs.B.masks.gain_db.1.0", 0),
                ("corners.outputs.B.dc_v.1", 0.1),
                ("corners.interval.ac.B.1.numerator_axis", [0.0, 0.0]),
                ("corners.interval.ac.A.1.gain_db.0", -1.0),
                ("corners.interval.power.R1.peak_w", 0.5),
                ("outputs.B", None),
                ("corners.outputs.A", None),
                ("corners.interval.ac.B", None),
            ],
        ),
        (
            "buffered",
            [
                ("rails.V33.amp_draw_ma", 0.0),
                ("rails.V33.modeled_ma", 5.0),
            ],
        ),
        ("sense", [("dissipation.nominal.feed.dc_w", 0.122)]),
    ):
        live = read(root / k / "package/design.json")
        index = read(root / k / "package/receipt.json")
        brief = cases[k]["brief"]
        rb.inspect(brief, live, index)
        for path, bad in faults:
            trial = deepcopy(live)
            target = trial["source"]["transfer"]
            *lead, last = [int(a) if a.isdecimal() else a for a in path.split(".")]
            for key in lead:
                target = target[key]
            if bad is None:
                del target[last]
            else:
                target[last] = bad
            try:
                rb.inspect(brief, trial, index)
            except AssertionError:
                rejected += 1
            else:
                raise AssertionError((k, path))
    return rejected


def _daily(root, api, cases, edits, programs=None):
    """Same MCP requests. Only the parent board optimization may differ."""
    import module_review_cost as cost

    plan = read(root / "freeze.json")
    bpe = cost.tokenizer()
    assert (bpe.name if bpe else None) == plan["tokenizer"]
    totals, preview = {}, {}
    hits = []
    for i, (key, (parent, changes)) in enumerate(edits.items()):
        folder = root / "daily" / key
        target = read(root / key / "edit/session.json")
        original = read(root / parent / "package/receipt.json")
        final = read(root / key / "edit/cold/receipt.json")
        queries = []
        order = ("reroute", "frozen")[:: 1 if i % 2 else -1]
        for j, side in enumerate(order + order[::-1]):
            label = f"{j}-{side}"
            if programs:
                assert api.fingerprint(programs[side]) == plan[side]
                with cost.capture(programs[side], folder, label) as c:
                    cost.session(c, cases[parent], changes, diff=False)
            record = cost.Record(folder, label, bpe)
            actual = cost.session(record, cases[parent], changes, diff=False)
            record.done()
            assert len(record.rows) == 5
            queries.append(record.inputs)
            for step in cost.SCENES:
                expected = cost.content(target[step])
                if side == "reroute":
                    expected.pop("layout_reused", None)
                child = step in ("preview", "committed")
                ix = final if child else original
                head = final if step == "committed" else original
                cost.check_compact(actual[step], expected, ix, head["revision"])
            totals.setdefault(side, []).extend(record.rows)
            preview.setdefault(side, []).append(record.rows[1])
        assert all(q == queries[0] for q in queries)
        reused = target["preview"].get("layout_reused", False)
        assert target["committed"].get("layout_reused", False) == reused
        if reused:
            hits.append(key)
    assert set(hits) == edits.keys() - {"split"}
    if programs:
        for name, program in programs.items():
            assert api.fingerprint(program) == plan[name]
    return dict(
        hits=hits,
        sessions={k: api.pipe_cost(v) for k, v in totals.items()},
        previews={k: api.pipe_cost(v) for k, v in preview.items()},
    )


def _price(root, api, cases, exe=None, before=None):
    import module_catalog as catalog
    from hardware_037 import tokenizer

    plan = read(root / "freeze.json")
    for name in ("bridge", "taps", "buffered", "sense"):
        stem = root / "prior" / name
        if before:
            save(
                stem.with_suffix(".json"),
                catalog.blocked(before, cases[name], stem, api, tokenizer()),
            )
        record = read(stem.with_suffix(".json"))
        assert not stem.exists() and record["input_sha256"] == plan["inputs"][name]
        assert (
            record["reply"]["code"] == "E_MODULE_MODEL"
            and "outputs" in record["reply"]["error"]
        )
    data = ranges.compare_cost(
        root,
        api,
        cases,
        dict(single="bridge", probed="taps", feed="sense"),
        "simultaneous",
        exe,
        before,
    )

    assert data["before"] == plan["before"]


def study(root, api, exe, before, reroute):
    cases, edits, misses = inputs()
    original = api.fingerprint(reroute)
    assert original["executable"] != api.fingerprint(exe)["executable"]
    assert original["library_json"] == api.fingerprint(exe)["library_json"]
    ranges.execute(
        root,
        api,
        exe,
        cases,
        edits,
        misses,
        simultaneous=True,
        before=api.fingerprint(before),
        reroute=original,
    )
    _daily(root, api, cases, edits, dict(reroute=reroute, frozen=exe))
    _price(root, api, cases, exe, before)
    compatibility(root, api, exe)
    return audit(root, api)


def audit(root, api):
    cases, edits, misses = inputs()
    _price(root, api, cases)
    verified = ranges.verify(root, api, cases, edits, misses)
    _responses(root)
    for name in cases:
        reply = read(root / name / "build.json")["reply"]
        *prefix, package = reply["next"]
        assert prefix == ["python", "-B", "experiments/composition.py", "--audit"]
        assert (
            Path(package.replace(chr(92), "/")).resolve()
            == (root / name / "package").resolve()
        )
    n = _check_edits(root, edits, read(root / "summary.json")["edits"])
    return dict(
        verified,
        direct_edit_files=n,
        tampered=_tampered(root, cases),
        daily=_daily(root, api, cases, edits),
        legacy=compatibility(root, api),
    )


def compatibility(root, api, exe=None):
    """Cross-check unmodified electrical inputs against the previous receipt digests."""
    import module_edge as edge
    from module_layers import sweep

    base = Path("output/composition-modules/edge-space")
    current = read(root / "freeze.json")["frozen"]
    cost = {}
    for label, source, deck in (
        ("original", base, edge.routes.inputs()),
        ("extra", base / "transfer", edge.transfer()),
    ):
        all_states = sweep(source, api, {}, jobs=deck)
        previous = read(source / "sizes.json")
        jobs = {k: q for k, q in deck.items() if "electrical" in q["brief"]}
        folder = root / "compatibility" / label
        plan = dict(
            frozen=current,
            reference=read(source / "freeze.json")["frozen"],
            source_sha256=sha(source / "sizes.json"),
            courtyard_limits=True,
            layer_sizes={k: edge.patterns.digest(q) for k, q in jobs.items()},
        )
        assert plan["reference"]["library_json"] == current["library_json"]
        if exe:
            assert not folder.exists()
            save(folder / "freeze.json", plan)
        assert plan == read(folder / "freeze.json")
        observed = sweep(folder, api, {}, exe, jobs=jobs)
        latest = read(folder / "sizes.json")
        wanted = {k: all_states[k] for k in jobs}
        assert observed == wanted
        for k in jobs:
            a, b = previous[k], latest[k]
            assert a["input_sha256"] == b["input_sha256"]
            assert a.get("receipt_sha256") == b.get("receipt_sha256")
            if "receipt_sha256" not in a:
                for field in (
                    "code",
                    "placement",
                    "failure",
                    "location",
                    "open",
                    "error",
                ):
                    assert a["reply"].get(field) == b["reply"].get(field)
        cost[label] = edge.routes.compare(jobs, wanted, observed, previous, latest)
    return cost
