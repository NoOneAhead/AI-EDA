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


def carrier_controls(exe, root):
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
    return dict(rejected=errors)


def high_input(target):
    changes = [
        dict(op="set", id=x["id"], param="supply_v", value=5)
        for x in target["brief"]["instances"]
        if x["module"] in ("spi_host", "sar_pair")
    ]
    return patched(target, changes), dict(changes=changes)


def separate_output(q):
    (cpu,) = [deepcopy(r) for r in q["brief"]["instances"] if r["module"] == "spi_host"]
    cpu["requires"] = "=1.1.0"
    cpu["params"]["external_rail"] = "independent"
    changes = [dict(op="remove", id=cpu["id"]), dict(op="add", instance=cpu)]
    return patched(q, changes), dict(changes=changes)


def rejected_power(exe, folder, q, bpe, api):
    save(folder / "input.json", q)
    t = perf_counter()
    wire = []
    result = run(q, folder / "package", exe=exe, strict=False, wire=wire)
    elapsed = perf_counter() - t
    save(folder / "brief.json", result)
    assert (
        not result["ok"]
        and "power_or_thermal" in result["holds"]
        and not (folder / "package").exists()
    ), result
    assert not result["artifacts"] and result["independent_review"] == "UNKNOWN"
    return dict(
        executable=sha(exe),
        calls=1,
        input_sha256=sha256(enc(q)).hexdigest(),
        power=result["power"],
        seconds=elapsed,
        **api.cost(wire, bpe),
    )


def replay_copper(exe, root):
    """Rebuild archived single-variable and stack changes from the exact delivered copper."""
    from math import isclose

    record = read(root / "fixed-copper.json")
    library = Path("library/laminate")
    stock = library / "four_heavy.json"
    assert sha(stock) == record["extension_sha256"]
    assert sha(library / "heavy.json") == record["process_sha256"]
    entries = {v["entry"]: v for v in read(stock)["choices"]}
    calls = 0
    for group in record["comparisons"]:
        folder = root / group["source"] / "package"
        live = read(folder / "design.json")
        assert read(folder / "receipt.json")["revision"] == group["revision"]
        assert (
            live["key"] == group["source_board"]
            and fab.geo.canonical(live["routes"]) == group["routes_sha256"]
        )
        case = live["mixed_cases"]["cases"][group["case"]]["conditions"]
        assert fab.geo.canonical(case) == group["conditions_sha256"]
        for row in group["rows"]:
            board = dict(live["board"], copper=row["copper_um"])
            if row["entry"] is not None:
                deck = entries[row["entry"]]
                assert deck["copper_um"] == board["copper"]
                board["dielectric"] = deck["dielectric_um"]
            assert board["dielectric"] == row["dielectric_um"]
            c = dict(
                case, pitch_um=row["pitch_um"], plane_refinement=row["plane_refinement"]
            )
            q = dict(op="rail_audit", board=board, routes=live["routes"], conditions=c)
            assert sha256(enc(q)).hexdigest() == row["query_sha256"]
            result = run(q, strict=False, exe=exe)
            assert (
                result["board"] == row["board"]
                and result["converged"]
                and abs(result["balance_w"]) < 1e-7
            )
            assert result["ok"] == row["ok"] and not result["measured"]
            assert result["hotspot"][:2] == row["hotspot"][:2]
            for field in ("max_rise_k", "copper_w"):
                assert isclose(result[field], row[field], abs_tol=1e-9)
            calls += 1
    assert calls == record["calls"]
    return dict(calls=calls, executable=sha(exe), measured=False)


def thermal_controls(root, separate):
    folder = root / "package"
    spec = read(folder / "request.json")
    errors = {}
    mutations = {
        "lost_external_current": lambda d, s: next(
            x
            for x in d["mixed_cases"]["cases"][0]["conditions"]["loads"]
            if x["sink"][0].split(".")[0]
            == d["mixed_cases"]["cases"][0]["conditions"]["loads"][0]["source"][
                0
            ].split(".")[0]
        ).update(amps=0.001),
        "wrong_rise_limit": lambda d, s: d["source"]["common"].update(
            max_temperature_rise_c=40
        ),
        "missing_screen": lambda d, s: s["thermal_sensitivity"]["rows"].clear(),
        "changed_hotspot": lambda d, s: s["thermal_sensitivity"]["rows"][0][
            "hotspot"
        ].__setitem__(2, 0),
        "stale_copper": lambda d, s: s["thermal_sensitivity"].update(
            after_access="0" * 64
        ),
        "false_mesh_claim": lambda d, s: s["thermal_sensitivity"].update(
            mesh_qualified=True
        ),
    }
    if separate:
        mutations.update(
            {
                "tied_outputs": lambda d, s: d["schematic"]["nets"]["VCC"].extend(
                    d["schematic"]["nets"]["VEXT"]
                ),
                "dropped_preload": lambda d, s: d["schematic"]["bom"].pop(
                    d["port"]["external_output"]["preload"]
                ),
                "lost_regulator_heat": lambda d, s: d["mixed_cases"]["cases"][0][
                    "conditions"
                ]["watts"].update({d["port"]["external_output"]["reg"] + ".1": 0}),
            }
        )
    else:
        mutations.update(
            {
                "stale_width": lambda d, s: s["thermal_search"]["trials"][-1]["widths"][
                    0
                ].update(to_um=1),
                "stale_via": lambda d, s: s["thermal_search"]["trials"][-1][
                    "tap"
                ].update(at_um=[0, 0]),
                "stale_approval": lambda d, s: s["thermal_search"].update(
                    adopted=False
                ),
            }
        )
    for name, change in mutations.items():
        live, src, review = [
            read(folder / (k + ".json")) for k in ("design", "source", "review")
        ]
        change(live, src)
        src["mixed_cases"] = deepcopy(live["mixed_cases"])
        try:
            module_readback.thermal_readback(spec, live, src, review)
        except (AssertionError, KeyError, ValueError):
            errors[name] = True
        else:
            raise AssertionError(name)
    return errors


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
        assert cost["seconds"] < q["common"]["budget"]["time_s"]
        if "peak_rss_sampled" in cost:
            assert cost["peak_rss_sampled"] < q["common"]["budget"]["rss_mib"] * 2**20
        save(folder / "brief.json", answer)
        audited = api.audit(folder / "package", folder / "independent.json")
        assert audited["revision"] == answer["revision"]
        save(folder / "audit.json", audited)
        summary["designs"][name] = dict(
            revision=audited["revision"],
            cost=cost,
            input_sha256=sha256(enc(q)).hexdigest(),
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
                    thermal=audited.get("thermal"),
                )
            ),
        )
        print(name, summary["designs"][name]["checks"], flush=True)

    if with_can:
        base, target, step = carrier_inputs()
        project("acquisition", base)
        project("attached", target)
        high, up = high_input(target)
        split, branch = separate_output(high)
        project("high_input", high)
        project("separate", split)
        controls = carrier_controls(exe, root)
        summary["combined"] = controls
        for name, independent in [("high_input", False), ("separate", True)]:
            brief = read(root / name / "brief.json")
            probe = summary["designs"][name]["thermal"]["sensitivity"]
            assert probe["status"] == brief["thermal_sensitivity"]["status"]
            assert ("external_output" in brief) == independent
            if probe["status"] == "FAIL":
                assert brief["risk"] == "thermal_mesh_limit_exceeded"
            assert brief["production"] is False and brief["measured"] is False
            controls[name] = thermal_controls(root / name, independent)
        save(root / "direct.json", summary)
        # Independent sessions with separate child directories. All edits
        # must reproduce the complete direct package before rollback counts.
        from concurrent.futures import ThreadPoolExecutor

        jobs = [
            ("acquisition", "attached", step),
            ("attached", "high_input", up),
            ("high_input", "separate", branch),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = {
                name: pool.submit(
                    exchange, exe, root / parent, root / name, patch, bpe, api
                )
                for parent, name, patch in jobs
            }
            for name, future in runs.items():
                summary["edits"][name] = future.result()
                save(root / "session-index.json", summary)
                print("edit", name, flush=True)
        if before:
            controls["before"] = rejected_power(
                before.resolve(), root / "before", high, bpe, api
            )
            assert (
                controls["before"]["input_sha256"]
                == summary["designs"]["high_input"]["input_sha256"]
            )
        strict = deepcopy(high)
        strict["common"]["max_temperature_rise_c"] = 10
        controls["lower_limit"] = rejected_power(
            exe, root / "lower_limit", strict, bpe, api
        )
        blocked = read(root / "lower_limit/brief.json")
        assert (
            blocked["thermal_search"]["adopted"] is False
            and blocked["thermal_search"]["limit_k"] == 10
        )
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


def direct_options(exe, root, case, api, bpe):
    """Measure independent one-shot project calls with the same explicitly allowed changes."""
    q = read(root / case / "input.json")
    rows = []
    for i, choice in enumerate(q["choices"]):
        resolved = deepcopy(q["package"])
        brief = resolved["brief"]
        (host,) = [v for v in brief["instances"] if v["module"] == "spi_host"]
        host.setdefault("params", {})["external_rail"] = choice["external_rail"]
        brief.pop("laminate_entry", None)
        brief.update({k: v for k, v in choice.items() if k != "external_rail"})
        dest = root / "direct" / case / str(i)
        save(dest / "input.json", resolved)
        reply, stats = api.measure(exe, resolved, dest / "package", bpe)
        save(dest / "brief.json", reply)
        row = dict(
            choice=i,
            cost=stats,
            input_sha256=sha256(enc(resolved)).hexdigest(),
            revision=reply.get("revision"),
            board=reply.get("board"),
            status=reply["status"],
            sensitivity=reply.get("thermal_sensitivity"),
        )
        rows.append(row)
        save(root / "direct" / case / "calls.json", rows)
        print(case, i, row["status"], row["sensitivity"], flush=True)
    return rows


def stack_controls(exe, root, q):
    def case(name, change):
        source = deepcopy(q)
        change(source)
        dest = root / name
        start = perf_counter()
        out = run(source, dest, exe=exe, strict=False)
        assert not out.get("ok") and not out.get("written") and not dest.exists()
        return dict(
            input_sha256=sha256(enc(source)).hexdigest(),
            seconds=perf_counter() - start,
            error=out.get("error"),
            status=out.get("status"),
            rows=out.get("trials"),
        )

    def unavailable(r):
        r["choices"] = [
            dict(r["choices"][0], copper_um=[35, 70, 70, 35]),
            dict(r["choices"][0], laminate_entry=11),
        ]

    controls = {
        name: case(name, change)
        for name, change in (
            ("rail", lambda r: r["choices"][0].update(external_rail="parallel")),
            ("coordinates", lambda r: r["choices"][0].update(at=[1000, 1000])),
            (
                "old",
                lambda r: next(
                    x
                    for x in r["package"]["brief"]["instances"]
                    if x["module"] == "spi_host"
                ).update(requires="=1.0.0"),
            ),
            (
                "duplicate",
                lambda r: r["choices"].append(dict(r["choices"][0], laminate_entry=37)),
            ),
            ("unsupported", unavailable),
            ("drill", lambda r: r.update(min_drill_margin_um=7)),
            ("time", lambda r: r["package"]["common"]["budget"].update(time_s=1)),
        )
    }
    assert all(
        controls[k]["error"] for k in ("rail", "old", "coordinates", "duplicate")
    )
    assert all(
        r["reason"] == "drill_margin" and r["status"] == "FAIL"
        for r in controls["drill"]["rows"]
    )
    assert all(
        r["reason"] == "material_unavailable" and r["status"] == "UNKNOWN"
        for r in controls["unsupported"]["rows"]
    )
    assert controls["time"]["status"] == "time_budget"
    assert all(r["status"] == "UNKNOWN" for r in controls["time"]["rows"])
    save(root / "controls.json", controls)
    return controls


def stack_audit(exe, root, case, api):
    """Verify the selected package, mismatches, and every fresh fine-grid solution."""
    path = root / case
    folder = path / "package"
    q = read(path / "input.json")
    reply = read(path / "brief.json")
    frozen = api.fingerprint(exe)
    record = read(path / "cost.json")
    assert record["frozen"] == frozen
    assert record["input_sha256"] == sha256(enc(q)).hexdigest()
    assert reply["ok"] and reply["written"] and reply["independent_review"] == "UNKNOWN"
    report = api.audit(folder, path / "independent.json")
    save(path / "audit.json", report)
    print(
        case,
        {k: v["status"] for k, v in report["checks"].items()},
        report["stack"],
        flush=True,
    )
    save(path / "rejected.json", stack_history_checks(path, report))
    replay = api.replay_meshes(exe, folder, report)
    save(path / "meshes.json", replay)
    assert replay["status"] == "screened" and all(
        r["replay_agrees"] for r in replay["rows"]
    )
    assert frozen == api.fingerprint(exe)
    return report


def stack_history_checks(path, report):
    folder = path / "package"
    q = read(path / "input.json")
    reply = read(path / "brief.json")
    history, index, live, source, review = [
        read(folder / (name + ".json"))
        for name in ("stack", "receipt", "design", "source", "review")
    ]
    selected = history["selected"]
    assert selected == reply["selected"] and q == history["request"]
    assert report["revision"] == reply["revision"] and report["board"] == reply["board"]
    row = history["trials"][selected]
    assert row["rise_margin_k"] == reply["rise_margin_k"]
    for s, trial in zip(reply["trials"], history["trials"], strict=True):
        assert all(trial[k] == v for k, v in s.items())
    rejected = []
    controls = [
        ("missing_case", lambda h, r: r["samples"].pop()),
        (
            "duplicate_pitch",
            lambda h, r: r["samples"][1]["rows"].__setitem__(
                1, r["samples"][1]["rows"][0]
            ),
        ),
        ("stale_copper", lambda h, r: r["samples"][1].update(after_access="stale")),
        (
            "inflated_margin",
            lambda h, r: r.update(drill_margin_um=r["drill_margin_um"] + 1),
        ),
        ("wrong_core", lambda h, r: r["dielectric_um"].__setitem__(1, 1)),
        ("erase_peak", lambda h, r: r.update(peak_k=0)),
        (
            "unauthorized_load",
            lambda h, r: h["request"]["package"]["common"].update(
                max_temperature_rise_c=50
            ),
        ),
        (
            "different_option",
            lambda h, r: h.update(
                selected=(selected + 1) % len(h["trials"])
                if len(h["trials"]) > 1
                else 1
            ),
        ),
    ]
    if q.get("stress_cases"):
        controls.extend(
            [
                ("missing_stress", lambda h, r: r["stresses"].pop()),
                ("partial_grid", lambda h, r: r["stresses"][0]["samples"].pop()),
                (
                    "repeated_corner",
                    lambda h, r: r["stresses"][0]["samples"][1].update(case=0),
                ),
                ("changed_cooling", lambda h, r: r["stresses"][0].update(h_w_m2k=0)),
                (
                    "changed_foil",
                    lambda h, r: r["stresses"][0]["copper_um"].__setitem__(0, 0),
                ),
                (
                    "voltage_fail",
                    lambda h, r: r["stresses"][0]["samples"][0].update(
                        min_drop_margin_mv=-1
                    ),
                ),
                (
                    "invented_margin",
                    lambda h, r: r.update(rise_margin_k=r["rise_margin_k"] + 1),
                ),
                (
                    "relaxed_limit",
                    lambda h, r: h["request"]["stress_cases"][0].update(max_rise_c=90),
                ),
            ]
        )
        for j, t in enumerate(history["trials"]):
            if t.get("stresses") and t["status"] == "FAIL":
                controls.append(
                    (
                        f"false_refusal_{j}",
                        lambda h, r, j=j: h["trials"][j].update(reason="other"),
                    )
                )
    if q.get("contact_grids_um"):
        controls.extend(
            [
                ("partial_contacts", lambda h, r: r["contacts"].pop()),
                ("wrong_child", lambda h, r: r["contacts"][0].update(child_pitch_um=1)),
                (
                    "wrong_hotspot",
                    lambda h, r: r["contacts"][0].update(
                        hotspot_region_um=[0, 0, 1, 1]
                    ),
                ),
                ("stale_reserve", lambda h, r: r.update(contact_peak_k=0)),
                (
                    "invented_contact_failure",
                    lambda h, r: r.update(status="FAIL", reason="contact_dc_drop"),
                ),
                (
                    "refined_drop",
                    lambda h, r: r["contacts"][0].update(min_drop_margin_mv=-1),
                ),
            ]
        )
        if q.get("stress_cases"):
            controls.append(
                (
                    "missing_stress_contact",
                    lambda h, r: r["stresses"][0]["contacts"].pop(),
                )
            )
    for name, change in controls:
        other = deepcopy(history)
        change(other, other["trials"][selected])
        try:
            module_readback.stack_selection(other, index, live, source, review)
        except AssertionError:
            rejected.append(name)
        else:
            raise AssertionError(name)
    return rejected


def compare_options(root, case, api):
    """Match every routed alternative against a fresh direct call, including rejected cases."""
    path = root / case
    stack = read(path / "package/stack.json")
    receipt = read(path / "package/receipt.json")
    direct = root / "direct" / case
    records = read(direct / "calls.json")
    for trial, run in zip(stack["trials"], records, strict=True):
        assert run["choice"] == trial["choice"] and run["board"] == trial["key"]
        folder = direct / str(run["choice"]) / "package"
        assert (
            sha256(enc(read(folder.parent / "input.json"))).hexdigest()
            == run["input_sha256"]
        )
        source = read(folder / "source.json")
        live = read(folder / "design.json")
        review = read(folder / "review.json")
        assert source["thermal_sensitivity"] == trial["samples"][0]
        assert trial["parts"] == len(live["board"]["parts"])
        assert trial["drill_margin_um"] == live["drill_design"]["margin_um"]
        assert trial["dielectric_um"] == live["board"]["dielectric"]
        for sample in trial["samples"]:
            i = sample["case"]
            module_readback.check_probe(
                live,
                review,
                sample,
                i,
                review["power"]["cases"][i]["rise_k"],
                stack["request"]["package"]["common"]["max_temperature_rise_c"],
            )
        if trial["status"] == "screened":
            assert run["revision"] == trial["revision"]
        if trial["choice"] == stack["selected"]:
            base = read(folder / "receipt.json")
            assert receipt["revision"] == base["revision"] == run["revision"]
            assert set(receipt["entries"]) - set(base["entries"]) == {"stack.json"}
            assert all(
                receipt["entries"][k] == v == sha(folder / k)
                for k, v in base["entries"].items()
            )
            run["identical_entries"] = len(base["entries"])
        proof = api.audit(folder)
        run["checks"] = {k: v["status"] for k, v in proof["checks"].items()}
        run["audit_s"] = proof["seconds"]
    save(path / "direct.json", records)
    return records


def edit_meshes(exe, parent, api):
    folder = parent / "edit/cold"
    head = read(folder / "receipt.json")
    assert head["parent"] == read(parent / "package/receipt.json")["revision"]
    source = read(parent / "package/source.json")
    pitches = [r["pitch_um"] for r in source["thermal_sensitivity"]["rows"]]
    replay = api.replay_meshes(exe, folder, head, pitches=pitches)
    assert replay["board"] != read(parent / "package/receipt.json")["board"]
    save(parent / "edit/meshes.json", replay)
    return replay


def run_stack(exe, path, q, api, bpe, frozen):
    save(path / "input.json", q)
    reply, stats = api.measure(exe, q, path / "package", bpe)
    save(path / "brief.json", reply)
    save(
        path / "cost.json",
        dict(
            frozen=frozen,
            tokenizer="o200k_base" if bpe else None,
            cost=stats,
            input_sha256=sha256(enc(q)).hexdigest(),
        ),
    )
    assert frozen == api.fingerprint(exe)
    return reply


def stack_study(
    exe,
    root,
    api,
    corpus=Path("output/composition-modules/portfolio-study"),
    *,
    before=None,
):
    """Repeat the archived search inputs, native replay, standalone builds and refusal tests."""
    if not __debug__ or root.exists() or not (corpus / "freeze.json").is_file():
        raise ValueError(
            "enable assertions and supply a new destination and the frozen study"
        )
    frozen = api.fingerprint(exe)
    save(root / "freeze.json", dict(frozen=frozen))
    bpe = hardware_037.tokenizer()
    for source in sorted(corpus.glob("*/input.json")):
        case = source.parent.name
        path = root / case
        q = read(source)
        if q["op"] != "stack_search":
            continue
        reply = run_stack(exe, path, q, api, bpe, frozen)
        stack_audit(exe, root, case, api)
        cold = read(source.parent / "package/receipt.json")
        assert sha(path / "package/receipt.json") == sha(
            source.parent / "package/receipt.json"
        )
        assert all(sha(path / "package" / k) == v for k, v in cold["entries"].items())
        if (source.parent / "direct.json").exists():
            direct_options(exe, root, case, api, bpe)
            direct = compare_options(root, case, api)
            if before:
                intent = read(root / "direct" / case / "0/input.json")
                out = root / "before" / case / "0/package"
                out.parent.mkdir(parents=True)
                old = api.fingerprint(before)
                reply_old, old_cost = api.measure(before, intent, out, bpe)
                assert old == api.fingerprint(before) and reply_old["ok"]
                receipt = sha(out / "receipt.json")
                assert receipt == sha(root / "direct" / case / "0/package/receipt.json")
                save(
                    path / "before.json",
                    dict(
                        frozen=old,
                        input_sha256=direct[0]["input_sha256"],
                        cost=old_cost,
                        receipt_sha256=receipt,
                        identical_receipt=True,
                    ),
                )
        if (corpus / "local/package/receipt.json").exists() and (
            read(corpus / "local/package/receipt.json")["revision"] == reply["revision"]
        ):
            direct = root / "direct" / case
            save(direct / "freeze.json", dict(frozen=frozen))
            parent = direct / str(reply["selected"])
            intent = read(parent / "input.json")
            (tx,) = [
                x["bind"]["TXD"]
                for x in intent["brief"]["instances"]
                if x["module"] == "can_phy"
            ]
            api.transaction(exe, intent, parent, bpe, tx, local=True)
            edit_meshes(exe, parent, api)
            stack_controls(exe, root, q)
    assert frozen == api.fingerprint(exe)


def variation_controls(exe, root, api, before=None):
    """Bad inputs must be rejected before routing or thermal assembly."""
    import module_heat

    q = read(root / "small/input.json")
    (spec,) = q["stress_cases"]
    live = read(root / "small/package/design.json")
    rail = module_heat.request(live, 0, live["mixed_cases"]["cases"][0]["conditions"])
    rows = {}
    bpe = hardware_037.tokenizer()

    def expect(key, binary, bad, reason):
        wire = []
        start = perf_counter()
        v = run(bad, exe=binary, strict=False, wire=wire)
        assert "error" in v and reason in v["error"], (
            key,
            v.get("status"),
            v.get("error"),
        )
        rows[key] = dict(
            error=v["error"],
            seconds=perf_counter() - start,
            input_sha256=sha256(enc(bad)).hexdigest(),
            executable=sha(binary),
            **api.cost(wire, bpe),
        )

    for key, specs, reason in [
        ("duplicate", [spec, dict(spec, basis="alias")], "duplicate"),
        ("missing_basis", [dict(h_w_m2k=8)], "basis"),
        ("negative_h", [dict(spec, h_w_m2k=-1)], "invalid"),
        ("wrong_layers", [dict(spec, copper_delta_um=[1, 2])], "length"),
        ("too_many", [dict(spec, h_w_m2k=k) for k in range(1, 6)], "at most four"),
        ("override_limit", [dict(spec, max_rise_c=90)], "max_rise_c"),
        ("inject_geometry", [dict(spec, routes=[])], "routes"),
    ]:
        expect(key, exe, dict(q, stress_cases=specs), reason)
    expect("map_type", exe, dict(rail, joule_map=1), "rail audit fields")
    expect(
        "map_model",
        exe,
        dict(
            rail,
            joule_map=True,
            conditions=dict(rail["conditions"], heat_model="refined"),
        ),
        "fixed loads",
    )
    if before:
        for name in ("small", "combo"):
            expect(
                name + "_before",
                before,
                read(root / name / "input.json"),
                "stress_cases",
            )
    save(root / "controls.json", rows)


def variation_audit(path, api, baseline):
    q, brief, record = (read(path / (k + ".json")) for k in ("input", "brief", "cost"))
    assert record["input_sha256"] == sha256(enc(q)).hexdigest()
    assert record["frozen"] == read(path.parent / "freeze.json")["frozen"]
    assert brief["independent_review"] == "UNKNOWN" and not brief["mesh_qualified"]
    assert not brief["measured"] and not brief["qualified"] and not brief["production"]
    if q.get("stress_cases"):
        control = read(path.with_name(path.name + "_control") / "input.json")
        assert q == dict(control, stress_cases=q["stress_cases"])
    folder = path / "package"
    if brief["written"]:
        report = api.audit(folder, path / "independent.json")
        assert all(x["status"] == "PASS" for x in report["checks"].values())
        save(path / "rejected.json", stack_history_checks(path, report))
        save(path / "audit.json", report)
        index = read(folder / "receipt.json")
        assert index["revision"] == read(baseline / "receipt.json")["revision"]
        for k, digest in index["entries"].items():
            if k != "stack.json":
                assert sha(baseline / k) == digest
        if (path / "previous.json").exists():
            old = read(path / "previous.json")
            assert old["input_sha256"] == record["input_sha256"]
            assert old["receipt_sha256"] == sha(folder / "receipt.json")
            assert old["frozen"]["library_json"] == record["frozen"]["library_json"]
        return read(folder / "stack.json")
    assert (
        brief["status"] == "no_validated_stack"
        and not brief["artifacts"]
        and not folder.exists()
    )
    detail = read(path / "detailed.json")["reply"]
    assert all(v == detail[k] for k, v in brief.items() if k != "elapsed_us")
    h = detail["evidence"]
    assert h["selected"] is None and h["request"] == q and not h["time_budget_exceeded"]
    live = read(baseline / "design.json")
    for t in h["trials"]:
        assert t["key"] == live["key"] and t["status"] == "FAIL"
        peaks = [s["nominal_k"] for s in t["samples"]]
        peaks.extend(r["max_rise_k"] for s in t["samples"] for r in s["rows"])
        assert t["peak_k"] == module_readback.stress_peak(q, t, live, max(peaks))
    return h


def variation_study(
    exe,
    root,
    api,
    corpus=Path("output/composition-modules/variation-study"),
    *,
    before=None,
):
    """Rebuild the development searches, local transaction and independent references."""
    import module_heat as heat

    if not __debug__ or root.exists() or not (corpus / "freeze.json").is_file():
        raise ValueError(
            "enable assertions and use a new destination and the frozen study"
        )
    frozen = api.fingerprint(exe)
    save(root / "freeze.json", dict(frozen=frozen))
    bpe = hardware_037.tokenizer()
    prior = corpus.parent / "portfolio-study"
    by_key = {
        read(p)["board"]: p.parent
        for p in prior.glob("*/package/receipt.json")
        if p.parents[1].name in ("small", "reserve", "combo")
    }
    for name, baseline in (
        ("small_control", "small"),
        ("combo_control", "combo"),
        ("small", "reserve"),
        ("combo", "combo"),
    ):
        p = root / name
        q = read(corpus / name / "input.json")
        reply = run_stack(exe, p, q, api, bpe, frozen)
        expected = read(corpus / name / "brief.json")
        assert all(
            reply[k] == v
            for k, v in expected.items()
            if k not in ("elapsed_us", "next")
        )
        if reply["written"]:
            assert sha(p / "package/receipt.json") == sha(
                corpus / name / "package/receipt.json"
            )
        else:
            x, stats = api.measure(exe, dict(q, detail=True), None, bpe)
            save(p / "detailed.json", dict(reply=x, cost=stats))
            assert (
                x["evidence"]
                == read(corpus / name / "detailed.json")["reply"]["evidence"]
            )
        if before and not q.get("stress_cases"):
            old = api.fingerprint(before)
            x, stats = api.measure(before, q, p / "previous", bpe)
            assert old == api.fingerprint(before)
            save(
                p / "previous.json",
                dict(
                    frozen=old,
                    input_sha256=sha256(enc(q)).hexdigest(),
                    cost=stats,
                    reply=x,
                    receipt_sha256=sha(p / "previous/receipt.json"),
                ),
            )
        h = variation_audit(p, api, prior / baseline / "package")
        if q.get("stress_cases"):
            for t in h["trials"]:
                j = t["choice"]
                save(
                    p / f"replay{j}.json", heat.replay(exe, by_key[t["key"]], h, j, api)
                )
            if reply["written"]:
                meshes = api.replay_meshes(exe, p / "package", read(p / "audit.json"))
                assert meshes["status"] == "screened" and all(
                    r["replay_agrees"] for r in meshes["rows"]
                )
                save(p / "meshes.json", meshes)
    variation_controls(exe, root, api, before)
    variation_edit(exe, root, api)
    extra = root / "cooling"
    q = read(corpus / "cooling/input.json")
    out = run_stack(exe, extra, q, api, bpe, frozen)
    assert not out["written"] and not (extra / "package").exists()
    assert out["evidence"] == read(corpus / "cooling/brief.json")["evidence"]
    t = out["evidence"]["trials"][0]
    folder = by_key[t["key"]]
    live = read(folder / "design.json")
    assert t["peak_k"] == module_readback.stress_peak(q, t, live, t["nominal_peak_k"])
    worst = max(t["stresses"][-1]["samples"], key=lambda r: r["max_rise_k"])
    stress = heat.crosscheck(
        exe, folder, q["stress_cases"][-1], api, bpe, pitch=worst["pitch_um"]
    )
    assert (
        stress["same_discretization"] == "matched"
        and abs(stress["native"]["max_rise_k"] - worst["max_rise_k"]) < 1e-6
    )
    save(extra / "crosscheck.json", stress)
    dest = root / "references"
    for path in by_key.values():
        name = path.parent.name
        (scenario,) = read(
            root / ("combo" if name == "combo" else "small") / "input.json"
        )["stress_cases"]
        heat.reference_study(
            exe, prior, name, scenario, dest, api, decompose=name == "combo"
        )
        save(dest / name / "contacts.json", heat.contact_probe(exe, path, api))
        for p in (corpus / "references" / name).glob("*.json"):
            a, b = read(p), read(dest / name / p.name)
            if "joule_sha256" in a:
                for k in (
                    "input_sha256",
                    "receipt_sha256",
                    "joule_sha256",
                    "native",
                    "same_discretization",
                ):
                    assert a[k] == b[k], (name, p.name, k)
                for left, right in zip(a["reference"], b["reference"], strict=True):
                    assert (
                        abs(left["peak_k"] - right["peak_k"]) < 1e-5
                        and left["hotspot"] == right["hotspot"]
                    )
            else:
                for left, right in zip(a["rows"], b["rows"], strict=True):
                    for k in ("input_sha256", "status", "error", "max_rise_k"):
                        assert left.get(k) == right.get(k)
    assert frozen == api.fingerprint(exe)


def variation_edit(exe, root, api):
    """Open the winning declaration as a normal project. Do not reuse the parent's thermal pass."""
    import module_heat as heat

    source = root / "small/package"
    idx = read(source / "receipt.json")
    h = read(source / "stack.json")
    parent = root / "local"
    q = idx["execution"]
    bpe = hardware_037.tokenizer()
    save(parent / "input.json", q)
    x, stats = api.measure(exe, q, parent / "package", bpe)
    assert x["revision"] == idx["revision"]
    entries = read(parent / "package/receipt.json")["entries"]
    assert entries == {k: v for k, v in idx["entries"].items() if k != "stack.json"}
    save(parent / "build.json", dict(frozen=api.fingerprint(exe), reply=x, cost=stats))
    (port,) = [v for v in q["brief"]["instances"] if v["module"] == "rs485"]
    api.transaction(exe, q, parent, bpe, port["bind"]["DIR"], local=True)
    edit_meshes(exe, parent, api)
    stress = heat.replay(exe, parent / "edit/cold", h, h["selected"], api, edited=True)
    save(parent / "edit/stresses.json", stress)
    return edit_reserve(root)


def edit_reserve(root):
    folder = root / "local/edit"
    history = read(root / "small/package/stack.json")
    req = history["request"]
    head = read(folder / "cold/receipt.json")
    assert head["parent"] == history["trials"][history["selected"]]["revision"]
    meshes = read(folder / "meshes.json")
    stress = read(folder / "stresses.json")
    assert (
        head["board"] == meshes["board"] == stress["board"]
        and head["revision"] == meshes["revision"]
    )
    assert (
        meshes["executable"]
        == stress["executable"]
        == read(root / "freeze.json")["frozen"]["executable"]
    )
    review = read(folder / "cold/review.json")
    cases = review["power"]["cases"]
    assert len(meshes["rows"]) == 2 * len(cases)
    assert len(stress["rows"]) == 3 * len(cases) * len(req["stress_cases"])
    assert meshes["status"] == "screened" and review["power"]["ok"]
    peak = max(
        [c["rise_k"] for c in cases]
        + [c["max_rise_k"] for c in meshes["rows"] + stress["rows"]]
    )
    margin = req["package"]["common"]["max_temperature_rise_c"] - peak
    result = dict(
        parent=head["parent"],
        revision=head["revision"],
        peak_k=peak,
        rise_margin_k=margin,
        meets_reserve=margin >= req["min_rise_margin_k"]
        and all(c["ok"] for c in stress["rows"]),
        mesh_qualified=False,
        measured=False,
        qualified=False,
    )
    save(folder / "reserve.json", result)
    return result
