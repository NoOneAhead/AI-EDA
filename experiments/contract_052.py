"""Bind evidence for one autonomous revision. Historic grades remain read-only."""

import argparse
from collections import Counter
from pathlib import Path
from math import isfinite
from hashlib import sha256
from cold_052 import request
from common_024 import read, save, sha, enc
from verify_048 import drawing
from contract_051 import (
    PASS,
    FAIL,
    UNKNOWN,
    GROUPS,
    combine,
    match_design,
    partition,
    replay,
    need,
)
from cam_022 import verify
from fixture_window_052 import audit as probe_check
from mcu_duty_052 import audit as duty_check
from process_window_052 import audit as process_check


def budget(cold, root, req, idx, exe):
    need(len(cold["runs"]) == 2, "cold starts")
    bound = req["common"]["budget"]
    within = True
    stable = []
    for run, part in zip(cold["runs"], ["initial", "repeat"], strict=True):
        folder = root / part
        use = read(folder / "cost.json")
        need(
            use == run["usage"]
            and run["written"]
            and use["engine"] == exe
            and bound == use["budget"]
            and use["code"] == 0
            and sha(folder / "input.json") == use["input_sha256"]
            and (folder / "input.json").read_bytes() == enc(req)
            and sha(folder / "stdout.json") == use["reply_sha256"],
            "wrong program, query or reply",
        )
        actual = use["affinity"]
        need(
            actual
            and sorted(set(actual)) == actual
            and 0 < use["cpu_s"]
            and 0 < use["seconds"]
            and 0 < use["peak_bytes"],
            "resource counter",
        )
        within &= (
            not use["expiry"]
            and use["seconds"] <= bound["time_s"]
            and len(actual) <= bound["logical_cpus"]
        )
        within &= (
            use["peak_bytes"] <= bound["rss_mib"] * 1048576
            and bound["manual_edits"] == 0
        )
        pack = folder / "package"
        r = read(pack / "receipt.json")
        out = read(folder / "stdout.json")
        need(
            r == out["receipt"]
            and r["execution"] == idx["execution"]
            and run["receipt"] == sha(pack / "receipt.json") == out["receipt_sha256"],
            "cold receipt",
        )
        for name, h in r["entries"].items():
            need(
                (pack / name).resolve().is_relative_to(pack.resolve())
                and sha(pack / name) == h,
                "cold integrity",
            )
        same = {
            k: h
            for k, h in r["entries"].items()
            if k not in ("source.json", "review.json")
        }
        need(same == run["stable"], "unstable manifest")
        stable.append(same)
    consensus = all(
        s
        == {
            k: h
            for k, h in idx["entries"].items()
            if k not in ("source.json", "review.json")
        }
        for s in stable
    )
    return (
        within
        and consensus
        and all(
            x["revision"] == idx["revision"] and x["board"] == idx["board"]
            for x in cold["runs"]
        )
    )


def status(passed, bad=False):
    return FAIL if bad else PASS if passed else UNKNOWN


def ledger(items, previous):
    need(
        set(items) == {k for ks in GROUPS.values() for k in ks} == set(previous),
        "evidence register",
    )
    old = {k: r["status"] for k, r in previous.items()}
    next_ = {k: r["status"] for k, r in items.items()}
    groups = {i: combine(next_[k] for k in ks) for i, ks in GROUPS.items()}
    changes = {k: [old[k], next_[k]] for k in old if old[k] != next_[k]}
    unresolved = sorted(k for k, s in next_.items() if s != PASS)
    return dict(
        status=combine(groups.values()),
        groups=groups,
        records=items,
        changes=changes,
        opening=sum(s != PASS for s in old.values()),
        remaining=unresolved,
        counts=dict(Counter(next_[k] for k in unresolved)),
        new=sorted(set(next_) - set(old)),
        closed=sorted(k for k, (_, b) in changes.items() if b == PASS),
        regressions=sorted(
            k for k, (a, b) in changes.items() if a == PASS or b == FAIL
        ),
    )


def route_binding(d, source, idx, signal, clock_input, stress):
    # A board key covers rules and component poses, not the routed copper.
    digest = sha256(enc(d["routes"])).hexdigest()
    rows = [
        v
        for v in idx["earlier_attempts"]
        if v["stage"] == "copper" and v.get("ok") and v["revision"] == d["key"]
    ]
    final = [
        k
        for v in rows
        for k in v["trials"]
        if k.get("ok") and k.get("route_sha256") == digest
    ]
    need(
        len(final) == 1 and final[0]["stress"] == stress["case"],
        "stale thermal selection",
    )
    need(
        clock_input["design"] == d
        and source["timing"]["routes_sha256"] == digest == signal["routes_sha256"],
        "clock route mismatch",
    )
    for k in ("er", "ambient_c", "bus_pf", "test", "anchor"):
        # The optional drive and current probes default to absent.
        value = source["timing"]["conditions"][k]
        if k == "test":
            value = {i: v for i, v in value.items() if v is not None}
        need(value == clock_input[k], "clock conditions " + k)
    need(
        sha256(enc(source["routes"])).hexdigest() == digest
        and signal["contract"]["clock_tree"]["selected"]
        == source["timing"]["contract"]["clock_tree"]["selected"],
        "frequency selection drift",
    )
    return digest


def prepare(root, manifest, proof):
    public = read("examples/acceptance/public.json")
    cold = proof("cold")
    exe = cold["engine"]
    need(
        cold["contract"] == sha("docs/acceptance-v1.md")
        and cold["public"] == sha("examples/acceptance/public.json"),
        "frozen conditions",
    )
    q = request(cold["project"], public)
    pkg = (root / manifest["receipt"]).parent
    idx = proof("receipt")
    key = idx["board"]
    revision = idx["revision"]
    need(
        idx["execution"]
        == dict(op=q["op"], brief=q["brief"], common=q["common"], books=[])
        and read(pkg / "request.json") == q["brief"],
        "manual choice or changed terms",
    )
    for f, h in idx["entries"].items():
        need(
            (pkg / f).resolve().is_relative_to(pkg.resolve()) and sha(pkg / f) == h,
            "file digest",
        )
    d = read(pkg / "design.json")
    src = read(pkg / "source.json")
    final = read(pkg / "review.json")
    match_design(d, src)
    match_design(d, final["candidate"])
    need(
        key == d["key"]
        and not d["qualified"]
        and not d["measured"]
        and not d["production"],
        "boundaries",
    )
    need(
        d["schematic"] == src["schematic"]
        and d["physical"]["cases"]
        == [{"conditions": row["conditions"]} for row in src["physical"]["cases"]],
        "netlist or load drift",
    )
    stats = partition(d)
    draw = drawing(pkg)
    need(all(stats[k] == draw[k] for k in ("parts", "pins")), "schematic census")
    return cold, exe, q, pkg, idx, key, revision, d, src, stats


def audit(root, manifest):
    inputs = {}

    def proof(k):
        file = root / manifest[k]
        inputs[k] = sha(file)
        return read(file)

    cold, exe, q, pkg, idx, key, revision, d, src, stats = prepare(root, manifest, proof)
    fab = proof("fabrication")
    erc = proof("electrical")
    supply = proof("supply")
    clock = proof("clock")
    limits_report = proof("limits")
    exposure = proof("modes")
    need(
        limits_report["receipt_sha256"] == inputs["receipt"]
        and limits_report["design_key"] == key
        and exposure["board"] == key
        and exposure["source_sha256"] == sha(pkg / "source.json"),
        "wrong limits or stress source",
    )
    duty = proof("duty")
    need(
        duty == duty_check(pkg, root / manifest["supply"], root / manifest["modes"])
        and duty["mutations"],
        "changed power check",
    )
    heat = proof("heat")
    need(
        fab["package_sha256"] == erc["receipt_sha256"] == inputs["receipt"]
        and fab["key"] == erc["key"] == supply["board"] == key
        and supply["source_sha256"] == sha(pkg / "source.json")
        and clock["executable"] == heat["engine"] == exe
        and heat["revision"] == revision
        and heat["design"] == idx["entries"]["design.json"],
        "incompatible evidence",
    )
    need(all(stats[k] == fab["parts"][k] for k in stats), "independent part census")
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    cam = verify(pkg / "cam", d["board"], d["routes"], lib)
    edit = replay((root / manifest["edit"]).parent, idx, d, exe, lib)
    proof("edit")
    thermal_dir = (root / manifest["heat"]).parent
    margins = []
    for case in heat["rows"]:
        path = thermal_dir / f"{case['name']}.json"
        need(sha(path) == case["sha256"], "thermal file")
        raw = read(path)
        need(
            raw.get("board") == key
            and raw["max_rise_k"] == case["rise_k"]
            and raw["converged"],
            "thermal grid mismatch",
        )
        margins.append(q["common"]["max_temperature_rise_c"] - raw["max_rise_k"])
    need(len(margins) == 7, "missing spatial sensitivities")
    folder = (root / manifest["clock"]).parent
    signal = read(folder / "alternate.json")
    stimulus = read(folder / "alternate.source.json")
    route_hash = route_binding(d, src, idx, signal, stimulus, heat)
    inputs.update(
        {
            name: sha(folder / name)
            for name in ("alternate.json", "alternate.source.json")
        }
    )
    sampled = clock["cases"]["alternate"]
    timing = src["timing"]["contract"]
    need(
        sampled["key"] == sampled["branch"] == key == src["timing"]["parent"]
        and abs(sampled["rise_ns"] - timing["rise_ns"]) < 0.001,
        "different clock or copper",
    )
    clk = timing["clock_tree"]["selected"]
    rate = timing["max_rate_headroom_hz"]
    need(
        abs(rate - (timing["limits"]["bus_hz"] - clk["fast_hz"])) < 1e-4, "clock guard"
    )
    rails = src["supply_audit"]["checks"]
    dc = min(supply[t]["margin_mv"] for t in ["domains", "declared_domains"])
    need(isfinite(dc) and supply["residual_a"] <= 1e-7, "DC bound or residual")
    import re

    def one(pattern):
        values = re.findall(pattern, q["brief"]["text"])
        need(len(values) == 1, "unsupported bus requirement")
        return float(values[0])

    ns = one(r"上升时间\s*≤\s*([0-9.]+)\s*ns")
    rate_hz = one(r"([0-9.]+)\s*kHz") * 1e3
    bus_pf = one(r"总负载\s*([0-9.]+)\s*pF")
    need(
        timing["limits"]["bus_hz"] == rate_hz
        and abs(src["timing"]["conditions"]["bus_pf"] - bus_pf) < 1e-8,
        "bus scope",
    )
    action = {}

    def gate(name, value, why, **ev):
        action[name] = dict(status=value, scope=why, evidence=ev)

    rules = q["common"]
    intent = q["brief"]
    b = d["board"]
    size = [int(mm * 1000) for mm in intent["size_mm"]]
    same = (
        len(b["copper"]) == intent["layers"]
        and b["size"] == size
        and src["source"]["text"] == intent["text"]
    )
    copper = fab["copper"]
    minimum_trace, minimum_gap = [n * 1000 for n in rules["minimum_trace_gap_mm"]]
    process = read(pkg / "cam/process.json")
    physical = (
        copper["min_trace_um"] >= minimum_trace
        and copper["min_copper_clear_um"] >= minimum_gap
        and copper["via_finished_um"] >= 1000 * rules["min_finished_via_mm"]
        and rules["finish"] in process["sequence"].split(" / ")
        and all(f"cam/Mask{k}.gbr" in idx["entries"] for k in (1, intent["layers"]))
        and process["copper_um"] == b["copper"]
        and process["dielectric_um"] == b["dielectric"]
    )
    limits = [case["conditions"] for case in d["physical"]["cases"]]
    need(
        all(
            t["max_rise_c"] == rules["max_temperature_rise_c"]
            and t["max_drop_fraction"] == rules["dc_path_drop_fraction_max"]
            for t in limits
        )
        and sorted({t["ambient_c"] for t in limits}) == rules["ambient_c"],
        "relaxed condition",
    )
    eligible = bool(
        src["changes"] and idx["earlier_attempts"] and idx["projection"]["pages"]
    )
    gate(
        "M01",
        status(eligible and bool(stats["nets"]), not same),
        "One intent and common conditions, autonomous synthesis, editable files",
        **stats,
    )
    electrical = erc["m02"]
    rated = electrical["ratings"]["parts"]
    missing = sorted(
        id
        for id, mpn in d["schematic"]["bom"].items()
        if rated.get(id, {}).get("mpn") != mpn or not rated[id].get("source")
    )
    pending = [
        dict(reference=k, mpn=v["mpn"], requires=v["conditions"]["requires"])
        for k, v in rated.items()
        if v["conditions"].get("requires")
    ]
    need(
        pending == electrical["unresolved"]
        and set(rated) == set(d["schematic"]["bom"]),
        "ratings ledger",
    )
    need(
        all(v["conditions"] and v["source"] for v in rated.values()), "empty rating row"
    )
    spread = electrical["pad_spread"]["rows"]
    bound_spread = len(spread) == len(limits) and all(
        x["status"] == "within_sampled_limits" for x in spread
    )
    need(spread and bound_spread, "missing terminal spread screens")
    gate(
        "M02",
        status(
            not missing and not electrical["unresolved"],
            not (
                electrical["erc"]
                and erc["independent_drc"]
                and fab["nominal_geometry_ok"]
            )
            or cam["status"] != "consistent"
            or not all(x["spread_within_limit"] for x in duty["supply"].values()),
        ),
        "Ratings, ERC, pin and geometry census",
        missing=missing,
        sampled_terminal_spread_mv=max(
            max(x["feed_span_mv"], x["ground_span_mv"]) for x in spread
        ),
        unresolved=electrical["unresolved"],
        conditional_spread_bound_mv=max(
            v["vdd_or_ground_upper_mv"] for v in duty["supply"].values()
        ),
        cam=cam,
    )
    gate(
        "M03",
        status(
            rails["actual_active_upper_ma"] is not None, not rails["regulator_capacity"]
        ),
        "A stress envelope cannot stand in for a rated operating load",
        upper_ma=rails["actual_active_upper_ma"],
    )
    gate(
        "M04",
        status(
            rails["full_rating_accuracy"] is True,
            dc < 0
            or not all(
                rails[k]
                for k in (
                    "line",
                    "loaded",
                    "unloaded",
                    "temperature_class",
                    "nominal_capacitance",
                )
            ),
        ),
        "Effective capacitance, loaded ground current and line conditions",
        dc_margin_mv=dc,
        residual_a=supply["residual_a"],
    )
    gate(
        "M05",
        status(
            all(
                read(thermal_dir / f"{x['name']}.json").get("mesh_qualified") is True
                for x in heat["rows"]
            )
            and rails["actual_active_upper_ma"] is not None,
            not idx["power"]["ok"] or min(margins[:4]) < 0 or dc < 0,
        ),
        "Heat source contacts and environmental transfer are uncertain. Additional sensitivities reported separately",
        case=heat["case"],
        first_four_margins_k=margins[:4],
        extra_margins_k=margins[4:],
    )
    osc = limits_report["oscillator"]
    bus = limits_report["bus"]
    need(
        bus["selected_clock"] == clk
        and abs(bus["rated_fast_margin_hz"] - rate) < 1e-6
        and abs(bus["rise_ns"] - sampled["rise_ns"]) < 1e-6
        and abs(bus["low_margin_ns"] - clk["low_margin_ns"]) < 1e-6
        and abs(bus["high_margin_ns"] - clk["high_margin_ns"]) < 1e-6,
        "independent timing mismatch",
    )
    frequency_known = bus["mounted_frequency"] is not None
    gate(
        "M06",
        status(frequency_known and osc["startup_verified"] and osc["drive_verified"]),
        "Oscillator startup, drive and mounted crystal",
        capacitance_pf=sampled["selected"]["corner_pf"],
        startup=osc["startup_verified"],
        drive=osc["drive_verified"],
        mounted_frequency=bus["mounted_frequency"],
    )
    rise = ns - sampled["rise_ns"]
    violation = any(
        value < 0 for value in (rate, rise, clk["high_margin_ns"], clk["low_margin_ns"])
    )
    gate(
        "M07",
        status(
            frequency_known and not bus["missing"] and timing["strict_matches"] > 0,
            violation or clk["nominal_hz"] != rate_hz,
        ),
        "Rated positive spread, no unproved synchronizer delay",
        frequency_margin_hz=rate,
        unverified=bus["missing"],
        rise_margin_ns=rise,
        high_margin_ns=clk["high_margin_ns"],
        low_margin_ns=clk["low_margin_ns"],
    )
    io = erc["m08"]
    gate(
        "M08",
        status(
            io["status"] == PASS and not io["limitations"],
            io["status"] == FAIL or not io["mux_hardware_compatible"],
        ),
        "Simultaneous electrical interface limits",
        remaining=io["limitations"],
    )
    process = fab["fab"]
    window = proof("process")
    need(
        window == process_check(pkg, mutate=True)
        and window["mutations"]
        and window["receipt_sha256"] == inputs["receipt"]
        and window["revision"] == revision
        and window["conditions"]["project"] == cold["project"],
        "process evidence drift",
    )
    gate(
        "M09",
        status(
            process["checked_nominal"]
            and window["nominal_design"] == PASS
            and not window["unresolved"],
            bool(process["blockers"]) or not physical,
        ),
        "Board process scope",
        physical_bounds_met=physical,
        missing=process["missing_evidence"],
        unverified=window["unresolved"],
        nominal=window["nominal_design"],
        excluded=process["unverified"],
        blockers=process["blockers"],
    )
    mark = fab["assembly"]
    parts = read(pkg / "assembly.json")["parts"]
    marked = [x for x in parts if x["header"] or x["polar"]]
    labels = sum(1 + len(x["pins"]) for x in marked)
    headers = sum(x["header"] for x in parts)
    correct = (
        mark["ok"]
        and mark["pin_positions"] == stats["pins"]
        and len(parts) == stats["parts"]
        and mark["legend_rows"] == labels
        and headers == mark["verified_headers"]
        and 0 < headers < len(marked)
    )
    gate(
        "M10",
        status(correct, not correct),
        "Independent top-side assembly and connector orientation",
        orientation=mark,
    )
    access = fab["dft"]
    fixture = proof("fixture")
    fresh = probe_check(pkg, mutate=True)
    need(
        fixture == fresh
        and fixture["mutations"]
        and fixture["receipt_sha256"] == inputs["receipt"]
        and fixture["revision"] == revision
        and fixture["board"] == key,
        "fixture evidence drift",
    )
    contacts = fixture["coverage"]["contacts"]
    complete = set(contacts) == set(access["required"]) == set(access["covered"])
    margins = {k: v["minimum_margin_um"] for k, v in contacts.items()}
    # The contract covers accessibility on the supplied PCB with a specified
    # fixture. Factory sign-off and actual testing are separate claims.

    gate(
        "M11",
        status(
            access["geometry_ok"] and fixture["m11"] == PASS and correct and complete,
            bool(idx["access"]["missing"])
            or not complete
            or any(x < 0 for x in margins.values()),
        ),
        "Simultaneous power access, declared fixture tolerances and assembly polarity",
        minimum_margin_um=margins,
        excluded=fixture["excluded"],
        physical_access=access["geometry_ok"],
        tested=sorted(access["covered"]),
    )
    gate(
        "M12",
        status(bool(edit["changed"]) and edit["unchanged"] > 0),
        "Local move, incremental and cold comparison, independent readback, undo and failed request",
        **edit,
    )
    repeat = budget(cold, (root / manifest["cold"]).parent, q, idx, exe)
    gate(
        "M13",
        status(repeat, not repeat),
        "Independent cold starts and process budget",
        usage=[v["usage"] for v in cold["runs"]],
    )
    bypass = erc["m14"]
    gate(
        "M14",
        status(
            bypass["status"] == PASS
            and not bypass["missing"]
            and rails["required_st_bypass"],
            bypass["status"] == FAIL,
        ),
        "Supply and analog bypass pairing",
        contacts=len(bypass["rows"]),
    )
    previous = read("output/v0.51.0/contract.json")
    return dict(
        ledger(action, previous["records"]),
        project=cold["project"],
        engine=exe,
        board=key,
        revision=revision,
        routes_sha256=route_hash,
        files=inputs,
        paths=manifest,
        production=None,
        hardware=None,
        certification=None,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    need(__debug__ and not a.out.exists(), "fresh destination required")
    result = audit(a.manifest.parent, read(a.manifest))
    save(a.out, result)
    print(
        {
            k: result[k]
            for k in ("status", "revision", "closed", "counts", "regressions")
        }
    )
