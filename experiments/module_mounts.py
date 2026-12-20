"""Exercise the existing mechanical module alongside several electrical topologies."""

from pathlib import Path

import module_ranges as ranges
import module_trials as trials
from common_024 import read


def plan():
    def add(index, x, y):
        instance = dict(
            id=f"fix{index}", module="mount", requires="=1.0.0",
            bind={}, params=dict(x=x, y=y),
        )
        return dict(op="add", instance=instance)

    def populate(example, count):
        q = read(Path("examples/composition") / (example + ".json"))
        w, h = [int(n*1000) - 4000 for n in q["brief"]["size_mm"]]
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
    edits["unmounted"] = ("controller", [dict(op="remove", id=f"fix{i}") for i in range(2)])
    for key, (parent, changes) in edits.items():
        cases[key] = trials.patched(cases[parent], changes)
    misses = {
        "overlap": ("link", [add(4, 4700, 4400)], "E_MODULE_MOUNT"),
        "edge": ("passive", [shift(0, 3000)], "E_MODULE_MOUNT"),
        "resize": ("regulated", [dict(op="constrain", size_mm=[50, 38])], "E_MODULE_MOUNT"),
    }
    return cases, edits, misses


def mutations(root, cases):
    import module_readback
    import readback_034 as rb
    from copy import deepcopy

    parent = root / "planes" / "package"
    live = read(parent / "design.json")
    brief = cases["planes"]["brief"]
    module_readback.declarations(brief, live)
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
            module_readback.declarations(brief, damaged)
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
    assert all(len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values())
    freeze = read(root / "freeze.json")
    prior = read(root / "before.json")
    assert set(prior) == cases.keys() - {"unmounted"}
    assert freeze["before"]["executable"] != freeze["frozen"]["executable"]
    assert freeze["before"]["library_json"] == freeze["frozen"]["library_json"]
    reports = read(root / "summary.json")
    counts = {}
    for name, q in cases.items():
        d = read(root / name / "package/design.json")
        expected = [
            [[i["params"]["x"], i["params"]["y"]], 3200]
            for i in q["brief"]["instances"] if i.get("module") == "mount"
        ]
        assert d["board"]["npth"] == expected
        counts[name] = len(expected)
        cam = root / name / "package/cam"
        files = list(cam.glob("NPTH*.drl"))
        if expected:
            assert files == [cam / f'NPTH_L1-L{q["brief"]["layers"]}.drl']
            rej = read(root / name / "independent.json")["fabrication"]["rejected"]
            assert rej["missing_mount"].startswith("E_NPTH_CAM")
            assert rej["plated_mount"].startswith("E_NPTH_PLATING")
            old = prior[name]
            assert old["input_sha256"] == freeze["inputs"][name]
            assert old["reply"]["error"] == "E_HDI populated module assembly without fixed holes"
            assert not old["reply"].get("artifacts")
        else:
            assert not files
    for name, (parent, _) in edits.items():
        a, b = [read(root / k / "package/design.json") for k in (parent, name)]
        impact = reports["edits"][name]["impact"]
        assert not impact["nets"] and not impact["bom"]
        assert a["schematic"] == b["schematic"]
        key = "layers" if name == "planes" else "npth"
        assert set(impact["board"]) == {key}
        if key == "npth":
            assert impact["board"][key] == dict(before=a["board"][key], after=b["board"][key])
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
        for k, q in cases.items() if k != "unmounted"
    }
    assert api.fingerprint(prior) == baseline
    ranges.execute(root, api, exe, cases, edits, misses, mounts=True, before=baseline)
    save(root / "before.json", before)
    return audit(root, api)
