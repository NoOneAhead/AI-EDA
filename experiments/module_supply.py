"""Project-level power graph, terminal loads and before/after CAM witnesses."""

from copy import deepcopy
from pathlib import Path

import hardware_037
import module_catalog as catalog
import module_patterns as patterns
import module_ranges as ranges
import module_readback
import module_trials as trials
from common_024 import read, save


def load(**ma):
    return dict(op="constrain", electrical=dict(rail_load_ma=ma))


def add(instance):
    return dict(op="add", instance=instance)


def bind(ident, port, net):
    return dict(op="bind", id=ident, port=port, net=net)


def inputs():
    def example(name):
        return read(Path("examples/composition") / (name + ".json"))

    cases = dict(
        sources=example("regulated"),
        filtered=example("powered-filter"),
        direct=example("controller"),
    )
    power = cases["sources"]["brief"]["instances"]
    moves = {
        "changed": ("sources", [load(V33=120, REF=8)]),
        "shunt": (
            "sources",
            [
                add(
                    dict(
                        id="Rtest",
                        mpn="CRCW08051K00FKEA",
                        bind={"1": "V33", "2": "GND"},
                    )
                )
            ],
        ),
        "single": (
            "sources",
            [
                dict(op="remove", id="reference"),
                bind("header", "Q", "V33"),
                bind("header", "P", "VIN"),
                load(V33=12),
            ],
        ),
        "precision": (
            "sources",
            [dict(op="remove", id="ldo"), bind("header", "P", "VIN"), load(REF=5)],
        ),
        "resistive": (
            "filtered",
            [dict(op="constrain", electrical=dict(load_ohm=10000.0))],
        ),
        "micro": (
            "direct",
            [
                bind("power", "VIN", "VIN"),
                dict(op="set", id="power", param="supply", value="source(5V)"),
                add(
                    dict(
                        power[1],
                        id="supply",
                        bind=dict(VCC="VCC", VIN="VIN", GND="GND"),
                    )
                ),
            ],
        ),
    }
    for name, (original, changes) in moves.items():
        cases[name] = trials.patched(cases[original], changes)
    cases["literal"] = catalog.expand(deepcopy(cases["sources"]), ["ldo", "reference"])
    low = dict(op="set", id="power", param="supply", value="source(3.3V)")
    rejects = {
        "over_reference": ("sources", [load(V33=80, REF=12)], "E_MODULE_LIMIT"),
        "over_regulator": ("sources", [load(V33=501, REF=5)], "E_MODULE_LIMIT"),
        "over_buffer": ("filtered", [load(V33=499.875)], "E_MODULE_LIMIT"),
        "input": ("sources", [load(VIN=10)], "E_MODULE_MODEL"),
        "hidden": ("filtered", [bind("J1", "P3", "GND")], "E_MODULE_MODEL"),
        "no_return": ("literal", [bind("ldo_CP", "2", "REF")], "E_MODULE_BYPASS"),
        "sense": ("literal", [bind("reference_V1", "5", "V33")], "E_MODULE_POWER"),
        "reserved": ("literal", [bind("ldo_U2", "4", "GND")], "E_MODULE_NET"),
        "missing": (
            "literal",
            [dict(op="remove", id="reference_CS")],
            "E_MODULE_BYPASS",
        ),
        "drivers": ("sources", [add(dict(power[1], id="extra"))], "E_MODULE_POWER"),
        "loop": (
            "literal",
            [bind("ldo_U2", "1", "V33"), bind("ldo_U2", "3", "V33")],
            "E_MODULE_POWER",
        ),
        "low_voltage": ("micro", [low], "E_MODULE_POWER"),
    }
    return cases, moves, rejects


def matched():
    old = ranges.inputs()[0]
    return dict(
        direct=inputs()[0]["direct"],
        **{
            k: old[k]
            for k in ("gain", "cascade", "ladder", "three", "gain_range", "three_range")
        },
    )


def study(root, api, exe, before, slit):
    ranges.execute(
        root,
        api,
        exe,
        *inputs(),
        supply_graph=True,
        before=api.fingerprint(before),
        slit=api.fingerprint(slit),
    )
    probes(root, api, exe, before, slit)
    patterns.compare(root, api, exe, before, matched())
    return audit(root, api)


def pressure():
    cases = inputs()[0]

    def four(key):
        q = deepcopy(cases[key])
        q["brief"]["layers"] = 4
        return q

    def bare(key):
        q = deepcopy(cases[key])
        del q["brief"]["electrical"]
        return q

    return {
        "slit": ("slit", bare("single"), "UNKNOWN"),
        "closed": ("frozen", bare("single"), "PASS"),
        "control4": ("frozen", four("micro"), "FAIL"),
        "source4": ("frozen", four("sources"), "E_AUTO"),
        "no_nc": ("before", bare("single"), "E_ROLE"),
        "no_reference": ("before", bare("precision"), "E_MODULE"),
        "no_load": ("before", cases["sources"], "E_MODULE_MODEL"),
    }


def probes(root, api, exe=None, before=None, slit=None):
    entries = pressure()
    plan = read(root / "freeze.json")
    assert all(
        plan[k]["library_json"] == plan["frozen"]["library_json"]
        for k in ("slit", "before")
    )
    path = root / "pressure"
    if exe:
        bpe = hardware_037.tokenizer()
        programs = dict(frozen=exe, before=before, slit=slit)
        data = {}
        for key, (ver, q, expected) in entries.items():
            binary = programs[ver]
            assert api.fingerprint(binary) == plan[ver]
            if expected.startswith("E_"):
                data[key] = catalog.blocked(binary, q, path / key, api, bpe)
            else:
                data[key] = trials._two_face_project(
                    binary, path / key, q, api, bpe, plan[ver]
                )
            assert api.fingerprint(binary) == plan[ver]
        save(path / "results.json", data)
    data = read(path / "results.json")
    assert data.keys() == entries.keys()
    complete = []
    for key, (ver, q, expected) in entries.items():
        value = data[key]
        assert value["cost"]["seconds"] < q["common"]["budget"]["time_s"]
        if expected.startswith("E_"):
            assert not (path / key).exists() and value[
                "input_sha256"
            ] == patterns.digest(q)
            assert value["reply"]["code"] == expected and not value["reply"].get(
                "artifacts"
            )
            if key == "source4":
                assert "exhausted geometric candidates" in value["reply"]["error"]
            continue
        complete.append(("pressure/" + key, q, value, plan[ver]))
        checks = value["checks"]
        assert checks["M09"] == expected
        assert all(v == "PASS" for k, v in checks.items() if k != "M09")
    checks = trials._audit_projects(root, api, complete)
    m09 = read(path / "control4" / "audit.json")["checks"]["M09"]
    assert "INNER_COPPER" in m09["failures"]
    assert read(path / "slit" / "audit.json")["checks"]["M09"]["gaps"] == [
        "SAME_NET_VOID_REVIEW"
    ]
    a, b = [read(path / k / "package/design.json") for k in ("slit", "closed")]
    assert a["board"] == b["board"] and a["schematic"] == b["schematic"]
    extra = []
    for x, y in zip(a["routes"], b["routes"], strict=True):
        old, new = x.pop("lines"), y.pop("lines")
        assert x == y and all(line in new for line in old)
        extra.extend(x["net"] for line in new if line not in old)
    assert extra == ["VIN", "VIN"]
    return checks


def mutations(root, cases):
    import carrier_physical_061 as physical

    sample = [2.5e-5, -1.25e-7, "2.5e-05", 'a"2.5e-05']
    assert physical.serialized(sample) == r'[0.000025,-1.25e-7,"2.5e-05","a\"2.5e-05"]'
    rejected = 0
    for key in (
        "literal",
        "filtered",
        "shunt",
        "precision",
        "single",
        "changed",
        "resistive",
    ):
        pkg = root / key / "package"
        d = read(pkg / "design.json")
        index = read(pkg / "receipt.json")
        t = d["source"]["transfer"]
        changes = [
            (["transfer", "eir_sha256"], "0" * 64),
            (["transfer", "rail_scope"], ""),
        ]
        if key == "literal":
            changes.extend(
                [
                    (["composition", "ir", "nc"], []),
                    (["composition", "ir", "nets", "REF", 0], "ldo_U2.NC"),
                ]
            )
        for net, row in t["rails"].items():
            changes.append((["electrical", "rail_load_ma", net], -1))
            for field, val in row.items():
                changes.append(
                    (
                        ["transfer", "rails", net, field],
                        "wrong" if isinstance(val, str) else val + 0.2,
                    )
                )
        for path, bad in changes:
            copy = deepcopy(d)
            node = copy["source"]
            for field in path[:-1]:
                node = node[field]
            node[path[-1]] = bad
            try:
                module_readback.inspect(cases[key]["brief"], copy, index)
            except AssertionError:
                rejected += 1
            else:
                raise AssertionError((key, path))
    return rejected


def structural(root):
    from math import isclose

    def extraction(key):
        return read(root / key / "package/design.json")

    def rail(key, net="V33"):
        return extraction(key)["source"]["transfer"]["rails"][net]

    for left, right in [
        ("sources", "literal"),
        ("sources", "changed"),
        ("filtered", "resistive"),
    ]:
        a, b = [extraction(k) for k in (left, right)]
        assert a.pop("source") != b.pop("source") and a == b
        ca, cb = [
            read(root / k / "package/receipt.json")["entries"] for k in (left, right)
        ]
        assert ca.keys() == cb.keys()
        assert {k for k in ca if ca[k] != cb[k]} == {
            "design.json",
            "request.json",
            "source.json",
        }
    assert (
        extraction("sources")["source"]["transfer"]
        == extraction("literal")["source"]["transfer"]
    )
    for k in ("shunt", "micro", "precision", "single"):
        impact = read(root / k / "edit/session.json")["preview"]["impact"]
        assert (
            impact["bom"]
            and not impact["routes_unchanged"]
            and "cam/BOM.csv" in impact["artifacts"]["changed"]
        )
    for parent, child, delta in (
        ("direct", "micro", 3),
        ("sources", "shunt", 1),
        ("sources", "single", -3),
        ("sources", "precision", -3),
    ):
        x, y = [extraction(k) for k in (parent, child)]
        assert len(y["board"]["parts"]) - len(x["board"]["parts"]) == delta
        assert x["schematic"] != y["schematic"]
    assert isclose(rail("shunt")["modeled_ma"] - rail("sources")["modeled_ma"], 3.3)
    assert isclose(
        rail("resistive")["amp_draw_ma"], 10 * rail("filtered")["amp_draw_ma"]
    )
    assert isclose(
        rail("filtered")["modeled_ma"], 5.12 + rail("filtered")["amp_draw_ma"]
    )
    assert rail("changed", "REF")["loss_mw"] > rail("sources", "REF")["loss_mw"]


def audit(root, api):
    assert __debug__ and read(root / "freeze.json")["supply_graph"]
    cases, edits, misses = inputs()
    result = ranges.verify(root, api, cases, edits, misses)
    assert all(set(checks.values()) == {"PASS"} for checks in result["checks"].values())
    structural(root)
    sense = read(root / "refused/sense-direct.json")["reply"]
    assert sense["tie"] == dict(
        terminals=["reference_V1.OUT_S", "reference_V1.OUT_F"], nets=["V33", "REF"]
    )
    assert sense["location"] == "reference_V1.OUT_S"
    groups = patterns.check_comparison(root, matched())
    for name in groups["before"]:
        assert groups["before"][name]["board"] == groups["frozen"][name]["board"], name
    return dict(result, tampered=mutations(root, cases), pressure=probes(root, api))
