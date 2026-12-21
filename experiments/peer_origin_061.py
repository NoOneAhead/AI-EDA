"""Reconstruct an autonomous design from both Windows receipts and visible sheets."""

import csv
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from cold_052 import request
from common_024 import enc, read, sha
from cold_052 import require as need


def digest(data):
    return sha256(enc(data)).hexdigest()


def partition(design, pkg):
    from schematic_045 import physical

    pins, bom = physical(design, {})
    with (pkg / "cam/BOM.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    need(
        rows[0] == ["ref", "part"]
        and len(rows) == len(bom) + 1
        and dict(rows[1:]) == bom,
        "physical BOM and CAM differ",
    )
    need(
        len(pins) > 0
        and all(
            p["mpn"]
            and p["package"]
            and set(p["bind"])
            <= {pin[0] for pin in p["package"]["sites"] if pin[2] != "missing"}
            for p in design["board"]["parts"]
        ),
        "unresolved material or nonexistent contact",
    )
    return pins, bom


def semantic_signature(source, receipt):
    """Ignore only runtime counters at known paths after verifying every file hash."""
    # MCP reads the receipt separately. Its entries (including source.json)
    # must already match byte-for-byte before comparing receipt metadata.
    src, idx = deepcopy(source) if source is not None else {}, deepcopy(receipt)
    del idx["entries"]["source.json"]

    def strip(row, k):
        if k in row:
            n = row.pop(k)
            need(type(n) is int and n >= 0, "bad clock counter")

    def trials(o):
        for row in o.get("trials", []):
            strip(row, "elapsed_ms")

    sol = src.get("solution", {})
    before = sol.get("before_surface", {})
    if source is not None and idx.get("engine") in ("buck_layout","bga_controller"):
        need(isinstance(before, list), "missing original signal copper")
        before = {}  # Raw route arrays stay in the signature without profiling exclusions.
    for current in (sol, before):
        strip(current, "search_us")
        for row in current.get("reports", []):
            strip(row, "search_us")
    trials(src)
    for row in idx.get("earlier_attempts", []):
        trials(row)
        if "result" in row:
            result = row["result"]
            strip(result, "elapsed_us")
            for hist in result.get("history", []):
                strip(hist, "elapsed_us")
                trials(hist)
    return digest([src, idx])


def visible_status(pages, held):
    from xml.etree.ElementTree import fromstring

    for raw in pages.values():
        labels = [
            (t.text or "").split()
            for t in fromstring(raw).iter()
            if t.get("class") == "status"
        ]
        need(
            len(labels) == 1
            and labels[0]
            and labels[0][0] == ("HOLD" if held else "REVIEW"),
            "incorrect visible review status",
        )


def inventory(pkg):
    """Hash the actual package tree, including files absent from the receipt."""

    def local(path):
        need(
            not path.is_symlink() and not getattr(path, "is_junction", lambda: False)(),
            "linked file",
        )

    local(pkg)
    entries = {}
    for p in pkg.rglob("*"):
        local(p)
        if not p.is_dir():
            need(p.is_file(), "unexpected package entry")
            name = p.relative_to(pkg).as_posix()
            if name != "receipt.json":
                entries[name] = sha(p)
    return entries


def usb_search(index, source, d, review, query, root=Path(".")):
    """Bind the immutable compiler output to the search and both copper revisions.

    peer_061 also replays the original brief against the exact release engine.
    Geometry and operating-point evidence cannot amend its service limits.
    """
    base, q = index["base_spec"], index["design_spec"]
    u, sol = source["usb_repair"], source["result"]
    selected, t = u["selected"], u["thermal"]
    attempts, signal, heat = index["earlier_attempts"], u["history"], t.get("history", [])
    first, b = attempts[0], d["board"]
    (pair,) = b["coupled"]
    changed = t["status"] == "conditional"
    stock = source["electrical"].get("topology") == "bus_ldo_io"
    cases = source["physical"]["cases"]
    margins = usb_heat(index, source, d, review, query["common"])
    limited = any(x < 0 for x in margins.values())
    need(
        u["source_sha256"] == digest(base)
        and u["link_ok"] is True
        and u["acceptance"] == source["acceptance"] == "unknown"
        and u["qualified"] is u["measured"] is u["protocol"] is False
        and source["electrical"]["current_limit"] == "unknown"
        and index["evidence_gaps"] == source["electrical"]["unknown"] + t.get("unknown", []) + [u["scope"]]
        and 0 < u["trials"] == len(signal) <= 4 and (not heat if stock else t["trials"] == len(heat) <= 3)
        and first["trials"] and first["key"] and type(first["routed"]) is bool
        and all(row["link_ok"] is False and row["reason"] for row in signal[:-1])
        and signal[-1]["link_ok"] is True
        and all(row["ok"] is False and row["reason"] for row in heat[:-1])
        and attempts[1:] == [dict(key=r.get("key"), reason=r["reason"]) for r in signal+heat if "reason" in r],
        "USB search history or scope",
    )
    if first["routed"]:
        reverse, result = first["reverse"], first["previous_optimization"]
        need(type(reverse["ok"]) is bool
             and (reverse["ok"] is False if reverse.get("reason") else "coupled" in reverse)
             and (result["ok"] is False and result.get("reason") or
                  result["history"][0]["source"] is True and result["history"][0]["key"] == first["key"]),
             "USB original orientation")
    jobs = [first, *signal, *heat]
    tries = [trial for job in jobs for trial in job.get("trials", [])]
    cost = u["search_cost"]
    need(cost["budget_per_route"] == base["budget"] and cost["layout_attempts"] == len(tries)
         and cost["route_jobs"] == len(jobs)-sum("source" not in row for row in heat)
         and cost["estimator_calls"] == u["planning_field_calls"] + sum(row.get("field_calls",0) for row in heat)
         and all(cost[k] == sum(trial.get(k,0) for trial in tries) for k in ("expanded","placement_trials")),
         "USB lost route jobs")
    # Build an allow-list by starting from the *original* spec. In particular,
    # For a stock drill, derive a new minimum transition pitch from the
    # immutable fabrication window. Skew, impedance, tolerance and work
    # limits stay attached to the compiler output.
    link = signal[-1]
    initial = base | dict(detail=True, line_um=link["line_um"], pitch_um=link["pitch_um"],
        launch=base["launch"] | dict(outer_um=link["outer_um"], fold_reserve_um=link["fold_reserve_um"]))
    if stock:
        from usb_stock_signal import transition_pitch
        from usb_review_046 import PROCESS
        via_pitch = transition_pitch(b, read(root / PROCESS)[b["process"]], base["launch"]["via_pitch_um"])
        need("ep_corners" not in q["launch"] and "cooling" not in source
             and all(type(r.get("via_pitch_um")) is int and r["via_pitch_um"] == via_pitch for r in signal)
             and "stock" in source and selected["fold_reserve_um"] >= 6, "USB stock transition")
        initial["launch"]["via_pitch_um"] = via_pitch
    if "ep_corners" in q["launch"]:
        need(q["launch"]["ep_corners"] is True, "USB invalid corner policy")
        initial["launch"]["ep_corners"] = True
    for trial in heat:
        if "source" in trial:
            proposed = initial["launch"] | dict(outer_um=trial["outer_um"], thermal=trial["profile"])
            need(trial["source"] == initial | dict(launch=proposed), "USB thermal trial changed intent")
    winner, expected = link, initial
    bridges = source.get("ground_bridge")
    prefix = source["before_surface"] if bridges and bridges["changed"] else sol
    if bridges or "before_surface" in source or b["rules"].get("width_um"):
        # The USB signal replay supplies the actual ML23 policy and geometry.
        # This origin layer binds both route digests without reloading a different library.
        need(bridges and ((prefix is sol) == (not bridges["changed"]))
             and ("before_surface" in source) == bridges["changed"]
             and (not bridges["changed"] or
                  (bridges["board"] == sol["key"] and winner["before_surface_key"] == prefix["key"]
                  and bridges["before_sha256"] == digest(prefix["routes"])
                  and bridges["after_sha256"] == digest(sol["routes"]))), "USB bridge lineage")
    prior_routes = sol.get("before_fill", prefix["routes"])
    if changed:
        old, winner = t["prior"], heat[-1]
        profile = selected["thermal"]
        o, i = profile["outer_copper_um"], profile["inner_copper_um"]
        expected = initial | dict(launch=initial["launch"] | dict(outer_um=winner["outer_um"], thermal=profile))
        need(
            old["source"] == initial and old["status"] in ("stress_failed", "power_unverified")
            and (old["reason"] if old["status"] == "power_unverified" else
                 len(old["power"]) == 2 and not all(row["screened"] for row in old["power"])
                 and old["power"][1]["audit"]["board"] == old["key"]
                 and old["rise_k"] == old["power"][1]["audit"]["max_rise_k"])
            and winner["ok"] is True and winner["source"] == q
            and winner["access_key"] == d["key"]
            and winner["profile"] == source["cooling"]["profile"] == profile
            and winner["revision"] == digest([sol["key"], prior_routes])
            and winner["operating_points"] + [winner["fine_stress"]] == cases
            and b["copper"] == [o, i, i, o],
            "USB lost thermal branch",
        )
    else:
        need(t["status"] == ("stock_limit" if limited else "not_needed") and not heat and "thermal" not in selected
             and not source.get("cooling",{}).get("profile"), "USB unexpected thermal branch")
    panel = source["electrical"].get("attachment")
    if panel:
        need(pair.get("transitions") == pair["max_stub_um"] == pair["stub_skew_um"] == 0 and q["max_stub_um"] >= 0
             and not ({"fold_reserve_um","fold_exit_at_edge"} & pair.keys())
             and all(not r["vias"] and r["lines"] and all(k == 1 for _,_,k in r["lines"])
                     for r in d["routes"] if r["net"] in pair["nets"]), "USB same-face routing")
    fill = source["outer_fill"]
    if "local_cleanup" in source or "before_local" in sol or "local_cleanup" in winner:
        local = source.get("local_cleanup")
        need(stock and isinstance(local, dict) and winner.get("local_cleanup") == local
             and digest(sol.get("before_local", prior_routes)) == local["before_sha256"]
             and local["after_sha256"] == fill["before_sha256"]
             and ("before_local" in sol) == (local["before_sha256"] != local["after_sha256"]),
             "USB local repair history")
    need(
        q == expected and q["budget"] == b["budget"] and q["max_ma"] == source["electrical"]["max_ma"]
        and q["link"] == d["link"] == source["link"] == review["candidate"]["link"]
        and q["line_um"] == b["line"] == selected["line_um"]
        and q["pitch_um"] == pair["pitch"] == selected["pitch_um"]
        and q["launch"]["fold_reserve_um"] == selected["fold_reserve_um"]
        and (bool(panel) or pair["fold_reserve_um"] == selected["fold_reserve_um"])
        and q["launch"]["outer_um"] == b["dielectric"][0] == b["dielectric"][-1] == selected["outer_um"]
        and (pair.get("fold_exit_at_edge") is True if stock and not panel else "fold_exit_at_edge" not in pair)
        and q["launch"]["via_pitch_um"] == pair["via_pitch_um"]
        and (bool(panel) or q["max_stub_um"] == pair["max_stub_um"]) and not source["board"]["probes"]
        and source["board"] | dict(probes=b["probes"]) == b
        and source["key"] == sol["key"] == winner["key"] == sol["link"]["board_key"]
        and sol["revision"] == digest([sol["key"], sol["routes"]])
        and winner["outer_fill"] == fill and fill["before_sha256"] == digest(prior_routes)
        and ("before_fill" in sol) == (fill["before_sha256"] != fill["after_sha256"])
        and fill["after_sha256"] == digest(prefix["routes"])
        and digest(sol["routes"]) == sol["link"]["routes_sha256"],
        "USB unreviewed spec or route change",
    )
    copper = digest(d["routes"])
    for side, check in zip(("primary", "reverse"), u["screens"], strict=True):
        s = check["selected"]
        fine = deepcopy(check["refined_audit"]["link"]["conditions"])
        for corner in fine["corners"]:
            need(corner.pop("mesh_um") > 0, "USB refinement")
        need(
            check["orientation"] == side and s["source"] is s["ok"] is True
            and (s["key"] == d["key"]) == (side == "primary" or bool(panel))
            and (not panel or (check["type_c_contacts"] == panel[side]
                               and check["board_pins"] == pair["pins"][0]))
            and s["mesh"] == winner[side]["mesh"] and s["mesh"]["refined_link_ok"] is True
            and check["audit"]["link"]["conditions"] == base["link"] == fine
            and all(r["ok"] is r["geometry_drc"] is r["link"]["ok"] is True
                    and r["open"] == [] and r["link"]["board_key"] == s["key"]
                    and r["link"]["routes_sha256"] == s["routes"] == copper
                    for r in (check["audit"], check["refined_audit"])),
            "USB stale orientation",
        )
    # pair::link::audit strips conditions and pairs together when called
    # by fill_for_review with a compact input. The post-probe primary audit
    # supplies both. Only probe nets may change between the two reports.
    primary = u["screens"][0]["audit"]["link"]
    rebound = primary | dict(board_key=sol["key"], routes_sha256=digest(sol["routes"]))
    summary = {k:v for k,v in rebound.items() if k not in ("conditions", "pairs")}
    need(
        all(x["net"] == y["net"] and (x == y or x["net"] in b["probes"] and x["net"] not in pair["nets"])
            for x,y in zip(sol["routes"], d["routes"], strict=True))
        and source["link_metrics"] == primary["metrics"]
        and (sol["link"] == rebound or ("before_fill" in sol or "before_local" in sol or prefix is not sol) and sol["link"] == summary),
        "USB post-fill link mismatch",
    )
    return margins


def usb_heat(index, source, d, review, common):
    """The declared stress screen can fail even while signal geometry is valid."""
    q, u, power = index["design_spec"], source["usb_repair"], review["power"]
    stock = source["electrical"].get("topology") == "bus_ldo_io"
    cases = source["physical"]["cases"]
    changed = u["thermal"]["status"] == "conditional"
    need(len(cases) == 2 + changed and not (stock and changed)
         and d["physical"]["cases"] == [dict(conditions=r["conditions"]) for r in cases]
         and index["power"] == power | dict(max_rise_k=max(r["audit"]["max_rise_k"] for r in cases)),
         "USB stale rail summary")
    margins = {}
    for n, (case, repeat) in enumerate(zip(cases, power["cases"], strict=True)):
        c, audit = case["conditions"], case["audit"]
        (load,) = c["loads"]
        e = source["electrical"]
        ma = q["max_ma"] if n else e["normal_typ_ma" if e.get("topology") == "bus_ldo_io" else "bridge_and_pullup_typ_ma"]
        rise = audit["max_rise_k"]
        need(type(rise) in (int, float) and 0 <= rise < float("inf"), "USB nonfinite temperature")
        margin = common["max_temperature_rise_c"] - rise
        passed = margin >= 0
        need((passed or stock and n == 1)
             and audit["converged"] is True and type(audit["iterations"]) is int
             and 2 <= audit["iterations"] <= c.get("max_iterations", 15) <= 40
             and c["ambient_c"] + rise <= 200
             and case["screened"] is audit["ok"] is passed
             and audit["board"] == d["key"] and audit["status"] == ("screened" if passed else "limit_exceeded")
             and audit["thermal_margin_k"] == margin
             and case["name"] == ("budget_stress" if n else "bridge_typical_only")
             and load["amps"] == ma * 0.001 and load["voltage_v"] == (q["vbus_v"][1] if n else sum(q["vbus_v"])/2)
             and (c["pitch_um"], c["plane_refinement"]) == ((250, 2) if n==2 else (500, 4))
             and c["heat_model"] == "slices" and c["h_w_m2k"] == 10 and c["ambient_c"] == common["ambient_c"][1]
             and c["max_rise_c"] == common["max_temperature_rise_c"]
             and c["max_drop_fraction"] == common["dc_path_drop_fraction_max"]
             and type(repeat["index"]) is int
             and repeat == dict(index=n, status=audit["status"], rise_k=audit["max_rise_k"]),
             "USB stale operating point")
        margins[case["name"] + ("_fine" if n == 2 else "") + "_k"] = margin
    passed = min(margins.values()) >= 0
    need(source["physical"]["all_screens_met"] is d["physical"]["all_screens_met"]
         is power["ok"] is u["ok"] is passed
         and u["status"] == ("conditional_screen" if passed else "stress_failed"), "USB heat verdict")
    if stock:
        need(u["thermal"] == {"status": "not_needed" if passed else "stock_limit"}
             and u["rise_k"] == cases[1]["audit"]["max_rise_k"]
             and source["ok"] is u["link_ok"] is review["candidate"]["ok"] is True
             and d["ok"] is review["ok"] is passed and all(
                 set(row["conditions"]) == {"ambient_c", "basis", "h_w_m2k", "heat_model", "loads",
                                             "max_drop_fraction", "max_rise_c", "pitch_um", "plane_refinement", "watts"}
                 for row in cases), "USB stock screening state")
        if not passed:
            held = index.get("engineering_hold")
            need(held and held["status"] == d["status"] == "structure_only"
                 and held["holds"] == index["holds"] == d["holds"] == review["holds"]
                 == ["upstream", "power_or_thermal"]
                 and d["geometry_ok"] is True and review["artifact"] == {"status": "blocked"},
                 "USB lost thermal hold")
    return margins


def usb_energy(board, book, spec, source):
    """Check one source/return pair and the declared heat budget, never a device rating."""
    e, api = source["electrical"], book["interfaces"]
    (ic,) = [p for p in board["parts"] if p["mpn"] == e["bridge"]]
    (jack,) = [p for p in board["parts"] if p["mpn"] == e["connector"]]
    (profile,) = [x for x in api.values() if x.get("mpn") == e["bridge"] and "vbus_pin" in x]
    card = book["parts"][e["bridge"]]
    p, topology = card["parameters"], profile.get("topology")
    ldo = topology == "bus_ldo_io"
    typ = p["normal_typ_a"] if ldo else p["baud_typ_a"][str(spec["baud"])] + p["usb_pullup_typ_a"]
    need(e.get("topology") == topology and topology in (None, "bus_ldo_io")
         and e["baud"] == spec["baud"] and e["max_ma"] == spec["max_ma"]
         and e["normal_typ_ma" if ldo else "bridge_and_pullup_typ_ma"] == typ * 1000
         and ("bridge_and_pullup_typ_ma" if ldo else "normal_typ_ma") not in e,
         "USB typical current provenance")

    ground, feed = board["ground"], str(profile["vbus_pin"])
    rail = ic["bind"][feed]
    need(rail and rail != ground, "USB missing feed")
    port = []
    for key, net in (("vbus_pins", rail), ("ground_pins", ground)):
        names = {str(k) for k in api.get("panel",api["usbc_sink"])[key]}
        need(all(jack["bind"][k] == net for k in names), "USB source roles")
        (pin,) = [k for k, _, role, *_ in jack["package"]["sites"] if k in names and role == "source"]
        port.append(jack["id"]+"."+pin)
    candidates = []
    for n in profile["ground_pins"]:
        pin = str(n)
        (land,) = [s[-1] for s in ic["package"]["sites"] if s[0] == pin]
        w, h = ic["package"]["lands"][land]["size"]
        need(ic["bind"][pin] == ground and [w,h] == card["pads_um"][n-1][2:], "USB return pad")
        candidates.append((w*h, ic["id"]+"."+pin))
    # Native ports::read uses area first, then the complete string, not numeric pin order.
    sink = [ic["id"]+"."+feed, max(candidates)[1]]
    cases = source["physical"]["cases"]
    need(len(cases) in (2, 3) and (not ldo or len(cases) == 2), "USB unsupported heat cases")
    for i, row in enumerate(cases):
        c, a, steps = row["conditions"], row["audit"], row["power_balance"]
        (load,), (term,) = c["loads"], a["terminals"]
        amps, volts = load["amps"], load["voltage_v"]
        total = amps * volts
        drop = (term["feed_mv"] + term["return_mv"]) * .001
        need(load == dict(source=port, sink=sink, amps=amps, voltage_v=volts)
             and term["source"] == port and term["sink"] == sink
             and amps == (spec["max_ma"]*.001 if i else typ*1000*.001)
             and volts == (spec["vbus_v"][1] if i else sum(spec["vbus_v"])/2)
             and 0 < amps and 0 <= drop < volts and term["drop_margin_mv"] >= 0
             and abs(term["drop_margin_mv"] - (volts*c["max_drop_fraction"] - drop)*1000) < 1e-8
             and abs(term["actual_v"] - (volts-drop)) < 1e-10
             and a["copper_w"] >= 0 and abs(a["copper_w"] - amps*drop) < 1e-8,
             "USB electrical balance")
        need(1 <= len(steps) <= 5 and abs(steps[0]["watts"] - total) < 1e-12
             and all(0 < x["watts"] <= total + 1e-12 and 0 <= x["rise_k"] < float("inf") for x in steps)
             and all(abs(x["residual_w"]) > 1e-7
                     and abs(x["watts"] + x["residual_w"] - y["watts"]) < 1e-12
                     for x,y in zip(steps,steps[1:])), "USB heat iteration")
        last = steps[-1]
        residual = total - a["copper_w"] - last["watts"]
        need(c["watts"] == {sink[1]:last["watts"]} and last["rise_k"] == a["max_rise_k"]
             and abs(residual) <= 1e-7 and abs(last["residual_w"] - residual) < 1e-12
             and abs(a["balance_w"]) < 1e-6
             and (a["thermal_margin_k"] >= 0 or ldo and i == 1 and a["ok"] is False
                  and a["converged"] is True and a["status"] == "limit_exceeded"
                  and source["physical"]["all_screens_met"] is False)
             and abs(a["thermal_margin_k"] + last["rise_k"] - c["max_rise_c"]) < 1e-9
             and abs(a["hotspot"][2] - c["ambient_c"] - last["rise_k"]) < 1e-9
             and a["qualified"] is a["measured"] is a["mesh_qualified"] is False
             and all(a[k] == c[k] for k in ("basis","heat_model","pitch_um","plane_refinement")),
             "USB heat budget or scope")


def usb_corners(index, design, book, bridge):
    """A proposal can materialize the book corner. It cannot supply a dimension."""
    parts = design["board"]["parts"]
    actual = {(p["id"], k):v["chamfer_um"] for p in parts
              for k,v in p["package"]["lands"].items() if "chamfer_um" in v}
    expected = {}
    if index["design_spec"]["launch"].get("ep_corners") is True:
        (chip,) = [p for p in parts if p["mpn"] == bridge]
        ep = book["parts"][bridge]["ep"]
        tag, c = str(ep["pin"]), ep["chamfer_um"]
        (land,) = [s[-1] for s in chip["package"]["sites"] if s[0] == tag]
        corners = {"upper_left":[-c,c], "upper_right":[c,c], "lower_left":[-c,-c], "lower_right":[c,-c]}
        need(type(c) is int and c > 0 and ep["chamfer"] in corners, "USB corner source")
        expected[chip["id"], land] = corners[ep["chamfer"]]
    need(actual == expected, "USB corner not bound to registered pad")


def usb_origin(root, index, source, design, review, mapping, query):
    from schematic_045 import flatten
    from usb_parts_032 import wiring

    spec = index["base_spec"]
    policy, parts = root / "library/brief/screen.json", root / "library/usb_parts/parts.json"
    book, baseline = read(parts), read(policy)["usb"]
    schematic = design["schematic"]
    need(
        index["policy_digest"] == sha(policy)
        and spec == baseline | {k:spec[k] for k in ("size_um","op","stage","vbus_v","logic_v","max_ma")}
            | dict(link=baseline["link"] | {k:spec["link"][k] for k in ("min_ohm","max_ohm","max_skew_ps")})
        and spec["stage"] == "route" and query["brief"]["layers"] == 4
        and index["books"] == ["usb_parts"] and book["schema"] == "UsbParts/1"
        and sha(parts) == parts.with_suffix(".sha256").read_text(encoding="utf8").strip()
        and mapping["board"] == design["key"] and mapping["binding"] == review["assembly"]
        and mapping["review"]["routes_sha256"] == digest(design["routes"])
        and mapping["schematic"]["bom"] == schematic["bom"]
        and flatten(mapping["schematic"]) == flatten(schematic),
        "USB policy, book or terminal binding",
    )
    from usb_panel import augment
    augment(book, design, source, root)
    need(mapping.get("required_cable") == design.get("required_cable"), "USB accessory drawing")
    wiring(schematic, book)
    usb_corners(index, design, book, source["electrical"]["bridge"])
    for ref, mpn in schematic["bom"].items():
        card = book["parts"][mpn]["parameters"]
        shown = mapping["parts"][ref]
        nominal = shown.get("nominal", {})
        field = next((k for k in ("r_ohm", "c_f") if k in card), None)
        need(shown["mpn"] == mpn and (not nominal if field is None else
            nominal["field"] == field and nominal["book"] == "usb_parts" and nominal["value"] == card[field]),
            "USB schematic value")
    margins = usb_search(index, source, design, review, query, root)
    usb_energy(design["board"], book, index["design_spec"], source)
    extra = {"heat_margins_k": margins} if source["electrical"].get("topology") == "bus_ldo_io" else {}
    return dict(book=sha(parts), policy=sha(policy), spec=digest(spec), selected=digest(index["design_spec"]),
                history=digest(index["earlier_attempts"]), source_revision=source["result"]["revision"], **extra)


def electrical_model(index):
    """Use the compiled interface, never a caller's capability or the public ID."""
    engine = index.get("engine")
    need(engine != "precision", "precision must use acquisition engine")
    if engine != "analog_capture":
        return engine
    base, selected = index["base_spec"], index["design_spec"]
    precision = {"max_input_error_mv", "max_reference_pp_mv"}
    if precision.isdisjoint(base) and precision.isdisjoint(selected):
        need("max_dc_fraction" in base, "undeclared acquisition model")
        return engine
    fields = set("op layers size_um ambient_c channels input_tolerance input_v logic_v "
                 "min_bits rate_hz source_ohm supply_v".split())
    need(
        base.get("op") == engine and set(base) == fields | precision
        and all(type(base[k]) in (int, float) and 0 < base[k] < float("inf") for k in precision)
        and digest(base) == digest(selected),
        "mixed precision intent",
    )
    return "precision"


def precision_trace(index, source, design):
    """The last solver attempt has already put its probes on these exact routes."""
    s, rows = source["solution"], source["trials"]
    probe = s["dft"]
    need(
        0 < len(rows) == source["attempts"]
        and all(r.get("ok") is False or r.get("error") for r in rows[:-1])
        and index["earlier_attempts"] == rows[:-1]
        and rows[-1]["ok"] is s["ok"] is probe["ok"] is source["geometry_ok"] is True
        and rows[-1]["connected"] == s["connected"] == source["connected"] == len(design["routes"])
        and rows[-1]["expanded"] == s["expanded"]
        and source["open"] == s["open"] == probe["open"] == []
        and rows[-1]["missing"] == source["dft_missing"] == probe["missing"] == []
        and source["key"] == probe["key"] == design["key"]
        and source["fixture"] == probe["fixture"] == design["fixture"]
        and probe["contacts"] == design["contacts"]
        and s["board"] == design["board"] and s["routes"] == design["routes"]
        and source["package_revisions"] == design["package_revisions"]
        and {"full_temperature_input_error", "reference_ripple", "host_loading", "thermal_contact"}
            <= set(index["evidence_gaps"]),
        "precision candidate, probes or history",
    )


def precision_bridge(s, design):
    """Recover the two route prefixes, then replay bridges and probes forward."""
    from interface_erc_062 import dft_edits, spread_check

    access, placed = s["dft"], s["placement"]["board"]
    board = dict(s["board"], probes=[])
    after = deepcopy(s["routes"])
    by_net = {r["net"]: r for r in after}
    need(
        len(after) == len(by_net)
        and not placed["probes"]
        and sorted(a["net"] for a in access["added"]) == sorted(s["board"]["probes"]),
        "probe inventory",
    )
    for add in access["added"]:
        row = by_net[add["net"]]
        row["probe"] = None
        if add["from"] != add["at"]:
            need(row["lines"], "missing probe tail")
            row["lines"].pop()
    solution = dict(board=board, routes=after, key=access["base_key"])
    dft_edits(dict(solution=solution), dict(added=access["added"], routes=s["routes"]))
    fill = s["surface"]
    if "seams" in s:
        need(s["seams"]["after_sha256"] == fill["before_sha256"], "broken copper history")
    log = s.get("ground_bridge")
    if log is None or log["changed"] is False:
        need(board == placed and digest(after) == fill["after_sha256"]
             and all(not row.get("width_um") for row in after), "unreported ground edits")
        if log is None:
            return None
    else:
        need(log["before_sha256"] == fill["after_sha256"], "unrelated ground prefix")
        before = deepcopy(after)
        gnd = next(r for r in before if r["net"] == placed["ground"])
        n = sum(len(link["points"]) - 1 for link in log["bridges"])
        need(0 < n <= len(gnd["lines"]), "invalid ground prefix")
        del gnd["lines"][-n:]
        gnd.pop("width_um", None)
        need(all(not r.get("width_um") for r in before), "pre-existing width policy")
        solution["before_surface"] = dict(board=placed, routes=before)
    solution.update(surface=log, outer_fill=fill)
    return spread_check(design, dict(solution=solution), dict(balance_ground=True))


def precision_origin(root, index, source, design, review, mapping, query):
    from precision_parts_037 import checked, merge
    from schematic_045 import flatten

    common, brief = query["common"], query["brief"]
    spec = index["base_spec"]
    folder = root / "library"
    policy = folder / "brief/screen.json"
    need(
        electrical_model(index) == "precision"
        and set(query) <= {"op", "common", "brief", "detail"} and query["op"] == "hardware_project"
        and set(brief) == {"op", "stage", "layers", "size_mm", "text"}
        and brief["op"] == "hardware_brief" and brief["stage"] == "review"
        and index["policy_digest"] == sha(policy)
        and common["ambient_c"] == spec["ambient_c"] == read(policy)["ambient_c"]
        and index["books"] == ["precision", "analog", "can485"]
        and "front_end" not in source
        and source["channels"] == spec["channels"] and source["rate_hz"] == spec["rate_hz"]
        and source["bits"] >= spec["min_bits"] and source["guaranteed"] is False
        and source["acceptance"] == "unknown",
        "precision input or capability",
    )
    paths = {name: folder / name / "parts.json" for name in index["books"]}
    books = {name: checked(path) for name, path in paths.items()}
    merged = merge(books["precision"], books)
    adc = merged["interfaces"]["adc"]
    converter = source["electrical"]["converter"]
    land_path = folder / "precision/lands.json"
    lands = checked(land_path)
    s = design["schematic"]
    versions = {m: row["version"] for m, row in lands["parts"].items() if m in s["bom"].values()}
    need(
        lands["schema"] == "BookLands/1" and lands["units"] == "um"
        and converter["mpn"] == adc["mpn"] == source.get("adc_mpn", adc["mpn"])
        and converter["bits"] == adc["bits"] == source["bits"]
        and adc["mpn"] in s["bom"].values()
        and lands["base_sha256"] == sha(paths["precision"])
        and versions and source["book_lands"] == dict(sha256=sha(land_path), versions=versions)
        and all(p["package"]["source"].get("land_revision") == versions.get(p["mpn"])
                for p in design["board"]["parts"]),
        "precision land revision",
    )
    need(
        mapping["board"] == design["key"] and mapping["binding"] == review["assembly"]
        and mapping["review"]["routes_sha256"] == digest(design["routes"])
        and mapping["schematic"]["bom"] == s["bom"]
        and flatten(mapping["schematic"]) == flatten(s),
        "precision terminal mapping",
    )
    for ref, mpn in s["bom"].items():
        parameters = merged["parts"][mpn]["parameters"]
        field = next((k for k in ("r_ohm", "c_f") if k in parameters), None)
        shown = mapping["parts"][ref]
        value = shown.get("nominal")
        need(shown["mpn"] == mpn and (not value if not field else
             value and value["field"] == field and value["value"] == parameters[field]
             and value["book"] == next(name for name in books if mpn in books[name]["parts"])),
             "precision schematic value")
    supply, power = source["recommended_conditions"], review["power"]
    need(
        design["recommended_conditions"] == supply
        and supply["max_rise_c"] == common["max_temperature_rise_c"]
        and supply["max_drop_fraction"] == common["dc_path_drop_fraction_max"]
        and supply["ambient_c"] == common["ambient_c"][1] and power["board"] == design["key"]
        and index["power"]["max_rise_k"] == power["max_rise_k"]
        and index["power"]["status"] == power["status"]
        and (power["ok"] is True and power["converged"] is True
             or "power_or_thermal" in review["holds"]),
        "precision rail screen",
    )
    precision_trace(index, source, design)
    chosen, planned = source["trials"][-1], source["request"]["board"]
    need(
        chosen["grid_um"] == planned["grid"] == design["board"]["grid"]
        and chosen["priority"] == planned["rules"]["priority"] == design["board"]["rules"]["priority"],
        "precision route request",
    )
    proof = dict(spec=digest(spec), books={k: sha(v) for k,v in paths.items()}, lands=sha(land_path),
                 policy=sha(policy), conditions=digest(supply))
    replay = precision_bridge(source["solution"], design)
    if replay is not None:
        proof["ground_bridge"] = replay
    return proof


def reply_register(reply, index, query):
    # Cold acceptance always asks for detail. A compact project may be
    # inspected independently but cannot substitute for that response.
    gaps = index["evidence_gaps"]
    if electrical_model(index) not in ("usb_uart", "precision", "buck_layout", "bga_controller", "phase_bridge", "ether_controller", "ddr_controller") or query.get("detail", False) is not False:
        return reply["evidence_gaps"] == gaps and reply.get("receipt") == index
    import re

    evidence = dict(index="receipt.json", review="review.json")
    if len(enc(gaps)) > 384:
        evidence["register"] = "receipt.evidence_gaps"
        if type(reply.get("evidence_gap_count")) is not int or reply["evidence_gap_count"] != len(gaps):
            return False
        gaps = [s for s in gaps if isinstance(s,str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", s)]
    return (
        "receipt" not in reply and reply.get("evidence") == evidence and reply.get("evidence_gaps") == gaps
        and reply.get("risk") == ("engineering_hold" if index.get("engineering_hold") else "application_unverified")
    )


def controller_summary(reply,index,query):
    """Compact omits one scope string, never model flags or numerical guards."""
    from wire_guard_060 import same

    signal = index["signal_check"].copy()
    if query.get("detail", False) is False:
        signal.pop("scope", None)
    need(same(reply.get("signal_check"), signal), "stale controller link summary")


def controller_ports(root,index,source):
    """A correctly wired alternative may still violate the selected connector profile."""
    from ether_origin import load
    from wire_guard_060 import same

    spec = index["base_spec"]
    key = {"micro_b": "usb_b", "micro_ab": "usb"}.get(spec["usb_port"])
    need(key and source.get("usb_port") == index["design_spec"]["usb_port"] == spec["usb_port"],
         "controller USB profile")
    lib = Path(root) / "library"
    interfaces = load(lib / "ether/parts.json", True)["interfaces"]
    port = interfaces[key]
    bom = source["schematic"]["bom"]
    need(port["device_only"] is True and
         all(bom[ref] == port[part] for ref, part in (("JUSB", "mpn"), ("DU", "esd"), ("DV", "vbus_esd"))),
         "controller USB material")
    can = interfaces["can"]
    bus = load(lib / "can485/parts.json", True)["interfaces"]
    term = bus["termination"]
    sites = {p["id"]: p for p in source["solution"]["board"]["parts"]}
    need(bom["UC"] == can["mpn"] == bus["can"]["mpn"] and bom["DC"] == can["esd"]
         and bom["RT"] == can["termination"] == term["resistor"]
         and bom["JTERM"] == term["jumper"]
         and all(sites[k]["mpn"] == bom[k] for k in ("UC", "DC", "RT", "JTERM")),
         "controller CAN material")
    contact = bus["can"]["pin_map"]
    need(sites["UC"]["bind"] == {str(contact[p]): net for p, net in (
              ("txd","CT"), ("rxd","CR"), ("gnd","GND"), ("vcc","V33"),
              ("positive","CANH"), ("negative","CANL"))}
         and all("UC." + str(p) in source["schematic"]["nc"] for p in contact["mandatory_nc"])
         and sites["RT"]["bind"] == {"1":"CANH", "2":"TERM"}
         and sites["JTERM"]["bind"] == {"1":"TERM", "2":"CANL"},
         "controller CAN or termination contacts")
    links = source["review"]["link_constraints"]
    need(links["eth_ohm"] == spec["ether_ohm"] and links["usb_ohm"] == spec["usb_ohm"]
         and links["fraction"] == spec["tolerance"]
         and same(links["pairs"], source["request"]["board"]["coupled"]),
         "controller source link limits")


def inspect(pkg, query, *, mutate, root=Path(".")):
    from package_046 import revision
    from schematic_045 import altered_svg, check_pages

    entries = inventory(pkg)
    index = read(pkg / "receipt.json")
    design = read(pkg / "design.json")
    source = read(pkg / "source.json")
    review = read(pkg / "review.json")
    reply = read(pkg.parent / "stdout.json")
    copper = review["candidate"]
    execution = dict(
        op=query["op"], common=query["common"], brief=query["brief"], books=[]
    )
    spec = index["base_spec"]
    brief = query["brief"]
    board = design["board"]
    common = query["common"]
    model = electrical_model(index)
    adc = source["electrical"]["converter"]["mpn"] if model == "precision" else source.get("adc_mpn")
    if model in ("buck_layout","phase_bridge","ether_controller"):
        size = [mm * 1000 for mm in spec["size_mm"]]
        layers = brief["layers"]
    else:
        size = spec["size_um"]
        layers = brief["layers"] if model == "usb_uart" else spec["layers"]
    need(
        reply["written"] is True
        and reply["board"] == design["key"]
        and reply["source_key"] == design["base_key"]
        and reply.get("adc_mpn") == adc
        and reply.get("conditional_rise_k") == index["power"].get("max_rise_k")
        and reply["previous"] == len(index["earlier_attempts"])
        and reply_register(reply, index, query)
        and reply["nets"] == len(design["schematic"]["nets"])
        and reply["cam_files"] == sum(k.startswith("cam/") for k in entries)
        and reply["status"]
        == ("structure_only" if index.get("engineering_hold") else "review_only")
        and type(reply["ok"]) is bool
        and entries == index["entries"]
        and index["schema"] == "ReviewPackage/1"
        and index["execution"] == execution
        and index["execution_digest"]
        == digest(json.loads(json.dumps(execution, sort_keys=True)))
        and index["brief_digest"] == entries["request.json"]
        and read(pkg / "request.json") == brief
        and revision(entries) == index["revision"] == reply["revision"]
        and reply["receipt_sha256"] == sha(pkg / "receipt.json")
        and all(
            v[k] is False
            for v in (reply, design, index, review, source)
            for k in ("production", "measured", "qualified")
            if k in v
        )
        and index["engine"] == spec["op"] == reply["engine"]
        and (spec["op"] == "usb_uart" or all(index["design_spec"][k] == v for k, v in spec.items()))
        and layers == brief["layers"] == len(board["copper"])
        and size == board["size"] == [n * 1000 for n in brief["size_mm"]]
        and board["min_finished_um"] >= common["min_finished_via_mm"] * 1000
        and all(
            board[k] >= n * 1000
            for k, n in zip(
                ("line", "gap"), common["minimum_trace_gap_mm"], strict=True
            )
        ),
        "request, constraints or editable package changed",
    )
    source_key = source["solution"]["key"] if model == "ddr_controller" else source["key"]
    need(
        source_key == design["base_key"] == copper["base_key"] == index["source_key"]
        and design["key"] == index["board"] == review["board"]
        and all(
            design[k] == copper[k]
            for k in ("key", "board", "routes", "open", "fixture", "contacts")
        )
        and all(
            design["schematic"][k] == source.get("schematic", source)[k]
            for k in ("bom", "nets", "nc")
        )
        and index["projection"]["mapping_sha256"] == entries["schematic.json"]
        and index["projection"]["schematic_sha256"]
        == review["assembly"]["schematic_sha256"]
        and read(pkg / "cam/manifest.json")
        == {
            k[4:]: v
            for k, v in entries.items()
            if k.startswith("cam/") and k != "cam/manifest.json"
        },
        "unrelated copper or CAM",
    )
    held = index.get("engineering_hold")
    if source.get("status") == "converter_review_required":
        need(
            source["ok"] is False
            and held is not None
            and "upstream" in held["holds"]
            and index["power"]["board"] == design["key"]
            and type(reply.get("conditional_rise_k")) in (int, float),
            "lost converter hold or final power",
        )
    if held is not None:
        need(
            reply["ok"] is design["ok"] is review["ok"] is False
            and reply["sheet_held"] is index["projection"]["held"] is True
            and design["geometry_ok"] is True
            and design["status"] == "structure_only"
            and design["holds"] == held["holds"]
            and index["holds"] == (source["holds"] if model in ("phase_bridge", "ether_controller", "ddr_controller") else held["holds"])
            and held == reply["engineering_hold"]
            and held["status"] == reply["status"] == "structure_only"
            and held["holds"] == reply["holds"] == review["holds"]
            and held["holds"]
            and set(held["holds"]) <= {"power_or_thermal", "upstream"}
            and review["artifact"]["status"] == "blocked"
            and held["manifest"] == entries["cam/manifest.json"],
            "concealed rejection",
        )
    else:
        need(
            reply["ok"] is design["ok"] is review["ok"] is True
            and reply["sheet_held"] is index["projection"]["held"] is False
            and not review["holds"]
            and review["artifact"]["status"] == "ready"
            and review["artifact"]["manifest_sha256"] == entries["cam/manifest.json"],
            "missing engineering hold",
        )
    sheet_input = design
    if model == "ether_controller":
        from ether_origin import resolved

        sheet_input = resolved(design, root)
        controller_summary(reply, index, query)
        controller_ports(root, index, source)
    pins, bom = partition(sheet_input, pkg)
    pages = {p.name: p.read_bytes() for p in pkg.glob("page-*.svg")}
    mapping = read(pkg / "schematic.json")
    extra = {}
    origin_controls = []
    if model == "bga_controller":
        from bga_origin import inspect as bga_evidence

        need(index["design_spec"] == spec and index["books"] == ["bga"]
             and source["solution"]["board"] == board and source["solution"]["routes"] == design["routes"]
             and source["key"] == design["key"] and source["solution"]["open"] == []
             and source["geometry_ok"] is True and source["ok"] is False
             and source["status"] == design["status"] == "structure_only"
             and source["holds"] == ["upstream"] and index["holds"] == review["holds"]
             and index["evidence_gaps"] == ["through_hole_tolerances", "pressed_stack",
                  "return_path_and_host_loading", "power_and_temperature"]
             and index["power"]["status"] == review["power"]["status"]
             and index["power"]["max_rise_k"] == review["power"]["max_rise_k"],
             "BGA copper or limitations changed")
        from buck_copper import before_access, seams

        sol = source["solution"]
        def history(row):
            rows = before_access(row, bends=True)
            if "ground_fill_width_um" in board["rules"] or "inner_mesh" in row or "balance" in row:
                from inner_mesh import undo_inner_mesh

                need("ground_fill_width_um" in board["rules"] and "inner_mesh" in row, "mesh binding")
                from sparse_balance import undo_balance
                undo_inner_mesh(row, rows, root)
                undo_balance(row, rows, root)
            seams(dict(surface=row["seams"], before_surface=row["before_surface"]), rows,
                  board["rules"].get("width_um", {}), allow_reanchor=True)
        history(sol)
        extra["bga"] = bga_evidence(source, review, spec, root=root, mutate=mutate)
        # Only the initial run injects faults. Keep them in the shared
        # rejection ledger, leaving the design evidence identical on replay.
        origin_controls = list(extra["bga"].pop("controls"))
        if mutate:
            if "ground_fill_width_um" in board["rules"]:
                from test_inner_mesh import controls as return_controls
                origin_controls.extend("return_" + name for name in return_controls(sol, root))
            tests = [("seam_source", ("seams", "before_sha256"), "0" * 64),
                     ("seam_target", ("seams", "after_sha256"), "0" * 64),
                     ("probe_budget", ("dft", "checks"), -1)]
            for j, probe in enumerate(sol["dft"]["added"]):
                tests.append((f"probe_length_{j}", ("dft","added",j,"added_um"), -1))
                if "bend" in probe:
                    tests.append((f"probe_corner_{j}", ("dft","added",j,"bend"), probe["at"]))
            for name, path, value in tests:
                bad = deepcopy(sol)
                step = bad
                for k in path[:-1]:
                    step = step[k]
                step[path[-1]] = value
                try:
                    history(bad)
                except ValueError:
                    origin_controls.append(name)
                else:
                    raise ValueError("accepted " + name)
    elif spec["op"] == "usb_uart":
        extra["usb"] = usb_origin(root, index, source, design, review, mapping, query)
    elif model == "precision":
        extra["precision"] = precision_origin(root, index, source, design, review, mapping, query)
    elif model == "ddr_controller":
        from ddr_readback import origin
        extra["memory"], origin_controls = origin(
            root, index, source, design, review, reply, mutate=mutate)
    elif model == "ether_controller":
        from ether_origin import origin
        extra["ether"], origin_controls = origin(root, index, source, design, review, query, mutate)
        if mutate:
            from usb_parts_032 import rejects
            s = source["schematic"]
            r = source["review"]
            for label, wrong in (
                ("wrong_usb_port", source | dict(usb_port=None)),
                ("wrong_usb_part", source | dict(schematic=s | dict(bom=s["bom"] | {"JUSB": "?"}))),
                ("wrong_can_part", source | dict(schematic=s | dict(bom=s["bom"] | {"UC": s["bom"]["DC"]}))),
                ("wrong_source_link", source | dict(review=r | dict(link_constraints=r["link_constraints"] | dict(fraction=1)))),
            ):
                rejects(lambda: controller_ports(root, index, wrong))
                origin_controls.append(label)
            for ref, a, b in (("UC","6","7"), ("JTERM","1","2")):
                wrong = deepcopy(source["solution"]["board"]["parts"])
                pins_swapped = next(p["bind"] for p in wrong if p["id"] == ref)
                pins_swapped[a], pins_swapped[b] = pins_swapped[b], pins_swapped[a]
                trial = source | dict(solution={"board": {"parts": wrong}})
                need(rejects(lambda: controller_ports(root, index, trial))
                     == "controller CAN or termination contacts", "wrong CAN pin diagnostic")
                origin_controls.append("swapped_contacts_" + ref)
    elif model == "phase_bridge":
        from phase_origin import origin

        extra["phase"], origin_controls = origin(root, index, source, design, review, query, mutate)
    elif model == "buck_layout":
        from buck_origin import origin
        extra["buck"], origin_controls = origin(root, index, source, design, review, mapping, query, mutate=mutate)
    need(
        len(pages) == len(mapping["pages"]) == reply["pages"]
        and len(pins) == reply["terminals"],
        "omitted drawing",
    )
    check_pages(pages, mapping, pins, bom, set(pins))
    visible_status(pages, held is not None)
    need(
        index["projection"]["upstream_ok"] is design["ok"]
        and index["projection"]["upstream_status"] == design["status"]
        and mapping["review"]["held"] is reply["sheet_held"]
        and index["projection"]["electrical_pass"] is None,
        "sheet or upstream mismatch",
    )
    rejected = []
    if mutate:
        rejected = altered_svg(pages, mapping, pins, bom, set(pins)) + origin_controls
        if model == "precision":
            for tag, doc, state, plan in (
                ("precision_input", index, source, query | {"recover": True}),
                ("precision_land", index, source | {"book_lands": {}}, query),
                ("precision_source", index, source | {"guaranteed": True}, query),
                ("precision_trials", index, source | {"trials": []}, query),
                ("precision_history", index, source | {"solution": source["solution"] | {"routes": []}}, query),
                ("precision_gap", index | {"evidence_gaps": []}, source, query),
                ("precision_rise", index | {"power": index["power"] | {"max_rise_k": -1}}, source, query),
                ("precision_intent", index | {"design_spec": spec | {"front_end": {}}}, source, query),
            ):
                try:
                    precision_origin(root, doc, state, design, review, mapping, plan)
                except ValueError:
                    rejected.append(tag)
                else:
                    raise ValueError("accepted " + tag)
            if source["solution"].get("ground_bridge", {}).get("changed"):
                for tag, path, value in (
                    ("bridge_anchor", ("ground_bridge", "bridges", 0, "points", 0), [-1, -1]),
                    ("bridge_width", ("ground_bridge", "width_um"), 0),
                    ("bridge_prefix", ("surface", "after_sha256"), "0" * 64),
                    ("bridge_rule", ("board", "rules", "power", "neck_max_um"), 1),
                    ("bridge_probe", ("dft", "added", 0, "added_um"), -1),
                ):
                    bad = deepcopy(source["solution"])
                    target = bad
                    for key in path[:-1]:
                        target = target[key]
                    target[path[-1]] = value
                    try:
                        precision_bridge(bad, design)
                    except ValueError:
                        rejected.append(tag)
                    else:
                        raise ValueError("accepted " + tag)
        if "usb" in extra:
            for tag, target, path, value in (
                ("usb_budget", index, ("design_spec", "budget"), 0),
                ("usb_replan", index, ("design_spec", "launch", "via_pitch_um"), 0),
                ("usb_history", index, ("earlier_attempts", 0, "trials"), []),
                ("usb_temperature", index, ("power", "max_rise_k"), -1),
                ("usb_fill_link", source, ("result","link","conditions"), {}),
                ("usb_fill_metrics",source,("result","link","metrics","max_delay_ps"),0),
                ("usb_reverse",source,("usb_repair","screens",1,"refined_audit","link","conditions","max_ohm"),0),
                ("usb_probe_link",review,("candidate","link","max_skew_ps"),0),
            ):
                bad = deepcopy(target)
                row = bad
                for key in path[:-1]:
                    row = row[key]
                row[path[-1]] = value
                try:
                    usb_search(bad if target is index else index, bad if target is source else source,
                               design, bad if target is review else review, query, root)
                except ValueError:
                    rejected.append(tag)
                else:
                    raise ValueError("accepted " + tag)
            if query.get("detail", False) is False:
                need(not reply_register(reply, index, query | dict(detail=True))
                     and not reply_register(reply | dict(evidence={}), index, query)
                     and not reply_register(reply | dict(risk="verified"), index, query),
                     "USB compact lost register or impersonated cold evidence")
                rejected.extend(("usb_compact_as_detail", "usb_compact_register", "usb_compact_risk"))
        for kind in ("omit", "rebind", "substitute"):
            bad = deepcopy(sheet_input)
            part = next(p for p in bad["board"]["parts"] if p["bind"])
            if kind == "omit":
                bad["board"]["parts"].remove(part)
            elif kind == "rebind":
                part["bind"][next(iter(part["bind"]))] = "__wrong_net__"
            else:
                part["mpn"] = "unknown"
            try:
                partition(bad, pkg)
            except ValueError:
                rejected.append(kind)
            else:
                raise ValueError("accepted " + kind)
    return dict(
        board=design["key"],
        revision=index["revision"],
        receipt=sha(pkg / "receipt.json"),
        semantic=semantic_signature(source, index),
        family=model,
        schematic=entries["schematic.json"],
        pages=len(pages),
        bom=digest(bom),
        routes=digest(design["routes"]),
        manifest=entries["cam/manifest.json"],
        stats=dict(
            parts=len(bom),
            pins=len(pins),
            nets=len(design["schematic"]["nets"]),
            nc=len(design["schematic"]["nc"]),
        ),
        engineering_hold=held,
        rejected=rejected,
        **extra,
    )


def audit(folder, project, engine, *, root=Path(".")):
    from contract_052 import budget
    from public_matrix_052 import PUBLIC, TERMS

    cold = read(folder / "cold.json")
    req = request(project, read(PUBLIC))
    idx = read(folder / "initial/package/receipt.json")
    need(
        cold["project"] == project
        and cold["engine"] == engine
        and cold["contract"] == sha(TERMS)
        and cold["public"] == sha(PUBLIC),
        "foreign cold request",
    )
    within = budget(cold, folder, req, idx, engine)
    first, second = (
        inspect(folder / k / "package", req, mutate=k == "initial", root=root)
        for k in ("initial", "repeat")
    )
    need(
        bool(within) == bool(cold["repeated"] and cold["within_budget"]),
        "resource claim",
    )
    return dict(
        engine=engine,
        public=cold["public"],
        cold=sha(folder / "cold.json"),
        **first,
        repeated_receipt=second["receipt"],
        within=within,
        consistent=all(
            first[k] == second[k] for k in first if k not in ("receipt", "rejected")
        ),
    )
