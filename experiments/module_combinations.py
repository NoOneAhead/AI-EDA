"""Cross checks for interacting module features. No solver input is taken from a PCB."""

from copy import deepcopy
from hashlib import sha256

import hardware_037
import module_buses as spi
import module_drives as drives
import module_networks as resistor
import module_ranges
import module_trials as trials
from common_024 import enc, read, save


def projects():
    """Use the published module declarations as building blocks."""
    interfaces = resistor.plan()[0]["interface"]["brief"]["instances"]
    pairs = spi.plan()[0]

    def extend(project, options):
        out = deepcopy(pairs[project])
        chips = out["brief"]["instances"]
        if options:
            control = chips[0]
            for pin in ("VCC", "CAN_RX", "CAN_TX"):
                control["bind"][pin] = interfaces[0]["bind"][pin]
            control["params"] = deepcopy(interfaces[0]["params"])
            for adc in chips[1:]:
                adc["params"]["supply_v"] = control["params"]["supply_v"]
            if options == "both":
                control["mux"] = deepcopy(interfaces[0]["mux"])
                chips.extend(deepcopy(interfaces[2:4]))
            chips.extend(deepcopy(interfaces[4:6]))
        chips.extend(deepcopy(interfaces[6:]))
        return out

    analog = deepcopy(drives.sources()[0]["third"])
    analog["brief"]["size_mm"] = [54, 40]
    analog["brief"]["electrical"]["drives"]["C"]["ac_ratio"] = -0.55
    return dict(
        dual=extend("four", None),
        full=extend("four", "both"),
        can=extend("four", "can"),
        triple=extend("six", None),
        analog=analog,
    )


def boards():
    return spi.plan()[0] | {k: v for k, v in projects().items() if k != "analog"}


def batch(folder, api, cases, exe=None):
    inputs = {k: sha256(enc(q)).hexdigest() for k, q in cases.items()}
    plan = folder / "freeze.json"
    if exe:
        assert __debug__ and not folder.exists()
        bpe = hardware_037.tokenizer()
        frozen = api.fingerprint(exe)
        save(plan, dict(frozen=frozen, inputs=inputs, tokenizer=bpe.name))
        for k, q in cases.items():
            row = trials._two_face_project(exe, folder / k, q, api, bpe, frozen)
            save(folder / k / "outcome.json", row)
            assert api.fingerprint(exe) == frozen
    ledger = read(plan)
    assert inputs == ledger["inputs"] and ledger["tokenizer"] == "o200k_base"
    results = {k: read(folder / k / "outcome.json") for k in cases}
    assert all(row["written"] for row in results.values())
    groups = [(k, q, results[k], ledger["frozen"]) for k, q in cases.items()]
    return ledger["frozen"], results, trials._audit_projects(folder, api, groups)


def local_change(before, after):
    # Both packages have already passed physical binding and connectivity.
    # Isolate surface repairs from changes in placement or search order.
    assert before["schematic"] == after["schematic"] and before["port"] == after["port"]
    a, b = (x["solution"] for x in (before, after))
    for key in ("key", "board", "history", "expanded", "counts", "open", "missed"):
        assert a[key] == b[key]
    old, new = [{r["net"]: r for r in s["routes"]} for s in (a, b)]
    assert old.keys() == new.keys()
    assert all(old[k]["vias"] == new[k]["vias"] for k in old)
    assert b["process_search"]["after"] == {} and b["process_search"]["tried"] <= 384
    assert b["process_search"].get("screened", 0) <= 6000
    return sorted(k for k in old if old[k] != new[k])


def entries(root, api, exe=None, before=None):
    base, current = root / "initial", root / "entry"
    assert bool(exe) == bool(before)
    old, _, prior = batch(base, api, projects(), before)
    new, cases, results = batch(current, api, boards(), exe)
    assert old["executable"] != new["executable"]
    assert old["library_json"] == new["library_json"]
    expected = dict(dual="SAME_NET_VOID_REVIEW", triple="ENCLOSED_SAME_NET_CAVITY")
    for checks in results.values():
        assert len(checks) == 6 and set(checks.values()) == {"PASS"}
    changes = {}
    for name, checks in prior.items():
        assert len(checks) == 6
        held = read(base / name / "audit.json")["checks"]["M09"]
        assert held["gaps"] == ([expected[name]] if name in expected else [])
        assert checks["M09"] == ("UNKNOWN" if name in expected else "PASS")
        assert all(v == "PASS" for k, v in checks.items() if k != "M09")
        if name in results:
            a, b = (
                read(path / name / "package/source.json") for path in (base, current)
            )
            changes[name] = local_change(a, b)
            if name not in expected:
                assert not changes[name] and a == b
    assert changes["dual"] == ["GND", "IN2"] and changes["triple"] == ["SDATA"]
    current_cases = boards()
    selected = {k: current_cases[k] for k in expected}
    cold = module_ranges.repeat(current, api, selected, cases, exe)
    return dict(before=prior, after=results, changed=changes, cold_files=cold)


def crossover():
    """One declaration set for the combined controller, signal, and power paths."""
    import module_feed_trials as feed

    initial = projects()
    base = initial["dual"]
    cases = dict(dual=base, full=initial["full"])
    bus = initial["can"]["brief"]["instances"]
    control = bus[0]
    can = [
        dict(
            op="bind",
            id="cpu",
            ports={p: control["bind"][p] for p in ("VCC", "CAN_TX", "CAN_RX")},
        )
    ]
    can.extend(
        dict(op="set", id="cpu", param=k, value=v) for k, v in control["params"].items()
    )
    can.extend(
        dict(op="set", id=r["id"], param="supply_v", value=r["params"]["supply_v"])
        for r in bus[1:3]
    )
    can.extend(dict(op="add", instance=r) for r in bus[3:5])
    clock = spi.plan()
    graph = resistor.plan()
    edits = dict(
        triple=("dual", clock[1]["six"][1]),
        can=("dual", can),
        reverse=("full", graph[1]["reverse"][1]),
    )
    pair = drives.sources()
    cases["mix"] = deepcopy(pair[0]["mix"])
    cases["mix"]["brief"]["size_mm"] = initial["analog"]["brief"]["size_mm"]
    third = deepcopy(pair[1]["third"][1])
    third[-1]["electrical"]["drives"]["C"]["ac_ratio"] = -0.55
    edits["analog"] = ("mix", third)
    shared = feed.branches()
    cases["shared_bank"] = shared[0]["shared_bank"]
    edits["independent"] = shared[1]["independent"]
    cases["cooled"] = feed.plan()[0]["cooled"]
    for key, (parent, changes) in edits.items():
        cases[key] = trials.patched(cases[parent], changes)
    assert cases["analog"] == initial["analog"]
    for key in ("triple", "can"):

        def instances(q):
            return {p["id"]: p for p in q["brief"]["instances"]}

        assert instances(cases[key]) == instances(initial[key])
    misses = {}
    for key in ("cross", "nyquist"):
        _, change, code = clock[2][key]
        misses[key] = ("dual", change, code)
    misses["gain"] = pair[2]["gain"]
    for key in ("stray", "backfeed"):
        _, change, code = feed.plan()[2][key]
        misses[key] = ("shared_bank", change, code)
    return cases, edits, misses


def crossover_audit(root, api):
    cases, edits, misses = crossover()
    result = module_ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values()
    )
    report = read(root / "summary.json")
    designs = {k: read(root / k / "package/design.json") for k in cases}
    assert all(
        not d["open"] and not d["production"] and not d["measured"]
        for d in designs.values()
    )
    counts = {
        k: [
            len(d["board"]["parts"]),
            len(d["routes"]),
            sum(len(r["vias"]) for r in d["routes"]),
        ]
        for k, d in designs.items()
    }
    for name in ("dual", "triple", "can", "full", "reverse"):
        d = designs[name]
        components = d["schematic"]["bom"].values()
        assert len(d["spi_screen"]["buses"]) == 2
        assert not d["spi_screen"]["edge_covered_by_test"] and d["holds"]
        assert list(components).count(d["adc"]) == (6 if name == "triple" else 4)
        assert (
            ("can" in d["electrical"])
            == ("TCAN332DR" in components)
            == (name not in {"dual", "triple"})
        )
        assert ("THVD1410DR" in components) == (name in {"full", "reverse"})
    swap_artwork(root, designs, report)
    t = {k: d["source"].get("transfer") for k, d in designs.items()}
    for name, inputs in (("mix", 2), ("analog", 3)):
        assert len(t[name]["drives"]["ports"]) == inputs
    assert t["mix"]["dc_v"] != t["analog"]["dc_v"]
    assert t["mix"]["ac"][0]["gain_db"] != t["analog"]["ac"][0]["gain_db"]
    for name, arms in (("shared_bank", 1), ("independent", 2), ("cooled", 1)):
        assert len(t[name]["series_feeds"]) == arms
        p = read(root / name / "package/review.json")["power"]["rail_screen"]
        assert p["status"] == "screened"
        assert p["max_rise_k"] <= cases[name]["common"]["max_temperature_rise_c"]
    return dict(**result, physical=counts)


def crossover_study(root, api, exe):
    module_ranges.execute(root, api, exe, *crossover(), crossover=True)
    return crossover_audit(root, api)


def swap_artwork(root, designs, report):
    from common_024 import sha

    # Swap two different resistors. Compare connectivity, artwork and tooling
    # directly, without treating a fresh receipt as a physical change.
    a, b = (designs[k] for k in ("full", "reverse"))
    assert (
        a["routes"] == b["routes"] and a["schematic"]["nets"] == b["schematic"]["nets"]
    )
    impact = report["edits"]["reverse"]["impact"]
    assert (
        impact["routes_unchanged"]
        and not impact["nets"]
        and impact["bom"] == ["feed", "left"]
    )
    x, y = [root / k / "package" for k in ("full", "reverse")]
    index = read(x / "receipt.json")["entries"]
    changes = {
        name
        for name in index
        if name.startswith("cam/") and sha(x / name) != sha(y / name)
    }
    assert changes == {"cam/BOM.csv", "cam/process.json", "cam/manifest.json"}
    old, new = [read(pkg / "cam/process.json") for pkg in (x, y)]
    assert old.pop("key") != new.pop("key") and old == new


def compare_reuse(root, api, after=None, before=None):
    from common_024 import sha

    evidence = read(root / "freeze.json")["frozen"]
    previous = root.parent / "crossover"
    prior = read(previous / "freeze.json")["frozen"]
    assert (
        evidence["library_json"] == prior["library_json"]
        and evidence["executable"] != prior["executable"]
    )
    saved = {}
    for path, new in ((previous, False), (root, True)):
        for name in ("full", "reverse"):
            assert sha(path / name / "package/receipt.json") == sha(
                root / name / "package/receipt.json"
            )
            assert read(path / name / "input.json") == read(root / name / "input.json")
        log = read(path / "reverse/edit/session.json")
        step = dict(changes=log["step"]["changes"])
        saved["first" if not new else "second"] = log
    assert set(
        trials._edit_checks(trials.audit_edit(previous / "reverse")).values()
    ) == {"PASS"}
    for label, program, identity in (
        ("third", after, evidence),
        ("fourth", before, prior),
    ):
        if program:
            assert api.fingerprint(program) == identity
            trials.exchange(
                program,
                root / "full",
                root / "reverse",
                step,
                hardware_037.tokenizer(),
                api,
                session=label,
            )
            assert api.fingerprint(program) == identity
        log = read(root / "reverse" / label / "session.json")
        saved[label] = log
        proof = trials.audit_edit(root / "reverse", label)
        assert set(trials._edit_checks(proof).values()) == {"PASS"}
    times = []
    for label, log in saved.items():
        new = label in ("second", "third")
        assert log["preview"].get("layout_reused", False) is new
        assert log["committed"]["preview_reused"]
        assert log["step"] == saved["first"]["step"]
        assert (
            log["opened"]["revision"]
            == log["restored"]["revision"]
            == saved["first"]["restored"]["revision"]
        )
        assert (
            log["cold"]["revision"]
            == log["committed"]["revision"]
            == saved["first"]["cold"]["revision"]
        )
        for k in ("impact", "revision"):
            assert log["preview"][k] == saved["first"]["preview"][k]
        assert log["mcp"] == api.pipe_cost(log["transport"])
        times.append([r["ms"] for r in log["transport"]])
    return times


def reuse_plan():
    cases, edits, _ = crossover()
    return {k: cases[k] for k in ("full", "reverse")}, {"reverse": edits["reverse"]}, {}


def reuse_audit(root, api):
    cases, edits, misses = reuse_plan()
    result = module_ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == 3
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values()
    )
    designs = {k: read(root / k / "package/design.json") for k in cases}
    swap_artwork(root, designs, read(root / "summary.json"))
    return dict(**result, session_ms=compare_reuse(root, api))


def reuse_study(root, api, exe, before):
    module_ranges.execute(root, api, exe, *reuse_plan(), mixed_reuse=True)
    compare_reuse(root, api, exe, before)
    return reuse_audit(root, api)
