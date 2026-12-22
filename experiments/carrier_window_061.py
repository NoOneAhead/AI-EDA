"""Independent assembly, SMD and declared round lead geometry (all distances um)."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
from itertools import combinations
from math import ceil, dist, hypot, ulp, isclose, radians, tan
from pathlib import Path

import numpy as np
import shapely as sh
import readback_034 as rb
from carrier_physical_061 import check, flash, document, canonical, extensions


def check_stitches(expected, brief, base, candidate):
    """Accept only a strict reduction of existing return-via radii in a development run."""
    def index(rows):
        pairs = {}
        for row in rows:
            pair = frozenset(row["nets"])
            check(len(pair) == len(row["nets"]) == 2 and pair not in pairs
                  and type(row["stitch"]) is int and row["stitch"] > 0, "E_PAIR_WINDOW")
            pairs[pair] = row
        return pairs

    tighter = brief.get("coupled")
    check(tighter and "coupled" not in expected
          and canonical(brief) == canonical(dict(expected, coupled=tighter))
          and all(set(r) == {"nets", "stitch"} for r in tighter), "E_PAIR_WINDOW")
    target = index(base["coupled"])
    for pair, entry in index(tighter).items():
        check(pair in target and entry["stitch"] < target[pair]["stitch"], "E_PAIR_WINDOW")
        target[pair] = dict(target[pair], stitch=entry["stitch"])
    check(target == index(candidate["coupled"]), "E_PAIR_WINDOW")


def stricter_limits(common, supplied):
    """Only stricter electrical screens on structured development assemblies."""
    constrained = dict(common)
    for k in ("dc_path_drop_fraction_max", "max_temperature_rise_c"):
        v = supplied.get(k)
        check(type(v) in (int, float) and 0 < v <= common[k], "E_COMMON")
        constrained[k] = v
    check(canonical(constrained) == canonical(supplied), "E_COMMON")
    return constrained


def public_common(package=None, *, stitch_base=None):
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
    if stitch_base is not None:
        check(execution.get("op") == "hardware_project", "E_PAIR_WINDOW")
    if execution.get("op") == "hardware_project":
        brief = raw.get("brief", raw)
        rows = [r for r in public["projects"] if "process" in r and r["requirement"] == brief.get("text")]
        check(len(rows) <= 1, "E_COMMON")
        if stitch_base is not None:
            check(rows, "E_PAIR_WINDOW")
        if rows:
            expected = request(rows[0]["id"], public)
            if stitch_base is not None:
                from carrier_physical_061 import package as validated

                base, _, idx, _ = validated(Path(stitch_base))
                check(execution_matches(idx, expected), "E_COMMON")
                check_stitches(expected["brief"], brief, base["board"],
                               document(Path(package) / "design.json")["board"])
                expected["brief"] = brief
            check(canonical(expected["brief"]) == canonical(brief)
                  and execution_matches(index, expected), "E_COMMON")
            common = expected["common"]
        elif (index.get("engine") == "module_assembly"
              and "text" not in brief and "instances" in brief
              and "rail_screen" in brief.get("electrical", {})
              and brief == execution.get("brief")):
            common = stricter_limits(common, execution["common"])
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


BASIC = "Würth Elektronik CBT"
OPEN_BOOKS = {"AISLER": "untented.json", BASIC: "basic8.json"}


def open_via_book(library, source, mcu):
    """Bind a process-specific mask change to the original component and independent stack card."""
    vendor = source["laminate"]["vendor"]
    check(vendor in OPEN_BOOKS, "E_STOCK")
    basic = vendor == BASIC
    path = library / "bga-process" / OPEN_BOOKS[vendor]
    book = rb.reference(path)
    digest = rb.sha(path.read_bytes())
    design = book["design"]
    limits = book["supplier"]
    check(book["schema"] == "UntentedLaminateCandidates/1" and book["units"] == "um"
          and book["qualified"] is False and limits["tent"] is False
          and limits["via_tool_adjusted"] is basic
          and design["base_sha256"] == rb.sha((library / "bga/parts.json").read_bytes())
          and design["entry_mpn"] == mcu["mpn"] and design["revision"]
          and canonical(source.get("stock_provenance")) == canonical(dict(
              sources=book["sources"], scope=book["scope"], sha256=digest, design=design)),
          "E_STOCK")
    land = mcu["package"]["lands"]["ball"]
    check(design["pitch_um"] == mcu["pitch_um"]
          and type(design["max_shared_balls"]) is int
          and design["max_shared_balls"] == (1 if basic else 2)
          and land["size"] == land["paste"] == [design["ball_copper_um"]]*2
          and design["ball_mask_um"] == land["size"][0] + 2*limits["mask_expansion_advised_um"]
          and 0 < design["ball_mask_um"] < mcu["pitch_um"], "E_MASK_REVISION")
    return book, digest


def grid_records(library, source):
    """Translate the signed ball map, keeping pad numbers, mask and stencil independent."""
    book = rb.reference(library / "bga/parts.json")
    m = book["interfaces"]["mcu"]
    check(source["selected"]["mpn"] == m["mpn"]
          and source["selected"]["pitch_um"] == m["pitch_um"]
          and source["selected"]["balls"] == m["ball_count"], "E_BALL_CARD")
    records = dict(book["parts"])
    check(m["mpn"] not in records, "E_BALL_DUPLICATE")
    vendor = (source.get("laminate") or {}).get("vendor")
    if vendor in OPEN_BOOKS or vendor == "APTPCB":
        if vendor == "APTPCB":
            from heavy_stock import foil_design, FOIL_SHA256
            design, digest = foil_design(source, library), FOIL_SHA256
        else:
            process, digest = open_via_book(library, source, m)
            design = process["design"]
        m = deepcopy(m)
        m["package"]["lands"]["ball"]["mask"] = [design["ball_mask_um"]]*2
        m["package"]["source"].update(mask_revision=design["revision"], mask_card_sha256=digest)
    records[m["mpn"]] = ball_card(m)
    return records


def ball_card(m):
    pkg = m["package"]
    land = pkg["lands"]["ball"]
    pins, functions, roles, pads = [], [], [], []
    diameter = land["size"][0]
    opening = land["mask"][0]
    check(
        pkg["kind"] == "BGA" and pkg["source"]["ref"]
        and len(pkg["sites"]) == m["ball_count"]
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
    return dict(
        package=pkg["kind"], source=pkg["source"], body_um=pkg["body"], height_um=pkg["height"],
        npth_um=[], origin="center", body_basis="maximum", height_basis="maximum", pins=pins,
        functions=functions, roles=roles, pads_um=pads, mask_clearance_um=(opening - diameter) // 2,
        mask_clearance_max_um=(opening - diameter) // 2,
    )


def memory_records(library, source):
    """Derive array lands from the two signed ball maps and declared imports."""
    from ddr_parts_039 import order_options
    book = rb.reference(library / "ddr/parts.json")
    order_options(book, rb.reference(library / "ddr/oscillators.json"))
    base = rb.reference(library / "bga/parts.json")
    check(book["schema"] == "DdrParts/1" and base["schema"] == "BgaParts/1",
          "E_BALL_BOOK")
    records = dict(book["parts"])
    for code in book["interfaces"]["imports"]["bga"]:
        check(code in base["parts"] and code not in records, "E_BALL_IMPORT", code)
        records[code] = base["parts"][code]
    for field, kind in (("controller", "mpu"), ("memory", "ddr")):
        m = book["interfaces"][kind]
        check(source["selected"][field] == m["mpn"] and m["mpn"] not in records,
              "E_BALL_SELECTION")
        records[m["mpn"]] = ball_card(m)
    return records


def memory_bind(d, source, root, records, legacy):
    table = rb.reference(Path(root) / "library/hdi/revisions.json")["entries"]
    declared = d.get("package_revisions", {})
    observed, owners = {}, {}
    for part in d["board"]["parts"]:
        mpn, card = part["mpn"], records[part["mpn"]]
        if card["package"] == "BGA":
            for pin, name in zip(card["pins"], card["functions"], strict=True):
                if pin in part["bind"] and any(t.startswith("VREF") for t in name.split("_")):
                    owners.setdefault(part["bind"][pin], set()).add(part["id"])
        if mpn not in legacy:
            continue
        pkg = part.get("package")
        if pkg is None:
            check(mpn not in declared, "E_PACKAGE_REVISION", mpn)
            continue
        key = declared.get(mpn)
        entry = table.get(mpn, {}).get(key)
        check(entry and key == pkg["source"]["footprint_revision"]
              and canonical(legacy[mpn]) == entry["base_sha256"]
              and legacy[mpn]["source"]["sha256"] == entry["source_sha256"]
              and canonical(pkg) == entry["package_sha256"], "E_PACKAGE_REVISION", mpn)
        observed[mpn] = key
    check(declared == observed, "E_PACKAGE_REVISION")
    references = sorted(k for k, users in owners.items() if len(users) > 1)
    check(references and references == source["request"]["bus_domains"]["references"]
          == source["solution"]["diagnostic"]["domains"]["references"]
          and set(references) <= set(d["required_access"]), "E_MEMORY_REFERENCE")
    return references


def controller_records(required, root, source):
    """Use only declared imports and the signed embedded supply, not unrelated books."""
    import buck_parts_038 as buck
    from delivery_042 import footprint, mm
    from ether_erc import catalog

    book, pool, _, _ = catalog(root, source)
    m = book["interfaces"]["mcu"]
    records = {m["mpn"]: ball_card(m)}
    for mpn in sorted(required - records.keys()):
        card = pool[mpn]
        if "pads_um" in card:
            records[mpn] = dict(card, mask_clearance_um=card.get(
                "mask_clearance_um", card.get("mask_clearance_min_um", 30)))
            continue
        # Embedded supplies retain the original device lands, not a later revision.
        p, shape = card["parameters"], card["geometry"]
        digest = source["review"]["power"]["part_sha256"][mpn]
        check(shape.startswith("chip(") or mpn == buck.REG, "E_EMBEDDED_LAND", mpn)
        pads = (buck.standard_sites(mpn) if mpn == buck.REG else
                [list(z[:4]) for z in footprint(shape)])
        body = p["body_max_um"] if mpn == buck.REG else [mm(v) for v in shape[:-1].split(",")[-2:]]
        body = [max(i,j) for i,j in zip(body,p.get("body_max_um",body),strict=True)]
        high = p.get("height_max_mm")
        check((high or "cap_f" in p) and [z["number"] for z in card["pins"]]
              == list(range(1, len(pads)+1)), "E_EMBEDDED_BODY", mpn)
        records[mpn] = dict(
            source=f"power/devices/{mpn}.json sha256={digest}", package=card["package"],
            origin="center", pads_um=pads, body_um=body, body_basis="envelope",
            height_um=ceil(1000*high) if high else 3000,
            height_basis="card_limit" if high else "engineering_envelope",
            pins=[str(z["number"]) for z in card["pins"]],
            functions=[z["name"] for z in card["pins"]], roles=[z["role"] for z in card["pins"]],
            mask_clearance_um=50, mask_clearance_max_um=p.get("mask_max_um"),
            route_keepout_um=card.get("route_keepout_um"),
        )
    return records


def module_path(library, name):
    check(name.isascii() and name and name.replace("-", "").replace("_", "").isalnum(), "E_MPN")
    return next((base / (name + ".json") for base in
                 (library, library / "power/devices", library / "system/devices", library / "options/devices")
                 if (base / (name + ".json")).is_file()), None)


def header_bounds(library, name, part, interface):
    """Cross-check the device DSL against the sealed nominal header geometry."""
    from delivery_042 import footprint
    path = library / "connectors/parts.json"
    book = rb.reference(path)
    card = book["parts"][name]
    port = book["interfaces"][name]
    params = part["parameters"]
    pins = part["pins"]
    pads = footprint(part["geometry"])
    through = interface["pth_um"]
    check(book["schema"] == "ConnectorParts/1"
          and params["connector_sha256"] == rb.sha(path.read_bytes())
          and params["type"] == "connector" and part["geometry"].startswith("header(")
          and card["package"] == part["package"] and card["origin"] == "center"
          and params["pitch_um"] == card["parameters"]["pitch_um"]
          and port["entry"] == "vertical" and port["unshrouded"] is True
          and port.get("nominal_board_um") is None
          and not card["npth_um"] and card["pth_um"] == [through] * len(pins)
          and 0 < params["hole_um"] == through[1]
          and all(p[4] == through[1] for p in pads)
          and [list(p[:4]) for p in pads] == card["pads_um"]
          and [p["name"] for p in pins] == card["functions"]
          and [p["role"] for p in pins] == card["roles"] == ["passive"] * len(pads),
          "E_HEADER_ENVELOPE", name)
    return [*card["body_um"], card["height_um"]]


def module_device(library, name, interface):
    """Use local, independently digested data for the device and all three body bounds."""
    path = module_path(library, name)
    if path:
        part = rb.reference(path)
        if "connector_sha256" in part.get("parameters", {}):
            dims = header_bounds(library, name, part, interface)
        elif name in interface["envelope_um"]:
            dims = interface["envelope_um"][name]
        else:
            model = rb.reference(library / "system/envelopes.json")[name]
            check(model["package"] == part["package"] and len(model["document_sha256"]) == 64,
                  "E_PACKAGE_ORIGIN")
            dims = [axis[2] for axis in model["dimensions"]]
            if "manufacturer_url" in model:
                evidence = library / "system/evidence" / (name + ".json")
                note = document(evidence)
                check(model["source"] == f"library/system/evidence/{name}.json"
                      and model["document_sha256"] == rb.sha(evidence.read_bytes())
                      and note["mpn"] == name and note["url"] == model["manufacturer_url"]
                      and note["page"] == model["page"] and note["units"] == "um"
                      and model["dimensions"] == [[x-t, x, x+t] for x, t in
                            zip(note["nominal"], note["plus_minus"], strict=True)],
                      "E_ENVELOPE_TOLERANCE")
    else:
        data = library / "knowledge"
        entries = rb.reference(data / "index.json")["parts"]
        if name not in entries:
            from module_orders import envelope
            try:
                return envelope(library, name)
            except AssertionError as error:
                raise ValueError(f"E_COMPONENT_ORDER {name}") from error
        entry = entries[name]
        raw = (data / "records" / (name + ".json")).read_bytes()
        check(entry["sha256"] == rb.sha(raw), "E_KNOWLEDGE_HASH")
        record = rb.read(raw)
        path = data / "devices" / (name + ".json")
        part = document(path)
        check(record["mpn"] == name and entry["status"] == record["status"] == "qualified"
              and "layout" in record["capabilities"] == entry["capabilities"]
              and rb.sha(path.read_bytes()) == record["projections"]["devices"], "E_KNOWLEDGE_PART")
        dims = []
        for key in ("length_m", "width_m", "height_m"):
            field, = record["fields"][key]
            check(field["state"] in ("verified_source", "extracted") and field["kind"] == "geometry"
                  and record["evidence"][field["evidence"]]["doc"], "E_KNOWLEDGE_SIZE")
            dims.append(ceil(Decimal(str(field["value"][1])) * 10**6))
    check(len(dims) == 3 and all(type(x) is int and x > 0 for x in dims), "E_COMPONENT_ENVELOPE")
    return rb.sha(path.read_bytes()), part, dims


def catalog_records(required, library, *, expanded=False, carrier=False):
    """Reconstruct carrier pads from the locked device DSL, not board lands."""
    from delivery_042 import footprint

    book = rb.reference(library / "mcu_carrier/parts.json")
    check(book["schema"] == "MCUCarrierParts/1", "E_CARRIER_BOOK")
    interface = book["interfaces"]
    cards = {name: book["parts"][name] for name in required & book["parts"].keys()}
    if expanded:
        available = rb.reference(library / "analog/parts.json")["parts"].copy()
        if carrier:
            rules = rb.reference(library / "system/peripheral_loads.json")
            check(rules["format"] == "peripheral-loads/1", "E_CARRIER_RULES")
            for section, imported in rules.get("imports", {}).items():
                check(section == "usb_parts", "E_CARRIER_IMPORT")
                other = rb.reference(library / section / "parts.json")
                check(other["schema"] == "UsbParts/1", "E_CARRIER_BOOK")
                for name in imported:
                    check(name not in available, "E_CARRIER_SHADOW", name)
                    available[name] = other["parts"][name]
        for section, imported in interface["imports"].items():
            if section == "analog" or not required.intersection(imported):
                continue
            check(section in ("can485", "bga"), "E_CARRIER_IMPORT")
            bank = rb.reference(library / section / "parts.json")["parts"]
            for name in required.intersection(imported):
                check(name not in available, "E_CARRIER_SHADOW", name)
                available[name] = bank[name]
        for name in required & available.keys():
            card = available[name]
            path = module_path(library, name)
            check(path is not None, "E_CARRIER_DEVICE", name)
            part = rb.reference(path)
            check(part["mpn"] == name, "E_CARRIER_DEVICE", name)
            same_package = part["package"] == card["package"]
            if not same_package:
                from delivery_042 import mm

                chip = part["geometry"].removesuffix(" reverse")
                same_package = (chip.startswith("chip(") and chip.endswith(")")
                    and card["package"].isdigit() and len(card["package"]) == 4
                    and part["package"] in ("R" + card["package"], "C" + card["package"])
                    and card["roles"] == ["passive", "passive"]
                    and [mm(x) for x in chip[5:-1].split(",")[3:]] == card["body_um"]
                    and not any(card.get(k) for k in ("ep", "composite", "npth_um", "pth_um")))
            check(name not in cards and same_package and card["origin"] == "center"
                  and [p["name"] for p in part["pins"]] == card["functions"]
                  and [p["role"] for p in part["pins"]] == card["roles"]
                  and [list(p[:4]) for p in footprint(part["geometry"])] == card["pads_um"],
                  "E_ANALOG_CATALOG", name)
            cards[name] = card
    names = required - cards.keys() if expanded else required & interface["envelope_um"].keys()
    for name in names:
        if expanded:
            digest, part, dims = module_device(library, name, interface)
        else:
            path = library / (name + ".json")
            part, dims = rb.reference(path), interface["envelope_um"][name]
            digest = rb.sha(path.read_bytes())
        pads = footprint(part["geometry"])
        pins = part["pins"]
        check(part["mpn"] == name and [p["number"] for p in pins] == list(range(1,len(pads)+1)),
              "E_CARRIER_DEVICE", name)
        x, y, z = dims
        card = dict(source=f"catalog:{name} SHA256 {digest}",
                    pins=[str(p["number"]) for p in pins], functions=[p["name"] for p in pins],
                    roles=[p["role"] for p in pins], package=part["package"], origin="center",
                    pads_um=[list(row[:4]) for row in pads], mask_clearance_um=50,
                    body_um=[x,y], height_um=z, body_basis="envelope", height_basis="envelope")
        if any(row[4] for row in pads):
            tool, bore, plating = interface["pth_um"]
            check(tool == bore + 2*plating and all(row[4] == bore for row in pads),
                  "E_CARRIER_LEAD", name)
            card["pth_um"] = [tool, bore, plating]
        cards[name] = card
    return cards


def records_for(required, root, source, *, replaced=()):
    """Use one library tree. Do not fall back to a process-global current directory."""
    library = Path(root) / "library"
    if source.get("source", {}).get("op") == "module_assembly":
        return catalog_records(required, library, expanded=True)
    if source.get("mode") == "ddr_controller":
        from fine_stock import periphery
        return periphery(memory_records(library, source), root, source)
    if source.get("mode") == "ether_controller":
        return controller_records(required, root, source)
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
    if source.get("mixed_cases") and source.get("source", {}).get("op") == "mixed_capture":
        graph = source["source"].get("composition", {})
        ir = graph.get("ir", {})
        attached = ({entry["mpn"] for ref, entry in ir["bom"].items() if ref not in replaced}
                    if "attachment_mux" in ir or "rail_shunts" in graph else set())
        check(attached <= required, "E_MISSING_ATTACHED_PART")
        catalog = catalog_records(required - attached, library)
        if attached:
            catalog.update(catalog_records(attached, library, expanded=True, carrier=True))
        for mpn, card in catalog.items():
            # Shared passives may have different sourcing notes. Never replace
            # a conflicting pad, pin function, polarity or physical envelope.
            if mpn in records:
                for key in ("package", "pins", "roles", "functions", "origin", "pads_um",
                            "mask_clearance_um", "body_um", "height_um", "pth_um"):
                    check(records[mpn].get(key) == card.get(key), "E_RECORD_CONFLICT", (mpn, key))
            records[mpn] = card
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


def usb_records(d, root, source):
    """Assembly::add uses numeric board sites even for shared contact groups."""
    from usb_parts_032 import inspect_receptacles

    path = Path(root) / "library/usb_parts/parts.json"
    e = source["electrical"]
    raw = path.read_bytes()
    sha, book = rb.sha(raw), rb.read(raw)
    b, bom = d["board"], d["schematic"]["bom"]
    check(book["schema"] == "UsbParts/1" and book["units"] == "um"
          and book["axes"] == "top_view_x_right_y_up"
          and e["book_sha256"] == sha == path.with_suffix(".sha256").read_text().strip()
          and e["topology"] == "bus_ldo_io"
          and len(bom) == len(b["parts"]) and bom == {p["id"]:p["mpn"] for p in b["parts"]}
          and not source.get("book_lands"), "E_USB_BOOK")
    cards, sink = book["parts"], book["interfaces"]["usbc_sink"]
    inspect_receptacles(cards, sink)
    import usb_panel
    if usb_panel.augment(book, d, source, root):
        sink = usb_panel.sink(book)
    records, ports = {}, []
    for mpn in set(bom.values()):
        card = cards[mpn]
        n = len(card["pads_um"])
        check(n == len(set(card["pins"])) == len(card["pins"]) == len(card["roles"])
              == len(card["functions"]) and n > 0 and not any(card.get(k) for k in
              ("ep","composite","pth_um","overhang_um")), "E_SCOPE_USB_SMT", mpn)
        if card["origin"] == "pcb_edge_center" or mpn == book["interfaces"].get("panel", {}).get("mpn"):
            ports.extend(p for p in b["parts"] if p["mpn"] == mpn)
        else:
            check(not card.get("npth_um"), "E_SCOPE_USB_MOUNT", mpn)
        records[mpn] = dict(card, pins=[str(i+1) for i in range(n)])
    check(len(ports)==1 and ports[0]["mpn"] == e["connector"]
          and e["connector"] in [sink["mpn"], *sink.get("alternatives", [])], "E_USB_PORT")
    return records, ports[0]


def placed_controller(b, geometry, records, positions, *, flush=False):
    """Derive the local exclusions and independent mount file from placed part cards."""
    w, h = b["size"]
    edges, bodies, exclusions, mounts, drills = {}, {}, [], [], {}
    for p in b["parts"]:
        ref, mpn = p["id"], p["mpn"]
        card, pose = records[mpn], positions[ref]
        pkg = p.get("package")
        if not pkg:
            check(not card.get("npth_um") and card["origin"] == "center", "E_LEGACY_SCOPE", ref)
            continue
        if card["package"] != "BGA":
            check(pkg["source"]["ref"] == card["source"], "E_LAND_SOURCE", ref)
        keep = card.get("route_exclusion_um", [])
        check(pkg.get("route_exclusion_um", []) == keep, "E_EXCLUSION", ref)
        for x, y, z, t in keep:
            check(x < z and y < t, "E_EXCLUSION", ref)
            a, c = [rb.pose(pose, *row)[0] for row in ((x, y), (z, t))]
            exclusions.append((pose[2], ref, sh.box(*a, *c)))
        for x, y, diameter in card.get("npth_um", []):
            at = rb.pose(pose, x, y)[0]
            check(at not in drills and diameter > 0, "E_MOUNT", ref)
            mounts.append([ref, [x, y], diameter])
            drills[at] = diameter
        if card["origin"] == "pcb_edge_center":
            over = 0 if flush else card["overhang_um"]
            side = {0:"top", 90:"right", 180:"bottom", 270:"left"}[p["rot"]]
            offset = [0, card["body_um"][1] // 2 - over]
            extra = over + pkg["court"] + pkg["tolerance"]
            params = card["parameters"]
            check(pkg["body_offset"] == offset and pkg.get("overhang_um", 0 if flush else None) == over
                  and 0 <= over <= params.get("overhang_max_um", over) and extra <= 5000
                  and b["overhang"].get(ref) == [side, extra]
                  and [side, 0, p["rot"]] in b["rules"]["edge"][ref]
                  and pose[0 if side in ("left","right") else 1]
                  == {"left":0,"right":w,"top":0,"bottom":h}[side], "E_EDGE_DATUM", ref)
            if "pcb_thickness_um" in params:
                check(sum(b["copper"]+b["dielectric"]) == params["pcb_thickness_um"],
                      "E_THICKNESS", ref)
            bodies[ref] = (pose[2], rb.rect(*rb.pose(pose, *offset, *card["body_um"])))
            edges[ref] = sh.box(-extra if side == "left" else 300,
                                -extra if side == "top" else 300,
                                w + (extra if side == "right" else -300),
                                h + (extra if side == "bottom" else -300))
        else:
            check(card["origin"] == "center" and not pkg.get("overhang_um")
                  and not any(pkg.get("body_offset") or []), "E_CARD_ORIGIN", ref)
    check(edges.keys() == b["overhang"].keys() and not b["npth"]
          and sorted(mounts) == sorted(b.get("mounts", [])) and drills == geometry.get("mounts", {}),
          "E_MOUNT_TABLE")
    # Edge origins and unplated bores were checked above. rb.model handles centred packages.
    basic = {k: dict(c, origin="center", npth_um=[]) for k,c in records.items()}
    return basic, bodies, dict(edge_regions=edges, exclusions=exclusions, mounts=drills,
                              mixed_leads={}, fixed={})


def package_data(d, geometry, root=".", source=None):
    partlist = d["board"]["parts"]
    legacy = rb.reference(Path(root) / "library/hdi/parts23.json")
    required = set(d["schematic"]["bom"].values())
    power = None
    phase = (source or {}).get("mode") == "phase_bridge"
    usb = (source or {}).get("mode") == "usb_uart"
    plugs = {}
    declaration = (source or {}).get("source", {})
    if (declaration.get("layout", {}).get("connectors")
            or declaration.get("composition", {}).get("swd")):
        from connector_readback import connector_cards
        plugs, changed = connector_cards(root, d, source)
        records = records_for(required - plugs.keys(), root, source, replaced=changed)
        check(not set(records).intersection(plugs), "E_SHADOW_CONNECTOR")
        records.update(plugs)
    elif phase:
        records = phase_records(required, root, source)
    elif usb:
        records, port = usb_records(d, root, source)
    elif (source or {}).get("mode") == "standalone_buck":
        records, power = power_records(required, root, source)
    else:
        records = records_for(required, root, source or {})
    check(
        required <= records.keys(),
        "E_SCOPE_UNKNOWN_PARTS",
        sorted(required - records.keys()),
    )
    # ADC modes are structured converter settings. Only these two string
    # modes permit controller-specific footprint and underside placement.
    controller = (source or {}).get("mode") in ("ether_controller", "ddr_controller")
    n = len(d["board"]["copper"])
    positions = {p["id"]: (*p["at"], n if p["bottom"] else 1, p["rot"]) for p in partlist}
    check(all(type(p["bottom"]) is bool and (controller or not p["bottom"]) for p in partlist),
          "E_SCOPE_BOTTOM")
    extra, body_offsets, basic = {}, {}, records
    if controller or usb:
        logical = source if usb else source["schematic"]
        check(all(d["schematic"][k] == logical[k] for k in ("bom","nets","nc"))
              and (not usb or "schematic" not in source or source["schematic"] == d["schematic"]),
              "E_MATERIAL_BIND")
        physical = d["board"]
        if source.get("mode") == "ddr_controller" or (usb and "attachment" in source["electrical"]):
            physical = {"overhang": {}, "mounts": []} | physical
        basic, body_offsets, extra = placed_controller(physical, geometry, records, positions,
                                                       flush=usb)
    if controller:
        from ether_origin import resolved
        projected = resolved(d, root)["board"]["parts"]
        check({x["id"]:x["mpn"] for x in projected} == d["schematic"]["bom"]
              and len(positions) == len(projected), "E_PART_BIND")
    previous = {p["mpn"]: legacy[p["mpn"]] for p in partlist if not p.get("package")}
    pads, bodies, rails, headers, nominal = rb.model(
        d["schematic"], d["board"], positions, basic, previous
    )
    if (source or {}).get("mode") == "ddr_controller":
        rails.update(memory_bind(d, source, root, records, legacy))
    bodies.update(body_offsets)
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
        if controller and lead:
            check(len(lead) == len(card["pins"]) and all(
                len(r) == 3 and r[0] == r[1] + 2*r[2] and r[2] > 0 for r in lead),
                "E_MIXED_BORE", ref)
            extra["mixed_leads"][ref] = dict(
                holes_um={ref+"."+k: row for k,row in zip(card["pins"], lead, strict=True)},
                parameters=card["parameters"], source=card["source"], scope=card["scope"])
        elif lead:
            tsm[ref] = {}
            if phase or mpn in plugs:
                spec = card["parameters"]
                diameter = spec.get("pin_diameter_um")
                section = spec.get("pin_section_um")
                circular = mpn in plugs and diameter and diameter > 0 and not section
                square = not diameter and section and len(section) == 2 and section[0] == section[1] > 0
                offset = spec.get("row_offset_um", 0) if mpn in plugs else 0
                check(spec["pitch_um"] > 0 and spec["pin_length_um"] > 0 and (square or circular)
                      and all(y == row == offset and z - x == spec["pitch_um"]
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
        if usb:
            # Assembly::add supplies these two reserves for every native stock
            # part. Neither is a manufacturer tolerance or a post-fit guarantee.
            check(type(pkg["court"]) is int and type(pkg["tolerance"]) is int
                  and pkg["court"] >= 200 and pkg["tolerance"] >= 50,
                  "E_USB_ENVELOPE", ref)
        spans[ref] = pkg["court"] + pkg["tolerance"]
        check(ref in body_offsets or not any(pkg.get("body_offset") or []), "E_SCOPE_BODY_OFFSET", ref)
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
            if usb:
                j = int(pin) - 1
                mode = card["roles"][j]
                expected = ("nc" if mode == "nc" else "unused") if pin not in p["bind"] else (
                    "source" if mode.startswith("source(") else
                    {"ground":"source", "ground_in":"ground", "io":"signal", "power_in":"power"}.get(mode,mode))
                check(role == expected and land_id == pin and xy + land["size"] == card["pads_um"][j]
                      and land["rect"] is True and not any(land.get(k) for k in
                      ("pth_um","vip_um","chamfer_um","extra_copper_um")), "E_USB_SITE", key)
            if controller:
                lead = extra["mixed_leads"][ref]["holes_um"][key] if ref in extra["mixed_leads"] else None
                check(land.get("pth_um") == lead and not land.get("chamfer_um")
                      and not land.get("paste_windows_um") and not land.get("extra_copper_um")
                      and land["rect"] is (not lead and card["package"] != "BGA"),
                      "E_MIXED_LAND", key)
                ep = card.get("ep", {})
                if pin == str(ep.get("pin")):
                    if source.get("mode") == "ddr_controller" and "vip_um" not in ep:
                        check(not land.get("vip_um"), "E_EP_DRAWING", key)
                        ep = dict(ep, vip_um=[])
                        land = dict(land, vip_um=[])
                    check(land["vip_um"] == ep["vip_um"] and land["paste"] == [ep["paste_square_um"]]*2
                          and sorted(rb.pose(positions[ref], xy[0]+x, xy[1]+y, *land["paste"])
                                     for x,y in land["paste_offsets"]) == sorted(windows),
                          "E_EP_DRAWING", key)
                    for x,y,tool,bore,size in ep["vip_um"]:
                        a = rb.pose(positions[ref], xy[0]+x, xy[1]+y)[0]
                        via, who = geometry["holes"][a]
                        check(a not in extra["fixed"] and who == net
                              and (via["tool"],via["finished"],via["land"]) == (tool,bore,size)
                              and via["vip"] and via["filled"] and via["capped"], "E_VIP_DRAWING", key)
                        extra["fixed"][a] = key
                else:
                    check(not land.get("vip_um") and not land.get("paste_offsets")
                          and (lead or windows == [rb.pose(positions[ref], *xy, *land["paste"])]),
                          "E_MIXED_WINDOW", key)
            if phase or mpn in plugs:
                check(land_id == pin and xy == card["pads_um"][int(pin)-1][:2]
                      and land.get("pth_um") == lead and not land.get("chamfer_um")
                      and (land["rect"] is (not lead)), "E_PHASE_SITE", key)
            check(not land.get("smd"), "E_SCOPE_MASK_DEFINED", key)
            ext = {a - b for a, b in zip(land["mask"], land["size"], strict=True)}
            check(len(ext) == 1, "E_MASK_SHAPE", key)
            delta = ext.pop()
            if "peripheral_opening_um" in card and int(pin) != card["ep"]["pin"]:
                m = card["peripheral_opening_um"]
            if (source or {}).get("fine_stock") and land["rect"]:
                m = max(m, 40)
            check(delta in (2 * m, 100) and delta >= 2 * m, "E_MASK_EXPANSION", key)
            if controller:
                check(delta == 2 * m, "E_MIXED_MASK", key)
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
                if not controller:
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
    if controller:
        check(extra["fixed"] == geometry.get("fixed", {}) and
              {k for card in extra["mixed_leads"].values() for k in card["holes_um"]}
              == set(geometry.get("leads", {}).values()), "E_TERMINAL_DRILLS")
    if usb:
        if "attachment" in source["electrical"]:
            from usb_panel import side_entry
            extra["panel"] = side_entry(d, port, records[port["mpn"]], source, root)
        else:
            from port_fit import locating_posts
            extra["locators"] = locating_posts(d, port, records[port["mpn"]], source, root)
    if power or phase or controller or usb:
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
        polarity={ref: names for ref, mpn in d["schematic"]["bom"].items()
                  if len(names := records[mpn]["functions"]) == 2 and set(names) == {"A", "K"}},
        legacy=previous, **extra,
    )


def minimum_web(shapes):
    """Exact distance on the same aperture polygons as the readback.

    A gap smaller than the current upper bound implies both envelope
    separations are no larger than that bound. Query a conservative box,
    then evaluate the actual polygons. Keep coincident pairs by index.
    """
    if len(shapes) < 2:
        return None
    tree = sh.STRtree(shapes)
    best = shapes[0].distance(shapes[1])
    for i, shape in enumerate(shapes[:-1]):
        if best == 0:
            break
        x, y, u, v = shape.bounds
        margin = best + 1e-6
        box = sh.box(x - margin, y - margin, u + margin, v + margin)
        for j in tree.query(box):
            if j > i:
                best = min(best, shape.distance(shapes[j]))
    return best


def land_report(p, spec, expansion_limit, web_limit):
    """Margins on the same pad set already matched to mask and stencil films."""
    report = {}
    policy = spec["policy"]
    pressure = policy["registration"] + policy["etch"]
    for ref, proof in p["drawings"].items():
        names = [k for k in p["pads"] if k.split(".")[0] == ref]
        check(len(names) == proof["pin_count"] > 1, "E_WINDOW_COUNT", ref)
        web = minimum_web([rb.geometry(p["masks"][k]) for k in names])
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


def pair_distances(objects):
    """Same GEOS calculation and pair order as combinations, with O(n) scratch."""
    if len(objects) < 2:
        return
    vectors = np.asarray([axis for _, axis in objects], dtype=object)
    for i, (key, axis) in enumerate(objects[:-1]):
        row = sh.distance(axis, vectors[i + 1:]).tolist()
        for j, value in enumerate(row, i + 1):
            yield key, objects[j][0], value


def mask_data(d, files, p):
    contacts = rb.unique([(v["net"], v) for v in d["contacts"]])
    b = d["board"]
    n = len(b["copper"])
    policy = rb.read(files["process.json"])["policy"]
    dam = b["rules"].get("mask_dam_um", policy["mask_bridge"])
    check(type(dam) is int and policy["mask_bridge"] <= dam <= 5000, "E_MASK_DAM_RULE")
    via_windows = rb.through_openings(d, leads=p.get("leads"))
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
        check(openings.keys().isdisjoint(via_windows), "E_DUPLICATE_WINDOW")
        openings.update(via_windows)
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
    faces = {}
    for i in masks:
        axes = [rb.core(c) for c, _ in masks[i].values()]
        windows = [rb.geometry(c) for c in paste[i]]
        faces[i] = dict(
            openings=len(axes), windows=len(windows),
            mask_dam_um=min((v-r-s for r,s,v in pair_distances([(r,x) for x,r in axes])), default=None),
            paste_gap_um=minimum_web(windows),
        )
    web = min((v["mask_dam_um"] for v in faces.values() if v["mask_dam_um"] is not None), default=None)
    clearance = min((v["paste_gap_um"] for v in faces.values() if v["paste_gap_um"] is not None), default=None)
    check(
        web is not None and web >= dam and clearance is not None and clearance > 0,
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
            **({"faces":faces} if "mounts" in p else {}),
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


def ball_geometry(p, geo, *, device_spacing=False):
    """Use exact centreline/radius offsets for the circular pads and drilled holes."""
    pads = p["pads"]
    balls = {k: v for k, v in p["shaped"].items() if v[1] == "round"}
    through = set(geo.get("leads", {}).values())
    solids = {
        k: rb.core(p["shaped"].get(k, flash(v[1], v[2], v[3])))
        for k, v in pads.items() if k not in through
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
    for a, b, separation in pair_distances([(k, x) for k, (x, _) in solids.items()]):
        if pads[a][0] != pads[b][0]:
            continue
        gap = separation - solids[a][1] - solids[b][1]
        nearest["green_pad_spacing_um"] = min(nearest.get("green_pad_spacing_um", gap), gap)
        if device_spacing and a.rsplit(".", 1)[0] == b.rsplit(".", 1)[0]:
            nearest["device_spacing_um"] = min(nearest.get("device_spacing_um", gap), gap)
        if pads[a][-1] != pads[b][-1]:
            key = "smd_smd_different_net_um"
            nearest[key] = min(nearest.get(key, gap), gap)
        if a in balls and b in balls and a.split(".")[0] == b.split(".")[0]:
            nearest["bga_gap_min_um"] = min(nearest.get("bga_gap_min_um", gap), gap)
            nearest["bga_pitch_min_um"] = min(nearest.get("bga_pitch_min_um", separation), separation)
    return dict(count=len(balls), bga_pad_min_um=min(c[2] for c in balls.values()), **nearest)


def perimeter_margin(p, geo):
    """All barrel centres, regardless of net, must lie outside every installed ball field."""
    groups = {}
    for key, c in p["shaped"].items():
        if c[1] == "round":
            groups.setdefault(key.rsplit(".", 1)[0], []).append(c[4])
    check(groups and geo["holes"], "E_PERIMETER")
    margins = []
    for sites in groups.values():
        xs, ys = zip(*sites, strict=True)
        left, right, low, high = min(xs), max(xs), min(ys), max(ys)
        margins.append(min(max(left-x, x-right, low-y, y-high) for x, y in geo["holes"]))
    return min(margins)


def plane_necks(boundaries):
    """Measure the clear flashes actually parsed from each negative plane.

    A dark annulus inside an antipad is not part of the plane. It must
    not be used to lengthen the remaining strip of plane copper.
    """
    rows = []
    for layer, (face, cuts) in sorted(boundaries.items()):
        dark, kind, width, height, (cx, cy), end = face
        check(dark and kind == "rect" and end is None, "E_PLANE_FACE")
        nearest = None
        holes = []
        for positive, style, dx, dy, at, target in cuts:
            check(not positive and style == "round" and dx == dy and dx > 0
                  and target is None, "E_PLANE_CUT")
            edge = min(width / 2 - abs(cx - at[0]), height / 2 - abs(cy - at[1])) - dx / 2
            if nearest is None or edge < nearest["width_um"]:
                nearest = dict(width_um=edge, at_um=at, other_um=None)
            holes.append((at, dx))
        for ((a, dia), (b, other)) in combinations(holes, 2):
            web = dist(a, b) - (dia + other) / 2
            if web < nearest["width_um"]:
                nearest = dict(width_um=web, at_um=a, other_um=b)
        if nearest is not None:
            rows.append(dict(layer=layer, cut_count=len(holes), **nearest))
    return rows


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
    via_land_to_mask = []
    slits = []
    cavities = []
    cavity_radius = 87.5 if b["copper"] == [70, 70] else 63.5
    dimensions = []
    ball = (ball_geometry(p, geo, device_spacing=bool(b["rules"].get("ground_pour_pitch_um")))
            if any(v[1] == "round" for v in p.get("shaped", {}).values()) else {})
    if ball and b["rules"].get("pth_file_diameter") == "finished":
        ball["barrel_outside_ball_centres_um"] = perimeter_margin(p, geo)
        ball["component_holes"] = len(geo.get("leads", {})) + len(geo.get("fixed", {}))
    smd = {(layer, at) for layer, at, *_ in p["pads"].values()
           if at not in geo.get("leads", {})} if ball else set()
    drilled = np.asarray([sh.Point(at) for at in holes], dtype=object)
    exposed = ({rb.via_label(tuple(v["at"])): tuple(v["at"])
                for r in d["routes"] for v in r["vias"]}
               if "through_opening_um" in b["rules"] else {})
    min_edge = min(x.distance(geo["outline"].boundary) for x in geo["metal"].values())
    for i, items in geo["items"].items():
        if str(i) in b["planes"]:
            for at, (v, net) in holes.items():
                if net != b["planes"][str(i)]:
                    gap.append(
                        ((v["anti"] - v["land"]) / 2, i, net, b["planes"][str(i)])
                    )
                    drill_clear.append((v["anti"] - v["tool"]) / 2)
        else:
            board = geo["metal"][i]
            for island in sh.get_parts(board):
                for ring in island.interiors:
                    void = sh.Polygon(ring).difference(board)
                    if not void.is_empty and void.buffer(-cavity_radius).is_empty:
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
                elif str(i) not in b["planes"] and 1e-6 < clear < b["gap"] - 1e-6:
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
            distances = sh.distance(shape, drilled).tolist()
            for (at, (via, owner)), separation in zip(holes.items(), distances, strict=True):
                if at in geo.get("leads", {}) or p.get("fixed", {}).get(at) == label:
                    continue
                if exposed.get(label) == at:
                    check(net == owner and opening == flash(at,b["rules"]["through_opening_um"]),
                          "E_VIA_WINDOW", label)
                    continue
                if exposed:
                    via_land_to_mask.append(separation - r - via["land"] / 2)
                tent.append(separation - r - via["tool"] / 2)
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
    if not tent:
        check(holes and holes.keys() == geo.get("leads", {}).keys() and not exposed
              and all(not r["vias"] for r in d["routes"]), "E_TENT_MEASUREMENT")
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
        **({"min_via_land_to_other_mask_um":min(via_land_to_mask)} if exposed else {}),
        min_tent_clear_um=min(tent, default=None),
        **({"tent_scope": "all_drills_are_component_leads"} if not tent else {}),
        drill_foreign_clear_um=min(drill_clear),
        **(dict(plane_necks=plane_necks(geo["plane_art"]))
           if {"artwork_inspection", "through_inspection"}.intersection(b["rules"]) else {}),
        open_slits=slits,
        cavities=cavities,
        min_edge_um=min_edge,
        **(dict(ball_expansions_um=sorted({p["pads"][k][4] for k,v in p["shaped"].items() if v[1]=="round"}),
                other_expansions_um=sorted({v[4] for k,v in p["pads"].items() if k not in p["shaped"] or p["shaped"][k][1]!="round"}
                        | {(c["opening_um"]-c["copper_um"])/2 for c in d["contacts"]}))
           if b["rules"].get("ground_pour_pitch_um") else {}),
        mask_expansions_um=sorted(
            {x[4] for x in p["pads"].values()}
            | {(c["opening_um"] - c["copper_um"]) / 2 for c in d["contacts"]}
        ),
        min_smd_um=min(min(c[2:4]) for c in p["pads"].values()),
        min_package_gap_um=min(
            x.distance(z) for (i, x), (j, z) in combinations(p["bodies"].values(), 2) if i == j
        ),
    )


PRESSURE = dict(
    xy_each_um=50, tool_plus_um=75
)  # carrier/project/drill.rs, not a vendor limit


def access_policy(d):
    """Rebuild the jig from the declaration, separately from the contact solver."""
    source = d.get("source", {})
    if source.get("op") != "module_assembly" or "access" not in source:
        return dict(rb.POLICY, face="both", no_access=[])
    spec = source["access"]
    check(isinstance(spec, dict) and spec and set(spec) <= {"face","nets","no_access"}, "E_PROBE_DECLARATION")
    face, names, regions = spec.get("face", "both"), spec.get("nets", []), spec.get("no_access", [])
    check(face in ("top", "bottom", "both") and isinstance(names, list) and len(names) <= 128
          and all(isinstance(k, str) and len(d["schematic"]["nets"].get(k, [])) >= 2 for k in names)
          and len(set(names)) == len(names) and isinstance(regions, list) and len(regions) <= 256,
          "E_PROBE_DECLARATION")
    for side, xy, size in regions:
        check(type(side) is int and side in (1, len(d["board"]["copper"]))
              and len(xy) == len(size) == 2
              and all(type(x) is int and abs(x) <= 500000 for x in xy)
              and all(type(x) is int and 2 <= x <= 30000 and x % 2 == 0 for x in size),
              "E_PROBE_DECLARATION")
    return dict(rb.POLICY, face=face, no_access=regions)


def drilling(d, candidate, geo, spec, required):
    """Bind the explicit declaration and closest witness. Never infer a policy from a pass."""
    raw = dict(d["fixture"])
    check(canonical(raw) == canonical(candidate["fixture"]), "E_DFT_FIXTURE_BIND")
    declared = "drill_pressure" in raw
    policy = raw.pop("drill_pressure", None)
    fields = {"drill_pressure_audit", "drill_rejections"} & candidate.keys()
    check(
        canonical(raw) == canonical(access_policy(d))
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
    # Same order as the native DFT search. Unplated mounting holes are
    # full-depth drill tools but must never enter electrical connectivity.
    tools = geo["holes"]
    if geo.get("mounts"):
        bare = {at: (dict(tool=dia, first=1, last=len(d["board"]["copper"])), None)
                for at, dia in geo["mounts"].items()}
        check(tools.keys().isdisjoint(bare), "E_MOUNT_DUPLICATE")
        tools = tools | bare
    for contact in d["contacts"]:
        net, at, face = contact["net"], contact["at"], contact["layer"]
        for xy, (v, owner) in tools.items():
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
        canonical(q) == canonical(access_policy(d)),
        "E_PROBE_POLICY",
    )
    f = rb.unique([(r["net"], r) for r in d["contacts"]])
    moving = {v["net"]: v["probe"] for v in d["routes"] if v["probe"]}
    targets = set(p["rails"]) | set(b["planes"].values())
    if d.get("source", {}).get("composition") and (d.get("mixed_cases") or d["source"]["op"] == "module_assembly"):
        graph = d["source"]["composition"]
        if d["source"]["op"] == "module_assembly":
            extra = {v["nets"][key] for v in graph["ir"]["hierarchy"]["instances"].values()
                     for key in v.get("test") or []}
        else:
            extra = {v["bind"]["P"] for v in graph["instances"] if v.get("module") == "probe"}
        check(extra == set(graph["ir"]["test"]), "E_PROBE_DECLARATION")
        if d["source"]["op"] == "module_assembly":
            extra.update(d["source"].get("access", {}).get("nets", []))
        listed = d.get("required_access", [])
        check(extra == set(listed) and len(listed) == len(extra)
              and extra <= d["schematic"]["nets"].keys(), "E_PROBE_DECLARATION")
        targets.update(extra)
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
        check(q["face"] == "both" or i == (1 if q["face"] == "top" else n), "E_PROBE_FACE", net)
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
                    if name == p.get("panel", {}).get("ref"):
                        from usb_panel import fitted
                        shape = fitted(p)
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
            for j, (at, dia) in enumerate(geo.get("mounts", {}).items()):
                gaps["unplated/" + str(j)] = dist(a, at) - (dia + tool_plus)/2 - hole_shift - radius
            for j, item in enumerate(paste[i]):
                gaps["paste/" + str(j)] = rb.geometry(item).distance(point) - tip - 10
            for j, (layer, center, size, *_) in enumerate(
                b["rules"].get("no_body", [])
            ):
                if layer == i:
                    gaps["forbidden/" + str(j)] = (
                        rb.rect(center, *size).distance(point) - radius
                    )
            for j, (layer, center, size) in enumerate(q["no_access"]):
                if layer == i:
                    gaps["excluded/" + str(j)] = rb.rect(center, *size).distance(point) - radius
            results.setdefault(net, dict(at_um=a, layer=i))[label] = dict(
                minimum_um=min(gaps.values()),
                feature=min(gaps, key=gaps.get),
                checks=len(gaps),
            )
    return results


def eight_layer(d, source, root):
    """Reconstruct stock and nominal square-grid drill ranking from the signed catalog."""
    library = Path(root) / "library"
    b = d["board"]
    device = rb.reference(library / "bga/parts.json")["interfaces"]["mcu"]
    vendor = source["laminate"]["vendor"]
    opened, basic = vendor in OPEN_BOOKS, vendor == BASIC
    if opened:
        book, digest = open_via_book(library,source,device)
        target = book["design"]
    else:
        path = library / "laminate/eight_layer.json"
        book = rb.reference(path)
        digest = rb.sha(path.read_bytes())
        check(book["schema"] == "NextPCBLaminateCandidates/1"
              and book["qualified"] is False
              and source.get("stock_provenance") == dict(
                  sources=book["sources"], scope=book["scope"], sha256=digest), "E_STOCK")
    limits = book["supplier"]
    pct = limits["board_tolerance_pct"]
    fits = []
    for row in book["choices"]:
        copper, core = row["copper_um"], row["dielectric_um"]
        total, t = sum(copper + core), row["nominal_board_um"]
        check(len(copper) == 8 and len(core) == 7 and copper == copper[::-1]
              and core == core[::-1] and min(copper + core) > 0, "E_STOCK")
        if (100 - pct) * t <= total * 100 <= (100 + pct) * t:
            fits.append((t * (100 + pct) // 100 - total, row))
    check(fits, "E_STOCK")
    room, stock = max(reversed(fits), key=lambda r: r[0])
    check(canonical(stock) == canonical(source["laminate"])
          and stock["vendor"] == (vendor if opened else "NextPCB")
          and stock["entry"] in book["sources"], "E_STOCK")
    ref = rb.reference(library / "hdi/parts23.json")["ML23"]
    opening = device["package"]["lands"]["ball"]["mask"][0]
    pitch, dam = device["pitch_um"], ref["mask_bridge"]
    # The controller deck starts with 120 um line/space. Recompute the
    # single-trace corridor using the catalog, not the returned clearance.
    line = max(device["pad_trace_recommended_um"], 120)
    diameter = device["package"]["lands"]["ball"]["size"][0]
    maximum = (pitch - line - diameter) // 2
    extra = {}
    if opened:
        opening = target["ball_mask_um"]
        gap = max(120, target["minimum_gap_um"], limits["gap_um"])
        parts = [p for p in b["parts"] if p["mpn"] == device["mpn"]]
        check(len(parts) == 1 and b["process"] == "ML23" and stock["finish"] == "ENIG"
              and stock["mask"] == "both" and stock["copper_um"] == [35]*8
              and line >= limits["line_um"] and gap <= maximum, "E_STOCK")
        part = parts[0]
        expected = deepcopy(device["package"])
        expected["lands"]["ball"]["mask"] = [opening]*2
        expected["source"].update(mask_revision=target["revision"],mask_card_sha256=digest)
        package = part["package"]
        land = package["lands"]["ball"]
        original = expected["lands"]["ball"]
        check(package["source"] == expected["source"] and
              all(land[k] == original[k] for k in ("mask","size","paste")),
              "E_MASK_REVISION")
        eligible = {part["bind"][key] for key,pin in device["balls"].items()
                    if pin["role"] == "power" and pin["name"] == target["terminal_supply"]}
        want = dict(through_opening_um=target["via_opening_um"],
                    plane_web_um=target["plane_web_um"], plane_fanout=sorted(eligible),
                    drill_reserve_um=max(0, limits["drill_spacing_um"]-ref["hole_gap"]),
                    mask_dam_um=limits["actual_dam_min_um"])
        if basic:
            check(target["via_field"] == "perimeter" and target["pth_file_diameter"] == "finished"
                  and "plane_fanout" not in b["rules"]
                  and not b.get("npth") and not b.get("mounts")
                  and stock["board_tolerance_pct"] == pct
                  and stock["outer_starting_copper_oz"] == 0.5, "E_BASIC_SCOPE")
            del want["plane_fanout"]
            want["pth_file_diameter"] = "finished"
            # Rebuild the centre-distance floor from the two delivery
            # limits and the frozen probe stress, independently of layout.
            tool,bore,_ = b["through_um"]
            pressure = source["fixture"]["drill_pressure"]
            check(canonical(pressure) == canonical(dict(tool_plus_um=75, xy_each_um=50)),
                  "E_DRILL_PRESSURE")
            # Both cited schedules specify the same positive bore tolerance.
            # Do not reuse the bore tolerance for the drill tool or vice versa.
            check(limits["finished_upper_deviation_um"] == 100, "E_BASIC_SCOPE")
            cutter = 2*ceil(pressure["tool_plus_um"]/2)
            largest = bore + max(cutter, limits["finished_upper_deviation_um"])
            centre = max(limits["drill_spacing_um"] + tool + cutter,
                         limits["finished_spacing_same_um"] + largest,
                         limits["finished_spacing_different_um"] + largest)
            stressed = centre + 2*hypot(pressure["xy_each_um"], pressure["xy_each_um"])
            want["drill_reserve_um"] = max(0, ceil(stressed)-tool-ref["hole_gap"])
        check(len(eligible)==1 and eligible <= set(b["planes"].values())
              and b["ground"] not in eligible
              and target["plane_web_um"] >= max(limits["line_um"],ref["min_line"])
              and canonical({k:b["rules"].get(k) for k in want}) == canonical(want), "E_OPEN_VIA_POLICY")
        extra = dict(via_opening_um=target["via_opening_um"], mask_dam_um=limits["actual_dam_min_um"])
        if basic:
            extra.update(via_field="perimeter", pth_file_diameter="finished")
    else:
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
        if opened:
            lo,hi = limits["mechanical_drill_um"]
            via = extra["via_opening_um"]
            check(lo <= tool <= hi and tool >= ref["min_tool"]
                  and not tool % limits["drill_step_um"]
                  and tool-bore == 2*target["nominal_plate_um"] and tool < via <= land,
                  "E_OPEN_VIA_DESIGN")
            if basic:
                # The grid-centre counterfactual stays in considered. No shared
                # dogbone is authorized. Actual clearances use the plated CAM.
                check(via == bore + limits["via_opening_over_finished_um"]
                      and (land-via)/2 >= limits["solder_mask_coverage_um"]
                      and (opening-diameter)/2 >= limits["solder_mask_min_clearance_um"]
                      and pitch-opening >= extra["mask_dam_um"] >= limits["solder_mask_min_web_um"],
                      "E_OPEN_VIA_DESIGN")
            else:
                check(via == tool+limits["via_opening_over_drill_um"]
                      and hypot(pitch/2,pitch/2)-(opening+via)/2 >= extra["mask_dam_um"],
                      "E_OPEN_VIA_DESIGN")
        records.append(dict(through_um=sizes, annulus=annulus, opening=clearance,
                            foreign_copper=foreign, finished=finished))
        if annulus and finished and (basic or (clearance and foreign)):
            allowed.append(((bore, land - tool), sizes))
    check(allowed and max(reversed(allowed), key=lambda a: a[0])[1] == b["through_um"]
          and canonical(source.get("drill_design")) == canonical(dict(
              through_um=b["through_um"], considered=records, pitch_um=pitch, opening_um=opening,
              dam_um=dam, minimum_ring_um=ring, tolerance_status="unverified",
              nominal_headroom_um=room, **extra)), "E_DRILL_DESIGN")
    return dict(sha256=digest, stock=stock, supplier=limits, qualified=False)


def declaration(d, source, root):
    b = d["board"]
    if "fine_stock" in source or "ground_pour_pitch_um" in b["rules"]:
        from fine_stock import declaration as fine_declaration
        return fine_declaration(d, source, root)
    if b["process"] == "ML23" and len(b["copper"]) == 8:
        flags = {"plane_fanout","plane_web_um","mask_dam_um","through_opening_um"}
        vendor = (source.get("laminate") or {}).get("vendor")
        if vendor == "APTPCB" or "ground_fill_width_um" in b["rules"]:
            from heavy_stock import foil_declaration
            return foil_declaration(d, source, root)
        check(bool(flags.intersection(b["rules"])) == (vendor in OPEN_BOOKS)
              and (vendor == BASIC or "pth_file_diameter" not in b["rules"]), "E_OPEN_VIA_POLICY")
    if (len(b["copper"]) == 4 and b["process"] == "ML23" and max(b["copper"]) > 35
            and (d.get("source") or {}).get("copper_um") is not None):
        from heavy_stock import declaration as heavy_declaration

        name = source.get("laminate") or {}
        check(name.get("copper_um") == b["copper"] and name.get("dielectric_um") == b["dielectric"],
              "E_STOCK_BIND")
        raw = (Path(root) / "library/laminate/four_heavy.json").read_bytes()
        check(source.get("stock_provenance", {}).get("sha256") == rb.sha(raw), "E_STOCK")
        return heavy_declaration(d, source, root)
    if len(b["copper"]) == 6 and b["process"] == "ML":
        if "stock" in source:
            from heavy_stock import declaration as heavy_declaration

            return heavy_declaration(d, source, root)
        check(not any(k in source for k in ("laminate", "stock_provenance", "drill_design")),
              "E_HEAVY_SOURCE")
        return None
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
        surface = {(35, 35): "two_layer.json", (70, 70): "two_layer_heavy.json"}
        filename = surface.get(tuple(b["copper"]))
        check(filename is not None, "E_STOCK")
        raw = (Path(root) / "library/laminate" / filename).read_bytes()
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
        path = Path(root) / "library/laminate/choices.json"
        if "board_tolerance_pct" in name:
            from mcu_fab_052 import KNOWN_STACKS
            path = path.with_name("four-layer-options.json")
            table = rb.reference(path)
            ref, nominal, h, er = KNOWN_STACKS[tuple(b["dielectric"])]
            check(table["schema"] == "FourLayerWindow/1" and table["source"] ==
                  "https://aptpcb.com/en/pcb/multi-layer-laminated-structure"
                  and table["capabilities"] == "https://aptpcb.com/en/capabilities/rigid-pcb"
                  and ref == f"APTPCB-4L-{name['entry']:02d}" and nominal == name["nominal_board_um"]
                  and (h, er) == (name["face_um"],name["face_er"]) and name["core_er"] == 4.6
                  and name["board_tolerance_pct"] == 10 and name["residual_inner_pct_min"] == 60
                  and name["through_um"] == [390,350,650]
                  and {20:([70,35,35,70],150),23:([35]*4,125)}.get(name["entry"])
                  == (b["copper"], name["outer_min_um"]) and name["inner_min_um"] == 125
                  and min(b["line"], b["gap"]) >= max(name["outer_min_um"], name["inner_min_um"]),
                  "E_STOCK_FOIL_OR_THICKNESS")
        raw = path.read_bytes()
        chosen = rb.read(raw)
        check(
            name in chosen["choices"]
            and name["vendor"] == "APTPCB"
            and source.get("stock_provenance")
            == dict(source=chosen["source"], scope=chosen["scope"], sha256=rb.sha(raw)),
            "E_STOCK",
        )
    return dict(sha256=rb.sha(raw), stock=name)


def open_via_margins(b, profile, details, info, policy, ordinary, stressed, risks):
    """The submitted tool, finished-bore model and supplier tolerances are separate quantities."""
    stock, limits = profile["stock"], profile["supplier"]
    tool,bore,land = b["through_um"]
    lo,hi = limits["mechanical_drill_um"]
    opening = b["rules"]["through_opening_um"]
    check(min(b["size"]) > limits["size_gt_um"] and max(b["size"]) <= limits["size_max_um"],
          "E_FACTORY_SIZE")
    depth = stock["nominal_board_um"] * (1 + limits["board_tolerance_pct"]/100)
    ordinary.update(
        tool_um=min(tool-lo,hi-tool),
        annulus_um=(land-tool)/2-limits["one_oz_annulus_min_um"],
        drill_pair_um=details["hole_gap_um"]-max(policy["hole_gap"],limits["drill_spacing_um"]),
        supplier_edge_um=details["min_edge_um"]-limits["edge_min_um"],
        supplier_mask_dam_um=details["mask_dam_um"]-limits["actual_dam_min_um"],
        supplier_line_um=details["min_trace_um"]-limits["line_um"],
        supplier_gap_um=details["min_copper_um"]-limits["gap_um"],
        via_land_other_mask_um=details["min_via_land_to_other_mask_um"]-policy["mask_bridge"],
        opening_over_tool_um=(opening-tool)/2,
        opening_inside_land_um=(land-opening)/2,
        aspect_margin=policy["aspect_milli"]/1000-depth/tool,
    )
    if stock["vendor"] == BASIC:
        # All routed drills are uniform. Convert the tool-edge distances
        # measured by ball_geometry to finished-edge distances only here.
        ball = details["ball_geometry"]
        check(not ball["component_holes"], "E_BASIC_SCOPE")
        check(ball["barrel_outside_ball_centres_um"] > 0, "E_PERIMETER")
        for name, key in (("same", "via_same_net_um"), ("different", "hole_different_net_um")):
            if key in ball:
                metric = "finished_spacing_"+name+"_um"
                ordinary[metric] = ball[key] + tool - bore - limits[metric]
                stressed[metric] = ordinary[metric] - 76 - 2*hypot(50,50)
                stressed["upper_bore_"+metric] = (ordinary[metric]
                    - limits["finished_upper_deviation_um"] - 2*hypot(50,50))
        ordinary["aspect_margin"] = min(ordinary["aspect_margin"], limits["max_tool_aspect"]-depth/tool)
        ordinary["via_mask_coverage_um"] = (land-opening)/2-limits["solder_mask_coverage_um"]
        ordinary["nominal_ball_clearance_um"] = (
            (ball["bga_pitch_min_um"] - ball["bga_pad_min_um"] - b["line"])/2 - b["gap"])
    else:
        ordinary["smd_um"] = details["min_smd_um"]-limits["smd_min_um"]
    # Only distinct windows contribute to these values. The nominal central window is intentional.
    ordinary["other_mask_to_tool_um"] = ordinary.pop("tent_um")
    stressed["other_mask_to_tool_um"] = stressed.pop("tent_um")
    stressed["supplier_drill_pair_um"] = ordinary["drill_pair_um"] - 2*hypot(50,50) - 75
    stressed["exposed_hole_um"] = (opening-tool-75)/2 - hypot(50,50) - hypot(15,15)

    # Unattached supplier figures and a self-cited URL cannot qualify this window.
    # Only a matching independently reviewed extract and its source can supply a limit.
    def guaranteed(key, meaning):
        residual = key == "residual_inner_pct_min"
        value = (stock if residual else limits).get(key)
        if value is None:
            return None
        refs = limits.get("window_sources")
        ref = refs.get(key) if isinstance(refs, dict) else None
        check(stock["vendor"] == "AISLER"
              and type(value) in (int, float) and 0 <= value <= (100 if residual else tool)
              and isinstance(ref, dict) and ref.get("entry") == stock["entry"]
              and ref.get("through_um") == b["through_um"]
              and isinstance(ref.get("url"), str) and ref["url"].startswith("https://community.aisler.net/")
              and isinstance(ref.get("locator"), str) and ref["locator"].strip(),
              "E_UNSUPPORTED_GUARANTEE", key)
        digest = ref.get("sha256")
        check(isinstance(digest, str) and len(digest) == 64
              and all(x in "0123456789abcdef" for x in digest), "E_UNSUPPORTED_GUARANTEE", key)
        # This directory belongs to the auditor. Never resolve a caller-provided path.
        base = Path(__file__).resolve().with_name("open_via_sources")
        raw, review = base / (digest + ".raw"), base / (digest + ".json")
        check(base.resolve() == base and not base.is_symlink()
              and all(p.is_file() and not p.is_symlink() for p in (raw, review, review.with_suffix(".sha256")))
              and rb.sha(raw.read_bytes()) == digest, "E_UNSUPPORTED_GUARANTEE", key)
        scope = {k: v for k, v in stock.items() if k != "residual_inner_pct_min"}
        claim = dict(source=ref, stack=scope, through_um=b["through_um"], opening_um=opening,
                     finish="open_both_sides", quantity=key, value=value, meaning=meaning)
        evidence = rb.reference(review)
        check(isinstance(evidence, dict) and evidence.get("schema") == "ReviewedOpenViaLimits/1"
              and isinstance(evidence.get("limits"), list)
              and any(canonical(row) == canonical(claim) for row in evidence["limits"]),
              "E_UNSUPPORTED_GUARANTEE", key)
        return value

    residual = guaranteed("residual_inner_pct_min",
                          "explicit_no_inner_minimum" if stock.get("residual_inner_pct_min") == 0
                          else "minimum_each_inner_layer_pct_of_board_area")
    if residual is None:
        risks.append("UNVERIFIED_INNER_COPPER_REQUIREMENT")
    else:
        ordinary["inner_pp"] = 100*min(info["copper_fraction"][i] for i in range(2,len(b["copper"]))) - residual
    xy = guaranteed("hole_xy_um", "max_per_axis_drill_to_land_um")
    plus = guaranteed("drill_diameter_tolerance_um", "max_positive_drill_diameter_error_um")
    wall = guaranteed("plating_um", "nominal_radial_drill_to_bore_loss_um")
    minimum = guaranteed("guaranteed_finished_min_um", "minimum_open_finished_bore_um")
    shift = guaranteed("mask_registration_um", "max_radial_mask_to_copper_um_unadjusted_openings")
    if None in (xy,plus,wall,minimum):
        risks.append("UNVERIFIED_PLATING_AND_POSITION")
    if wall is not None:
        check(0 < 2*wall < tool, "E_HOLE_WINDOW")
        ordinary["nominal_bore_match_um"] = -abs(tool-2*wall-bore)
    if minimum is not None:
        check(0 < minimum <= bore, "E_HOLE_WINDOW")
        ordinary["minimum_bore_um"] = minimum-b["min_finished_um"]
    if None not in (xy,plus):
        ordinary["registered_annulus_um"] = (land-tool-plus)/2-hypot(xy,xy)-policy["ring"]
        ordinary["registered_clearance_um"] = details["drill_foreign_clear_um"]-plus/2-hypot(xy,xy)-b["gap"]
    if shift is None:
        risks.append("UNVERIFIED_MASK_REGISTRATION")
    else:
        ordinary["registered_mask_um"] = min(min(details["mask_expansions_um"]),
                                             details["mask_foreign_clear_um"])-shift
        if None not in (xy,plus):
            ordinary["registered_opening_um"] = (opening-tool-plus)/2-hypot(xy,xy)-shift


def tent_applicable(d, metrics):
    if metrics["min_tent_clear_um"] is not None:
        return True
    check(metrics.get("tent_scope") == "all_drills_are_component_leads"
          and all(not r["vias"] for r in d["routes"]), "E_TENT_MEASUREMENT")
    return False


def margins(d, source, details, info, mask, prints, root=".", *, package=None, stitch_base=None):
    b = d["board"]
    n = len(b["copper"])
    check(b.get("process") == "ML23" or (n in (6, 8) and b.get("process") == "ML"),
          "E_WINDOW_PROCESS")
    profile = declaration(d, source, root)
    tool, bore, land = b["through_um"]
    if n in (6, 8) and b["process"] == "ML":
        policy = rb.reference(Path(root) / "library/hdi/index.json")["entries"]["ML"]
    else:
        policy = rb.reference(Path(root) / "library/hdi/parts23.json")["ML23"]
    tol = 8 * ulp(float(max(b["size"])))
    public = public_common(package, stitch_base=stitch_base)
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
    tent = tent_applicable(d, details)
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
        **(dict(tent_um=details["min_tent_clear_um"] - shift - hypot(15, 15) - 75 / 2) if tent else {}),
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
        **(dict(tent_um=details["min_tent_clear_um"] - policy["registration"]) if tent else {}),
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
    # Include the physical plane and etch margins in the joint design
    # window itself, before deciding whether the drawing has a solution.
    if profile and ("fine_screen" in profile or "through_inspection" in b["rules"]):
        # Use the chosen shop's conductor limit, including the adverse unit
        # column, on copper that is not represented as a routed stroke.
        shop = profile["supplier"]
        if "fine_screen" in profile:
            limits = [25.4 * max(a, c) for a, c in zip(
                shop["inner_line_gap_mil"], shop["outer_base_18_line_gap_mil"], strict=True)]
        else:
            limits = [max(a, 25.4 * c) for a, c in zip(
                shop["finished_line_gap_um"], shop["finished_line_gap_mil"], strict=True)]
            ordinary.update(
                etched_line_um=details["min_trace_um"] - 2 * policy["etch"] - max(1000 * line, limits[0]),
                etched_gap_um=details["min_copper_um"] - 2 * policy["etch"] - max(1000 * gap, limits[1]),
            )
        web = min((r["width_um"] for r in details["plane_necks"]), default=None)
        if web is not None:
            ordinary["etched_plane_web_um"] = web - 2 * policy["etch"] - max(1000 * line, limits[0])
            ordinary["declared_plane_web_um"] = web - b["rules"].get("plane_web_um", policy["min_line"])
    if not profile:
        risks.append("NO_REFERENCED_BUILDUP")
    elif "fine_screen" in profile:
        from fine_stock import margins as fine_margins
        fine_margins(d,profile,details,info,thermal,policy,ordinary,stressed,failed,risks,tol,package,public)
    elif (n == 6 and b["process"] == "ML") or (n in (4, 8) and "screen" in profile):
        from heavy_stock import margins as heavy_margins

        heavy_margins(b, profile, details, info, thermal, policy, ordinary, stressed,
                      failed, risks, tol)
        if n == 8:
            if package is None or "through_inspection" not in b["rules"]:
                risks.extend(["UNVERIFIED_PLATING_AND_POSITION", "UNVERIFIED_MASK_REGISTRATION"])
            else:
                from heavy_stock import receiving_window

                # Includes an independent, re-read CAM instruction. A library
                # default alone cannot establish the limits for this revision.
                receiving_window(b, profile, details, policy, ordinary, failed, tol)
    elif n == 8 and profile["stock"]["vendor"] in OPEN_BOOKS:
        open_via_margins(b, profile, details, info, policy, ordinary, stressed, risks)
        if "minimum_bore_um" in ordinary:
            ordinary["minimum_bore_um"] = min(ordinary["minimum_bore_um"],
                profile["supplier"]["guaranteed_finished_min_um"]-1000*public["min_finished_via_mm"])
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
        # Both 1.6 mm AISLER ENIG rules exclude tented vias. The parser has
        # already matched the actual mask artwork on each face to the deck.
        if any(r["vias"] for r in d["routes"]):
            opening = rb.through_opening(b)
            if opening is None:
                failed.append("UNSUPPORTED_TENTED_VIA")
            else:
                ordinary["other_mask_to_tool_um"] = ordinary.pop("tent_um")
                stressed["other_mask_to_tool_um"] = stressed.pop("tent_um")
                ordinary["opening_over_tool_um"] = (opening-tool)/2
                ordinary["opening_inside_land_um"] = (land-opening)/2
                ordinary["via_land_other_mask_um"] = (
                    details["min_via_land_to_other_mask_um"]-limits["dam_min_um"])
                registration = hypot(15, 15)
                stressed["opening_over_tool_um"] = (opening-tool-75)/2-shift-registration
                stressed["opening_inside_land_um"] = (land-opening)/2-registration
        plated = [pad for part in b["parts"]
                  for pad in part["package"]["lands"].values() if "pth_um" in pad]
        basis = b["rules"].get("pth_file_diameter","tool")
        if basis == "finished" and any(r["vias"] for r in d["routes"]):
            failed.append("VIA_NEEDS_TOOL_DIAMETER")
        if plated:
            if basis not in ("finished_leads", "finished"):
                failed.append("PTH_NEEDS_FINISHED_DIAMETER")
            lower, upper = limits.get("pth_tool_um", [500, 5600])
            ordinary["pth_tool_um"] = min(
                min(pad["pth_um"][1]-lower, upper-pad["pth_um"][0]) for pad in plated)
            ordinary["pth_annulus_um"] = min(
                (min(pad["size"])-pad["pth_um"][0])/2 for pad in plated
            ) - limits.get("pth_annulus_min_um", 200)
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


def timing_pairs(d, p):
    """Rebuild two-endpoint centre lines and count only traversed barrel depth."""
    from flight_039 import shortest

    b = d["board"]
    board = dict(b, parts=[x if x.get("package") else dict(x, package=p["legacy"][x["mpn"]])
                           for x in b["parts"]])
    spans, runs, rules, slack = {}, rb.unique([(r["net"], r) for r in d["routes"]]), set(), []
    check(__debug__, "E_PYTHON_ASSERTIONS")
    for a, z, bound in b["pairs"]:
        key = tuple(sorted((a, z)))
        check(a != z and key not in rules and type(bound) is int and bound >= 0,
              "E_LENGTH_RULE", key)
        rules.add(key)
        for name in key:
            if name in spans:
                continue
            check(name in runs and not runs[name]["probe"], "E_LENGTH_ENDPOINT", name)
            try:
                xy, wall, _ = shortest(board, runs[name])
            except AssertionError as error:
                raise ValueError("E_LENGTH_TREE " + name) from error
            spans[name] = sum(xy.values()) + sum(length for _, length in wall)
        margin = bound - abs(spans[a] - spans[z])
        check(margin >= -1e-8, "E_LENGTH_LIMIT", key)
        slack.append(margin)
    return dict(length_pairs=len(rules), timed_nets=len(spans), minimum_length_margin_um=min(slack))


def mixed_drc(d, geo, p):
    """Check physical spacing on routed pairs. Skew and link budgets require separate evidence."""
    b = d["board"]
    check(not b["npth"], "E_SCOPE_PAIR_OR_MOUNT")
    timed = timing_pairs(d, p) if b["pairs"] else {}
    widths, seen, nets = b["rules"].get("pair_width_um", {}), set(), set()
    for pair in b["coupled"]:
        a, z = pair["nets"]
        width = widths.get(a, b["line"])
        check(a != z and not {a,z} & nets and type(width) is int and width%2 == 0
              and b["line"] <= width <= 5000 and pair["pitch"] >= width + max(
                  b["rules"]["clearance"].get(k, b["gap"]) for k in (a,z))
              and all([p["pads"][pin][-1] for pin in pair_pins] == [a,z]
                      for pair_pins in pair["pins"]), "E_PAIR_MEMBERS", a)
        seen.add(a)
        nets.update((a,z))
    check(widths.keys() <= seen and not nets.intersection(b["rules"].get("width_um", {})),
          "E_PAIR_WIDTH")
    w, h = b["size"]
    gap = rb.npth_clearance(b)
    for ref, offset, dia in b.get("mounts", []):
        part = next(r for r in b["parts"] if r["id"] == ref)
        xy = rb.pose((*part["at"], p["bodies"][ref][0], part["rot"]), *offset)[0]
        x,y = xy
        pt = sh.Point(xy)
        check(p["mounts"][xy] == dia and min(x,y,w-x,h-y) >= 300 + dia/2
              and p["bodies"][ref][1].covers(pt)
              and all(dist(xy,z) >= (dia+t)/2 + 300 for z,t in p["mounts"].items() if z!=xy),
              "E_NPTH_EDGE", ref)
        for name, (_, shape) in p["bodies"].items():
            if name != ref:
                check(pt.distance(shape.buffer(p["spans"][name], join_style="mitre")) > dia/2,
                      "E_NPTH_BODY", name)
        for items in geo["items"].values():
            for cmd,net in items:
                g,r = rb.core(cmd)
                check(pt.distance(g) >= dia/2 + r + gap, "E_NPTH_GAP", net)
    return dict(mounts=len(p["mounts"]), coupled_geometry=len(seen), link_review_required=bool(seen), **timed)


def geometry_drc(d, geo, p, metrics, limits, spec):
    b = d["board"]
    if "edge_regions" in p:
        proof = mixed_drc(d, geo, p)
        return proof | clearances(d,geo,p,metrics,limits,spec,p["edge_regions"],p["fixed"])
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
    ground_width = rule.get("ground_fill_width_um")
    if ground_width is not None:
        check(not power and not widths and type(ground_width) is int and b["line"] <= ground_width <= 1600
              and ground_width % 2 == 0 and b["ground"] in b["planes"].values()
              and b["ground"] not in b["locked"]
              and not any(b["ground"] in p["nets"] for p in b.get("coupled", [])),
              "E_GROUND_WIDTH")
    for r in d["routes"]:
        for j, width in r.get("width_um", {}).items():
            if ground_width is not None:
                check(j.isdecimal() and j == str(int(j)) and int(j) < len(r["lines"]), "E_LOCAL_WIDTH")
                l = r["lines"][int(j)][2]
                check(r["net"] == b["ground"] and 1 < l <= len(b["copper"])
                      and str(l) not in b["planes"] and type(width) is int and width % 2 == 0
                      and (width == ground_width or (l == len(b["copper"])
                           and type(rule.get("ground_pour_pitch_um")) is int
                           and max(rule["ground_pour_pitch_um"], b["line"]) <= width < ground_width)),
                      "E_LOCAL_WIDTH", r["net"])
                continue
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
        check(not pkg.get("route_exclusion_um") or "exclusions" in p, "E_SCOPE_SPECIAL_KEEP_OUT")
        x, y = item["at"]
        distances = {"top": y, "left": x, "bottom": h - y, "right": w - x}
        if name in rule.get("edge", {}):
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
        check(all(not shape.intersects(z) for layer, z in regions if layer == face), "E_COURTYARD", name)
        regions.append((face,shape))
        if name in rule["window"]:
            lo, hi = rule["window"][name]
            check(sh.box(*lo, *hi).covers(shape), "E_BODY_WINDOW", name)
        for i, at, size, z in rule["no_body"]:
            if i == face and pkg["height"] > z:
                check(not shape.intersects(rb.rect(at, *size)), "E_BODY_KEEPOUT", name)
    # Independent clearance of clear antipads, annular lands and both probe
    # sides; neither an exposed opening nor a drilled barrel is a pad outline.
    holes = geo["holes"]
    web = rule.get("plane_web_um", policy["min_line"])
    check(type(web) is int and policy["min_line"] <= web <= 5000, "E_PLANE_WEB_RULE")
    if "artwork_inspection" in rule:
        nm = rule["artwork_inspection"]["min_trace_gap_nm"][0]
        check(type(nm) is int and nm > 0, "E_PLANE_WEB_RULE")
        web = max(web, (nm + 999)//1000 + 2*policy["etch"])
    mask_axes = [(key, cmd, *rb.core(cmd)) for key, cmd in p["masks"].items()]
    mask_shapes = np.asarray([axis for _, _, axis, _ in mask_axes], dtype=object)
    tool_points = np.asarray([sh.Point(at) for at in holes], dtype=object)
    for (at, (v, net)), pt in zip(holes.items(), tool_points, strict=True):
        x, y = at
        check(min(x, y, w - x, h - y) >= 450 + v["anti"] / 2, "E_ANTI_EDGE", at)
        distances = sh.distance(mask_shapes, pt).tolist()
        for (key, cmd, axis, r), separation in zip(mask_axes, distances, strict=True):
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
                separation + tol >= v["land"] / 2 + r + policy["mask_bridge"],
                "E_VIA_MASK",
                key,
            )
    for (a, (u, m)), (z, (v, k)) in combinations(holes.items(), 2):
        for ref in b["planes"].values():
            if ref != m or ref != k:
                da = u["land"] if m == ref else u["anti"]
                dz = v["land"] if k == ref else v["anti"]
                check(
                    dist(a, z) >= (da + dz) / 2 + web,
                    "E_PLANE_WEB",
                    [a, z],
                )
    for point in d["contacts"]:
        probe = sh.Point(point["at"])
        check(
            min(g.distance(probe) for _,g in regions) + tol
            >= 250 + point["copper_um"] / 2,
            "E_PROBE_PROJECTION",
            point["net"],
        )
    for a, z, lo, hi in rule["distance"]:
        check(lo <= dist(center[a], center[z]) <= hi, "E_DISTANCE", [a, z])
    # Empty proximity lists are omitted by the native rule serializer.
    for a, z, hi in rule.get("near", []):
        check(a != z and dist(center[a], center[z]) <= hi, "E_NEAR", [a, z])
    keepout = []
    ball_pads = {obj for obj in p.get("shaped", {}).values() if obj[1] == "round"}
    owners = {(i,tuple(at)): k.split(".")[0] for k, (i, at, *_) in p["pads"].items()}
    for ref, dims in rule.get("routing_keepout", {}).items():
        part = next(r for r in b["parts"] if r["id"] == ref)
        span = dims[::-1] if part["rot"] % 180 else dims
        keepout.append((None, ref, rb.rect(part["at"], *span)))
    for layer, pt, dims in rule["exclusion"]:
        keepout.append((layer, None, rb.rect(pt, *dims)))
    for _, _, zone in [*p.get("exclusions", []), *[z for z in keepout if z[1]]]:
        check(all(sh.Point(at).distance(zone)>dia/2 for at,dia in p.get("mounts",{}).items()),
              "E_NPTH_ZONE")
    for i, items in geo["items"].items():
        for cmd, k in items:
            axis, r = rb.core(cmd)
            for layer, ref, zone in p.get("exclusions", []):
                if layer == i and not (cmd[1]=="rect" and owners.get((i,cmd[4])) == ref):
                    check(axis.distance(zone) > r, "E_PACKAGE_EXCLUSION", k)
            for layer, ref, region in keepout:
                if layer and layer != i:
                    continue
                if (
                    ref
                    and (cmd[1] == "rect" or isinstance(cmd[1], tuple))
                    and owners.get((i, cmd[4])) == ref
                    and axis.touches(region)
                ):
                    continue
                check(axis.distance(region) > r, "E_ROUTING_KEEPOUT", k)
            if cmd[5]:
                dx, dy = (abs(x - y) for x, y in zip(cmd[4], cmd[5]))
                check(dx == 0 or dy == 0 or dx == dy, "E_ROUTE_ANGLE")
            if cmd[5] is None and (cmd[1] == "rect" or isinstance(cmd[1], tuple)
                    or cmd in ball_pads):
                distances = sh.distance(axis, tool_points).tolist()
                for (at, (v, _net)), separation in zip(holes.items(), distances, strict=True):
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
                        separation
                        > r + v["tool"] / 2 + policy["registration"],
                        "E_VIA_IN_PAD",
                    )
    check(
        metrics["min_trace_um"] >= b["line"]
        and metrics["min_edge_um"] + tol >= rule.get("edge_um", 300)
        and metrics["min_copper_um"] + tol >= b["gap"]
        and metrics["minimum_net_margin_um"] + tol >= 0
        and metrics["mask_foreign_clear_um"] >= policy["registration"]
        and limits["mask_dam_um"] >= max(policy["mask_bridge"], rule.get("mask_dam_um", 0))
        and ("through_opening_um" not in rule or not any(r["vias"] for r in d["routes"]) or
             metrics["min_via_land_to_other_mask_um"]+tol >= policy["mask_bridge"])
        and limits["paste_gap_um"] > 0
        and (not tent_applicable(d, metrics) or metrics["min_tent_clear_um"] >= policy["registration"]),
        "E_GEOMETRY",
    )
    return dict(
        min_trace_um=metrics["min_trace_um"],
        min_copper_um=metrics["min_copper_um"],
        min_edge_um=metrics["min_edge_um"],
        min_body_gap_um=metrics["min_package_gap_um"],
        mask_dam_um=limits["mask_dam_um"],
        near=len(rule.get("near", [])),
        pair_distances=len(rule["distance"]),
        keepout_zones=len(keepout),
        proximity_scope="Placement, drill and disjoint copper. Same-net artwork risks are recorded in M09.",
    )
