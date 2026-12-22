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
        if op == "constrain":
            assert {"op"} < set(change) <= {"op", "electrical", "access", "layout", "size_mm", "sizing", "layers", "copper_um", "laminate_entry"}
            assert not {"size_mm","sizing"} <= set(change)
            if "sizing" in change:
                q["brief"].pop("size_mm",None)
            if "size_mm" in change:
                q["brief"].pop("sizing",None)
            for key in ("size_mm","sizing","layers","copper_um","laminate_entry"):
                if key in change:
                    q["brief"][key] = deepcopy(change[key])
            for key in ("electrical", "access", "layout"):
                if key in change:
                    assert change[key]
                    field = q["brief"].setdefault(key, {})
                    if key == "electrical":
                        if "outputs" in change[key]:
                            for name in ("output", "load_ohm", "dc_v", "ac"):
                                field.pop(name, None)
                        elif "output" in change[key]:
                            field.pop("outputs", None)
                    field.update(deepcopy(change[key]))
            continue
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
            if "mpn" in row:
                assert change["param"] == "mpn"
                row["mpn"] = change["value"]
            else:
                row.setdefault("params", {})[change["param"]] = change["value"]
        else:
            assert op == "bind"
            if "ports" in change:
                assert set(change) == {"op", "id", "ports"} and change["ports"]
                moves = change["ports"]
            else:
                moves = {change["port"]: change["net"]}
            for pin, net in moves.items():
                key = pin
                if "mpn" in row and key not in row["bind"]:
                    card, _ = module_readback.device(row["mpn"])
                    for pad in card["pins"]:
                        aliases = {str(pad["number"]), pad["name"]}
                        if pin in aliases and aliases.intersection(row["bind"]):
                            (key,) = aliases.intersection(row["bind"])
                            break
                row["bind"][key] = deepcopy(net)
    return q


def retained_parts(old, current, direct, impact, released=()):
    """Re-read parent poses and compare the edited design to a free-placement solve."""
    assert current["schematic"] == direct["schematic"]
    assert current["source"] == direct["source"]

    def parts(d):
        rows = d["board"]["parts"]
        result = {p["id"]: p for p in rows}
        assert len(result) == len(rows)
        return result

    a, b, ref = map(parts, (old, current, direct))
    shared = a.keys() & b.keys()
    assert shared and b.keys() == ref.keys()
    free = set(released)
    assert len(free) == len(released) <= 32 and free < shared
    assert impact.get("released_parts", []) == sorted(free)
    assert len(shared - free) == impact["retained_parts"]
    mode = None
    if old["source"]["material"] != current["source"]["material"]:
        mode = "disabled_material_changed"
    elif old["board"]["size"] != current["board"]["size"]:
        mode = "disabled_outline_changed"
    elif len(old["board"]["copper"]) != 2:
        mode = "placement_only"
    assert impact.get("signal_reuse") == mode
    old_nets, new_nets = [d["schematic"]["nets"] for d in (old, current)]
    prior, routes = [{r["net"]: r for r in d["routes"]} for d in (old, current)]
    assert len(prior) == len(old["routes"]) and len(routes) == len(current["routes"])
    changed = sorted(
        n for n in prior.keys() | routes.keys() if prior.get(n) != routes.get(n)
    )
    assert changed == impact["rerouted"]
    assert [n for n in changed if old_nets.get(n) == new_nets.get(n)] == impact[
        "same_terminals_rerouted"
    ]

    def footprint(part):
        package = deepcopy(part["package"])
        if package:
            package["sites"] = [
                [label, function, xy, land]
                for label, function, _, xy, land in package["sites"]
            ]
        return package

    for key in shared - free:
        for field in ("mpn", "at", "rot", "bottom"):
            assert a[key][field] == b[key][field], (key, field)
        assert footprint(a[key]) == footprint(b[key]), key
    for key, placed in b.items():
        template = dict(ref[key], at=placed["at"], rot=placed["rot"])
        assert template == placed, key
    assert current["board"]["rules"]["fixed"] == direct["board"]["rules"]["fixed"]
    # Probe locations can change. All remaining board constraints still apply.
    assert (
        dict(
            direct["board"],
            parts=current["board"]["parts"],
            probes=current["board"]["probes"],
        )
        == current["board"]
    )


def rechecked_copper(parent, cold, step, src):
    """Independently compare the pre-probe copper, apertures and final artwork."""
    prior = read(parent / "source.json")
    assert len(src["board"]["copper"]) == 2 and step.get("keep_placement") is True
    assert src["source"]["material"] == prior["source"]["material"]
    assert src["routes"] == prior["routes"] and src["expanded"] == 0
    assert src.get("bypass") == prior.get("bypass")
    expected = deepcopy(prior["board"])
    changed, masks = [], []
    for old, new in zip(expected["parts"], src["board"]["parts"], strict=True):
        if old["mpn"] == new["mpn"]:
            continue
        ref = old["id"]
        changed.append(ref)
        packages = [module_readback.device(p["mpn"], p)[0]["package"] for p in (old, new)]
        assert packages[0] == packages[1]
        old["mpn"] = new["mpn"]
        a, b = old["package"], new["package"]
        for key in ("source", "kind"):
            a[key] = b[key]
        for name, pad in a["lands"].items():
            mask = b["lands"][name]["mask"]
            if mask != pad["mask"]:
                masks.append(dict(ref=ref, pad=name, before=pad["mask"], after=mask))
                pad["mask"] = mask
    assert changed and sorted(changed) == sorted(step["release_placement"])
    assert expected == src["board"]
    before, after = [read(folder / "design.json") for folder in (parent, cold)]
    files = {}
    for folder in (parent, cold):
        files[folder] = {
            f.name: sha(f)
            for f in (folder / "cam").iterdir()
            if f.suffix in (".gbr", ".drl") or f.name == "placement.csv"
        }
    artwork = files[parent]
    assert artwork.keys() == files[cold].keys()
    different = sorted(k for k in artwork if artwork[k] != files[cold][k])
    # An access edit can still alter probes after the pre-probe comparison.
    final = before["routes"] == after["routes"]
    if final:
        assert not set(different) - ({"Mask1.gbr", "Mask2.gbr"} if masks else set())
    return dict(
        parts=changed, masks=masks, final_routes_equal=final,
        changed=different, equal=sorted(artwork.keys() - set(different)),
    )


def audit_edit(root, session='edit', *, log=None, parent_root=None):
    """Verify the branch hash, original and updated declarations, artwork and undo."""
    if log is None:
        log = read(root / session / "session.json")
    assert log["parent"].isascii() and log["parent"].isidentifier()
    parent = (parent_root or root.parent) / log["parent"] / "package"
    cold = root / session / "cold"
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
        assert index["execution"] == head["execution"]
        change = log["preview"]["impact"]
        if "release_placement" in step:
            released = step["release_placement"]
            assert step.get("keep_placement") is True and isinstance(released, list) and released
        if step.get("keep_placement") is True:
            retained_parts(old, d, direct, change, step.get("release_placement", ()))
        else:
            assert direct == d and physical == index["revision"]
            assert index["entries"] == head["entries"]
        fields = [v["execution"]["brief"] for v in (before, head)]
        delta = {
            k: dict(before=fields[0].get(k), after=fields[1].get(k))
            for k in ("layers", "size_mm", "sizing", "copper_um", "laminate_entry") if fields[0].get(k) != fields[1].get(k)
        }
        if old["board"]["size"]!=d["board"]["size"] and any("sizing_index" in v for v in (head,before)):
            delta["resolved_um"]=dict(before=old["board"]["size"],after=d["board"]["size"])
        assert change.get("board", {}) == delta
        for key in ("electrical", "access", "layout"):
            a, b = (v.get(key, {}) for v in fields)
            assert change.get(key, {}) == {
                k: dict(before=a.get(k), after=b.get(k))
                for k in a.keys() | b.keys() if a.get(k) != b.get(k)
            }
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
    if "layout" in brief:
        import connector_readback
        connector_readback.verify(cold,brief,d,head)
    if "size_mm" not in brief:
        import outline_readback
        outline_readback.verify(cold,brief,d,head)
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
    from outline_readback import physical as check_physical

    layout_evidence = check_physical(cold, d, src, head)
    if head["engine"] == "mixed_capture":
        import composition
        import mixed_050

        assert "changes" in step
        if step.get("keep_placement") is True:
            # The unplaced request and its logical binding must match a free solve.
            for key in ("request","source","schematic","port","bypass","pin_map"):
                assert src[key] == direct_src[key], key
        else:
            assert src == direct_src
        # Cold replay binds the parent's actual poses through the step and receipt.
        identity["physical_revision"] = physical
        evidence = composition.inspect(cold, src, brief)
        evidence.update(layout_evidence)
        cases = mixed_050.check(src, review, len(evidence["ports"]))
        return dict(
            identity=identity,
            readback=evidence,
            solved=cases,
            fabrication=fab.inspect(d, files, src, identity, cold, True, ".", True),
        )
    modules = module_readback.inspect(brief, d, head)
    if src.get("cleanup", {}).get("copper_rechecked"):
        modules["copper_rechecked"] = rechecked_copper(parent, cold, step, src)
    if "rail_screen" in brief.get("electrical", {}):
        from module_screen import verify_review

        verify_review(d, src, review, head)
    return dict(
        identity=identity,
        modules=modules,
        **layout_evidence,
        drawing=drawing(cold),
        artwork=cam_022.verify(cold / "cam", d["board"], d["routes"], lib),
        fabrication=fab.inspect(d, files, src, identity, cold, True, ".", True),
    )


def _edit_checks(proof):
    checks = proof["fabrication"]
    return {
        k: row["status"]
        for k, row in dict(
            checks["checks"],
            l2=checks["l2"],
            geometry=checks["geometry_drc"],
            cam=checks["cam"],
        ).items()
    }


def exchange(exe, parent, root, step, bpe, api, session="edit"):
    folder = root / session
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
            opened = c.open_detail(q)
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
    proof = audit_edit(root, session)
    elapsed = perf_counter() - t
    save(folder / "independent.json", proof)
    return dict(
        revision=rev,
        restored=base,
        mcp=log["mcp"],
        cold=log["cost"],
        independent_s=elapsed,
        files=len(read(folder / "cold/receipt.json")["entries"]),
        checks=_edit_checks(proof),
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
            original = c.open_detail(q)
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


def missing_load_model(exe, q):
    """Keep exercising the old refusal after the library gains this load."""
    from tempfile import TemporaryDirectory
    from shutil import copytree
    import json

    with TemporaryDirectory() as tmp:
        local = copytree("library", Path(tmp) / "library")
        path = local / "system/peripheral_loads.json"
        loads = read(path)
        (part,) = [row["params"]["driver"] for row in q["brief"]["instances"]
                   if "driver" in row.get("params", {})]
        loads["devices"].pop(part, None)
        path.write_bytes((json.dumps(loads, ensure_ascii=False, indent=2) + "\n").encode())
        path.with_suffix(".sha256").write_bytes((sha(path) + "\n").encode())
        reply = run(q, exe=exe, strict=False, library=local)
        assert "peripheral load model " + part in str(reply)
        return reply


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
        if name == "missing_load_model":
            response = missing_load_model(exe, dict(q, detail=True))
        else:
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
            if "dielectric_from_entry" in row:
                # A crossed trial varies dielectric on frozen tracks. Never
                # present it as an available laminate or a production board.
                assert row["entry"] is None and row["sensitivity_only"] is True
                deck = entries[row["dielectric_from_entry"]]
                assert board["copper"] != deck["copper_um"]
                assert any(e["copper_um"] == board["copper"] for e in entries.values())
                board["dielectric"] = deck["dielectric_um"]
            elif row["entry"] is not None:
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
        host = module_readback.rail_provider(brief["instances"])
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
                    if x.get("module") == "spi_host"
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
    for trial, record in zip(stack["trials"], records, strict=True):
        assert record["choice"] == trial["choice"] and record["board"] == trial["key"]
        folder = direct / str(record["choice"]) / "package"
        assert (
            sha256(enc(read(folder.parent / "input.json"))).hexdigest()
            == record["input_sha256"]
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
            assert record["revision"] == trial["revision"]
        if trial["choice"] == stack["selected"]:
            base = read(folder / "receipt.json")
            assert receipt["revision"] == base["revision"] == record["revision"]
            assert set(receipt["entries"]) - set(base["entries"]) == {"stack.json"}
            assert all(
                receipt["entries"][k] == v == sha(folder / k)
                for k, v in base["entries"].items()
            )
            record["identical_entries"] = len(base["entries"])
        proof = api.audit(folder)
        record["checks"] = {k: v["status"] for k, v in proof["checks"].items()}
        record["audit_s"] = proof["seconds"]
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
    (port,) = [v for v in q["brief"]["instances"] if v.get("module") == "rs485"]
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


def two_face_inputs():
    """Named development declarations. Controls and edits are counted separately."""

    def example(name):
        return read(Path("examples/composition") / (name + ".json"))

    def part(key, module, **ports):
        return dict(id=key, module=module, requires="=1.0.0", bind=ports)

    def rc(key, a, b):
        return part(key, "rc", IN=a, OUT=b, GND="GND")

    def extend(base, *rows):
        q = deepcopy(base)
        q["brief"]["instances"].extend(rows)
        return q

    def replace(base, key, **ports):
        q = deepcopy(base)
        (row,) = (x for x in q["brief"]["instances"] if x["id"] == key)
        row["bind"].update(ports)
        return q

    def chain(base, key, net, new, name="filter"):
        return extend(replace(base, key, IN=new), rc(name, net, new))

    cases = {name: example(name) for name in ("passive", "divider", "buffer", "bus", "controller")}
    single = example("passive")
    single["brief"]["instances"] = [part("io", "header", P="IN", Q="OUT", GND="GND")]
    cases["one_filter"] = extend(single, rc("stage", "IN", "OUT"))
    cases["two_poles"] = chain(cases["one_filter"], "stage", "IN", "MID")
    cases["asymmetric"] = chain(cases["passive"], "fa", "AIN", "MID")
    cases["both_cascaded"] = chain(cases["asymmetric"], "fb", "BIN", "MIDB", "second")
    cases["divided"] = extend(
        replace(cases["divider"], "ext", Q="OUT"), rc("filter", "CENTRE", "OUT")
    )
    cases["buffer_filter"] = chain(cases["buffer"], "amp", "IN", "FILTERED")
    cases["buffer_load"] = extend(
        replace(cases["buffer"], "amp", OUT="DRIVE"), rc("load", "DRIVE", "OUT")
    )
    cases["buffer_both"] = chain(cases["buffer_load"], "amp", "IN", "FILTERED")
    bias = part("bias", "input", IN="BIAS", GND="GND")
    for stage in ("inverting", "noninverting", "lowpass"):
        board = example("buffer")
        board["brief"]["instances"].pop()
        amp = part("amp", stage, VCC="V5", IN="IN", OUT="OUT", BIAS="BIAS", GND="GND")
        amp["requires"] = "=1.0.1"
        cases[stage] = extend(board, bias, amp)
    cases["bus_filter"] = extend(
        replace(cases["bus"], "drive", IN="CONTROL"), rc("filter", "CONTROL", "DIR")
    )
    connector = part("line", "header", P="A", Q="B", GND="GND")
    cases["bus_port"] = extend(cases["bus"], connector)
    cases["bus_filter_port"] = extend(cases["bus_filter"], connector)
    cases["dual"] = example("request")
    cases["dual"]["brief"]["layers"] = 2
    return cases


def _two_face_ports(exe, q, frozen):
    """Read the open nets in the same session without requesting the complete design."""
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = branch_048.Client(proc)
            blocked = client.call(q)
            step = deepcopy(blocked["next"])
            assert step["op"] == "project_read" and step["diagnostic"] == {"view": "ports"}
            step["diagnostic"]["nets"] = blocked["open"]
            reply = client.call(step)
            return dict(
                frozen=frozen, blocked=blocked, read=step, reply=reply, transport=client.rows
            )
        finally:
            proc.stdin.close()


def _check_ports(session, detail, frozen):
    d = detail["design"]
    blocked, step, reply = (session[k] for k in ("blocked", "read", "reply"))
    assert session["frozen"] == frozen and not blocked["ok"] and not blocked["artifacts"]
    assert reply["project_status"] == "blocked" and not reply["artifacts"]
    diag = reply["diagnostic"]
    assert diag["board"] == d["solution"]["key"]
    assert diag["diagnostic_sha256"] == step["diagnostic_sha256"] == blocked["next"]["diagnostic_sha256"]
    assert blocked["open"] == detail["open"] == step["diagnostic"]["nets"]
    assert set(diag["pads_um_layer"]) == set(detail["open"])
    for net, pads in diag["pads_um_layer"].items():
        assert sorted(pads) == sorted(d["schematic"]["nets"][net])


def _check_layers(live, q):
    board = live["board"]
    assert len(board["copper"]) == q["brief"]["layers"]
    if q["brief"]["layers"] == 2:
        assert not board["planes"] and board["copper"] == q["brief"].get("copper_um", [35, 35])
        assert all(v["last"] == 2 for r in live["routes"] for v in r["vias"])


def _two_face_loads(base):
    """Alternate operating points, never substitutions for the frozen dual request."""
    host, = [r for r in base["brief"]["instances"] if r["module"] == "spi_host"]
    probes = {}
    for ma in (10, 20):
        step = dict(op="set", id=host["id"], param="external_ma", value=ma)
        probes[f"load{ma}"] = patched(base, [step])
    for label, voltage, tolerance in [("rail410", 4.1, 0.02), ("rail425", 4.25, 0.05)]:
        changes = [
            dict(op="set", id=row["id"], param=param, value=value)
            for row in base["brief"]["instances"]
            for param, value in [("supply_v", voltage), ("input_tolerance", tolerance)]
        ]
        probes[label] = patched(base, changes)
    return probes


def _two_face_foil(root, api, exe=None, bpe=None, *, design="dual"):
    """Replay both accepted board geometry and a rejected width proposal as sensitivities."""
    from math import isclose

    path = root / design
    detail = read(path / "blocked.json")
    live, review = detail["design"], detail["review"]
    deck = live["solution"]
    event = live["thermal_search"]
    assert not event["adopted"] and not detail["artifacts"] and not detail["open"]
    assert event["original"] == module_readback.canonical(deck["routes"])
    (trial,) = [x for x in event["trials"] if "max_rise_k" in x]
    assert not trial["ok"] and trial["holds"]
    # The installed routes remain unchanged. Reconstruct exactly the rejected trial.
    widened = deepcopy(deck["routes"])
    for edit in trial["widths"]:
        (r,) = [r for r in widened if r["net"] == edit["net"]]
        idx = str(edit["edge"])
        widths = r.setdefault("width_um", {})
        assert widths.get(idx, deck["board"]["rules"]["width_um"][r["net"]]) == edit["from_um"]
        assert edit["from_um"] < edit["to_um"] <= deck["board"]["rules"]["power"]["spread_max_um"]
        widths[idx] = edit["to_um"]
    assert module_readback.canonical(widened) == trial["proposed"]
    original = review["candidate"]
    output = path / "foil.json"
    frozen = read(root / "freeze.json")["frozen"]
    if exe:
        assert frozen == api.fingerprint(exe)
        record = dict(frozen=frozen)
    else:
        record = read(output)
        assert record["frozen"] == frozen

    def measure(key, q):
        digest = sha256(enc(q)).hexdigest()
        if exe:
            answer, cost = api.measure(exe, q, None, bpe)
            record[key] = dict(request_sha256=digest, reply=answer, cost=cost)
        assert record[key]["request_sha256"] == digest
        return record[key]["reply"]

    fixture = measure(
        "access", dict(op="power_access", board=deck["board"], routes=widened, detail=True,
                       repair=True, fixture=original["fixture"], budget=original["budget"],
                       search_reserve_um=original["search_reserve_um"])
    )
    assert fixture["ok"] and not fixture["open"] and fixture["board"] == original["board"]
    c = live["mixed_cases"]["cases"][event["case"]]["conditions"]
    for name, target, peak in [
        ("original", original, event["initial_max_rise_k"]),
        ("widened", fixture, trial["max_rise_k"]),
    ]:
        q = dict(op="rail_audit", board=target["board"], routes=target["routes"], conditions=c)
        nominal = measure(name + "_nominal", q)
        result = dict(measure(name, dict(q, foil_sensitivity_um=[70, 105])))
        sensitivity = result.pop("foil_sensitivity")
        assert result == nominal and result["converged"] and not result["ok"]
        assert isclose(result["max_rise_k"], peak, abs_tol=1e-6)
        assert sensitivity["manufacturing"] == "UNKNOWN" and not sensitivity["qualified"]
        for foil, row in zip((70, 105), sensitivity["rows"], strict=True):
            assert row["foil_um"] == foil and row["core_um"] == 1600 - 2 * foil
            assert row["converged"] and abs(row["balance_w"]) < 1e-7
    invalid = [dict(q, foil_sensitivity_um=seq) for seq in ([105, 70], [70, 70], [140], [])]
    invalid.append(dict(q, board=dict(q["board"], copper=[105, 105], dielectric=[1390])))
    if design != "dual":
        invalid = []
    if exe:
        record["rejected"] = []
        for case in invalid:
            wire = []
            start = perf_counter()
            bad = run(case, exe=exe, strict=False, wire=wire)
            assert bad.get("error") and not bad.get("ok")
            record["rejected"].append(dict(
                reason=bad["error"], seconds=perf_counter() - start,
                input_sha256=sha256(enc(case)).hexdigest(), **api.cost(wire, bpe),
            ))
        assert frozen == api.fingerprint(exe)
        save(output, record)
    for case, rejection in zip(invalid, record["rejected"], strict=True):
        assert rejection["input_sha256"] == sha256(enc(case)).hexdigest()
        assert rejection["reason"] == (
            "E_HDI two-face foil sensitivity scope" if "foil_sensitivity_um" in case else "E_HDI stack"
        )


def _two_face_mesh(root, api, exe=None, bpe=None, *, design="dual"):
    """Check the rejected width trial at the same finer pitches as delivered designs."""
    path = root / design
    live = read(path / "blocked.json")["design"]
    record = read(path / "foil.json")
    fixture = record["access"]["reply"]
    case = live["thermal_search"]["case"]
    conditions = live["mixed_cases"]["cases"][case]["conditions"]
    frozen = read(root / "freeze.json")["frozen"]
    output = path / "mesh.json"
    rows = {} if exe else read(output)
    assert record["frozen"] == frozen
    for pitch in (250, 400):
        key = str(pitch)
        q = dict(
            op="rail_audit", board=fixture["board"], routes=fixture["routes"],
            conditions=dict(conditions, pitch_um=pitch, plane_refinement=2),
            foil_sensitivity_um=[70, 105],
        )
        digest = sha256(enc(q)).hexdigest()
        if exe:
            assert api.fingerprint(exe) == frozen
            result, cost = api.measure(exe, q, None, bpe)
            rows[key] = dict(request_sha256=digest, reply=result, cost=cost, frozen=frozen)
        assert rows[key]["request_sha256"] == digest and rows[key]["frozen"] == frozen
        result = rows[key]["reply"]
        sensitivity = result["foil_sensitivity"]
        if design == "dual":
            assert not result["ok"] and result["max_rise_k"] > conditions["max_rise_c"]
        assert not sensitivity["qualified"] and not sensitivity["measured"]
        assert sensitivity["manufacturing"] == "UNKNOWN"
        assert [(v["foil_um"], v["core_um"]) for v in sensitivity["rows"]] == [
            (70, 1460), (105, 1390)
        ]
        for r in [result, *sensitivity["rows"]]:
            assert r["converged"] and abs(r["balance_w"]) < 1e-7 and r["max_rise_k"] > 0
    if exe:
        assert api.fingerprint(exe) == frozen
        save(output, rows)


def _partial_routes(detail):
    d = detail["design"]
    if detail["engine"] == "module_assembly":
        # Scalar assemblies return the incomplete deck directly. Check every
        # terminal against the actual layer graph before reporting an open.
        assert not d["ok"] and d["open"] == detail["open"]
        assert sorted(d["open"]) == module_readback.explicit_trees(
            d["board"], d["routes"], d["schematic"]["nets"], {}, 0
        )
        return d
    return d["solution"]


def _two_face_project(binary, folder, q, api, bpe, fingerprint):
    from module_contacts import project_try

    reply = project_try(binary, folder, q, api, bpe, fingerprint)
    cost = read(folder / "build.json")["cost"]
    budget = q["common"]["budget"]
    assert cost["seconds"] < budget["time_s"]
    assert cost.get("peak_rss_sampled", 0) < budget["rss_mib"] * 2**20
    result = dict(written=reply["written"], cost=cost, risk=reply["risk"])
    assert reply["independent_review"] == "UNKNOWN"
    if reply["written"]:
        pkg = folder / "package"
        live = read(pkg / "design.json")
        board = live["board"]
        assert read(pkg / "request.json") == q["brief"]
        _check_layers(live, q)
        audit = api.audit(pkg, folder / "independent.json")
        assert reply["revision"] == audit["revision"]
        save(folder / "audit.json", audit)
        result.update(
            revision=audit["revision"],
            parts=len(board["parts"]),
            nets=len(live["schematic"]["nets"]),
            independent_s=audit["seconds"],
            checks={k: v["status"] for k, v in audit["checks"].items()},
        )
    else:
        result.update(open=reply.get("open"), failure=reply.get("failure"))
        if result["open"] is not None:
            detail, expense = api.measure(binary, dict(q, detail=True), None, bpe)
            assert detail["open"] == result["open"] and not detail["written"]
            assert detail["failure"] == result["failure"] and not detail["artifacts"]
            save(folder / "blocked.json", detail)
            if not result["open"]:
                assert detail["power"] == reply["power"]
                result["power"] = reply["power"]
            d = detail["design"]
            sol = _partial_routes(detail)
            assert sol["open"] == result["open"] and d["nets"] == len(d["schematic"]["nets"])
            assert d["nets"] == sol["connected"] + len(sol["open"])
            assert d["source"]["composition"]["instances"] == q["brief"]["instances"]
            assert q["brief"]["layers"] == 2
            _check_layers(sol, q)
            result.update(
                detail_cost=expense,
                nets=d["nets"],
                connected=sol["connected"],
                parts=d["parts"],
                board=sol["key"],
            )
    print(folder.name, result.get("checks", result.get("open")), flush=True)
    return result


def _two_face_topologies(q, api, *, with_loads=False):
    split, _ = separate_output(q)
    order = [r["id"] for r in q["brief"]["instances"]]
    split["brief"]["instances"].sort(key=lambda r: order.index(r["id"]))
    probes = {"split80": split, "quad_two": api.second_bank(q)}
    if with_loads:
        for prefix, source in [("split", split), ("quad", probes["quad_two"])]:
            host, = [r for r in source["brief"]["instances"] if r["module"] == "spi_host"]
            for ma in (10, 20):
                change = dict(op="set", id=host["id"], param="external_ma", value=ma)
                probes[f"{prefix}{ma}"] = patched(source, [change])
    return probes


def _tree_evidence(root, probes):
    """Separate pre-CAM electrical paths from independent fabrication evidence."""
    library = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    results = {}
    for name, q in probes.items():
        folder = root / name
        reply = read(folder / "build.json")["reply"]
        if reply["written"]:
            design = read(folder / "package/source.json")
            final = read(folder / "package/review.json")["candidate"]
        else:
            blocked = read(folder / "blocked.json")
            design = blocked["design"]
            final = blocked["review"].get("candidate")
        nets = design["schematic"]["nets"]
        channels = 2 * sum(r["module"] == "sar_pair" for r in q["brief"]["instances"])
        phases = {}
        for stage, record in [("routed", design["solution"]), ("probed", final)]:
            if not record or not record.get("routes"):
                continue
            b, paths = record["board"], record["routes"]
            opened = module_readback.explicit_trees(b, paths, nets, library, channels)
            assert opened == record["open"]
            phases[stage] = dict(
                open=opened, nets=len(nets), routes=module_readback.canonical(paths),
                vias=sum(len(r["vias"]) for r in paths), probes=sum(bool(r.get("probe")) for r in paths),
            )
            if opened:
                continue
            # Delete the barrel only. Its trace ends still share XY, on different copper faces.
            trial = deepcopy(paths)
            for r in trial:
                if not r["vias"]:
                    continue
                via = r["vias"].pop()
                missing = module_readback.explicit_trees(b, trial, nets, library, channels)
                if missing:
                    assert missing == [r["net"]]
                    phases[stage]["removed_via"] = dict(net=r["net"], at=via["at"])
                    break
                r["vias"].append(via)
            assert "removed_via" in phases[stage]
        assert "routed" in phases
        if reply["written"] or reply.get("failure") == "power_or_thermal":
            assert "probed" in phases and phases["probed"]["probes"] > 0
        results[name] = phases
    return results


def _check_repair_baseline(root, probes):
    """Compare the two saved failures with the same placement before probe insertion."""
    old = Path("output/composition-modules/joint")
    before = read(root / "before.json")
    assert before["inputs"] == read(old / "topologies.json")["inputs"]
    assert before["frozen"] == read(old / "load20/reuse/result.json")["frozen"]
    assert before["frozen"]["library_json"] == read(root / "freeze.json")["frozen"]["library_json"]
    requests = {k: probes[k] for k in before["inputs"]}
    paths = _tree_evidence(old, requests)
    for key, q in requests.items():
        assert read(old / key / "input.json") == q
        first, last = [read(base / key / "blocked.json")["design"] for base in (old, root)]
        prior = before["original"][key]
        assert prior["design_sha256"] == module_readback.canonical(first)
        assert prior["continuity"] == paths[key]["routed"]
        assert first["schematic"] == last["schematic"]
        a, b = first["solution"], last["solution"]
        assert a["board"] == b["board"] and a["history"] == b["history"][:-1]
        assert a["open"] == prior["reply"]["open"] == before["cases"][key]["open"]
        event = b["history"][-1]
        assert event["stage"] == "reconnect" and event["initial"]["open"] == a["open"]
        assert b["open"] == event["open"] == [] and event["trials"][-1]["accepted"]
        assert event["board"] == a["key"] == b["key"] == before["cases"][key]["board"]
        for trial in event["trials"]:
            assert sum(x["used"] for x in trial["steps"]) == trial["expanded"]
            assert sum(trial["counts"].values()) == trial["expanded"] <= 350_000
            assert len(trial["steps"]) <= 32 and max(trial["counts"].values()) <= a["board"]["budget"]
        for net, count in a["counts"].items():
            assert b["counts"][net] == count + sum(t["counts"].get(net, 0) for t in event["trials"])
        assert sum(b["counts"].values()) == b["expanded"]
        left, right = [{r["net"]: r for r in s["routes"]} for s in (a, b)]
        assert all(left[n] == right[n] for n in a["board"]["rules"]["priority"])


def _compare_topologies(root, api, exe, bpe):
    frozen = read(root / "freeze.json")["frozen"]
    assert api.fingerprint(exe) == frozen
    probes = _two_face_topologies(read(root / "dual/input.json"), api, with_loads=True)
    plan = {k: sha256(enc(q)).hexdigest() for k, q in probes.items()}
    save(root / "topologies.json", dict(frozen=frozen, inputs=plan, with_loads=True))

    def run_one(key):
        q = probes[key]
        assert sha256(enc(q)).hexdigest() == plan[key]
        return _two_face_project(exe, root / key, q, api, bpe, frozen)

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = dict(zip(probes, pool.map(run_one, probes), strict=True))
    save(root / "continuity.json", _tree_evidence(root, probes))
    assert api.fingerprint(exe) == frozen
    return results


def _bank_edit(results):
    for ma in (10, 20):
        parent, child = f"load{ma}", f"quad{ma}"
        if all(results.get(k, {}).get("written") for k in (parent, child)):
            return parent, child
    return None


def _bank_step(source, target):
    instances = target["brief"]["instances"]
    host, = [r for r in instances if r["module"] == "spi_host"]
    changes = [
        dict(op="bind", id=host["id"], port="CS", net=host["bind"]["CS"]),
        dict(op="add", instance=instances[-1]),
    ]
    assert patched(source, changes) == target
    return dict(changes=changes)


def two_face_study(exe, root, before, api):
    """One executable, fixed inputs, independent fabrication readback, and cold edit replay."""

    if root.exists() or not __debug__:
        raise ValueError("use a fresh destination and enable assertions")
    cases = two_face_inputs()
    assert len(cases) == 20 and all(q["brief"]["layers"] == 2 for q in cases.values())
    bpe = hardware_037.tokenizer()
    frozen = api.fingerprint(exe)
    plan = {k: sha256(enc(v)).hexdigest() for k, v in cases.items()}
    assert len(set(plan.values())) == len(plan)
    loads = _two_face_loads(cases["dual"])
    alternatives = {k: sha256(enc(v)).hexdigest() for k, v in loads.items()}
    save(
        root / "freeze.json",
        dict(frozen=frozen, inputs=plan, alternatives=alternatives, tokenizer=bpe.name if bpe else None),
    )
    summary = dict(frozen=frozen, cases={}, edits={}, refusals={})
    prior = api.fingerprint(before) if before else None

    def project(binary, folder, q):
        fingerprint = frozen if binary == exe else prior
        return _two_face_project(binary, folder, q, api, bpe, fingerprint)

    def reject(binary, q):
        wire = []
        start = perf_counter()
        reply = run(q, strict=False, exe=binary, wire=wire)
        elapsed = perf_counter() - start
        assert not reply.get("ok") and not reply.get("written") and not reply.get("artifacts")
        return dict(
            reason=reply.get("error") or reply["failure"],
            seconds=elapsed,
            input_sha256=sha256(enc(q)).hexdigest(),
            **api.cost(wire, bpe),
        )

    for name, q in cases.items():
        assert sha256(enc(q)).hexdigest() == plan[name]
        summary["cases"][name] = project(exe, root / name, q)
    if summary["cases"]["dual"].get("open"):
        session = _two_face_ports(exe, cases["dual"], frozen)
        _check_ports(session, read(root / "dual/blocked.json"), frozen)
        save(root / "dual/ports.json", session)
    topology, cost = api.measure(exe, dict(cases["dual"]["brief"], stage="compile"), None, bpe)
    spec = topology["spec"]
    assert topology["ok"] and spec["analog"]["layers"] == spec["digital"]["board"]["layers"] == 2
    assert spec["material"]["laminate"]["copper_um"] == [35, 35]
    save(root / "dual/compile.json", topology)
    summary["compile_cost"] = cost
    control = deepcopy(cases["dual"])
    control["brief"]["layers"] = 4
    from concurrent.futures import ThreadPoolExecutor

    # Keep the supply/load contrasts separate from the original twenty cases.
    # Independent controls can run while the alternate load points are tested.
    def controls():
        return (
            project(exe, root / "four", control),
            project(exe, root / "quad_check", api.second_bank(control)),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        compare = pool.submit(controls)
        if summary["cases"]["dual"].get("open") == [] or summary["cases"]["dual"]["written"]:
            probes = pool.submit(_compare_topologies, root, api, exe, bpe)
            summary["alternatives"] = {}
            for name, q in loads.items():
                assert sha256(enc(q)).hexdigest() == alternatives[name]
                summary["alternatives"][name] = project(exe, root / name, q)
            summary["topologies"] = probes.result()
        summary["control"], summary["quad"] = compare.result()

    for parent in ("buffer", "bus"):
        child = parent + "_filter"
        target = cases[child]["brief"]["instances"]
        key = "drive" if parent == "bus" else "amp"
        new = next(row["bind"]["IN"] for row in target if row["id"] == key)
        changes = [dict(op="bind", id=key, port="IN", net=new), dict(op="add", instance=target[-1])]
        assert patched(cases[parent], changes) == cases[child]
        summary["edits"][child] = exchange(
            exe, root / parent, root / child, dict(changes=changes), bpe, api
        )

    for name in ("inverting", "noninverting", "lowpass"):
        q = deepcopy(cases[name])
        q["brief"]["instances"][-1]["requires"] = "=1.0.0"
        bad = reject(exe, q)
        live = read(root / name / "package/design.json")
        nets = live["schematic"]["nets"]
        assert "amp_U1.5" in nets["BIAS"] and ["amp_U1.6", "amp_U1.7"] in nets.values()
        candidates = read(root / name / "package/source.json").get("candidates", [])
        if candidates:
            assert candidates[-1]["bypass"] is True
        assert "grounded output" in bad["reason"]
        summary["refusals"][name] = bad
    for name, changes in [
        ("unsupported", dict(layers=3)),
        ("cross_stack", dict(copper_um=[35] * 4)),
    ]:
        q = deepcopy(cases["dual"])
        q["brief"].update(changes)
        summary["refusals"][name] = reject(exe, q)
    if before:
        summary["before"] = dict(
            frozen=prior,
            dual=reject(before, cases["dual"]),
            bus_filter=project(before, root / "before", cases["bus_filter"]),
            buffer_load=project(before, root / "before_load", cases["buffer_load"]),
        )
        for name in ("inverting", "noninverting", "lowpass"):
            rejection = reject(before, cases[name])
            assert "top bypass path" in rejection["reason"]
            summary["before"][name] = rejection
        assert "four-layer" in summary["before"]["dual"]["reason"]
        for name in ("bus_filter", "buffer_load"):
            assert summary["before"][name]["checks"]["M09"] == "UNKNOWN"
            assert summary["cases"][name]["checks"]["M09"] == "PASS"
        old, new = [read(root / k / "package/design.json") for k in ("before", "bus_filter")]
        assert old["board"] == new["board"] and old["schematic"] == new["schematic"]
        probes, traces = [], []
        for x, y in zip(old["routes"], new["routes"], strict=True):
            assert x["net"] == y["net"] and x["vias"] == y["vias"]
            if x.get("probe") != y.get("probe"):
                assert dict(x, probe=y["probe"]) == y
                probes.append(dict(net=x["net"], old=x["probe"], new=y["probe"]))
            elif x != y:
                assert dict(x, lines=y["lines"]) == y
                traces.append(dict(net=x["net"], old=len(x["lines"]), new=len(y["lines"])))
        assert len(probes) == 1 and len(traces) == 1
        summary.update(probe_delta=probes, trace_delta=traces)
    assert api.fingerprint(exe) == frozen
    save(root / "summary.json", summary)
    if summary["cases"]["dual"].get("failure") == "power_or_thermal":
        _two_face_foil(root, api, exe, bpe)
        _two_face_mesh(root, api, exe, bpe)
    if all(summary.get("alternatives", {}).get(k, {}).get("written") for k in ("load10", "load20")):
        host, = [r for r in loads["load10"]["brief"]["instances"] if r["module"] == "spi_host"]
        changes = [dict(op="set", id=host["id"], param="external_ma", value=20)]
        assert patched(loads["load10"], changes) == loads["load20"]
        summary["edits"]["load20"] = exchange(
            exe, root / "load10", root / "load20", dict(changes=changes), bpe, api
        )
        assert api.fingerprint(exe) == frozen
        save(root / "summary.json", summary)
    bank = _bank_edit({**summary.get("alternatives", {}), **summary.get("topologies", {})})
    if bank:
        parent, child = [root / key for key in bank]
        step = _bank_step(read(parent / "input.json"), read(child / "input.json"))
        summary["edits"][child.name] = exchange(exe, parent, child, step, bpe, api)
        assert api.fingerprint(exe) == frozen
        save(root / "summary.json", summary)
    if "topologies" in summary:
        _topology_transactions(root, summary, api, exe, bpe)
        if summary["alternatives"]["load10"]["written"]:
            _two_face_interface(root, api, exe, bpe)
        _extended_foil(root, api, exe, bpe)


def _extended_foil(root, api, exe=None, bpe=None, *, names=("split80", "quad_two")):
    for name in names:
        row = read(root / name / "build.json")["reply"]
        if row.get("failure") != "power_or_thermal":
            continue
        candidate = read(root / name / "blocked.json")["design"].get("thermal_search", {})
        if any("max_rise_k" in trial for trial in candidate.get("trials", [])):
            _two_face_foil(root, api, exe, bpe, design=name)
            _two_face_mesh(root, api, exe, bpe, design=name)


def _reject_parent_overload(root, api, exe=None):
    target = root / "load20"
    base = read(target / "edit/session.json")
    package = root / base["parent"]
    q = read(package / "input.json")
    step = deepcopy(base["step"])
    (change,) = step["changes"]
    change["value"] = 80
    assert patched(q, step["changes"]) == read(root / "dual/input.json")
    assert read(root / "dual/build.json")["reply"]["failure"] == "power_or_thermal"
    output = target / "reuse/rejected.json"
    frozen = read(target / "reuse/result.json")["frozen"]
    _reject_preview(package, step, output, frozen, api, exe, target=root / "dual")


def _reject_preview(package, step, output, frozen, api, exe=None, *, target, stale=None, expected="review not ready"):
    q = read(package / "input.json")
    assert step["from"] == read(package / "package/receipt.json")["revision"]
    offset = 1 + int(stale is not None)
    if exe:
        assert api.fingerprint(exe) == frozen
        with subprocess.Popen(
            [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as proc:
            try:
                client = branch_048.Client(proc)
                opened = client.open_detail(q)
                followup = {}
                if stale is not None:
                    client.call(dict(op="review_move", step=stale, preview=True), fail=True)
                    followup["stale"] = stale
                rejected = client.call(dict(op="review_move", step=step, preview=True))
                if "candidate" in rejected:
                    query = rejected["next"]
                    for bad in (
                        dict(query, diagnostic_sha256="0" * 64),
                        dict(query, revision="0" * 64),
                        dict(query, file="receipt.json"),
                    ):
                        client.call(bad, fail=True)
                    followup["audit"] = client.call(query)
                    followup["extra"] = client.rows[offset + 1:]
                current = client.call(dict(op="review_read", revision=step["from"]))
                client.call(dict(op="review_close", revision=step["from"]))
            finally:
                proc.stdin.close()
        assert api.fingerprint(exe) == frozen
        save(output, dict(
            frozen=frozen, step=step, opened=opened, rejected=rejected, current=current,
            transport=client.rows, mcp=api.pipe_cost(client.rows[:offset + 1] + client.rows[-2:]), **followup,
        ))
    record = read(output)
    assert record["step"] == step and record["frozen"] == frozen
    if stale is not None:
        assert record["stale"] == stale and record["transport"][1]["error"]
        assert stale["changes"] == step["changes"] and stale["from"] != step["from"]
    refused = record["rejected"]
    assert not refused["ok"] and not refused["committed"]
    assert refused["status"] == "rejected" and expected in refused["rejection"]
    if target is None:
        assert "candidate" not in refused and "audit" not in record
        assert record["mcp"] == api.pipe_cost(record["transport"])
    assert refused["head"] == step["from"]
    if "candidate" in refused or "audit" in record:
        notice = refused["candidate"]
        direct = read(target / "build.json")
        assert direct["frozen"] == frozen and patched(q, step["changes"]) == read(target / "input.json")
        if "rail_screen" in notice:
            detail = {"review": read(target / "package/review.json")}
            receipt = read(target / "package/receipt.json")
            assert direct["reply"]["status"] == "structure_only"
            assert notice["power"] == receipt["power"]
            assert notice["holds"] == receipt["holds"]
            assert notice["rail_screen"] == direct["reply"]["rail_screen"]
            assert notice["risk"] == "engineering_hold"
        else:
            detail = read(target / "blocked.json")
            for key in ("failure", "risk", "holds", "power", "thermal_search", "open"):
                assert notice.get(key) == direct["reply"].get(key)
            assert notice["risk"] == "design_blocked"
        assert notice["written"] is False and not notice["artifacts"]
        assert notice["independent_review"] == "UNKNOWN"
        assert notice["open"] == []
        assert not {"review", "design", "routes"} & notice.keys()
        query, reply = refused["next"], record["audit"]
        assert query["op"] == "review_read" and query["revision"] == reply["head"] == step["from"]
        assert reply["ok"] and reply["project_status"] == "blocked" and not reply["artifacts"]
        diagnostic = reply["diagnostic"]
        assert diagnostic["diagnostic_sha256"] == query["diagnostic_sha256"]
        if notice["failure"] == "access_or_geometry":
            assert notice["access"] == direct["reply"]["access"]
            assert diagnostic["view"] == "ports"
            assert diagnostic["board"] == detail["review"]["candidate"]["key"]
            assert set(diagnostic["pads_um_layer"]) == set(detail["review"]["candidate"]["missing"])
        else:
            assert notice["failure"] == "power_or_thermal" and diagnostic["view"] == "power"
            cases = diagnostic["cases"]
            assert diagnostic["board"] == detail["review"]["candidate"]["key"]
            for row, measured in zip(cases, detail["review"]["power"]["cases"], strict=True):
                assert all(row[k] == measured[k] for k in ("index", "status", "rise_k"))
                assert row["hotspot"] == measured["solved"]["hotspot"]
                if "rail_screen" in notice:
                    assert all(row[k] == measured[k] for k in ("ok", "converged", "headroom_mv", "drop_margin_mv"))
                    assert all(row[k] == measured["conditions"][k] for k in ("ambient_c", "pitch_um", "h_w_m2k"))
                    assert row["limit_k"] == measured["conditions"]["max_rise_c"]
            assert len(cases) == notice["power"]["cases"] and not notice["power"]["ok"]
            assert max(row["rise_k"] for row in cases) == notice["power"]["max_rise_k"]
        assert record["extra"] == record["transport"][offset + 1:-2]
        assert [row["error"] for row in record["extra"]] == [True, True, True, False]
        assert record["mcp"] == api.pipe_cost(record["transport"][:offset + 1] + record["transport"][-2:])
    for label in ("opened", "rejected", "current"):
        branch_048.bound_files(record[label], package / "package")


def _split_preview(root, api, exe=None):
    package = root / "split10"
    q = read(package / "input.json")
    cpu, = [i for i in q["brief"]["instances"] if i["module"] == "spi_host"]
    changes = [dict(op="set", id=cpu["id"], param="external_ma", value=20)]
    assert patched(q, changes) == read(root / "split20/input.json")
    assert read(root / "split20/build.json")["reply"]["failure"] == "power_or_thermal"
    step = {"from": read(package / "package/receipt.json")["revision"], "changes": changes}
    frozen = read(root / "freeze.json")["frozen"]
    _reject_preview(package, step, package / "rejected.json", frozen, api, exe, target=root / "split20")


def _topology_transactions(root, summary, api, exe=None, bpe=None):
    """Reuse the four-layer supply edit and the same guarded preview for blocked children."""
    results = {**summary["alternatives"], **summary["topologies"]}
    parent = root / "load10"
    if not results["load10"]["written"] or "quad10" not in results:
        return
    frozen = summary["frozen"]
    q = read(parent / "input.json")
    if not _bank_edit(results) and results["quad10"].get("failure") == "power_or_thermal":
        bank = root / "quad10"
        step = _bank_step(q, read(bank / "input.json"))
        step["from"] = results["load10"]["revision"]
        _reject_preview(parent, step, bank / "rejected.json", frozen, api, exe, target=bank)
    if not results["split10"]["written"]:
        return
    if results["split20"].get("failure") == "power_or_thermal":
        _split_preview(root, api, exe)
    child = root / "separate10"
    target, step = separate_output(q)
    plan = dict(frozen=frozen, input_sha256=sha256(enc(target)).hexdigest())
    if exe:
        assert api.fingerprint(exe) == frozen
        save(root / "order.json", plan)
        summary["order"] = _two_face_project(exe, child, target, api, bpe, frozen)
        save(root / "summary.json", summary)
        summary["edits"][child.name] = exchange(exe, parent, child, step, bpe, api)
        assert api.fingerprint(exe) == frozen
        save(root / "summary.json", summary)
    assert read(root / "order.json") == plan and summary["order"]["written"]
    log = read(child / "edit/session.json")
    assert log["parent"] == parent.name and log["step"]["changes"] == step["changes"]
    # Replacing a host appends it after the unchanged ADC. List order may
    # affect the source revision, but must preserve the circuit and copper.
    a, b = [read(root / k / "package/design.json") for k in ("split10", child.name)]
    assert all(a[k] == b[k] for k in ("schematic", "board", "routes", "contacts", "mixed_cases"))
    return target


def _two_face_interface(root, api, exe=None, bpe=None):
    """Use the existing CAN bindings on the original two-layer acquisition outline."""
    parent = root / "load10"
    folder = root / "can"
    frozen = read(root / "freeze.json")["frozen"]
    _, _, attach = carrier_inputs()
    changes = [r for r in attach["changes"] if r["op"] in ("bind", "add")]
    q = patched(read(parent / "input.json"), changes)
    bad = deepcopy(q)
    transceiver, = [r for r in bad["brief"]["instances"] if r["module"] == "can_phy"]
    nets = transceiver["bind"]
    nets["TXD"], nets["RXD"] = nets["RXD"], nets["TXD"]
    plan = dict(frozen=frozen, changes=changes, inputs=[sha256(enc(v)).hexdigest() for v in (q, bad)])
    if exe:
        assert api.fingerprint(exe) == frozen
        save(root / "interface.json", plan)
        reply, cost = api.measure(exe, dict(q["brief"], stage="compile"), None, bpe)
        wire = []
        start = perf_counter()
        refusal = run(bad, exe=exe, strict=False, wire=wire)
        negative_cost = dict(seconds=perf_counter() - start, **api.cost(wire, bpe))
        save(root / "interface-compile.json", dict(
            reply=reply, cost=cost, refusal=refusal, negative_cost=negative_cost,
        ))
        row = _two_face_project(exe, folder, q, api, bpe, frozen)
        save(folder / "result.json", row)
    assert read(root / "interface.json") == plan
    record = read(root / "interface-compile.json")
    assert record["refusal"]["error"] == "E_HDI CAN logic or rail binding"
    graph = record["reply"]["spec"]["composition"]
    assert record["reply"]["ok"] and graph["instances"] == q["brief"]["instances"]
    assert graph["can"]["id"] == transceiver["id"]
    result = read(folder / "result.json")
    if result.get("failure") == "power_or_thermal":
        step = {"changes": changes, "from": read(parent / "package/receipt.json")["revision"]}
        _reject_preview(parent, step, folder / "rejected.json", frozen, api, exe, target=folder)
    if result["written"] or result.get("open") == []:
        assert _tree_evidence(root, {folder.name: q})[folder.name]["probed"]["open"] == []
    return q, result


def _heat_inputs():
    source = Path("output/composition-modules/corner")
    inputs = {k: read(source / k / "input.json") for k in ("can", "quad_two")}
    inputs["can20"] = _two_face_loads(inputs["can"])["load20"]
    return inputs


def _confirm_blocked(root, api, frozen, exe=None):
    archive = Path("output/composition-modules")
    parent = archive / "corner/load10"
    stale = read(archive / "screen/can/rejected.json")["step"]
    step = {"changes": stale["changes"], "from": read(parent / "package/receipt.json")["revision"]}
    _reject_preview(parent, step, root / "can/rejected.json", frozen, api, exe,
                    target=root / "can", stale=stale)


def _check_heat_control(root, api, plan):
    inputs = _heat_inputs()
    assert set(plan["inputs"]) == set(inputs)
    rows = [(k, q, read(root / k / "result.json"), plan["frozen"]) for k, q in inputs.items()]
    _audit_projects(root, api, rows)
    import module_heat

    _extended_foil(root, api, names=inputs)
    module_heat.rejected_sources(root, api)
    _confirm_blocked(root, api, plan["frozen"])
    controls = {}
    for key, _, result, _ in rows:
        detail = read(root / key / "blocked.json")
        d = detail["design"]
        trial, = d["thermal_search"]["trials"]
        assert result["failure"] == "power_or_thermal" and result["open"] == []
        assert not d["thermal_search"]["adopted"] and trial["ok"] is False
        assert trial["max_rise_k"] > d["thermal_search"]["limit_k"] == 30
        assert not d["solution"]["process_search"]["after"]
        brief = read(root / key / "build.json")["reply"]
        dominant = {}
        for row in read(root / key / "sources.json"):
            parts = row["contributions"]["parts"]
            part = max(parts, key=lambda k: parts[k]["rise_k"])
            dominant[str(row["stamp"]["pitch_um"])] = dict(
                id=part, mpn=parts[part]["mpn"], rise_k=round(parts[part]["rise_k"], 3),
                total_k=round(row["stamp"]["peak_k"], 3),
            )
        controls[key] = dict(
            connected=result["connected"], initial_k=result["power"]["max_rise_k"],
            rejected_k=trial["max_rise_k"], written=result["written"], artifacts=brief["artifacts"],
            independent_review=brief["independent_review"], risk=result["failure"],
            dominant_by_pitch_um=dominant, next=brief["next"], evidence=f"{key}/sources.json",
        )
    source = Path("output/composition-modules/corner")
    old, new, loaded = [
        read(p / "blocked.json")["design"] for p in (source / "can", root / "can", root / "can20")
    ]
    assert read(source / "quad_two/blocked.json")["design"] == read(root / "quad_two/blocked.json")["design"]
    assert old["mixed_cases"] == new["mixed_cases"] != loaded["mixed_cases"]
    assert old["schematic"] == new["schematic"] == loaded["schematic"]
    assert old["solution"]["board"] == new["solution"]["board"]
    assert new["solution"] == loaded["solution"]
    changed, = [a["net"] for a, b in zip(old["solution"]["routes"], new["solution"]["routes"], strict=True) if a != b]
    assert old["solution"]["process_search"]["after"][changed]["slits"]
    repair, = [x for x in new["solution"]["process_search"]["edits"] if "widened_end" in x]
    assert repair["net"] == changed
    for design in (new, loaded):
        trial, = design["thermal_search"]["trials"]
        owner, pin = trial["heated_contact"].split(".")
        unit, rail = trial["contact"].split(".")
        assert owner == unit and pin != rail
        board = design["solution"]["board"]
        part, = [p for p in board["parts"] if p["id"] == owner]
        assert part["bind"][pin] not in board["rules"]["width_um"]
        assert part["bind"][rail] in board["rules"]["width_um"]
        assert {e["net"] for e in trial["widths"]} <= set(part["bind"].values()) & set(board["rules"]["width_um"])
    return controls


def _confirmation_guards(exe, reference, api):
    """Mutate only a private copy of a module introduced by the proposed edit."""
    import os
    from shutil import copytree
    from tempfile import TemporaryDirectory

    log = read(reference / "edit/session.json")
    parent = reference.parent / log["parent"]
    step = log["step"]
    with TemporaryDirectory() as tmp:
        lib = copytree("library", Path(tmp) / "library")
        rc = lib / "modules/rc/1.0.0.json"
        original = rc.read_bytes()
        with subprocess.Popen(
            [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=dict(os.environ, AIEDA_LIBRARY=str(lib)),
        ) as proc:
            try:
                c = branch_048.Client(proc)
                opened = c.open_detail(read(parent / "input.json"))
                base = opened["revision"]
                assert base == step["from"]
                preview = dict(op="review_move", step=step, preview=True)
                checks = {}
                for mode in ("parent", "guard", "order", "library", "unguarded"):
                    proposed = c.call(preview)
                    move = proposed["next"]
                    assert proposed["revision"] == log["preview"]["revision"]
                    if mode == "parent":
                        c.call(dict(move, step=dict(step, **{"from": proposed["revision"]})), fail=True)
                        c.call(dict(op="review_read", revision=proposed["revision"]), fail=True)
                    elif mode == "guard":
                        c.call(dict(move, expected="0" * 64), fail=True)
                    elif mode == "order":
                        changes = list(reversed(step["changes"]))
                        assert patched(read(parent / "input.json"), changes) == read(reference / "input.json")
                        c.call(dict(move, step=dict(step, changes=changes)), fail=True)
                    elif mode == "library":
                        data = read(rc)
                        resistor = data["params"]["resistor"]
                        resistor["default"] = resistor["choices"][-1]
                        save(rc, data)
                        changed = c.call(move)
                        assert changed["status"] == "rejected" and changed["committed"] is False
                        rc.write_bytes(original)
                    else:
                        direct = c.call(dict(op="review_move", step=step))
                        assert direct["committed"] and "preview_reused" not in direct
                        c.call(direct["next"])
                    checks[mode] = c.get(base)
                c.call(dict(op="review_close", revision=base))
            finally:
                proc.stdin.close()
    return dict(opened=opened, checks=checks, rejection=changed, direct=direct,
                transport=c.rows, mcp=api.pipe_cost(c.rows))


def _confirmation_inputs():
    archived = Path("output/composition-modules")
    return {
        key: archived / ("corner" if key == "quad10" else "screen") / key
        for key in ("quad10", "load20", "bus_filter", "buffer_filter")
    }


def _same_files(a, b):
    def files(root):
        return {p.relative_to(root) for p in root.rglob("*") if p.is_file()}

    paths = files(a)
    assert paths == files(b) and paths
    assert all((a / p).read_bytes() == (b / p).read_bytes() for p in paths)


def _confirmation_summary(folder, session, seconds):
    log = read(folder / session / "session.json")
    proof = read(folder / session / "independent.json")
    return dict(
        revision=log["committed"]["revision"], restored=log["restored"]["revision"],
        mcp=log["mcp"], cold=log["cost"], independent_s=seconds,
        checks=_edit_checks(proof), files=len(read(folder / session / "cold/receipt.json")["entries"]),
    )


def _collect_confirmations(root, scratch, plan, seconds, guards):
    from shutil import copytree, copy2

    summary = dict(frozen=plan["frozen"], edits={}, guards=guards["mcp"])
    save(root / "guards.json", guards)
    for key, ref in _confirmation_inputs().items():
        folder = scratch / key
        out = root / key
        # The earlier screen load pair predates the revised copper search.
        # Record a new same-build control for this one target.
        if key == "load20":
            for name in ("package", "edit/cold"):
                copytree(folder / name, out / name)
            for name in ("input", "build", "independent", "audit"):
                copy2(folder / f"{name}.json", out)
            ref = out
        summary["edits"][key] = {}
        for mode in ("edit", "confirm"):
            _same_files(ref / "edit/cold", folder / mode / "cold")
            save(out / f"{mode}.json", read(folder / mode / "session.json"))
            summary["edits"][key][mode] = _confirmation_summary(folder, mode, seconds[key][mode])
    save(root / "summary.json", summary)


def compare_confirmations(root, api, exe, before):
    """Rebuild the same MCP and cold transactions with two frozen executables."""
    from shutil import copytree, copy2
    from tempfile import TemporaryDirectory
    import module_heat

    assert __debug__ and not root.exists()
    bpe = hardware_037.tokenizer()
    refs = _confirmation_inputs()
    plan = dict(
        before=api.fingerprint(before), frozen=api.fingerprint(exe),
        confirmations={k: sha(v / "edit/session.json") for k, v in refs.items()},
        inputs={k: sha256(enc(q)).hexdigest() for k, q in _heat_inputs().items()},
        tokenizer=bpe.name if bpe else None,
    )
    save(root / "freeze.json", plan)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        seconds = {}
        for key, ref in refs.items():
            source = read(ref / "edit/session.json")
            parent = source["parent"]
            if not (work / parent).exists():
                original = (refs["quad10"].parent if key == "load20" else ref.parent) / parent
                copytree(original / "package", work / parent / "package")
                copy2(original / "input.json", work / parent)
            target = work / key
            if key == "load20":
                _two_face_project(before, target, read(ref / "input.json"), api, bpe, plan["before"])
            else:
                copytree(ref / "package", target / "package")
                copy2(ref / "input.json", target)
            seconds[key] = {}
            for mode, program in (("edit", before), ("confirm", exe)):
                result = exchange(program, work / parent, target, source["step"], bpe, api, mode)
                seconds[key][mode] = result["independent_s"]
        guards = _confirmation_guards(exe, refs["buffer_filter"], api)
        assert api.fingerprint(before) == plan["before"] and api.fingerprint(exe) == plan["frozen"]
        _collect_confirmations(root, work, plan, seconds, guards)
    for key, q in _heat_inputs().items():
        result = _two_face_project(exe, root / key, q, api, bpe, plan["frozen"])
        save(root / key / "result.json", result)
    _extended_foil(root, api, exe, bpe, names=plan["inputs"])
    module_heat.rejected_sources(root, api, exe)
    _confirm_blocked(root, api, plan["frozen"], exe)
    assert api.fingerprint(exe) == plan["frozen"]
    return two_face_check(root, api)


def _audit_confirmations(root, api, plan, summary):
    refs = _confirmation_inputs()
    assert set(summary["edits"]) == set(plan["confirmations"]) == set(refs)
    baseline = read(refs["quad10"].parent / "freeze.json")["frozen"]
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"] == baseline["library_json"]
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    results = {}
    for key, ref in refs.items():
        assert plan["confirmations"][key] == sha(ref / "edit/session.json")
        original = read(ref / "edit/session.json")
        parent = refs["quad10"].parent if key == "load20" else ref.parent
        target = root / key if key == "load20" else ref
        if key == "load20":
            build = read(target / "build.json")
            assert build["frozen"] == plan["before"]
            assert read(target / "input.json") == read(ref / "input.json")
            assert api.audit(target / "package")["checks"] == read(target / "audit.json")["checks"]
        a, b = (read(root / key / f"{k}.json") for k in ("edit", "confirm"))
        assert a["parent"] == b["parent"] == original["parent"]
        assert a["step"] == b["step"] and a["step"]["changes"] == original["step"]["changes"]
        assert a["preview"]["impact"] == b["preview"]["impact"]
        for log in (a, b):
            assert log["preview"]["next"] == dict(op="review_move", step=log["step"], expected=log["committed"]["revision"])
            assert not log["preview"]["committed"] and log["committed"]["committed"]
            assert log["preview"]["head"] == log["restored"]["revision"]
            assert log["committed"]["head"] == log["cold"]["revision"]
            assert log["committed"].get("layout_reused", False) == (key == "load20")
        assert b["committed"]["preview_reused"] is True and "preview_reused" not in a["committed"]
        for x, y in zip(a["transport"], b["transport"], strict=True):
            assert x["op"] == y["op"] and x["query_bytes"] == y["query_bytes"]
        proof = audit_edit(target, parent_root=parent, log=b)
        cold = target / "edit/cold"
        for mode, log in (("edit", a), ("confirm", b)):
            row = summary["edits"][key][mode]
            assert log["mcp"] == row["mcp"] == api.pipe_cost(log["transport"])
            assert log["mcp"]["calls"] == 6 and log["cost"] == row["cold"]
            assert log["committed"]["revision"] == row["revision"] == proof["identity"]["revision"]
            assert row["restored"] == log["step"]["from"] == log["restored"]["revision"]
            assert row["checks"] == _edit_checks(proof) and set(row["checks"].values()) == {"PASS"}
            assert row["files"] == len(read(cold / "receipt.json")["entries"])
            for label in ("preview", "cold", "opened", "restored"):
                assert "preview_reused" not in log[label]
            for label in ("preview", "committed", "cold", "opened", "restored"):
                source = parent / log["parent"] / "package" if label in ("opened", "restored") else cold
                branch_048.bound_files(log[label], source)
        results[key] = dict(
            revision=row["revision"], restored=row["restored"], files=row["files"],
            checks=row["checks"], scope="digital_only", evidence=f"{key}/confirm.json",
        )
    guards = read(root / "guards.json")
    assert summary["guards"] == guards["mcp"] == api.pipe_cost(guards["transport"])
    assert sum(r["error"] for r in guards["transport"]) == 4
    assert set(guards["checks"]) == {"parent", "guard", "order", "library", "unguarded"}
    assert guards["rejection"]["rejection"] == "E_HDI preview declaration changed"
    assert guards["direct"]["committed"] and "preview_reused" not in guards["direct"]
    branch_048.bound_files(guards["direct"], refs["buffer_filter"] / "edit/cold")
    for reply in [guards["opened"], guards["rejection"], *guards["checks"].values()]:
        branch_048.bound_files(reply, refs["buffer_filter"].parent / "buffer/package")
    return results


def compare_parent_layout(root, api, exe=None):
    """Repeat the same guarded edit with a second program, preserving both sessions."""
    target = root / "load20"
    old = read(target / "edit/session.json")
    original = read(root / "summary.json")
    output = target / "reuse/result.json"
    if exe:
        frozen = api.fingerprint(exe)
        assert frozen["library_json"] == original["frozen"]["library_json"]
        index = exchange(
            exe, root / old["parent"], target, old["step"], hardware_037.tokenizer(), api,
            session="reuse",
        )
        assert api.fingerprint(exe) == frozen
        save(output, dict(frozen=frozen, result=index))
    report = read(output)
    actual = read(target / "reuse/session.json")
    assert report["frozen"]["library_json"] == original["frozen"]["library_json"]
    assert actual["parent"] == old["parent"] and actual["step"] == old["step"]
    for label in ("opened", "preview", "committed", "restored", "cold"):
        assert actual[label]["revision"] == old[label]["revision"]
        assert actual[label].get("layout_reused", False) == (label in ("preview", "committed"))
    for a, b in zip(old["transport"], actual["transport"], strict=True):
        assert a["op"] == b["op"] and a["query_bytes"] == b["query_bytes"]
    assert report["result"]["mcp"] == actual["mcp"]
    assert report["result"]["cold"] == actual["cost"]
    for field in ("revision", "restored", "impact", "files", "checks"):
        assert report["result"][field] == original["edits"]["load20"][field]
    _same_files(target / "edit/cold", target / "reuse/cold")
    if not exe:
        proof = audit_edit(target, "reuse")
        assert proof["fabrication"]["identity"]["revision"] == report["result"]["revision"]
    _reject_parent_overload(root, api, exe)
    return report


def _corner_thermal(root, key, api, exe=None):
    """Independent thermal network from CAM with native loss data and shared terminal powers."""
    import module_heat as heat

    folder = root / key
    package = folder / "package"
    live, src, review = [read(package / (s + ".json")) for s in ("design", "source", "review")]
    frozen = read(root / "freeze.json")["frozen"]
    receipt = read(package / "receipt.json")
    data = src["thermal_sensitivity"]
    idx = data["case"]
    assert not data["mesh_qualified"]
    solved = review["power"]["cases"][idx]["solved"]
    conditions = live["mixed_cases"]["cases"][idx]["conditions"]
    grids = [dict(
        pitch_um=conditions["pitch_um"], plane_refinement=conditions["plane_refinement"],
        max_rise_k=solved["max_rise_k"], hotspot=solved["hotspot"],
    ), *data["rows"]]
    path = folder / "thermal-network.json"
    if exe:
        assert api.fingerprint(exe) == frozen and not path.exists()
        rows = []
        bpe = hardware_037.tokenizer()
    else:
        rows = read(path)
    for i, grid in enumerate(grids):
        q = heat.request(live, idx, grid)
        query = dict(q, joule_map=True)
        stamp = dict(
            input_sha256=sha256(enc(query)).hexdigest(), case=idx,
            receipt_sha256=sha(package / "receipt.json"), frozen=frozen,
        )
        if exe:
            answer, cost = api.measure(exe, query, None, bpe)
            assert abs(grid["max_rise_k"] - answer["max_rise_k"]) < 1e-6
            rows.append(dict(stamp=stamp, cost=cost, reference=heat.solve(package, q, answer)))
        assert rows[i]["stamp"] == stamp
        ref = rows[i]["reference"]
        assert ref["revision"] == receipt["revision"] and ref["board"] == live["key"]
        assert ref["pitch_um"] == grid["pitch_um"] and ref["subdivisions"] == 8
        assert ref["hotspot"] == grid["hotspot"][:2] and ref["same_cell"]
        assert abs(ref["peak_k"] - grid["max_rise_k"]) < 1e-5 and abs(ref["balance_w"]) < 1e-7
    assert len(rows) == len(grids) == 3
    if exe:
        assert api.fingerprint(exe) == frozen
        save(path, rows)


CORNER_CONTROL = ("quad10", "quad20", "quad_two", "load10", "split10", "can")


def compare_corners(root, api, exe):
    """Repeat only the affected topology, both controls, the refusal and the live edit."""
    from concurrent.futures import ThreadPoolExecutor

    if root.exists() or not __debug__:
        raise ValueError("use a fresh destination and enable assertions")
    bpe = hardware_037.tokenizer()
    old = Path("output/composition-modules/screen")
    frozen = api.fingerprint(exe)
    assert frozen["library_json"] == read(old / "freeze.json")["frozen"]["library_json"]
    keys = CORNER_CONTROL
    inputs = {k: read(old / k / "input.json") for k in keys}
    plan = dict(frozen=frozen, inputs={k: sha256(enc(q)).hexdigest() for k, q in inputs.items()},
                tokenizer=bpe.name if bpe else None, reference=old.as_posix())
    save(root / "freeze.json", plan)

    def project(key):
        result = _two_face_project(exe, root / key, inputs[key], api, bpe, frozen)
        save(root / key / "result.json", result)
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(keys, pool.map(project, keys), strict=True))
    assert api.fingerprint(exe) == frozen
    save(root / "continuity.json", _tree_evidence(root, inputs))
    summary = dict(frozen=frozen, cases=results, edits={})
    save(root / "summary.json", summary)
    for key in ("quad10", "quad20"):
        if results[key]["written"]:
            _corner_thermal(root, key, api, exe)
    if pair := _bank_edit(results):
        parent, child = pair
        step = _bank_step(inputs[parent], inputs[child])
        summary["edits"][child] = exchange(exe, root / parent, root / child, step, bpe, api)
        assert api.fingerprint(exe) == frozen
        save(root / "summary.json", summary)


def _audit_projects(root, api, groups):
    planned = read(root / "freeze.json")["inputs"]
    results = {}
    for key, q, expected, program in groups:
        folder = root / key
        assert q == read(folder / "input.json")
        if key in planned:
            assert sha256(enc(q)).hexdigest() == planned[key]
        build = read(folder / "build.json")
        assert build["frozen"] == program and build["cost"] == expected["cost"]
        reply = build["reply"]
        assert reply["written"] == expected["written"] and reply["independent_review"] == "UNKNOWN"
        assert reply["risk"] == expected["risk"]
        if reply["written"]:
            live = read(folder / "package/design.json")
            assert len(live["board"]["parts"]) == expected["parts"]
            assert len(live["schematic"]["nets"]) == expected["nets"]
            _check_layers(live, q)
            assert q["brief"] == read(folder / "package/request.json")
            report = api.audit(folder / "package")
            assert report["revision"] == reply["revision"] == expected["revision"]
            saved = read(folder / "audit.json")["checks"]
            changed = {k: v for k, v in report["checks"].items() if saved.get(k) != v}
            assert report["checks"] == saved, (
                key, "archived review differs under current rules", changed,
                "Use the archived checker revision for historical results. Regenerate CAM to test current rules."
            )
            assert {k: v["status"] for k, v in report["checks"].items()} == expected["checks"]
            assert (
                read(folder / "independent.json")["fabrication"]["identity"]["revision"]
                == report["revision"]
            )
            results[key] = expected["checks"]
        else:
            assert not (folder / "package").exists() and not reply["artifacts"]
            assert reply.get("open") == expected["open"]
            if expected["open"] is not None:
                detail = read(folder / "blocked.json")
                assert reply["failure"] == detail["failure"] == expected["failure"]
                if key == "dual" and expected["open"]:
                    _check_ports(read(folder / "ports.json"), detail, program)
                if not expected["open"]:
                    assert reply["power"] == expected["power"] == detail["power"]
                    assert detail["power"]["ok"] is False and not detail["artifacts"]
                    assert detail["review"]["candidate"]["open"] == []
                d = detail["design"]
                s = _partial_routes(detail)
                assert s["open"] == expected["open"] and s["key"] == expected["board"]
                assert s["connected"] == expected["connected"] == d["nets"] - len(s["open"])
                assert d["source"]["composition"]["instances"] == q["brief"]["instances"]
                assert q["brief"]["layers"] == 2
                _check_layers(s, q)
            results[key] = dict(open=expected["open"])
    return results


def _corner_archive(root, api, plan, summary):
    old = Path("output/composition-modules/screen")
    assert plan["reference"] == old.as_posix()
    assert plan["frozen"]["library_json"] == read(old / "freeze.json")["frozen"]["library_json"]
    inputs = {k: read(old / k / "input.json") for k in plan["inputs"]}
    assert set(inputs) == set(summary["cases"]) == set(CORNER_CONTROL)
    assert read(root / "continuity.json") == _tree_evidence(root, inputs)
    groups = []
    for key, q in inputs.items():
        assert sha256(enc(q)).hexdigest() == plan["inputs"][key]
        result = summary["cases"][key]
        assert result == read(root / key / "result.json")
        groups.append((key, q, result, plan["frozen"]))
        if key in ("quad10", "quad20") and result["written"]:
            _corner_thermal(root, key, api)
            before, after = [read(base / key / "package/design.json") for base in (old, root)]
            assert before["board"] == after["board"] and before["schematic"] == after["schematic"]
            assert all(before[f] == after[f] for f in ("mixed_cases", "contacts", "fixture"))
            left, right = [{r["net"]: r for r in d["routes"]} for d in (before, after)]
            assert left.keys() == right.keys()
            changed, = [k for k, r in left.items() if r != right[k]]
            assert left[changed]["lines"] != right[changed]["lines"]
            assert dict(left[changed], lines=right[changed]["lines"]) == right[changed]
            prior = read(old / key / "audit.json")["checks"]["M09"]
            assert prior["status"] == "UNKNOWN" and prior["gaps"] == ["ENCLOSED_SAME_NET_CAVITY"]
    return _audit_projects(root, api, groups)


def two_face_check(root, api):
    """Replay all archived declarations and compare independent results, without routing."""
    plan, summary = (read(root / name) for name in ("freeze.json", "summary.json"))
    assert plan["frozen"] == summary["frozen"]
    if plan.get("thermal_profiles"):
        import module_capture
        return module_capture.thermal_audit(root, api)
    if plan.get("capture_foil"):
        import module_capture
        return module_capture.audit(root, api)
    if plan.get("dc_ports"):
        import module_bias
        return module_bias.audit(root, api)
    if plan.get("rail_shunts"):
        import module_catalog
        return module_catalog.rail_audit(root, api)
    if plan.get("pad_bindings"):
        import module_catalog
        return module_catalog.pad_audit(root, api)
    if plan.get("declaration_help"):
        import module_nested
        return module_nested.help_audit(root, api)
    if plan.get("nested"):
        import module_nested
        return module_nested.audit(root, api)
    if plan.get("short_confirm"):
        from module_confirm import audit
        return audit(root, api)
    if plan.get("simultaneous"):
        from module_loads import audit
        return audit(root, api)
    if plan.get("edge_space"):
        from module_edge import audit
        return audit(root, api)
    if plan.get("review_cost"):
        from module_review_cost import audit
        return audit(root, api)
    if plan.get("dissipation"):
        from module_dissipation import audit
        return audit(root, api)
    if plan.get("signal_access"):
        from module_access import audit
        return audit(root, api)
    if plan.get("route_review"):
        from module_routes import audit

        return audit(root, api)
    if plan.get("fixture_review"):
        from module_clearance import audit

        return audit(root, api)
    if plan.get("probe_moves"):
        from module_probe import audit

        return audit(root, api)
    if plan.get("rail_grid"):
        from module_screen import audit

        return audit(root, api)
    if plan.get("layer_edits"):
        from module_layers import audit

        return audit(root, api)
    if plan.get("supply_graph"):
        from module_supply import audit

        return audit(root, api)
    if "pattern_edits" in plan:
        from module_patterns import audit

        return audit(root, api)
    if "catalog_edits" in plan and "misses" in plan:
        from module_ranges import audit

        return audit(root, api)
    if "catalog_edits" in plan:
        from module_catalog import audit

        return audit(root, api)
    if "confirmations" in plan:
        return dict(edits=_audit_confirmations(root, api, plan, summary),
                    blocked=_check_heat_control(root, api, plan))
    if "reference" in plan:
        results = _corner_archive(root, api, plan, summary)
        _verify_transactions(root, summary, api, include_controls=False)
        return results
    cases = two_face_inputs()
    assert set(cases) == set(plan["inputs"]) == set(summary["cases"])
    groups = [(k, q, summary["cases"][k], plan["frozen"]) for k, q in cases.items()]
    if "alternatives" in plan and summary["cases"]["dual"].get("open") == []:
        assert "alternatives" in summary
    if "alternatives" in summary:
        loads = _two_face_loads(cases["dual"])
        assert set(loads) == set(summary["alternatives"]) == set(plan["alternatives"])
        for k, q in loads.items():
            assert sha256(enc(q)).hexdigest() == plan["alternatives"][k]
            groups.append((k, q, summary["alternatives"][k], plan["frozen"]))
        topo = read(root / "topologies.json")
        assert topo["frozen"] == plan["frozen"]
        probes = _two_face_topologies(cases["dual"], api, with_loads=topo.get("with_loads", False))
        assert set(probes) == set(topo["inputs"]) == set(summary["topologies"])
        if topo.get("with_loads"):
            assert read(root / "continuity.json") == _tree_evidence(root, probes)
            if (root / "before.json").exists():
                _check_repair_baseline(root, probes)
            if (root / "interface.json").exists():
                can, result = _two_face_interface(root, api)
                groups.append(("can", can, result, plan["frozen"]))
                _extended_foil(root, api)
            if target := _topology_transactions(root, summary, api):
                groups.append(("separate10", target, summary["order"], plan["frozen"]))
        for k, q in probes.items():
            assert sha256(enc(q)).hexdigest() == topo["inputs"][k]
            groups.append((k, q, summary["topologies"][k], plan["frozen"]))
    control = read("examples/composition/request.json")
    assert control["brief"] == dict(cases["dual"]["brief"], layers=4)
    groups += [
        ("four", control, summary["control"], plan["frozen"]),
        ("quad_check", api.second_bank(control), summary["quad"], plan["frozen"]),
    ]
    if "before" in summary:
        old = summary["before"]
        groups += [
            (key, cases[src], old[src], old["frozen"])
            for key, src in (("before", "bus_filter"), ("before_load", "buffer_load"))
        ]
    results = _audit_projects(root, api, groups)
    if summary["cases"]["dual"].get("failure") == "power_or_thermal":
        _two_face_foil(root, api)
        _two_face_mesh(root, api)
    if (root / "load20/reuse").exists():
        compare_parent_layout(root, api)
    _verify_transactions(root, summary, api, include_controls=True)
    return results


def _verify_transactions(root, summary, api, *, include_controls):
    parents = {**summary["cases"], **summary.get("alternatives", {}), **summary.get("topologies", {})}
    expected_edits = {"buffer_filter", "bus_filter"} if include_controls else set()
    if all(parents.get(k, {}).get("written") for k in ("load10", "load20")):
        expected_edits.add("load20")
    if "order" in summary:
        expected_edits.add("separate10")
    if bank := _bank_edit(parents):
        parent, child = bank
        expected_edits.add(child)
        step = _bank_step(read(root / parent / "input.json"), read(root / child / "input.json"))
        log = read(root / child / "edit/session.json")
        assert log["parent"] == parent and log["step"]["changes"] == step["changes"]
    assert set(summary["edits"]) == expected_edits
    for key, row in summary["edits"].items():
        proof = audit_edit(root / key)
        assert proof["fabrication"]["identity"]["revision"] == row["revision"]
        assert _edit_checks(proof) == row["checks"]
        session = read(root / key / "edit/session.json")
        assert row["mcp"] == session["mcp"] == api.pipe_cost(session["transport"])
        assert row["cold"] == session["cost"] and row["impact"] == session["preview"]["impact"]
        assert (
            row["restored"]
            == parents[read(root / key / "edit/session.json")["parent"]]["revision"]
        )
