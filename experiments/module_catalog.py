"""Catalog and module bindings, checked through the same project and branch paths."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import hardware_037
import module_trials as trials
from common_024 import enc, read, run, save


def expand(q, names):
    """Emit literal pad declarations for selected leaves of a pinned example."""
    rows = q["brief"]["instances"]
    for name in names:
        (item,) = [i for i in rows if i["id"] == name]
        module = read(
            Path("library/modules") / item["module"] / (item["requires"][1:] + ".json")
        )
        assert not any(module.get(k) for k in ("local", "instances", "holes", "test"))
        numbers = {k: p["default"] for k, p in module.get("params", {}).items()}
        numbers.update(item.get("params", {}))
        parts = []
        for p in module["parts"]:
            assert set(p) <= {"ref", "mpn", "pins", "zone", "bypass", "mux"}
            mpn = p["mpn"]
            if mpn.startswith("$"):
                mpn = numbers[mpn[1:]]
            pins = {
                str(i): "-" if net == "-" else item["bind"][net]
                for i, net in enumerate(p["pins"], 1)
            }
            copy = dict(id=name + "_" + p["ref"], mpn=mpn, bind=pins)
            if p.get("mux"):
                copy["mux"] = item["mux"]
            if "bypass" in p:
                copy["bypass"] = name + "_" + p["bypass"]
            parts.append(copy)
        pos = rows.index(item)
        rows[pos : pos + 1] = parts
    return q


def controllers():
    examples = Path("examples/composition")
    q = expand(read(examples / "controller.json"), ["cpu"])
    extra = deepcopy(q)
    rows = extra["brief"]["instances"]
    (cpu,) = [i for i in rows if "mux" in i]
    cpu["mux"].append(
        dict(kind="gpio", unit="PA0", role="input", bind=dict(IO="SENSE"))
    )
    rows.extend(
        [
            dict(
                id="J4",
                mpn="TSW-102-07-G-D",
                bind=dict(P1="PULSE", P2="GND", P3="-", P4="GND"),
                roles=dict(P1="output"),
            ),
            dict(
                id="aa",
                module="rc",
                requires="=1.0.0",
                bind=dict(IN="PULSE", OUT="SENSE", GND="GND"),
            ),
        ]
    )
    mixed = expand(read(examples / "attached.json"), ["phy", "end"])
    return dict(direct_cpu=q, direct_io=extra, mixed=mixed)


def declarations():
    def resistor(ref, start, end, mpn="CRCW080510K0FKEA"):
        return dict(
            op="add", instance=dict(id=ref, mpn=mpn, bind={"1": start, "2": end})
        )

    edits = dict(
        value=(
            "ladder",
            [dict(op="set", id="R2", param="mpn", value="CRCW080510K0FKEA")],
        ),
        gain=(
            "cascade",
            [
                dict(op="bind", id="U1", port="INB_N", net="FB"),
                resistor("R2", "OUT", "FB"),
                resistor("R3", "FB", "GND"),
            ],
        ),
        terminated=(
            "link",
            [
                dict(op="set", id="U3", param="mpn", value="THVD1450DR"),
                resistor("RT", "DPLUS", "DMINUS", "CRCW0805120RFKEA"),
            ],
        ),
    )
    inputs = {}
    for key, (parent, changes) in edits.items():
        q = read(Path("examples/composition") / f"{parent}.json")
        inputs[parent], inputs[key] = q, trials.patched(q, changes)
    inputs.update(controllers())
    return inputs, edits


def controls(inputs):
    changes = {
        "overvoltage": (
            lambda a: a[0]["roles"].update(P1="source(9V)"),
            "E_MODULE_POWER",
            "U1.8",
        ),
        "floating": (
            lambda a: a[3]["bind"].update({"2": "FLOAT"}),
            "E_MODULE_NET",
            "R1.2",
        ),
        "drivers": (lambda a: a[1]["bind"].update(OUTB="VIN"), "E_MODULE_NET", "U1.7"),
        "bypass": (lambda a: a[2].pop("bypass"), "E_MODULE_BYPASS", "U1.8"),
        "pad_alias": (lambda a: a[3]["bind"].update(A="OTHER"), "E_MODULE", "R1.A"),
        "missing": (lambda a: a[1]["bind"].pop("INB_N"), "E_MODULE", "U1.INB_N"),
        "geometry": (lambda a: a[3].update(at=[12000, 9000]), "E_MODULE", "R1.at"),
        "role": (lambda a: a[3].update(roles={"1": "output"}), "E_MODULE", "R1.1"),
        "nc": (lambda a: a[1]["bind"].update(OUTA="-"), "E_MODULE_NET", "U1.1"),
    }
    for name, (change, code, pin) in changes.items():
        q = deepcopy(inputs["cascade"])
        change(q["brief"]["instances"])
        yield name, q, code, pin


def blocked(exe, q, path, api, bpe):
    wire = []
    t = perf_counter()
    reply = run(q, path, False, exe, wire=wire)
    cost = dict(seconds=perf_counter() - t, **api.cost(wire, bpe))
    assert (
        not path.exists() and reply["status"] == "error" and not reply.get("artifacts")
    )
    return dict(reply=reply, cost=cost, input_sha256=sha256(enc(q)).hexdigest())


def guard(root, api, frozen, exe=None):
    package = root / "cascade"
    step = {
        "from": read(package / "package/receipt.json")["revision"],
        "changes": [dict(op="bind", id="U1", port="OUTA", net="V33")],
    }
    trials._reject_preview(
        package,
        step,
        root / "guard.json",
        frozen,
        api,
        exe,
        target=None,
        expected="E_MODULE_NET terminal=U1.1 net=V33",
    )


def study(root, api, exe, before=None):
    assert not root.exists() and __debug__
    inputs, edits = declarations()
    frozen = api.fingerprint(exe)
    bpe = hardware_037.tokenizer()
    plan = dict(
        catalog_edits=edits,
        frozen=frozen,
        tokenizer=bpe.name if bpe else None,
        inputs={name: sha256(enc(q)).hexdigest() for name, q in inputs.items()},
    )
    if before:
        plan["before"] = api.fingerprint(before)
        assert frozen["library_json"] == plan["before"]["library_json"]
    save(root / "freeze.json", plan)
    if before:
        failures = {
            name: blocked(before, q, root / name / "package", api, bpe)
            for name, q in inputs.items()
        }
        assert api.fingerprint(before) == plan["before"]
        save(root / "before.json", failures)
    cases = {}
    for name, q in inputs.items():
        cases[name] = trials._two_face_project(exe, root / name, q, api, bpe, frozen)
    refused = {
        k: blocked(exe, q, root / "refused" / k, api, bpe)
        for k, q, *_ in controls(inputs)
    }
    save(root / "refusals.json", refused)
    guard(root, api, frozen, exe)
    results = {}
    for key, (parent, changes) in edits.items():
        results[key] = trials.exchange(
            exe, root / parent, root / key, dict(changes=changes), bpe, api
        )
        assert api.fingerprint(exe) == frozen
    save(root / "summary.json", dict(cases=cases, frozen=frozen, edits=results))
    return audit(root, api)


def audit(root, api):
    plan, summary = (read(root / name) for name in ("freeze.json", "summary.json"))
    inputs, edits = declarations()
    frozen = plan["frozen"]
    assert summary["frozen"] == frozen
    assert inputs.keys() == summary["cases"].keys() == plan["inputs"].keys()
    assert edits.keys() == summary["edits"].keys()
    if "before" in plan:
        assert plan["before"]["library_json"] == frozen["library_json"]
        old = read(root / "before.json")
        assert old.keys() == inputs.keys()
        for name, row in old.items():
            assert (
                row["input_sha256"] == plan["inputs"][name]
                and row["reply"]["status"] == "error"
            )
    checks = trials._audit_projects(
        root,
        api,
        [(name, q, summary["cases"][name], frozen) for name, q in inputs.items()],
    )
    for key, (parent, changes) in edits.items():
        assert plan["catalog_edits"][key] == [parent, changes]
        saved = summary["edits"][key]
        log = read(root / key / "edit/session.json")
        assert log["step"]["changes"] == changes and log["parent"] == parent
        assert (
            log["committed"]["preview_reused"]
            and log["committed"]["revision"] == saved["revision"]
        )
        assert (
            log["restored"]["revision"]
            == saved["restored"]
            == summary["cases"][parent]["revision"]
        )
        assert log["preview"]["impact"] == saved["impact"] and saved["impact"]["bom"]
        assert log["cost"] == saved["cold"] and saved["mcp"] == api.pipe_cost(
            log["transport"]
        )
        assert saved["files"] == len(
            read(root / key / "edit/cold/receipt.json")["entries"]
        )
        evidence = trials.audit_edit(root / key)
        assert saved["checks"] == trials._edit_checks(evidence)
        checks[f"edit/{key}"] = saved["checks"]
    refused = read(root / "refusals.json")
    for key, q, code, pin in controls(inputs):
        row = refused.pop(key)
        assert row["input_sha256"] == sha256(enc(q)).hexdigest()
        assert (row["reply"]["code"], row["reply"]["location"]) == (code, pin), row
        assert (
            row["reply"]["status"] == "error" and not (root / "refused" / key).exists()
        )
    assert not refused
    guard(root, api, frozen)
    return checks


def _compare_tree(ref, folder):
    before = read(ref / "blocked.json")["design"]
    after = read(folder / "package/source.json")
    assert before["expanded"] == 350000
    attempts = after["candidates"]
    assert before["candidates"][:2] == attempts[:2]
    assert sum(row["expanded"] for row in attempts) == after["expanded"] <= 350000
    assert (
        attempts[-1]["tree_round"] > 0
        and not after["open"]
        and not attempts[-1]["open"]
    )
    assert after["board"] == before["board"]


def rerun(root, api, exe=None, *, routed=False):
    """Recompare the matrix, retaining one physical package per exact revision."""
    from tempfile import TemporaryDirectory

    original = Path("output/composition-modules") / (
        "bands/pins" if routed else "catalog"
    )
    source = read(original / "freeze.json")
    prior = read(original / "summary.json")["cases"]
    inputs = dict(pin_variants()) if routed else declarations()[0]
    if exe:
        assert not root.exists() and __debug__
        frozen = api.fingerprint(exe)
        assert frozen["library_json"] == source["frozen"]["library_json"]
        bpe = hardware_037.tokenizer()
        save(
            root / "freeze.json",
            dict(frozen=frozen, inputs=source["inputs"], before=source["frozen"]),
        )
        cases = {}
        with TemporaryDirectory(dir="build") as tmp:
            for name, q in inputs.items():
                ref = original / name
                trial = (
                    Path(tmp).resolve().relative_to(Path.cwd()) / name
                    if prior[name]["written"]
                    and all(x == "PASS" for x in prior[name]["checks"].values())
                    else root / name
                )
                assert read(ref / "input.json") == q
                result = trials._two_face_project(exe, trial, q, api, bpe, frozen)
                assert result["written"]
                if result["revision"] == prior[name].get("revision"):
                    assert trial != root / name
                    trials._same_files(ref / "package", trial / "package")
                    build = read(trial / "build.json")
                    # The temporary output location is intentionally not archived.
                    build["reply"].pop("next", None)
                    save(root / name / "build.json", build)
                else:
                    assert trial == root / name, f"unexpected change in {name}"
                cases[name] = result
        save(root / "summary.json", dict(frozen=frozen, cases=cases))
    plan = read(root / "freeze.json")
    summary = read(root / "summary.json")
    assert source["frozen"] == plan["before"] and summary["frozen"] == plan["frozen"]
    assert plan["inputs"] == source["inputs"]
    cases = summary["cases"]
    assert cases.keys() == inputs.keys() == plan["inputs"].keys()
    groups, same = [], []
    for name, case in cases.items():
        folder = root / name
        ref = original / name
        build = read(folder / "build.json")
        assert build["cost"] == case["cost"] and build["frozen"] == plan["frozen"]
        assert inputs[name] == read(ref / "input.json")
        assert plan["inputs"][name] == sha256(enc(inputs[name])).hexdigest()
        if routed and not prior[name]["written"]:
            assert prior[name]["open"] and case["written"]
            _compare_tree(ref, folder)
        if case["revision"] == prior[name].get("revision"):
            same.append(name)
            assert not (folder / "package").exists()
            for field in ("revision", "checks", "risk", "parts", "nets"):
                assert case[field] == prior[name][field]
            old = read(ref / "build.json")["reply"]
            for field in (
                "receipt_sha256",
                "revision",
                "board",
                "source_key",
                "independent_review",
            ):
                assert build["reply"][field] == old[field]
        else:
            groups.append((name, inputs[name], case, plan["frozen"]))
    reviewed = trials._audit_projects(root, api, groups)
    return dict(unchanged=same, changed=reviewed)


def pin_variants(*, extended=False):
    """Change only one declared GPIO group and the rectangular board size."""
    template = controllers()["direct_io"]
    pins = ("PA5", "PA11", "PB6", "PB12") if extended else ("PA1", "PA4", "PB0", "PB5")
    sizes = (
        [(56, 40), (58, 41), (66, 48)]
        if extended
        else [(64, 46), (62, 45), (60, 42), (68, 46)]
    )
    for pin in pins:
        for width, height in sizes:
            q = deepcopy(template)
            (cpu,) = [row for row in q["brief"]["instances"] if "mux" in row]
            assert cpu["mux"][-1]["bind"] == {"IO": "SENSE"}
            cpu["mux"][-1]["unit"] = pin
            q["brief"]["size_mm"] = [width, height]
            yield f"{pin}_{width}", q


def pins(root, api, exe=None, *, subset=None, extended=False):
    inputs = dict(pin_variants(extended=extended))
    if exe:
        assert not root.exists() and __debug__
        bpe = hardware_037.tokenizer()
        frozen = api.fingerprint(exe)
        if subset:
            inputs = {k: inputs[k] for k in subset}
        save(
            root / "freeze.json",
            dict(
                frozen=frozen,
                tokenizer=bpe.name if bpe else None,
                inputs={k: sha256(enc(q)).hexdigest() for k, q in inputs.items()},
            ),
        )
        cases = {
            k: trials._two_face_project(exe, root / k, q, api, bpe, frozen)
            for k, q in inputs.items()
        }
        save(root / "summary.json", dict(frozen=frozen, cases=cases))
    plan, summary = (read(root / name) for name in ("freeze.json", "summary.json"))
    assert plan["frozen"] == summary["frozen"]
    assert (
        plan["inputs"].keys() == summary["cases"].keys()
        and plan["inputs"].keys() <= inputs.keys()
    )
    return trials._audit_projects(
        root,
        api,
        [(k, inputs[k], v, plan["frozen"]) for k, v in summary["cases"].items()],
    )


def check_extension(root, api):
    """Check the frozen follow-up and bind unchanged packages to the prior summary."""
    current = pins(root, api, extended=True)
    old = root / "before"
    before, after = (read(p / "freeze.json") for p in (old, root))
    assert before["inputs"] == after["inputs"]
    assert before["frozen"]["library_json"] == after["frozen"]["library_json"]
    assert before["frozen"] == read(root.parent / "freeze.json")["before"]
    assert after["frozen"] == read(root.parent / "freeze.json")["frozen"]
    prior = read(old / "summary.json")
    assert prior["frozen"] == before["frozen"]
    inputs = dict(pin_variants(extended=True))
    assert prior["cases"].keys() == current.keys() == inputs.keys()
    failures = []
    for name, case in prior["cases"].items():
        if case["written"]:
            assert case["checks"] == current[name]
            assert (
                read(root / name / "build.json")["reply"]["revision"]
                == case["revision"]
            )
        else:
            failures.append((name, inputs[name], case, before["frozen"]))
            _compare_tree(old / name, root / name)
    return dict(before_open=trials._audit_projects(old, api, failures), after=current)
