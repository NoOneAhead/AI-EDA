"""USB bus-powered UART structural ERC, application limits and bypass witnesses."""

import argparse
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path

import usb_signal as signal
import usb_panel
from usb_signal import rv, usb, check
from usb_vip_051 import holes, record
from peer_061 import ratings as check_ratings, assembly_bom


def partition(q, book, policy, spec):
    """Cross-check functions, the entire pin partition, real lands and drive directions."""
    b = q["board"]
    names = usb.wiring(q, book)
    pins = usb.connected(q, book)
    profile = book["interfaces"][names["interface"]]
    bus_io = profile.get("topology") == "bus_ldo_io"
    if bus_io:
        deck = usb.deck_check(q, book)
        check(not deck["issues"] and not deck["envelopes"] and "thermal" not in spec["launch"]
              and not any(land.get("vip_um") for p in b["parts"] for land in p["package"]["lands"].values()),
              "unexpected EP, VIP or land issue")
        vip = []
    else:
        bridge, ep = record(q, book)
        vip = holes(bridge, ep, policy, b) if ep.get("vip_um") else []
        check(len(vip) == spec["launch"].get("thermal", {}).get("vip_grid", 0) ** 2, "EP hole count")
    u = names["bridge"]
    cut = signal.ep_cut(b, u, book, spec["launch"])
    j = names["connector"]
    role = {
        f"{p['id']}.{tag}": code
        for p in b["parts"]
        for tag, _, code, _, _ in p["package"]["sites"]
    }
    active = {k for k, v in role.items() if v in ("output", "source")}
    others = profile["tie_ground_pins"] if bus_io else [profile["sense_pin"]]
    inputs = [f"{u}.{n}" for n in [*profile["active_low_inputs"], profile["rxd_pin"], *others]]
    auxiliary = {f"{u}.{row['pin']}" for row in profile["bias"]} if bus_io else set()
    check(
        active
        == {
            *(j + "." + str(usb_panel.sink(book)[key][0])
              for key in ("ground_pins", "vbus_pins")),
            f"{u}.{profile['vdd_pin']}",
            f"{u}.{profile['txd_pin']}",
            *auxiliary,
        }
        and len({pins[p] for p in active}) == len(active)
        and all(role[t] == "input" for t in inputs)
        and set(t for t, r in role.items() if r in ("nc", "unused")) == set(q["nc"]),
        "drivers or NC",
    )
    per_ref = {}
    for part in b["parts"]:
        ref = part["id"]
        pkg = part["package"]
        card = book["parts"][part["mpn"]]
        check(
            pkg["source"]["ref"] == card["source"]
            and pkg["kind"] == card["package"]
            and pkg["body"] == card["body_um"]
            and pkg["height"] == card["height_um"]
            and all(
                xy == card["pads_um"][int(tag) - 1][:2]
                for tag, _, _, xy, _ in pkg["sites"]
            ),
            "package identity " + ref,
        )
        per_ref[ref] = dict(
            mpn=part["mpn"],
            package=card["package"],
            body_um=pkg["body"],
            height_um=pkg["height"],
            pins=len(pkg["sites"]),
            assigned=len(part["bind"]),
            nc=sorted(t for t in q["nc"] if t.rpartition(".")[0] == ref),
            terminals={
                tag: dict(function=fn, role=role, net=pins[ref + "." + tag])
                for tag, fn, role, _, _ in pkg["sites"]
            },
            land_map_sha256=signal.digest(pkg),
            scope=card["scope"],
        )
    if cut:
        # Keep the card's historical envelope limitation separately from this candidate.
        per_ref[u]["library_scope"] = per_ref[u]["scope"]
        per_ref[u]["scope"] = cut["scope"]
        per_ref[u]["ep_cut"] = cut
    return (
        names,
        pins,
        per_ref,
        dict(
            active=sorted(active),
            inputs=inputs,
            ep_vias=len(vip),
            external_rx=names["uart"] + ".3",
            external_domain_verified=False,
        ),
    )


def paired_cap(board, pins, remaining, pad, value):
    """Two equal bypasses may share a rail. The actual near rule identifies the target."""
    matches = [(z, k) for a, z, k in board["rules"]["near"] if a == pad]
    check(len(matches) == 1, "missing or duplicate bypass rule " + pad)
    target, limit = matches[0]
    check(remaining[target, value] > 0 and pins[target] == pins[pad] and pins[target]
          and type(limit) is int and 0 < limit <= 8300, "wrong or repeated bypass target " + pad)
    remaining[target, value] -= 1
    return target, limit


def bypass(q, book, names, pins):
    """Resolve each bypass by value and actual power pin, without reusing one capacitor."""
    b = q["board"]
    pos = rv.pin_xy(b)
    graph = {
        r["net"]: rv.Paths(b, r, {t: pos[t] for t in q["nets"][r["net"]]})
        for r in q["routes"]
    }
    check(
        len(graph) == len(q["routes"])
        and graph.keys() == q["nets"].keys()
        and not any(v.get("nfp") for r in q["routes"] for v in r["vias"]),
        "route set or unsupported nonfunctional pad removal",
    )
    u = names["bridge"] + "."
    app = book["interfaces"][names["interface"]]
    ground = names["ground"]

    def tap(t):
        length = graph[ground].exit(t)
        check(pins[t] == ground and length is not None, "return path " + t)
        return dict(pin=t, first_plane_um=length)

    def span(a, z):
        path = graph[pins[a]].shortest(a).get(pos[z])
        check(path is not None and pins[a] == pins[z], "open copper " + a + " " + z)
        return path

    returns = [tap(u + str(n)) for n in app["ground_pins"] + app.get("analog_ground_pins", [])]
    remaining = Counter((u + str(n), c) for n, c in usb.bypass_pairs(app))
    rows = []
    for ref, mpn in q["bom"].items():
        value = book["parts"][mpn]["parameters"].get("c_f")
        if value is None:
            continue
        pad, ret = ref + ".1", ref + ".2"
        target, limit = paired_cap(b, pins, remaining, pad, value)
        distance = math.dist(pos[pad][:2], pos[target][:2])
        check(distance <= limit <= 8300, "bypass placement " + ref)
        feed, steps = span(pad, target)
        rows.append(
            dict(
                ref=ref,
                nominal_uf=value * 1e6,
                supply=target,
                pad=pad,
                rail=pins[pad],
                separation_um=distance,
                limit_um=limit,
                feed_um=feed,
                vertical_spans=steps,
                return_path=tap(ret),
            )
        )
    check(not +remaining, "missing bypass")
    # Test other signal and rail terminals independently of schematic drive claims.
    for net, terms in q["nets"].items():
        for t in terms:
            if net == ground:
                tap(t)
            else:
                span(terms[0], t)
    return dict(
        status="PASS",
        links=rows,
        returns=returns,
        missing=[],
        scope="Nominal bypass values, pad distances and centreline paths to first ground plane. A vertical span is one layer interval. CAM checks plane connectivity separately. No effective capacitance or high-frequency loop claim.",
    )


def ratings(q, book, names, e, spec):
    rows = {}
    hi = e["rails"]["source_v"][-1]
    vdd = e["rails"]["vdd_v"][-1]
    for ref, mpn in q["bom"].items():
        card = book["parts"][mpn]
        lim, par = card["limits"], card["parameters"]
        stress = {}
        if ref == names["bridge"] and book["interfaces"][names["interface"]].get("topology") == "bus_ldo_io":
            voltage, io = e["rails"]["regulator_headroom_v"], e["rails"]["vio_headroom_v"]
            margins = dict(vcc_min_v=voltage[0], vcc_max_v=voltage[1], vio_min_v=io[0], vio_max_v=io[1],
                           uart_nominal_low_v=spec["logic_v"]-lim["vdd_regulated_v"][0],
                           uart_nominal_high_v=vdd-spec["logic_v"])
            current = e["current"]
            stress = dict(budget_minus_typ_ma=current["budget_ma"]-current["normal_typ_ma"],
                          pwren_forced_ma=current["forced_bias_ma"])
            missing = ("Revision C, factory defaults, start-up, maximum active current, total suspend and inrush, "
                       "VCCIO load, actual return voltage and UART peer. No board thermal or USB guarantee.")
        elif ref == names["bridge"]:
            low, high = e["rails"]["regulator_headroom_v"]
            margins = dict(
                regulated_min_v=low,
                regulated_max_v=high,
                sense_ua=e["sense"]["excess_at_vih_ua"],
                uart_nominal_low_v=spec["logic_v"] - lim["vdd_regulated_v"][0],
                uart_nominal_high_v=vdd - spec["logic_v"],
            )
            stress = dict(
                budget_minus_typ_ma=e["current"]["budget_ma"]
                - e["current"]["active_typ_with_usb_pullup_ma"]
            )
            missing = "Maximum active and suspend current, regulator load envelope, start-up clamps and UART peer."
        elif ref == names["connector"]:
            margins = dict(
                vbus_v=lim["connector_voltage_v"] - hi,
            )
            if "panel" in book["interfaces"]:
                margins["current_at_awg24_a"] = lim["vbus_collective_a"] - e["current"]["budget_ma"] / 1000
            else:
                margins["current_a"] = lim["connector_rated_a"] - e["current"]["budget_ma"] / 1000
            missing = (
                "Mating contact sharing, cable, insertion and inrush at temperature."
                + (" Mount/post fit, paired tolerances and applicable board thickness."
                   if q["bom"][ref] == "USB4216-03-A" else "")
                + (" Header rating conditional on AWG24. Harness voltage, wire gauge, Rd tolerance,"
                   " contact continuity, shield, strain relief, signal integrity and ESD unverified."
                   if "panel" in book["interfaces"] else "")
            )
        elif ref == names["uart"]:
            margins = {}
            missing = "Counterpart, logic voltage and loading. The two-contact SSW test does not rate an unspecified mate."
        elif ref in (names["data_esd"], names.get("data_esd_dm"), names["vbus_esd"]):
            upper = hi if ref == names["vbus_esd"] else vdd
            margins = dict(low_v=-lim["input_v"][0], high_v=lim["input_v"][1] - upper)
            missing = (
                "Line capacitance across bias, transient energy and clamp voltage at the protected pin."
                if ref != names["vbus_esd"]
                else "Leakage at maximum VBUS and transient clamp voltage at the regulator."
            )
        elif "c_f" in par:
            applied = hi if ref + ".1" in q["nets"][names["vbus"]] else vdd
            margins = dict(rated_v=lim["rated_v"] - applied)
            missing = "Effective capacitance under bias and temperature, ESR, ripple and surge."
        elif "r_ohm" in par:
            r = e["resistors"][str(par["r_ohm"])]
            check(
                math.isclose(
                    r["derated_w"],
                    lim["rated_w_70c"]
                    * max(0, min(1, (155 - e["body_screen_c"][1]) / 85)),
                ),
                "R power bound",
            )
            margins = dict(
                rated_v=lim["rated_v"] - hi,
                derated_w=r["derated_w"] - r["max_at_vbus_w"],
            )
            missing = "Body temperature, power derating above the assumed envelope and pulse conditions."
            if par["r_ohm"] == book["interfaces"]["usbc_sink"]["cc_rd_ohm"]:
                missing = "Host CC bias, attachment transients and body temperature. CC current is externally supplied."
        else:
            raise ValueError("unclassified component " + ref)
        if "ambient_c" in lim:
            margins.update(
                cold_k=e["ambient_c"][0] - lim["ambient_c"][0],
                hot_k=lim["ambient_c"][1] - e["ambient_c"][1],
            )
        check(all(math.isfinite(v) for v in margins.values()), "invalid margins")
        violations = sorted(k for k, v in margins.items() if v < 0)
        rows[ref] = dict(
            mpn=mpn,
            source=card["source"],
            locator=card["locator"],
            source_sha256=card.get("source_sha256"),
            rating_source=card.get("rating_source", card["source"]),
            land_source=card.get("land_source", card["source"]),
            limits=lim,
            margins=margins,
            pressure=stress,
            requires=missing,
            violations=violations,
            status="FAIL" if violations else "UNKNOWN" if missing else "PASS",
        )
    failed = sorted(k for k, v in rows.items() if v["violations"])
    missing = sorted(k for k, v in rows.items() if v["status"] == "UNKNOWN")
    app = dict(
        components=rows,
        failed=failed,
        missing=missing,
        status="FAIL" if failed else "UNKNOWN" if missing else "PASS",
        scope="Steady voltage and declared thermal bracket only. Source hashes refer to existing local records. No new vendor qualification.",
    )
    check_ratings(app, q["bom"])
    return app


def current_evidence(actual, cp, spec, e, profile, sha):
    current = e["current"]
    check(type(actual.get("unknown")) is list and actual["unknown"]
          and all(type(s) is str and s.strip() for s in actual["unknown"])
          and type(actual.get("rejected", {})) is dict
          and all(type(v) is str and v for v in actual.get("rejected", {}).values()),
          "invalid USB evidence metadata")
    check(all(("data_protection" in x) == ("data_protection" in profile)
              and x.get("data_protection") == profile.get("data_protection") for x in (cp, actual)),
          "unbound USB protection mode")
    check(actual["bridge"] == cp["ports"]["bridge"] and actual["connector"] == cp["ports"]["connector"]
          and actual["max_ma"] == spec["max_ma"] and actual["current_limit"] == "unknown",
          "unsupported current claim")
    if profile.get("topology") == "bus_ldo_io":
        check(actual["topology"] == profile["topology"] and actual["book_sha256"] == sha
              and signal.digest(actual["conditions"]) == signal.digest(profile["engineering"])
              and actual["baud"] == spec["baud"] and actual["normal_typ_ma"] == current["normal_typ_ma"]
              and actual["nominal_screen"] is True and current["normal_typ_ma"] <= current["budget_ma"]
              and current["active_max_ma"] is current["whole_board_max_ma"] is None
              and current["status"] == "UNKNOWN" and not e["production_lot_verified"]
              and actual.get("unknown") and set(actual) <= {
                  "bridge", "connector", "book_sha256", "baud", "rejected", "conditions", "current_limit",
                  "max_ma", "nominal_screen", "normal_typ_ma", "topology", "unknown", "receptacle", "data_protection"}
              | ({"attachment"} if "panel" in e else set()),
              "unsubstantiated bus current or shared profile")
    else:
        # Legacy CP archives have neither a stock nor a bus-LDO certificate.
        check(set(actual) == set("baud bridge bridge_and_pullup_typ_ma connector current_limit max_ma "
                                 "nominal_screen rejected sense_margin_at_vih_ua unknown".split())
              and actual["baud"] == spec["baud"] and actual["nominal_screen"] is True
              and current["bound_ma"] is None and current["passes"] is None
              and math.isclose(actual["bridge_and_pullup_typ_ma"], current["active_typ_with_usb_pullup_ma"]),
              "unsupported current claim")


def controls(q, book, names, pins, spec, policy, m14, e):
    bad = []

    def reject(label, fn):
        try:
            fn()
        except (ValueError, AssertionError):
            bad.append(label)
            return
        raise ValueError("accepted " + label)

    def pin(prefix):
        return names[prefix] + "."

    for ref in ("connector", "bridge", "data_esd", "data_esd_dm"):
        if ref not in names:
            continue
        obj = deepcopy(q)
        part = next(p for p in obj["board"]["parts"] if p["id"] == names[ref])
        part["package"]["sites"][0][3][0] += 1
        reject(ref + "_land", lambda: partition(obj, book, policy, spec))
    for key, value in [("kind", "wrong"), ("height", 0)]:
        obj = deepcopy(q)
        obj["board"]["parts"][0]["package"][key] = value
        reject("package_" + key, lambda: partition(obj, book, policy, spec))
    obj = deepcopy(q)
    for site in obj["board"]["parts"][0]["package"]["sites"]:
        site[3][0] += 1
    reject("whole_footprint_shift", lambda: partition(obj, book, policy, spec))
    profile = book["interfaces"][names["interface"]]
    if "data_esd_dm" in names:
        for field, changed in (("full_speed_guide_pf", 21), ("guide_mbps", 480), ("guide_source","")):
            clone = deepcopy(book)
            clone["interfaces"][profile["data_protection"]][field] = changed
            reject("invalid_" + field, lambda: usb.wiring(q, clone))
        clone = deepcopy(book)
        clone["parts"][q["bom"][names["data_esd"]]]["parameters"]["line_typ_pf"] = 20
        reject("at_full_speed_guide", lambda: usb.wiring(q, clone))
        for key, net in (("unprotected_dm",names["dp"]), ("duplicate_vbus_tvs",names["vbus"])):
            obj = deepcopy(q)
            dm = names["data_esd_dm"] + ".1"
            obj["nets"][names["dm"]].remove(dm)
            obj["nets"][net].append(dm)
            reject(key, lambda: usb.wiring(obj, book))
        obj = deepcopy(q)
        dm = names["data_esd_dm"] + ".2"
        obj["nets"][names["ground"]].remove(dm)
        obj["nets"][names["vdd"]].append(dm)
        reject("wrong_tvs_return", lambda: usb.wiring(obj, book))
    if profile.get("topology") == "bus_ldo_io":
        obj = deepcopy(q)
        vio, vdd = (pin("bridge")+str(profile[k]) for k in ("vio_pin", "vdd_pin"))
        next(r for r in obj["board"]["rules"]["near"] if r[1] == vio)[1] = vdd
        reject("same_net_bypass_reuse", lambda: bypass(obj, book, names, pins))
        for key, value in (("active_max_a", .09), ("normal_typ_a", .09)):
            b = deepcopy(book)
            b["parts"][profile["mpn"]]["parameters"][key] = value
            reject(key, lambda: partition(q, b, policy, spec))
        obj = deepcopy(q)
        pkg = next(p["package"] for p in obj["board"]["parts"] if p["id"] == names["bridge"])
        roles = {int(t[0]): t for t in pkg["sites"]}
        roles[profile["tie_ground_pins"][0]][2] = "ground"
        reject("test_as_return", lambda: partition(obj, book, policy, spec))
    for x, y, label in [
        (pin("uart") + "2", pin("uart") + "3", "uart_swapped"),
        (pin("connector") + "4", pin("connector") + ("2" if "panel" in book["interfaces"] else "6"), "cc_data_swap"),
        (pin("bridge") + str(profile["vdd_pin"]), pin("bridge") + str(profile["vbus_pin"]), "rail_reversal"),
    ]:
        obj = deepcopy(q)
        a = obj["nets"][pins[x]] if pins[x] else obj["nc"]
        z = obj["nets"][pins[y]]
        a[a.index(x)], z[z.index(y)] = y, x
        reject(label, lambda: usb.wiring(obj, book))
    obj = deepcopy(q)
    obj["nc"].pop()
    reject("missing_nc", lambda: usb.wiring(obj, book))
    cap = m14["links"][0]
    obj = deepcopy(q)
    rule = next(r for r in obj["board"]["rules"]["near"] if r[0] == cap["pad"])
    rule[2] = 0
    reject("bypass_distance", lambda: bypass(obj, book, names, pins))
    for k, t in (("feed", cap["pad"]), ("return", cap["return_path"]["pin"])):
        obj = deepcopy(q)
        by = {r["net"]: r for r in obj["routes"]}
        endpoint = rv.pin_xy(obj["board"])[t]
        trace = by[pins[t]]
        trace["lines"] = [
            row
            for row in trace["lines"]
            if all((*pt, row[2]) != endpoint for pt in row[:2])
        ]
        reject("missing_" + k, lambda: bypass(obj, book, names, pins))
    b = deepcopy(book)
    ref = cap["ref"]
    b["parts"][q["bom"][ref]]["limits"]["rated_v"] = 1
    check(ref in ratings(q, b, names, e, spec)["failed"], "concealed capacitor rating")
    return bad + ["low_capacitor_rating"]


def connector_evidence(q, names, electrical, sha):
    ref = names["connector"]
    panel = "attachment" in electrical
    if not panel and q["bom"][ref] != "USB4216-03-A":
        check("receptacle" not in electrical, "unexpected receptacle evidence")
        return
    b = q["board"]
    p = next(p for p in b["parts"] if p["id"] == ref)
    digest = signal.digest([ref, p["mpn"], p["bind"], p["package"], b.get("mounts", [])])
    actual = electrical.get("receptacle")
    expected = dict(window="top-smt/1", book_sha256=sha, assembly_sha256=digest,
                    mask_min_um=50, web_min_um=100, npth_gap_um=250,
                    stock_verified=False, qualified=False)
    if panel:
        expected.pop("npth_gap_um")
        expected["window"] = "cabled-smt/1"
    check(signal.digest(actual) == signal.digest(expected), "receptacle evidence")


def stock_thermal(index, source, d, review, common, book):
    """Declared budget point, not a maximum-current or junction-temperature claim."""
    from peer_origin_061 import usb_energy, usb_heat
    from peer_061 import operating_row

    margins = usb_heat(index, source, d, review, common)
    usb_energy(d["board"], book, index["design_spec"], source)
    return operating_row(
        ["All-input heat and one return pair are a screen only. Actual operating current, "
         "exported power, package spreading and model uncertainty remain unverified."],
        {}, margins,
    )


def audit(package, mutate=True, root=Path(".")):
    root = Path(root)
    d, s, spec, book, lib, proof, c = signal.binding(Path(package), root)
    usb.inspect_book(book, native=False)
    q = rv.project(d | d["schematic"])
    policy = lib[q["board"]["process"]]
    names, pins, parts, drivers = partition(q, book, policy, spec)
    connector_evidence(q, names, s["electrical"], proof["book_sha256"])
    m14 = bypass(q, book, names, pins)
    cp = rv.profile(q, names, book)
    e = rv.electrical(book, cp, spec, signal.read(root / rv.PUBLIC)["common"])
    profile = book["interfaces"][names["interface"]]
    current_evidence(s["electrical"], cp, spec, e, profile, proof["book_sha256"])
    app = ratings(q, book, names, e, spec)
    if "panel" in book["interfaces"]:
        w = d["required_cable"]
        ref = w["reference"]
        app["components"][ref] = usb_panel.rating(w, spec)
        app["missing"] = sorted([*app["missing"], ref])
        if not app["failed"]:
            app["status"] = "UNKNOWN"
        check_ratings(app, assembly_bom(d))
    identity = dict(
        board=d["key"],
        receipt=proof["receipt_sha256"],
        revision=proof["revision"],
        routes_sha256=proof["routes_sha256"],
    )
    app["binding"] = identity
    proof["lineage"] = signal.lineage(s, d, c, policy)
    pair = signal.trace(d, s, spec, book, lib)
    pair["evidence"] = proof
    report = dict(
        **identity,
        status="FAIL" if app["failed"] else "PASS",
        erc=True,
        components=parts,
        drivers=drivers,
        m14=m14,
        application=app,
        electrical=e,
        signal=pair,
        unresolved=[
            dict(reference=k, mpn=v["mpn"], requires=v["requires"])
            for k, v in app["components"].items()
            if v["requires"]
        ],
        authority="Pin, value, ERC and path evidence only. Application, process, operating ratings and protocol assessed separately.",
    )
    if profile.get("topology") == "bus_ldo_io":
        package = Path(package)
        index, review = (signal.read(package / file) for file in ("receipt.json", "review.json"))
        common = signal.read(root / rv.PUBLIC)["common"]
        report["operating"] = dict(M05=stock_thermal(index, s, d, review, common, book))
    if mutate:
        report["rejected"] = controls(q, book, names, pins, spec, policy, m14, e)
        if "panel" in book["interfaces"]:
            original_book = signal.read(root / rv.BOOK)
            usb_panel.augment(deepcopy(original_book), d, s, root)
            report["rejected"].extend(usb_panel.negatives(original_book, d, s, root))
        if profile.get("topology") == "bus_ldo_io":
            original = s["physical"]["cases"]
            audit_row = original[1]["audit"]
            for label, changed in (
                ("missing_budget", original[:1]),
                ("unconverged", [original[0], original[1] | dict(audit=audit_row | dict(converged=False))]),
                ("false_heat_flag", [original[0], original[1] | dict(screened=not original[1]["screened"])]),
                ("hidden_heat", [original[0], original[1] | dict(audit=audit_row | dict(thermal_margin_k=0.5 + audit_row["thermal_margin_k"]))]),
                ("lost_watts", [original[0], original[1] | dict(power_balance=[])])
            ):
                altered = s | dict(physical=s["physical"] | dict(cases=changed))
                usb.rejects(lambda: stock_thermal(index, altered, d, review, common, book))
                report["rejected"].append(label)
            if "data_esd_dm" in names:
                bad = dict(s["electrical"])
                bad.pop("data_protection")
                usb.rejects(lambda: current_evidence(bad, cp, spec, e, profile, proof["book_sha256"]))
                report["rejected"].append("unbound_data_protection")
            for field, value in (("current_limit", "pass"), ("normal_typ_ma", spec["max_ma"]),
                                 ("bridge_and_pullup_typ_ma", 7), ("qualified", True)):
                usb.rejects(lambda: current_evidence(s["electrical"] | {field: value}, cp, spec, e, profile,
                                                     proof["book_sha256"]))
                report["rejected"].append("claim_" + field)
        pair["rejected"] = signal.controls(d, s, spec, book, lib, c)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    result = audit(args.package)
    with args.out.open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2, allow_nan=False)
    print(
        result["revision"],
        result["status"],
        result["m14"]["status"],
        result["application"]["status"],
    )
