"""Independent readback for optional connector banks on module designs."""

from math import dist
from pathlib import Path
from hashlib import sha256

import readback_034 as rb
from carrier_physical_061 import check


def debug_connector(root, d, source):
    """Re-derive the debug interface from the locked module and MCU mux."""
    import json

    spec = source["source"]
    graph = spec.get("composition", {})
    declared = graph.get("swd")
    hosts = [
        h
        for h in graph.get("ir", {}).get("hierarchy", {}).get("instances", {}).values()
        if (h.get("constraints") or {}).get("provider") == "mcu_design"
    ]
    if not declared and not any(
        (h.get("constraints") or {}).get("swd")
        or (h.get("module") == "spi_host" and h.get("version") == "2.0.0")
        for h in hosts
    ):
        check(not (d.get("port") or {}).get("swd"), "E_SWD_UNDECLARED")
        return None
    (host,) = hosts
    assert host["module"] == "spi_host" and host["version"] == "2.0.0"
    definition = json.loads(
        (Path(root) / "library/modules/spi_host/2.0.0.json").read_bytes()
    )
    check(
        definition["constraints"]["swd"]
        == host["constraints"]["swd"]
        == declared
        == d["source"]["composition"]["swd"]
        and declared["pins"] == ["VTREF", "GND", "SWDIO", "SWCLK"]
        and declared["reference"] == "sense_only"
        and declared["pitch_um"] == 2540,
        "E_SWD_ROLE",
    )
    check(isinstance(source.get("mux"), dict), "E_SWD_MUX_SOURCE")
    mux = source["mux"]
    (block,) = [m for m in mux["selected"] if m["interface"] == "debug"]
    assert block["unit"] == "SWD"
    ref = block["header"]
    cpu = mux["controller"]
    pieces = {v["id"]: v for v in d["board"]["parts"]}
    header = pieces[ref]
    live = d["schematic"]
    nets = live["nets"]
    posts = header["package"]["sites"]
    check(
        header["mpn"] == live["bom"][ref] == declared["mpn"]
        and len(posts) == 4
        and header["package"]["kind"] == "TSW1x4"
        and not header["bottom"]
        and [site[3] for site in posts] == [[x, 0] for x in (-3810, -1270, 1270, 3810)]
        and [site[0] for site in posts] == list("1234")
        and all(
            land["pth_um"][1] == 1020 for land in header["package"]["lands"].values()
        ),
        "E_SWD_PACKAGE",
    )
    code = live["bom"][cpu]
    assert code == mux["mpn"] == pieces[cpu]["mpn"]
    assert code and all(c.isalnum() or c in "._-" for c in code)
    base = Path(root) / "library"
    part = rb.reference(base / (code + ".json"))
    selection = rb.reference(base / "mux" / (code + ".json"))
    assert part["mpn"] == code and selection["debug"] == "SWD"
    (option,) = [
        row
        for row in selection["groups"]["debug"]
        if row["unit"] == "SWD" and row["config"] == block["firmware"]
    ]
    numbers = {p["name"]: p["number"] for p in part["pins"]}
    order = ["VCC", "GND"]
    for n, role in enumerate(["SWDIO", "SWCLK"], 3):
        link = block["assignments"][role]
        signal = link["net"]
        check(
            link["header_pin"] == n
            and link["pin"] == option["pins"][n - 3]
            and link["pad"] == numbers[link["pin"]]
            and link["role"] == ("io" if n == 3 else "input")
            and posts[n - 1][2] == ("passive" if n == 3 else "output")
            and pieces[cpu]["bind"][str(link["pad"])] == signal
            and set(nets[signal]) == {f"{cpu}.{link['pad']}", f"{ref}.{n}"},
            "E_SWD_MUX",
            role,
        )
        order.append(signal)
    pin_map = {str(n): net for n, net in enumerate(order, 1)}
    assignments = [
        (terminal, net)
        for net, legs in nets.items()
        for terminal in legs
        if terminal.startswith(ref + ".")
    ]
    check(
        len(assignments) == 4
        and len(set(order)) == 4
        and header["bind"] == pin_map
        and dict(assignments) == {f"{ref}.{n}": v for n, v in pin_map.items()}
        and not any(k.startswith(ref + ".") for k in live["nc"])
        and "VREF" not in order
        and f"{cpu}.{numbers['NRST']}" in nets["NRST"]
        and len(nets["NRST"]) >= 2,
        "E_SWD_NETS",
    )
    probe = "NRST" in graph["ir"]["test"]
    record = dict(
        **declared, id=ref, nets=order, nrst_probe_requested=probe, cable_verified=False
    )
    check(record == d["port"]["swd"] == source["port"]["swd"], "E_SWD_PINOUT")
    if probe:
        check(
            "NRST" in d["board"]["probes"]
            and sum(
                c["net"] == "NRST" and c["contact"] == "probe" for c in d["contacts"]
            )
            == 1,
            "E_SWD_RESET_ACCESS",
        )
    return record


def headers(layout, parts, debug=None, spec=None):
    ports = {}
    for p in parts:
        pkg = p["package"]
        if (
            pkg["kind"].startswith("TSW")
            or pkg["kind"] == "TSM-SV"
            or "mating" in pkg["source"]
            or pkg["source"].get("connector") is True
        ):
            assert p["id"] not in ports
            ports[p["id"]] = p
    mapped = {}
    for row in layout.get("banks", []):
        for signal in row["signals"]:
            prefix, sep, net = signal.rpartition(":")
            assert net and (
                not sep or prefix and ":" not in prefix and "/" not in prefix
            )
            matches = [key for key, p in ports.items() if net in p["bind"].values()]
            if prefix:
                owners = spec["composition"]["ir"]["owner"]
                root = f"root/{prefix}[0]"
                matches = [
                    key
                    for key in matches
                    if owners.get(key) == root
                    or owners.get(key, "").startswith(root + "/")
                ]
            (ref,) = matches
            assert ref not in mapped.values() and signal not in mapped
            mapped[signal] = ref
    orders = {
        mapped[signal]: code for signal, code in layout.get("connectors", {}).items()
    }
    if debug:
        assert orders.setdefault(debug["id"], debug["mpn"]) == debug["mpn"]
    assert set(orders) == {
        key for key, p in ports.items() if "mating" in p["package"]["source"]
    }
    return mapped, orders


def replacements(brief, live):
    assert brief.get("layout") == live["source"].get("layout")
    if not brief.get("layout"):
        return {}
    return headers(
        brief["layout"],
        live["board"]["parts"],
        (live.get("port") or {}).get("swd"),
        live["source"],
    )[1]


def connector_cards(root, d, source):
    """Check raw catalog, independent of the package data in design.json."""
    spec = source["source"]
    check(
        spec["op"] in ("module_assembly", "mixed_capture")
        and spec.get("layout") == d["source"].get("layout"),
        "E_CONNECTOR_SOURCE",
    )
    debug = debug_connector(root, d, source)
    _, orders = headers(spec.get("layout", {}), d["board"]["parts"], debug, spec)
    path = Path(root) / "library/connectors/parts.json"
    digest = sha256(path.read_bytes()).hexdigest()
    catalog = rb.reference(path)
    check(
        spec.get("layout", {}).get("connector_sha256", digest) == digest,
        "E_CONNECTOR_LOCK",
    )
    check(
        catalog["schema"] == "ConnectorParts/1"
        and catalog["axes"] == "top_view_x_right_y_up"
        and catalog["units"] == "um",
        "E_CONNECTOR_CATALOG",
    )
    cards = {}
    for placed in d["board"]["parts"]:
        ref, code = placed["id"], placed["mpn"]
        if ref not in orders:
            check(code not in catalog["parts"], "E_UNDECLARED_TERMINATION", ref)
            continue
        check(orders[ref] == code == d["schematic"]["bom"][ref], "E_CONNECTOR_BOM", ref)
        row = dict(catalog["parts"][code])
        interface = catalog["interfaces"][code]
        if "nominal_board_um" in interface:
            check(
                d["laminate"]["nominal_board_um"] == interface["nominal_board_um"],
                "E_CONNECTOR_THICKNESS",
                ref,
            )
        holes = row["pth_um"]
        pitch = row["parameters"]["pitch_um"]
        count = len(holes)
        check(
            placed["package"]["source"]
            == dict(
                ref=row["source"],
                termination_sha256=digest,
                mating=catalog["interfaces"][code],
            )
            and not placed["bottom"]
            and row["roles"] == ["passive"] * count
            and interface["entry"] in ("vertical", "edge")
            and row["pins"] == [str(i + 1) for i in range(count)]
            and count == len(row["pads_um"]) >= 2
            and all(h == holes[0] for h in holes),
            "E_TERMINATION_BIND",
            ref,
        )
        for i, (x, y, w, h) in enumerate(row["pads_um"]):
            tool, bore, plating = holes[i]
            check(
                2 * x == (2 * i - count + 1) * pitch
                and y == row["parameters"]["row_offset_um"]
                and w == h > tool == bore + 2 * plating
                and plating > 0,
                "E_CONNECTOR_PITCH",
                (ref, i),
            )
        row["pth_um"] = holes[0]
        row["mask_clearance_um"] = row["mask_clearance_min_um"]
        cards[code] = row
    return cards, orders


def proximity(brief, live):
    """Reconstruct the exact extra pin pairs from the independent schematic."""
    result = []
    parts = live["board"]["parts"]
    index = {p["id"]: i for i, p in enumerate(parts)}
    pins = {}
    for p in parts:
        for pin, _, _, (x, y), _ in p["package"]["sites"]:
            if p.get("bottom"):
                x = -x
            ix, iy = [(x, y), (-y, x), (-x, -y), (y, -x)][p["rot"] // 90]
            pins[p["id"] + "." + pin] = (p["at"][0] + ix, p["at"][1] + iy)
    for net, limit in sorted(brief.get("layout", {}).get("near_um", {}).items()):
        nodes = [v.rsplit(".", 1) for v in live["schematic"]["nets"][net]]
        assert 2 <= len(nodes) <= 8 and len({ref for ref, _ in nodes}) >= 2
        nodes.sort(key=lambda p: (index[p[0]], p[1]))
        for i, (part, pin) in enumerate(nodes):
            for ref, key in nodes[:i]:
                if ref != part:
                    u, v = ref + "." + key, part + "." + pin
                    assert dist(pins[u], pins[v]) <= limit
                    result.append([u, v, limit])
    return result


def wiring(s):
    # Editor terminal order follows the pages, board order follows copper.
    return s["bom"], sorted(s["nc"]), {k: sorted(v) for k, v in s["nets"].items()}


def debug_projection(folder, d):
    """Trace the declared order through the editor, assembly and CAM tables."""
    import csv
    import json

    def records(name, key, ref):
        with (folder / name).open(encoding="utf-8", newline="") as f:
            (row,) = [r for r in csv.DictReader(f) if r[key] == ref]
        return row

    record = d["port"]["swd"]
    ref = record["id"]
    (part,) = [p for p in d["board"]["parts"] if p["id"] == ref]
    view = json.loads((folder / "assembly.json").read_bytes())
    (front,) = [p for p in view["parts"] if p["id"] == ref]
    sheet = json.loads((folder / "schematic.json").read_bytes())
    labels = sheet["parts"][ref]
    bom = records("cam/BOM.csv", "ref", ref)
    pose = records("cam/placement.csv", "ref", ref)
    at, angle = part["at"], part["rot"]
    check(
        wiring(sheet["schematic"]) == wiring(d["schematic"])
        and labels["total_pins"] == labels["shown"] == 4
        and record["mpn"] == part["mpn"] == front["mpn"] == labels["mpn"] == bom["part"]
        and pose["face"] == "T"
        and not labels["bottom"]
        and not part["bottom"]
        and [int(pose["x_um"]), int(pose["y_um"])]
        == at
        == labels["at_um"]
        == front["at"]
        and int(pose["ccw_after_mirror"])
        == angle
        == front["rotation"]
        == labels["rotation"]
        and front["header"],
        "E_SWD_EXPORT",
    )
    sites = {r["id"]: r for r in sheet["terminals"] if r["part"] == ref}
    legs = {r["id"]: r for r in front["pins"]}
    check(len(sites) == len(legs) == len(front["pins"]) == 4, "E_SWD_PIN_COUNT")
    steps = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[angle]
    pins = []
    for i, (name, net) in enumerate(
        zip(record["pins"], record["nets"], strict=True), 1
    ):
        pin = f"{ref}.{i}"
        offset = (2 * i - 5) * record["pitch_um"] // 2
        center = [p0 + v * offset for p0, v in zip(at, steps, strict=True)]
        check(
            legs[pin]["net"] == sites[pin]["net"] == net == part["bind"][str(i)]
            and legs[pin]["mark"] == ("1" if i == 1 else "")
            and legs[pin]["at"] == sites[pin]["at_um"] == center
            and pin in sheet["schematic"]["nets"][net],
            "E_SWD_ASSEMBLY",
            pin,
        )
        pins.append(dict(pin=pin, role=name, net=net, at_um=center))
    check(len(pins) == 4, "E_SWD_PIN_COUNT")
    result = dict(orientation_deg=angle, view="top_x_right_y_up", pins=pins)
    if record["nrst_probe_requested"]:
        (probe,) = [
            c for c in d["contacts"] if c["net"] == "NRST" and c["contact"] == "probe"
        ]
        result["reset_contact"] = {
            k: probe[k] for k in ("net", "layer", "at", "copper_um", "opening_um")
        }
    return result


def verify(folder, brief, d, index):
    """Check actual seat projections, cable complement and close pin pairs."""
    import csv

    layout = brief.get("layout", {})
    assert layout == d["source"].get("layout", {})
    b = d["board"]
    debug = (d.get("port") or {}).get("swd")
    refs, orders = headers(layout, b["parts"], debug, d["source"])
    pieces = {p["id"]: p for p in b["parts"]}
    for key in ("row_weight", "repeat_weight"):
        assert layout.get(key) == b["rules"].get(key)
    limits = proximity(brief, d)
    if limits:
        assert b["rules"]["near"][-len(limits) :] == limits
    directions = dict(
        south=(1, 0, 0, "top"),
        east=(0, 1, 90, "right"),
        north=(1, 1, 180, "bottom"),
        west=(0, 0, 270, "left"),
    )
    measured = {}
    for row in layout.get("banks", []):
        axis, high, rotation, edge = directions[row["side"]]
        packets = [pieces[refs[n]] for n in row["signals"]]

        def extent(pkg, i):
            return pkg["body"][i] // 2 + pkg["court"] + pkg["tolerance"]

        labelled = set(row["signals"]).intersection(layout.get("labels", {}))
        overhang_um = row.get("overhang_um")
        inset = (
            None
            if overhang_um is not None
            else row.get("inset_um", 1850 if labelled else 1200)
            + max(extent(p["package"], 1) for p in packets)
        )
        turn = (rotation + 180 * int(row.get("reverse", False))) % 360
        is_bottom = bool(row.get("bottom", False))
        bank_key = f"{row['side']}_bottom" if is_bottom else row["side"]
        assert bank_key not in measured
        starts, ends, item_setbacks = [], [], []
        for p in packets:
            key = p["id"]
            item_inset = (
                extent(p["package"], 1) - overhang_um
                if overhang_um is not None
                else inset
            )
            item_setbacks.append(item_inset)
            along = p["at"][1 - axis]
            assert p["rot"] == turn and bool(p["bottom"]) == is_bottom
            if p["package"]["source"].get("mating", {}).get("entry") == "edge":
                assert turn == rotation
                # Check every other top courtyard against the full prism
                # between the front of the block and the outline.
                entry = extent(p["package"], 0)
                for other in b["parts"]:
                    if other["bottom"] or other["id"] == key:
                        continue
                    pkg = other["package"]
                    xy, w, h = rb.pose(
                        (*other["at"], 1, other["rot"]),
                        *pkg.get("body_offset", (0, 0)),
                        *pkg["body"],
                    )
                    extra = pkg["court"] + pkg["tolerance"]
                    normal = (
                        abs(xy[axis] - high * b["size"][axis])
                        - (w, h)[axis] / 2
                        - extra
                    )
                    lateral = abs(xy[1 - axis] - along) - (w, h)[1 - axis] / 2 - extra
                    assert normal > item_inset or lateral > entry, (
                        "E_WIRE_ACCESS",
                        key,
                        other["id"],
                    )
            assert abs(p["at"][axis] - high * b["size"][axis]) == item_inset
            assert b["rules"]["edge"][key] == [[edge, item_inset, turn]]
            if overhang_um is not None:
                assert (b.get("overhang") or {}).get(key) == [edge, overhang_um]
            radius = extent(p["package"], 0)
            starts.append(along - radius)
            ends.append(along + radius)
            assert [pt[1 - axis] for pt in b["rules"]["window"][key]] == [
                starts[-1],
                ends[-1],
            ]
        gaps = [a - b for a, b in zip(starts[1:], ends)]
        assert starts[0] >= 1000 and ends[-1] <= b["size"][1 - axis] - 1000
        assert all(x >= row.get("gap_um", 2000) for x in gaps)
        measured[bank_key] = dict(
            centers_um=inset if inset is not None else item_setbacks,
            refs=[p["id"] for p in packets],
            gaps_um=gaps,
        )
    from layout_quality import mounting_clearance

    clearance = mounting_clearance(b)
    check(clearance["status"] == "PASS", f"E_FOREIGN_OPENING {clearance['worst']}")
    if layout:
        check(b["rules"].get("guard_mounts") is True, "E_MISSING_MOUNT_GUARD")
    result = dict(banks=measured, extra_near=limits, mounting_clearance=clearance)
    if debug:
        result["swd"] = debug
        result["debug_projection"] = debug_projection(folder, d)
    tags = {refs[n]: text for n, text in layout.get("labels", {}).items()}
    assert b["rules"].get("port_labels", {}) == tags
    groups = layout.get("pinout", [])
    actual = [
        [refs[k] for k in block] if isinstance(block, list) else refs[block]
        for block in groups
    ]
    assert b["rules"].get("port_pinout", []) == actual
    if tags:
        import port_silk

        files = {p.name: p.read_bytes() for p in (folder / "cam").iterdir()}
        result["silk"] = port_silk.review(files, b)
    cable = "BOM-harness.csv"
    assert (cable in index["entries"]) == (folder / cable).is_file() == bool(orders)
    if orders:
        bundle = (folder / cable).read_bytes()
        assert sha256(bundle).hexdigest() == index["entries"][cable]
        rows = list(csv.DictReader(bundle.decode().splitlines()))
        assert len(rows) == len(orders) and {r["port"] for r in rows} == orders.keys()
        catalog = rb.reference(Path("library/connectors/parts.json"))
        nets = {
            pin: key
            for key, members in d["schematic"]["nets"].items()
            for pin in members
        }
        counts = {}
        for row in rows:
            ref = row["port"]
            code = orders[ref]
            data = catalog["interfaces"][code]
            mate, terminal = data["mate"], data["contact"]
            order = []
            count = 0
            for n in catalog["parts"][code]["pins"]:
                key = f"{ref}.{n}"
                if key in nets:
                    order.append(f"{n}={nets[key]}")
                    count += bool(terminal)
                else:
                    assert key in d["schematic"]["nc"]
                    order.append(f"{n}=<NC>")
            assert row == dict(
                port=ref,
                board_mpn=code,
                mate_mpn=mate or "",
                mate_qty=str(int(bool(mate))),
                crimp_mpn=terminal or "",
                crimp_qty=str(count),
                mated_height_um=str(data["mated_height_um"] or ""),
                pin_order=" ".join(order),
            )
            if mate:
                counts[mate] = counts.get(mate, 0) + 1
            if terminal:
                counts[terminal] = counts.get(terminal, 0) + count
        result.update(wire_bom=counts, mated_fit="UNKNOWN")
    return result
