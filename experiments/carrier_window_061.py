"""Top-side ML23 assembly, SMD and declared round leads (all distances um)."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
from itertools import combinations
from math import ceil, dist, hypot, ulp, isclose, radians, tan
from pathlib import Path

import shapely as sh
import readback_034 as rb
from carrier_physical_061 import check, flash, document, canonical, extensions


def public_common(package=None):
    # The caller can supply a component root, never a replacement contract.
    from common_024 import __file__ as base

    contract = Path(base).resolve().parents[1] / "examples/acceptance/public.json"
    public = document(contract)
    common = public["common"]
    if package is None:
        return common
    from cold_052 import request, execution_matches

    raw = document(Path(package) / "request.json")
    index = document(Path(package) / "receipt.json")
    execution = index["execution"]
    if execution.get("op") == "hardware_project":
        brief = raw.get("brief", raw)
        rows = [r for r in public["projects"] if "process" in r and r["requirement"] == brief.get("text")]
        check(len(rows) <= 1, "E_COMMON")
        if rows:
            expected = request(rows[0]["id"], public)
            check(canonical(expected["brief"]) == canonical(brief)
                  and execution_matches(index, expected), "E_COMMON")
            common = expected["common"]
    # Historical hardware_brief reviews carry no proof of per-project overrides.
    for source in (raw, execution):
        check("common" not in source or canonical(source["common"]) == canonical(common), "E_COMMON")
    return common


def selected_lands(path, cards, selection):
    """Bind the selected, pin-preserving land and stencil revision to its base book."""
    doc = rb.reference(path)
    check(
        doc["schema"] == "BookLands/1"
        and doc["units"] == "um"
        and doc["base_sha256"] == rb.sha(path.with_name("parts.json").read_bytes())
        and selection["sha256"] == rb.sha(path.read_bytes())
        and set(selection) == {"sha256", "versions"},
        "E_LAND_INDEX",
    )
    check(
        set(doc) == {"schema", "units", "base_sha256", "parts"}
        and doc["parts"].keys() & cards.keys() == selection["versions"].keys(),
        "E_LAND_APPLY",
    )
    for mpn, version in selection["versions"].items():
        row = doc["parts"].get(mpn, {})
        check(
            version and row.get("version") == version and mpn in cards, "E_LAND_VERSION"
        )
        card = cards[mpn]
        n = len(card["pins"])
        check(
            set(row)
            == {
                "version",
                "source",
                "locator",
                "source_sha256",
                "pads_um",
                "paste_um",
                "mask_clearance_um",
                "scope",
            }
            and n == len(card["pads_um"]) == len(row["pads_um"]) == len(row["paste_um"])
            and all(
                len(p) == 4
                and len(w) == 2
                and all(type(x) is int for x in p + w)
                and all(
                    0 < u <= v and not u % 2 and not v % 2
                    for u, v in zip(w, p[2:], strict=True)
                )
                for p, w in zip(row["pads_um"], row["paste_um"], strict=True)
            )
            and type(row["mask_clearance_um"]) is int
            and card.get("mask_clearance_um", 0)
            <= row["mask_clearance_um"]
            <= card.get("mask_clearance_max_um", 500)
            and row["source"].startswith("https://")
            and row["locator"]
            and row["scope"]
            and len(bytes.fromhex(row["source_sha256"])) == 32
            and not any(card.get(k) for k in ("ep", "composite", "npth_um", "pth_um")),
            "E_LAND_CARD",
            mpn,
        )
        for old, new in zip(card["pads_um"], row["pads_um"], strict=True):
            axis = int(old[2] < old[3])
            check(
                (old[2] - old[3]) * (new[2] - new[3]) > 0
                and old[1 - axis] == new[1 - axis]
                and old[axis] * new[axis] > 0
                and 2 * abs(old[axis] - new[axis]) < old[axis + 2],
                "E_LAND_PIN",
                mpn,
            )
        cards[mpn] = dict(
            card,
            pads_um=row["pads_um"],
            mask_clearance_um=row["mask_clearance_um"],
            land_revision=version,
            paste_um=row["paste_um"],
        )


def grid_records(library, source):
    """Translate the signed ball map, keeping pad numbers, mask and stencil independent."""
    book = rb.reference(library / "bga/parts.json")
    m = book["interfaces"]["mcu"]
    pkg = m["package"]
    land = pkg["lands"]["ball"]
    pins, functions, roles, pads = [], [], [], []
    diameter = land["size"][0]
    opening = land["mask"][0]
    check(
        pkg["kind"] == "BGA" and pkg["source"]["ref"]
        and source["selected"]["mpn"] == m["mpn"]
        and source["selected"]["pitch_um"] == m["pitch_um"]
        and source["selected"]["balls"] == len(pkg["sites"]) == m["ball_count"]
        and not land["rect"] and not land["smd"]
        and land["size"] == land["paste"] == [diameter] * 2
        and land["mask"] == [opening] * 2
        and opening > diameter > 0 and not (opening - diameter) % 2,
        "E_BALL_CARD",
    )
    for pin, name, role, xy, code in pkg["sites"]:
        check(code == "ball" and m["balls"][pin]["name"] == name
              and m["balls"][pin]["role"] == role, "E_BALL_NAME", pin)
        pins.append(pin)
        functions.append(name)
        roles.append({"power":"power_in", "source":"source(internal)"}.get(role, role))
        pads.append([*xy, diameter, diameter])
    check(len(set(pins)) == len(pins) and set(pins) == m["balls"].keys()
          and "A1" in pins, "E_BALL_COUNT")
    records = dict(book["parts"])
    check(m["mpn"] not in records, "E_BALL_DUPLICATE")
    records[m["mpn"]] = dict(
        package=pkg["kind"], source=pkg["source"], body_um=pkg["body"], height_um=pkg["height"],
        npth_um=[], origin="center", body_basis="maximum", height_basis="maximum", pins=pins,
        functions=functions, roles=roles, pads_um=pads, mask_clearance_um=(opening - diameter) // 2,
        mask_clearance_max_um=(opening - diameter) // 2,
    )
    return records


def records_for(required, root, source):
    """Use one library tree. Do not fall back to a process-global current directory."""
    library = Path(root) / "library"
    if source.get("selected", {}).get("balls") is not None:
        return grid_records(library, source)
    knowledge = source.get("selection", {}).get("knowledge")
    selected = source.get("adc_mpn")
    books = {"usb_parts", "can485", "analog", "thermal_parts", "ddr", "precision"}
    expected, slug, evidence = {}, None, None
    if knowledge is not None:
        index = library / "analog/converters.json"
        registry = rb.reference(index)
        check(
            registry["schema"] == "ConverterSources/1"
            and knowledge["version"] == registry["version"]
            and knowledge["index_sha256"] == rb.sha(index.read_bytes())
            and selected in required,
            "E_CATALOG",
        )
        expected["analog"] = knowledge["base_sha256"]
        options = rb.unique([(x["mpn"], x) for x in registry["alternatives"]])
        if selected in options:
            item = options[selected]
            slug = item["book"]
            check(
                isinstance(slug, str)
                and slug not in expected
                and slug.isascii()
                and 0 < len(slug) <= 64
                and all(x.isalnum() or x == "_" for x in slug),
                "E_BOOK_NAME",
            )
            evidence = knowledge["sources"][selected]
            check(
                all(
                    evidence[k] == item[k]
                    for k in ("version", "book", "schema", "package")
                ),
                "E_CATALOG",
            )
            expected[slug] = evidence["parts_sha256"]
        else:
            slug = "analog"
    records, origins = {}, {}
    for name in sorted(books | expected.keys()):
        path = library / name / "parts.json"
        if name not in expected and not path.is_file():
            continue
        book = rb.reference(path)
        if name in expected:
            check(rb.sha(path.read_bytes()) == expected[name], "E_BOOK_BIND", name)
        if name == slug:
            check(
                book["interfaces"]["adc"]["mpn"] == selected
                and selected in book["parts"],
                "E_SELECTED_PART",
            )
            if evidence is not None:
                card = book["parts"][selected]
                check(
                    evidence["schema"] == book["schema"]
                    and all(
                        evidence[k] == card[k]
                        for k in ("source", "source_sha256", "locator", "package")
                    ),
                    "E_PART_EVIDENCE",
                )
        # A converter-only import cannot supply unrelated board materials.
        allowed = required if name in books else {selected}
        for k in allowed & book["parts"].keys():
            record = book["parts"][k]
            check(records.setdefault(k, record) == record, "E_RECORD_CONFLICT", k)
            origins.setdefault(k, set()).add(path.parent)
    if "book_lands" in source:
        selection = source["book_lands"]
        versions = selection["versions"]
        check(
            isinstance(versions, dict) and versions and versions.keys() <= required,
            "E_LAND_SELECTION",
        )
        owners = set().union(*(origins.get(k, set()) for k in versions))
        check(len(owners) == 1 and versions.keys() <= records.keys(), "E_LAND_OWNER")
        selected_lands(owners.pop() / "lands.json", records, selection)
    return records


def power_records(required, root, source):
    """Project verified component drawings into the shared carrier representation."""
    from buck_erc import cards, lands
    from process_window_052 import project_drill

    pool = cards(root)
    electrical = source["electrical"]
    check(electrical["book_sha256"] == pool["book_sha256"]
          and required <= pool["devices"].keys(), "E_BOOK_BIND")
    choice = source.get("book_lands")
    check(choice, "E_LAND_BIND")
    check(set(choice) == {"versions", "sha256"}
          and choice["sha256"] == pool["land_sha256"], "E_LAND_INDEX")
    versions = choice["versions"]
    check(set(versions) == required.intersection(pool["pads"]), "E_LAND_SELECTION")
    records = {}
    for mpn in sorted(required):
        part = pool["devices"][mpn]
        rev = lands(mpn, pool)
        check(versions.get(mpn) == rev["version"], "E_LAND_VERSION")
        sig = pool["hashes"][mpn]
        tag = (f"catalog:{mpn} SHA256 {sig}" if rev["pth"] else
               f"power/devices/{mpn}.json sha256={sig}")
        records[mpn] = dict(
            source=tag, package=part["package"], origin="center", body_um=rev["body"],
            height_um=rev["height"], body_basis="envelope", height_basis="envelope",
            pins=[str(p["number"]) for p in part["pins"]],
            functions=[p["name"] for p in part["pins"]],
            roles=[p["role"] for p in part["pins"]],
            pads_um=rev["sites"], paste_um=rev["paste"], pth_um=rev["pth"],
            mask_clearance_um=rev["mask"], land_revision=rev["version"],
            route_keepout_um=part.get("route_keepout_um"),
        )
    name = pool["book"]["headers"]["power"]
    header, card = source["header_design"], records[name]
    bore = card["pth_um"]
    nominal = [*bore[:2], card["pads_um"][0][2]]
    annulus = header["annulus"]
    check(header["mpn"] == name and header["pth_um"] == bore
          and header["positive"] == [1, 3] and header["return"] == [2, 4]
          and header["fit_verified"] is False and annulus["edge_loss_um"] == 15
          and project_drill({"through_um": nominal}, {"drill_design": annulus}) == nominal,
          "E_HEADER_DRILL")
    return records, pool


def supply_terminals(bom, pins, pool, ground):
    """Follow each verified SW pin through its output inductor to the feedback tap."""
    parts, book = pool["devices"], pool["book"]
    controls, inductors, resistors, ports = [], [], [], []
    for ref, mpn in bom.items():
        dev = parts[mpn]
        nets = [pins[f"{ref}.{p['number']}"] for p in dev["pins"]]
        if mpn == book["regulator"]:
            controls.append(dict(zip((t["name"] for t in dev["pins"]), nets)))
        elif mpn == book["headers"]["power"]:
            check(nets == [nets[0], ground, nets[0], ground], "E_RAIL_POLARITY", ref)
            ports.append(nets[0])
        elif "l_h" in dev["parameters"]:
            inductors.append(nets)
        elif "r_ohm" in dev["parameters"]:
            resistors.append(set(nets))
    check(controls and len(controls) == len(inductors), "E_RAIL_COUNT")
    vin, outputs = controls[0]["VIN"], []
    for c in controls:
        paths = [a for a in inductors if c["SW"] in a]
        check(len(paths) == 1 and len(set(paths[0])) == 2 and c["GND"] == ground
              and c["VIN"] == vin, "E_RAIL_INDUCTOR")
        out, = set(paths[0]) - {c["SW"]}
        check({out, c["FB"]} in resistors and {ground, c["FB"]} in resistors,
              "E_RAIL_FEEDBACK")
        outputs.append(out)
    targets = {vin, ground, *outputs}
    check(len(targets) == len(outputs) + 2 and Counter(ports) == Counter([vin, *outputs])
          and not any({c["SW"], c["FB"]} & targets for c in controls), "E_RAIL_TERMINALS")
    return targets


def phase_records(required, root, source):
    from phase_erc import catalog, stencil_cards
    pool = stencil_cards(root, catalog(Path(root)), source)
    check(source["supply"]["book_sha256"] == pool["hashes"]["phase_control/buck"]
          and source["supply"]["sources"] == pool["sources"], "E_BOOK_BIND")
    cards = {}
    for name in required:
        row = dict(pool["cards"][name])
        row.setdefault("pins", [str(i+1) for i in range(len(row["functions"]))])
        row.setdefault("mask_clearance_um", row.get("mask_clearance_min_um", 30))
        row.setdefault("body_basis", "unspecified")
        row.setdefault("height_basis", "unspecified")
        if name in pool["devices"]:
            row["route_keepout_um"] = pool["devices"][name].get("route_keepout_um")
        if holes := row.get("pth_um"):
            check(len(holes) == len(row["pins"]) and all(h == holes[0] for h in holes),
                  "E_SCOPE_MIXED_LEADS", name)
            row["pth_um"] = holes[0]
            interface = pool["primary"]["interfaces"]
            if name == interface["terminals"]["three"]:
                row["output_sensor"] = interface["sensor"]["mpn"]
        cards[name] = row
    return cards


def package_data(d, geometry, root=".", source=None):
    partlist = d["board"]["parts"]
    legacy = rb.reference(Path(root) / "library/hdi/parts23.json")
    required = set(d["schematic"]["bom"].values())
    power = None
    phase = (source or {}).get("mode") == "phase_bridge"
    if phase:
        records = phase_records(required, root, source)
    elif (source or {}).get("mode") == "standalone_buck":
        records, power = power_records(required, root, source)
    else:
        records = records_for(required, root, source or {})
    check(
        required <= records.keys(),
        "E_SCOPE_UNKNOWN_PARTS",
        sorted(required - records.keys()),
    )
    positions = {p["id"]: (*p["at"], 1, p["rot"]) for p in partlist}
    check(all(not p["bottom"] for p in partlist), "E_SCOPE_BOTTOM")
    previous = {p["mpn"]: legacy[p["mpn"]] for p in partlist if not p.get("package")}
    pads, bodies, rails, headers, nominal = rb.model(
        d["schematic"], d["board"], positions, records, previous
    )
    gaps = []
    drawings = {}
    shaped = {}
    masks = {}
    stencil = {}
    tsm = {}
    lead_specs, mask_flashes = {}, {}
    spans = {}
    for p in partlist:
        ref, mpn = p["id"], p["mpn"]
        card = records[mpn]
        pkg = p.get("package") or legacy[mpn]
        if phase:
            check(pkg["source"]["ref"] == card["source"] and not pkg["source"].get("footprint_revision")
                  and set(pkg["lands"]) == set(card["pins"]), "E_PHASE_LAND", ref)
        if (
            pkg["body"] != card["body_um"]
            or pkg["height"] != card["height_um"]
            or pkg["kind"] != card["package"]
        ):
            gaps.append(
                dict(
                    ref=ref,
                    mpn=mpn,
                    actual=[pkg["kind"], pkg["body"], pkg["height"]],
                    card=[card["package"], card["body_um"], card["height_um"]],
                )
            )
        selected = card.get("land_revision")
        check(
            selected == pkg.get("source", {}).get("land_revision")
            and (
                not selected
                or (
                    mpn not in legacy
                    and pkg["source"]["ref"] == card["source"]
                    and not pkg["source"].get("footprint_revision")
                )
            ),
            "E_LAND_BIND",
            ref,
        )
        if selected:
            drawings[ref] = dict(
                mpn=mpn, revision=selected, pin_count=len(card["pins"])
            )
        need_header = card["package"] == "TSM-SV"
        lead = card.get("pth_um")
        if lead:
            tsm[ref] = {}
            if phase:
                spec = card["parameters"]
                check(spec["pitch_um"] > 0 and spec["pin_length_um"] > 0
                      and spec["pin_section_um"][0] == spec["pin_section_um"][1] > 0
                      and all(y == row == 0 and z - x == spec["pitch_um"]
                              for (x,y,*_), (z,row,*_) in zip(card["pads_um"],card["pads_um"][1:])),
                      "E_SCOPE_LEAD_SHAPE", ref)
                lead_specs[ref] = dict(spec, output_sensor=card.get("output_sensor"))
        if need_header:
            pitch = card["parameters"]["pitch_um"]
            check(
                pitch == 2540 and card.get("land_sha256") and card.get("land_source"),
                "E_PITCH",
                ref,
            )
            tsm[ref] = {}
        check(
            0 <= pkg["court"] <= 5000 and 0 <= pkg["tolerance"] <= 3000, "E_COURT", ref
        )
        spans[ref] = pkg["court"] + pkg["tolerance"]
        check(not any(pkg.get("body_offset") or []), "E_SCOPE_BODY_OFFSET", ref)
        check(set(p["bind"]) <= {row[0] for row in pkg["sites"]}, "E_UNUSED_BIND", ref)
        if p.get("package"):
            check(
                [(row[0], row[1]) for row in pkg["sites"]]
                == list(zip(card["pins"], card["functions"], strict=True)),
                "E_SITE_FUNCTION",
                ref,
            )
        for pin, name, role, xy, land_id in pkg["sites"]:
            key = ref + "." + pin
            layer, at, w, h, net = geometry["pins"][key]
            check(
                net.startswith("!")
                == (role in ("unused", "missing", "nc", "dnu", "reserved"))
                == (pin not in p["bind"]),
                "E_ROLE_CONNECTION",
                key,
            )
            level, center, width, height, m, windows, owner = pads[key]
            check(
                (level, center, width, height, owner) == (layer, at, w, h, net),
                "E_CARD_LAND",
                key,
            )
            land = pkg["lands"][land_id]
            if phase:
                check(land_id == pin and xy == card["pads_um"][int(pin)-1][:2]
                      and land.get("pth_um") == lead and not land.get("chamfer_um")
                      and (land["rect"] is (not lead)), "E_PHASE_SITE", key)
            check(not land.get("smd"), "E_SCOPE_MASK_DEFINED", key)
            ext = {a - b for a, b in zip(land["mask"], land["size"], strict=True)}
            check(len(ext) == 1, "E_MASK_SHAPE", key)
            delta = ext.pop()
            check(delta in (2 * m, 100) and delta >= 2 * m, "E_MASK_EXPANSION", key)
            if card.get("mask_clearance_max_um") is not None:
                check(delta <= 2 * card["mask_clearance_max_um"], "E_MASK_MAX", key)
            if selected:
                check(
                    land_id == pin
                    and xy == card["pads_um"][int(pin) - 1][:2]
                    and not any(
                        land.get(f)
                        for f in ("chamfer_um", "extra_copper_um", "vip_um", "pth_um")
                    ),
                    "E_LAND_SITE",
                    key,
                )
                expected = card["paste_um"][int(pin) - 1]
                check(
                    delta == 2 * m and land["paste"] == expected, "E_LAND_WINDOW", key
                )
                windows = [rb.pose(positions[ref], *xy, *expected)]
            m = delta // 2
            if lead:
                check(geometry.get("leads", {}).get(at) == key
                      and w == h and not land["rect"] and land["pth_um"] == lead
                      and land["paste"] == [0, 0] and land["paste_offsets"] == [],
                      "E_LEAD_LAND", key)
                pads[key] = layer, at, w, h, m, [], net
                tsm[ref][key] = at
                masks[key] = flash(at, w + 2 * m)
                stencil[key] = []
                continue
            if card["package"] == "BGA":
                check(pkg["source"] == card["source"] and land_id == "ball"
                      and w == h and not land["rect"] and land["size"] == land["paste"] == [w, w]
                      and not any(land.get(k) for k in ("chamfer_um", "paste_windows_um",
                              "paste_offsets", "extra_copper_um", "vip_um", "pth_um")),
                      "E_BALL_SHAPE", key)
                pads[key] = layer, at, w, h, m, windows, net
                masks[key] = flash(at, w + 2*m)
                stencil[key] = [flash(at, w)]
                shaped[key] = flash(at, w)
                continue
            special = card.get("composite", {}).get(pin, {})
            check(land.get("extra_copper_um", []) == special.get("extra_copper_um", []),
                  "E_EXTENSION_BIND", key)
            if special:
                check(not special.get("extra_copper_um") or phase, "E_SCOPE_EXTRA")
                x, y = card["pads_um"][int(pin) - 1][:2]
                windows = [
                    rb.pose(positions[ref], x + i, y + j, r, s)
                    for i, j, r, s in special["paste_windows_um"]
                ]
                check(
                    land["paste"] == [0, 0]
                    and land["paste_windows_um"] == special["paste_windows_um"]
                    and not land.get("paste_offsets"),
                    "E_EP",
                    key,
                )
            elif not card.get("ep"):
                check(
                    not land.get("paste_windows_um")
                    and not land.get("paste_offsets")
                    and windows == [rb.pose(positions[ref], *xy, *land["paste"])],
                    "E_WINDOW",
                    key,
                )
            pads[key] = (layer, at, w, h, m, windows, net)
            masks[key] = flash(at, w + 2 * m, h + 2 * m)
            if extras := extensions(positions[ref], xy, land):
                def region(cmds):
                    poly = sh.union_all([rb.geometry(c) for c in cmds])
                    check(poly.geom_type == "Polygon" and not poly.interiors, "E_EXTENSION_SHAPE", key)
                    return (True, tuple(poly.exterior.coords), 0, 0, at, None)

                shaped[key] = region([flash(at, w, h), *extras])
                mask_flashes[key] = [masks[key], *[flash(c[4], c[2]+2*m, c[3]+2*m) for c in extras]]
                masks[key] = region(mask_flashes[key])
            stencil[key] = [flash(c, r, s) for c, r, s in windows]
            if need_header:
                index = int(pin)
                x = (len(pkg["sites"]) + 1 - 2 * index) * pitch // 2
                check(
                    xy[0] == x and name == card["functions"][index - 1],
                    "E_POST_PIN",
                    key,
                )
                tsm[ref][key] = rb.pose(positions[ref], x, 0)[0]
    if power:
        from buck_erc import circuit
        pins = circuit(d, source["electrical"], power)
        rails.update(supply_terminals(d["schematic"]["bom"], pins, power, d["board"]["ground"]))
    if power or phase:
        for item in partlist:
            space = records[item["mpn"]].get("route_keepout_um")
            if space:
                check(d["board"]["rules"].get("routing_keepout", {}).get(item["id"]) == space,
                      "E_KEEP_OUT_DECLARATION", item["id"])
    return dict(
        leads=geometry.get("leads", {}),
        lead_specs=lead_specs,
        mask_flashes=mask_flashes,
        pads=pads,
        masks=masks,
        stencil=stencil,
        bodies=bodies,
        rails=rails,
        headers=tsm,
        nominal=nominal,
        spans=spans,
        conflicts=gaps,
        drawings=drawings,
        shaped=shaped,
        legacy=previous,
    )


def land_report(p, spec, expansion_limit, web_limit):
    """Margins on the same pad set already matched to mask and stencil films."""
    report = {}
    policy = spec["policy"]
    pressure = policy["registration"] + policy["etch"]
    for ref, proof in p["drawings"].items():
        names = [k for k in p["pads"] if k.split(".")[0] == ref]
        check(len(names) == proof["pin_count"] > 1, "E_WINDOW_COUNT", ref)
        web = min(
            rb.geometry(p["masks"][i]).distance(rb.geometry(p["masks"][j]))
            for i, j in combinations(names, 2)
        )
        apertures = [p["stencil"][k][0] for k in names]
        expansion = min(p["pads"][k][4] for k in names)
        report[ref] = dict(
            **proof,
            mask_min_um=expansion,
            web_um=web,
            opening_margin_um=expansion - expansion_limit,
            bridge_margin_um=web - web_limit,
            mask_low_stress_um=expansion - pressure,
            min_area_ratio_at_127um=min(
                w * h / (2 * (w + h) * 127) for _, _, w, h, *_ in apertures
            ),
            min_area_ratio_at_127um_10um_edge_loss=min(
                (w - 20) * (h - 20) / (2 * (w + h - 40) * 127)
                for _, _, w, h, *_ in apertures
            ),
        )
    return report


def mask_data(d, files, p):
    contacts = rb.unique([(v["net"], v) for v in d["contacts"]])
    b = d["board"]
    n = len(b["copper"])
    policy = rb.read(files["process.json"])["policy"]
    masks = {}
    paste = {}
    marks = []
    for i in (1, n):
        openings = {
            k: (m, p["pads"][k][-1])
            for k, m in p["masks"].items()
            if p["pads"][k][0] == i or k in p.get("leads", {}).values()
        }
        prints = [
            cmd for k, v in p["stencil"].items() for cmd in v if p["pads"][k][0] == i
        ]
        for net, c in contacts.items():
            if c["layer"] == i:
                check(
                    c["opening_um"] == b["rules"].get("probe_opening_um", 560),
                    "E_TP_WINDOW",
                    net,
                )
                openings["TP:" + net] = (flash(c["at"], c["opening_um"]), net)
        for kind, data in (
            ("Mask", [cmd for k, (c, _) in openings.items()
                      for cmd in p.get("mask_flashes", {}).get(k, [c])]),
            ("Paste", prints),
        ):
            regions = any(isinstance(c[1], tuple) for c in data)
            check(
                Counter(rb.signals(files, f"{kind}{i}.gbr", regions=regions))
                == Counter(data),
                "E_" + kind.upper(),
                i,
            )
        masks[i] = openings
        paste[i] = prints
        for k, v in p["stencil"].items():
            if p["pads"][k][0] != i:
                continue
            _, at, w, h, *_ = p["pads"][k]
            pad = rb.geometry(p.get("shaped", {}).get(k, flash(at, w, h)))
            for win in v:
                check(pad.covers(rb.geometry(win)), "E_STENCIL_COVERAGE", k)
                marks.append(win[2] * win[3] / (2 * (win[2] + win[3]) * 125))
    web = min(
        (
            x.distance(z) - r - s
            for items in masks.values()
            for (x, r), (z, s) in combinations(
                [rb.core(c) for c, _ in items.values()], 2
            )
        ),
        default=None,
    )
    clearance = min(
        (
            x.distance(z)
            for items in paste.values()
            for x, z in combinations([rb.geometry(c) for c in items], 2)
        ),
        default=None,
    )
    check(
        web is not None and web >= policy["mask_bridge"] and clearance > 0,
        "E_WINDOW_GAP",
    )
    return (
        masks,
        paste,
        dict(
            mask_dam_um=web,
            paste_gap_um=clearance,
            windows=len(marks),
            area_ratio_at_125um=min(marks),
        ),
    )


def slit_witness(a, b, copper):
    """Find an uncovered shortest join. A tie can span two whole parallel faces."""
    old = sh.shortest_line(rb.geometry(a), rb.geometry(b))
    length = old.difference(copper).length
    if length > 1e-6:
        return old, length
    (g, r), (z, s) = rb.core(a), rb.core(b)
    p, q = sh.shortest_line(g, z).coords
    d = dist(p, q)
    if d <= r + s:
        return None
    nx, ny = (q[0] - p[0]) / d, (q[1] - p[1]) / d

    def face(core, origin):
        # Only the straight facing portion participates. A round cap or a
        # corner can tie at a single point, never along a projected interval.
        return [
            -ny * (x - p[0]) + nx * (y - p[1])
            for x, y in sh.get_coordinates(core)
            if abs(nx * (x - origin[0]) + ny * (y - origin[1])) < 1e-6
        ]

    left, right = face(g, p), face(z, q)
    if len(left) < 2 or len(right) < 2:
        return None
    lo, hi = max(min(left), min(right)), min(max(left), max(right))
    if hi - lo <= 1e-6:
        return None

    def ends(t):
        x, y = p[0] - ny * t, p[1] + nx * t
        return [(x + w * nx, y + w * ny) for w in (r, d - s)]

    strip = sh.Polygon(ends(lo) + ends(hi)[::-1])
    # Subtract the complete same-layer copper union first. No pitch or
    # sampling budget can hide an off-centre opening in this difference.
    for void in sh.get_parts(strip.difference(copper)):
        if void.area <= 0:
            continue
        at = void.representative_point()
        t = -ny * (at.x - p[0]) + nx * (at.y - p[1])
        bridge = sh.LineString(ends(t))
        length = bridge.difference(copper).length
        if length > 1e-6:
            return bridge, length
    return None


def ball_geometry(p, geo):
    """Use exact centreline/radius offsets for the circular pads and drilled holes."""
    pads = p["pads"]
    balls = {k: v for k, v in p["shaped"].items() if v[1] == "round"}
    solids = {
        k: rb.core(p["shaped"].get(k, flash(v[1], v[2], v[3])))
        for k, v in pads.items()
    }
    holes = geo["holes"]
    nearest = {}
    for (a, (x, u)), (b, (y, v)) in combinations(holes.items(), 2):
        same = u == v
        gap = dist(a, b) - (x["tool"] + y["tool"]) / 2
        key = "via_same_net_um" if same else "hole_different_net_um"
        nearest[key] = min(nearest.get(key, gap), gap)
        if not same:
            gap = dist(a, b) - (x["land"] + y["land"]) / 2
            key = "pad_with_hole_different_net_um"
            nearest[key] = min(nearest.get(key, gap), gap)
    for (a, (x, r)), (b, (y, s)) in combinations(solids.items(), 2):
        if pads[a][0] != pads[b][0]:
            continue
        separation = x.distance(y)
        gap = separation - r - s
        nearest["green_pad_spacing_um"] = min(nearest.get("green_pad_spacing_um", gap), gap)
        if pads[a][-1] != pads[b][-1]:
            key = "smd_smd_different_net_um"
            nearest[key] = min(nearest.get(key, gap), gap)
        if a in balls and b in balls and a.split(".")[0] == b.split(".")[0]:
            nearest["bga_gap_min_um"] = min(nearest.get("bga_gap_min_um", gap), gap)
            nearest["bga_pitch_min_um"] = min(nearest.get("bga_pitch_min_um", separation), separation)
    return dict(count=len(balls), bga_pad_min_um=min(c[2] for c in balls.values()), **nearest)


def measure(d, p, geo, masks):
    b = d["board"]
    n = len(b["copper"])
    holes = geo["holes"]
    via_spacing = min(
        (
            dist(a, z) - (x["tool"] + y["tool"]) / 2
            for (a, (x, _)), (z, (y, _)) in combinations(holes.items(), 2)
        ),
        default=None,
    )
    gap = []
    foreign = []
    trace_masks = []
    drill_clear = []
    tent = []
    slits = []
    cavities = []
    dimensions = []
    ball = (ball_geometry(p, geo)
            if any(v[1] == "round" for v in p.get("shaped", {}).values()) else {})
    smd = {(layer, at) for layer, at, *_ in p["pads"].values()} if ball else set()
    min_edge = min(x.distance(geo["outline"].boundary) for x in geo["metal"].values())
    for i, items in geo["items"].items():
        if str(i) in b["planes"]:
            for at, (v, net) in holes.items():
                if net != b["planes"][str(i)]:
                    gap.append(
                        ((v["anti"] - v["land"]) / 2, i, net, b["planes"][str(i)])
                    )
                    drill_clear.append((v["anti"] - v["tool"]) / 2)
        elif i in (1, n):
            board = geo["metal"][i]
            for island in sh.get_parts(board):
                for ring in island.interiors:
                    void = sh.Polygon(ring).difference(board)
                    if not void.is_empty and void.buffer(-63.5).is_empty:
                        cavities.append(
                            dict(layer=i, bounds_um=void.bounds, area_um2=void.area)
                        )
        axes = [rb.core(c) for c, _ in items]
        tree = sh.STRtree([g for g, r in axes])
        bound = max(r for g, r in axes)
        unions = {}
        for j, (g, r) in enumerate(axes):
            c, k = items[j]
            if c[5] is not None:
                dimensions.append(c[2])
            for m in tree.query(
                g,
                predicate="dwithin",
                distance=r + bound + max([2000, *b["rules"]["clearance"].values()]),
            ):
                if j >= m:
                    continue
                z, s = axes[m]
                other, name = items[m]
                clear = g.distance(z) - r - s
                if k != name:
                    gap.append((clear, i, k, name))
                    if ball and (c[5] is None) != (other[5] is None):
                        at = c[4] if c[5] is None else other[4]
                        if (i, at) in smd:
                            key = "smd_trace_um"
                            ball[key] = min(ball.get(key, clear), clear)
                        if at in holes:
                            key = "via_hole_to_trace_um"
                            via = holes[at][0]
                            distance = clear + (via["land"] - via["tool"]) / 2
                            ball[key] = min(ball.get(key, distance), distance)
                    for mark in (c, other):
                        if mark[5] is None and mark[4] in holes:
                            v = holes[mark[4]][0]
                            drill_clear.append(clear + (v["land"] - v["tool"]) / 2)
                elif i in (1, n) and 1e-6 < clear < b["gap"] - 1e-6:
                    if k not in unions:
                        unions[k] = sh.union_all(
                            [rb.geometry(cmd) for cmd, net in items if net == k]
                        )
                    if witness := slit_witness(c, other, unions[k]):
                        bridge, unfilled = witness
                        slits.append(
                            dict(
                                layer=i,
                                net=k,
                                gap_um=clear,
                                open_um=unfilled,
                                points_um=list(bridge.coords),
                            )
                        )
        for label, (opening, net) in masks.get(i, {}).items():
            shape, r = rb.core(opening)
            for at, (via, _) in holes.items():
                if at in geo.get("leads", {}):
                    continue
                tent.append(shape.distance(sh.Point(at)) - r - via["tool"] / 2)
            for m in tree.query(shape, predicate="dwithin", distance=bound + r + 2000):
                if items[m][1] != net:
                    aperture = items[m][0]
                    if ball and aperture[5] is not None:
                        clearance = shape.distance(axes[m][0]) - r - axes[m][1]
                        if clearance <= 2000:
                            trace_masks.append((clearance, i, label, items[m][1], aperture[2]))
                    foreign.append(
                        (
                            shape.distance(axes[m][0]) - r - axes[m][1],
                            i,
                            label,
                            items[m][1],
                        )
                    )
    return dict(
        **({"ball_geometry": ball} if ball else {}),
        # A flash is not a trace. Report the nearest actual drawn line in
        # the 2 mm search window, separately from all foreign conductors.
        **({"mask_to_trace_um": min(trace_masks)} if trace_masks else {}),
        min_trace_um=min(dimensions),
        min_copper_um=min(gap)[0],
        worst_copper=min(gap),
        minimum_net_margin_um=min(
            v
            - max(
                b["rules"]["clearance"].get(k, b["gap"]),
                b["rules"]["clearance"].get(t, b["gap"]),
            )
            for v, i, k, t in gap
        ),
        mask_foreign_clear_um=min(foreign)[0],
        worst_mask=min(foreign),
        hole_gap_um=via_spacing,
        min_tent_clear_um=min(tent),
        drill_foreign_clear_um=min(drill_clear),
        open_slits=slits,
        cavities=cavities,
        min_edge_um=min_edge,
        mask_expansions_um=sorted(
            {x[4] for x in p["pads"].values()}
            | {(c["opening_um"] - c["copper_um"]) / 2 for c in d["contacts"]}
        ),
        min_smd_um=min(min(c[2:4]) for c in p["pads"].values()),
        min_package_gap_um=min(
            x.distance(z) for (_, x), (_, z) in combinations(p["bodies"].values(), 2)
        ),
    )


PRESSURE = dict(
    xy_each_um=50, tool_plus_um=75
)  # carrier/project/drill.rs, not a vendor limit


def drilling(d, candidate, geo, spec, required):
    """Bind the explicit declaration and closest witness. Never infer a policy from a pass."""
    raw = dict(d["fixture"])
    check(canonical(raw) == canonical(candidate["fixture"]), "E_DFT_FIXTURE_BIND")
    declared = "drill_pressure" in raw
    policy = raw.pop("drill_pressure", None)
    fields = {"drill_pressure_audit", "drill_rejections"} & candidate.keys()
    check(
        canonical(raw) == canonical(dict(rb.POLICY, face="both", no_access=[]))
        and (declared or not required)
        and (
            (declared and canonical(policy) == canonical(PRESSURE) and len(fields) == 2)
            or (not declared and not fields)
        ),
        "E_DFT_PRESSURE_POLICY",
    )
    radius = raw["keepout_radius_um"] + raw["position_um"]
    shift = Decimal(2).sqrt() * PRESSURE["xy_each_um"]
    worst, rows, minimum = None, {}, Decimal("Infinity")
    for contact in d["contacts"]:
        net, at, face = contact["net"], contact["at"], contact["layer"]
        for xy, (v, owner) in geo["holes"].items():
            if not v["first"] <= face <= v["last"]:
                continue
            d2 = sum((x - y) ** 2 for x, y in zip(at, xy, strict=True))
            free = Decimal(d2).sqrt() - radius - Decimal(v["tool"]) / 2
            nominal = free - spec["policy"]["registration"]
            pressure = free - shift - Decimal(PRESSURE["tool_plus_um"]) / 2
            margin = min(nominal, pressure)
            if net not in rows or rows[net]["minimum_um"] > float(margin):
                rows[net] = dict(minimum_um=float(margin), hole_at=xy, net=owner)
            if margin < minimum:
                minimum = margin
                worst = dict(
                    net=net,
                    at=at,
                    layer=face,
                    selected=True,
                    hole_at=xy,
                    hole_net=owner,
                    tool_um=v["tool"],
                    distance_squared_um2=d2,
                    nominal_margin_um=float(nominal),
                    pressure_margin_um=float(pressure),
                    clear=margin >= 0,
                )
    check(worst and len(rows) == len(d["contacts"]), "E_DFT_PRESSURE_CONTACTS")
    if declared:
        witness = deepcopy(candidate["drill_pressure_audit"])
        check(
            isinstance(witness, dict) and isinstance(witness.get("worst"), dict),
            "E_DFT_WITNESS",
        )
        expected = dict(
            policy=PRESSURE,
            worst=deepcopy(worst),
            targets=len(candidate["nets"]),
            selected=len(rows),
        )
        for k in ("nominal_margin_um", "pressure_margin_um"):
            value = witness["worst"].pop(k, None)
            check(
                type(value) in (int, float)
                and isclose(expected["worst"].pop(k), value, rel_tol=0, abs_tol=1e-9),
                "E_DFT_MARGIN",
                k,
            )
        check(canonical(witness) == canonical(expected), "E_DFT_WITNESS")
        rejected = candidate["drill_rejections"]
        check(
            type(rejected) is int
            and 0
            <= rejected
            <= candidate["checks"]
            - len(candidate["added"])
            - candidate["cold_rejections"],
            "E_DFT_COUNT",
        )
        check(minimum >= 0, "E_DFT_DRILL_CLEARANCE")
    return dict(d, fixture=raw), dict(
        declared=declared,
        evaluated=PRESSURE,
        worst=worst,
        by_net=rows,
        source="declared" if declared else "sensitivity",
    )


def fixtures(d, geo, p, masks, paste, spec):
    """ML23 tip/standoff model, alongside separate tolerance stress."""
    b = d["board"]
    n = len(b["copper"])
    q = dict(d["fixture"])
    if "drill_pressure" in q:
        check(
            canonical(q.pop("drill_pressure")) == canonical(PRESSURE),
            "E_DFT_PRESSURE_POLICY",
        )
    check(
        canonical(q) == canonical(dict(rb.POLICY, face="both", no_access=[])),
        "E_PROBE_POLICY",
    )
    f = rb.unique([(r["net"], r) for r in d["contacts"]])
    moving = {v["net"]: v["probe"] for v in d["routes"] if v["probe"]}
    targets = set(p["rails"]) | set(b["planes"].values())
    for part in b["parts"]:
        for pin, _, role, *_ in (part.get("package") or {}).get("sites", []):
            if role in ("source", "power", "ground"):
                targets.add(part["bind"][pin])
    check(
        targets == set(f) == set(b["probes"])
        and len(b["probes"]) == len(f)
        and {k: [a["at"], a["layer"]] for k, a in f.items()}
        == spec["fixture"]
        == moving,
        "E_POWER_ACCESS",
    )
    tip = q["position_um"] + q["tip_um"] / 2
    radius = q["keepout_radius_um"] + q["position_um"]
    if geo.get("leads"):
        from fixture_window_052 import WINDOW
        tail = WINDOW["max_tail_um"] * tan(radians(WINDOW["max_sway_deg"]))
    results = {}
    for net, c in f.items():
        a, i = c["at"], c["layer"]
        point = sh.Point(a)
        check(
            i in (1, n)
            and c["contact"] == "probe"
            and c["copper_um"] == 500
            and c["opening_um"] == b["rules"].get("probe_opening_um", 560)
            and masks[i]["TP:" + net] == (flash(a, c["opening_um"]), net),
            "E_CONTACT",
            net,
        )
        check(
            any(
                r["net"] == net
                and any(
                    layer == i and sh.LineString((u, v)).distance(point) <= 1e-8
                    for u, v, layer in r["lines"]
                )
                for r in d["routes"]
            ),
            "E_PROBE_SUPPORT",
            net,
        )
        room = min(
            c["copper_um"] // 2 - spec["policy"]["etch"],
            c["opening_um"] // 2 - spec["policy"]["registration"],
        )
        check(
            c.get("margin_um") == room - q["position_um"] - q["tip_um"] // 2,
            "E_CONTACT_MARGIN",
            net,
        )
        for label, mask_shift, hole_shift, tool_plus, edge_shift, etch in (
            (
                "nominal",
                spec["policy"]["registration"],
                spec["policy"]["registration"],
                0,
                0,
                spec["policy"]["etch"],
            ),
            ("sensitivity", hypot(15, 15), hypot(50, 50), 75, 100, 0),
        ):
            gaps = {
                "copper": c["copper_um"] / 2 - tip - etch,
                "mask": c["opening_um"] / 2 - tip - mask_shift,
                "edge": point.distance(geo["outline"].boundary)
                - q["edge_um"]
                - q["position_um"]
                - edge_shift,
            }
            for name, x in f.items():
                if name != net:
                    # The native fixture enforces 900 um across faces. The
                    # same-face jig is checked with both position tolerances.
                    gaps["pitch/" + name] = dist(a, x["at"]) - (
                        2 * q["position_um"] + q["min_pitch_um"]
                        if x["layer"] == i
                        else 900
                    )
            for name, (layer, shape) in p["bodies"].items():
                if layer == i:
                    gaps["part/" + name] = (
                        point.distance(
                            shape.buffer(p["spans"][name], join_style="mitre")
                        )
                        - radius
                    )
            for name, (item, _) in masks[i].items():
                if name != "TP:" + net:
                    core, r = rb.core(item)
                    gaps["aperture/" + name] = (
                        core.distance(point) - r - radius - mask_shift
                    )
            for j, (at, (h, _)) in enumerate(geo["holes"].items()):
                gaps["tool/" + str(j)] = (
                    dist(a, at) - (h["tool"] + tool_plus) / 2 - hole_shift - radius
                )
                lead = geo.get("leads", {}).get(at)
                if lead and i != p["pads"][lead][0] and label == "sensitivity":
                    gaps["tail/" + lead] = (
                        dist(a, at) - (h["finished"] + 76) / 2 - hole_shift - radius - tail
                    )
            for j, item in enumerate(paste[i]):
                gaps["paste/" + str(j)] = rb.geometry(item).distance(point) - tip - 10
            for j, (layer, center, size, *_) in enumerate(
                b["rules"].get("no_body", [])
            ):
                if layer == i:
                    gaps["forbidden/" + str(j)] = (
                        rb.rect(center, *size).distance(point) - radius
                    )
            results.setdefault(net, dict(at_um=a, layer=i))[label] = dict(
                minimum_um=min(gaps.values()),
                feature=min(gaps, key=gaps.get),
                checks=len(gaps),
            )
    return results


def eight_layer(d, source, root):
    """Reconstruct stock and nominal square-grid drill ranking from the signed catalog."""
    path = Path(root) / "library/laminate/eight_layer.json"
    book = rb.reference(path)
    digest = rb.sha(path.read_bytes())
    limits = book["supplier"]
    b = d["board"]
    pct = limits["board_tolerance_pct"]
    fits = []
    for row in book["choices"]:
        copper, core = row["copper_um"], row["dielectric_um"]
        total, t = sum(copper + core), row["nominal_board_um"]
        check(len(copper) == 8 and len(core) == 7 and copper == copper[::-1]
              and core == core[::-1] and min(copper + core) > 0, "E_STOCK")
        if (100 - pct) * t <= total * 100 <= (100 + pct) * t:
            fits.append((t * (100 + pct) // 100 - total, row))
    check(fits and book["schema"] == "NextPCBLaminateCandidates/1"
          and book["qualified"] is False
          and source.get("stock_provenance") == dict(
              sources=book["sources"], scope=book["scope"], sha256=digest),
          "E_STOCK")
    room, stock = max(reversed(fits), key=lambda r: r[0])
    check(stock == source["laminate"] and stock["vendor"] == "NextPCB"
          and stock["entry"] in book["sources"], "E_STOCK")
    ref = rb.reference(Path(root) / "library/hdi/parts23.json")["ML23"]
    device = rb.reference(Path(root) / "library/bga/parts.json")["interfaces"]["mcu"]
    opening = device["package"]["lands"]["ball"]["mask"][0]
    pitch, dam = device["pitch_um"], ref["mask_bridge"]
    # The controller deck starts with 120 um line/space. Recompute the
    # single-trace corridor using the catalog, not the returned clearance.
    line = max(device["pad_trace_recommended_um"], 120)
    diameter = device["package"]["lands"]["ball"]["size"][0]
    maximum = (pitch - line - diameter) // 2
    allowance = (opening - diameter) / 2 + limits["mask_registration_um"]
    increase = allowance + line * limits["trace_width_tolerance_pct"] / 200 > 120
    gap = max(120, min(maximum, 1000)) if increase else 120
    check((b["line"], b["gap"]) == (line, gap)
          and source.get("escape_window") == dict(
              line_um=line, minimum_gap_um=120, adopted_gap_um=gap,
              single_trace_max_gap_um=maximum, profile="cnc_single"), "E_ESCAPE")
    ring = max(ceil(limits["one_oz_annulus_min_um"]), ref["ring"])
    records, allowed = [], []
    for tool, bore, land in book["through_screen_um"]:
        sizes = [tool, bore, land]
        annulus = (land - tool) / 2 >= ring
        clearance = hypot(pitch / 2, pitch / 2) - (opening + land) / 2 >= dam
        finished = bore >= b["min_finished_um"]
        foreign = hypot(pitch / 2, pitch / 2) - (diameter + land) / 2 >= gap
        records.append(dict(through_um=sizes, annulus=annulus, opening=clearance,
                            foreign_copper=foreign, finished=finished))
        if annulus and clearance and foreign and finished:
            allowed.append(((bore, land - tool), sizes))
    check(allowed and max(reversed(allowed), key=lambda a: a[0])[1] == b["through_um"]
          and canonical(source.get("drill_design")) == canonical(dict(
              through_um=b["through_um"], considered=records, pitch_um=pitch, opening_um=opening,
              dam_um=dam, minimum_ring_um=ring, tolerance_status="unverified",
              nominal_headroom_um=room)), "E_DRILL_DESIGN")
    return dict(sha256=digest, stock=stock, supplier=limits, qualified=False)


def declaration(d, source, root):
    b = d["board"]
    name = source.get("laminate")
    if not name:
        return None
    n = len(b["copper"])
    check(
        name["copper_um"] == b["copper"] and name["dielectric_um"] == b["dielectric"],
        "E_STOCK_BIND",
    )
    if n == 8:
        return eight_layer(d, source, root)
    if n == 2:
        raw = (Path(root) / "library/laminate/two_layer.json").read_bytes()
        check(
            name == rb.read(raw)
            and name["vendor"] == "AISLER"
            and name["finish"] == "ENIG"
            and name["mask"] == "both"
            and name["schema"] == "SurfaceLaminate/1"
            and name["source"]
            and name["rules_source"]
            and source.get("stock_provenance")
            == dict(source=name["source"], scope=name["scope"], sha256=rb.sha(raw)),
            "E_STOCK",
        )
    else:
        raw = (Path(root) / "library/laminate/choices.json").read_bytes()
        chosen = rb.read(raw)
        check(
            name in chosen["choices"]
            and name["vendor"] == "APTPCB"
            and source.get("stock_provenance")
            == dict(source=chosen["source"], scope=chosen["scope"], sha256=rb.sha(raw)),
            "E_STOCK",
        )
    return dict(sha256=rb.sha(raw), stock=name)


def margins(d, source, details, info, mask, prints, root=".", *, package=None):
    b = d["board"]
    n = len(b["copper"])
    profile = declaration(d, source, root)
    tool, bore, land = b["through_um"]
    if n == 6 and b["process"] == "ML":
        policy = rb.reference(Path(root) / "library/hdi/index.json")["entries"]["ML"]
    else:
        policy = rb.reference(Path(root) / "library/hdi/parts23.json")["ML23"]
    tol = 8 * ulp(float(max(b["size"])))
    public = public_common(package)
    line, gap = public["minimum_trace_gap_mm"]
    check(public["finish"] == "ENIG" and public["solder_mask"] == "both", "E_COMMON")
    contract = dict(
        trace_um=details["min_trace_um"] - 1000 * line,
        clearance_um=details["min_copper_um"] - 1000 * gap,
        finished_um=bore - 1000 * public["min_finished_via_mm"],
    )
    thermal = [
        dict(
            layers=[i, n + 1 - i],
            absolute_pp=100 * abs(a - c),
            relative_to_max_pct=100 * abs(a - c) / max(a, c),
        )
        for i in range(1, n // 2 + 1)
        for a, c in [(info["copper_fraction"][i], info["copper_fraction"][n + 1 - i])]
    ]
    shift = hypot(50, 50)
    edge_loss = 15
    stressed = dict(
        retained_tool_ring_um=(land - tool - 75) / 2
        - shift
        - policy["ring"]
        - edge_loss,
        retained_bore_ring_um=(land - bore - 76) / 2
        - shift
        - policy["ring"]
        - edge_loss,
        finished_um=bore - 76 - max(b["min_finished_um"], 150, 1000 * public["min_finished_via_mm"]),
        tent_um=details["min_tent_clear_um"] - shift - hypot(15, 15) - 75 / 2,
        drill_pair_um=details["hole_gap_um"] - policy["hole_gap"] - 2 * shift - 75,
        drill_foreign_um=details["drill_foreign_clear_um"] - shift - 75 / 2 - b["gap"],
        registration_um=min(details["mask_expansions_um"]) - hypot(15, 15),
    )
    risks = []
    failed = []
    ordinary = {}
    for k, v in contract.items():
        if v < -(tol if k == "clearance_um" else 0):
            failed.append(k)
    for k, v in {
        "trace_um": details["min_trace_um"] - b["line"],
        "copper_um": details["min_copper_um"] - b["gap"],
        "edge_um": details["min_edge_um"] - b["rules"].get("edge_um", 300),
        "foreign_um": details["mask_foreign_clear_um"] - policy["registration"],
        "mask_dam_um": details["mask_dam_um"] - policy["mask_bridge"],
        "tent_um": details["min_tent_clear_um"] - policy["registration"],
        "paste_gap_um": details["paste_gap_um"],
        "body_um": details["min_package_gap_um"],
    }.items():
        ordinary[k] = v
        if v < -tol or (k in ("body_um", "paste_gap_um") and v <= 0):
            failed.append(k)
    if details["open_slits"]:
        risks.append("SAME_NET_VOID_REVIEW")
    if details["cavities"]:
        risks.append("ENCLOSED_SAME_NET_CAVITY")
    if not profile:
        risks.append("NO_REFERENCED_BUILDUP")
    elif n == 8:
        limits = profile["supplier"]
        geometry = details["ball_geometry"]
        lo, hi = limits["mechanical_drill_um"]
        check(all(lo <= side <= hi for lo, side, hi in zip(
            limits["size_min_um"], sorted(b["size"], reverse=True),
            limits["size_max_um"], strict=True)), "E_FACTORY_SIZE")
        ordinary.update(
            tool_um=min(tool - lo, hi - tool),
            drill_pair_um=details["hole_gap_um"] - policy["hole_gap"],
            annulus_um=(land - tool) / 2 - limits["one_oz_annulus_min_um"],
            mask_expansion_um=min(details["mask_expansions_um"]) - limits["mask_expansion_min_um"],
            outer_line_um=details["min_trace_um"] - limits["one_oz_outer_line_gap_um"][0],
            outer_gap_um=details["min_copper_um"] - limits["one_oz_outer_line_gap_um"][1],
        )
        for key, value in geometry.items():
            if key == "count":
                continue
            if key == "pad_with_hole_different_net_um":
                stressed[key] = value - limits[key]
            else:
                ordinary[key] = value - limits[key]
        stressed["plated_bore_um"] = bore - limits["plated_diameter_tolerance_um"] - max(
            b["min_finished_um"], 1000 * public["min_finished_via_mm"])
        ordinary["cnc_trace_edge_um"] = details["min_edge_um"] - limits["cnc_trace_edge_um"]
        stressed["cnc_trace_edge_um"] = ordinary["cnc_trace_edge_um"] - limits["outline_tolerance_um"]
        high = limits["trace_width_tolerance_pct"] / 100
        stressed["low_trace_um"] = details["min_trace_um"] * (1 - high) - 1000 * line
        stressed["registration_foreign_um"] = details["mask_foreign_clear_um"] - limits["mask_registration_um"]
        if details.get("mask_to_trace_um"):
            separation, _, _, _, width = details["mask_to_trace_um"]
            stressed["nearest_trace_high_side_um"] = (
                separation - limits["mask_registration_um"] - width * high / 2)
        stressed["compensated_tool_ring_um"] = (
            (land - bore - limits["production_pad_hole_enlargement_um"]) / 2
            - limits["one_oz_annulus_min_um"])
        if limits.get("one_oz_inner_line_gap_um") is None:
            risks.append("UNVERIFIED_INNER_LINE_GAP")
        else:
            inner_line, inner_gap = limits["one_oz_inner_line_gap_um"]
            ordinary["inner_line_um"] = details["min_trace_um"] - inner_line
            ordinary["inner_gap_um"] = details["min_copper_um"] - inner_gap
        residual = profile["stock"].get("residual_inner_pct_min")
        if residual is None:
            risks.append("UNVERIFIED_INNER_COPPER_REQUIREMENT")
        else:
            ordinary["inner_pp"] = 100 * min(info["copper_fraction"][i] for i in range(2, n)) - residual
        if limits.get("actual_dam_min_um") is not None:
            ordinary["supplier_mask_dam_um"] = details["mask_dam_um"] - limits["actual_dam_min_um"]
        if limits.get("actual_dam_min_um") is None or limits.get("ordinary_via_tent_guaranteed") is not True:
            risks.append("UNVERIFIED_MASK_DAM_AND_TENT")
        # The shipment limits on average and local wall thickness do not
        # define the nominal drill-to-bore conversion or positional error.
        placement, plating = limits.get("hole_xy_um"), limits.get("plating_um")
        if placement is None or plating is None:
            risks.append("UNVERIFIED_PLATING_AND_POSITION")
        else:
            # This schema requires a guaranteed per-axis offset and an
            # explicit nominal wall. A drill-diameter tolerance is neither.
            check(type(placement) in (int, float) and 0 <= placement < tool / 2
                  and type(plating) in (int, float) and 0 < plating < tool / 2,
                  "E_HOLE_WINDOW")
            ordinary["nominal_bore_match_um"] = -abs(tool - 2 * plating - bore)
            ordinary["average_wall_um"] = plating - limits["hole_wall_mean_min_um"]
            ordinary["registered_annulus_um"] = (
                (land - tool - limits["drill_diameter_tolerance_um"]) / 2
                - hypot(placement, placement) - policy["ring"])
            ordinary["registered_clearance_um"] = (details["drill_foreign_clear_um"]
                - limits["drill_diameter_tolerance_um"] / 2 - hypot(placement, placement) - b["gap"])
        if limits.get("ordinary_via_pad_rule") is True:
            ordinary["holed_pad_um"] = stressed["pad_with_hole_different_net_um"]
        elif limits.get("ordinary_via_pad_rule") is not False:
            risks.append("UNVERIFIED_HOLED_PAD_RULE_FOR_VIAS")
    elif n == 2:
        model = profile["stock"]
        limits = model["supplier"]
        if not source.get("drill_design"):
            risks.append("NO_DRILL_DECLARATION")
        else:
            from process_window_052 import project_drill

            start = [
                tool,
                bore,
                10
                * int(
                    (tool + 2 * model["screen"]["nominal_tool_ring_min_um"] + 9) // 10
                ),
            ]
            check(
                project_drill(dict(through_um=start), source) == b["through_um"],
                "E_DRILL_DESIGN",
            )
        lo, hi = limits["via_tool_um"]
        ordinary.update(
            tool_um=min(tool - lo, hi - tool),
            annulus_um=(land - tool) / 2 - limits["via_annulus_min_um"],
            drill_pair_um=details["hole_gap_um"] - limits["drill_spacing_min_um"],
            smd_um=details["min_smd_um"] - limits["smd_min_um"],
            edge_um=details["min_edge_um"] - limits["edge_min_um"],
            mask_dam_um=details["mask_dam_um"] - limits["dam_min_um"],
            trace_um=details["min_trace_um"] - max(1000 * line, limits["line_min_um"]),
            copper_um=details["min_copper_um"] - max(1000 * gap, limits["gap_min_um"]),
        )
        check(
            min(b["size"]) > limits["size_gt_um"]
            and max(b["size"]) <= limits["size_max_um"],
            "E_FACTORY_SIZE",
        )
        stressed["supplier_drill_pair_um"] = ordinary["drill_pair_um"] - 2 * shift - 75
    else:
        stock = profile["stock"]
        ordinary.update(
            annulus_um=(land - tool) / 2 - 127,
            edge_um=details["min_edge_um"] - 400,
            mask_dam_um=details["mask_dam_um"] - 100,
            foreign_um=details["mask_foreign_clear_um"] - 75,
            balance_pp=15 - max(k["absolute_pp"] for k in thermal),
            inner_pp=100 * min(info["copper_fraction"][i] for i in range(2, n))
            - stock["residual_inner_pct_min"],
        )
        if ordinary["inner_pp"] <= 0:
            failed.append("INNER_COPPER")
        if min(details["mask_expansions_um"]) < 50:
            risks.append("EXPANSION_BELOW_50UM")
        if any(z["relative_to_max_pct"] > 15 for z in thermal):
            risks.append("COPPER_BALANCE_DENOMINATOR")
        if source.get("drill_design") is None:
            risks.append("NO_DRILL_DECLARATION")
        else:
            from process_window_052 import project_drill

            check(project_drill(stock, source) == b["through_um"], "E_DRILL_DESIGN")
            check(
                source["drill_design"]["edge_loss_um"] == edge_loss,
                "E_POLICY_EDGE_LOSS",
            )
            ordinary.update(stressed)
            from mcu_fab_052 import KNOWN_STACKS

            nominal = KNOWN_STACKS[tuple(stock["dielectric_um"])][1]
            ordinary["aspect_margin"] = min(policy["aspect_milli"] / 1000, 10) - (
                nominal + max(100, nominal * 0.10)
            ) / (bore - 76)
    for k, v in ordinary.items():
        if v < -tol and k not in failed:
            failed.append(k)
    worst = min(
        (u - 20) * (v - 20) / (2 * (u + v - 40) * 110)
        for rows in prints.values()
        for _, _, u, v, *_ in rows
    )
    if worst < 0.66:
        failed.append("STENCIL_RELEASE")
    return dict(
        contract_margins=contract,
        roundoff_um=tol,
        profile=profile,
        declared_margins=ordinary,
        additional_pressure_margins=stressed,
        sensitivity="Nominal geometry, tool +75, finished +/-76, drill shift 50 per axis and radial loss 15 um. Stress values alone are not supplier specifications.",
        paired_copper=thermal,
        minimum_stencil_ratio_110um_with_10um_edge_loss=worst,
        failures=sorted(set(failed)),
        gaps=risks,
    )


def geometry_drc(d, geo, p, metrics, limits, spec):
    b = d["board"]
    check(
        not any(b.get(k) for k in ("pairs", "coupled", "mounts", "overhang"))
        and not b["rules"].get("pair_width_um"),
        "E_SCOPE_PAIR_OR_MOUNT",
    )
    return clearances(d, geo, p, metrics, limits, spec, {}, {})


def clearances(d, geo, p, metrics, limits, spec, edge_regions, fixed):
    """Placement and copper checks shared with qualified connector/VIP projections."""
    b = d["board"]
    policy = spec["policy"]
    rule = b["rules"]
    w, h = b["size"]
    tol = 8 * ulp(float(max(w, h)))
    center = {x["id"]: x["at"] for x in b["parts"]}
    center.update({k: v[1] for k, v in p["pads"].items()})
    check(
        all(
            set(rule.get(k, {})) <= set(p["bodies"])
            for k in ("rotation", "window", "routing_keepout", "edge")
        ),
        "E_FOOTPRINT_CONSTRAINT",
    )
    widths = rule.get("width_um", {})
    power = rule.get("power")
    ceiling = (power or {}).get("spread_max_um", 0)
    for r in d["routes"]:
        for width in r.get("width_um", {}).values():
            check(
                power
                and r["net"] in widths
                and type(width) is int
                and 2 <= width <= 30000
                and width % 2 == 0
                and b["line"]
                <= width
                <= max(
                    widths[r["net"]],
                    ceiling if type(ceiling) is int and 2 <= ceiling <= 1600 else 0,
                ),
                "E_LOCAL_WIDTH",
                r["net"],
            )
    regions = []
    for name, (face, body) in p["bodies"].items():
        item = next(r for r in b["parts"] if r["id"] == name)
        pkg = item["package"] or p["legacy"][item["mpn"]]
        check(not pkg.get("route_exclusion_um"), "E_SCOPE_SPECIAL_KEEP_OUT")
        x, y = item["at"]
        distances = {"top": y, "left": x, "bottom": h - y, "right": w - x}
        if name in rule["edge"]:
            check(
                any(
                    item["rot"] == turn and distances[side] == v
                    for side, v, turn in rule["edge"][name]
                ),
                "E_ALIGNMENT",
                name,
            )
        check(
            item["rot"] in rule["rotation"].get(name, (0, 90, 180, 270)),
            "E_ROTATION",
            name,
        )
        shape = body.buffer(p["spans"][name], join_style="mitre")
        check(
            edge_regions.get(name, sh.box(300, 300, w - 300, h - 300)).covers(shape)
            and (b["max_height"] is None or pkg["height"] <= b["max_height"]),
            "E_BODY_EDGE",
            name,
        )
        check(all(not shape.intersects(z) for z in regions), "E_COURTYARD", name)
        regions.append(shape)
        if name in rule["window"]:
            lo, hi = rule["window"][name]
            check(sh.box(*lo, *hi).covers(shape), "E_BODY_WINDOW", name)
        for i, at, size, z in rule["no_body"]:
            if i == face and pkg["height"] > z:
                check(not shape.intersects(rb.rect(at, *size)), "E_BODY_KEEPOUT", name)
    # Independent clearance of clear antipads, annular lands and both probe
    # sides; neither an exposed opening nor a drilled barrel is a pad outline.
    holes = geo["holes"]
    for at, (v, net) in holes.items():
        x, y = at
        check(min(x, y, w - x, h - y) >= 450 + v["anti"] / 2, "E_ANTI_EDGE", at)
        pt = sh.Point(at)
        for key, cmd in p["masks"].items():
            axis, r = rb.core(cmd)
            if geo.get("leads", {}).get(at) == key:
                check(cmd[1] == "round" and cmd[4] == at and r >= v["land"] / 2
                      and p["pads"][key][-1] == net, "E_LEAD_MASK", key)
                continue
            if fixed.get(at) == key:
                check(
                    v["vip"]
                    and v["filled"]
                    and v["capped"]
                    and p["pads"][key][-1] == net
                    and axis.covers(rb.disc(at, v["land"] / 2)),
                    "E_VIP_MASK",
                    key,
                )
                continue
            check(
                axis.distance(pt) + tol >= v["land"] / 2 + r + policy["mask_bridge"],
                "E_VIA_MASK",
                key,
            )
    for (a, (u, m)), (z, (v, k)) in combinations(holes.items(), 2):
        for ref in b["planes"].values():
            if ref != m or ref != k:
                da = u["land"] if m == ref else u["anti"]
                dz = v["land"] if k == ref else v["anti"]
                check(
                    dist(a, z) >= (da + dz) / 2 + policy["min_line"],
                    "E_PLANE_WEB",
                    [a, z],
                )
    for point in d["contacts"]:
        probe = sh.Point(point["at"])
        check(
            min(g.distance(probe) for g in regions) + tol
            >= 250 + point["copper_um"] / 2,
            "E_PROBE_PROJECTION",
            point["net"],
        )
    for a, z, lo, hi in rule["distance"]:
        check(lo <= dist(center[a], center[z]) <= hi, "E_DISTANCE", [a, z])
    for a, z, hi in rule["near"]:
        check(a != z and dist(center[a], center[z]) <= hi, "E_NEAR", [a, z])
    keepout = []
    ball_pads = {obj for obj in p.get("shaped", {}).values() if obj[1] == "round"}
    owners = {tuple(at): k.split(".")[0] for k, (i, at, *_) in p["pads"].items()}
    for ref, dims in rule.get("routing_keepout", {}).items():
        part = next(r for r in b["parts"] if r["id"] == ref)
        span = dims[::-1] if part["rot"] % 180 else dims
        keepout.append((None, ref, rb.rect(part["at"], *span)))
    for layer, pt, dims in rule["exclusion"]:
        keepout.append((layer, None, rb.rect(pt, *dims)))
    for i, items in geo["items"].items():
        for cmd, k in items:
            axis, r = rb.core(cmd)
            for layer, ref, region in keepout:
                if layer and layer != i:
                    continue
                if (
                    ref
                    and (cmd[1] == "rect" or isinstance(cmd[1], tuple))
                    and owners.get(cmd[4]) == ref
                    and axis.touches(region)
                ):
                    continue
                check(axis.distance(region) > r, "E_ROUTING_KEEPOUT", k)
            if cmd[5]:
                dx, dy = (abs(x - y) for x, y in zip(cmd[4], cmd[5]))
                check(dx == 0 or dy == 0 or dx == dy, "E_ROUTE_ANGLE")
            if cmd[5] is None and (cmd[1] == "rect" or isinstance(cmd[1], tuple)
                    or cmd in ball_pads):
                for at, (v, _net) in geo["holes"].items():
                    if at in fixed and p["pads"][fixed[at]][:2] == (i, cmd[4]):
                        check(
                            v["vip"]
                            and v["filled"]
                            and v["capped"]
                            and k == _net
                            and axis.covers(rb.disc(at, v["land"] / 2)),
                            "E_VIP_PAD",
                            at,
                        )
                        continue
                    check(
                        axis.distance(sh.Point(at))
                        > r + v["tool"] / 2 + policy["registration"],
                        "E_VIA_IN_PAD",
                    )
    check(
        metrics["min_trace_um"] >= b["line"]
        and metrics["min_edge_um"] + tol >= rule.get("edge_um", 300)
        and metrics["min_copper_um"] + tol >= b["gap"]
        and metrics["minimum_net_margin_um"] + tol >= 0
        and metrics["mask_foreign_clear_um"] >= policy["registration"]
        and limits["mask_dam_um"] >= policy["mask_bridge"]
        and limits["paste_gap_um"] > 0
        and metrics["min_tent_clear_um"] >= policy["registration"],
        "E_GEOMETRY",
    )
    return dict(
        min_trace_um=metrics["min_trace_um"],
        min_copper_um=metrics["min_copper_um"],
        min_edge_um=metrics["min_edge_um"],
        min_body_gap_um=metrics["min_package_gap_um"],
        mask_dam_um=limits["mask_dam_um"],
        near=len(rule["near"]),
        pair_distances=len(rule["distance"]),
        keepout_zones=len(keepout),
        proximity_scope="Placement, drill and disjoint copper. Same-net artwork risks are recorded in M09.",
    )
