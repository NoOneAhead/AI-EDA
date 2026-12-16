"""Recheck debug pin assignments, land positions, copper and probe ownership."""

from collections import Counter
from math import dist

import m20_interface_056 as iface


MCU = "STM32F072C8T6"
PLUG = "M20-8760342"
BUTTON = "B3U-1000P"
LIMIT = "CRCW0805330RFKEA"
DEBUG = ("VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK")
MODES = {
    ("NRST", None): "buttons",
    ("NRST", "BOOT0_SW"): "direct",
    ("NRST_SW", "BOOT0_SW"): "series",
}


def need(test, reason):
    if not test:
        raise ValueError("E_STRAP_" + reason)


def unique(keys, reason):
    items = list(keys)
    need(len(items) == 1, reason)
    return items[0]


def partition(q):
    """Exact contact-to-net map, all intentional opens included."""
    links = {}
    for net, pads in q["nets"].items():
        need(net and isinstance(net, str) and len(pads) >= 2, "NET")
        for pad in pads:
            need(pad not in links, "DUPLICATE")
            links[pad] = net
    for pad in q["nc"]:
        need(pad not in links, "NC")
        links[pad] = None
    rows = {ref: {} for ref in q["bom"]}
    for key, net in links.items():
        ref, _, pin = key.rpartition(".")
        need(
            ref in rows and pin.isascii() and pin.isdigit() and str(int(pin)) == pin,
            "PIN",
        )
        rows[ref][int(pin)] = net
    need(
        all(v and set(v) == set(range(1, len(v) + 1)) for v in rows.values()), "PIN_SET"
    )
    return links, {
        k: tuple(v[j] for j in range(1, len(v) + 1)) for k, v in rows.items()
    }


def classify(q):
    links, rows = partition(q)
    bom = q["bom"]
    ctrl = unique((k for k, v in bom.items() if v == MCU), "MCU")
    hdr = unique(
        (k for k, v in bom.items() if v == PLUG and rows[k][:4] == DEBUG), "SLOT"
    )
    wire = rows[hdr]
    need(wire[4:] in MODES, "STRAP_MODE")
    mode = MODES[wire[4:]]
    need(len(rows[ctrl]) == 48, "PIN_COUNT")
    swd = {"DEBUG_SWDIO": 34, "DEBUG_SWCLK": 37}
    for net, i in {**swd, "BOOT0": 44, "NRST": 7}.items():
        need(links[ctrl + "." + str(i)] == net, "FUNCTION")
        if net in swd:
            need(len(q["nets"][net]) == 2, "SWD_BRANCH")
    # Restrict to the characterized divider. Other bias legs require a new
    # threshold/leakage study. No reference designator participates in this test.
    targets = {"BOOT0", "BOOT0_SW", "NRST", "NRST_SW", *swd}
    need(
        Counter(x for x in rows[ctrl] if x in targets)
        == Counter(["BOOT0", "NRST", *swd]),
        "CONTROL",
    )
    expected = {
        ("BOOT0", "GND"): "CRCW08051K80FKEA",
        ("VCC", "BOOT0"): "CRCW080575K0FKEA",
        ("BOOT0_SW", "BOOT0"): LIMIT,
        ("NRST", "GND"): "C2012X7R2A104K125AA",
        ("VCC", "NRST"): "CRCW08052K20FKEA",
    }
    if mode != "direct":
        expected[("NRST_SW", "NRST")] = LIMIT
    if mode == "buttons":
        expected[("NRST_SW", "GND")] = BUTTON
        expected[("VCC", "BOOT0_SW")] = BUTTON
    parts = {}
    for ref, pads in rows.items():
        if ref in (ctrl, hdr) or not set(pads) & targets:
            continue
        need(
            pads in expected and pads not in parts and bom[ref] == expected[pads],
            "BRANCH",
        )
        parts[pads] = ref
    need(parts.keys() == expected.keys(), "INCOMPLETE")
    need(list(bom.values()).count(BUTTON) == (2 if mode == "buttons" else 0), "SWITCH")
    return dict(
        mode=mode,
        controller=ctrl,
        header=hdr,
        contacts=wire,
        parts=len(rows),
        nets=len(q["nets"]),
        nc=len(q["nc"]),
        terminals=len(links),
        branches=[
            dict(component=ref, mpn=bom[ref], pins=pins)
            for pins, ref in sorted(parts.items())
        ],
    )


def feature_mapping(d, result):
    """Independent local land/post projection. No remote assembly is presumed."""
    hdr = result["header"]
    part = iface.by_id(d["board"]["parts"])[hdr]
    pins = []
    for n, net in enumerate(result["contacts"]):
        col = (n // 2 - 1) * 2540
        sign = 1 if n % 2 == 0 else -1
        index = str(n + 1)
        pad_local = [col, 2525 * sign]
        site = part["package"]["sites"][n]
        land = part["package"]["lands"][index]
        need(
            site[3:] == [pad_local, index]
            and land["rect"]
            and land["size"] == land["paste"] == [1000, 3150]
            and land["mask"] == [1100, 3250]
            and not land.get("paste_offsets"),
            "TAIL",
        )

        def transform(local):
            return iface.absolute(part["at"], local, part["rot"])

        pins.append(
            dict(
                id=hdr + "." + index,
                mark="1" if not n else "",
                at=transform(pad_local),
                post_um=transform([col, 1270 * sign]),
                net=net or "",
            )
        )
    role = [
        "sense_only",
        "return",
        "bidirectional",
        "drive",
        "release_or_sink",
        "leave_open",
    ]
    if result["mode"] != "buttons":
        role[0] = "sense_and_strap_source"
        role[-1] = "open_or_bridge_to_pin1_unpowered"
    remote = iface.counterpart(
        dict(mpn=PLUG, at=part["at"], rotation=part["rot"], pins=pins),
        d["board"]["size"][0],
        {p["id"]: r for p, r in zip(pins, role, strict=True)},
    )
    need(
        [p["plug_pin"] for p in remote["pins"]]
        == [hdr + "." + str(i) for i in (5, 6, 3, 4, 1, 2)],
        "MIRROR",
    )
    target = pins[-1]
    adjacent = [
        p["id"] for p in pins[:-1] if dist(p["post_um"], target["post_um"]) == 2540
    ]
    slots = [
        p["socket_slot"]
        for p in remote["pins"]
        if p["plug_pin"] in {pins[0]["id"], target["id"]}
    ]
    return dict(
        plug_pins=pins,
        remote_proposal=remote,
        corner_distance_um=dist(pins[0]["post_um"], target["post_um"]),
        neighbors_of_six=adjacent,
        direct_2540_cap_possible=pins[0]["id"] in adjacent,
        optional_bridge_slots=slots if result["mode"] != "buttons" else None,
        adapter_installed=False,
        orientation_reversal={p["id"]: q["id"] for p, q in zip(pins, reversed(pins))},
        axial=iface.axial(),
    )


def copper_connectivity(ac, cols, holes, pads, links):
    """Recover nets from drilled solids instead of trusting route labels."""
    import shapely as sh
    import readback_034 as rb

    b = ac["board"]
    planes = {}
    roots = {}
    cutters = sh.union_all([rb.disc(x, h["tool"] / 2) for x, h in holes.items()])
    for layer, cmds in cols.items():
        if layer in (2, 3):
            anti = sh.union_all([rb.geometry(c) for c in cmds if not c[0]])
            sheet = rb.geometry(cmds[-1]).difference(anti)
            copper = sheet.union(
                sh.union_all([rb.geometry(c) for c in cmds[:-1] if c[0]])
            )
        else:
            copper = sh.union_all([rb.geometry(c) for c in cmds])
        islands = list(sh.get_parts(copper.difference(cutters)))
        need(
            all(g.is_valid and sh.box(0, 0, *b["size"]).covers(g) for g in islands),
            "COPPER",
        )
        planes[layer] = sh.STRtree(islands)
        for j in range(len(islands)):
            roots[layer, j] = (layer, j)

    def at(level, pt):
        ix = unique(
            planes[level].query(sh.Point(pt), predicate="intersects"), "CONTACT"
        )
        return level, int(ix)

    def owner(node):
        while roots[node] != node:
            node = roots[node]
        return node

    for (x, y), h in holes.items():
        r = (h["tool"] + h["land"]) / 4
        nodes = []
        for layer in planes:
            samples = {
                at(layer, (x + dx, y + dy))
                for dx, dy in [(r, 0), (-r, 0), (0, r), (0, -r)]
            }
            nodes.append(unique(samples, "RING"))
        for node in nodes[1:]:
            roots[owner(node)] = owner(nodes[0])
    groups = {}

    def anchor(k, name):
        key = owner(k)
        need(groups.setdefault(key, name) == name, "SHORT")

    for key, pad in pads.items():
        anchor(at(1, pad[4]), links[key] or "NC:" + key)
    for contact in ac["contacts"]:
        anchor(at(contact["layer"], contact["at"]), contact["net"])
    for wire in ac["routes"]:
        for p, q, layer in wire["lines"]:
            pt = [(x + y) / 2 for x, y in zip(p, q)]
            if any(dist(pt, xy) <= h["tool"] / 2 for xy, h in holes.items()):
                continue
            node = owner(at(layer, pt))
            need(groups.get(node) == wire["net"], "ROUTE_OWNER")
    need(set(groups) == {owner(k) for k in roots}, "FLOATING")
    need(len(groups) == len(set(groups.values())), "OPEN")
    return dict(
        layers={k: len(v) for k, v in planes.items()},
        connected_clusters=len(groups),
        anchors=len(pads),
        through_barrels=len(holes),
    )


def check_binding(ac, check):
    """Bind the native check summary independently, without asserting its provenance."""
    need(
        check["ok"]
        and check["geometry_drc"]
        and not check["open"]
        and check["power_paths"]["ok"]
        and not check["qualified"],
        "NATIVE_CHECK",
    )
    paths = ac["board"]["rules"]["power"]["paths"]
    rows = check["power_paths"]["paths"]
    need(
        Counter(x["net"] for x in rows) == Counter(x["net"] for x in paths),
        "POWER_PATHS",
    )
    for path in paths:
        net = path["net"]
        row = unique((x for x in rows if x["net"] == net), "POWER_DUPLICATE")
        run = unique((x for x in ac["routes"] if x["net"] == net), "ROUTE_DUPLICATE")
        width = ac["board"]["rules"]["width_um"][net]
        need(
            row["width_um"] == width
            and row["max_neck_um"] == 0
            and not row["necks"]
            and row["subwidth_length_um"] == 0
            and row["terminals"] == path["terminals"]
            and row["required_parallel_vias"] == path["vias"]
            and row["routed_vias"] == len(run["vias"]),
            "POWER_BINDING",
        )
        need(
            all(
                run.get("width_um", {}).get(str(i), width) >= width
                for i, _ in enumerate(run["lines"])
            ),
            "NECK",
        )
        need(
            abs(sum(dist(p, q) for p, q, _ in run["lines"]) - row["full_length_um"])
            < 1e-6,
            "LENGTH",
        )


def debug_strap(source):
    """Optional passive, power-off bridge on the debug adapter only."""
    debug = source["headers"]["debug"]
    ref = debug["id"]
    wire = debug["pins"]
    q = source["schematic"]
    candidate = ref + ".6"
    if "BOOT0_SW" not in wire and candidate not in q["nets"].get("BOOT0_SW", ()):
        return None
    need(
        q["bom"][ref] == "M20-8760342"
        and wire[:4] == ["VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK"]
        and len(wire) == 6
        and wire[4] in ("NRST", "NRST_SW")
        and wire[5] == "BOOT0_SW"
        and (wire[4] == "NRST_SW") == ("NRST_SW" in q["nets"]),
        "strap pinout",
    )
    for j, net in enumerate(wire, 1):
        pin = f"{ref}.{j}"
        need(
            pin not in q["nc"]
            and [k for k, pads in q["nets"].items() for name in pads if name == pin]
            == [net],
            "strap schematic",
        )
    return {
        ref + ".1": "sense_and_strap_source",
        ref + ".5": "release_or_sink",
        ref + ".6": "open_or_bridge_to_pin1_unpowered",
    }
