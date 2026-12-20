"""Catalog and module bindings, checked through the same project and branch paths."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import hardware_037
import module_trials as trials
from common_024 import enc, read, run, save, sha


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


def resistor(ref, start, end, mpn="CRCW080510K0FKEA"):
    return dict(
        op="add", instance=dict(id=ref, mpn=mpn, bind={"1": start, "2": end})
    )


def declarations():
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


def measured():
    """Reuse the two catalog pairs and add a fully modular filter cascade."""
    inputs, edits = declarations()
    inputs = {k: inputs[k] for k in ("ladder", "value", "cascade", "gain")}
    del edits["terminated"]
    second = deepcopy(inputs["ladder"])

    def section(name, a, b):
        return dict(
            id=name, module="rc", requires="=1.0.0", bind=dict(IN=a, OUT=b, GND="GND")
        )

    head = section("fast", "IN", "NODE")
    head["params"] = dict(resistor="CRCW08051K00FKEA")
    second["brief"]["instances"][1:] = [head, section("slow", "NODE", "OUT")]
    second["brief"]["size_mm"] = [38, 24]
    inputs["two"] = second
    edits["three"] = (
        "two",
        [
            dict(op="bind", id="slow", port="OUT", net="LINK"),
            dict(op="add", instance=section("last", "LINK", "OUT")),
        ],
    )
    inputs["three"] = trials.patched(second, edits["three"][1])
    edits["tune"] = (
        "three",
        [dict(op="set", id="slow", param="resistor", value="CRCW08051K00FKEA")],
    )
    inputs["tune"] = trials.patched(inputs["three"], edits["tune"][1])
    for keys, stimulus, dc, bounds in [
        (("ladder", "value"), "IN", [0.18, 0.30], [[-15, -10], [-16, -10], [-27, -18]]),
        (
            ("cascade", "gain"),
            "VIN",
            [0.95, 2.05],
            [[-0.1, 6.1], [-0.5, 6], [-10, -3.5]],
        ),
        (
            ("two", "three", "tune"),
            "IN",
            [0.8, 0.95],
            [[-2, -0.8], [-7.1, -2], [-36, -18]],
        ),
    ]:
        for k in keys:
            inputs[k]["brief"]["electrical"] = dict(
                input=stimulus,
                output="OUT",
                bias_v=1.0,
                source_ohm=50,
                load_ohm=100000,
                dc_v=dc,
                ac=[
                    dict(hz=f, gain_db=b)
                    for f, b in zip((100, 1000, 10000), bounds, strict=True)
                ],
            )
    return inputs, edits


def electrical_controls(inputs):
    for name, case, key, value, code, target in [
        ("dc", "value", "dc_v", [0.25, 0.32], "E_MODULE_LIMIT", "OUT"),
        (
            "gain",
            "ladder",
            "ac",
            [dict(hz=10000, gain_db=[-27, -25])],
            "E_MODULE_LIMIT",
            "OUT",
        ),
        ("load", "two", "load_ohm", 100, "E_MODULE_LIMIT", "OUT"),
        ("port", "ladder", "output", "MID", "E_MODULE_MODEL", "MID"),
        ("injection", "cascade", "parts", [], "E_MODULE_MODEL", None),
        ("rail", "cascade", "input", "V33", "E_MODULE_MODEL", "J1.3"),
    ]:
        q = deepcopy(inputs[case])
        q["brief"]["electrical"][key] = value
        yield name, q, code, target
    q = deepcopy(inputs["cascade"])
    q["brief"]["instances"][0]["roles"]["P1"] = "source(5V)"
    yield "supply", q, "E_MODULE_MODEL", "U1"
    q = deepcopy(inputs["ladder"])
    q["brief"]["electrical"]["bias_v"] = 200
    yield "overload", q, "E_MODULE_LIMIT", "C1"
    q = read(Path("examples/composition/link.json"))
    q["brief"]["instances"].pop()
    q["brief"]["electrical"] = dict(
        inputs["ladder"]["brief"]["electrical"], input="SEND", output="RECV"
    )
    yield "missing", q, "E_MODULE_MODEL", "U3"


def reject_transfer(root, api, frozen, exe=None):
    package = root / "ladder"
    step = {
        "from": read(package / "package/receipt.json")["revision"],
        "changes": [dict(op="set", id="R3", param="mpn", value="CRCW08051K00FKEA")],
    }
    trials._reject_preview(
        package,
        step,
        root / "guard.json",
        frozen,
        api,
        exe,
        target=None,
        expected="E_MODULE_LIMIT net=OUT dc_v=",
    )


def study(root, api, exe, before=None, *, transfer=False):
    assert not root.exists() and __debug__
    inputs, edits = measured() if transfer else declarations()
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
        for k, q, *_ in (electrical_controls if transfer else controls)(inputs)
    }
    save(root / "refusals.json", refused)
    (reject_transfer if transfer else guard)(root, api, frozen, exe)
    results = {}
    for key, (parent, changes) in edits.items():
        results[key] = trials.exchange(
            exe, root / parent, root / key, dict(changes=changes), bpe, api
        )
        assert api.fingerprint(exe) == frozen
    save(root / "summary.json", dict(cases=cases, frozen=frozen, edits=results))
    if transfer:
        without_fixture(root, api, exe)
    return audit(root, api)


def verify_measurements(root, inputs, edits):
    import module_readback

    from math import isclose

    brief = {}
    for k, q in inputs.items():
        folder = root / k
        live = read(folder / "package/design.json")
        source = live["source"]
        result = source["transfer"]
        wire = read(folder / "build.json")["reply"]
        brief[k] = {
            field: result[field]
            for field in ("status", "output", "outputs", "fixture_solves", "drives", "dc_v", "ac", "rails", "dc_p70")
            if field in result
        }
        brief[k]["rating_conflicts"] = len(result["rating_conflicts"])
        if "series_feeds" in result:
            brief[k]["series_feeds"] = {
                name: {field: row[field] for field in ("input_range_v", "loss_w")}
                for name, row in result["series_feeds"].items()
            }
        if "corners" in result:
            c = result["corners"]
            ext = {"vertices": c["vertices"]}
            if "interval" in c:
                ext["dc_interval"] = True
            for net, row in c.get("outputs", {None: c}).items():
                span = {field: row[field] for field in ("dc_v", "gain_db")}
                if "interval" in c:
                    ac = c["interval"]["ac"]
                    reports = ac[net] if net is not None else ac
                    span["interval_gain_db"] = [point["gain_db"] for point in reports]
                if net is None:
                    ext.update(span)
                else:
                    ext.setdefault("outputs", {})[net] = span
            brief[k]["corners"] = ext
        assert wire["transfer"] == brief[k]
        index = read(folder / "package/receipt.json")
        independent = read(folder / "independent.json")["readback"]["modules"][
            "transfer"
        ]
        checked = module_readback.inspect(q["brief"], live, index)["transfer"]
        assert (
            checked["eir_sha256"] == independent["eir_sha256"] == result["eir_sha256"]
        )
        assert checked["status"] == independent["status"] == "conditional"
        assert independent["rating_conflicts"] == checked["rating_conflicts"]
        assert independent.get("corners") == checked.get("corners")
        assert independent.get("outputs") == checked.get("outputs")
        assert independent.get("drives") == checked.get("drives")
        assert independent.get("nominal_dc_w", {}).keys() == checked.get("nominal_dc_w", {}).keys()
        for ref, row in checked.get("nominal_dc_w", {}).items():
            for field, value in row.items():
                assert isclose(value, independent["nominal_dc_w"][ref][field],
                               rel_tol=1e-8, abs_tol=1e-12)
        if "series_feeds" in checked or "series_feeds" in independent:
            from module_feeds import confirm

            confirm(independent["series_feeds"], checked["series_feeds"])
        if "rails" in checked:
            from module_transfer import compare_rails

            compare_rails(independent["rails"], checked["rails"])
        assert ("dc_v" in independent) == ("dc_v" in checked)
        if "dc_v" in checked:
            assert isclose(independent["dc_v"], checked["dc_v"], abs_tol=1e-9)
        for measured, archived in zip(
            checked.get("ac", []), independent.get("ac", []), strict=True
        ):
            for field in ("hz", "gain_db", "phase_deg"):
                assert isclose(measured[field], archived[field], abs_tol=1e-7)
        if k in ("ladder", "cascade", "three"):
            # Exercise the independent circuit oracle directly. Keep the
            # physical board and all pad assignments untouched.
            for path, bad in [
                (["electrical", "load_ohm"], 1.0),
                (["transfer", "eir_sha256"], "0" * 64),
                (["transfer", "dc_v"], 1.25),
                (["transfer", "ac", 0, "gain_db"], 30.0),
                (["transfer", "ac", 1, "phase_deg"], 93.0),
                (
                    ["transfer", "devices", next(iter(result["devices"])), "model"],
                    "1" * 64,
                ),
            ]:
                d = deepcopy(live)
                obj = d["source"]
                for p in path[:-1]:
                    obj = obj[p]
                obj[path[-1]] = bad
                try:
                    module_readback.inspect(q["brief"], d, index)
                except AssertionError:
                    continue
                raise AssertionError((k, path))
    for k, (parent, _) in edits.items():
        log = read(root / k / "edit/session.json")
        assert log["preview"]["impact"]["transfer"] == dict(
            before=brief[parent], after=brief[k]
        )
        if brief[k] == brief[parent]:
            impact = log["preview"]["impact"]
            if "electrical" in impact:
                assert set(impact["electrical"]) == {"rail_screen"}
            elif impact["nets"] and any(c["op"]=="bind" for c in edits[k][1]):
                # Exchanging equivalent amplifier channels keeps the transfer
                # while changing the terminal partition on the physical board.
                a=read(root/parent/"package/design.json")["schematic"]["nets"]
                b=read(root/k/"package/design.json")["schematic"]["nets"]
                assert a!=b and impact["nets"]==sorted(n for n in a.keys()|b.keys() if a.get(n)!=b.get(n))
            else:
                assert impact.get("board") or impact["access"]
        for field in ["opened", "restored"]:
            assert log[field]["transfer"] == brief[parent]
        for field in ["committed", "cold", "preview"]:
            assert log[field]["transfer"] == brief[k]
    return brief


def without_fixture(root, api, exe=None):
    """Record the cost of the same designs with no electrical request."""
    from tempfile import TemporaryDirectory

    plan = read(root / "freeze.json")
    cases, _ = measured()
    for q in cases.values():
        del q["brief"]["electrical"]
    if exe:
        assert api.fingerprint(exe) == plan["frozen"]
        bpe = hardware_037.tokenizer()
        results = {}
        with TemporaryDirectory(dir="build") as tmp:
            for name, q in cases.items():
                folder = Path(tmp).resolve().relative_to(Path.cwd()) / name
                info = trials._two_face_project(
                    exe, folder, q, api, bpe, plan["frozen"]
                )
                build = read(folder / "build.json")
                assert (
                    build["frozen"] == plan["frozen"] and build["cost"] == info["cost"]
                )
                assert (
                    q == read(folder / "input.json")
                    and "transfer" not in build["reply"]
                )
                results[name] = dict(
                    info=info, receipt=read(folder / "package/receipt.json")
                )
        assert api.fingerprint(exe) == plan["frozen"]
        save(root / "without.json", dict(frozen=plan["frozen"], cases=results))
    control = read(root / "without.json")
    assert (
        control["frozen"] == plan["frozen"] and control["cases"].keys() == cases.keys()
    )
    for name, row in control["cases"].items():
        before = row["receipt"]
        after = read(root / name / "package/receipt.json")
        assert (
            row["info"]["revision"]
            == before["revision"]
            == trials.revision(before["entries"])
        )
        assert before["execution"] == dict(
            cases[name], books=after["execution"]["books"]
        )
        assert after["board"] == before["board"]
        assert before["entries"].keys() == after["entries"].keys()
        assert {
            k for k, v in before["entries"].items() if after["entries"][k] != v
        } == {"design.json", "source.json", "request.json"}


def load_only(root, parent, key, changes, impact):
    """A scalar load can change copper without changing the BOM or netlist."""
    if len(changes) != 1 or changes[0].get("param") != "external_ma":
        return False
    (patch,) = changes
    assert patch["op"] == "set" and not impact["nets"] and not impact["bom"]
    q = read(root / parent / "input.json")
    assert trials.patched(q, changes) == read(root / key / "input.json")
    values = []
    for label, name in (("before", parent), ("after", key)):
        folder = root / name
        brief = read(folder / "input.json")["brief"]
        (part,) = [m for m in brief["instances"] if m["id"] == patch["id"]]
        value = part["params"]["external_ma"]
        assert (
            value
            == read(folder / "package/design.json")["source"]["digital"]["external_ma"]
        )
        check = impact["screen"][label]
        assert (
            check["power_ok"]
            and check["thermal_sensitivity"]
            == read(folder / "build.json")["reply"]["thermal_sensitivity"]
        )
        values.append(value)
    return values[0] != values[1] == patch["value"]


def check_edits(root, api, summary, plan, edits, checks, *, allow_constraints=False):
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
        assert log["preview"]["impact"] == saved["impact"]
        assert saved["impact"]["bom"] or (
            allow_constraints
            and (
                any(saved["impact"].get(k) for k in ("electrical", "board", "access"))
                or saved["impact"]["nets"] and any(c["op"] == "bind" for c in changes)
                or load_only(root, parent, key, changes, saved["impact"])
            )
        )
        assert log["cost"] == saved["cold"] and saved["mcp"] == api.pipe_cost(
            log["transport"]
        )
        assert saved["files"] == len(
            read(root / key / "edit/cold/receipt.json")["entries"]
        )
        evidence = trials.audit_edit(root / key)
        assert saved["checks"] == trials._edit_checks(evidence)
        checks[f"edit/{key}"] = saved["checks"]


def audit(root, api):
    plan, summary = (read(root / name) for name in ("freeze.json", "summary.json"))
    transfer = "electrical" in read(root / "ladder/input.json")["brief"]
    inputs, edits = measured() if transfer else declarations()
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
    check_edits(root, api, summary, plan, edits, checks)
    refused = read(root / "refusals.json")
    for key, q, code, pin in (electrical_controls if transfer else controls)(inputs):
        row = refused.pop(key)
        assert row["input_sha256"] == sha256(enc(q)).hexdigest()
        assert (row["reply"]["code"], row["reply"]["location"]) == (code, pin), row
        assert (
            row["reply"]["status"] == "error" and not (root / "refused" / key).exists()
        )
    assert not refused
    (reject_transfer if transfer else guard)(root, api, frozen)
    if transfer:
        verify_measurements(root, inputs, edits)
        without_fixture(root, api)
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


def pad_plan():
    """Wire catalog devices using the other legal spelling of a physical terminal."""
    inputs, _ = measured()
    cases = {k: inputs[k] for k in ("ladder", "cascade", "gain")}
    edits = {}

    def edit(name, parent, *changes):
        cases[name] = trials.patched(cases[parent], changes)
        edits[name] = parent, list(changes)

    def bind(ref, port, net):
        return dict(op="bind", id=ref, port=port, net=net)

    move = bind("C1", "A", "OUT")
    resistor = dict(op="set", id="R2", param="mpn", value="ERA6AEB472V")
    edit("output", "ladder", move, resistor)
    for parent in ("cascade", "gain"):
        parts = cases[parent]["brief"]["instances"]
        pins = next(x["bind"] for x in parts if x["id"] == "U1")
        ports = {
            str(i): pins[p]
            for i, p in [
                (1, "OUTB"),
                (2, "INB_N"),
                (3, "INB_P"),
                (5, "INA_P"),
                (6, "INA_N"),
                (7, "OUTA"),
            ]
        }
        edit(parent + "_ba", parent, dict(op="bind", id="U1", ports=ports))
    misses = {
        "response": ("ladder", [move], "E_MODULE_LIMIT"),
        "unknown": ("ladder", [bind("C1", "03", "OUT")], "E_MODULE"),
        "drivers": ("cascade", [bind("U1", "1", "VIN")], "E_MODULE_MODEL"),
    }
    return cases, edits, misses


def long_form(cases, edits):
    """Spell exactly the same changes using the keys stored in the original input."""
    changes = {}
    for name, (parent, _) in edits.items():
        q = cases[parent]
        bundle = []
        for before, after in zip(
            q["brief"]["instances"], cases[name]["brief"]["instances"], strict=True
        ):
            assert (
                before["id"] == after["id"]
                and before["bind"].keys() == after["bind"].keys()
            )
            for key, value in after["bind"].items():
                if before["bind"][key] != value:
                    bundle.append(dict(op="bind", id=before["id"], port=key, net=value))
            if before.get("mpn") != after.get("mpn"):
                bundle.append(
                    dict(op="set", id=before["id"], param="mpn", value=after["mpn"])
                )
        # Keep the order of a reroute followed by the part replacement.
        bundle.sort(key=lambda c: c["op"] != "bind")
        assert trials.patched(q, bundle) == cases[name]
        changes[name] = (parent, bundle)
    return changes


def compare_pads(root, api, cases, edits, exe=None):
    from math import isclose
    import module_review_cost as review
    import module_confirm as confirm

    plan = read(root / "freeze.json")
    bpe = hardware_037.tokenizer() if plan["tokenizer"] else None
    full = long_form(cases, edits)
    costs = {}
    for label, changes in [("edit", edits), ("expanded", full)]:
        per = {}
        for k, (parent, patch) in changes.items():
            base = root / parent
            dest = root / k / label
            if exe and label == "expanded":
                proof = trials.exchange(
                    exe, base, root / k, dict(changes=patch), bpe, api, session=label
                )
                save(dest / "result.json", proof)
            original = read(base / "package/receipt.json")
            saved = read(dest / "session.json")
            index = read(dest / "cold/receipt.json")
            assert saved["step"]["changes"] == patch
            if label == "expanded":
                result = read(dest / "result.json")
                proof = trials.audit_edit(root / k, label)
                assert trials._edit_checks(proof) == result["checks"]
                assert (
                    result["mcp"] == api.pipe_cost(saved["transport"])
                    and result["cold"] == saved["cost"]
                )
                short = read(root / k / "edit/cold/receipt.json")
                assert short["revision"] != index["revision"]
                for key in ("physical_revision", "execution", "entries"):
                    assert short[key] == index[key]
            args = cases[parent], patch, saved, original, index
            if exe:
                assert api.fingerprint(exe) == plan["frozen"]
                with review.capture(exe, dest, "brief") as live:
                    confirm.aligned(live, "follow", *args)
            record = review.Record(dest, "brief", bpe)
            confirm.aligned(record, "follow", *args)
            record.done()
            assert len(record.rows) == 5
            per[k] = api.pipe_cost(record.rows)
        costs[label] = per
    if exe:
        save(root / "daily.json", costs)
    assert costs == read(root / "daily.json")

    def source(k):
        return read(root / k / "package/design.json")

    for parent in ("cascade", "gain"):
        a, b = source(parent), source(parent + "_ba")
        old, new = a["schematic"], b["schematic"]
        assert old["nets"] != new["nets"] and old["bom"] == new["bom"]
        left, right = (x["source"]["transfer"] for x in (a, b))
        assert isclose(left["dc_v"], right["dc_v"], abs_tol=1e-8)
        for f, g in zip(left["ac"], right["ac"], strict=True):
            assert isclose(f["gain_db"], g["gain_db"], abs_tol=1e-8)
        assert dict((n, a["schematic"]["nets"][n]) for n in ("GND", "V33")) == dict(
            (n, b["schematic"]["nets"][n]) for n in ("GND", "V33")
        )
    old, new = [source(k)["schematic"] for k in ("ladder", "output")]
    assert "C1.1" in old["nets"]["MID"] and "C1.1" in new["nets"]["OUT"]
    assert new["bom"]["R2"] != old["bom"]["R2"] and new["bom"]["R2"] == "ERA6AEB472V"
    return costs


def guard_pads(root, api, cases, edits, exe=None, before=None):
    """Old behavior and invalid changes are both checked against the parent receipt."""
    freeze = read(root / "freeze.json")["frozen"]
    old = root / "before.json"
    if before:
        assert not old.exists()
        save(old, api.fingerprint(before))

    def reject(key, parent, patch, why, *, prior=False):
        path = root / parent
        rev = read(path / "package/receipt.json")["revision"]
        movement = {"from": rev, "changes": patch}
        trials._reject_preview(
            path,
            movement,
            root / "refused" / (key + ".json"),
            read(old) if prior else freeze,
            api,
            before if prior else exe,
            target=None,
            expected=why,
        )

    _, (move, swap) = edits["output"]
    if old.exists():
        prior = read(old)
        assert (
            prior["executable"] != freeze["executable"]
            and prior["library_json"] == freeze["library_json"]
        )
        reject(
            "prior", "ladder", [move, swap], "duplicate binding of pad 1", prior=True
        )
    reject(
        "alias",
        "ladder",
        [move, dict(move, port="1", net="IN")],
        "same pad already addressed",
    )
    reject(
        "map_alias",
        "ladder",
        [dict(op="bind", id="C1", ports={"1": "OUT", "A": "IN"})],
        "same pad already addressed",
    )
    reject("extra", "ladder", [dict(move, ports={"A": "OUT"})], "either port")
    reject(
        "count",
        "ladder",
        [dict(op="bind", id="C1", ports={str(i): "OUT" for i in range(1, 18)})],
        "1..16 changes",
    )
    rejected = deepcopy(cases["ladder"])
    part = next(p for p in rejected["brief"]["instances"] if p["id"] == "C1")
    part["bind"]["A"] = "OUT"
    out = root / "refused" / "duplicate"
    if exe:
        save(
            out.with_suffix(".json"),
            blocked(exe, rejected, out, api, hardware_037.tokenizer()),
        )
    r = read(out.with_suffix(".json"))
    assert not out.exists() and r["input_sha256"] == sha256(enc(rejected)).hexdigest()
    assert r["reply"]["code"] == "E_MODULE" and r["reply"]["location"] == "C1.A"
    assert "duplicate binding of pad 1" in r["reply"]["error"]


def opposed_control(root, api, cases, program=None):
    """Compare physical copper and independent CAM on the same terminal edit."""
    key = "unfilled"
    path = root / key
    receipt = root / "unfilled.json"
    q = cases["output"]
    plan = read(root / "freeze.json")
    if program:
        frozen = api.fingerprint(program)
        row = trials._two_face_project(
            program, path, q, api, hardware_037.tokenizer(), frozen
        )
        save(receipt, dict(frozen=frozen, result=row))
    if not receipt.exists():
        assert not path.exists()
        return None
    prior = read(receipt)
    program = prior["frozen"]
    assert program["executable"] != plan["frozen"]["executable"]
    assert program["library_json"] == plan["frozen"]["library_json"]
    trials._audit_projects(root, api, [(key, q, prior["result"], program)])
    assert read(path / "audit.json")["checks"]["M09"] == dict(
        status="UNKNOWN", failures=[], gaps=["SAME_NET_VOID_REVIEW"]
    )
    old, new = [
        read(folder / "package/source.json") for folder in [path, root / "output"]
    ]
    first, last = [r["cleanup"]["surface"] for r in (old, new)]
    (held,) = first["held"]
    (action,) = last["actions"]
    assert (
        first["before_sha256"]
        == first["after_sha256"]
        == last["before_sha256"]
        != last["after_sha256"]
    )
    assert not last["held"] and not first["actions"]
    assert held["net"] == action["net"] and action["bands"]
    assert sorted(held["spots"]) == sorted([action["opposite"], action["bounds"]])
    assert action["before"] == len(action["added"]) == 2 and action["after"] == 0
    changed = deepcopy(old)
    (target,) = [r for r in changed["routes"] if r["net"] == action["net"]]
    target["lines"].extend(action["added"])
    changed["cleanup"]["surface"] = last
    assert changed == new
    return dict(
        program=program, net=action["net"], spots=held["spots"], added=action["added"]
    )


def pad_study(root, api, exe, before=None, unfilled=None):
    import module_ranges as ranges

    cases, edits, misses = pad_plan()
    ranges.execute(root, api, exe, cases, edits, misses, pad_bindings=True)
    guard_pads(root, api, cases, edits, exe, before)
    compare_pads(root, api, cases, edits, exe)
    opposed_control(root, api, cases, unfilled)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return pad_audit(root, api)


def pad_audit(root, api):
    import module_ranges as ranges

    cases, edits, misses = pad_plan()
    report = ranges.verify(root, api, cases, edits, misses)
    assert all(
        len(row) == 6 and set(row.values()) == {"PASS"}
        for row in report["checks"].values()
    )
    guard_pads(root, api, cases, edits)
    report["daily"] = compare_pads(root, api, cases, edits)
    report["opposed"] = opposed_control(root, api, cases)
    return report


def rail_plan():
    """A carrier declaration can own a driver, a bus load and independent DC paths."""
    examples = Path("examples/composition")
    flat = controllers()["mixed"]
    rows = flat["brief"]["instances"]
    rows[:] = [x for x in rows if x.get("module") not in {"can_phy", "header"}]
    for key in ("VCC", "CAN_TX", "CAN_RX"):
        del rows[0]["bind"][key]
    cases = dict(
        flat=flat,
        host=read(examples / "request.json"),
        module=read(examples / "attached.json"),
    )
    conventional = resistor("sense", "VCC", "GND", "CRCW08051K00FKEA")
    reverse = resistor("sense", "GND", "VCC", "CRCW08054K70FKEA")
    # A symbol and an ordinal can denote the same physical pad.
    conventional["instance"]["bind"] = dict(A="VCC", B="GND")
    edits = {
        "loaded": ("flat", [conventional]),
        "flip": ("host", [reverse]),
        "plus": ("module", [resistor("sense", "VCC", "GND", "CRCW08051K80FKEA")]),
        "parallel": ("loaded", [resistor("second", "GND", "VCC", "CRCW08054K70FKEA")]),
    }
    for name, (parent, steps) in edits.items():
        cases[name] = trials.patched(cases[parent], steps)
    inactive = "CRCW0805120RFKEA"
    misses = {
        "missing": ("flat", [resistor("R_test", "VCC", "GND", inactive)]),
        "power": ("host", [resistor("sense", "GND", "VCC", "CRCW080533R0FKEA")]),
        "cap": (
            "host",
            [
                dict(
                    op="add",
                    instance=dict(
                        id="extra",
                        mpn="C2012X7R2A104K125AA",
                        bind={"1": "VCC", "2": "GND"},
                    ),
                )
            ],
        ),
        "duplicate": ("flat", [resistor("second", "A", "B", inactive)]),
        "bias": ("flat", [resistor("second", "DIR", "GND")]),
        "miswire": ("flat", [dict(op="bind", id="end_RT", port="B", net="GND")]),
    }
    return (
        cases,
        edits,
        {
            k: (parent, steps, "E_MODULE_POWER" if k == "power" else "E_MODULE_MODEL")
            for k, (parent, steps) in misses.items()
        },
    )


def rail_before(root, api, cases, misses, before=None):
    """Retain the earlier artifacts, including the powered but omitted resistor."""
    import json
    import general_fab_061 as fab
    import module_readback
    from module_contacts import project_try

    parent, steps, _ = misses["missing"]
    baseline = dict(
        loaded=cases["loaded"], missing=trials.patched(cases[parent], steps)
    )
    final = read(root / "freeze.json")["frozen"]
    if (root / "before/alias").exists():
        baseline["alias"] = cases["loaded"]
    results = {}
    for name, q in baseline.items():
        path = root / "before" / name
        package = path / "package"
        if before:
            project_try(
                before, path, q, api, hardware_037.tokenizer(), api.fingerprint(before)
            )
            save(path / "fabrication.json", fab.audit(package, require_pressure=True))
        row = read(path / "build.json")
        assert q == read(path / "input.json") and row["reply"]["written"]
        assert row["frozen"]["library_json"] == final["library_json"]
        assert row["frozen"]["executable"] != final["executable"]
        report = fab.audit(package, require_pressure=True)
        saved = read(path / "fabrication.json")
        assert report["identity"] == saved["identity"]
        assert report["identity"]["revision"] == row["reply"]["revision"]
        assert json.loads(enc(report)) == saved
        live = read(package / "design.json")
        src = read(package / "source.json")
        assert q["brief"] == read(package / "request.json")
        part = q["brief"]["instances"][-1]
        ref = part["id"]
        assert live["schematic"]["bom"][ref] == part["mpn"]
        assert all(
            ref + "." + pad in live["schematic"]["nets"][net]
            for pad, net in [("1", "VCC"), ("2", "GND")]
        )
        checks = trials._edit_checks(dict(fabrication=report))
        if name == "alias":
            assert module_readback.passive_network(q["brief"], live, src).keys() == {
                ref
            }
            assert checks["M10"] == "FAIL" and checks["M11"] == "UNKNOWN"
            assert report["checks"]["M10"]["failures"][0]["ref"] == ref
            results[name] = dict(inconsistent_package=ref, checks=checks)
            continue
        for p in live["mixed_cases"]["cases"]:
            current = p["conditions"]
            assert not any(ref + ".1" in load["sink"] for load in current["loads"])
            assert not any(pin.startswith(ref + ".") for pin in current["watts"])
        try:
            module_readback.passive_network(q["brief"], live, src)
        except AssertionError as reason:
            why = (
                part["mpn"] if name == "missing" else ("rail load count", ref + ".1", 0)
            )
            assert reason.args == (why,), reason.args
        else:
            raise AssertionError("Missing DC load accepted")
        if name == "missing":
            assert set(checks.values()) == {"PASS"}
        else:
            assert checks["M10"] == "FAIL" and checks["M11"] == "UNKNOWN"
            assert report["checks"]["M10"]["failures"][0]["ref"] == ref
        results[name] = dict(missing=ref, checks=checks)
    return results


def shunt_controls(root, cases):
    """Mutate both projections together, leaving physical pads and declarations intact."""
    import module_readback

    folder = root / "parallel" / "package"
    original = read(folder / "design.json")
    source = read(folder / "source.json")
    q = cases["parallel"]["brief"]
    controls = []
    for key in [
        "amps",
        "power_w",
        "sink",
        "model_sha256",
        "ohm",
        "tolerance",
        "p70",
        "regulator",
        "load",
        "heat",
        "omit",
        "role",
        "rail",
        "source",
    ]:
        d = deepcopy(original)
        src = deepcopy(source)
        graph = d["source"]["composition"]
        rows = graph["rail_shunts"]
        values = rows["sense"]
        cond = d["mixed_cases"]["cases"][-1]["conditions"]
        line = values["sink"][0]
        if key in values:
            values[key] = None if key in ("p70", "sink") else 0
        elif key == "omit":
            rows.pop("second")
        elif key == "regulator":
            cond["loads"][0]["amps"] -= values["amps"]
        elif key == "heat":
            cond["watts"][line] *= 0.5
        elif key == "load":
            (load,) = [a for a in cond["loads"] if a["sink"] == values["sink"]]
            load["sink"][1] = rows["second"]["sink"][1]
        elif key == "role":
            graph["ir"]["bom"]["sense"]["pins"]["A"]["net"] = "GND"
        elif key == "rail":
            d["source"]["digital"]["output_tolerance"] = 0.0
        else:
            assert key == "source"
        d["port"]["rail_shunts"] = deepcopy(rows)
        for section in ("source", "port", "mixed_cases"):
            src[section] = deepcopy(d[section])
        if key == "source":
            del src["port"]["rail_shunts"]
        try:
            module_readback.passive_network(q, d, src)
        except AssertionError:
            controls.append(key)
        else:
            raise AssertionError(key)
    return controls


def rail_audit(root, api):
    import module_ranges as ranges
    import module_readback as oracle
    from math import isclose

    cases, edits, misses = rail_plan()
    report = ranges.verify(root, api, cases, edits, misses)
    assert all(
        len(row) == 6 and set(row.values()) == {"PASS"}
        for row in report["checks"].values()
    )
    summaries = {}
    for name, q in cases.items():
        path = root / name
        brief = read(path / "build.json")["reply"]
        live = read(path / "package/design.json")
        source = read(path / "package/source.json")
        assert brief["independent_review"] == "UNKNOWN"
        if name not in edits:
            assert "rail_shunts" not in live["port"] and "rail_shunts" not in brief
            continue
        loads = oracle.passive_network(q["brief"], live, source)
        current = brief["rail_shunts"]
        assert current["count"] == len(loads)
        assert current["basis"] == "initial_tolerance_max_vcc"
        assert current["film_temperature"] == "UNKNOWN"
        assert "rail_shunt_film_temperature_drift_and_pulses" in brief["evidence_gaps"]
        for f in ("amps", "power_w"):
            assert isclose(current[f], sum(r[f] for r in loads.values()), abs_tol=1e-12)
        summaries[name] = current
        parent, steps = edits[name]
        (step,) = steps
        ref = step["instance"]["id"]
        old = read(root / parent / "package/design.json")
        assert live["schematic"]["bom"] == old["schematic"]["bom"] | {
            ref: step["instance"]["mpn"]
        }
        assert live["schematic"]["nets"].keys() == old["schematic"]["nets"].keys()
        for a, b in zip(
            live["mixed_cases"]["cases"], old["mixed_cases"]["cases"], strict=True
        ):

            def vin(case):
                return case["conditions"]["loads"][0]["amps"]

            assert isclose(vin(a) - vin(b), loads[ref]["amps"], abs_tol=1e-12)
        log = read(path / "edit/session.json")
        for k in ("opened", "restored"):
            assert log[k].get("rail_shunts") == summaries.get(parent)
        for k in ("preview", "committed", "cold"):
            assert log[k]["rail_shunts"] == current
        impact = log["preview"]["impact"]
        assert impact["bom"] == [ref] and set(impact["nets"]) == {"VCC", "GND"}
        assert impact["screen"]["after"]["rail_shunts"] == current
        assert impact["screen"]["before"].get("rail_shunts") == summaries.get(parent)
    for name in misses:
        reply = read(root / "refused" / (name + "-direct.json"))["reply"]
        assert reply["location"] and reply["hint"]
        if name == "power":
            stress = reply["stress"]
            assert isclose(stress["demand_w"], stress["rail_max_v"] ** 2 / (33 * 0.99))
            assert stress["demand_w"] > stress["standard_p70_w"] == 0.125
    return dict(
        report,
        loads=summaries,
        tampered=shunt_controls(root, cases),
        before=rail_before(root, api, cases, misses),
        alternate=rail_data(root, api, cases, misses),
    )


def rail_study(root, api, exe, before):
    import module_ranges as ranges

    cases, edits, misses = rail_plan()
    ranges.execute(root, api, exe, cases, edits, misses, rail_shunts=True)
    rail_before(root, api, cases, misses, before)
    rail_data(root, api, cases, misses, exe)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return rail_audit(root, api)


def add_passive_data(root):
    """Bind a single locally reviewed resistance to the existing D12 operating modes."""
    book = root / "system/passive_ratings.json"
    ratings = read(book)
    profile = ratings["profiles"]["d12-e3"]
    name = "CRCW0805120RFKEA"
    part = read(root / "system/devices" / (name + ".json"))
    model_path = root / "electrical" / (name + ".json")
    assert not model_path.exists() and name not in ratings["parts"]
    assert part["parameters"]["value"] == "120R"
    assert profile["document"] == "20035" and profile["revision"] == "14-Apr-2026"
    assert (
        profile["maker"] == part["manufacturer"]
        and profile["package"] == part["package"]
    )
    assert profile["standard_w_70c"] == 0.125 and profile["extended_w_70c"] == 0.25
    model = dict(
        format=1,
        mpn=name,
        revision="1.0.0",
        level=2,
        validation="datasheet review, no bench correlation",
        scope="DC resistance with initial tolerance. P70 by mode. No film or dynamic qualification.",
        sources=[
            profile["url"] + " pp.1-3, ordering 120R F, D12/CRCW0805 e3",
            "https://www.newark.com/vishay/crcw0805120rfkea/res-120r-1-0-125w-0805-thick-film/dp/24W3326",
        ],
        parameters=dict(nominal="120R", tolerance=0.01, rated_w=0.25, rated_v=150),
    )
    for path, obj in [(model_path, model), (book, ratings)]:
        save(path, obj)
        path.with_suffix(".sha256").write_text(
            sha(path) + "\n", encoding="utf-8", newline="\n"
        )
        if path == model_path:
            ratings["parts"][name] = dict(profile="d12-e3", model_sha256=sha(path))
    return dict(
        model=model,
        model_sha256=sha(model_path),
        book_sha256=sha(book),
        profile=profile,
        card_sha256=sha(root / "system/devices" / (name + ".json")),
    )


def rail_data(root, api, cases, misses, exe=None):
    """Keep the sealed library unchanged. Rebuild the alternate data in an isolated directory."""
    from contextlib import chdir
    from tempfile import TemporaryDirectory
    from math import isclose
    import os
    import shutil
    from unittest.mock import patch

    parent, steps, _ = misses["missing"]
    q = trials.patched(cases[parent], steps)
    base = read(root / "freeze.json")["frozen"]
    path = root.resolve()
    table = Path("build/token-data/fb374d419588a4632f3f557e76b4b70aebbca790")
    if exe:
        exe = exe.resolve()
        assert api.fingerprint(exe) == base
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        shutil.copytree("library", folder / "library")
        if exe and hardware_037.tokenizer() is not None:
            (folder / table).parent.mkdir(parents=True)
            shutil.copyfile(table, folder / table)
        with chdir(temp), patch.dict(os.environ, AIEDA_LIBRARY=str(folder / "library")):
            data = add_passive_data(Path("library"))
            lab = Path("data-test")
            if exe:
                updated = api.fingerprint(exe)
                bpe = hardware_037.tokenizer()
                parent_row = trials._two_face_project(
                    exe, Path(parent), cases[parent], api, bpe, updated
                )
                row = trials._two_face_project(exe, lab, q, api, bpe, updated)
                save(
                    lab / "overlay.json",
                    dict(baseline=base, updated=updated, changes=data),
                )
                save(lab / "base.json", parent_row)
                save(lab / "result.json", row)
                save(lab / "cold.json", api.cold_run(exe, q, lab, bpe, row["revision"]))
                change = trials.exchange(
                    exe, Path(parent), lab, dict(changes=steps), bpe, api
                )
                save(lab / "edit.json", change)
                assert read(Path(parent) / "package/receipt.json") == read(
                    path / parent / "package/receipt.json"
                )
                assert api.fingerprint(exe) == updated
                shutil.copytree(lab, path / lab)
            dest = path / lab
            proof = read(dest / "overlay.json")
            assert proof["baseline"] == base and proof["changes"] == data
            expected = proof["updated"]
            assert base["executable"] == expected["executable"]
            assert base["library_files"] + 1 == expected["library_files"]
            assert expected["library_json"] != base["library_json"]
            assert api.library_snapshot() == {
                k: v for k, v in expected.items() if k != "executable"
            }
            assert (
                q
                == read(dest / "input.json")
                == read(path / "before/missing/input.json")
            )
            assert (
                sha256(enc(q)).hexdigest()
                == read(path / "refused/missing-direct.json")["input_sha256"]
            )
            row = read(dest / "result.json")
            assert (
                read(dest / "base.json")["revision"]
                == read(path / parent / "package/receipt.json")["revision"]
            )
            checks = trials._audit_projects(path, api, [(lab.name, q, row, expected)])
            _, identical = api.compare_cold(dest)
            assert identical == read(dest / "cold.json")["cold"]
            edit = read(dest / "edit.json")
            log = read(dest / "edit/session.json")
            assert log["step"]["changes"] == steps and log["parent"] == parent
            assert (
                edit["revision"] == log["committed"]["revision"]
                and log["committed"]["preview_reused"]
            )
            assert (
                edit["restored"]
                == log["restored"]["revision"]
                == read(dest / "base.json")["revision"]
            )
            assert (
                edit["mcp"] == api.pipe_cost(log["transport"])
                and edit["cold"] == log["cost"]
            )
            assert (
                trials._edit_checks(trials.audit_edit(dest))
                == checks[lab.name]
                == edit["checks"]
            )
            assert len(row["checks"]) == 6 and set(row["checks"].values()) == {"PASS"}
            result = read(dest / "build.json")["reply"]["rail_shunts"]
            assert result == log["preview"]["rail_shunts"] and result["count"] == 1
            assert isclose(result["amps"], 3.399 / (120 * 0.99))
            assert isclose(result["power_w"], 3.399 * result["amps"])
            return dict(added=result, checks=row["checks"], cold=identical)
