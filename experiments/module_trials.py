"""Reproducible module experiments for composition.py, outside the frozen acceptance set."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from time import perf_counter
import subprocess

import branch_048
import cam_022
import general_fab_061 as fab
import hardware_037
import module_readback
from common_024 import enc, read, run, save, sha
from package_046 import revision
from verify_048 import drawing


def patched(original, changes):
    q = deepcopy(original)
    rows = q["brief"]["instances"]
    for change in changes:
        op = change["op"]
        if op == "add":
            assert not any(x["id"] == change["instance"]["id"] for x in rows)
            rows.append(deepcopy(change["instance"]))
            continue
        (row,) = [x for x in rows if x["id"] == change["id"]]
        if op == "remove":
            rows.remove(row)
        elif op == "mux":
            (unit,) = [
                i for i, g in enumerate(row["mux"]) if g["unit"] == change["unit"]
            ]
            row["mux"][unit] = deepcopy(change["group"])
        elif op == "set":
            row.setdefault("params", {})[change["param"]] = change["value"]
        else:
            assert op == "bind"
            row["bind"][change["port"]] = change["net"]
    return q


def audit_edit(root):
    """Verify the branch hash, original and updated declarations, artwork and undo."""
    log = read(root / "edit/session.json")
    assert log["parent"].isascii() and log["parent"].isidentifier()
    parent = root.parent / log["parent"] / "package"
    cold = root / "edit/cold"
    old, _, before, _ = fab.geo.package(parent)
    for key in ("opened", "restored"):
        branch_048.bound_files(log[key], parent)
    for key in ("preview", "committed", "cold"):
        head, d = branch_048.bound_files(log[key], cold)
    step = log["step"]
    assert head["parent"] == step["from"] == before["revision"]
    assert head["moves"] == [step] and head["schema"] == "ReviewBranch/1"
    physical = revision(head["entries"])
    assert physical == head["physical_revision"]
    assert head["revision"] == fab.geo.canonical(
        [head["schema"], head["parent"], step, head["library_sha256"], physical]
    )
    assert head["engine"] == before["engine"] and head["engine"] in (
        "module_assembly",
        "mixed_capture",
    )
    assert all(
        v[k] is False
        for v in (d, head)
        for k in ("production", "measured", "qualified")
    )
    assert head["execution_digest"] == fab.geo.canonical(head["execution"])
    if "changes" in step:
        assert patched(before["execution"], step["changes"]) == head["execution"]
        direct, direct_src, index, _ = fab.geo.package(root / "package")
        assert direct == d and physical == index["revision"]
        assert (
            index["entries"] == head["entries"]
            and index["execution"] == head["execution"]
        )
        change = log["preview"]["impact"]
        for key in ("bom", "nets"):
            a, b = old["schematic"][key], d["schematic"][key]
            assert change[key] == sorted(
                k for k in a.keys() | b.keys() if a.get(k) != b.get(k)
            )
        assert change["routes_unchanged"] == (old["routes"] == d["routes"])
        a, b = before["entries"], head["entries"]
        assert change["artifacts"]["changed"] == sorted(
            k for k in a.keys() | b.keys() if a.get(k) != b.get(k)
        )
    else:
        assert head["execution"] == before["execution"]
        assert d["schematic"] == old["schematic"] and d["contacts"] == old["contacts"]
        expected = deepcopy(old["board"])
        touched = set()
        for shift in step["shifts"]:
            (part,) = [p for p in expected["parts"] if p["id"] == shift["id"]]
            part["at"] = [
                x + y for x, y in zip(part["at"], shift["delta_um"], strict=True)
            ]
            touched.update(part["bind"].values())
        assert expected == d["board"]

        def outside(item):
            return [r for r in item["routes"] if r["net"] not in touched]

        assert outside(old) == outside(d)
    brief = head["execution"]["brief"]
    assert brief == read(cold / "request.json")
    src, review = [read(cold / (k + ".json")) for k in ("source", "review")]
    assert head["board"] == review["board"] == d["key"]
    assert (
        src["source"] == d["source"]
        and d["source"]["common"] == head["execution"]["common"]
    )
    assert all(
        d[k] == review["candidate"][k]
        for k in ("board", "key", "contacts", "fixture", "routes", "open")
    )
    assert src["schematic"] == d["schematic"]
    assert {p.relative_to(cold).as_posix() for p in cold.rglob("*") if p.is_file()} == {
        "receipt.json",
        *head["entries"],
    }
    files = fab.rb.contents(cold / "cam")
    manifest = fab.rb.sha(files["manifest.json"])
    assert (
        manifest
        == review["artifact"]["manifest_sha256"]
        == head["entries"]["cam/manifest.json"]
    )
    identity = dict(
        board=d["key"],
        revision=head["revision"],
        parent=head["parent"],
        routes_sha256=fab.geo.canonical(d["routes"]),
        manifest_sha256=manifest,
        receipt_sha256=sha(cold / "receipt.json"),
        design_sha256=sha(cold / "design.json"),
    )
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    if head["engine"] == "mixed_capture":
        import composition
        import mixed_050

        assert "changes" in step and src == direct_src
        # Only a declaration rebuild with identical direct package bytes
        # can use the original pre-fixture deck. Moves keep the fixed fixture.
        identity["physical_revision"] = physical
        evidence = composition.inspect(cold, src, brief)
        cases = mixed_050.check(src, review, len(evidence["ports"]))
        return dict(
            identity=identity,
            readback=evidence,
            solved=cases,
            fabrication=fab.inspect(d, files, src, identity, cold, True, ".", True),
        )
    modules = module_readback.inspect(brief, d, head)
    return dict(
        identity=identity,
        modules=modules,
        drawing=drawing(cold),
        artwork=cam_022.verify(cold / "cam", d["board"], d["routes"], lib),
        fabrication=fab.inspect(d, files, src, identity, cold, True, ".", True),
    )


def exchange(exe, parent, root, step, bpe, api):
    folder = root / "edit"
    folder.mkdir(parents=True)
    parent_index = read(parent / "package/receipt.json")
    q = read(parent / "input.json")
    step = dict(step, **{"from": parent_index["revision"]})
    log = dict(parent=parent.name, step=step)
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            c = branch_048.Client(proc)
            opened = c.call(dict(op="review_open", package=q))
            base = opened["revision"]
            assert base == step["from"]
            preview = c.call(dict(op="review_move", step=step, preview=True))
            assert (
                preview["ok"]
                and preview["committed"] is False
                and preview["head"] == base
            ), preview
            rev = preview["revision"]
            committed = c.call(preview["next"])
            assert committed["head"] == rev != base and committed["committed"]
            assert (
                c.call(dict(op="review_read", revision=rev, changes_from=base))[
                    "impact"
                ]
                == preview["impact"]
            )
            restored = c.call(committed["next"])
            assert restored["revision"] == base
            assert c.call(dict(op="review_close", revision=base))["status"] == "closed"
            log.update(
                opened=opened,
                preview=preview,
                committed=committed,
                restored=restored,
                mcp=api.pipe_cost(c.rows),
                transport=c.rows,
            )
        finally:
            proc.stdin.close()
    replay = dict(op="review_replay", package=q, moves=[step], expected=rev)
    log["cold"], log["cost"] = api.measure(exe, replay, folder / "cold", bpe)
    save(folder / "session.json", log)
    t = perf_counter()
    proof = audit_edit(root)
    elapsed = perf_counter() - t
    save(folder / "independent.json", proof)
    checks = proof["fabrication"]
    return dict(
        revision=rev,
        restored=base,
        mcp=log["mcp"],
        cold=log["cost"],
        independent_s=elapsed,
        files=len(read(folder / "cold/receipt.json")["entries"]),
        checks={
            k: row["status"]
            for k, row in dict(
                checks["checks"],
                l2=checks["l2"],
                geometry=checks["geometry_drc"],
                cam=checks["cam"],
            ).items()
        },
        impact=preview["impact"],
    )


def refusals(exe, root, api):
    q = read(root / "passive/input.json")
    seen = {}

    def reject(name, query):
        answer = run(query, exe=exe, strict=False)
        assert not answer.get("ok") and (answer.get("error") or answer.get("holds")), (
            name,
            answer,
        )
        seen[name] = answer.get("error") or answer["holds"]

    for label, key, val in [
        ("uart_unavailable", "unit", "USART9"),
        ("uart_remap_unknown", "config", "unknown"),
        ("uart_swapped", "bind", dict(TX="RX", RX="TX")),
    ]:
        bad = read(root / "controller/input.json")
        bad["brief"]["instances"][1]["mux"][0][key] = val
        reject(label, bad)
    bad = read(root / "controller/input.json")
    bad["brief"]["instances"][1]["mux"][1]["unit"] = "PA9"
    reject("pin_claimed_twice", bad)
    bad = read(root / "controller/input.json")
    bad["brief"]["instances"][0]["params"]["supply"] = "source(5V)"
    reject("out_of_range_supply", bad)
    old = read(root / "buffer/input.json")
    old["brief"]["instances"][-1]["requires"] = "=1.0.0"
    reject("grounded_output", old)
    conflict = read(root / "bus/input.json")
    conflict["brief"]["instances"][1]["bind"].update(TX="TX", RX="RX")
    reject("conflicting_drivers", conflict)
    bad = deepcopy(q)
    bad["common"]["minimum_trace_gap_mm"] = [0.16, 0.15]
    reject("unsupported_process", bad)
    bad = read(root / "divider/package/design.json")
    (part,) = [v for v in bad["board"]["parts"] if v["id"] == "ref_CM"]
    part["package"]["height"] -= 1
    reject(
        "wrong_capacitor_envelope",
        dict(op="fabrication_review", design=bad, fixture=bad["fixture"], repair=False),
    )
    for case, mutate in (
        ("stale_bom", lambda d: d["schematic"]["bom"].update(amp_U1="wrong")),
        ("lost_bypass", lambda d: d.pop("bypass")),
        ("altered_role", lambda d: d["source"]["composition"]["ir"]["roles"].clear()),
        ("false_claim", lambda d: d.update(qualified=True)),
        ("changed_stock", lambda d: d["board"].update(through_um=[360, 320, 720])),
    ):
        d = read(root / "buffer/package/design.json")
        mutate(d)
        reject(
            case,
            dict(op="fabrication_review", design=d, fixture=d["fixture"], repair=False),
        )
    d = read(root / "swap/package/design.json")
    assert any(r["vias"] for r in d["routes"])
    swapped = read(root / "swap/input.json")["brief"]
    damaged = deepcopy(d)
    (connector,) = [p for p in damaged["board"]["parts"] if p["id"] == "sink_J"]
    connector["bind"]["1"] = "AOUT"
    for tag, fn in (
        ("wrong_physical_pad", lambda: module_readback.declarations(swapped, damaged)),
        (
            "unmeasured_via",
            lambda: fab.window.tent_applicable(
                d,
                dict(
                    min_tent_clear_um=None, tent_scope="all_drills_are_component_leads"
                ),
            ),
        ),
        ("changed_wiring", lambda: module_readback.declarations(q["brief"], d)),
    ):
        try:
            fn()
        except (ValueError, AssertionError) as err:
            seen[tag] = str(err).strip() or "independent assertion"
        else:
            raise AssertionError(tag)
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            c = branch_048.Client(proc)
            original = c.call(dict(op="review_open", package=q))
            base = original["revision"]
            for name, changes in (
                (
                    "unknown_choice",
                    [dict(op="set", id="fa", param="resistor", value="not_listed")],
                ),
                ("bad_port", [dict(op="bind", id="fa", port="IN", net="GND")]),
                ("duplicate", [dict(op="add", instance=q["brief"]["instances"][0])]),
                ("open", [dict(op="remove", id="fb")]),
                ("malformed", [dict(op="add", instance=dict(id="x", bind=1))]),
                (
                    "partial",
                    [dict(op="remove", id="fb"), dict(op="remove", id="absent")],
                ),
            ):
                reply = c.call(
                    dict(op="review_move", step={"from": base, "changes": changes})
                )
                assert (
                    not reply["ok"]
                    and reply["head"] == base
                    and reply["committed"] is False
                )
                seen[name] = reply["rejection"]
            step = read(root / "value/edit/session.json")["step"]
            c.call(dict(op="review_move", step=step, expected=base), True)
            c.call(dict(op="review_move", step=dict(step, **{"from": "stale"})), True)
            branch_048.bound_files(c.get(base), root / "passive/package")
            seen["wrong_expected"] = seen["stale_parent"] = (
                "protocol error, parent unchanged"
            )
            committed = c.call(dict(op="review_move", step=step))
            first = committed["revision"]
            physical = read(root / "moved/edit/session.json")["step"]
            moved = c.call(
                dict(op="review_move", step=dict(physical, **{"from": first}))
            )
            assert moved["ok"] and moved["committed"]
            refused = c.call(
                dict(op="review_move", step=dict(step, **{"from": moved["revision"]}))
            )
            assert not refused["ok"] and refused["head"] == moved["revision"]
            seen["discard_physical_move"] = refused["rejection"]
            branch_048.bound_files(c.call(moved["next"]), root / "value/edit/cold")
            assert c.call(dict(op="review_close", revision=first))["status"] == "closed"
            return dict(rejected=seen, mcp=api.pipe_cost(c.rows))
        finally:
            proc.stdin.close()


def variants():
    value = [dict(op="set", id="fa", param="resistor", value="CRCW08051K00FKEA")]
    swap = [
        dict(op="bind", id="sink", port=k, net=v)
        for k, v in (("P", "BOUT"), ("Q", "AOUT"))
    ]
    stage = dict(
        id="stage",
        module="rc",
        requires="=1.0.0",
        bind=dict(IN="AIN", OUT="MID", GND="GND"),
    )
    bind = dict(op="bind", id="fa", port="IN", net="MID")
    host = read("examples/composition/controller.json")["brief"]["instances"][1]
    serial = host["mux"][0]
    return [
        (
            "controller",
            "uart2",
            [
                dict(
                    op="mux",
                    id=host["id"],
                    unit=serial["unit"],
                    group=dict(serial, unit="USART2"),
                )
            ],
        ),
        ("passive", "value", value),
        ("passive", "swap", swap),
        ("passive", "add", [dict(op="add", instance=stage), bind]),
        ("add", "remove", [dict(op="remove", id="stage"), dict(bind, net="AIN")]),
        (
            "bus",
            "driver",
            [dict(op="set", id="phy", param="driver", value="THVD1450DR")],
        ),
    ]


def controller_trials(exe, root, api, bpe):
    """Small declared sample, not a benchmark. Keep every blocked assignment."""
    q = read(root / "controller/input.json")
    records = []
    for unit in ("USART1", "USART2"):
        for direction in ("PA0", "PA1", "PA8", "PB1", "PB10"):
            case = deepcopy(q)
            groups = case["brief"]["instances"][1]["mux"]
            groups[0]["unit"] = unit
            groups[1]["unit"] = direction
            folder = root / "pin-sample" / f"{unit}-{direction}"
            save(folder / "input.json", case)
            wire = []
            start = perf_counter()
            reply = run(
                dict(case, detail=True),
                folder / "package",
                exe=exe,
                strict=False,
                wire=wire,
            )
            item = dict(
                unit=unit,
                direction=direction,
                input_sha256=sha256(enc(case)).hexdigest(),
                ok=reply.get("ok") is True,
                status=reply["status"],
                seconds=perf_counter() - start,
                **api.cost(wire, bpe),
            )
            if item["ok"]:
                live = read(folder / "package/design.json")
                src = read(folder / "package/source.json")
                proof = api.audit(folder / "package", folder / "independent.json")
                item.update(
                    revision=proof["revision"],
                    independent_s=proof["seconds"],
                    checks={k: r["status"] for k, r in proof["checks"].items()},
                    terminals={
                        k: live["schematic"]["nets"][k] for k in ("TX", "RX", "DIR")
                    },
                    cases=src["candidates"],
                )
                if direction == "PA8":
                    direct = (
                        root
                        / ("controller" if unit == "USART1" else "uart2")
                        / "package"
                    )
                    assert sha(direct / "receipt.json") == sha(
                        folder / "package/receipt.json"
                    )
            else:
                assert not (folder / "package").exists()
                item.update(
                    error=reply.get("error"),
                    holds=reply.get("holds"),
                    open=reply.get("open"),
                    cases=reply.get("design", {}).get("candidates"),
                )
            records.append(item)
            save(folder / "result.json", item)
            print(
                unit,
                direction,
                item["status"],
                item.get("checks", item.get("open")),
                flush=True,
            )
    save(root / "pin-sample/summary.json", records)
    return dict(
        cases=len(records),
        packaged=sum(x["ok"] for x in records),
        passed=sum(x["ok"] and set(x["checks"].values()) == {"PASS"} for x in records),
    )


def carrier_inputs():
    target = read("examples/composition/attached.json")
    base = deepcopy(target)
    rows = base["brief"]["instances"]
    (bus,) = [r for r in rows if r["module"] == "can_phy"]
    (cpu,) = [r for r in rows if r["module"] == "spi_host"]
    additions = [r for r in rows if r["module"] in {"can_phy", "header"}]
    assert len(additions) == 2 and bus in additions
    changes = [
        dict(op="bind", id=cpu["id"], port=k, net=cpu["bind"].pop(k))
        for k in ("VCC", "CAN_TX", "CAN_RX")
    ]
    for part in additions:
        rows.remove(part)
        changes.append(dict(op="add", instance=part))
    # The retained PA8 parent left a DIR slot on this outline. The two
    # alternate inputs passed readback. PA1 had the lower calculated rise.
    (control,) = [g for g in cpu["mux"] if g["kind"] == "gpio"]
    changes.append(dict(op="mux", id=cpu["id"], unit="PA1", group=deepcopy(control)))
    control["unit"] = "PA1"
    assert patched(base, changes) == target
    return base, target, dict(changes=changes)


def carrier_controls(exe, root, api, bpe):
    errors = {}
    for name, change in {
        "used_uart": lambda: cpu["mux"][0].update(unit="USART1"),
        "shared_pad": lambda: cpu["mux"][1].update(unit="PA12"),
        "wrong_direction": lambda: cpu["mux"][1].update(role="input"),
        "logic_reversed": lambda: phy["bind"].update(TX="RX", RX="TX"),
        "signal_alias": lambda: phy["bind"].update(A="CAN_H"),
        "missing_load_model": lambda: phy.update(params=dict(driver="THVD1450DR")),
        "unrelated_termination": lambda: end["bind"].update(A="VCC", B="GND"),
        "duplicate_output": lambda: phy["bind"].update(RX="TX"),
        "unassigned_peripheral": lambda: cpu.pop("mux"),
    }.items():
        _, q, _ = carrier_inputs()
        cpu, _, phy, end = q["brief"]["instances"][:4]
        change()
        response = run(dict(q, detail=True), exe=exe, strict=False)
        assert not response.get("ok") and not response.get("written"), (
            name,
            response.get("status"),
        )
        errors[name] = dict(
            input_sha256=sha256(enc(q)).hexdigest(),
            error=response.get("error"),
            variants=[
                r.get("error") for r in response.get("design", {}).get("variants", [])
            ],
        )
        assert (
            errors[name]["error"]
            or all(errors[name]["variants"])
            and errors[name]["variants"]
        ), name
    folder = root / "attached"
    s = read(folder / "package/source.json")
    request = read(folder / "package/request.json")
    for name, change in {
        "edited_power": lambda live: live["mixed_cases"]["cases"][0]["conditions"][
            "loads"
        ][live["mixed_cases"]["limits"]["host_load_count"] - 1].update(amps=0.00096),
        "edited_mux": lambda live: live["port"]["roles"]["TX"].update(terminal="U2.30"),
        "missing_device": lambda live: live["port"]["attachment"]["devices"].clear(),
    }.items():
        live = read(folder / "package/design.json")
        change(live)
        try:
            module_readback.attachment(request, live, s)
        except (AssertionError, KeyError):
            errors[name] = dict(independent_rejection=True)
        else:
            raise AssertionError(name)
    # Preserve the real engineering failure. The lower input is a separate scenario.
    _, q, _ = carrier_inputs()
    for row in q["brief"]["instances"][:2]:
        row["params"]["supply_v"] = 5
    case = root / "high_input"
    save(case / "input.json", q)
    t = perf_counter()
    wire = []
    result = run(q, case / "package", exe=exe, strict=False, wire=wire)
    elapsed = perf_counter() - t
    save(case / "brief.json", result)
    assert (
        not result["ok"]
        and "power_or_thermal" in result["holds"]
        and not (case / "package").exists()
    ), result
    return dict(
        rejected=errors,
        high_input=dict(power=result["power"], seconds=elapsed, **api.cost(wire, bpe)),
    )


def experiment(exe, root, before, api, with_can=False):
    root.mkdir(parents=True, exist_ok=False)
    frozen = api.fingerprint(exe)
    bpe = hardware_037.tokenizer()
    summary = dict(
        frozen=frozen,
        tokenizer="o200k_base" if bpe else None,
        designs={},
        edits={},
        scope="Development only. No public or blind scores. No hardware measurements.",
    )
    save(root / "freeze.json", summary)

    def project(name, q):
        folder = root / name
        save(folder / "input.json", q)
        answer, cost = api.measure(exe, q, folder / "package", bpe)
        assert (
            answer["ok"]
            and answer["independent_review"] == "UNKNOWN"
            and answer["artifacts"]
        ), answer
        save(folder / "brief.json", answer)
        audited = api.audit(folder / "package", folder / "independent.json")
        assert audited["revision"] == answer["revision"]
        save(folder / "audit.json", audited)
        summary["designs"][name] = dict(
            revision=audited["revision"],
            cost=cost,
            independent_s=audited["seconds"],
            rejected=audited["rejected"],
            checks={k: v["status"] for k, v in audited["checks"].items()},
            **(
                audited["modules"]
                if "modules" in audited
                else dict(
                    attachment=audited["attachment"],
                    power_cases=audited["cases"],
                    conditional_rise_k=answer.get("conditional_rise_k"),
                    can=audited.get("can"),
                )
            ),
        )
        print(name, summary["designs"][name]["checks"], flush=True)

    if with_can:
        base, target, step = carrier_inputs()
        project("acquisition", base)
        project("attached", target)
        save(root / "direct.json", summary)
        summary["edits"]["attached"] = exchange(
            exe, root / "acquisition", root / "attached", step, bpe, api
        )
        save(root / "session-index.json", summary)
        summary["combined"] = carrier_controls(exe, root, api, bpe)
    else:
        for name in (
            "passive",
            "termination",
            "buffer",
            "bus",
            "divider",
            "controller",
        ):
            project(name, read(Path("examples/composition") / (name + ".json")))
        base = read(root / "passive/input.json")
        for parent, name, changes in variants():
            project(name, patched(read(root / parent / "input.json"), changes))
            summary["edits"][name] = exchange(
                exe, root / parent, root / name, dict(changes=changes), bpe, api
            )
        assert (
            summary["designs"]["remove"]["revision"]
            == summary["designs"]["passive"]["revision"]
        )
        assert summary["edits"]["value"]["impact"]["routes_unchanged"]
        assert summary["edits"]["value"]["impact"]["bom"] == ["fa_R1"]
        assert summary["edits"]["swap"]["impact"]["nets"] == ["AOUT", "BOUT"]
        assert summary["edits"]["driver"]["impact"]["bom"] == ["phy_U3"]
        summary["edits"]["moved"] = exchange(
            exe,
            root / "passive",
            root / "moved",
            dict(shifts=[dict(id="fa_R1", delta_um=[100, 0])], budget=3000),
            bpe,
            api,
        )
        summary["controls"] = refusals(exe, root, api)
        summary["pin_sample"] = controller_trials(exe, root, api, bpe)
        summary["daily"] = {}
        for name, binary, request in [
            ("old", before, base),
            ("compact", exe, base),
            ("detail", exe, dict(base, detail=True)),
        ]:
            if binary is None:
                continue
            wire = []
            start = perf_counter()
            reply = run(request, exe=binary, strict=False, wire=wire)
            duration = perf_counter() - start
            assert bool(reply.get("ok")) == (name != "old")
            summary["daily"][name] = dict(
                seconds=duration,
                executable=sha(binary),
                calls=1,
                input_sha256=sha256(enc(request)).hexdigest(),
                error=reply.get("error"),
                **api.cost(wire, bpe),
            )
    summary["after"] = api.fingerprint(exe)
    assert frozen == summary["after"]
    save(root / "summary.json", summary)
    for family in ("designs", "edits"):
        for name, stats in summary[family].items():
            assert set(stats["checks"].values()) == {"PASS"}, (
                family,
                name,
                stats["checks"],
            )
    print(
        "verified", len(summary["designs"]), len(summary["edits"]), frozen["executable"]
    )
