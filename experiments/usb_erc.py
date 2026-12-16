"""USB bus-powered UART structural ERC, application limits and bypass witnesses."""

import argparse
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path

import usb_signal as signal
from usb_signal import rv, usb, check
from usb_vip_051 import holes, record
from peer_061 import ratings as check_ratings


def partition(q, book, policy, spec):
    """Cross-check functions, the entire pin partition, real lands and drive directions."""
    b = q["board"]
    bridge, ep = record(
        q, book
    )  # calls .032 deck_check including NC, divider, Rd, pins and all passives
    vip = holes(bridge, ep, policy, b) if ep.get("vip_um") else []
    check(
        len(vip) == spec["launch"].get("thermal", {}).get("vip_grid", 0) ** 2,
        "EP hole count",
    )
    names = usb.wiring(q, book)
    pins = usb.connected(q, book)
    profile = book["interfaces"][names["interface"]]
    u = names["bridge"]
    cut = signal.ep_cut(b, u, book, spec["launch"])
    j = names["connector"]
    role = {
        f"{p['id']}.{tag}": code
        for p in b["parts"]
        for tag, _, code, _, _ in p["package"]["sites"]
    }
    active = {k for k, v in role.items() if v in ("output", "source")}
    inputs = [
        f"{u}.{n}"
        for n in [
            *profile["active_low_inputs"],
            profile["rxd_pin"],
            profile["sense_pin"],
        ]
    ]
    check(
        active
        == {
            j + ".1",
            j + ".2",
            f"{u}.{profile['vdd_pin']}",
            f"{u}.{profile['txd_pin']}",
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

    returns = [tap(u + str(n)) for n in app["ground_pins"]]
    remaining = Counter(
        (u + str(n), c)
        for n in app["bypass_per_supply"]["pins"]
        for c in app["bypass_per_supply"]["c_f"]
    )
    rows = []
    for ref, mpn in q["bom"].items():
        value = book["parts"][mpn]["parameters"].get("c_f")
        if value is None:
            continue
        pad, ret = ref + ".1", ref + ".2"
        (target,) = [
            t
            for (t, v), n in remaining.items()
            if n and v == value and pins[t] == pins[pad]
        ]
        remaining[target, value] -= 1
        (limit,) = [k for a, z, k in b["rules"]["near"] if (a, z) == (pad, target)]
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
        if ref == names["bridge"]:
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
                current_a=lim["connector_rated_a"] - e["current"]["budget_ma"] / 1000,
            )
            missing = (
                "Mating contact sharing, cable, insertion and inrush at temperature."
            )
        elif ref == names["uart"]:
            margins = {}
            missing = "Counterpart, logic voltage and loading. The two-contact SSW test does not rate an unspecified mate."
        elif ref in (names["data_esd"], names["vbus_esd"]):
            upper = vdd if ref == names["data_esd"] else hi
            margins = dict(low_v=-lim["input_v"][0], high_v=lim["input_v"][1] - upper)
            missing = (
                "Line capacitance across bias, transient energy and clamp voltage at the protected pin."
                if ref == names["data_esd"]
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

    for ref in ("connector", "bridge", "data_esd"):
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
    for x, y, label in [
        (pin("uart") + "2", pin("uart") + "3", "uart_swapped"),
        (pin("connector") + "4", pin("connector") + "6", "cc_data_swap"),
        (pin("bridge") + "6", pin("bridge") + "7", "rail_reversal"),
    ]:
        obj = deepcopy(q)
        a, z = obj["nets"][pins[x]], obj["nets"][pins[y]]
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


def audit(package, mutate=True, root=Path(".")):
    root = Path(root)
    d, s, spec, book, lib, proof, c = signal.binding(Path(package), root)
    usb.inspect_book(book, native=False)
    q = rv.project(d | d["schematic"])
    policy = lib[q["board"]["process"]]
    names, pins, parts, drivers = partition(q, book, policy, spec)
    m14 = bypass(q, book, names, pins)
    cp = rv.profile(q, names, book)
    e = rv.electrical(book, cp, spec, signal.read(root / rv.PUBLIC)["common"])
    check(
        s["electrical"]["bridge"] == cp["ports"]["bridge"]
        and s["electrical"]["connector"] == cp["ports"]["connector"]
        and s["electrical"]["max_ma"] == spec["max_ma"]
        and s["electrical"]["current_limit"] == "unknown"
        and math.isclose(
            s["electrical"]["bridge_and_pullup_typ_ma"],
            e["current"]["active_typ_with_usb_pullup_ma"],
        ),
        "unsupported current claim",
    )
    app = ratings(q, book, names, e, spec)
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
    if mutate:
        report["rejected"] = controls(q, book, names, pins, spec, policy, m14, e)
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
