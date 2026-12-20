"""Exercise the existing mechanical module alongside several electrical topologies."""

from pathlib import Path

import module_ranges as ranges
import module_trials as trials
from common_024 import read


def plan():
    def add(index, x, y):
        instance = dict(
            id=f"fix{index}",
            module="mount",
            requires="=1.0.0",
            bind={},
            params=dict(x=x, y=y),
        )
        return dict(op="add", instance=instance)

    def populate(example, count):
        q = read(Path("examples/composition") / (example + ".json"))
        w, h = [int(n * 1000) - 4000 for n in q["brief"]["size_mm"]]
        sites = [(4000, 4000), (w, h), (4000, h), (w, 4000)]
        return [add(i, *p) for i, p in enumerate(sites[:count])], q

    def shift(index, value):
        return dict(op="set", id=f"fix{index}", param="x", value=value)

    cases = {}
    edits = {}
    for example in ("passive", "link", "regulated", "buffer", "controller"):
        holes, base = populate(example, 4)
        changes = holes if example == "buffer" else holes[:2]
        cases[example] = trials.patched(base, changes)
        if example in ("passive", "link"):
            edits[example + "_four"] = (example, holes[2:])
    edits["moved"] = ("passive", [shift(0, 7000)])
    edits["planes"] = ("regulated", [dict(op="constrain", layers=4)])
    edits["unmounted"] = (
        "controller",
        [dict(op="remove", id=f"fix{i}") for i in range(2)],
    )
    for key, (parent, changes) in edits.items():
        cases[key] = trials.patched(cases[parent], changes)
    misses = {
        "overlap": ("link", [add(4, 4700, 4400)], "E_MODULE_MOUNT"),
        "edge": ("passive", [shift(0, 3000)], "E_MODULE_MOUNT"),
        "resize": (
            "regulated",
            [dict(op="constrain", size_mm=[50, 38])],
            "E_MODULE_MOUNT",
        ),
    }
    return cases, edits, misses


def drills(q):
    return [
        [[i["params"]["x"], i["params"]["y"]], 3200]
        for i in q["brief"]["instances"]
        if i.get("module") == "mount"
    ]


def check_drills(root, name, d, q):
    expected = drills(q)
    assert d["board"]["npth"] == expected
    cam = root / name / "package/cam"
    files = list(cam.glob("NPTH*.drl"))
    if expected:
        assert files == [cam / f"NPTH_L1-L{q['brief']['layers']}.drl"]
        rej = read(root / name / "independent.json")["fabrication"]["rejected"]
        assert rej["missing_mount"].startswith("E_NPTH_CAM")
        assert rej["plated_mount"].startswith("E_NPTH_PLATING")
    else:
        assert not files
    return len(expected)


def mutations(root, cases, key="planes"):
    import module_readback
    import readback_034 as rb
    from copy import deepcopy

    parent = root / key / "package"
    live = read(parent / "design.json")
    brief = cases[key]["brief"]

    def inspect(d):
        if key == "planes":
            module_readback.declarations(brief, d)
        else:
            import module_tree

            ir = d["source"]["composition"]["ir"]
            list(
                module_tree.leaves(
                    brief, ir, True, set(), module_readback._catalog_part
                )
            )
            module_readback.board_mounts(ir, d["board"])

    inspect(live)
    faults = (
        (("source", "composition", "ir", "holes", 0, "type"), "PTH"),
        (("source", "composition", "ir", "holes", 0, "at", 0), 4200),
        (("board", "npth", 0, 1), 3100),
        (("board", "npth", 0, 0, 0), 4010),
        (("board", "rules", "npth_clearance_um"), 1899),
        (("board", "rules", "no_body", 1, 0), 2),
    )
    for path, value in faults:
        damaged = deepcopy(live)
        obj = damaged
        for k in path[:-1]:
            obj = obj[k]
        assert obj[path[-1]] != value
        obj[path[-1]] = value
        try:
            inspect(damaged)
        except AssertionError:
            continue
        raise AssertionError(("accepted mechanical mismatch", path))
    spec = read(parent / "cam/process.json")
    assert rb.npth_clearance(live["board"], spec) == 1900
    spec["npth_clearance_um"] -= 1
    try:
        rb.npth_clearance(live["board"], spec)
    except ValueError as err:
        assert str(err).startswith("E_NPTH_BIND")
        return len(faults) + 1
    raise AssertionError("unbound CAM clearance")


def audit(root, api):
    cases, edits, misses = plan()
    result = ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values()
    )
    freeze = read(root / "freeze.json")
    prior = read(root / "before.json")
    assert set(prior) == cases.keys() - {"unmounted"}
    assert freeze["before"]["executable"] != freeze["frozen"]["executable"]
    assert freeze["before"]["library_json"] == freeze["frozen"]["library_json"]
    reports = read(root / "summary.json")
    counts = {}
    for name, q in cases.items():
        d = read(root / name / "package/design.json")
        counts[name] = check_drills(root, name, d, q)
        if counts[name]:
            old = prior[name]
            assert old["input_sha256"] == freeze["inputs"][name]
            assert (
                old["reply"]["error"]
                == "E_HDI populated module assembly without fixed holes"
            )
            assert not old["reply"].get("artifacts")
    for name, (parent, _) in edits.items():
        a, b = [read(root / k / "package/design.json") for k in (parent, name)]
        impact = reports["edits"][name]["impact"]
        assert not impact["nets"] and not impact["bom"]
        assert a["schematic"] == b["schematic"]
        key = "layers" if name == "planes" else "npth"
        assert set(impact["board"]) == {key}
        if key == "npth":
            assert impact["board"][key] == dict(
                before=a["board"][key], after=b["board"][key]
            )
    return dict(**result, drills=counts, mutations=mutations(root, cases))


def study(root, api, exe, prior):
    import hardware_037
    import module_catalog
    from common_024 import save

    cases, edits, misses = plan()
    assert __debug__ and not root.exists()
    baseline = api.fingerprint(prior)
    bpe = hardware_037.tokenizer()
    before = {
        k: module_catalog.blocked(prior, q, root / "baseline" / k, api, bpe)
        for k, q in cases.items()
        if k != "unmounted"
    }
    assert api.fingerprint(prior) == baseline
    ranges.execute(root, api, exe, cases, edits, misses, mounts=True, before=baseline)
    save(root / "before.json", before)
    return audit(root, api)


def capture_plan():
    base = Path("output/composition-modules/acquisition")

    def pair(q):
        w, h = (round(length * 1000) for length in q["brief"]["size_mm"])
        return [
            dict(
                op="add",
                instance=dict(
                    id=f"fix{i}",
                    module="mount",
                    requires="=1.0.0",
                    bind={},
                    params=dict(x=x, y=y),
                ),
            )
            for i, (x, y) in enumerate(
                [(4000, 4000), (w - 4000, h - 4000), (4000, h - 4000), (w - 4000, 4000)]
            )
        ]

    originals = dict(
        standard=read(Path("examples/composition/request.json")),
        light=read(base / "load10/input.json"),
        plane=read(base / "can/input.json"),
    )
    cases = {k: trials.patched(q, pair(q)[:2]) for k, q in originals.items()}
    cases["plane"] = trials.patched(cases["plane"], [dict(op="constrain", layers=4)])
    edits = {
        "standard_four": ("standard", pair(cases["standard"])[2:]),
        "light_four": ("light", pair(cases["light"])[2:]),
        "thicker": ("plane", [dict(op="constrain", copper_um=[70, 35, 35, 70])]),
    }
    for key, (parent, changes) in edits.items():
        cases[key] = trials.patched(cases[parent], changes)
    controls = {
        "edge": (
            "light",
            [dict(op="set", id="fix1", param="x", value=85000)],
            "E_MODULE_MOUNT",
        ),
        "shrink": ("plane", [dict(op="constrain", size_mm=[88, 50])], "E_MODULE_MOUNT"),
    }
    blocked = dict(
        nohole=originals["plane"],
        base=trials.patched(originals["plane"], pair(originals["plane"])[:2]),
    )
    width = round(originals["plane"]["brief"]["size_mm"][0] * 1000)
    blocked["move"] = trials.patched(
        blocked["base"],
        [
            dict(op="set", id=f"fix{i}", param="x", value=x)
            for i, x in enumerate([8500, width - 8500])
        ],
    )
    blocked["thick"] = trials.patched(
        blocked["base"], [dict(op="constrain", copper_um=[70, 70])]
    )
    quad = read(base / "quad10/input.json")
    blocked["quad"] = trials.patched(quad, pair(quad)[:2])
    return cases, edits, controls, blocked


def foil(root, api, exe=None):
    import hardware_037
    from hashlib import sha256
    from math import isclose
    from common_024 import enc, save

    f = root / "base"
    r = read(f / "reply.json")
    d = r["design"]
    reviewed = r["review"]["candidate"]
    assert r["open"] == [] and r["holds"] == ["power_or_thermal"]
    board = reviewed["board"]
    assert board["copper"] == [35, 35]
    rows = []
    for i, case in enumerate(d["mixed_cases"]["cases"]):
        q = dict(
            op="rail_audit",
            board=board,
            routes=reviewed["routes"],
            conditions=case["conditions"],
            foil_sensitivity_um=[70, 105],
        )
        digest = sha256(enc(q)).hexdigest()
        path = f / f"foil-{i}.json"
        if exe:
            reply, cost = api.measure(exe, q, None, hardware_037.tokenizer())
            save(path, dict(request_sha256=digest, reply=reply, cost=cost))
        record = read(path)
        assert record["request_sha256"] == digest
        solved = record["reply"]
        reference = r["review"]["power"]["cases"][i]["solved"]
        assert solved["board"] == reference["board"] and solved["converged"]
        assert isclose(solved["max_rise_k"], reference["max_rise_k"], abs_tol=1e-5)
        pressure = solved["foil_sensitivity"]
        assert not pressure["qualified"] and pressure["manufacturing"] == "UNKNOWN"
        row = [solved["max_rise_k"]]
        for t, x in zip([70, 105], pressure["rows"], strict=True):
            assert x["foil_um"] == t and x["converged"] and abs(x["balance_w"]) < 1e-6
            assert x["core_um"] + 2 * t == sum(board["copper"] + board["dielectric"])
            row.append(x["max_rise_k"])
        rows.append(row)
    return rows


def check_blocked(root, api, blocked, exe=None):
    import hardware_037
    from common_024 import save

    figures = {}
    first = None
    for k, q in blocked.items():
        base = root / k
        if exe:
            save(base / "input.json", q)
            reply, cost = api.measure(
                exe, dict(q, detail=True), base / "package", hardware_037.tokenizer()
            )
            save(base / "reply.json", reply)
            save(base / "cost.json", cost)
        r = read(base / "reply.json")
        assert read(base / "input.json") == q and not (base / "package").exists()
        assert not r["ok"] and not r["written"] and not r["artifacts"]
        assert r["independent_review"] == "UNKNOWN" and r["risk"] == "design_blocked"
        assert not (r["qualified"] or r["production"] or r["measured"])
        deck = r["design"]["request"]["board"]
        assert deck.get("npth", []) == drills(q)
        if k == "quad":
            sol = r["design"]["solution"]
            assert sol["status"] == "unplaced" and sol["history"]
            assert all(
                row["stage"] == "placement" and row["error"].startswith("E_AUTO AJ1 ")
                for row in sol["history"]
            )
            figures[k] = len(sol["history"])
        elif k == "thick":
            assert deck["copper"] == [70, 70]
            assert (
                r["open"] == ["CTX", "NRST", "VCC"]
                and r["power"]["status"] == "input_open"
            )
            assert r["power"]["max_rise_k"] is None
            figures[k] = r["open"]
        else:
            selected = r["review"]["candidate"]
            assert selected["board"]["npth"] == drills(q)
            if first is None:
                first = selected["routes"]
            assert selected["routes"] == first and not r["open"]
            assert r["holds"] == ["power_or_thermal"] and not r["power"]["ok"]
            assert r["power"]["cases"] == len(r["review"]["power"]["cases"]) == 4
            figures[k] = r["power"]["max_rise_k"]
            assert figures[k] == figures["nohole"] > 30
    points = foil(root, api, exe)
    peaks = [max(row) for row in zip(*points, strict=True)]
    assert len(points) == 4 and peaks[0] > peaks[1] > peaks[2] > 30
    return dict(**figures, fixed_copper=peaks)


def capture_audit(root, api):
    cases, edits, misses, blocked = capture_plan()
    result = ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values()
    )
    freeze = read(root / "freeze.json")
    prior = read(root / "before.json")
    assert freeze["before"]["executable"] != freeze["frozen"]["executable"]
    assert freeze["before"]["library_json"] == freeze["frozen"]["library_json"]
    assert prior.keys() == cases.keys()
    records = read(root / "summary.json")
    designs = {}
    peaks = {}
    for name, q in cases.items():
        old = prior[name]
        assert old["input_sha256"] == freeze["inputs"][name]
        assert old["reply"]["error"] == "E_HDI unbound physical module" and not old[
            "reply"
        ].get("artifacts")
        package = root / name / "package"
        d = designs[name] = read(package / "design.json")
        check_drills(root, name, d, q)
        assert not d["open"] and d["holds"] and not d["production"]
        r = read(package / "receipt.json")
        assert (
            r["engine"] == "mixed_capture"
            and r["power"]["ok"]
            and r["power"]["cases"] == 4
        )
        peaks[name] = r["power"]["max_rise_k"]
        assert peaks[name] <= 30
    for key, (parent, _) in edits.items():
        x, y = designs[parent], designs[key]
        impact = records["edits"][key]["impact"]
        assert (
            x["schematic"] == y["schematic"]
            and not impact["bom"]
            and not impact["nets"]
        )
        holes = key != "thicker"
        assert set(impact["board"]) == ({"npth"} if holes else {"copper_um"})
        assert (x["routes"] == y["routes"]) == impact["routes_unchanged"] == holes
    assert peaks["thicker"] < peaks["plane"]
    return dict(
        **result,
        peaks=peaks,
        controls=check_blocked(root / "blocked", api, blocked),
        mutations=mutations(root, cases, "plane"),
    )


def capture_study(root, api, exe, prior):
    import hardware_037
    import module_catalog
    from common_024 import save

    cases, edits, misses, blocked = capture_plan()
    assert __debug__ and not root.exists()
    baseline = api.fingerprint(prior)
    bpe = hardware_037.tokenizer()
    before = {
        k: module_catalog.blocked(prior, q, root / "baseline" / k, api, bpe)
        for k, q in cases.items()
    }
    assert api.fingerprint(prior) == baseline
    ranges.execute(
        root, api, exe, cases, edits, misses, capture_mounts=True, before=baseline
    )
    save(root / "before.json", before)
    check_blocked(root / "blocked", api, blocked, exe)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return capture_audit(root, api)
