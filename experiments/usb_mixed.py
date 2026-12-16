"""Offline mixed through-hole CAM experiment. Run at the repository root."""

import argparse
from collections import Counter
from copy import deepcopy
import general_fab_061 as fab
import json
from math import dist
from pathlib import Path
import re

import shapely as sh
import carrier_physical_061 as dp
import carrier_window_061 as window
from general_fab_061 import mutation
import readback_034 as rb

check, flash = rb.check, dp.flash
PRESSURE, drilling = window.PRESSURE, window.drilling


def mount_inventory(d, files):
    """Check the CAM roles before interpreting component-relative mechanical holes."""
    b = d["board"]
    active = bool(b.get("mounts"))
    check(not b["npth"], "E_SCOPE_ANONYMOUS")
    order = rb.inventory(files, b, d["schematic"], mounts=active)
    if not active:
        return order, {}
    for ref, xy, dia in b["mounts"]:
        check(ref in order and len(xy) == 2 and all(type(t) is int for t in (*xy, dia))
              and 2 <= dia <= 30000 and dia % 2 == 0, "E_MOUNT", ref)
    # Only the emitted absolute, explicit metric drill grammar is in scope.
    # Reject reused codes (including T1/T01 aliases), unused or duplicate tools
    # and sub-micrometre rounding before the object parser can collapse them.
    n, drill, _ = rb.stack_info(b["copper"])
    for key in (drill, f"NPTH_L1-L{n}.drl"):
        rows = files[key].decode("ascii").splitlines()
        tools, used = {}, set()
        active = None
        for line in rows:
            check(line == line.strip(), "E_TOOL_FORMAT", key)
            if line.startswith("T"):
                m = re.fullmatch(r"T([0-9]+)(?:C([0-9]+\.[0-9]{3}))?", line)
                check(m, "E_TOOL_FORMAT", key)
                code = int(m[1])
                if m[2]:
                    size = int(m[2].replace(".", ""))
                    check(code > 0 and size > 0 and code not in tools
                          and size not in tools.values(), "E_TOOL_ALIAS", key)
                    tools[code] = size
                else:
                    check(code in tools, "E_TOOL_UNDEFINED", key)
                    active = code
            if line.startswith("X"):
                check(re.fullmatch(r"X-?[0-9]+\.[0-9]{3}Y-?[0-9]+\.[0-9]{3}", line),
                      "E_DRILL_FORMAT", key)
                check(active in tools, "E_TOOL_UNDEFINED", key)
                used.add(active)
        check(tools and tools.keys() == used, "E_TOOL_SET", key)
    return order, dp.mounting(files, b, order)


def placed(d, files, spec):
    """Project actual sites for both mixed and all-surface USB access ledgers."""
    b, logic = d["board"], d["schematic"]
    n, _, _ = rb.stack_info(b["copper"])
    check(n == 4 and not b["npth"] and not d["open"], "E_SCOPE_UNIFORM_MIXED")
    check(spec["review_only"] is True and spec["key"] == d["key"]
          and rb.digests(files) == rb.read(files["manifest.json"]), "E_CAM_BIND")
    order, mounts = mount_inventory(d, files)
    nets = rb.assign(logic)
    items = {i: [] for i in range(1, n + 1)}
    pads, masks, stencil, bodies, spans, pins = {}, {}, {}, {}, {}, []
    shaped = {}
    for part in b["parts"]:
        ref, pkg = part["id"], part["package"]
        pose = order[ref]
        face = pose[2]
        offset = pkg.get("body_offset") or [0, 0]
        bodies[ref] = (face, rb.rect(*rb.pose(pose, *offset, *pkg["body"])))
        spans[ref] = pkg["court"] + pkg["tolerance"]
        check(pkg["kind"] not in ("BGA", "CSP", "WLCSP", "LGA"), "E_SCOPE_ARRAY")
        for pin, function, role, (x, y), group in pkg["sites"]:
            k = ref + "." + pin
            land = pkg["lands"][group]
            check(land["rect"] and not land["smd"] and not any(
                land.get(t) for t in ("pth_um", "extra_copper_um", "paste_windows_um")
            ), "E_SCOPE_PAD", k)
            net = nets[k]
            check(k not in pads and (part["bind"].get(pin) or "!" + k) == net, "E_PIN_BIND", k)
            at, w, h = rb.pose(pose, x, y, *land["size"])
            # Rebuild the same physical pin inventory used by Board::compile,
            # including all rotated EP holes and stencil coordinates.
            actual = deepcopy(land)
            if pose[3] % 180:
                for dim in ("size", "mask", "paste"):
                    actual[dim].reverse()
            for field in ("vip_um", "paste_offsets"):
                for site in actual.get(field) or []:
                    site[:2] = rb.pose((0, 0, face, pose[3]), *site[:2])[0]
            if "chamfer_um" in land:
                check(land["vip_um"] and land["paste_offsets"], "E_SCOPE_CHAMFER", k)
                actual["chamfer_um"] = rb.pose((0, 0, face, pose[3]), *land["chamfer_um"])[0]
                shaped[k] = rb.bevel(at, w, h, actual["chamfer_um"])
            pins.append(dict(id=k, name=function, role=role, net=part["bind"].get(pin, ""),
                             at=at, l=face, land=actual, array=False))
            items[face].append((shaped.get(k, flash(at, w, h)), net))
            masks[k] = flash(*rb.pose(pose, x, y, *land["mask"]))
            if k in shaped:
                masks[k] = rb.bevel(at, *masks[k][2:4], actual["chamfer_um"])
            dx, dy = masks[k][2] - w, masks[k][3] - h
            check(dx == dy and dx >= 0, "E_MASK_SHAPE", k)
            offsets = land.get("paste_offsets")
            windows = [rb.pose(pose, x + u, y + v, *land["paste"])
                       for u, v in ([(0, 0)] if offsets is None else offsets)]
            stencil[k] = [flash(*win) for win in windows]
            pads[k] = face, at, w, h, dx / 2, windows, net
    check(set(pads) == set(nets), "E_PINS")
    p = dict(pads=pads, shaped=shaped, masks=masks, stencil=stencil, bodies=bodies, spans=spans, pins=pins)
    return p, items, nets, mounts


def layout(d, files, spec):
    b, logic = d["board"], d["schematic"]
    n, drill, _ = rb.stack_info(b["copper"])
    check(not b["rules"].get("pair_width_um") and not b["rules"].get("width_um"),
          "E_SCOPE_UNIFORM_MIXED")
    p, items, nets, mounts = placed(d, files, spec)
    pads = p["pads"]
    routes = rb.unique([(r["net"], r) for r in d["routes"]])
    check(set(routes) == set(logic["nets"]), "E_NETS")
    owners = rb.unique([(tuple(v["at"]), k) for k, r in routes.items() for v in r["vias"]])
    for net, route in routes.items():
        check(not route.get("width_um"), "E_SCOPE_WIDTH")
        for a, z, i in route["lines"]:
            check(i in items and str(i) not in b["planes"] and a != z, "E_TRACE")
            items[i].append(((True, "round", b["line"], b["line"], tuple(a), tuple(z)), net))
        if route["probe"]:
            at, i = route["probe"]
            items[i].append((flash(at, 500), net))

    # finish_051 checked intended() from actual sites, spans, routed vias and Excellon.
    # On the owner face the VIP is already inside the EP, with no second round flash.
    holes = {}
    for row in spec["drill_table"]:
        z, owner = row["hole"], row.get("component_terminal")
        at = tuple(z["at"])
        check(at not in holes and row["operation"] == "finished_core_mechanical"
              and (z["first"], z["last"]) == (1, n)
              and z["vip"] is (owner is not None), "E_DRILL_OPERATION", at)
        check([z["tool"], z["finished"], z["land"]] == b["through_um"],
              "E_SCOPE_DRILL_FAMILY", at)
        face, net = (pads[owner][0], nets[owner]) if owner else (None, owners[at])
        holes[at] = z, net
        for i in items:
            if i != face:
                items[i].append((flash(at, z["land"]), net))
    check(Counter(rb.signals(files, drill)) == Counter(
        flash(at, h["tool"]) for at, (h, _) in holes.items()), "E_DRILL_CAM")
    fixed = {tuple(row["hole"]["at"]): row["component_terminal"] for row in spec["drill_table"]
             if "component_terminal" in row}
    anchors = {k: (i, at, w, h, net) for k, (i, at, w, h, m, windows, net) in pads.items()}
    geo = dict(items=items, holes=holes, outline=rb.outline(files, b), fixed=fixed, pins=anchors)
    if mounts:
        check(holes.keys().isdisjoint(mounts), "E_MOUNT_DUPLICATE")
        check(all(dist(at, xy) >= (dia + h["tool"])/2 + spec["policy"]["hole_gap"]
                  for at, dia in mounts.items() for xy, (h, _) in holes.items()), "E_HOLE_WEB")
        geo["mounts"] = mounts
    return p, geo


def films(d, files, geo):
    facts, graph = dp.copper_graph(d, files, geo["items"], geo["holes"], geo["pins"],
                                   geo["outline"], fixed=geo["fixed"], mounts=geo.get("mounts"))
    if geo.get("mounts"):
        facts["mount_count"] = len(geo["mounts"])
    geo["metal"] = graph["metal"]
    return facts


def mount_cards(b, order, cards, geo):
    """Verify every post against the book, preserving USB's flush datum."""
    if not geo.get("mounts"):
        check(not any(cards[p["mpn"]].get("npth_um") for p in b["parts"]), "E_MOUNT_TABLE")
        return cards, {}
    records, parts = {}, []
    for part in b["parts"]:
        mpn, pkg = part["mpn"], part["package"]
        card = cards[mpn]
        if card["origin"] == "pcb_edge_center":
            # Legacy USB edge footprints are flush by definition, represented
            # by a half-body offset rather than an explicit overhang field.
            check(not card.get("overhang_um") and not pkg.get("overhang_um")
                  and pkg["body_offset"] == [0, card["body_um"][1]//2], "E_EDGE_DATUM")
            card = dict(card, overhang_um=0)
            part = dict(part, package=dict(pkg, overhang_um=0))
        parts.append(part)
        records[mpn] = card
    basic, edge, _ = window.placed_controller(dict(b, parts=parts), geo, records, order)
    return basic, edge


def projection(d, files, p, book, geo=None):
    """Assembly and board-edge coordinates from the independently verified land cards."""
    b = d["board"]
    order = rb.inventory(files, b, d["schematic"], mounts=bool(b.get("mounts")))
    if geo is None:
        geo = dict(mounts=mount_inventory(d, files)[1])
    basic, edge = mount_cards(b, order, book["parts"], geo)
    pads, bodies, rails, _, nominal = rb.model(d["schematic"], b, order, basic, {})
    bodies.update(edge)
    check(pads == p["pads"] and bodies == p["bodies"], "E_CARD_LAND")
    regions, headers, conflicts = {}, {}, []
    w, h = b["size"]
    for part in b["parts"]:
        ref, pkg, card = part["id"], part["package"], book["parts"][part["mpn"]]
        if (pkg["kind"], pkg["body"], pkg["height"], pkg["source"]["ref"]) != (
                card["package"], card["body_um"], card["height_um"], card["source"]):
            conflicts.append(ref)
        pose = order[ref]
        for site in pkg["sites"]:
            land = pkg["lands"][site[-1]]
            if "chamfer_um" in land:
                ep = card["ep"]
                delta = ep["chamfer_um"]
                check(site[0] == str(ep["pin"]) and land["chamfer_um"] == [-delta, delta],
                      "E_CARD_CORNER", ref)
        check(pose[2] == 1, "E_SCOPE_PLACEMENT", ref)
        if card["origin"] == "pcb_edge_center":
            side = {0:"top", 90:"right", 180:"bottom", 270:"left"}[pose[3]]
            over, extra = b["overhang"][ref]
            check(over == side and 0 <= extra <= p["spans"][ref]
                  and [side, 0, pose[3]] in b["rules"]["edge"][ref], "E_EDGE_DATUM", ref)
            regions[ref] = sh.box(-extra if side == "left" else 300,
                                  -extra if side == "top" else 300,
                                  w + (extra if side == "right" else -300),
                                  h + (extra if side == "bottom" else -300))
        if card["package"] == "TSM-SV":
            pitch = card["parameters"]["pitch_um"]
            check(pitch == 2540 and card["land_source"] and card["land_sha256"], "E_POST_BASIS")
            headers[ref] = {}
            for i, entry in enumerate(card["pads_um"], 1):
                axis = (len(card["pads_um"]) + 1 - 2*i)*pitch//2
                check(entry[0] == axis, "E_POST_AXIS", ref)
                headers[ref][f"{ref}.{i}"] = rb.pose(pose, axis, 0)[0]
    check(set(b["overhang"]) == set(regions), "E_OVERHANG")
    p.update(headers=headers, conflicts=conflicts, nominal=nominal, rails=rails)
    if geo.get("mounts"):
        p["mounts"] = geo["mounts"]
    return regions


def assembly_tests(d, p, folder):
    raw = (folder / "assembly.svg").read_bytes()
    idx = dp.document(folder / "assembly.json")
    rejected = {}
    for field, code in [("at", "E_LEGEND_PIN"), ("post_um", "E_LEGEND_POST")]:
        bad = deepcopy(idx)
        pin = next(pin for part in bad["parts"] for pin in part["pins"] if field in pin)
        pin[field][0] += 1
        mutation(field, code, lambda: fab.decode_legend(d, p, raw, bad), rejected)
    return rejected


def mount_controls(d, files, geo):
    """Re-sign only local variants. Each negative must fail for the intended reason."""
    bad = {}
    name = f'NPTH_L1-L{len(d["board"]["copper"])}.drl'
    raw = files[name]
    hit = next(x for x in raw.splitlines(keepends=True) if x.startswith(b"X"))
    tool = next(x for x in raw.splitlines(keepends=True) if x.startswith(b"T") and b"C" in x)
    # If the removed hit was the last using that diameter, the dangling
    # tool is caught earlier than the geometry comparison.
    count = list(geo["mounts"].values()).count(min(geo["mounts"].values()))
    variants = [
        ("missing_npth_file", None, "E_FILES"),
        ("missing_mount", raw.replace(hit, b"", 1), "E_NPTH_CAM" if count > 1 else "E_TOOL_SET"),
        ("duplicate_mount", raw.replace(hit, hit + hit, 1), "E_NPTH_CAM"),
        ("mount_plated", raw.replace(b"M48", b"M48\n;TYPE=PLATED", 1), "E_NPTH_PLATING"),
        ("mount_code", raw.replace(tool, tool + tool, 1), "E_TOOL_ALIAS"),
        ("mount_ambiguous", raw.replace(tool, tool.rstrip() + b"0001\n", 1), "E_TOOL_FORMAT"),
    ]
    for label, value, error in variants:
        trial = dict(files)
        if value is None:
            del trial[name]
        else:
            trial[name] = value
        trial["manifest.json"] = rb.encode(rb.digests(trial))
        mutation(label, error, lambda: mount_inventory(d, trial), bad)
    altered = deepcopy(d)
    diameter = altered["board"]["mounts"][0][2]
    altered["board"]["mounts"][0][2] += 2 if diameter < 30000 else -2
    mutation("mount_diameter", "E_NPTH_CAM", lambda: mount_inventory(altered, files), bad)
    x, y = next(iter(geo["mounts"]))
    mark = f"X{x*1000}Y{y*1000}D03*".encode()
    for layer in d["board"]["planes"]:
        key = f"L{layer}.gbr"
        check(files[key].count(mark) == 1, "E_MOUNT_ANTIPAD", layer)
        trial = dict(files)
        trial[key] = trial[key].replace(mark, b"", 1)
        trial["manifest.json"] = rb.encode(rb.digests(trial))
        mutation(key+"/missing_mount_relief", "E_PLANE",
                 lambda: films(d, trial, geo), bad)
    return bad


def controls(d, files, geo, spec):
    """Resign in memory. The regressions must hit the geometric checks."""
    rejected = {}
    if geo.get("mounts"):
        rejected.update(mount_controls(d, files, geo))
    b = d["board"]
    wrong = deepcopy(spec)
    wrong["drill_table"][0]["operation"] = "unplated"
    trial = {**files, "process.json": rb.encode(wrong)}
    trial["manifest.json"] = rb.encode(rb.digests(trial))
    mutation("operation", "E_DRILL_OPERATION", lambda: layout(d, trial, wrong), rejected)
    name = "L" + next(iter(b["planes"])) + ".gbr"
    trial = dict(files)
    trial[name] = files[name].replace(b"%LPC*%", b"%LPD*%")
    trial["manifest.json"] = rb.encode(rb.digests(trial))
    mutation("plane", "E_PLANE", lambda: films(d, trial, geo), rejected)
    altered = deepcopy(d)
    r, z = [r for r in altered["routes"] if r["lines"]][:2]
    z["lines"].append(r["lines"].pop())
    _, mislabeled = layout(altered, files, spec)
    mutation("trace_owner", "E_TRACE_NET", lambda: films(d, files, mislabeled), rejected)
    if set(geo["fixed"]) & {v[1] for v in geo["pins"].values()}:
        mutation("lost_center_owner", "E_COPPER_HIT",
                 lambda: films(d, files, dict(geo, fixed={})), rejected)
    terminal_control(d, files, geo, rejected)
    return rejected


def terminal_control(d, files, geo, rejected):
    pins = dict(geo["pins"])
    a = next(k for k, v in pins.items() if not v[-1].startswith("!"))
    z = next(v[-1] for v in pins.values() if v[-1] != pins[a][-1] and not v[-1].startswith("!"))
    pins[a] = (*pins[a][:-1], z)
    mutation("terminal_short", "E_SHORT", lambda: films(d, files, dict(geo, pins=pins)), rejected)


def shape_controls(d, files, geo, p):
    """Re-sign changed artwork to exercise raw grammar, graph and mask checks."""
    rejected = {}
    for name, command in p["shaped"].items():
        layer = p["pads"][name][0]
        for kind, code in [("L", "E_COPPER_ART"), ("Mask", "E_MASK")]:
            key = f"{kind}{layer}.gbr"
            old = files[key]
            data = command if kind == "L" else p["masks"][name]
            vertices = data[1]
            middle = data[4]
            start = old.index(b"G36*")
            end = old.index(b"G37*", start) + 4
            check(old.count(b"G36*") == len(p["shaped"]) == 1, "E_SCOPE_EP_REGION")
            def test(label, raw, err):
                trial = dict(files)
                trial[key] = old[:start] + raw + old[end:]
                trial["manifest.json"] = rb.encode(rb.digests(trial))
                cb = ((lambda: films(d, trial, geo)) if kind == "L"
                      else (lambda: window.mask_data(d, trial, p)))
                mutation(key + "/" + label, err, cb, rejected)

            block = old[start:end]
            test("open", block[:block.rfind(b"X")] + b"G37*", "E_REGION_COMMAND")
            test("cross_polarity", b"%LPC*%"+block+b"%LPD*%", "E_REGION")
            test("aperture", block.replace(b"G36*", b"G36*D10*"), "E_REGION_COMMAND")
            test("missing", b"", code)
            test("duplicate", block + block, code)
            def plot(ring):
                return ("G36*\n" + "".join(
                    f"X{int(x*1000)}Y{int(y*1000)}D0{1 if i else 2}*\n"
                    for i,(x,y) in enumerate((*ring, ring[0]))) + "G37*").encode()
            test("wrong_corner", plot([(2*middle[0]-x, y) for x,y in vertices]), code)
            points = list(vertices)
            j = next(i for i,(x,y) in enumerate(points) if abs(x-middle[0])*2 != data[2])
            x,y = points[j]
            points[j] = x+1, y
            test("one_um", plot(points), code)
    return rejected


def ordinal(p, route, action):
    """Verify the spent checks from the selected seed and ray. No routing or retry."""
    net, layer, point = action["net"], action["layer"], tuple(action["from"])
    seeds = {(face, at) for face, at, *_, name in p["pads"].values() if name == net}
    seeds.update((i, tuple(v["at"])) for v in route["vias"] for i in (1, 4))
    for (x, y), (u, v), i in route["lines"]:
        if i not in (1, 4):
            continue
        length = max(abs(x-u), abs(y-v))
        for t in (*range(0, length, 250), length//2, length):
            seeds.add((i, (x+(u-x)*t//length, y+(v-y)*t//length)))
            if len(seeds) >= 8192:
                break
        if len(seeds) >= 8192:
            break
    delta = tuple(x-y for x, y in zip(action["at"], point, strict=True))
    rays = [(0, 0)]
    for t in range(250, 6001, 250):
        rays.extend([(-t, 0), (0, -t), (0, t), (t, 0)])
    check((layer, point) in seeds and delta in rays
          and type(action["added_um"]) is int and action["added_um"] == sum(map(abs, delta)),
          "E_DFT_ANCHOR", net)
    return rays.index(delta)*len(seeds) + sorted(seeds).index((layer, point)) + 1


def body_offsets(d, review):
    # Use the actual placement convention, not the unrotated package midpoint.
    offsets = [{"part": x["id"], "body_offset_um": x["package"]["body_offset"],
                "pickup_verified": False} for x in d["board"]["parts"]
               if any(x["package"].get("body_offset") or [])]
    check(dp.canonical(review["assembly"]["body_offsets"]) == dp.canonical(offsets), "E_BODY_OFFSET")
    return offsets


def stock_deck(d, src, identity):
    # The primary board predates the fixture operation. Reject a conflicting
    # nested copy, including a purported terminal solution with extra fields.
    check(dp.canonical(d["routes"]) == identity["routes_sha256"]
          and ("solution" not in src or dp.canonical(src["solution"]) ==
               dp.canonical(dict(board=d["board"], routes=d["routes"]))), "E_SOURCE_DECK")
    return src["board"]


def stock_verification(d, src, c, policy):
    """USB review invokes straight power_access with the native default limits."""
    reserve = c["fixture"]["position_um"] + policy["registration"]
    check(type(c.get("budget")) is type(c.get("search_reserve_um")) is int
          and c["budget"] == 120_000 and c["search_reserve_um"] == reserve
          and "bend_search" not in c, "E_DFT_MODE")
    primary = src["usb_repair"]["screens"][0]
    link = primary["audit"]["link"]
    check(primary["orientation"] == "primary"
          and link["board_key"] == d["key"] == c["key"]
          and link["routes_sha256"] == dp.canonical(d["routes"])
          and link["conditions"] == d["link"] == c["link"]
          and link["ok"] is True
          and dp.canonical(c.get("verification")) ==
              dp.canonical(dict(ok=True, open=[], link=link)), "E_DFT_VERIFICATION")


def stock_actions(d, src, receipt, review, p, spec):
    """Check DFT edits against the untouched source before measuring their search cost."""
    from probe_revision_043 import AuditError, trace_extra

    c = review["candidate"]
    check(c["ok"] is True and c["qualified"] is False and c["measured"] is False
          and c["status"] == "geometry_pass" and c["missing"] == c["open"] == [], "E_DFT_MODE")
    stock_verification(d, src, c, spec["policy"])
    try:
        trace_extra(dict(board=src["board"], key=src["key"], routes=src["result"]["routes"]), c)
    except AuditError as error:
        raise ValueError("E_DFT_EDIT " + error.code) from error
    return actions(d, src, receipt, review, p, spec)


def actions(d, src, receipt, review, p, spec):
    # vip.validate or stock_actions already proved the exact probe set and appended line sequence
    # against source.result.routes through probe_revision_043.trace_extra.
    c = review["candidate"]
    for state in (src, d):
        key = dp.canonical([state["board"], spec["policy"], p["pins"]])
        check(key == state["key"], "E_DFT_BOARD_KEY")
    check(src["key"] == d["base_key"] == src["result"]["key"], "E_DFT_BASE")
    base = src["board"]
    route = rb.unique([(r["net"], r) for r in src["result"]["routes"]])
    check(list(route) == [r["net"] for r in d["routes"]], "E_DFT_ROUTE_ORDER")
    protected = set(base["locked"])
    protected.update(k for pair in base["pairs"] for k in pair[:2])
    protected.update(k for pair in base["coupled"] for k in pair["nets"])
    costs = {}
    for a in c["added"]:
        k = a["net"]
        check(k not in protected and k not in costs and k in route, "E_DFT_TARGET", k)
        costs[k] = ordinal(p, route[k], a)
    check(sorted(costs) == list(costs) == c["before_missing"] and not c["blocked"]
          and c["nets"] == d["board"]["probes"] == [pt["net"] for pt in d["contacts"]]
          and receipt["access"] == review["access"] == dict(
              status="geometry_pass", before=list(costs), added=len(costs), missing=[])
          and all(type(c[k]) is int for k in ("checks", "budget", "cold_rejections"))
          and 0 <= c["cold_rejections"] <= min(128, c["checks"] - len(costs))
          and c["checks"] == sum(costs.values()) <= c["budget"] <= 1_000_000,
          "E_DFT_LEDGER")
    immutable = dp.canonical([dict(base, probes=[]), d["schematic"]])
    return dict(immutable=immutable, checks=costs, original=base["probes"],
                selected=d["board"]["probes"], changes=c["added"])


def contact_controls(d, src, receipt, review, p, spec, geo, drill):
    rejected = {}
    c = review["candidate"]
    stale = dict(d, key=d["key"][::-1])
    mutation("deck_key", "E_DFT_BOARD_KEY",
             lambda: actions(stale, src, receipt, review, p, spec), rejected)
    if c["added"]:
        altered = deepcopy(c["added"])
        altered[-1]["added_um"] += 1
        forged = dict(review, candidate=dict(c, added=altered))
        mutation("spur_length", "E_DFT_ANCHOR",
                 lambda: actions(d, src, receipt, forged, p, spec), rejected)
    stripped = dict(d["fixture"])
    stripped.pop("drill_pressure", None)
    bare = {k: v for k, v in c.items() if k not in ("drill_pressure_audit", "drill_rejections")}
    bare["fixture"] = stripped
    mutation("lost_required", "E_DFT_PRESSURE_POLICY",
             lambda: drilling(dict(d, fixture=stripped), bare, geo, spec, True), rejected)
    mutation("fixture_mismatch", "E_DFT_FIXTURE_BIND",
             lambda: drilling(d, dict(c, fixture={}), geo, spec, False), rejected)
    changed = dict(stripped, drill_pressure=dict(PRESSURE, tool_plus_um=0))
    mutation("smaller_tool", "E_DFT_PRESSURE_POLICY",
             lambda: drilling(dict(d, fixture=changed), dict(c, fixture=changed),
                              geo, spec, False), rejected)
    if drill["declared"]:
        for label, field, code in [
            ("margin", "pressure_margin_um", "E_DFT_MARGIN"),
            ("wrong_hole", "distance_squared_um2", "E_DFT_WITNESS"),
        ]:
            record = deepcopy(c["drill_pressure_audit"])
            record["worst"][field] += 1
            trial = dict(c, drill_pressure_audit=record)
            mutation(label, code, lambda: drilling(d, trial, geo, spec, True), rejected)
        mutation("false_cost", "E_DFT_COUNT",
                 lambda: drilling(d, dict(c, drill_rejections=c["checks"]+1),
                                  geo, spec, True), rejected)
    elif not drill["worst"]["clear"]:
        # Even a self-consistent witness cannot promote a failed legacy contact.
        fixture = dict(stripped, drill_pressure=PRESSURE)
        record = dict(policy=PRESSURE, worst=drill["worst"], targets=len(c["nets"]),
                      selected=len(c["contacts"]))
        trial = dict(c, fixture=fixture, drill_rejections=0, drill_pressure_audit=record)
        mutation("legacy_pressure_failure", "E_DFT_DRILL_CLEARANCE",
                 lambda: drilling(dict(d, fixture=fixture), trial, geo, spec, True), rejected)
    return rejected


def profile(p, geo):
    out = {}
    for name, pad in p["shaped"].items():
        mask = p["masks"][name]
        actual, opening = rb.geometry(pad), rb.geometry(mask)
        clearance = opening.boundary.distance(actual)
        check(opening.contains(actual) and clearance >= p["pads"][name][4], "E_BEVEL_MASK")
        out[name] = dict(copper_um=pad[1], mask_um=mask[1], copper_area_um2=actual.area,
                         mask_area_um2=opening.area, min_mask_um=clearance,
                         min_vip_um=min(actual.boundary.distance(sh.Point(at))
                                        - geo["holes"][at][0]["land"]/2
                                        for at, k in geo["fixed"].items() if k == name),
                         min_stencil_um=min(actual.boundary.distance(rb.geometry(c))
                                            for c in p["stencil"][name]))
    return out


def measures(d, p, geo, masks):
    details = window.measure(d, p, geo, masks)
    # Preserve the all-drill observation. Only ordinary through holes require tenting.
    details["all_tool_mask_signed_um"] = details["min_tent_clear_um"]
    details["min_tent_clear_um"] = min(
        axis.distance(sh.Point(at)) - r - z["tool"]/2
        for face in masks.values() for c, _ in face.values() for axis, r in [rb.core(c)]
        for at, (z, _) in geo["holes"].items() if not z["vip"])
    return details


def audit(pkg, *, baseline=None, mutate=True, require_pressure=False, root=".", require_chamfer=False):
    pkg = Path(pkg)
    folder = pkg / "cam"
    d, src, receipt, identity = dp.package(pkg)
    review = dp.document(pkg / "review.json")
    files = rb.contents(folder)
    spec = rb.read(files["process.json"])
    import usb_vip_051 as vip
    import finish_051

    finish = finish_051.check(folder, d["board"], d["routes"], mutate)
    # The EP source and static screen below have a narrower scope than layout().
    book = vip.dt.verified(Path(root) / vip.base.BOOK)
    history, state = vip.validate(src, review, book, folder, False)
    p, geo = layout(d, files, spec)
    check(not require_chamfer or p["shaped"], "E_BEVEL_REQUIRED")
    ledger = actions(d, src, receipt, review, p, spec)
    static = history["signal_and_static"]
    regions = projection(d, files, p, book, geo)
    facts = films(d, files, geo)
    masks, prints, dims = window.mask_data(d, files, p)
    details = measures(d, p, geo, masks)
    limits = window.margins(d, src, dict(**details, **dims), facts, masks, prints, root)
    nominal, drill = drilling(d, review["candidate"], geo, spec, require_pressure)
    fixtures = window.fixtures(nominal, geo, p, masks, prints, spec)
    failures = list(limits["failures"])
    failures.extend("probe/" + k for k, x in fixtures.items() if x["nominal"]["minimum_um"] < 0)
    pressure = [k for k, x in fixtures.items() if x["sensitivity"]["minimum_um"] < 0]
    if src.get("laminate", {}).get("vendor") == "APTPCB":
        failures.extend("probe_pressure/" + k for k in pressure)
    offsets = body_offsets(d, review)
    check(not d["board"]["pairs"] and len(d["board"]["coupled"]) == 1, "E_SCOPE_COUPLED")
    drc = window.clearances(d, geo, p, details, dims, spec, regions, geo["fixed"])
    if geo.get("mounts"):
        mount_proof = window.mixed_drc(d, geo, p)
        drc["mounts"] = mount_proof["mounts"]
    assembly = fab.assembly(d, p, pkg)
    tests = assembly_tests(d, p, pkg) if mutate and assembly["status"] == "PASS" else {}
    checks = dict(M09=fab.grade(geometry=details, **limits), M10=assembly,
                  M11=fab.grade([x for x in failures if x.startswith("probe")],
                       [] if assembly["status"] == "PASS" else ["NEEDS_ASSEMBLY_MAP"],
                       contacts=fixtures, stress_negative=pressure, ground=d["board"]["ground"],
                       fixture=d["fixture"]))
    result = dict(identity=identity, geometry=history["geometry"], films=facts,
                  drill_pressure=drill, probe_ledger=ledger,
                  legacy_status=history["status"], failures=failures,
                  receipt_gaps=receipt["evidence_gaps"], holds=receipt["holds"],
                  process=limits, measures=details, mask_and_paste=dims,
                  assembly=static["assembly"], offsets=offsets,
                  vip=history["finish"], finish=finish, inner=history["inner"],
                  boundaries=history["boundaries"], fixtures=fixtures, probe_pressure=pressure,
                  vip_controls=vip.attacks(state) if mutate else None,
                  film_controls=controls(d, files, geo, spec) if mutate else None,
                  dft_controls=contact_controls(d, src, receipt, review, p, spec, geo, drill)
                  if mutate else None,
                  scope="Nominal mixed through-hole CAM. Requires independent coupled path checks.",
                  checks=checks, geometry_drc=fab.grade(**drc, coupled_review_required=True),
                  cam=fab.grade(file_count=len(files), drill=rb.stack_info(d["board"]["copper"])[1],
                                components=len(p["bodies"]), **dims),
                  connected=True, measured=False, production=False, qualified=False,
                  assembly_controls=tests)
    if geo.get("mounts"):
        name = f'NPTH_L1-L{len(d["board"]["copper"])}.drl'
        result["cam"]["unplated"] = dict(
            file=name, sha256=rb.sha(files[name]), physical_fit_verified=False,
            holes=[dict(owner=ref, local_um=offset, at_um=at, diameter_um=dia)
                   for (ref, offset, dia), at in zip(d["board"]["mounts"], geo["mounts"], strict=True)])
    if p["shaped"]:
        result["contours"] = profile(p, geo)
        if mutate:
            result["film_controls"].update(shape_controls(d, files, geo, p))
    result["l2"] = fab.grade(**facts, rejected=result["film_controls"] or {})
    result["rejected"] = {**(result["film_controls"] or {}), **tests}
    result["status"] = max((v["status"] for v in checks.values()),
                           key=["PASS", "UNKNOWN", "FAIL"].index)
    check(dp.package(pkg)[3] == identity, "E_PACKAGE_CHANGED")
    if baseline:
        old = audit(baseline, mutate=False, root=root)
        prior = old["probe_ledger"]
        check(prior["immutable"] == ledger["immutable"]
              and prior["original"] == ledger["original"], "E_BASELINE_DECK")
        before = old["measures"]["open_slits"]
        after = details["open_slits"]
        result["comparison"] = dict(
            baseline=old["identity"], before=before, after=after,
            prior_drill=old["drill_pressure"], prior_actions=prior["changes"],
            all_open_slits_removed=bool(before) and not after,
            cavities_before=old["measures"]["cavities"], cavities_after=details["cavities"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--require-pressure", action="store_true")
    parser.add_argument("--require-chamfer", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.package, baseline=args.baseline,
                           require_pressure=args.require_pressure, require_chamfer=args.require_chamfer), ensure_ascii=False,
                     allow_nan=False, indent=2))
