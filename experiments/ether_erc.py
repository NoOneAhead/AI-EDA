"""Independent reverse audit for the eight-channel integrated controller.

Requires the project, public parts and AF oracle. All decisions are offline.
"""

from copy import deepcopy
from math import dist, isclose
from pathlib import Path

import ether_parts_040 as parts
import ether_line
from common_024 import read, sha
from ether_origin import origin, resolved, stamp
from delivery_042 import absolute
from wire_guard_060 import same
from package_046 import revision
from peer_origin_061 import inventory, need
from rmii_parts_049 import path as centerline
from schematic_045 import physical
from usb_parts_032 import rejects
from usb_review_046 import Paths, pin_xy


def catalog(root, src):
    root = Path(root)
    lib = root / "library"
    oracle_path = root / "knowledge/data22" / ("oracle-" + parts.MCU + ".json")
    need(
        sha(oracle_path) == "431586ceb4a1b40ea1b5e594ff442a2c8c86193d4039ef0b1747803c600cf370",
        "independent MCU ball oracle",
    )
    oracle = read(oracle_path)
    book = parts.read(lib / "ether/parts.json", True)
    parts.audit_book(book, oracle)
    items = parts.load_records(lib, book)
    ether_line.catalog(lib,src,items)
    power = src["review"]["power"]
    buck = parts.read(lib / "buck/parts.json", True)
    need(power["source_digest"] == sha(lib / "buck/parts.json"), "power manifest")
    devices = set(src["schematic"]["bom"].values()) - items.keys() - {parts.MCU}
    parts.load_power(lib, items, src)
    for m in devices:
        need(power["part_sha256"][m] == sha(lib / "power/devices" / (m + ".json")), "power part " + m)
    sm = src["schematic"]["bom"]
    for cell, rail in zip(power["branches"], (5.0, 3.3), strict=True):
        tag = cell["id"]
        need(
            cell["voltage_v"] == rail
            and cell["regulator"] == buck["regulator"]
            and all(
                sm[ref + tag] == cell[k]
                for ref, k in (
                    ("U", "regulator"),
                    ("B", "boot"),
                    ("L", "inductor"),
                    ("C", "input_hf"),
                    ("T", "top"),
                    ("R", "bottom"),
                )
            )
            and all(
                [sm[ref + str(i) + tag] for i in range(2)] == cell[k]
                for ref, k in (("I", "input_caps"), ("O", "output_caps"))
            ),
            "buck material selection",
        )
        pair = [items[cell[k]]["parameters"]["r_ohm"] for k in ("top", "bottom")]
        need(
            any(
                r["inductor"] == cell["inductor"] and r["v"] == rail and pair in r["allowed_pairs_ohm"]
                for r in buck["recommendations"]
            ),
            "buck feedback or inductance",
        )
    items[parts.MCU] = book["interfaces"]["mcu"]
    from fine_stock import periphery
    return book, periphery(items,root,src), oracle, parts.read(lib / "hdi/parts23.json", True)


def oriented(pkg, p):
    """Expand actual pad, mask, stencil and via shapes after local mirroring."""
    need(type(p["bottom"]) is bool, "invalid board face")
    pose = dict(angle=p["rot"], face="B" if p["bottom"] else "T", at_um=[0, 0])
    for number, _, role, _, key in pkg["sites"]:
        if role == "missing":
            continue
        land = dict(pkg["lands"][key])
        for field in ("size", "mask", "paste"):
            land[field] = absolute(pose, [0, 0], land[field])[1]
        for field in ("paste_offsets", "vip_um"):
            if land.get(field):
                land[field] = [
                    absolute(pose, row[:2], [0, 0])[0] + row[2:] for row in land[field]
                ]
        yield p["id"] + "." + number, (land, pkg["kind"] in ("BGA", "CSP", "WLCSP", "LGA"))


def pins(d, src, review, hdi):
    terms, bom = physical(d, hdi)
    original = src["initial"]["solution"]["pins"]
    need(
        len(original) == len(terms)
        and {r["id"] for r in original} == set(terms)
        and bom == src["schematic"]["bom"]
        and review["assembly"]["binding"] == "exact"
        and review["assembly"]["schematic_sha256"]
        == stamp([bom, d["schematic"]["nets"], d["schematic"]["nc"]]),
        "solved and editable terminal census",
    )
    lands = dict(row for p in d["board"]["parts"]
                 for row in oriented(p.get("package") or hdi[p["mpn"]], p))
    for r in original:
        term = terms[r["id"]]
        need(same([r["land"], r["array"]], lands[r["id"]]), "oriented land " + r["id"])
        need(
            (r["name"], r["net"], r["role"], r["l"], r["at"], r["land"]["size"])
            == (term["name"], term["net"], term["role"], term["layer"], term["at_um"], term["size_um"]),
            "solved pin " + r["id"],
        )
    targets = {
        t["net"] for t in terms.values() if t["net"] and t["role"] in ("source", "ground", "power")
    }
    targets.update(d["board"]["planes"].values())
    need(
        sorted(targets) == d["required_access"] and targets == {r["net"] for r in d["contacts"]},
        "unprobed power role",
    )
    return terms


def drawings(d, mapping, items, root):
    """Bind displayed passives and signed embedded symbols to installed MPNs."""
    records = mapping["parts"]
    totals = {}
    need(records.keys() == d["schematic"]["bom"].keys(), "drawing coverage")
    for p in d["board"]["parts"]:
        ref, mpn = p["id"], p["mpn"]
        record = records[ref]
        card = items[mpn]
        need(
            record["mpn"] == mpn
            and record["at_um"] == p["at"]
            and record["rotation"] == p["rot"]
            and record["bottom"] == p["bottom"],
            "drawing pose or MPN " + ref,
        )
        params = card.get("parameters", {})
        if mpn == parts.MCU:
            continue
        embedded = "format" in card and isinstance(card.get("geometry"), str)
        group = "ether/buck" if embedded else "ether/imports"
        if mpn in ether_line.DEVICES:
            group = "ether/isolated"
        if embedded:
            name = f"power/devices/{mpn}.json"
            need(
                p["package"]["source"]["ref"] == f"{name} sha256={sha(root / 'library' / name)}",
                "power manufacturer reference " + ref,
            )
        value = record.get("nominal")
        field = next((k for k in ("c_f", "r_ohm", "l_h", "cap_f") if k in params), None)
        if not field or len(card.get("pins", [])) != 2:
            need(value is None, "invented passive value " + ref)
            continue
        need(
            value
            and value["book"] == group
            and value["field"] == ("c_f" if field == "cap_f" else field)
            and value["value"] == params[field]
            and value["label"],
            "unsigned nominal " + ref,
        )
        totals[group] = totals.get(group, 0) + 1
    return totals


def supply_paths(d, items, terms, graph):
    """Resolve both ends of *all* grounded rail capacitors on the final copper."""
    b = d["board"]
    nets = d["schematic"]["nets"]
    owner = {t["net"] for t in terms.values() if t["role"] == "source"}
    ground = b["ground"]
    planes = set(b["planes"].values())
    need(owner == set(b["probes"]) == {c["net"] for c in d["contacts"]}
         and ground in planes <= owner, "electrical supply domain")
    pos = pin_xy(b)
    fixed = {}
    for component in b["parts"]:
        for pin, (land, _) in oriented(component["package"], component):
            if pin not in terms or terms[pin]["net"] not in planes:
                continue
            if land.get("vip_um"):
                x, y, face = pos[pin]
                need(face == 1 and land["rect"] and not land.get("pth_um"), "unsupported bypass pad")
                for dx, dy, tool, bore, diameter in land["vip_um"]:
                    need(0 < bore < tool < diameter
                         and 2 * abs(dx) + diameter <= land["size"][0]
                         and 2 * abs(dy) + diameter <= land["size"][1], "unbound pad barrel")
                fixed[pin] = len(land["vip_um"])
    bad = []
    spans = {}
    for net in sorted(owner):
        g = graph[net]
        if net in planes:
            # A VIP inside an equipotential land has a physical contact to
            # every same-net plane. Do not invent a trace length across it.
            lengths = {k: g.exit(k) for k in nets[net] if k not in fixed}
        else:
            (driver,) = [k for k in nets[net] if terms[k]["role"] == "source"]
            reach = g.shortest(driver)
            lengths = {k: reach[pos[k]][0] if pos[k] in reach else None for k in nets[net]}
        spans[net] = lengths
        bad.extend(k for k, v in lengths.items() if v is None)
    capacitors = {}
    for ref, mpn in d["schematic"]["bom"].items():
        values = items[mpn].get("parameters", {})
        value = values.get("c_f", values.get("cap_f"))
        if value is None or not all(ref + k in terms for k in (".1", ".2")):
            continue
        names = [ref + ".1", ref + ".2"]
        if terms[names[0]]["net"] == ground:
            names.reverse()
        hi, lo = names
        net = terms[hi]["net"]
        if net not in owner or net == ground or terms[lo]["net"] != ground:
            continue
        need(value > 0 and hi in spans[net] and lo in spans[ground], "bypass value or connection")
        capacitors[ref] = dict(f=value, rail=net, rail_um=spans[net][hi], return_um=spans[ground][lo])
    need(capacitors, "no grounded power capacitors")
    return dict(unresolved=sorted(bad), supplies=spans, fixed_contacts=fixed, capacitors=capacitors)


def bypass_status(report):
    if report["unresolved"] or report["coverage"]["unresolved"]:
        return "UNKNOWN"
    if report["core_470pf_top_avoiding_vias_um"] is None:
        return "UNKNOWN"
    return "PASS"


def mounted_leads(pkg, d, root):
    """Only component PTHs backed by the installed land, drill table and Excellon."""
    import carrier_physical_061 as cp

    leads = {}
    _, holes, _, _ = cp.copper_input(
        d, cp.rb.contents(pkg / "cam"), root, leads=leads, fixed={}, mounts={}
    )
    return {terminal: holes[at][0] for at, terminal in leads.items()}


def input_bound(run, rule, start, end):
    """The solver uses explicit L1 segment ends and rounds every edge upward."""
    from compose_review_050 import top

    need(start[2] == end[2] == 1 and dist(start[:2], end[:2]) <= rule["center_um"],
         "input bypass separation")
    upper = top(run, tuple(start[:2]), tuple(end[:2]))
    need(upper <= rule["trace_um"], "high-frequency input bypass")
    return upper


def bypass(d, items, terms, power, leads):
    """Measure terminal-to-rail routes without assuming a single board face."""
    b = d["board"]
    pos = pin_xy(b)
    centers = {p["id"]: p["at"] for p in b["parts"]}
    nets = d["schematic"]["nets"]
    routes = {r["net"]: r for r in d["routes"]}
    graph = {}
    for net, run in routes.items():
        terminals = {t: pos[t] for t in nets[net]}
        extra = [leads[t] for t in terminals if t in leads]
        graph[net] = Paths(b, run | dict(vias=run["vias"] + extra), terminals)
    need(graph.keys() == nets.keys() and len(graph) == len(d["routes"]), "net coverage")
    bom = d["schematic"]["bom"]
    ground = b["ground"]
    # The branch IDs and material bindings were checked against the signed BOM in catalog().
    required = {"U" + r["id"] + ".3": "C" + r["id"] for r in power["branches"]}
    need(required and len(required) == len(power["branches"]), "input bypass branch census")
    paths = []
    unresolved = []
    for a, z, limit in b["rules"]["near"]:

        def loc(name):
            return pos[name][:2] if name in pos else centers[name]

        xy = dist(loc(a), loc(z))
        need(xy <= limit, "proximity " + a + " " + z)
        ref = z.split(".")[0]
        cap = items[bom[ref]].get("parameters", {})
        if not ("c_f" in cap or "cap_f" in cap) or terms[ref + ".2"]["net"] != ground:
            continue
        pad = ref + ".1"
        name = terms[pad]["net"]
        if name == "NRST":
            continue
        targets = [a] if a in terms else [p for p in nets[name] if p.split(".")[0] == a]
        need(targets and all(terms[t]["net"] == name for t in targets), "wrong bypass endpoint")
        reach = graph[name].shortest(pad)
        route = min((reach[pos[t]] for t in targets if pos[t] in reach), default=None)
        pc = graph[name].exit(pad)
        pp = min((v for t in targets if (v := graph[name].exit(t)) is not None), default=None)
        g = graph[ground].exit(ref + ".2")
        bound = items[bom[a.split(".")[0]]].get("constraints", {}).get("bypass", [])
        if bound:
            (rule,) = bound
            need(
                required.pop(a, None) == ref
                and rule["pin"] == terms[a]["name"] == name == "VIN"
                and rule["return"] == ground == "GND"
                and rule["value"] == "100nF" and cap.get("cap_f") == 1e-7
                and limit <= rule["center_um"],
                "input bypass binding",
            )
            # The shortest path over all layers remains a separate diagnostic.
            input_bound(routes[name], rule, pos[pad], pos[a])
        if g is None or (route is None and (pc is None or pp is None)):
            unresolved.append(ref)
        paths.append(
            dict(
                cap=ref,
                target=targets,
                net=name,
                center_um=xy,
                limit_um=limit,
                face=pos[pad][2],
                trace_um=route[0] if route else None,
                layer_steps=route[1] if route else None,
                rail_exit_um=[pc, pp],
                ground_exit_um=g,
            )
        )
    need(not required, "omitted input bypass")
    need(paths, "no bypass evidence")
    # Resolve the 470 pF part from the same signed rail used by the circuit audit.
    (small,) = [
        r
        for r in paths
        if r["net"] == "CORE12" and isclose(items[bom[r["cap"]]]["parameters"]["c_f"], 470e-12)
    ]
    low = small["cap"] + ".1"
    sites = {key: {"at": v["at_um"], "layer": v["layer"], "net": v["net"]} for key, v in terms.items()}
    clear = centerline(b, routes, sites, "UPHY.6", low, top_only=True, avoid_barrels=True)
    coverage = supply_paths(d, items, terms, graph)
    need({r["cap"] for r in paths} <= coverage["capacitors"].keys(), "unaccounted local bypass")
    result = dict(
        coverage=coverage,
        rows=paths,
        unresolved=unresolved,
        core_470pf_top_avoiding_vias_um=clear,
        scope="Every supply terminal and grounded rail capacitor to source or first plane entry, all declared proximity bounds and the top VDDCR path. CAM checks plane connectivity separately. No transient response, effective capacitance or return impedance qualification.",
    )
    result["status"] = bypass_status(result)
    return result


def application(d, items, spec):
    records = {}
    stress = {"VIN": spec["vin_v"][1], "V5": 5.0, "V33": 3.3, "VREF": 3.0, "E33": 3.3, "VBUS": 5.5}
    for p in d["board"]["parts"]:
        ref, mpn = p["id"], p["mpn"]
        item = items[mpn]
        limits = dict(item.get("limits", {}))
        params = item.get("parameters", {})
        for field in ("rated_v", "rated_a", "rated_w_70c", "abs_max_v"):
            if field in params:
                limits[field] = params[field]
        missing = ["Installed terminal loads, tolerances, dynamic and thermal limits"]
        margins = {}
        pressure = {}
        net = p["bind"].get("1")
        if "cap_f" in params or "c_f" in params:
            if net in stress and p["bind"].get("2") == d["board"]["ground"] and "rated_v" in limits:
                dst = margins if net == "VIN" else pressure
                dst["dc_v"] = limits["rated_v"] - stress[net]
            missing.append("Effective capacitance, ESR, ripple and transient voltage")
        if "max_bps" in limits and mpn == "TCAN332DR":
            margins["can_bps"] = limits["max_bps"] - spec["can_bps"]
        if "vfb_v" in params:
            pressure["absolute_only_v"] = limits["abs_max_v"] - spec["vin_v"][1]
        temp = next(
            (
                limits[k]
                for k in ("ambient_c", "operating_c", "temperature_c", "temp_c")
                if isinstance(limits.get(k), list)
            ),
            None,
        )
        if temp:
            margins["ambient_low_k"] = spec["ambient_c"][0] - temp[0]
            margins["ambient_high_k"] = temp[1] - spec["ambient_c"][1]
        failed = sorted(k for k, v in margins.items() if v < 0)
        records[ref] = dict(
            mpn=mpn,
            limits=limits,
            margins=margins,
            pressure=pressure,
            source=item.get("source") or (p.get("package") or {}).get("source") or item.get("sources"),
            requires=missing,
            violations=failed,
            status="FAIL" if failed else "UNKNOWN",
        )
    failed = sorted(k for k, v in records.items() if v["violations"])
    return dict(
        components=records,
        failed=failed,
        missing=sorted(records.keys() - set(failed)),
        status="FAIL" if failed else "UNKNOWN",
    )


def can_footprint(root, d, items, hdi):
    """Keep the built-in SOIC geometry separate from an explicit revised package."""
    lib = Path(root) / "library/hdi"
    bus = parts.read(Path(root) / "library/can485/parts.json", True)
    mpn = bus["interfaces"]["can"]["mpn"]
    by_ref = {p["id"]: p for p in d["board"]["parts"]}
    need(by_ref["UC"]["mpn"] == mpn, "CAN reference")
    for ref, kind in (("JTERM", "jumper"), ("RT", "resistor")):
        ip = by_ref[ref]
        key = bus["interfaces"]["termination"][kind]
        pk, data = ip["package"], bus["parts"][key]
        need(ip["mpn"] == key and pk["source"]["ref"] == data["source"]
             and (pk["kind"], pk["body"], pk["height"]) ==
             (data["package"], data["body_um"], data["height_um"])
             and not any(pk.get("body_offset", [0, 0])), "termination body " + ref)
        need([s[0] for s in pk["sites"]] == data["pins"], "termination pin labels " + ref)
        for label, pin, role, loc, name in pk["sites"]:
            j = data["pins"].index(label)
            need(pin == data["functions"][j] and role == data["roles"][j]
                 and loc + pk["lands"][name]["size"] == data["pads_um"][j],
                 "termination pad " + ref)
    card, base = items[mpn], hdi[mpn]
    rev = "D0008A-01"
    record = parts.read(lib / "revisions.json", True)["entries"][mpn][rev]
    policy = parts.read(lib / "index.json", True)["entries"][d["board"]["process"]]
    (site,) = [p for p in d["board"]["parts"] if p["mpn"] == mpn]
    inline = site.get("package")
    if inline is not None:
        need(
            inline["source"]["footprint_revision"] == rev and stamp(inline) == record["package_sha256"],
            "unregistered CAN package revision",
        )
    pkg = inline if inline is not None else base
    need(
        record["base_sha256"] == stamp(base)
        and record["source_sha256"] == base["source"]["sha256"] == card["source_sha256"]
        and record["source"] == base["source"]["url"] == card["source"]
        and [s[0] for s in pkg["sites"]] == card["pins"]
        and [s[3] + pkg["lands"][s[4]]["size"] for s in pkg["sites"]] == card["pads_um"],
        "CAN pin geometry, book or source mismatch",
    )
    seen = pkg["body"] + [pkg["height"]]
    need_um = card["body_um"] + [card["height_um"]]

    # Derive the alternative package from the loaded card and require the
    # signed package digest. The 50 um placement tolerance belongs to the
    # entire revision, independently of its nominal 50 um mask opening.
    role = dict(power_in="power", ground_in="ground", io="signal")
    candidate = dict(
        kind=card["package"],
        body=card["body_um"],
        height=card["height_um"],
        tolerance=50,
        court=record["court_um"],
        source=dict(footprint_revision=rev, ref=card["source"]),
        sites=[],
        lands={},
    )
    margin = card["mask_clearance_um"]
    for pin, name, kind, pad in zip(
        card["pins"], card["functions"], card["roles"], card["pads_um"], strict=True
    ):
        candidate["sites"].append([pin, name, role.get(kind, kind), pad[:2], pin])
        candidate["lands"][pin] = dict(
            rect=True,
            smd=False,
            size=pad[2:],
            mask=[v + 2 * margin for v in pad[2:]],
            paste=pad[2:],
            paste_offsets=None,
        )
    need(
        stamp(candidate) == record["package_sha256"], "CAN alternative does not match signed land record"
    )

    def nearest(footprint):
        size = footprint["body"]

        def axis_margin(p):
            other = p.get("package") or hdi[p["mpn"]]
            a = other["body"][::-1] if p["rot"] % 180 else other["body"]
            b = size[::-1] if site["rot"] % 180 else size
            pad = sum(g["court"] + g.get("tolerance", 0) for g in (other, footprint))
            pose = dict(angle=p["rot"], face="B" if p["bottom"] else "T", at_um=p["at"])
            center, _ = absolute(pose, other.get("body_offset", [0, 0]), other["body"])
            gap = max(
                abs(x - y) - (w + h) / 2 - pad
                for x, y, w, h in zip(center, site["at"], a, b, strict=True)
            )
            return gap, p["id"]

        gap, ref = min(
            axis_margin(p)
            for p in d["board"]["parts"]
            if p["id"] != site["id"] and p["bottom"] == site["bottom"]
        )
        return dict(neighbor=ref, axis_margin_um=gap, tolerance_um=footprint["tolerance"])

    expansion = max(
        (m - s) / 2
        for land in pkg["lands"].values()
        for m, s in zip(land["mask"], land["size"], strict=True)
    )
    paste = all(
        land["paste"] == land["size"] and not land.get("paste_offsets") for land in pkg["lands"].values()
    )
    return dict(
        ref=site["id"],
        mpn=mpn,
        package_sha256=stamp(pkg),
        document_sha256=record["source_sha256"],
        revision_index_sha256=sha(lib / "revisions.json"),
        locator=record["locator"],
        installed_revision=rev if inline is not None else None,
        comparison_revision=rev,
        identical_pad_sites=True,
        installed_envelope_um=seen,
        required_envelope_um=need_um,
        envelope_delta_um=[a - b for a, b in zip(seen, need_um, strict=True)],
        installed_courtyard=nearest(pkg),
        revised_courtyard=nearest(candidate),
        revised_package_sha256=stamp(candidate),
        revised_sensitivity_margin_um=record["mask_max_um"]
        - margin
        - policy["registration"]
        - policy["etch"],
        nsmd_um=expansion,
        sensitivity_margin_um=record["mask_max_um"]
        - expansion
        - policy["registration"]
        - policy["etch"],
        nominal_paste_um=[
            list(dim) for dim in sorted({tuple(land["paste"]) for land in pkg["lands"].values()})
        ],
        paste_matches_example=paste,
        stencil_example_um=record["stencil_example_um"],
        status="UNKNOWN",
        scope="Same-face axis-aligned body and courtyard comparison only. No new layout. Stencil thickness, corner radius, tall parts and registration remain unqualified.",
    )


def clocks(src, items, spec):
    bom = src["schematic"]["bom"]

    def component(ref):
        return items[bom[ref]]["parameters"]

    c = src["review"]["clocks"]
    hse = component("XH")
    ppm = hse["stability_ppm"] * 1e-6
    pll = c["pll"]
    vco = hse["frequency_hz"] * pll["n"] / pll["m"]
    sys = vco / pll["p"]
    can = c["can"]
    adc = sys / 2 / 4
    rate = adc / (480 + 12) / spec["channels"]
    assumptions = src["review"]["adc"]["assumptions"]
    need(
        c["hse_bypass_hz"] == hse["frequency_hz"]
        and c["sys_hz"] == sys
        and sys / 4 == c["apb1_hz"]
        and sys / 2 == c["apb2_hz"]
        and c["usb_hz"] == vco / pll["q"] == 48e6
        and can["nominal_bps"] == sys / 4 / can["prescaler"] / (1 + can["bs1"] + can["bs2"])
        and isclose(src["adc"]["nominal_max_sps_per_channel"], rate)
        and isclose(assumptions["slow_sps_per_channel"], rate * (1 - ppm))
        and rate * (1 - ppm) >= spec["sps"]
        and all(
            isclose(value, nominal * factor)
            for arr, nominal in (
                (can["oscillator_sensitivity_bps"], can["nominal_bps"]),
                (c["usb_frequency_only_hz"], c["usb_hz"]),
                (c["adc_frequency_only_hz"], adc),
            )
            for value, factor in zip(arr, (1 - ppm, 1 + ppm), strict=True)
        ),
        "controller clock or sampling evidence",
    )
    return dict(
        slow_sps_per_channel=rate * (1 - ppm),
        adc_fast_hz=adc * (1 + ppm),
        adc_fast_outside_18mhz_characterization=adc * (1 + ppm) > 18e6,
    )


def audit(pkg, mutate=True, root=Path(".")):
    from peer_061 import operating_row, ratings

    pkg, root = Path(pkg), Path(root)
    idx, d, src, review = [read(pkg / (f + ".json")) for f in ("receipt", "design", "source", "review")]
    need(
        inventory(pkg) == idx["entries"]
        and revision(idx["entries"]) == idx["revision"]
        and read(pkg / "request.json") == idx["execution"]["brief"],
        "package manifest",
    )
    proof, _ = origin(root, idx, src, d, review, idx["execution"], False)
    book, items, oracle, hdi = catalog(root, src)

    def run(design):
        return parts.circuit(design, book, items, oracle, hdi)

    logic = run(src)
    terms = pins(d, src, review, hdi)
    leads = mounted_leads(pkg, d, root)
    power = src["review"]["power"]
    m14 = bypass(resolved(d, root), items, terms, power, leads)
    spec = idx["design_spec"]
    screen = parts.screens(src) | clocks(src, items, spec)
    # Compare the firmware-independent DC divider and an independent signed
    # enumeration to the solver's conservative sum of absolute excursions.
    top, bottom = 1000.0, 49900.0
    lo, hi = (1 - 0.001) * (1 - 25e-6 * 55), (1 + 0.001) * (1 + 25e-6 * 55)
    low = bottom * lo / (top * hi + 100 + bottom * lo)
    high = bottom * hi / (top * lo + bottom * hi)
    ratio = bottom / (top + bottom)
    z = 1 / (1 / (top * hi + 100) + 1 / (bottom * hi))
    assumptions = src["review"]["adc"]["assumptions"]
    ref = assumptions["reference_fraction"]
    full = spec["input_v"][1]
    mcu = items[parts.MCU]["limits"]
    leak = mcu["io_leakage_ua"] * 1e-6 * z
    lsb = mcu["adc_18mhz_tue_lsb"] * full * (1 + ref) / 2 ** spec["adc_bits"]
    bound = (max(1 - low / ratio, high / ratio - 1) + ref + (leak + lsb) / (full * ratio)) / (1 - ref)
    adc = src["adc"]
    need(
        adc == src["review"]["adc"]["summary"]
        and adc["required"] == spec["adc_error"]
        and isclose(adc["raw_nominal_error_fraction"], screen["raw_nominal_fraction"])
        and adc["raw_nominal_ok"] is screen["raw_target_met"]
        and adc["conditional_ok"] is screen["scaled_conditional_only"]
        and isclose(adc["scaled_error_fraction"], bound)
        and isclose(adc["headroom_v"], full * (1 - ref - high) - leak)
        and screen["scaled_fraction"] <= adc["scaled_error_fraction"] <= spec["adc_error"]
        and assumptions["max_source_ohm"] == 100
        and assumptions["temperature_delta_k"] == 55
        and assumptions["tue_lsb"] == mcu["adc_18mhz_tue_lsb"]
        and isclose(assumptions["max_thevenin_ohm"], z)
        and isclose(assumptions["leakage_a"], mcu["io_leakage_ua"] * 1e-6)
        and assumptions["default_source"] is True,
        "lost raw error or conditional envelope",
    )
    app = application(d, items, spec)
    can_land = can_footprint(root, d, items, hdi)
    app["components"][can_land["ref"]]["assembly"] = can_land
    ratings(app, d["schematic"]["bom"])
    binding = dict(
        board=d["key"],
        routes_sha256=stamp(d["routes"]),
        revision=idx["revision"],
        receipt=sha(pkg / "receipt.json"),
    )
    app["binding"] = binding
    can = src["review"]["clocks"]["can"]
    need(
        can["max_nominal_bps"] == items["TCAN332DR"]["limits"]["max_bps"]
        and can["nominal_bps"] == spec["can_bps"]
        and isclose(can["oscillator_sensitivity_bps"][1], spec["can_bps"] * (1.0 + 20e-6)),
        "CAN frequency sensitivity",
    )
    conversion = operating_row(
        ["Divider scale, acquisition, reference sequencing and temperature"],
        {"scaled_fraction": spec["adc_error"] - screen["scaled_fraction"]},
        {"uncorrected_full_scale_fraction": spec["adc_error"] - screen["raw_nominal_fraction"]},
    )
    timing = operating_row(
        ["RMII loading and skew, Ethernet launch, CAN physical peer timing"],
        {
            "can_high_corner_bps": can["max_nominal_bps"] - can["oscillator_sensitivity_bps"][1],
            "rmii_zero_skew_hold_ns": screen["rmii_no_skew_rx_hold_ns"],
        },
    )
    symbols = drawings(d, read(pkg / "schematic.json"), items, root)
    m14["core_bulk_low_uf"] = logic["vddcr_low_tolerance_only_uf"]
    m14["core_bulk_below_nominal"] = m14["core_bulk_low_uf"] < 1
    supply = operating_row(
        ["VDDCR effective capacitance, ESR and pin voltage under transient load"],
        {"core_bulk_tolerance_uf": m14["core_bulk_low_uf"] - 1},
    )
    result = dict(
        **binding,
        erc=True,
        logic=logic,
        application=app,
        m14=m14,
        symbols=symbols,
        evidence=proof,
        status="FAIL" if app["failed"] else "PASS",
        qualified=False,
        measured=False,
        operating=dict(M06=conversion, M07=timing, M08=supply),
        estimate=screen,
        limits="ERC is terminal and connectivity review only. No physical, power, manufacturing or protocol approval.",
    )
    if mutate:
        minimal = {k: src[k] for k in ("schematic", "request", "solution")}
        result["rejected"] = parts.book_tests(book, oracle) + parts.net_tests(minimal, run)
        materialized = resolved(d, root)
        for prop in ("open_rail", "open_return", "omitted_probe", "barrel_on_bypass"):
            attack = deepcopy(materialized)
            if prop == "omitted_probe":
                attack["contacts"].pop()
                need(rejects(lambda: bypass(attack, items, terms, power, leads)) == "electrical supply domain",
                     "missing power contact not detected")
            else:
                rail = attack["board"]["ground"] if prop == "open_return" else "CORE12"
                net = next(r for r in attack["routes"] if r["net"] == rail)
                if prop == "barrel_on_bypass":
                    hole = deepcopy(net["vias"][0])
                    hole["at"] = terms["UPHY.6"]["at_um"]
                    net["vias"].append(hole)
                else:
                    net["lines"] = []
                    net["vias"] = []
                reduced = bypass(attack, items, terms, power, leads)
                need(reduced["status"] == "UNKNOWN", "unresolved rail marked as pass")
                if prop == "barrel_on_bypass":
                    need(reduced["core_470pf_top_avoiding_vias_um"] is None, "missed bypass barrel")
                else:
                    need(reduced["coverage"]["unresolved"], "missed power interruption")
            result["rejected"].append(prop)
        for label, ref, path in (
            ("unsigned_can_mask", "UC", ("lands", "1", "mask", 0)),
            ("short_shunt_header", "JTERM", ("height",)),
        ):
            bad = deepcopy(d)
            slot = next(p["package"] for p in bad["board"]["parts"] if p["id"] == ref)
            for k in path[:-1]:
                slot = slot[k]
            slot[path[-1]] -= 1
            expected = "unregistered CAN package revision" if ref == "UC" else "termination body " + ref
            need(rejects(lambda: can_footprint(root, bad, items, hdi)) == expected,
                 "wrong CAN assembly diagnostic")
            result["rejected"].append(label)
        for face in (1, len(d["board"]["copper"])):
            sample = next((k for k, t in terms.items() if t["layer"] == face), None)
            if sample is None:
                continue
            rows = src["initial"]["solution"]["pins"]
            for field in ("at", "mask", "paste"):
                changed = [deepcopy(row) if row["id"] == sample else row for row in rows]
                hit = next(row for row in changed if row["id"] == sample)
                (hit if field == "at" else hit["land"])[field][0] += 1
                bad = src | dict(initial={"solution": {"pins": changed}})
                reason = rejects(lambda: pins(d, bad, review, hdi))
                need(reason == ("solved pin " if field == "at" else "oriented land ") + sample,
                     "wrong face diagnostic")
                result["rejected"].append(f"face_{face}_{field}")
        for field in (
            "sys_hz",
            "usb_hz",
            "apb1_hz",
            "apb2_hz",
            "hse_bypass_hz",
            "adc_frequency_only_hz",
        ):
            bad = src["review"]["clocks"] | {field: [1, 2] if field == "adc_frequency_only_hz" else 0}
            rejects(lambda: clocks(src | {"review": src["review"] | dict(clocks=bad)}, items, spec))
            result["rejected"].append("stale_" + field)
    return result
