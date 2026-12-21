"""Read-only peer integrity controls for one already verified public archive."""

from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copytree, copy2

from common_024 import read, save, sha
from contract_051 import need, FAIL
from peer_origin_061 import inspect, electrical_model
from peer_061 import ROUTED_ERC, assess, score, needs_edit, assembly_bom
from wire_guard_060 import same


REPLY_CHANGES = {
    "board": "",
    "source_key": "",
    "written": False,
    "nets": 0,
    "cam_files": 0,
    "adc_mpn": "foreign",
    "conditional_rise_k": -1,
    "previous": -1,
    "evidence_gaps": ["foreign"],
}


def rejection_plan(files, usage, *, family=None, generation=None):
    """One diagnostic per required fault, including optional measured counters."""
    plan = {
        "sheet_status": "incorrect visible review status",
        **{
            "reply_" + k: "request, constraints or editable package changed"
            for k in REPLY_CHANGES
        },
        "hidden_rating": "stale electrical",
        "probe_conflict": "stale manufacturing",
        "bad_drc_type": "invalid geometry replay",
        "reply_bytes": "wire: cold byte count",
        "request_bytes": "wire: cold byte count",
    }
    thermal = {"thermal", "transfer"}.intersection(files)
    if family in ROUTED_ERC:
        precision_edit = (
            family == "precision" and generation is not None and generation >= 72
            and "recheck" not in files
        )
        need(not thermal and ("edit" in files) == precision_edit, "unexpected external thermal or edit")
        plan["stale_signal" if family == "usb_uart" else f"stale_{family}_copper"] = "stale electrical"
        if precision_edit:
            plan.update(
                changed_precision="stale edit",
                foreign_mesh="precision mesh binding",
                missing_current="precision mesh currents",
                changed_mesh_port="precision circuit solve",
                changed_series="precision channel replay",
                changed_precision_model="precision model or assessment digest",
                bad_precision_state="precision rollback or preview",
            )
        if "recheck" not in files and not precision_edit:
            plan["unreported_edit"] = "unreported edit attempt"
    elif len(thermal) != 1:
        raise ValueError("ambiguous thermal evidence")
    elif "transfer" in files:
        plan.update(
            hidden_transfer_case="stale electrical",
            double_count="thermal sources",
            false_screen="hidden thermal limit",
            different_copper="transfer copper or case digest",
            foreign_iteration="transfer request copper",
            mixed_response="transfer feedback response",
        )
    else:
        plan["different_rise"] = "stale thermal"
    for k in ("input_tokens", "output_tokens"):
        if usage[k] is not None:
            plan[k] = "wire: token count"
    if "edit" in files:
        plan["wrong_rollback"] = "stale edit"
    if "recheck" in files:
        plan["hold_cleared"] = "lost upstream hold"
        if generation is not None and generation >= 64:
            plan["stale_recheck_copper"] = "stale recheck copper"
        if family in ("ether_controller", "ddr_controller"):
            plan["stale_recheck_link"] = "stale recheck copper"
        if family == "ddr_controller":
            plan["stale_drill_pressure"] = "stale recheck copper"
            plan["reply_clock"] = "E_MEMORY_CLOCK summary"
        if family == "ether_controller":
            plan["reply_link"] = "stale controller link summary"
        if family == "usb_uart":
            plan["lost_usb_power"] = "lost USB rail replay"
        if family == "bga_controller" and (generation is None or generation >= 68):
            plan["lost_bga_power"] = "lost BGA rail replay"
            plan["changed_bga_rise"] = "lost BGA rail replay"
    return plan


def project_control(folder, job, engine):
    """Adversarial replay of real bytes without running another project."""
    from copy import deepcopy
    from common_024 import enc
    from peer_061 import project_messages
    from wire_guard_060 import offline, parse

    data = read(folder / "mcp.json")
    pkg = folder / "package"
    args = (job, read(folder / "stdout.json"), read(pkg / "receipt.json"), pkg, engine)
    project_messages(data, *args)
    refused = []

    def expect(reason, trace):
        try:
            project_messages(trace, *args)
        except ValueError as e:
            need(str(e) == reason, "wrong MCP diagnosis " + str(e))
            refused.append(reason)
        else:
            raise ValueError("unexpected MCP acceptance: " + reason)

    trial = deepcopy(data)
    trial["rows"][0]["reply_bytes"] += 1
    expect("MCP transfer counts", trial)
    trial = deepcopy(data)
    trial["rows"].pop()
    trial["frames"].pop()
    expect("missing MCP frame", trial)
    if args[2].get("engine") == "ether_controller":
        # Validate the CLI's typed summary against the receipt before trusting
        # it as the comparator for the MCP payload.
        forged = deepcopy(args[1])
        forged["signal_check"]["ok"] = 1
        try:
            project_messages(data, job, forged, *args[2:])
        except ValueError as exc:
            need(str(exc) == "stale controller link summary", "wrong compact controller diagnosis")
            refused.append(str(exc))
        else:
            raise ValueError("accepted untyped controller link result")
    actions = ()
    if args[2].get("engine") == "ddr_controller":
        actions = ((0, "next", "memory project actions"),)
    if "fabrication" in args[1]:
        if not actions:
            actions = ((0, "next", "manufacturing drawing actions"),)
        actions += ((0, "supplier_approval", "manufacturing drawing actions"),
                    (0, "registration", "manufacturing drawing actions"),
                    (0, "joint_capability", "manufacturing drawing actions"),
                    (0, "requires", "manufacturing drawing actions"))
    if "BOM-accessories.csv" in args[2]["entries"]:
        actions = ((0, "next", "cable project actions"), (0, "required_cable", "cable project actions"))
    for frame, change, expected in (
        *actions,
        (0, "elapsed_us", "MCP summary differs from CLI"),
        (0, "written", "MCP summary differs from CLI"),
        (0, "receipt_sha256", "MCP summary differs from CLI"),
        (0, "adc_mpn", "MCP summary differs from CLI"),
        (-1, "risk", "MCP content does not match the requested chunk"),
        (-1, "content", "file checksum"),
    ):
        trial = deepcopy(data)
        raw = trial["frames"][frame]
        msg = parse(raw[1])
        obj = msg["result"]["content"][0]
        file = parse(obj["text"])
        if change == "written":
            file[change] = True
        elif change in {"supplier_approval", "registration", "joint_capability", "requires"}:
            file["fabrication"][change] = True
        elif change == "next":
            file["next"]["receipt_sha256"] = "0" * 64
        elif change == "elapsed_us":
            file[change] = 10**12
        else:
            file[change] = "?" + (file.get(change) or "")[1:]
        obj["text"] = enc(file).decode()
        raw[1] = enc(msg).decode() + "\n"
        meter = trial["rows"][frame]
        meter["reply_bytes"] = len(raw[1].encode())
        if meter.get("reply_tokens") is not None and offline() is not None:
            meter["reply_tokens"] = len(offline().encode_ordinary(raw[1]))
        expect(expected, trial)
    return dict(rejected=refused, stream=sha(folder / "mcp.json"))


def reopen_plan(pkg, idx):
    """Use the actual archived design and its verified power outcome."""
    d = read(pkg / "design.json")
    held = "engineering_hold" in idx
    s = d["schematic"]
    raw = read(pkg / "review.json")["candidate"]
    cases = {"direct": (d, held), "candidate": (dict(raw, schematic=s), True)}
    if held:
        cases.update(
            solution=(dict(ok=True, solution=d, schematic=s), True),
            result=(dict(ok=True, board=d["board"], result=d, schematic=s), True),
            status=(dict(d, ok=True, holds=[]), True),
        )
        if idx.get("engine") == "bga_controller" and (
            {"through_opening_um", "ground_fill_width_um"} & d["board"]["rules"].keys()
        ):
            # Retain the real board, mask revision and routed copper. Empty approval
            # flags and deletion of the load case cannot authorize that revision.
            stripped = dict(d, ok=True, status="review_only", holds=[])
            stripped.pop("recommended_conditions")
            cases["stripped_mask_review"] = (stripped, True)
        if idx.get("engine") in ("ether_controller", "usb_uart", "ddr_controller"):
            # Nested reopen requests must supply the original differential
            # contract, fixture and explicitly declared access obligations.
            for wrapper in ("solution", "result"):
                obj, _ = cases[wrapper]
                obj.update(link=d["link"], fixture=d["fixture"])
                if idx.get("engine") == "ether_controller" or "required_access" in d:
                    obj["required_access"] = d["required_access"]
    elif "physical" in d:
        cases["failed_screen"] = (
            dict(d, physical=dict(d["physical"], all_screens_met=False)),
            True,
        )

    for tag, (design, blocked) in cases.items():
        if "required_cable" in d:
            design["required_cable"] = d["required_cable"]
        holds = ["upstream"] if blocked else []
        active = next((item for item in (design, design.get("solution", {}), design.get("result", {}))
                       if "recommended_conditions" in item), None)
        if (("physical" in design and idx["power"]["ok"] is False) or
                (active is not None and idx.get("engine") == "bga_controller"
                 and read(pkg / "review.json")["power"]["ok"] is False)):
            holds.append("power_or_thermal")
        yield (
            tag,
            design,
            dict(held=blocked, artifact="blocked" if blocked else "exact", holds=holds),
        )


def reopen_controls(pkg, exe):
    """Verify raw, nested and geometry-only forms keep upstream scope."""
    from common_024 import run

    idx = read(pkg / "receipt.json")
    files = {
        k[4:]: (pkg / k).read_bytes().decode()
        for k in idx["entries"]
        if k.startswith("cam/")
    }
    results = {}
    for tag, design, expected in reopen_plan(pkg, idx):
        projection = run(
            dict(op="schematic_review", design=design, books=idx["books"]), exe=exe
        )
        cam = run(dict(op="fabrication_review", design=design, files=files), exe=exe)
        results[tag] = dict(
            held=projection["held"],
            artifact=cam["artifact"]["status"],
            holds=cam["holds"],
        )
        need(
            same(results[tag], expected)
            and projection["board"] == cam["board"] == idx["board"]
            and cam["ok"] is not expected["held"]
            and (
                cam["artifact"] == {"status": "blocked"}
                if expected["held"]
                else cam["artifact"]["manifest_sha256"]
                == idx["entries"]["cam/manifest.json"]
            ),
            "sheet/CAM disagree on " + tag,
        )
    result = dict(engine=sha(exe), receipt=sha(pkg / "receipt.json"), cases=results)
    if "BOM-accessories.csv" in idx["entries"]:
        import usb_panel
        result["accessory"] = usb_panel.reopen(read(pkg / "design.json"), idx["books"], exe)
    if electrical_model(idx) == "buck_layout":
        import reopen_power
        result["power_ports"] = reopen_power.controls(pkg, exe=exe)
    return result


def factory_controls(pkg, maker):
    # The mixed-hole audit already replayed these artwork and probe mutations.
    if (read(pkg / "receipt.json").get("engine") == "usb_uart"
        and read(pkg / "source.json")["electrical"].get("topology") != "bus_ldo_io"):
        controls = {k: maker[k] for k in ("vip_controls", "film_controls", "dft_controls", "assembly_controls")}
        controls["finish"] = maker["finish"]["rejections"]
        need(all(controls.values()), "missing mixed artwork challenges")
        return controls
    from test_general_fab_061 import run as challenge
    return challenge(pkg, Path("."), maker)["additional_controls"]


def heat_controls(pkg, idx):
    """Keep heat-only failures reproducible even when structural review succeeds."""
    if idx.get("engine") == "usb_uart" and idx["power"]["ok"] is False:
        from test_usb_heat import exercise
        return dict(usb_heat=exercise(pkg, Path(".")))
    return {}


def verify_controls(directory, actual, facts, maker, usage, *, generation=None):
    """Replay manufacturing faults and validate every recorded diagnosis offline."""

    pkg = directory / "cold/initial/package"
    idx = read(pkg / "receipt.json")
    if "transfer" in facts["files"]:
        from interface_erc_062 import check_pressure

        check_pressure(pkg, read(directory / "electrical.json"))
    expected = dict(
        revision=facts["revision"],
        contract_sha256=sha(directory / "contract.json"),
        explicit_conflict=FAIL,
        rejected=rejection_plan(facts["files"], usage, family=electrical_model(idx), generation=generation),
        reopen=dict(
            engine=facts["engine"],
            receipt=sha(pkg / "receipt.json"),
            cases={tag: row for tag, _, row in reopen_plan(pkg, idx)},
        ),
        factory=factory_controls(pkg, maker),
        **heat_controls(pkg, idx),
    )
    if "BOM-accessories.csv" in idx["entries"]:
        import usb_panel
        expected["reopen"]["accessory"] = usb_panel.reopen(read(pkg / "design.json"), idx["books"])
    if electrical_model(idx) == "buck_layout":
        import reopen_power
        recorded = actual.get("reopen", {}).get("power_ports")
        need(isinstance(recorded, dict), "missing output controls")
        expected["reopen"]["power_ports"] = reopen_power.controls(pkg, recorded=recorded)
    need(same(actual, expected), "incomplete peer controls")


def controls(directory, *, scratch=None, generation=None):
    """Reuse a single disposable tree. Never run an executable or edit the input."""
    directory = Path(directory)
    contract = read(directory / "contract.json")
    index = sha(directory / "contract.json")
    need(not contract.get("failure"), "missing peer package")
    usage = read(directory / "cold/initial/cost.json")
    stage_pkg = directory / "cold/initial/package"
    receipt = read(stage_pkg / "receipt.json")
    family = electrical_model(receipt)
    plan = rejection_plan(contract["files"], usage, family=family, generation=generation)
    rejected = {}

    def reject(tag, fn):
        try:
            fn()
        except ValueError as exc:
            need(str(exc) == plan[tag], "wrong " + tag + " diagnosis: " + str(exc))
            rejected[tag] = str(exc)
        else:
            raise ValueError("accepted " + tag)

    with TemporaryDirectory(dir=scratch) as temp:
        work = Path(temp)
        need(
            not work.resolve().is_relative_to(directory.resolve()),
            "scratch inside input",
        )
        for name in ["cold", "branch", "capture_heat"]:
            if (directory / name).exists():
                copytree(directory / name, work / name)
        for key, expected in contract["files"].items():
            need(
                key
                in {
                    "origin",
                    "electrical",
                    "replay",
                    "manufacturing",
                    "edit",
                    "thermal",
                    "transfer",
                    "recheck",
                },
                "unknown peer evidence",
            )
            copy2(directory / (key + ".json"), work / (key + ".json"))
            need(sha(work / (key + ".json")) == expected, "stale " + key)
        copy2(directory / "contract.json", work / "contract.json")
        stage = work / "cold/initial"
        pkg = stage / "package"
        req = read(stage / "input.json")
        reply = stage / "stdout.json"
        raw = reply.read_bytes()
        from peer_origin_061 import visible_status

        page = next(pkg.glob("page-*.svg"))
        reject(
            "sheet_status",
            lambda: visible_status(
                {page.name: page.read_bytes()}, not read(reply)["sheet_held"]
            ),
        )
        for field, bad in REPLY_CHANGES.items():
            save(reply, {**read(reply), field: bad})
            reject(
                "reply_" + field,
                lambda: inspect(pkg, req, mutate=False),
            )
            reply.write_bytes(raw)
        if "reply_clock" in plan:
            forged = read(reply)
            forged["clock_hz"]["fast"] += 1
            save(reply, forged)
            reject("reply_clock", lambda: inspect(pkg, req, mutate=False))
            reply.write_bytes(raw)
        if "reply_link" in plan:
            forged = read(reply)
            forged["signal_check"]["mesh"]["margin_after_delta_ohm"] = 1e6
            save(reply, forged)
            reject("reply_link", lambda: inspect(pkg, req, mutate=False))
            reply.write_bytes(raw)

        def changed(label, key, doc):
            f = work / (key + ".json")
            before = f.read_bytes()
            save(f, doc)
            proof = read(directory / "contract.json")
            proof["files"][key] = sha(f)
            save(work / "contract.json", proof)
            reject(label, lambda: assess(work, contract["project"], contract["engine"], generation=generation))
            f.write_bytes(before)
            copy2(directory / "contract.json", work / "contract.json")

        erc = read(work / "electrical.json")
        app = erc["application"]
        devices = app["components"]
        # Locate a real guaranteed check, without relying on a reference name.
        for ref, row in devices.items():
            if family == "ddr_controller":
                import ddr_parts_039 as parts
                if row["mpn"] != parts.MPU:
                    continue
                margins = erc["operating"]["M07"]["margins"]
                need(margins["mpu_frequency_hz"] >= 0, "no qualifying controller corner")
                margins["mpu_frequency_hz"] = -1
                break
            if "checks" not in row:
                if "rated_v" not in row["limits"]:
                    continue
                row["limits"]["rated_v"] = -1
            else:
                digital = row["checks"].get("digital_v")
                if not digital or digital["pressure"]:
                    continue
                digital["allowed"][1] = digital["applied"][1] - 0.5
                digital["margin"] = -0.5
                row["limits"]["v_digital_max_v"] = digital["allowed"][1]
            break
        else:
            raise ValueError("no applicable rated limit")
        changed("hidden_rating", "electrical", erc)
        violation = "injected"
        if family == "ddr_controller":
            from peer_061 import operating_row
            detail = erc["operating"]["M07"]
            erc["operating"]["M07"] = operating_row(
                detail["requires"], detail["pressure"], detail["margins"]
            )
            violation = "mpu_frequency_hz"
        row.update(status=FAIL, violations=[violation])
        app["failed"].append(ref)
        if ref in app["missing"]:
            app["missing"].remove(ref)
        app["status"] = FAIL
        explicit = score(
            assembly_bom(read(pkg / "design.json")),
            read(work / "origin.json"),
            erc,
            read(work / "manufacturing.json"),
            dict(status="PASS"),
            read(work / "edit.json") if "edit" in contract["files"] else None,
            generation=generation,
        )
        need(
            explicit["structural"] == FAIL
            and explicit["records"]["M02"]["status"] == FAIL,
            "conflict deferred to L4",
        )

        factory = read(work / "manufacturing.json")
        first = next(iter(factory["checks"]["M11"]["contacts"].values()))
        first["nominal"]["minimum_um"] = -1
        changed("probe_conflict", "manufacturing", factory)
        replay = read(work / "replay.json")
        replay["check"]["geometry_drc"] = "false"
        changed("bad_drc_type", "replay", replay)
        from wire_guard_060 import project_cost

        def check_cost(key):
            inflated = dict(usage)
            inflated[key] += 1
            project_cost(stage, inflated, req, contract["engine"])

        for key in ("reply_bytes", "request_bytes", "input_tokens", "output_tokens"):
            if key in plan:
                reject(key, lambda: check_cost(key))
        if "recheck" in contract["files"]:
            cleared = read(work / "recheck.json")
            cleared.update(ok=True, holds=[], artifact=dict(status="ready"))
            changed("hold_cleared", "recheck", cleared)
            if "stale_recheck_copper" in plan:
                stale = read(work / "recheck.json")
                stale["binding"]["routes_sha256"] = "0" * 64
                changed("stale_recheck_copper", "recheck", stale)
            if "stale_drill_pressure" in plan:
                stale = read(work / "recheck.json")
                stale["binding"]["pressure_sha256"] = "0" * 64
                changed("stale_drill_pressure", "recheck", stale)
            if "stale_recheck_link" in plan:
                stale = read(work / "recheck.json")
                stale["binding"]["link_sha256"] = "0" * 64
                changed("stale_recheck_link", "recheck", stale)
            for case in ("lost_usb_power", "lost_bga_power", "changed_bga_rise"):
                if case in plan:
                    stale = read(work / "recheck.json")
                    if case == "changed_bga_rise":
                        stale["power"]["max_rise_k"] += 1.0
                    else:
                        stale.pop("power")
                    changed(case, "recheck", stale)
        if family in ROUTED_ERC:
            item = read(work / "electrical.json")
            if family == "usb_uart":
                item["signal"]["evidence"]["routes_sha256"] = "0" * 64
                changed("stale_signal", "electrical", item)
            else:
                item["application"]["binding"]["routes_sha256"] = "0" * 64
                changed(f"stale_{family}_copper", "electrical", item)
            if "unreported_edit" in plan:
                save(work / "edit.json", {"status": FAIL})
                reject("unreported_edit", lambda: needs_edit(work, read(work / "origin.json"), generation))
        elif "transfer" in contract["files"]:
            from interface_erc_062 import check_pressure
            from can_evidence_047 import canonical

            item = read(work / "transfer.json")
            electrical = read(work / "electrical.json")
            check_pressure(pkg, electrical)
            # Removing a failing pressure observation must not be hidden by
            # re-signing the summary. Re-injecting bus heat must fail at source.
            heat = electrical["operating"]["M05"]
            key = min(
                (k for k in heat["pressure"] if "_eta_" in k),
                key=heat["pressure"].get,
            )
            del heat["pressure"][key]
            heat["pressure_exceeded"] = [
                k for k in heat["pressure_exceeded"] if k != key
            ]
            changed("hidden_transfer_case", "electrical", electrical)
            row = next(c for c in item["cases"] if c["mode"] == "line_load")
            pad = next(iter(row["conditions"]["watts"]))
            row["conditions"]["watts"][pad] += sum(row["local_load_w"])
            changed("double_count", "transfer", item)
            item = read(work / "transfer.json")
            worst = min(item["cases"], key=lambda c: c["result"]["thermal_margin_k"])
            worst["result"]["ok"] = not worst["result"]["ok"]
            changed("false_screen", "transfer", item)
            # Keep the nominal board key. Substitute one pre-probe route
            # identity, then replace single iterations even after rehashing.
            item = read(work / "transfer.json")
            row = item["cases"][-1]
            original = read(pkg / "source.json")["solution"]["routes"]
            need(
                canonical(original) != row["binding"]["routes_sha256"],
                "inactive copper test",
            )
            row["binding"]["routes_sha256"] = canonical(original)
            changed("different_copper", "transfer", item)
            for label, field in (
                ("foreign_iteration", "request_sha256"),
                ("mixed_response", "response"),
            ):
                item = read(work / "transfer.json")
                donor, row = item["cases"][-2:]
                row["feedback"][-1][field] = donor["feedback"][-1][field]
                binding = row.pop("binding")
                identity = {k: binding[k] for k in ("revision", "engine_sha256")}
                binding["case_sha256"] = canonical([identity, row])
                row["binding"] = binding
                changed(label, "transfer", item)
        else:
            thermal = read(work / "thermal.json")
            thermal["cases"][0]["rise_k"] += 1
            changed("different_rise", "thermal", thermal)
        if "edit" in contract["files"]:
            edit = read(work / "edit.json")
            edit["transport"]["restored"] = edit["child"]
            changed("wrong_rollback", "edit", edit)
            if "changed_precision" in plan:
                from precision_edit import controls as precision_controls

                edit = read(work / "edit.json")
                edit["post_edit"]["child"]["screen"]["guaranteed"] = True
                changed("changed_precision", "edit", edit)
                precision_controls(work / "branch", contract["engine"], reject)
    need(rejected == plan, "incomplete fault exercises")
    need(sha(directory / "contract.json") == index, "modified original")
    return dict(
        revision=contract["revision"],
        contract_sha256=index,
        rejected=rejected,
        explicit_conflict=FAIL,
        **heat_controls(stage_pkg, receipt),
    )
