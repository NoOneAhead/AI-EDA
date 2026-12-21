"""Offline review of a held controller, its probe edits and the actual bus copper.

The structure-only gate is separate from SI sensitivity, independent CAM and L3.
"""
from math import dist, isclose, sqrt
from pathlib import Path

from carrier_physical_061 import canonical, check, document


def probe_edits(src, access):
    original = src["solution"]
    board = original["board"]
    edits = {v["net"]: v for v in access["added"]}
    contacts = {v["net"]: v for v in access["contacts"]}
    summary = access["walk_search"]
    order = dict(summary["order_net_shortest_um"])
    distances = [v for v in order.values() if v is not None]
    check(
        summary["max_length_um"] == access["bend_search"]["max_length_um"] == 8000
        and 0 <= summary["survey_checks"] <= summary["checks"]
        and summary["checks"] + access["bend_search"]["checks"] <= access["checks"]
        <= access["budget"] == 120000
        and len(order) == len(summary["order_net_shortest_um"])
        and distances == sorted(distances, reverse=True)
        and not access["blocked"] and not access["missing"] and not access["open"],
        "E_PROBE_BUDGET",
    )
    domains = original["diagnostic"]["domains"]
    required = sorted(set(domains["power"] + domains["references"]))
    protected = {n for p in board["coupled"] for n in p["nets"]}
    protected.update(n for a, b, _ in board["pairs"] for n in [a, b])
    check(
        required == src["required_access"] and set(required) <= contacts.keys()
        and sorted(contacts) == access["nets"]
        and len(contacts) == len(access["contacts"])
        and len(edits) == len(access["added"]) and sorted(edits) == access["before_missing"]
        and not (edits.keys() & (protected | set(board["locked"])))
        and canonical(access["board"]) == canonical(
            dict(board, probes=sorted(set(board["probes"]) | edits.keys()))
        ),
        "E_PROBE_OBLIGATION",
    )
    walked = []
    for a, b in zip(original["routes"], access["routes"], strict=True):
        k = a["net"]
        expected = a
        if k in edits:
            e = edits[k]
            x, z, layer = e["from"], e["at"], e["layer"]
            route = e.get("path", [x, *([e["bend"]] if "bend" in e else []), z])
            steps = [[i, j, layer] for i, j in zip(route, route[1:]) if i != j]
            length = sum(dist(i, j) for i, j, _ in steps)
            if e.get("walk"):
                walked.append(k)
            check(
                a["probe"] is None and k in contacts and layer in {1, len(board["copper"])}
                and contacts[k]["at"] == z and contacts[k]["layer"] == layer
                and (k in order) == (e.get("walk") is True)
                and route[0] == x and route[-1] == z
                and all((i[0] == j[0]) != (i[1] == j[1]) for i, j, _ in steps)
                and length == e["added_um"] <= 8000,
                "E_PROBE_PATH",
                k,
            )
            expected = dict(a, probe=[z, layer], lines=a["lines"] + steps)
        check(canonical(expected) == canonical(b), "E_PROBE_COPPER", k)
    check(sorted(walked) == sorted(order), "E_PROBE_ORDER")
    return dict(probes=len(contacts), walked=walked, added_um=sum(v["added_um"] for v in edits.values()))


def binding(d, src, review, receipt):
    sol, access, audit = src["solution"], review["candidate"], review["bus"]
    screen = receipt["route_screen"]
    held = receipt.get("engineering_hold")
    fail = src["hard_failures"]
    expected = fail + ([] if audit["ok"] else ["impedance_or_flight_time"])
    expected.append("electrical_qualification_pending")
    check(
        held and receipt["engine"] == src["mode"] == "ddr_controller"
        and review["holds"] == ["upstream"] and src["ok"] is False
        and receipt["holds"] == src["holds"] == expected and screen["hard_failures"] == fail
        and screen["clock"] == src["screen"]["clock"]
        and screen["access"] == review["access"] == receipt["access"]
        and receipt["signal_check"] == src["signal_check"]
        and receipt["execution_digest"] == canonical(receipt["execution"])
        and src["routed"] is sol["ok"] is sol["geometry_drc"] is True
        and sol["key"] == access["base_key"] == screen["copper"]["board"]
        and canonical([sol["key"], sol["routes"]]) == sol["revision"] == screen["copper"]["revision"]
        and not sol["open"] and sol["connected"] == sol["nets"] == len(d["routes"])
        and d["required_access"] == src["required_access"]
        and d.get("package_revisions") == src.get("package_revisions"),
        "E_MEMORY_SOURCE",
    )
    check(
        d["link"] == src["link"] == access["link"] == audit["pairs"]["conditions"]
        and d["key"] == audit["board"] == audit["pairs"]["board_key"]
        and canonical(d["routes"]) == audit["routes_sha256"] == audit["pairs"]["routes_sha256"]
        and access["verification"]["link"] == audit["pairs"]
        and audit["differential"] == audit["pairs"]["metrics"]
        and audit["pairs"]["ok"] is audit["pairs_ok"] is access["verification"]["ok"] is True
        and audit["qualified"] is audit["measured"] is audit["pairs"]["protocol"] is False
        and src["signal_check"]["calibrated"] is False
        and src["signal_check"]["status"] == audit["status"],
        "E_MEMORY_SIGNALS",
    )
    return probe_edits(src, access)


class Fields:
    """Reuse independent solves for equivalent sections, never native field values."""

    def __init__(self):
        self.solves = {}
        self.studies = {}

    def value(self, board, corner, layer, pitch, row, paired):
        from section_reference import section_values

        section = row["section"]
        cu, gap = board["copper"], board["dielectric"]
        layers = sorted(map(int, board["planes"]))
        refs = [level for level in layers if level < layer][-1:] + [level for level in layers if level > layer][:1]

        def separation(ref):
            first, last = sorted((layer, ref))
            return (sum(gap[first-1:last-1]) * corner["dielectric_scale"]
                    + sum(cu[first:last-1]))

        width = board["line"] - 2 * corner["etch_um"]
        params = dict(op="impedance", level=3, width_um=width, er=corner["er"],
                      copper_um=cu[layer-1], height_um=separation(refs[0]))
        if len(refs) == 2:
            params["upper_um"] = separation(refs[1])
        if paired:
            check(refs == [row["reference_layer"]] and row["layer"] == layer
                  and row["estimate"] == ("parallel" if pitch else "twice_isolated"),
                  "E_PAIR_REFERENCE")
            if pitch:
                params["gap_um"] = pitch - width
        else:
            check(refs == row["references"] and row["ac_reference_assumed"] is any(
                board["planes"][str(r)] != board["ground"] for r in refs), "E_TRACE_REFERENCE")
            params["mesh_um"] = min(4., max(1.5, min(map(separation, refs)) / 20.))
        check(params == section, "E_FIELD_SECTION", layer)
        key = canonical(params)
        if key not in self.solves:
            self.solves[key] = [section_values(params, s, graded=True) for s in (2., 1., .75)]
        raw = self.solves[key]
        multiplier = 2 if paired else 1
        native = row["diff_ohm" if paired else "z_ohm"]
        case = dict(section=params, differential=paired, native_ohm=native,
                    native_delay_s_m=row["delay_s_m"],
                    direct_ohm=[multiplier*f["z_ohm"] for f in raw],
                    direct_delay_s_m=[f["delay_s_m"] for f in raw])
        check(self.studies.setdefault(key, case) == case, "E_DUPLICATE_SECTION")
        return case["direct_ohm"][-1], case["direct_delay_s_m"][-1]

    def report(self):
        out = {}
        for name, paired in (("differential", True), ("single", False)):
            rows = [v for v in self.studies.values() if paired == v["differential"]]
            values = [r["direct_ohm"][-1] for r in rows]
            out[name] = dict(
                count=len(values), direct_ohm=[min(values), max(values)],
                max_last_change_ohm=max(abs(r["direct_ohm"][-1]-r["direct_ohm"][-2]) for r in rows),
                max_native_difference_ohm=max(abs(r["direct_ohm"][-1]-r["native_ohm"]) for r in rows),
                max_delay_relative_difference=max(
                    abs(r["direct_delay_s_m"][-1]/r["native_delay_s_m"]-1) for r in rows
                ),
            )
        return dict(**out, steps_um=[2., 1., .75], sections=self.studies)


def strobes(b, nets, audit, fields):
    from usb_repair_046 import path, sections
    from usb_review_046 import pin_xy

    pins = pin_xy(b)
    link = audit["pairs"]
    values, impedance, physical = {}, [], []
    for spec, pair in zip(b["coupled"], link["pairs"], strict=True):
        check(spec["nets"] == pair["nets"], "E_PAIR_ORDER")
        traces = []
        for i, net in enumerate(spec["nets"]):
            a, z = [pins[r[i]] for r in spec["pins"]]
            run = nets[net]
            trunk = path(run, a, z, a)
            check(not run.get("width_um") and len(run["vias"]) == spec["transitions"]
                  == sum(x[2] != y[2] for x,y in trunk)
                  and all(v["first"] == 1 and v["last"] == len(b["copper"]) for v in run["vias"]),
                  "E_PAIR_TRUNK")
            traces.append(trunk)
        lengths = [sections(traces[i], traces[1-i]) for i in (0, 1)]
        expected = set(lengths[0]) | set(lengths[1])
        for i, (c, corner) in enumerate(zip(pair["corners"], link["conditions"]["corners"], strict=True)):
            full = c["full_trunk"]
            rows = {(f["layer"], f["pitch_um"]): f for f in full["sections"]}
            check(len(rows) == len(full["sections"]) and set(rows) == expected and i == c["index"],
                  "E_PAIR_SECTIONS")
            thickness = sum(b["dielectric"]) * corner["dielectric_scale"] + sum(b["copper"])
            base = spec["transitions"] * thickness * sqrt(corner["er"]) / 299.792458
            direct, native = [base]*2, [base]*2
            for key, row in rows.items():
                z, delay = fields.value(b, corner, *key, row, True)
                impedance.append(row["diff_ohm"])
                physical.append(z)
                for side, spans in enumerate(lengths):
                    length = spans.get(key, 0.)
                    check(isclose(row["length_um"][side], length, abs_tol=1e-7), "E_PAIR_LENGTH")
                    direct[side] += 1e6 * length * delay
                    native[side] += 1e6 * length * row["delay_s_m"]
            check(all(isclose(x,y,abs_tol=1e-7) for x,y in zip(full["delay_ps"],native,strict=True))
                  and isclose(abs(native[0]-native[1]),full["skew_ps"],abs_tol=1e-7)
                  and full["ok"] is True and not full["failures"], "E_PAIR_TIME")
            values[spec["nets"][0], i] = native, direct
    metrics = audit["differential"]["full_trunk"]
    check([min(impedance), max(impedance)] == metrics["diff_range_ohm"]
          and len(impedance) == metrics["section_count"], "E_PAIR_INVENTORY")
    return values, dict(count=len(physical), direct_ohm=[min(physical),max(physical)],
                        max_leg_skew_ps=max(abs(a-b) for _, (a,b) in values.values()))


def byte_review(board, nets, src, receipt, audit, fields):
    from flight_039 import shortest

    spec = receipt["design_spec"]
    summary = receipt["signal_check"]
    tol, skew = spec["impedance_tolerance"], spec["max_byte_skew_ps"]
    lo, hi = [spec["se_ohm"] * (1 + v) for v in (-tol, tol)]
    conditions = src["link"]
    check(
        spec["op"] == "ddr_controller" and receipt["base_spec"] == spec
        and conditions["min_ohm"] == spec["ck_ohm"] * (1 - tol)
        and conditions["max_ohm"] == spec["ck_ohm"] * (1 + tol)
        and summary["limit_ps"] == skew and summary["single_limit_ohm"] == [lo, hi]
        and conditions["full_trunk"] is True and conditions["corners"] == [
            dict(er=x, dielectric_scale=y, etch_um=z)
            for x,y,z in ((4.1,1,0),(4.25,.96,-1),(3.95,1.04,1))
        ], "E_MEMORY_TARGETS",
    )
    times, paired = strobes(board, nets, audit, fields)
    table = {}
    single = []
    for item in audit["field"]:
        i, layer, row = item["index"], item["layer"], item["result"]
        z, delay = fields.value(board, conditions["corners"][i], layer, None, row, False)
        check(isclose(sqrt(row["l_h_m"]/row["c_f_m"]), row["z_ohm"])
              and isclose(sqrt(row["l_h_m"]*row["c_f_m"]), row["delay_s_m"]),
              "E_TRANSMISSION_LINE")
        single.append(row["z_ohm"])
        table[i,layer] = row, z, delay
    expected = {(net, strobe) for net, strobe,_ in board["pairs"] if (strobe,0) in times}
    check(
        len(expected) == len(audit["members"]) == audit["signals"] == summary["signals"]
        and {(m["net"],m["strobe"]) for m in audit["members"]} == expected
        and audit["corners"] == len(conditions["corners"]) == summary["corners"]
        and len(table) == len(audit["field"]) == audit["sections"]
        and [min(single), max(single)] == audit["single_ohm"] == summary["single_ohm"]
        and summary["differential_ohm"] == audit["differential"]["full_trunk"]["diff_range_ohm"],
        "E_MEMORY_INVENTORY",
    )
    blocked_z, blocked_skew, data, used, deltas = [], [], {}, set(), []
    for m in audit["members"]:
        k = m["net"]
        check(not nets[k].get("width_um"), "E_MEMORY_WIDTH")
        lengths, hops, stub = shortest(board, nets[k])
        wall = sum(d for _, d in hops)
        check(set(lengths) == set(map(int, m["layer_um"]))
              and all(isclose(d,m["layer_um"][str(level)],abs_tol=1e-7) for level,d in lengths.items())
              and isclose(wall, m["travelled_via_um"], abs_tol=1e-7)
              and isclose(stub, m["stub_um"], abs_tol=1e-7)
              and isclose(sum(lengths.values())+wall,m["length_um"],abs_tol=1e-7),
              "E_BYTE_LENGTH", k)
        cases = []
        for i, (c, row) in enumerate(zip(conditions["corners"], m["corners"], strict=True)):
            depth = sum(d+(c["dielectric_scale"]-1)*board["dielectric"][j] for j,d in hops)
            direct = native = depth * sqrt(c["er"]) / 299.792458
            z_failed, native_z = [], True
            for level, length in lengths.items():
                used.add((i,level))
                f, z, delay = table[i,level]
                direct += 1e6 * length * delay
                native += 1e6 * length * f["delay_s_m"]
                native_z &= lo <= f["z_ohm"] <= hi
                if not lo <= z <= hi:
                    z_failed.append(level)
            earlier, actual = times[m["strobe"], i]
            delta = abs(native-earlier[0])
            deltas.append(delta)
            check(i == row["index"] and isclose(row["data_ps"],native,abs_tol=1e-7)
                  and isclose(row["strobe_ps"],earlier[0],abs_tol=1e-7)
                  and isclose(row["delta_ps"],delta,abs_tol=1e-7)
                  and row["delay_ok"] is (delta <= skew) and row["impedance_ok"] is native_z
                  and row["ok"] is (native_z and delta <= skew), "E_BYTE_TIME", k)
            cases.append(dict(direct_ps=direct, strobe_ps=actual[0], delta_ps=abs(direct-actual[0]),
                              out_of_range=sorted(z_failed), reported_delta_ps=row["delta_ps"]))
        if not all(v["impedance_ok"] for v in m["corners"]):
            blocked_z.append(k)
        if not all(v["delay_ok"] for v in m["corners"]):
            blocked_skew.append(k)
        data[k] = dict(via_um=wall, stub_um=stub, corners=cases)
    failures = sorted(set(blocked_z + blocked_skew))
    check(used == table.keys() and summary["impedance_failed"] == blocked_z
          and summary["skew_failed"] == blocked_skew and audit["failed_signals"] == failures
          and isclose(max(deltas), audit["max_delta_ps"], abs_tol=1e-7)
          and isclose(max(deltas), summary["max_delta_ps"], abs_tol=1e-7)
          and audit["ok"] is (not failures)
          and audit["status"] == ("screen_failed" if failures else "conditional_only"),
          "E_MEMORY_VERDICT")
    return dict(
        paired=paired, members=data, reported_failed=failures, max_delta_ps=max(
            v["delta_ps"] for m in data.values() for v in m["corners"]),
        direct_skew_failed=sorted(k for k,m in data.items() if any(
            v["delta_ps"] > skew for v in m["corners"])),
        direct_impedance_failed=sorted(k for k,m in data.items() if any(
            v["out_of_range"] for v in m["corners"])),
    )

def circuit_facts(root, src):
    """Use the card catalog and separately transcribed ball maps for both reviewers."""
    import ddr_parts_039 as parts

    root = Path(root)
    library = root / "library"
    book = parts.reference(library / "ddr/parts.json")
    parts.order_options(book, parts.reference(library / "ddr/oscillators.json"))
    base = parts.reference(library / "bga/parts.json")
    records = dict(book["parts"])
    for name in book["interfaces"]["imports"]["bga"]:
        check(name not in records, "E_MEMORY_IMPORT")
        records[name] = base["parts"][name]
    oracles = {m: parts.reference(root / "knowledge/data22" / f"oracle-{m}.json", h)
               for m,h in parts.ORACLES.items()}
    parts.oracle_check(book, oracles)
    parts.bind_oscillator(book, src["schematic"]["bom"])
    parts.parts_check(book)
    from fine_stock import periphery
    records = periphery(records, root, src)
    circuit = parts.net_check(src, book, records, oracles)
    placement = parts.geometry_check(src, book, records, oracles)
    clock = parts.speed_check(book)
    return book, circuit, placement, clock, records, oracles


def origin(root, receipt, src, d, review, reply, *, mutate):
    """Reconcile the two component books, independent ball maps and solver ledger."""
    from common_024 import sha
    from ddr_witness import board_identity, lengths
    import ddr_parts_039 as parts
    import readback_034 as rb

    root = Path(root)
    policy = root / "library/brief/screen.json"
    library = root / "library"
    audit = review["bus"]
    sol, access = src["solution"], review["candidate"]
    spec, screen = receipt["design_spec"], receipt["route_screen"]
    contacts = binding(d, src, review, receipt)
    check(
        receipt["base_spec"] == spec and receipt["books"] == ["ddr", "bga"]
        and sha(policy) == receipt["policy_digest"]
        and reply["signal_check"] == src["signal_check"]
        and reply["independent_review"] == "UNKNOWN"
        and reply["risk"] == "engineering_hold"
        and reply["blockers"] == receipt["holds"]
        and sol["board"]["process"] == d["board"]["process"]
        and canonical([d["board"], rb.reference(library / "hdi/index.json")["entries"][
            d["board"]["process"]],sol["pins"]]) == d["key"],
        "E_MEMORY_BOARD",
    )
    check(
        d["fixture"] == src["fixture"] and d["fixture"]["drill_pressure"] == dict(
            xy_each_um=50, tool_plus_um=75)
        and access["search_reserve_um"] == 170
        and reply["access"] == dict(
            status="geometry_pass", contacts=len(access["contacts"]), missing=[],
            checks=access["checks"], budget=access["budget"],
            drill_pressure_margin_um=access["drill_pressure_audit"]["worst"]["pressure_margin_um"]),
        "E_MEMORY_PRESSURE",
    )
    board_identity(src, screen["copper"], root)
    work = sol["diagnostic"]["work"]
    limit = min(src["request"]["board_limit"], len(work)*sol["board"]["budget"])
    check(set(work) == {r["net"] for r in d["routes"]}
          and all(type(v) is int and 0 <= v <= sol["board"]["budget"] for v in work.values())
          and sum(work.values()) == sol["expanded"] == screen["copper"]["expanded"]
          and 0 <= sol["diagnostic"]["remaining"] == limit-sol["expanded"]
          and len(work) == sol["nets"] == screen["copper"]["nets"], "E_MEMORY_WORK")
    import surface_review

    extra = {}
    faults = {}
    before_taps = []
    if "surface_repair" in src["request"] or "surface_repair" in sol["diagnostic"]:
        check(src["request"].get("surface_repair") is True
              and isinstance(sol["diagnostic"].get("surface_repair"), dict),
              "E_MEMORY_SURFACE")
        extra["surface"] = surface_review.audit(sol["board"], sol, board_limit=limit, before_taps=before_taps)
        if mutate:
            faults = surface_review.controls(
                sol["board"], sol, board_limit=limit)
    if "fine_stock" in src:
        from fanout_transfer import audit as transfer_check
        extra["transfer"], refused = transfer_check(src, root, before_taps, mutate)
        faults.update({"fanout."+k: v for k,v in refused.items()})
    paths = lengths(sol, screen["copper"])
    check(not paths["failed"] and not paths["strict_open"] and not paths["skipped"]
          and screen["attempts"] == 1 and screen["strict_length_rules"] is True, "E_MEMORY_PATH")
    book, circuit, placement, clock, records, oracles = circuit_facts(root, src)
    window = clock["proportional_clock_assumption"]
    hz = clock["mtps"] * 5e5
    check(reply["clock_hz"] == dict(fast=screen["clock"]["fast_hz"], max=screen["clock"]["max_hz"]),
          "E_MEMORY_CLOCK", "summary")
    check(spec["mtps"] == clock["mtps"] and spec["minimum_mib"] <= clock["capacity_mib"]
          and spec["bus_bits"] == book["interfaces"]["ddr"]["bus_bits"]
          and isclose(1e9 / window["shortest_ns"], screen["clock"]["fast_hz"], rel_tol=1e-12)
          and isclose(1e9 / window["longest_ns"], screen["clock"]["slow_hz"], rel_tol=1e-12)
          and isclose(screen["clock"]["max_hz"], hz)
          and (window["covered"] is False) == ("MPU_FMAX_CORNER" in src["hard_failures"])
          and (not all(next(v for v in window["bins"] if v["cl"]==clock["cl"]
                           and v["cwl"]==clock["cwl"])["osc_corners_memory"]))
              == ("DDR_CL6_CWL5_CORNER" in src["hard_failures"]), "E_MEMORY_CLOCK")
    rejected = parts.negative_nets(src, book, records, oracles) if mutate else []
    # Mutations run on the first cold instance only. Keep their results in
    # origin.rejected, separate from the design evidence compared on both.
    rejected.extend(f"surface.{name}: {failure}" for name, failure in faults.items())
    return dict(access=contacts, circuit=circuit, placement=placement, clock=clock,
                rules=len(paths["passed"]), expanded=sol["expanded"], nets=sol["nets"],
                bus_failed=audit["failed_signals"], **extra), rejected


def evidence(pkg, *, root=Path("."), memo=None):
    """Rerun field and flight sensitivities against the probed design in the receipt."""
    import carrier_physical_061 as geo
    from ether_origin import resolved

    d, src, receipt, identity = geo.package(pkg)
    review = document(pkg / "review.json")
    board = resolved(d, root)["board"]
    nets = {r["net"]: r for r in d["routes"]}
    f = Fields()
    if memo is not None:
        f.solves = memo
    result = byte_review(board, nets, src, receipt, review["bus"], f)
    check(geo.package(pkg)[3] == identity, "E_CHANGED_PACKAGE")
    return dict(
        identity=identity,
        sensitivity=result,
        fields=f.report(),
        qualified=False, measured=False, production=False,
        scope=("Independent graded-grid direct solve of the declared homogeneous sections. "
               "Same finite boundaries and three correlated screening corners. "
               "Reconstructed centre lines, layer changes and differential overlaps. "
               "No loads, launches, calibration, eye, crosstalk or command timing."),
    )


def probe_call(pkg):
    src = document(pkg / "source.json")
    probe = document(pkg / "review.json")["candidate"]
    deck = src["solution"]
    q = dict(op="power_access", board=deck["board"], routes=deck["routes"], repair=True,
             nets=src["required_access"], fixture=src["fixture"], link=src["link"],
             allow_walk=True, search_reserve_um=probe["search_reserve_um"])
    return q, {k: v for k, v in probe.items() if k not in {"board", "routes", "verification", "link"}}


def exercise(exe, pkg, dest, *, compare=None):
    """Price a compact power_access call with fixed inputs and exact output replay."""
    from hashlib import sha256
    from time import perf_counter
    from common_024 import enc, run, sha, save
    from hardware_037 import tokenizer

    q, expected = probe_call(pkg)
    dest.mkdir(parents=True, exist_ok=False)
    bpe = tokenizer()
    cases = [compare, exe, exe, compare] if compare else [exe]
    results = []
    for i, program in enumerate(cases):
        engine = sha(program)
        wire = []
        start = perf_counter()
        raw = run(q, exe=program, wire=wire)
        duration = perf_counter()-start
        check(engine == sha(program) and enc(q) == wire[0].encode(), "E_COST_SOURCE")
        check(raw == expected, "E_CONTACT_REPLAY")
        save(dest/f"reply-{i}.json",raw)
        results.append(dict(
            engine=engine, seconds=duration, calls=1,
            request_bytes=len(wire[0].encode()), reply_bytes=len(wire[1].encode()),
            input_tokens=len(bpe.encode_ordinary(wire[0])) if bpe else None,
            output_tokens=len(bpe.encode_ordinary(wire[1])) if bpe else None,
            input_sha256=sha256(wire[0].encode()).hexdigest(),
            output_sha256=sha256(wire[1].encode()).hexdigest(),
        ))
        print(i, engine[:12], round(duration, 3), flush=True)
    check(len({x["input_sha256"] for x in results}) == len({x["output_sha256"] for x in results}) == 1,
          "E_PROBE_COST_DRIFT")
    save(dest/"cost.json", results)
    return results
