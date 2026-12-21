"""Independent nominal readback and conditional fab screen for 4-layer F103 carriers.
No engine invocation, no measurement or vendor signoff. Units are micrometres.
"""

import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import shapely as sh

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcu_evidence_048 as oracle
import readback_034 as rb
from readback_034 import check, read, sha

# Aliases share a verified land frame, not electrical values or performance.
ALIAS = {
    "TPS7A2033PDBVR": oracle.LDO,
    "ABM7-8.000MHZ-D2Y-T": oracle.X1,
    **{
        "C0805C" + v + "5GACTU": oracle.K1
        for v in ("120J", "130J", "150F", "150J", "160F", "180F", "240F")
    },
}
SWITCH_SERIES = "CRCW0805330RFKEA"
ANALOG_BYPASS = "C1005X7R1H103K050BB"
POWER = {"GND", "VIN", "VCC"}
LAYERS = (1, 2, 3, 4)
KNOWN_STACKS = {
    (186, 1030, 186): ("APTPCB-4L-01", 1610, 185.5, 4.74),
    (120, 1530, 120): ("APTPCB-4L-11", 1970, 119.5, 4.45),
    (93, 230, 93): ("APTPCB-4L-35", 620, 92.5, 4.45),
    (120, 730, 120): ("APTPCB-4L-20", 1240, 119.5, 4.45),
    (186, 430, 186): ("APTPCB-4L-23", 1010, 185.5, 4.74),
}


def flip(dims, r):
    return tuple(dims[:: (-1 if r % 180 else 1)])


def flash(at, w, h=None, rect=False):
    return True, "rect" if rect else "round", w, h or w, tuple(at), None


def nlist(q):
    links = [(p, k) for k, labels in q["nets"].items() for p in labels]
    links.extend((p, None) for p in q["nc"])
    return rb.unique(links)


def spacing(objs):
    return min((a.distance(b) for a, b in combinations(objs, 2)), default=None)


def rails(d):
    return POWER | ({"VEXT"} if "U3" in d["schematic"]["bom"] else set())


def family_contract(d):
    q = d["schematic"]
    bom = q["bom"]
    expected = dict(oracle.NEW)
    core = nlist(q)
    if "U3" in bom:
        candidate = "TPS7A2033PDBVR"
        check(
            bom["U1"] == bom["U3"] == candidate
            and "R7" in bom
            and core["J1.3"] == "VEXT",
            "E_SPLIT_REGULATOR",
        )
        expected.update(U3=oracle.LDO, C13=oracle.T1, C14=oracle.T1, R8=oracle.PULL)
        extra = {
            "U3": ("VIN", "GND", "VIN", None, "VEXT"),
            "C13": ("VIN", "GND"),
            "C14": ("VEXT", "GND"),
            "R8": ("VEXT", "GND"),
        }
        check(
            sorted(q["nets"]["VEXT"]) == ["C14.1", "J1.3", "R8.1", "U3.5"],
            "E_EXT_ISOLATION",
        )
        for ref, nets in extra.items():
            for i, net in enumerate(nets, 1):
                check(core.pop(f"{ref}.{i}", False) == net, "E_EXT_TERMINAL", (ref, i))
        # Verify only the common subcircuit using the single-regulator pin oracle.
        # The real VEXT terminals above and all physical artwork stay distinct.
        core["J1.3"] = "VCC"
    if any(ref in bom for ref in ("R9", "R10")):
        check(
            bom.get("R9") == bom.get("R10") == SWITCH_SERIES
            and bom["R1"] == bom["R3"] == oracle.PULL,
            "E_BUTTON_BOM",
        )
        expected.update(
            R1=oracle.PULL, R3=oracle.PULL, R9=SWITCH_SERIES, R10=SWITCH_SERIES
        )
        for sw, res, net in (("S1.1", "R9", "NRST"), ("S2.2", "R10", "BOOT0")):
            check(
                core.pop(res + ".1", None) == net + "_SW"
                and core.pop(res + ".2", None) == net
                and core[sw] == net + "_SW",
                "E_BUTTON_PATH",
                sw,
            )
            core[sw] = net
    if "R7" in bom:
        check(
            bom["R7"] == oracle.PULL
            and core.pop("R7.1", None) == "VCC"
            and core.pop("R7.2", None) == "GND",
            "E_SHUNT",
        )
        expected["R7"] = oracle.PULL
    check(
        bom["R4"] == bom["R5"] and bom["R4"] in (oracle.PULL, oracle.SERIES),
        "E_PAIR_PULLS",
    )
    expected["R4"] = expected["R5"] = bom["R4"]
    mux = oracle.pin_contract(core)
    for cap, terminal, *_ in d["bypass"]:
        id = cap.split(".")[0]
        if (
            expected.get(id) == oracle.HF
            and terminal == "U2.9"
            and q["bom"][id] == ANALOG_BYPASS
        ):
            expected[id] = ANALOG_BYPASS
        if (
            expected.get(id) == oracle.BULK
            and terminal == "U2.48"
            and q["bom"][id] == oracle.T1
        ):
            expected[id] = oracle.T1
    check(
        bom.keys() == expected.keys()
        and all(ALIAS.get(bom[ref], bom[ref]) == mpn for ref, mpn in expected.items()),
        "E_FAMILY_BOM",
    )
    return expected, mux


def inventory(board, d, files, sheet, edge, profile=None):
    q = d["schematic"]
    # For optional controllers, validate the electrical partition first.
    # A wrong part or extra branch must be rejected even before CSV binding.
    if profile is not None:
        expected, mux = profile.family_contract(d)
    placed = rb.inventory(files, board, q)
    # int() also accepts underscores, surrounding whitespace and Unicode
    # digits. A second P&P reader must see an identical decimal coordinate.
    raw = rb.csv_map(
        files["placement.csv"], ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]
    )
    check(
        all(raw[k][:2] == [str(x), str(y)] for k, (x, y, _, _) in placed.items()),
        "E_PNP_UNITS",
    )
    actual = nlist(q)
    if profile is None:
        expected, mux = family_contract(d)
    check(
        placed.keys() == expected.keys() == sheet["parts"].keys()
        and nlist(sheet["schematic"]) == actual
        and sheet["schematic"]["bom"] == q["bom"],
        "E_SCHEMATIC",
    )
    terms = rb.unique([(t["id"], t) for t in sheet["terminals"]])
    check(terms.keys() == actual.keys(), "E_TERMINALS")
    pads, openings, stencil, body, marks = {}, {}, {}, {}, {}
    smt_headers = set()
    exp = defaultdict(list)
    bounds = {}
    for p in board["parts"]:
        ref, mpn, pkg = p["id"], p["mpn"], p["package"]
        family = ALIAS.get(mpn, mpn)
        check(family == expected[ref], "E_UNSUPPORTED_MPN", (ref, mpn))
        x, y, side, rot = placed[ref]
        custom = profile.package_frame(mpn) if profile is not None else None
        check(
            side == 1
            and pkg["body"] + [pkg["height"]]
            == (
                custom[0]
                if custom
                else [1050, 550, 550]
                if family == ANALOG_BYPASS
                else oracle.EXTENT[oracle.SERIES if family == SWITCH_SERIES else family]
            )
            and pkg["tolerance"] >= 50
            and pkg["court"] >= 200,
            "E_ENVELOPE",
            ref,
        )
        sheet_part = sheet["parts"][ref]
        check(
            (
                sheet_part["mpn"],
                sheet_part["at_um"],
                sheet_part["rotation"],
                sheet_part["bottom"],
            )
            == (mpn, [x, y], rot, False),
            "E_PNP_SHEET",
            ref,
        )
        body[ref] = rb.rect((x, y), *flip(pkg["body"], rot))
        bounds[ref] = body[ref].buffer(
            pkg["tolerance"] + pkg["court"], join_style="mitre"
        )
        check(edge.covers(bounds[ref]), "E_BODY_EDGE", ref)
        names = custom[1] if custom else oracle.ordinal_names(family)
        shape = (
            custom[2]
            if custom
            else [[-400, 0, 400, 600], [400, 0, 400, 600]]
            if family == ANALOG_BYPASS
            else oracle.footprint(oracle.SERIES if family == SWITCH_SERIES else family)
        )
        pth = family in (oracle.TSW, oracle.TSW6)
        if profile is not None and mpn in getattr(profile, "SMT_HEADERS", {}):
            profile.smt.check_part(p)
            smt_headers.add(ref)
        check(
            len(shape) == len(pkg["sites"]) == len(pkg["lands"])
            and set(p["bind"]) <= pkg["lands"].keys(),
            "E_CONTACTS",
            ref,
        )
        for i, ((dx, dy, w, h), site, name) in enumerate(
            zip(shape, pkg["sites"], names, strict=True), 1
        ):
            pin = str(i)
            label = f"{ref}.{pin}"
            check(
                site[0] == pin
                and site[1] == name
                and site[3] == [dx, dy]
                and site[2]
                and p["bind"].get(pin) == actual[label],
                "E_SITE",
                label,
            )
            xx, yy = oracle.dt.turn(dx, dy, rot)
            at = (x + xx, y + yy)
            land = pkg["lands"][pin]
            check(
                land["size"] == [w, h]
                and land["rect"] == (not pth)
                and land.get("pth_um") == ([1060, 1020, 20] if pth else None)
                and land["paste"] == ([0, 0] if pth else [w, h])
                and not land.get("paste_offsets")
                and not land["smd"]
                and not land.get("extra_copper_um")
                and not land.get("paste_windows_um")
                and not land.get("vip_um"),
                "E_LAND",
                label,
            )
            t = terms[label]
            check(
                (
                    t["at_um"],
                    t["size_um"],
                    t["layer"],
                    t["net"],
                    t["name"],
                    t["role"],
                    t["part"],
                    t["pin"],
                )
                == (
                    list(at),
                    list(flip([w, h], rot)),
                    side,
                    actual[label] or "",
                    name,
                    site[2],
                    ref,
                    pin,
                ),
                "E_SHEET_PIN",
                label,
            )
            wx, hy = land["mask"]
            check(wx - w == hy - h and wx - w in (60, 100), "E_MASK_EXPANSION", label)
            exp[(wx - w) // 2].append(label)
            pads[label] = flash(at, *flip([w, h], rot), rect=not pth)
            openings[label] = flash(at, *flip([wx, hy], rot), rect=not pth)
            if not pth:
                stencil[label] = pads[label]
            if family == oracle.LED:
                marks[label] = name
            elif i == 1 and (
                pth
                or ref in smt_headers
                or family in (oracle.LDO, oracle.F103)
                or (profile is not None and family == profile.MCU)
            ):
                marks[label] = "1"
    check(
        pads.keys() == actual.keys()
        and len(set(a[4] for a in pads.values())) == len(pads),
        "E_DUPLICATE_PIN",
    )
    # Rectangular envelopes use material maxima plus individual placement tolerances.
    check(
        all(
            not a.overlaps(b) and not a.contains(b) and not b.contains(a)
            for a, b in combinations(bounds.values(), 2)
        ),
        "E_COURTYARD",
    )
    headers = {
        pin: dict(at=c[4], net=actual[pin])
        for pin, c in pads.items()
        if pin not in stencil or pin.split(".")[0] in smt_headers
    }
    report = dict(
        parts=len(placed),
        pins=len(pads),
        nc=len(q["nc"]),
        nets=len(q["nets"]),
        headers=headers,
        marks=marks,
        mux=mux,
        expansion_um=dict(exp),
        body_gap_um=spacing(body.values()),
        body_edge_um=min(g.distance(edge.boundary) for g in body.values()),
        smd_pads=len(stencil),
    )
    return pads, openings, stencil, body, report


def holes(board, d, process, drill, pads, stencil):
    table = rb.unique([(tuple(t["hole"]["at"]), t) for t in process["drill_table"]])
    vias = rb.unique([(tuple(h["at"]), h) for r in d["routes"] for h in r["vias"]])
    leads = {c[4]: id for id, c in pads.items() if id not in stencil}
    check(
        table.keys() == (vias.keys() | leads.keys())
        and not (vias.keys() & leads.keys()),
        "E_HOLES",
    )
    check(
        Counter(drill)
        == Counter(flash(a, t["hole"]["tool"]) for a, t in table.items()),
        "E_EXCELLON",
    )
    for a, row in table.items():
        h = row["hole"]
        check(
            h["first"] == 1
            and h["last"] == 4
            and h["drill"] == "through"
            and not (
                h["vip"] or h["nfp"] or h["filled"] or h["capped"] or h["backdrill"]
            )
            and h["tool"] == h["finished"] + 2 * h["plate"]
            and h["plate"] >= 20
            and h["land"] - h["tool"] == 2 * row["annulus_um"]
            and h["anti"] - h["land"] >= 2 * board["gap"]
            and row["depth_um"] == sum(board["copper"] + board["dielectric"])
            and row["file"] == "PTH_L1-L4.drl",
            "E_DRILL_TABLE",
            a,
        )
        if a in leads:
            check(
                (
                    row["finish"] == "plated_open"
                    if process.get("mechanical_finish")
                    else "finish" not in row
                )
                and row["component_terminal"] == leads[a]
                and [h[k] for k in ("tool", "finished", "plate", "land")]
                == [1060, 1020, 20, 1800],
                "E_HEADER_BARREL",
                a,
            )
        else:
            check(
                (
                    row["finish"] == "tented_both_sides"
                    if process.get("mechanical_finish")
                    else "finish" not in row
                )
                and not row.get("component_terminal")
                and h == vias[a]
                and [h[k] for k in ("tool", "finished", "land")] == board["through_um"],
                "E_VIA_BARREL",
                a,
            )
    return {a: t["hole"] for a, t in table.items()}, leads


def layers(files, drilled):
    # Reconstruct both negative antipad clearings and subsequent dark annuli.
    cuts = sh.union_all([rb.disc(a, h["tool"] / 2) for a, h in drilled.items()])
    copper = {}
    shapes = {}
    for i in LAYERS:
        cmds = list(rb.signals(files, f"L{i}.gbr"))
        shapes[i] = cmds
        negatives = [rb.geometry(c) for c in cmds if not c[0]]
        if i in (2, 3):
            check(
                cmds[0][0]
                and cmds[0][1] == "rect"
                and all(
                    not c[0] and c[1] == "round" and not c[5]
                    for c in cmds[1 : 1 + len(negatives)]
                )
                and all(c[0] for c in cmds[1 + len(negatives) :]),
                "E_POLARITY",
                i,
            )
            plane = rb.geometry(cmds[0]).difference(sh.union_all(negatives))
            layer = plane.union(
                sh.union_all([rb.geometry(c) for c in cmds[1 + len(negatives) :]])
            )
        else:
            check(not negatives, "E_POLARITY", i)
            layer = sh.union_all([rb.geometry(c) for c in cmds])
        copper[i] = list(sh.get_parts(layer.difference(cuts)))
    return copper, shapes


def primitive(c):
    _, shape, w, _, at, to = c
    if shape == "rect":
        return rb.geometry(c), 0
    return (sh.LineString([at, to]) if to else sh.Point(at)), w / 2


def artwork(b, d, shapes, drilled, pads, leads, openings):
    # Use analytic axes/radii for spacing. The inscribed display polygons in the
    # topology pass can underestimate an annular gap by several nanometres.
    cols = defaultdict(list)
    actual = nlist(d["schematic"])
    via_net = {tuple(h["at"]): r["net"] for r in d["routes"] for h in r["vias"]}

    def owner(label):
        return actual[label] or "NC:" + label

    for label, c in pads.items():
        if c[4] not in leads:
            cols[1].append((c, owner(label)))
    for a, h in drilled.items():
        k = owner(leads[a]) if a in leads else via_net[a]
        for i in LAYERS:
            cols[i].append((flash(a, h["land"]), k))
    check(
        Counter(r["net"] for r in d["routes"]) == Counter(list(d["schematic"]["nets"])),
        "E_ROUTE_NET",
    )
    for r in d["routes"]:
        k = r["net"]
        w = b["rules"]["width_um"].get(k, b["line"])
        for j, (a, z, i) in enumerate(r["lines"]):
            check(i in (1, 4) and a != z, "E_SEGMENT", k)
            width = r.get("width_um", {}).get(str(j), w)
            cols[i].append(((True, "round", width, width, tuple(a), tuple(z)), k))
        if r["probe"]:
            at, i = r["probe"]
            cols[i].append((flash(at, 500), k))
    copper = []
    mask = []
    gaps = []
    tent = []
    hole_clear = []
    same = []
    near = []
    width, height = b["size"]
    e = b["rules"]["edge_um"]
    for i in LAYERS:
        expected = [c for c, k in cols[i]]
        if i in (2, 3):
            plane = b["planes"][str(i)]
            expected.append(
                flash((width // 2, height // 2), width - 2 * e, height - 2 * e, True)
            )
            for c, k in cols[i]:
                if k != plane:
                    h = drilled[c[4]]
                    check(h["anti"] - h["land"] >= 2 * b["gap"], "E_PLANE_GAP", c[4])
                    expected.append((False, *flash(c[4], h["anti"])[1:]))
                    copper.append(((h["anti"] - h["land"]) / 2, i, k, plane))
                    hole_clear.append((h["anti"] - h["tool"]) / 2)
        check(Counter(expected) == Counter(shapes[i]), "E_COPPER_ART", i)
        geom = [primitive(c) for c, k in cols[i]]
        same_union = {}
        maxrad = max(r for _, r in geom)
        tree = sh.STRtree([g for g, _ in geom])
        for j, (g, r) in enumerate(geom):
            c, net = cols[i][j]
            for other in tree.query(g, predicate="dwithin", distance=maxrad + r + 800):
                if j >= other:
                    continue
                c2, k = cols[i][other]
                delta = g.distance(geom[other][0]) - r - geom[other][1]
                if net == k:
                    if delta > 0:
                        same.append((delta, i, k))
                    if i in (1, 4) and 1e-6 < delta < b["gap"] - 1e-6:
                        # A small primitive gap can lie inside wider copper of
                        # the same net. Test only that net's union, before drill.
                        if k not in same_union:
                            same_union[k] = sh.union_all(
                                [rb.geometry(z) for z, n in cols[i] if n == k]
                            )
                        bridge = sh.shortest_line(rb.geometry(c), rb.geometry(c2))
                        unfilled = bridge.difference(same_union[k]).length
                        near.append(
                            dict(
                                layer=i,
                                net=k,
                                features=[c, c2],
                                gap_um=delta,
                                open_um=unfilled,
                                shortest_segment_um=list(bridge.coords),
                            )
                        )
                    continue
                copper.append((delta, i, net, k))
                for cmd in (c, c2):
                    if not cmd[5] and cmd[4] in drilled:
                        h = drilled[cmd[4]]
                        hole_clear.append(delta + (h["land"] - h["tool"]) / 2)
        if i in (2, 3):
            continue
        covered = [
            (c, label, owner(label))
            for label, c in openings.items()
            if i == 1 or c[4] in leads
        ]
        covered.extend(
            (flash(p["at"], p["opening_um"]), "TP:" + p["net"], p["net"])
            for p in d["contacts"]
            if p["layer"] == i
        )
        apertures = [(*primitive(c), label, net) for c, label, net in covered]
        for (a, r, x, _), (b2, s, y, _) in combinations(apertures, 2):
            gaps.append((a.distance(b2) - r - s, x, y))
        for g, r, label, net in apertures:
            for at, h in drilled.items():
                if at not in leads:
                    tent.append(g.distance(sh.Point(at)) - r - h["tool"] / 2)
            for other in tree.query(g, predicate="dwithin", distance=maxrad + r + 800):
                cmd, k = cols[i][other]
                if k != net:
                    mask.append(
                        (g.distance(geom[other][0]) - r - geom[other][1], i, label, k)
                    )
    check(
        min(copper)[0] >= b["gap"] - 1e-6 and min(mask)[0] > 0 and min(gaps)[0] >= 80,
        "E_SPACING",
        (min(copper), min(mask), min(gaps)),
    )
    return dict(
        same_net_near=near,
        min_copper_clear_um=min(copper)[0],
        mask_bridge_um=min(gaps)[0],
        mask_foreign_clear_um=min(mask)[0],
        worst_mask=min(mask),
        worst_copper=min(copper),
        worst_bridge=min(gaps),
        min_tent_clear_um=min(tent),
        min_drill_foreign_clear_um=min(hole_clear),
        min_same_net_feature_gap_um=min(same, default=[None])[0],
    )


def read_copper(files, b, d, edge, pads, openings, stencil, drilled, leads, process):
    copper, shapes = layers(files, drilled)
    owners = {}
    trees = {}
    residual = {}
    mins = []
    clear = []
    mask_gaps = []
    copper_edge = []
    # Nodes are continuous drilled copper islands. Barrel links join only physical annuli.
    links = defaultdict(set)
    anchors = defaultdict(set)

    def locate(i, at):
        hits = trees[i].query(sh.Point(at), predicate="intersects")
        check(len(hits) == 1, "E_COPPER_CONTACT", (i, at))
        return i, int(hits[0])

    for i, parts in copper.items():
        trees[i] = sh.STRtree(parts)
        residual[i] = sum(g.area for g in parts) / edge.area
        for j, g in enumerate(parts):
            check(g.is_valid and edge.covers(g), "E_COPPER_BOUNDARY", i)
            copper_edge.append(g.distance(edge.boundary))
            links[(i, j)]
    for (x, y), h in drilled.items():
        r = (h["land"] + h["tool"]) / 4
        nodes = [locate(i, (x + r, y)) for i in LAYERS]
        for node in nodes:
            links[node].update(nodes)
    actual = nlist(d["schematic"])
    for label, c in pads.items():
        x, y = c[4]
        if (x, y) in drilled:
            h = drilled[x, y]
            x += (h["land"] + h["tool"]) / 4
        anchors[locate(1, (x, y))].add(actual[label] or "NC:" + label)
    fixture = process["fixture"]
    for rail, (at, i) in fixture.items():
        anchors[locate(i, at)].add(rail)
    for i in (2, 3):
        # The dominant poured region must connect to real pins; calling it a
        # ground plane cannot hide an isolated island or an open connection.
        j = max(range(len(copper[i])), key=lambda j: copper[i][j].area)
        anchors[(i, j)].add(b["planes"][str(i)])
    seen = set()
    for origin in links:
        if origin in owners:
            continue
        group = set()
        todo = [origin]
        refs = set()
        while todo:
            node = todo.pop()
            if node in group:
                continue
            group.add(node)
            todo.extend(links[node])
            refs.update(anchors[node])
        check(len(refs) == 1, "E_SHORT_OR_FLOATING", (origin, sorted(refs)))
        owner = refs.pop()
        check(owner not in seen, "E_OPEN", owner)
        seen.add(owner)
        owners.update(dict.fromkeys(group, owner))
    check(seen == {v or "NC:" + k for k, v in actual.items()}, "E_NETLIST")
    mask = {}
    paste = {}
    for i, parts in copper.items():
        for j, g in enumerate(parts):
            for k in trees[i].query(g, predicate="dwithin", distance=700):
                if k > j and owners[i, j] != owners[i, k]:
                    mins.append(g.distance(parts[k]))
        if i in (2, 3):
            continue
        expected = {p: c for p, c in openings.items() if i == 1 or p not in stencil}
        expected.update(
            {
                "TP:" + rail: flash(
                    at, next(c["opening_um"] for c in d["contacts"] if c["net"] == rail)
                )
                for rail, (at, layer) in fixture.items()
                if layer == i
            }
        )
        check(
            Counter(rb.signals(files, f"Mask{i}.gbr")) == Counter(expected.values()),
            "E_MASK",
            i,
        )
        st = stencil if i == 1 else {}
        check(
            Counter(rb.signals(files, f"Paste{i}.gbr")) == Counter(st.values()),
            "E_PASTE",
            i,
        )
        mask[i] = {k: rb.geometry(c) for k, c in expected.items()}
        paste[i] = sh.union_all([rb.geometry(c) for c in st.values()])
        if len(mask[i]) >= 2:
            mask_gaps.append(spacing(mask[i].values()))
        for p, geom in mask[i].items():
            owner = p[3:] if p.startswith("TP:") else actual[p] or "NC:" + p
            for k in trees[i].query(geom, predicate="dwithin", distance=700):
                if owner != owners[i, k]:
                    clear.append(geom.distance(parts[k]))

        for a, h in drilled.items():
            if a in leads:
                continue
            drill = rb.disc(a, h["tool"] / 2)
            check(not any(drill.intersects(g) for g in mask[i].values()), "E_TENT", a)
    check(
        min(mins) > 0
        and min(copper_edge) >= b["rules"]["edge_um"] - 1e-6
        and min(clear) > 0
        and min(mask_gaps) >= 80 - 1e-6,
        "E_CLEARANCE",
        (min(mins), min(copper_edge), min(clear), min(mask_gaps)),
    )
    widths = [c[2] for plane in shapes.values() for c in plane if c[5] is not None]
    check(min(widths) >= b["line"], "E_WIDTH")
    return (
        dict(
            copper_fill=residual,
            physical_islands={i: len(v) for i, v in copper.items()},
            nets_and_nc=len(seen),
            min_trace_um=min(widths),
            min_copper_clear_um=min(mins),
            min_edge_um=min(copper_edge),
            mask_bridge_um=min(mask_gaps),
            mask_foreign_clear_um=min(clear),
            hole_gap_um=min(
                math.dist(a, b) - (h["tool"] + j["tool"]) / 2
                for (a, h), (b, j) in combinations(drilled.items(), 2)
            ),
            tool_ring_um=min((h["land"] - h["tool"]) / 2 for h in drilled.values()),
            via_finished_um=min(h["finished"] for h in drilled.values()),
            barrels=len(drilled),
            header_holes=len(leads),
        ),
        mask,
        paste,
        shapes,
    )


def dft(d, b, process, body, mask, paste, shapes, edge, drilled):
    q = d["fixture"]
    check(q == dict(rb.POLICY, face="both", no_access=[]), "E_FIXTURE")
    fixture = process["fixture"]
    check(
        set(fixture) == rails(d) == set(b["probes"])
        and len(b["probes"]) == len(rails(d))
        and fixture == {r["net"]: r["probe"] for r in d["routes"] if r["probe"]},
        "E_TEST_RAIL",
    )
    probes = rb.unique([(p["net"], p) for p in d["contacts"]])
    check(probes.keys() == fixture.keys(), "E_TEST_POINT")
    results = {}
    for rail, (a, i) in fixture.items():
        c = probes[rail]
        check(
            c["contact"] == "probe"
            and c["at"] == a
            and c["layer"] == i
            and c["copper_um"] == 500
            and c["opening_um"] in (560, 600)
            and flash(a, 500) in shapes[i]
            and not rb.disc(a, 250).intersects(paste[i]),
            "E_TEST_FLASH",
            rail,
        )
        p = sh.Point(a)
        clear = min(
            [edge.boundary.distance(p)]
            + [g.distance(p) for g in body.values() if i == 1]
        )
        pitch = min(
            [
                math.dist(a, at)
                for k, (at, other) in fixture.items()
                if k != rail and other == i
            ],
            default=None,
        )
        closest_hole = min(
            math.dist(a, at) - h["tool"] / 2 for at, h in drilled.items()
        )
        radius = q["tip_um"] / 2 + q["position_um"]
        margin = min(
            250 - radius,
            c["opening_um"] / 2 - radius,
            closest_hole - radius,
            clear - q["keepout_radius_um"],
        )
        check(
            (pitch is None or pitch >= q["min_pitch_um"])
            and edge.boundary.distance(p) >= q["edge_um"]
            and margin >= 0
            and 0 <= c["margin_um"] <= margin + 1e-6
            and mask[i]["TP:" + rail].covers(rb.disc(a, radius)),
            "E_PROBE_GEOMETRY",
            (rail, margin),
        )
        results[rail] = dict(
            at=a,
            face=i,
            edge_um=edge.boundary.distance(p),
            nearest_body_or_edge_um=clear,
            pitch_um=pitch,
            margin_um=margin,
            closest_hole_edge_um=closest_hole,
        )
    return dict(
        geometry_ok=True,
        required=sorted(rails(d)),
        covered=results,
        untested_signal_nets=sorted(set(d["schematic"]["nets"]) - rails(d)),
        excluded=[
            "functional ICT",
            "test fixture insertion",
            "bed of nails mechanics",
            "contact resistance",
        ],
    )


def legend(root, d, pads, stencil, bodies, profile=None):
    if not {"assembly.json", "assembly.svg"} & root.keys():
        return dict(status="missing", ok=False)
    a = read(root["assembly.json"].read_bytes())
    check(
        a["board"] == d["key"]
        and a["schema"] == "AssemblyMap/1"
        and a["units"] == "um"
        and a["view"] == "top"
        and a["axes"].startswith("x right, y up, angles CCW"),
        "E_MAP_FRAME",
    )
    lookup = rb.unique([(p["id"], p) for p in a["parts"]])
    actual = nlist(d["schematic"])
    width, height = d["board"]["size"]
    check(lookup.keys() == bodies.keys(), "E_MAP_PARTS")
    svg = ET.fromstring(root["assembly.svg"].read_bytes())
    ns = "{http://www.w3.org/2000/svg}"
    g = svg.findall(ns + "g")
    check(
        svg.tag == ns + "svg"
        and len(g) == 1
        and g[0].get("transform") == f"translate(0 {height}) scale(1 -1)",
        "E_SVG_FRAME",
    )
    check(
        all(
            e.tag in {ns + k for k in ("svg", "text", "circle", "g", "rect")}
            and not set(e.attrib)
            & {
                "style",
                "display",
                "visibility",
                "opacity",
                "fill-opacity",
                "clip-path",
                "mask",
                "class",
            }
            and ("transform" not in e.attrib or e is g[0])
            for e in svg.iter()
        ),
        "E_SVG_HIDDEN",
    )
    circles = rb.unique(
        [(e.attrib["data-pin"], e.attrib) for e in g[0].findall(ns + "circle")]
    )
    check(
        circles.keys() == actual.keys()
        and len(list(svg.iter(ns + "circle"))) == len(circles),
        "E_SVG_PINS",
    )
    rects = Counter(
        tuple(int(e.attrib[k]) for k in ("x", "y", "width", "height"))
        for e in g[0].findall(ns + "rect")
    )
    check(
        rects
        == Counter(
            (x, y, x2 - x, y2 - y)
            for x, y, x2, y2 in (b.bounds for b in bodies.values())
        ),
        "E_SVG_BODY",
    )
    texts = svg.findall(ns + "text")
    visible = Counter()
    rows = []
    for e in texts:
        size = int(e.attrib["font-size"])
        x = int(e.get("x", "0"))
        y = int(e.attrib["y"])
        check(size > 0 and e.text and 0 <= x < width + 30000, "E_SVG_TEXT")
        if x > width:
            check(
                e.get("fill") in ("#16574e", "#213e50") and y == 900 + len(rows) * 1330,
                "E_SVG_TABLE",
            )
            rows.append(e.text.split())
        elif y > 0:
            visible[e.text, x, height - y + size // 3] += 1
    check(
        any(
            "A ANODE" in e.text and "K CATHODE" in e.text and "GND RETURN" in e.text
            for e in texts
        ),
        "E_SVG_KEY",
    )
    table = []
    expected = Counter()
    for p in d["board"]["parts"]:
        id = p["id"]
        p0 = lookup[id]
        polar = p["mpn"] == oracle.LED
        smt_header = profile is not None and p["mpn"] in getattr(
            profile, "SMT_HEADERS", {}
        )
        header = id + ".1" not in stencil or smt_header
        check(
            [p0[k] for k in ("mpn", "at", "rotation", "header", "polar")]
            == [p["mpn"], p["at"], p["rot"], header, polar],
            "E_MAP_PART",
            id,
        )
        expected[id, *p["at"]] += 1
        if header or polar:
            table.append([id, p["mpn"], str(p["rot"]), "deg", "CCW"])
        labels = rb.unique([(x["id"], x) for x in p0["pins"]])
        for idx in range(1, len(p["package"]["sites"]) + 1):
            key = f"{id}.{idx}"
            title = labels.pop(key)
            at = pads[key][4]
            mark = (
                oracle.ordinal_names(oracle.LED)[idx - 1]
                if polar
                else ("1" if idx == 1 else "")
            )
            color = {"A": "#bd2932", "K": "#80398a", "1": "#ad4600", "": "#507582"}[
                mark
            ]
            check(
                title["at"] == list(at)
                and title["net"] == (actual[key] or "")
                and title["mark"] == mark,
                "E_MAP_PIN",
                key,
            )
            dot = circles[key]
            check(
                [int(dot["cx"]), int(dot["cy"])] == list(at)
                and int(dot["r"]) > 0
                and dot["fill"] == color,
                "E_SVG_POSITION",
                key,
            )
            if header or mark:
                expected[(str(idx) if header else mark), *at] += 1
            if header or polar:
                table.append([key] + ([mark] if polar else []) + [actual[key] or "NC"])
        check(not labels, "E_MAP_PIN_COUNT", id)
        if smt_header:
            profile.smt.nominal(p0, p)
    check(rows == table and visible == expected, "E_SVG_LABELS")
    check(
        svg.get("viewBox")
        == f"-1600 -4300 {width + 32100} {max(height, len(rows) * 1330 + 2700) + 5800}",
        "E_SVG_CROP",
    )
    return dict(
        status="checked",
        ok=True,
        pin_positions=len(circles),
        legend_rows=len(table),
        verified_headers=sum(p["header"] for p in a["parts"]),
        scope="top-view assembly drawing; no physical silkscreen or mating test",
    )


def screen(b, d, process, parts, cu, assembly, *, drill=None):
    # Legacy artwork retains the published 75 um replay basis. A new
    # land target separates tool excursion from the finished bore.
    if drill is not None:
        check(
            isinstance(drill, dict)
            and drill.get("through_um") == b["through_um"]
            and drill.get("position_axis_um") == 50
            and drill.get("ring_um") == process["policy"]["ring"]
            and drill.get("finished_plus_um") == 76
            and drill.get("tool_plus_um") == 75
            and type(drill.get("edge_loss_um")) is int
            and drill["edge_loss_um"] in (0, 15),
            "E_DRILL_TOLERANCE",
        )
    bore_delta = 75 if drill is None else drill["finished_plus_um"]
    extra = (
        {}
        if drill is None
        else dict(
            tool_diameter_tolerance_um=drill["tool_plus_um"],
            pad_edge_loss_um=drill["edge_loss_um"],
        )
    )
    issues = []
    unknown = []
    exact = (
        KNOWN_STACKS.get(tuple(b["dielectric"])) if b["copper"] == [35] * 4 else None
    )
    if exact is None:
        unknown.append("NO_REFERENCED_BUILDUP")
    if min(cu["copper_fill"][i] for i in (2, 3)) <= 0.60:
        issues.append("INNER_COPPER_RATIO")
    if not assembly["ok"]:
        unknown.append("NO_ASSEMBLY_MAP")
    if not cu["header_holes"] and "mechanical_finish" not in process:
        # No component barrels: native CAM declares one board-wide via finish.
        # holes() also binds every bore to a routed via and its Excellon tool.
        check(
            process.get("mechanical") == "tented both sides"
            and process.get("sequence")
            == "inner layers / lamination / mechanical / plating / tent / ENIG"
            and len(process["drill_table"]) == cu["barrels"] > 0
            and all(
                set(row) == {"annulus_um", "depth_um", "file", "hole", "operation"}
                and row["operation"] == "finished_core_mechanical"
                for row in process["drill_table"]
            ),
            "E_VIA_TENT",
        )
    elif not process.get("mechanical_finish"):
        issues.append("AMBIGUOUS_TENTED_HEADER")
    else:
        mech = process["mechanical_finish"]
        check(
            mech["component_lead"] == "plated_open"
            and mech["routed_through"] == "tented_both_sides"
            and "mask per drill_table" in process["sequence"],
            "E_HEADER_FINISH",
        )
    if 30 in parts["expansion_um"] or any(c["opening_um"] < 600 for c in d["contacts"]):
        unknown.append("EXPANSION_BELOW_50UM")
    # Engineering screens, not procurement guarantees. The newer factory page
    # states position separately from diameter. Never substitute one for the other.
    max_cu = max(b["copper"])
    if max_cu not in (35, 70):
        unknown.append("UNLISTED_COPPER_WEIGHT")
    limit = 127 if max_cu == 35 else 177.8
    if cu["tool_ring_um"] < limit:
        issues.append("CONSERVATIVE_TOOL_RING")
    if cu["min_edge_um"] < 400 or cu["mask_bridge_um"] < 100:
        issues.append("EDGE_OR_DAM")
    # Published typical alignment values are applied on each axis. The
    # 75 um foreign-copper screen remains active as an extra design reserve.
    half_exp = min(
        [
            *parts["expansion_um"].keys(),
            *((p["opening_um"] - p["copper_um"]) / 2 for p in d["contacts"]),
        ]
    )
    mask_alignment = {
        name: dict(
            per_axis_um=axis,
            radial_um=axis * math.sqrt(2),
            pad_free_um=half_exp - axis * math.sqrt(2),
            foreign_free_um=cu["mask_foreign_clear_um"] - axis * math.sqrt(2),
        )
        for name, axis in (("green_ldi", 15), ("standard", 35), ("stress", 75))
    }
    if (
        cu["mask_foreign_clear_um"] < 75
        or mask_alignment["green_ldi"]["pad_free_um"] < 0
    ):
        issues.append("MASK_REGISTRATION")
    drill_shift = 50 * math.sqrt(2)
    if cu["min_tent_clear_um"] < drill_shift + 15 * math.sqrt(2):
        issues.append("TENT_TO_OPENING")
    if cu["tool_ring_um"] < drill_shift + 50:
        issues.append("SHIFTED_TOOL_RING")
    if cu["min_drill_foreign_clear_um"] < drill_shift + b["gap"]:
        issues.append("SHIFTED_DRILL")
    if cu["hole_gap_um"] < 180 + 2 * drill_shift:
        issues.append("SHIFTED_DRILL_PAIR")
    if cu["hole_gap_um"] < 180:
        issues.append("DRILL_GAP")
    if any(row["open_um"] > 1e-6 for row in cu["same_net_near"]):
        unknown.append("SAME_NET_VOID_REVIEW")
    if cu["via_finished_um"] - bore_delta < b["min_finished_um"]:
        issues.append("FINISHED_VIA_CORNER")
    summary = {"catalog": None, "finished_nominal_um": None}
    if exact:
        catalog, nominal, pp, dk = exact
        height = nominal * 1.10
        if drill is not None:
            height = nominal + max(100, nominal * 0.10)
            extra["screen_height_high_um"] = height
        aspect = height / (cu["via_finished_um"] - bore_delta)
        if aspect > 10:
            issues.append("ASPECT_RATIO")
        summary.update(
            catalog=catalog,
            finished_nominal_um=nominal,
            finished_range_um=[nominal * 0.9, nominal * 1.1],
            max_aspect_at_assumed_diameter=aspect,
            pp_compressed_um=pp,
            pp_dk=dk,
            core_dk=4.6,
            header_tail_beyond_max_board_ref_um=2540 - nominal * 1.1,
        )
    check(
        min(h["hole"]["finished"] for h in process["drill_table"])
        >= b["min_finished_um"],
        "E_DRILL_MIN",
    )
    return dict(
        checked_nominal=not unknown and not issues,
        status="failed"
        if issues
        else ("incomplete" if unknown else "conditional_screen"),
        blockers=issues,
        missing_evidence=unknown,
        build=summary,
        nominal_model_um=sum(b["copper"] + b["dielectric"]),
        copper_um=b["copper"],
        dielectric_um=b["dielectric"],
        mask_alignment=mask_alignment,
        assumptions={
            **extra,
            "PTH_diameter_tolerance_um": bore_delta,
            "PTH_location_per_axis_um": 50,
            "soldermask": "green LPI + LDI",
            "mask_registration_per_axis_um": 15,
            "mask_color": "green",
            "edge_reserve_um": 400,
            "min_tool_ring_um": limit,
            "Tsw_post_ref_um": 640,
            "Tsw_finished_hole_um": 1020,
            "Tsw_post_diagonal_ref_um": 640 * math.sqrt(2),
            "Tsw_diameter_margin_at_min_hole_vs_ref_um": 1020
            - bore_delta
            - 640 * math.sqrt(2),
        },
        assembly_constraints=[
            "SMT reflow before separate TSW header assembly; Samtec TSW PBT is lead wave only, no lead-free reflow",
            "no claim on insertion mechanics, standoff height or fixture rigidity on thin boards",
        ],
        unverified=[
            "fabricator DFM approval, etch compensation and lot-specific plating",
            "mask registration and same-net sliver cleanup",
            "header post maximum, 2 degree sway, mating envelope and insertion force",
            "thermal relief and solderability under assembly process",
            "stencil transfer, fixture force and physical test access",
        ],
    )


def inspect(package, profile=None):
    r = read((package / "receipt.json").read_bytes())
    root = {
        p.relative_to(package).as_posix(): p
        for p in package.rglob("*")
        if p.is_file() and p != package / "receipt.json"
    }
    check(
        not any(f.is_symlink() for f in package.rglob("*"))
        and {k: sha(f.read_bytes()) for k, f in root.items()} == r["entries"],
        "E_RECEIPT",
    )
    d = read(root["design.json"].read_bytes())
    b = d["board"]
    files = rb.contents(package / "cam")
    process = read(files["process.json"])
    # A valid manifest binds bytes, not the process limits themselves.
    tech = rb.reference("library/hdi/parts23.json")["ML23"]
    check(
        process.get("process") == b.get("process") == "ML23"
        and process.get("policy") == tech,
        "E_PROCESS_POLICY",
    )
    check(
        process.get("review_only") is True
        and process["policy"]["evidence"]["qualified"] is False
        and (
            "mechanical_finish" not in process
            or process["mechanical_finish"].get("qualified") is False
        ),
        "E_PROCESS_PROMOTION",
    )
    sheet = read(root["schematic.json"].read_bytes())
    check(d["key"] == r["board"] == process["key"] == sheet["board"], "E_BOARD")
    check(
        len(b["copper"]) == 4
        and len(b["dielectric"]) == 3
        and min(b["copper"] + b["dielectric"]) > 0
        and b["copper"] == process["copper_um"]
        and b["dielectric"] == process["dielectric_um"]
        and b["planes"] == process["planes"] == {"2": "GND", "3": "VCC"}
        and "ENIG" in process["sequence"],
        "E_LAYER_STACK",
    )
    check(
        b["size"] == [54000, 40000]
        and b["min_finished_um"] >= 250
        and b["line"] >= 150
        and b["gap"] >= 150
        and b["rules"]["edge_um"] >= 400,
        "E_PROCESS_LIMITS",
    )
    edge = rb.outline(files, b)
    pads, openings, stencil, body, parts = inventory(b, d, files, sheet, edge, profile)
    drill = rb.signals(files, "PTH_L1-L4.drl")
    drilled, leads = holes(b, d, process, drill, pads, stencil)
    view = legend(root, d, pads, stencil, body, profile)
    check(sorted(c["net"] for c in d["contacts"]) == sorted(rails(d)), "E_TEST_POINT")
    data, mask, paste, shapes = read_copper(
        files, b, d, edge, pads, openings, stencil, drilled, leads, process
    )
    tests = dft(d, b, process, body, mask, paste, shapes, edge, drilled)
    data.update(artwork(b, d, shapes, drilled, pads, leads, openings))
    source = read(root["source.json"].read_bytes())
    supplier = screen(
        b, d, process, parts, data, view, drill=source.get("drill_design")
    )
    if profile is not None and hasattr(profile, "postprocess"):
        profile.postprocess(d, root, supplier, leads)
    return dict(
        key=d["key"],
        nominal_geometry_ok=True,
        assembly=view,
        fab=supplier,
        measured=False,
        qualified=False,
        production=False,
        package_sha256=sha((package / "receipt.json").read_bytes()),
        parts=parts,
        copper=data,
        dft=tests,
    )


def mutations(package, out, profile=None):
    """Re-sign modified files to force semantic validation past the digest layer."""
    import tempfile
    import shutil
    import re

    cases = {}

    def change(name, f, expected="E_"):
        with tempfile.TemporaryDirectory(prefix="tamper-", dir=out) as td:
            p = Path(td) / "package"
            shutil.copytree(package, p)
            old = read((p / "receipt.json").read_bytes())
            f(p)
            check(
                any(sha((p / k).read_bytes()) != v for k, v in old["entries"].items()),
                "E_TEST_IDENTICAL",
                name,
            )
            (p / "cam/manifest.json").write_text(
                json.dumps(rb.digests(rb.contents(p / "cam"))), encoding="utf8"
            )
            now = {k: sha((p / k).read_bytes()) for k in old["entries"]}
            check(old["entries"] != now, "E_TEST_NOOP", name)
            old["entries"] = now
            (p / "receipt.json").write_text(json.dumps(old), encoding="utf8")
            try:
                inspect(p, profile)
            except ValueError as exc:
                msg = str(exc)
                check(msg.startswith(expected), "E_UNEXPECTED_REJECTION", (name, msg))
                cases[name] = msg[:180]
            else:
                raise ValueError("E_TAMPER_ACCEPTED " + name)

    def mutate(filename, fn):
        def f(p):
            file = p / filename
            value = read(file.read_bytes())
            fn(value)
            file.write_text(json.dumps(value), encoding="utf8")

        return f

    def part(v, ref):
        return next(p for p in v["board"]["parts"] if p["id"] == ref)

    def alter(filename, fn):
        def change(p):
            file = p / filename
            current = file.read_text("utf8")
            mutated = fn(current)
            check(mutated != current, "E_MUTATION_NO_CHANGE", filename)
            file.write_text(mutated, encoding="utf8")

        return change

    def first_flash(v):
        return re.sub(r"(?m)^X\d+Y\d+D03\*\n", "", v, count=1)

    def join_header(p):
        s = read((p / "schematic.json").read_bytes())
        coords = [
            next(t["at_um"] for t in s["terminals"] if t["id"] == key)
            for key in ("J1.1", "J1.2")
        ]
        v = (p / "cam/L1.gbr").read_text("ascii")
        tool = re.search(r"%ADD(\d+)C,0\.\d+\*%", v)[1]
        line = f"D{tool}*\n" + "".join(
            f"X{x * 1000}Y{y * 1000}D0{m}*\n" for (x, y), m in zip(coords, [2, 1])
        )
        (p / "cam/L1.gbr").write_text(
            v.replace("M02*", line + "M02*"), encoding="ascii"
        )

    change(
        "header_reflection",
        mutate(
            "design.json", lambda v: part(v, "J2")["package"]["sites"][0][3].reverse()
        ),
        "E_SITE",
    )
    change(
        "led_polarity",
        mutate(
            "design.json",
            lambda v: part(v, "D1")["package"]["sites"][0].__setitem__(1, "A"),
        ),
        "E_SITE",
    )
    change(
        "ldo_body",
        mutate("design.json", lambda v: part(v, "U1")["package"].update(height=10)),
        "E_ENVELOPE",
    )
    change(
        "header_lead",
        mutate(
            "design.json",
            lambda v: part(v, "J3")["package"]["lands"]["1"].update(
                pth_um=[900, 860, 20]
            ),
        ),
        "E_LAND",
    )
    change(
        "header_angle",
        mutate(
            "design.json",
            lambda v: part(v, "J1").update(rot=(part(v, "J1")["rot"] + 180) % 360),
        ),
        "E_PNP",
    )
    change(
        "copper_weight",
        mutate("cam/process.json", lambda v: v["copper_um"].__setitem__(1, 1)),
        "E_LAYER_STACK",
    )

    policy = read((package / "cam/process.json").read_bytes())
    if "mechanical_finish" not in policy and all(
        "component_terminal" not in row for row in policy["drill_table"]
    ):
        change(
            "smt_uncovered_bores",
            mutate("cam/process.json", lambda v: v.update(mechanical="uncovered")),
            "E_VIA_TENT",
        )
        change(
            "smt_no_tent_step",
            mutate(
                "cam/process.json",
                lambda v: v.update(sequence=v["sequence"].replace("/ tent ", "")),
            ),
            "E_VIA_TENT",
        )
        change(
            "smt_per_bore_override",
            mutate(
                "cam/process.json",
                lambda v: v["drill_table"][0].update(finish="plated_open"),
            ),
            "E_VIA_BARREL",
        )

    def corrupt_tool(value):
        match = re.search(r"(?m)^T[0-9]+C([0-9]+[.][0-9]+)", value)
        check(match is not None, "E_DRILL_TOOL")
        return (
            value[: match.start(1)]
            + f"{float(match[1]) + 0.010:.3f}"
            + value[match.end(1) :]
        )

    change(
        "drill_diameter",
        alter("cam/PTH_L1-L4.drl", corrupt_tool),
        "E_EXCELLON",
    )
    face = "cam/Mask4.gbr"
    if "D03*" not in (package / face).read_text("ascii"):
        face = "cam/Mask1.gbr"
    change("lost_mask", alter(face, first_flash), "E_MASK")
    change("lost_paste", alter("cam/Paste1.gbr", first_flash), "E_PASTE")
    change(
        "wrong_anti",
        alter(
            "cam/L2.gbr",
            lambda v: (
                v.split("%LPC*%", 1)[0]
                + "%LPC*%"
                + first_flash(v.split("%LPC*%", 1)[1])
            ),
        ),
        (
            "E_COPPER_CONTACT",
            "E_POLARITY",
            "E_COPPER_ART",
            "E_SHORT_OR_FLOATING",
            "E_OPEN",
        ),
    )
    change("short", join_header, "E_SHORT_OR_FLOATING")
    change(
        "missing_trace",
        alter("cam/L1.gbr", lambda v: re.sub(r"(?m)^X\d+Y\d+D01\*\n", "", v, count=1)),
        ("E_OPEN", "E_COPPER_ART", "E_COPPER_CONTACT", "E_SHORT_OR_FLOATING"),
    )
    change(
        "tip_collision",
        mutate("design.json", lambda v: v["fixture"].update(tip_um=1000)),
        "E_FIXTURE",
    )
    change(
        "lost_probe",
        mutate("design.json", lambda v: v["contacts"].pop()),
        ("E_TEST_POINT", "E_TEST_RAIL"),
    )
    trial = read((package / "design.json").read_bytes())
    if profile is not None:
        profile.extra_negatives(trial, change, mutate, part)
    if profile is None and "R7" in trial["schematic"]["bom"]:

        def shunt(v):
            extra = next(p for p in v["board"]["parts"] if p["id"] == "R7")
            extra["bind"]["2"] = "VCC"

        change("shunt_short", mutate("design.json", shunt), "E_SITE")
    if "U3" in trial["schematic"]["bom"]:
        change(
            "external_mistie",
            mutate("design.json", lambda v: part(v, "J1")["bind"].update({"3": "VCC"})),
            "E_SITE",
        )
        change(
            "dropped_external_probe",
            mutate(
                "design.json",
                lambda v: v.update(
                    contacts=[p for p in v["contacts"] if p["net"] != "VEXT"]
                ),
            ),
            "E_TEST_POINT",
        )
    if any(p["mpn"] == ANALOG_BYPASS for p in trial["board"]["parts"]):

        def bypass(v):
            first = next(p for p in v["board"]["parts"] if p["mpn"] == ANALOG_BYPASS)
            first["package"]["lands"]["1"]["size"] = [900, 1200]

        change("wrong_0402", mutate("design.json", bypass), "E_LAND")
    if (package / "assembly.json").is_file():
        change(
            "legend_units",
            mutate("assembly.json", lambda v: v.update(units="mm")),
            "E_MAP_FRAME",
        )
        change(
            "legend_mark",
            mutate(
                "assembly.json",
                lambda v: next(a for a in v["parts"] if a["id"] == "D1")["pins"][
                    0
                ].update(mark="A"),
            ),
            "E_MAP_PIN",
        )
        change(
            "legend_ground",
            alter("assembly.svg", lambda v: v.replace("GND", "NC")),
            "E_SVG_KEY",
        )
        change(
            "legend_hide",
            alter(
                "assembly.svg",
                lambda v: v.replace("<circle ", '<circle visibility="hidden" ', 1),
            ),
            "E_SVG_HIDDEN",
        )
        change(
            "legend_connector",
            alter("assembly.svg", lambda v: v.replace("J1.1   ", "J1.2   ")),
            "E_SVG_LABELS",
        )
    return dict(rejected=len(cases), reasons=cases)


def main(select=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--mutate", action="store_true")
    cli.add_argument(
        "--require-screen",
        action="store_true",
        help="Fail unless the documented nominal engineering screen passes",
    )
    args = cli.parse_args()
    check(
        not args.out.resolve().is_relative_to(args.package.resolve()),
        "E_OUTPUT_INSIDE_INPUT",
    )
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        profile = select(args.package) if select else None
        report = inspect(args.package, profile)
        if args.mutate:
            report["counterexamples"] = mutations(args.package, args.out, profile)
        good = not args.require_screen or report["fab"]["checked_nominal"]
    except (
        ValueError,
        oracle.dt.AuditError,
        KeyError,
        StopIteration,
        AssertionError,
        TypeError,
        OSError,
        ET.ParseError,
        IndexError,
    ) as exc:
        report = {
            "error": type(exc).__name__,
            "message": str(exc)[:1000],
            "nominal_geometry_ok": False,
            "qualified": False,
            "production": False,
        }
        good = False
    (args.out / "fabrication.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf8",
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "key",
                    "nominal_geometry_ok",
                    "assembly",
                    "fab",
                    "error",
                    "message",
                )
                if k in report
            },
            ensure_ascii=False,
        )
    )
    if not good:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
