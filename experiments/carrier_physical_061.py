"""Independent receipt and drilled CAM topology for through-hole carrier boards.

Does not run the native geometry solver. Does not grant DFM/DFT or ERC.
"""

from collections import Counter, defaultdict
from itertools import groupby
from math import dist
from pathlib import Path
import json
import re
import shapely as sh
import readback_034 as rb

check = rb.check


def serialized(x):
    raw = json.dumps(
        x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    if "e-0" not in raw:
        return raw

    # Rust's locked f64 writer uses fixed notation down to 1e-5 and
    # single-digit negative exponents below that. Never rewrite strings.
    def numeric(m):
        value = m[0]
        if value.startswith('"'):
            return value
        if value.endswith("e-05"):
            from decimal import Decimal

            return format(Decimal(value), "f")
        return value.replace("e-0", "e-")

    return re.sub(r'"(?:[^"\\]|\\.)*"|-?\d(?:\.\d+)?e-0[5-9]', numeric, raw)


def canonical(x):
    return rb.sha(serialized(x).encode())


def document(path):
    return rb.read(Path(path).read_bytes())


def package(pkg, *, parent=None):
    pkg = Path(pkg)
    receipt = document(pkg / "receipt.json")
    indexed = receipt["entries"]
    actual = {}
    for file in pkg.rglob("*"):
        check(not file.is_symlink(), "E_SYMBOLIC")
        name = file.relative_to(pkg).as_posix()
        if name != "receipt.json" and file.is_file():
            actual[name] = rb.sha(file.read_bytes())
    schema = "ReviewPackage/1" if parent is None else "ReviewBranch/1"
    check(indexed == actual and receipt["schema"] == schema, "E_PACKAGE")
    revision = rb.sha(
        rb.encode(
            [
                indexed[k]
                for k in (
                    "request.json",
                    "design.json",
                    "schematic.json",
                    "cam/manifest.json",
                )
            ]
        )
    )
    if parent is not None:
        check(
            parent["schema"] == "ReviewPackage/1"
            and receipt["parent"] == parent["revision"]
            and len(receipt["moves"]) == 1
            and receipt["moves"][0]["from"] == parent["revision"]
            and receipt["physical_revision"] == revision
            and all(receipt.get(k) == parent.get(k) for k in (
                "engine", "books", "base_spec", "design_spec", "brief_digest",
                "execution", "execution_digest", "policy_digest", "engineering_hold"
            )),
            "E_EDIT_PARENT",
        )
        revision = canonical([
            schema, parent["revision"], receipt["moves"][0],
            receipt["library_sha256"], revision
        ])
    check(
        receipt["revision"] == revision
        and indexed["request.json"] == receipt["brief_digest"]
        and receipt["projection"]["mapping_sha256"] == indexed["schematic.json"],
        "E_REVISION",
    )
    d, src, review, sheet = [
        document(pkg / (k + ".json"))
        for k in ("design", "source", "review", "schematic")
    ]
    q = d["schematic"]
    for x in (receipt, review, d):
        check(
            all(x[k] is False for k in ("production", "measured", "qualified")),
            "E_CLAIM",
        )
    selected = review["candidate"]
    for k in ("base_key", "board", "key", "routes", "contacts", "fixture", "open"):
        check(canonical(d[k]) == canonical(selected[k]), "E_ACCESS_BIND", k)
    original = src.get("schematic", src)
    check(
        original["bom"] == q["bom"] == sheet["schematic"]["bom"]
        and rb.assign(original) == rb.assign(q) == rb.assign(sheet["schematic"]),
        "E_LOGIC",
    )
    routes = canonical(d["routes"])
    manifest = indexed["cam/manifest.json"]
    check(
        receipt["board"] == sheet["board"] == review["board"] == d["key"]
        and sheet["review"]["routes_sha256"] == routes
        and d["base_key"] == receipt["source_key"]
        and selected["ok"] is True,
        "E_FINAL",
    )
    artifact = review["artifact"]
    held = receipt.get("engineering_hold")
    check((receipt.get("engine") == "buck_layout") == (src.get("mode") == "standalone_buck"),
          "E_CONVERTER_BIND")
    phase = receipt.get("engine") == "phase_bridge"
    check(phase == (src.get("mode") == "phase_bridge"), "E_PHASE_BIND")
    # Earlier USB deliveries have no stock or mode, and no structural holds.
    stock_usb = isinstance(src.get("electrical"), dict) and src["electrical"].get("topology") == "bus_ldo_io"
    if stock_usb or src.get("mode") == "usb_uart" or (
        receipt.get("engine") == "usb_uart" and (held is not None or "stock" in src)
    ):
        check(receipt.get("engine") == src.get("mode") == "usb_uart" and stock_usb
              and canonical(src.get("stock")) == canonical(
                  {k:src[k] for k in ("drill_design", "laminate", "stock_provenance")}),
              "E_USB_STOCK_BIND")
        check(src["physical"]["all_screens_met"] is d["physical"]["all_screens_met"]
              is receipt["power"]["ok"] is review["power"]["ok"] is (held is None)
              and (held is None or held["holds"] == ["upstream", "power_or_thermal"]),
              "E_USB_STOCK_HOLD")
    memory = receipt.get("engine") == "ddr_controller"
    check(memory == (src.get("mode") == "ddr_controller"), "E_MEMORY_BIND")
    if memory:
        from ddr_readback import binding

        binding(d, src, review, receipt)
    integrated = receipt.get("engine") == "ether_controller"
    check(integrated == (src.get("mode") == "ether_controller"), "E_INTEGRATED_BIND")
    if integrated:
        final = src["solution"]
        proof = src["signal_check"]
        check(held and review["holds"]==["upstream"] and src["ok"] is False
              and receipt["holds"]==src["holds"] and bool(src["holds"]) and src["geometry_ok"] is True
              and final["key"]==d["key"] and final["board"]==d["board"] and final["ok"] is True
              and canonical(final["routes"])==routes and not selected["added"]
              and src["required_access"]==d["required_access"]==selected["nets"]==final["dft"]["nets"]
              and final["dft"]["key"]==d["key"] and final["dft"]["contacts"]==d["contacts"]
              and not final["dft"]["missing"] and src["fixture"]==d["fixture"]
              and proof["ok"] is True and proof["board_key"]==d["key"]
              and proof["routes_sha256"]==routes and all(proof[k] is False for k in ("protocol","qualified","measured")),
              "E_INTEGRATED_FINAL")
    if phase:
        final = src["solution"]
        check(held and review["holds"] == ["upstream"] and src["ok"] is False
              and receipt["holds"] == src["holds"] and bool(src["holds"])
              and len(d["board"]["copper"]) == 6 and src["geometry_ok"] is True
              and final["key"] == d["key"] and final["board"] == d["board"]
              and canonical(final["routes"]) == routes and not selected["added"]
              and src["required_access"] == d["required_access"] == selected["nets"] == final["dft"]["nets"]
              and final["dft"]["contacts"] == d["contacts"] and not final["dft"]["missing"]
              and final["dft"]["key"] == d["key"] and src["fixture"] == d["fixture"]
              and final["ok"] is True and final["trunks"]["ok"] is True
              and final["bypass"] == receipt["links"], "E_PHASE_FINAL")
    regulated_screen = receipt.get("engine") == "module_assembly" and (
        "rail_screen" in receipt["execution"]["brief"].get("electrical", {})
    )
    if regulated_screen:
        from module_screen import verify_review

        verify_review(d, src, review, receipt)
    if held is not None:
        check(
            receipt["execution"]["op"] == "hardware_project"
            and (regulated_screen or receipt["engine"] in {"analog_capture", "can485_design", "buck_layout", "bga_controller", "phase_bridge", "ether_controller", "usb_uart", "ddr_controller"})
            and held["status"] == d["status"] == "structure_only"
            and d["holds"] == held["holds"]
            and (phase or integrated or memory or receipt["holds"] == held["holds"])
            and d["ok"] is False
            and d["geometry_ok"] is True
            and sheet["review"]["held"] is receipt["projection"]["held"] is True
            and sheet["review"]["upstream"]["ok"] is False
            and sheet["review"]["upstream"]["holds"] == held["holds"]
            and held["manifest"] == manifest
            and artifact == {"status": "blocked"}
            and review["ok"] is False
            and held["holds"] == review["holds"]
            and bool(held["holds"])
            and set(held["holds"]) <= {"upstream", "power_or_thermal"}
            and not review["access"]["missing"],
            "E_HELD_REVIEW",
        )
    else:
        check(
            review["ok"] is True
            and artifact.get("manifest_sha256") == manifest
            and artifact["status"] in {"ready", "review_export", "exact"},
            "E_CAM_STATE",
        )
    if src.get("key"):
        check(d["base_key"] == src["key"], "E_BASE_KEY")
    identity = dict(
        board=d["key"],
        revision=revision,
        engineering_hold=held,
        receipt_sha256=rb.sha((pkg / "receipt.json").read_bytes()),
        source_sha256=indexed["source.json"],
        design_sha256=indexed["design.json"],
        request_sha256=indexed["request.json"],
        routes_sha256=routes,
        manifest_sha256=manifest,
    )
    return d, src, receipt, identity


def flash(at, w, h=None):
    return (
        True,
        "round" if h is None else "rect",
        w,
        w if h is None else h,
        tuple(at),
        None,
    )


def lead_hole(land, pt, b, n, net, policy):
    """A single round component lead, independent of the routing drill family."""
    tool, bore, plate = land["pth_um"]
    diameter, height = land["size"]
    check(
        not land["rect"] and not land["smd"] and diameter == height
        and all(type(v) is int and 2 <= v <= 30000 and v % 2 == 0
                for v in (tool, bore, diameter))
        and type(plate) is int and 12 <= plate <= 80
        and diameter > tool and tool == bore + 2 * plate
        and land["paste"] == [0, 0] and land.get("paste_offsets") == []
        and not any(land.get(k) for k in ("paste_windows_um", "chamfer_um")),
        "E_LEAD_LAND", pt,
    )
    gap = max(b["gap"], b["rules"].get("clearance", {}).get(net, 0))
    return dict(at=list(pt), tool=tool, finished=bore, plate=plate, land=diameter,
                first=1, last=n, drill="through", filled=False, vip=False,
                capped=False, nfp=[], backdrill=None,
                anti=max(diameter + 2 * gap, tool + 2 * policy["hole_gap"]))


def extensions(site, xy, land):
    """Local orthogonal rectangles, zero overlap is allowed only at a shared edge."""
    rects = land.get("extra_copper_um", [])
    if not rects:
        return []
    check(land["rect"] and not land["smd"] and len(rects) <= 64
          and not any(land.get(k) for k in ("pth_um", "vip_um", "chamfer_um")),
          "E_SCOPE_COMPOSITE")
    placed = []
    for dx, dy, w, h in rects:
        check(all(type(z) is int for z in (dx, dy, w, h))
              and all(2 <= z <= 30000 and z % 2 == 0 for z in (w, h)), "E_EXTENSION")
        placed.append(flash(*rb.pose(site, xy[0]+dx, xy[1]+dy, w, h)))
    outline = sh.union_all([rb.geometry(c) for c in placed]
                           + [rb.rect(*rb.pose(site, *xy, *land["size"]))])
    check(outline.geom_type == "Polygon" and not outline.interiors, "E_EXTENSION_CONNECT")
    return placed


def mounting(files, b, order):
    """Check absolute board drills and resolve package-relative locator pins."""
    n=len(b["copper"])
    expected = {}
    for at, dia in b.get("npth", []):
        check(isinstance(at, list) and len(at) == 2 and all(type(v) is int for v in at)
              and type(dia) is int and 2 <= dia <= 30000 and dia % 2 == 0
              and tuple(at) not in expected, "E_MOUNT", at)
        expected[tuple(at)] = dia
    for name, offset, diameter in b.get("mounts", []):
        check(isinstance(offset, list) and len(offset) == 2 and all(type(v) is int for v in offset)
              and type(diameter) is int and 2 <= diameter <= 30000 and diameter % 2 == 0,
              "E_MOUNT", name)
        pt = rb.pose(order[name], *offset)[0]
        check(pt not in expected, "E_MOUNT", pt)
        expected[pt] = diameter
    if not expected:
        return {}
    commands=list(rb.signals(files, f"NPTH_L1-L{n}.drl"))
    check(Counter(commands)==Counter(flash(p,w) for p,w in expected.items()), "E_NPTH_CAM")
    return expected


def via_in_pad(spec, b, name, net, at, args, pad):
    tool, bore, dia=args
    floor=spec["policy"]
    check(all(type(v) is int for v in args) and 0<bore<tool<dia and (tool-bore)%2==0
          and pad.covers(rb.disc(at,dia/2)) and not net.startswith("!"),"E_VIP_LAND",name)
    gap = max(b["gap"], b["rules"].get("clearance",{}).get(net,0))
    return dict(at=list(at),tool=tool,finished=bore,plate=(tool-bore)//2,land=dia,
        first=1,last=len(b["copper"]),drill="through",filled=True,capped=True,vip=True,
        nfp=[],backdrill=None,anti=max(dia+2*gap,tool+2*floor["hole_gap"]))


def copper_input(d, files, root=".", *, leads=None, fixed=None, mounts=None):
    b = d["board"]
    q = d["schematic"]
    n, drill, _ = rb.stack_info(b["copper"])
    origin = d.get("source", {})
    if b["npth"]:
        holes = origin.get("composition", {}).get("ir", {}).get("holes", [])
        check(holes and all(h.get("type") == "NPTH" for h in holes)
              and [[h["at"],h["diameter"]] for h in holes] == b["npth"], "E_MOUNT_TABLE")
    check(
        (not b["npth"] or (origin.get("op") in ("module_assembly","mixed_capture") and not b.get("mounts")))
        and set(map(int, b["planes"])) <= set(range(2, n)),
        "E_SCOPE_STACK",
    )
    check(not d["open"], "E_DESIGN_OPEN")
    spec = rb.read(files["process.json"])
    check(rb.digests(files) == rb.read(files["manifest.json"]), "E_HASH")
    check(
        spec["key"] == d["key"]
        and spec["planes"] == b["planes"]
        and spec["copper_um"] == b["copper"]
        and spec["dielectric_um"] == b["dielectric"],
        "E_STACK_BIND",
    )
    rb.npth_clearance(b, spec)
    order = rb.inventory(files,b,q,mounts=bool(b.get("mounts") or b["npth"]))
    if fixed is None:
        fixed={}
    if b.get("mounts") or b["npth"]:
        check(mounts is not None, "E_SCOPE_MOUNTS")
        mounts.update(mounting(files,b,order))
    edge = rb.outline(files, b)
    routes = rb.unique([(r["net"], r) for r in d["routes"]])
    check(set(routes) == set(q["nets"]), "E_ROUTE_NET")
    names = rb.assign(q)
    layers = range(1, n + 1)
    positive = {i: [] for i in layers}
    holes = {}
    pins = {}
    if leads is None:
        leads = {}
    legacy = (
        rb.reference(Path(root) / "library/hdi/parts23.json")
        if any(not p.get("package") for p in b["parts"])
        else {}
    )
    for p in b["parts"]:
        ref = p["id"]
        pkg = p.get("package") or legacy[p["mpn"]]
        balls = pkg.get("kind") == "BGA"
        for pin, fn, role, (x, y), key in pkg["sites"]:
            name = ref + "." + pin
            land = pkg["lands"][key]
            lead = land.get("pth_um") is not None
            if balls:
                w, h = land["size"]
                check(land["rect"] is False and not lead and not land.get("chamfer_um")
                      and type(w) is type(h) is int and w == h > 0, "E_BALL_LAND", name)
            check(
                (lead or land["rect"] or balls)
                and not land.get("chamfer_um")
                and (not land.get("vip_um") or (land["rect"] and not lead and not balls
                     and not land.get("extra_copper_um")))
                and (not land.get("extra_copper_um") or (n == 6 and land["rect"] and not lead)),
                "E_SCOPE_PAD",
                name,
            )
            pt, w, h = rb.pose(order[ref], x, y, *land["size"])
            net = names[name]
            check(
                name not in pins and (p["bind"].get(pin) or "!" + name) == net,
                "E_PIN_BIND",
                name,
            )
            face = order[ref][2]
            pins[name] = (face, pt, w, h, net)
            if lead:
                check(pt not in holes, "E_LEAD_OWNER", name)
                hole = lead_hole(land, pt, b, n, net, spec["policy"])
                holes[pt] = (hole, net)
                leads[pt] = name
                for i in layers:
                    positive[i].append((flash(pt, w), net))
            else:
                positive[face].append((flash(pt, w, None if balls else h), net))
                positive[face].extend((c, net) for c in extensions(order[ref], (x, y), land))
                for dx,dy,tool,finished,diameter in land.get("vip_um",[]):
                    center=rb.pose(order[ref],x+dx,y+dy)[0]
                    check(center not in holes, "E_VIP_OWNER",center)
                    via=via_in_pad(spec,b,name,net,center,(tool,finished,diameter),rb.rect(pt,w,h))
                    fixed[center]=name
                    holes[center]=(via,net)
                    for i in layers:
                        if i!=face:
                            positive[i].append((flash(center,diameter),net))
    check(set(pins) == set(names), "E_TERMINALS")
    pair_width={}
    declared=b["rules"].get("pair_width_um",{})
    for pair in b.get("coupled",[]):
        first,second=pair["nets"]
        if first in declared:
            check(first!=second and not {first,second}&pair_width.keys(),"E_PAIR_WIDTH")
            pair_width[first]=pair_width[second]=declared[first]
    check(set(declared)<=pair_width.keys(),"E_PAIR_WIDTH")
    for net, r in routes.items():
        widths = r.get("width_um", {})
        check(set(widths) <= {str(j) for j in range(len(r["lines"]))}, "E_WIDTH_INDEX")
        for j, (a, z, i) in enumerate(r["lines"]):
            default=pair_width.get(net,b["rules"].get("width_um", {}).get(net,b["line"]))
            w=widths.get(str(j),default)
            check(
                type(w) is int
                and w > 0
                and a != z
                and i in layers
                and str(i) not in b["planes"],
                "E_SEGMENT",
            )
            positive[i].append(((True, "round", w, w, tuple(a), tuple(z)), net))
        if r["probe"]:
            at, i = r["probe"]
            check(i in (1, n), "E_PROBE_FACE")
            positive[i].append((flash(at, 500), net))
        for v in r["vias"]:
            pt = tuple(v["at"])
            check(
                pt not in holes
                and v["drill"] == "through"
                and (v["first"], v["last"]) == (1, n)
                and not v["nfp"]
                and not v["backdrill"]
                and 0 < v["finished"] < v["tool"] < v["land"]
                and v["tool"] - v["finished"] == 2 * v["plate"],
                "E_VIA_BIND",
                pt,
            )
            holes[pt] = (v, net)
            for i in layers:
                positive[i].append((flash(pt, v["land"]), net))
    table = rb.unique(
        [(tuple(x["hole"]["at"]), x["hole"]) for x in spec["drill_table"]]
    )
    check({pt: h for pt, (h, _) in holes.items()} == table, "E_DRILL_TABLE")
    if "through_opening_um" in b.get("rules", {}):
        # Python considers True == 1 and 1.0 == 1. A typed hole is part of the binding.
        check(all(canonical(h) == canonical(table[pt]) for pt, (h, _) in holes.items()),
              "E_DRILL_TABLE")
    for row in spec["drill_table"]:
        pt = tuple(row["hole"]["at"])
        check(row.get("component_terminal") == leads.get(pt,fixed.get(pt)), "E_LEAD_OWNER", pt)
    basis = rb.drill_basis(b, spec, fixed)
    expected = Counter(flash(pt, rb.drill_value(h, basis, pt in leads)) for pt, (h, _) in holes.items())
    check(Counter(rb.signals(files, drill)) == expected, "E_DRILL_CAM")
    return positive, holes, pins, edge


def topology(d, files, root="."):
    """Compare flash/stroke inventories and rederive connectivity from actual Gerbers."""
    leads = {}
    fixed, mounts={},{}
    args=copper_input(d,files,root,leads=leads,fixed=fixed,mounts=mounts)
    facts,geo=copper_graph(d,files,*args,leads=leads,fixed=fixed,mounts=mounts)
    if fixed:
        geo["fixed"]=fixed
        facts["fixed_count"]=len(fixed)
    if mounts:
        geo["mounts"]=mounts
        facts["mount_count"]=len(mounts)
    if leads:
        geo["leads"] = leads
        facts["lead_count"] = len(leads)
    return facts, geo


def copper_graph(d, files, positive, holes, pins, edge, *, fixed=None, leads=None, mounts=None):
    """Use a prechecked inventory. Fixed maps tool centres to actual owning pin IDs."""
    b = d["board"]
    drill = sh.union_all([rb.disc(pt, h["tool"] / 2) for pt, (h, _) in holes.items()])
    trees = {}
    count = {}
    fill = {}
    planes = {}
    actual = {}
    before = {}
    for i, records in positive.items():
        net = b["planes"].get(str(i))
        regions = any(isinstance(c[1], tuple) for c, _ in records)
        obs = list(rb.signals(files, f"L{i}.gbr", regions=regions))
        required = [c for c, _ in records]
        if net:
            w, h = b["size"]
            m = b["rules"].get("edge_um", 300)
            plane = flash((w // 2, h // 2), w - 2 * m, h - 2 * m)
            antis = [
                (False, *flash(pt, z["anti"])[1:])
                for pt, (z, k) in holes.items()
                if k != net
            ]
            gap = rb.npth_clearance(b)
            antis.extend((False, *flash(pt, dia + 2*gap)[1:]) for pt,dia in (mounts or {}).items())
            check(
                obs[0] == plane and Counter(obs[1 : 1 + len(antis)]) == Counter(antis),
                "E_PLANE",
                i,
            )
            required.extend([plane, *antis])
        check(Counter(obs) == Counter(required), "E_COPPER_ART", i)
        actual[i] = len(obs)
        art = sh.GeometryCollection()
        for dark, group in groupby(obs, key=lambda c: c[0]):
            region = sh.union_all([rb.geometry(c) for c in group])
            art = art.union(region) if dark else art.difference(region)
        for pt,dia in (mounts or {}).items():
            check(edge.covers(rb.disc(pt,dia/2)) and not art.intersects(rb.disc(pt,dia/2)),
                  "E_NPTH_COPPER",(i,pt))
        before[i] = art
        metal = art.difference(drill)
        check(
            metal.is_valid and not metal.is_empty and edge.covers(metal),
            "E_BOUNDARY",
            i,
        )
        fill[i] = metal.area / edge.area
        components = sh.get_parts(metal)
        count[i] = len(components)
        trees[i] = sh.STRtree(components)
        if net:
            planes[i] = (
                int(max(range(count[i]), key=lambda k: components[k].area)),
                net,
            )

    def hit(i, pt):
        rows = trees[i].query(sh.Point(pt), predicate="intersects")
        check(len(rows) == 1, "E_COPPER_HIT", [i, pt])
        return i, int(rows[0])

    links = {(i, j): set() for i in trees for j in range(count[i])}
    rings = {}
    for (x, y), (via, net) in holes.items():
        r = (via["tool"] + via["land"]) / 4
        row = set()
        for i in trees:
            nodes = {
                hit(i, (x + dx, y + dy))
                for dx, dy in [(r, 0), (-r, 0), (0, r), (0, -r)]
            }
            check(len(nodes) == 1, "E_ANNULUS", (x, y))
            rings[i, (x, y)] = nodes.pop()
            row.add(rings[i, (x, y)])
        for node in row:
            links[node].update(row)
    anchors = defaultdict(set)
    for name, (i, pt, w, h, net) in pins.items():
        # A validated component barrel may remove the pad centre. The annulus
        # on that face is real copper. A routed hole is never a substitute.
        if leads and leads.get(pt) == name:
            via, owner = holes[pt]
            check(not (via["vip"] or via["filled"] or via["capped"])
                  and owner == net and via["land"] == w == h, "E_LEAD_ANCHOR", name)
            anchors[rings[i, pt]].add(net)
        elif fixed and fixed.get(pt) == name:
            via, owner = holes[pt]
            check(via["vip"] and via["filled"] and via["capped"] and owner == net
                  and via["land"] <= min(w, h), "E_FIXED_ANCHOR", name)
            anchors[rings[i, pt]].add(net)
        else:
            anchors[hit(i, pt)].add(net)
    owners = {}
    seen = set()
    for node in links:
        if node in owners:
            continue
        todo = [node]
        group = set()
        nets = set()
        while todo:
            v = todo.pop()
            if v in group:
                continue
            group.add(v)
            todo.extend(links[v])
            nets.update(anchors[v])
        check(nets, "E_FLOAT", node)
        check(len(nets) == 1, "E_SHORT", sorted(nets))
        net = nets.pop()
        check(net not in seen, "E_OPEN", net)
        seen.add(net)
        owners.update(dict.fromkeys(group, net))
    check(seen == set(rb.assign(d["schematic"]).values()), "E_PARTITION")
    for i, (j, net) in planes.items():
        check(owners[i, j] == net, "E_PLANE_NET", i)
    for (i, pt), node in rings.items():
        check(owners[node] == holes[pt][1], "E_VIA_NET", pt)
    for i, items in positive.items():
        for c, net in items:
            for pt in (c[4], c[5]):
                if pt is None:
                    continue
                at = next(
                    (p for p, (v, k) in holes.items() if dist(pt, p) <= v["tool"] / 2),
                    None,
                )
                node = rings[i, at] if at is not None else hit(i, pt)
                check(owners[node] == net, "E_TRACE_NET", [i, pt])
    result = dict(
        connected=True,
        nets=len(d["schematic"]["nets"]),
        nc=len(d["schematic"]["nc"]),
        terminals=len(pins),
        plated_holes=len(holes),
        physical_islands=count,
        connected_clusters=len(seen),
        planes={i: k for i, (j, k) in planes.items()},
        copper_fraction=fill,
        objects=actual,
    )
    return result, dict(
        items=positive, holes=holes, pins=pins, outline=edge, metal=before
    )


def negative(d, files, root="."):
    """Only change CAM in memory, then resign manifest so the geometric controls run."""
    import re

    rejected = {}

    def test(label, fn, code):
        try:
            fn()
        except ValueError as err:
            check(
                str(err).startswith(code),
                "E_CONTROL_DIAGNOSIS",
                [label, str(err)[:110]],
            )
            rejected[label] = str(err)[:110]
        else:
            raise AssertionError("undetected " + label)

    def change(label, key, new, code):
        check(new != files[key], "E_CONTROL_EMPTY", label)
        x = dict(files)
        x[key] = new
        x["manifest.json"] = rb.encode(rb.digests(x))
        test(label, lambda: topology(d, x, root), code)

    if d["board"].get("mounts") or d["board"]["npth"]:
        npth=f'NPTH_L1-L{len(d["board"]["copper"])}.drl'
        change("missing_mount",npth,re.sub(rb"(?m)^X[-0-9.]+Y[-0-9.]+\r?\n", b"",files[npth],count=1),"E_NPTH_CAM")
        change("plated_mount",npth,files[npth].replace(b"M48",b"M48\n;TYPE=PLATED",1),"E_NPTH_PLATING")
    _, drill, _ = rb.stack_info(d["board"]["copper"])
    change(
        "missing_barrel",
        drill,
        re.sub(rb"(?m)^X[-0-9.]+Y[-0-9.]+\r?\n", b"", files[drill], count=1),
        "E_DRILL_CAM",
    )
    for fn, mode in [("trace", b"01"), ("pad", b"03")]:
        raw = files["L1.gbr"]
        obj = re.search(rb"(?m)^X[0-9]+Y[0-9]+D" + mode + rb"\*\r?\n", raw)
        check(obj is not None, "E_CONTROL_PRIMITIVE")
        change(
            "extra_" + fn,
            "L1.gbr",
            raw[: obj.end()] + obj.group() + raw[obj.end() :],
            "E_COPPER_ART",
        )
    for layer in d["board"]["planes"]:
        path = "L" + layer + ".gbr"
        raw = files[path]
        change(
            "filled_antipads_" + layer,
            path,
            raw.replace(b"%LPC*%", b"%LPD*%"),
            "E_PLANE",
        )
    from copy import deepcopy

    ball = next((p for p in d["board"]["parts"]
                 if (p.get("package") or {}).get("kind") == "BGA"), None)
    if ball:
        n = len(d["board"]["copper"])
        side = n if ball["bottom"] else 1
        image = f"L{side}.gbr"
        raw = files[image]
        pkg = ball["package"]
        size = pkg["lands"][pkg["sites"][0][4]]["size"][0]
        diameter = f"{size / 1000:.3f}".encode()
        change("square_ball_copper", image,
               raw.replace(b"C," + diameter + b"*%", b"R," + diameter + b"X" + diameter + b"*%", 1),
               "E_COPPER_ART")
        for label, changed in [
            ("missing_layer", {k: v for k, v in files.items() if k != f"L{n - 1}.gbr"}),
            ("extra_layer", {**files, f"L{n + 1}.gbr": raw}),
        ]:
            changed["manifest.json"] = rb.encode(rb.digests(changed))
            test(label, lambda: topology(d, changed, root), "E_FILES")

    cross = deepcopy(d)

    # Transfer one stroke at the same physical width. A stale width index would
    # only exercise serialization, not ownership of the plated copper.
    def width(r, j):
        b = d["board"]
        return r.get("width_um", {}).get(
            str(j), b["rules"].get("width_um", {}).get(r["net"], b["line"])
        )

    r, z = next(
        (r, z)
        for r in cross["routes"]
        for z in cross["routes"]
        if r["net"] != z["net"]
        and r["lines"]
        and z["lines"]
        and width(r, len(r["lines"]) - 1) == width(z, len(z["lines"]))
    )
    r.get("width_um", {}).pop(str(len(r["lines"]) - 1), None)
    z["lines"].append(r["lines"].pop())
    test("wrong_trace_owner", lambda: topology(cross, files, root), "E_TRACE_NET")
    return rejected


def l2(pkg, mutate=True, root="."):
    """Package identity is mandatory. No fabrication or operating preconditions."""
    d, _, _, identity = package(pkg)
    files = rb.contents(Path(pkg) / "cam")
    check(
        identity["manifest_sha256"] == rb.sha(files["manifest.json"]), "E_FILES_CHANGED"
    )
    try:
        facts, _ = topology(d, files, root)
    except ValueError as error:
        status = "UNSUPPORTED" if str(error).startswith("E_SCOPE_") else "FAIL"
        return dict(
            identity=identity, status=status, connected=False, reason=str(error)
        )
    tests = negative(d, files, root) if mutate else {}
    check(package(pkg)[3] == identity, "E_PACKAGE_CHANGED")
    return dict(identity=identity, status="PASS", **facts, rejected=tests)
