"""Nominal physical preflight only. No Gerber was read or produced."""

import argparse
from collections import defaultdict, Counter
from hashlib import sha256
from heapq import heappop, heappush
from itertools import combinations
import supply_deck_056 as deck
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from math import ceil, dist, sqrt
import subprocess
import shapely as sh
import mcu_fab_052 as fab
import supply_trials_056 as fit


def read(path):
    return json.loads(path.read_bytes())


def digest(obj):
    return hashlib.sha256(
        json.dumps(
            obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def check(v, msg):
    if not v:
        raise ValueError(msg)


def rotate(pt, rot):
    check(rot in (0, 90, 180, 270), "rotation")
    x, y = pt
    for _ in range(rot // 90):
        x, y = -y, x
    return x, y


def offset(a, ds, rot):
    dx, dy = rotate(ds, rot)
    return a[0] + dx, a[1] + dy


def marks(a):
    pads = {}
    mask = {}
    paste = {}
    nets = {}
    ep = []
    polar = []
    b = a["board"]
    for p in b["parts"]:
        pkg = p["package"]
        ref = p["id"]
        check(not p["bottom"] and not pkg.get("body_offset"), "unsupported pose")
        if p["mpn"] in (fit.LT, fit.TA):
            fit.contact_geometry(p)
        if p["mpn"] == fit.LT:
            check(p["bind"]["9"] == p["bind"]["8"] == b["ground"], "EP return")
            check(
                not {"1", "2"}.intersection(p["bind"])
                and p["bind"]["3"] == p["bind"]["4"]
                and p["bind"]["5"] == p["bind"]["6"] == p["bind"]["7"],
                "bank polarity",
            )
            ep.append((ref + ".8", ref + ".9"))
        if p["mpn"] == fit.TA:
            check(
                p["bind"]["1"] != b["ground"] and p["bind"]["2"] == b["ground"],
                "TA polarity",
            )
            polar.append(ref)
        rot = p["rot"]
        for idx, _, _, pt, k in pkg["sites"]:
            key = ref + "." + idx
            check(key not in pads, "duplicate")
            land = pkg["lands"][k]
            check(
                land["rect"]
                and not any(
                    land.get(k)
                    for k in ("vip_um", "pth_um", "paste_windows_um", "extra_copper_um")
                ),
                "unsupported shape",
            )
            xy = offset(p["at"], pt, rot)

            def box(pt, key):
                return fab.flash(pt, *map(abs, rotate(land[key], rot)), rect=True)

            pads[key] = box(xy, "size")
            mask[key] = box(xy, "mask")
            windows = land.get("paste_offsets")
            check(windows is None or windows, "empty stencil")
            paste[key] = [
                box(offset(xy, uv, rot), "paste") for uv in (windows or [(0, 0)])
            ]
            nets[key] = p["bind"].get(idx)
    return pads, mask, paste, nets, ep, polar


def lines(a):
    b = a["board"]
    for r in a["routes"]:
        default = b["rules"]["width_um"].get(r["net"], b["line"])
        for j, (x, y, k) in enumerate(r["lines"]):
            w = r.get("width_um", {}).get(str(j), default)
            yield (True, "round", w, w, tuple(x), tuple(y)), k, r["net"]


def projected(a):
    pads, mask, paste, nets, ep, polar = marks(a)
    b = a["board"]
    cols = {1: list(pads.values()), 2: [], 3: [], 4: []}
    drills = {}
    for r in a["routes"]:
        for v in r["vias"]:
            k = tuple(v["at"])
            check(
                k not in drills and v["drill"] == "through" and not v.get("nfp"), "hole"
            )
            check(
                [v[k] for k in ("tool", "finished", "land")] == b["through_um"],
                "drill policy",
            )
            check(
                v["first"] == 1
                and v["last"] == 4
                and v["plate"] == (v["tool"] - v["finished"]) / 2,
                "drill span",
            )
            drills[k] = v
            for i in cols:
                cols[i].append(fab.flash(k, v["land"]))
                if i in (2, 3) and b["planes"][str(i)] != r["net"]:
                    cols[i].append((False, *fab.flash(k, v["anti"])[1:]))
        if r["probe"]:
            at, i = r["probe"]
            cols[i].append(fab.flash(at, 500))
    for cmd, layer, _ in lines(a):
        cols[layer].append(cmd)
    w, h = b["size"]
    e = b["rules"]["edge_um"]
    for i in (2, 3):
        cols[i].append(fab.flash((w // 2, h // 2), w - 2 * e, h - 2 * e, True))
    bind = defaultdict(list)
    for k, v in nets.items():
        bind[v].append(k)
    d = dict(
        contacts=a["contacts"],
        routes=a["routes"],
        schematic=dict(nets={n: v for n, v in bind.items() if n}, nc=bind[None]),
    )
    proof = fab.artwork(b, d, cols, drills, pads, {}, mask)
    voids = [r for r in proof.pop("same_net_near") if r["open_um"] > 1e-6]
    return pads, mask, paste, ep, polar, cols, drills, proof, voids


def stencil_policy(pads, paste):
    check(set(paste) == set(pads), "missing stencil")
    ratios = []
    details = {}
    for k, windows in paste.items():
        check(windows, "empty aperture")
        land = fab.rb.geometry(pads[k])
        apertures = [fab.rb.geometry(w) for w in windows]
        check(all(land.covers(s) for s in apertures), "off-pad aperture")
        area = sum(s.area for s in apertures)
        check(abs(area - sh.union_all(apertures).area) < 1e-6, "overlap")
        for w in windows:
            x, y = w[2] - 20, w[3] - 20
            check(min(x, y) > 0, "aperture dimension")
            ratios.append(x * y / (220 * (x + y)))
        if len(windows) > 1:
            details[k] = dict(
                count=len(windows),
                fraction=area / land.area,
                edge_um=min(land.boundary.distance(a) for a in apertures),
                web_um=min(
                    a.distance(z)
                    for i, a in enumerate(apertures)
                    for z in apertures[i + 1 :]
                ),
            )
    check(min(ratios) >= 0.66, "stencil release")
    return dict(
        pads=len(pads),
        apertures=sum(map(len, paste.values())),
        area_ratio_min=min(ratios),
        arrays=details,
    )


def dft(a, mask, paste, drills):
    b = a["board"]
    q = a["fixture"]
    check(
        q
        == dict(
            edge_um=1500,
            face="both",
            keepout_radius_um=750,
            min_pitch_um=1500,
            no_access=[],
            position_um=60,
            tip_um=250,
        ),
        "fixture",
    )
    contacts = {x["net"]: x for x in a["contacts"]}
    expected = {r["net"] for r in b["rules"]["power"]["paths"]}
    check(
        len(contacts) == len(a["contacts"])
        and contacts.keys() == expected == set(b["probes"]),
        "probe coverage",
    )
    result = {}
    pads = {k: fab.rb.geometry(c) for k, c in mask.items()}
    paste = [fab.rb.geometry(w) for cmds in paste.values() for w in cmds]
    for k, c in contacts.items():
        x, y = c["at"]
        level = c["layer"]
        pt = sh.Point(x, y)
        r = next(z for z in a["routes"] if z["net"] == k)
        check(
            r["probe"] == [c["at"], level]
            and c["copper_um"] == 500
            and c["opening_um"] == 600
            and c["contact"] == "probe",
            "probe registration",
        )
        check(
            any(
                level == i and sh.LineString((s, t)).distance(pt) < 1e-8
                for s, t, i in r["lines"]
            ),
            "probe support",
        )
        margins = dict(
            copper=c["copper_um"] / 2 - 185,
            opening=c["opening_um"] / 2 - 185 - 15 * sqrt(2),
            edge=min(x, y, b["size"][0] - x, b["size"][1] - y) - 1660,
        )
        for z, t in contacts.items():
            if z != k and level == t["layer"]:
                margins["pitch/" + z] = dist(c["at"], t["at"]) - 1620
                margins["mask/" + z] = (
                    dist(c["at"], t["at"]) - t["opening_um"] / 2 - 810 - 15 * sqrt(2)
                )
        for uv, h in drills.items():
            margins["drill/" + str(uv)] = (
                dist(c["at"], uv) - (h["tool"] + 75) / 2 - 810 - 50 * sqrt(2)
            )
        if level == 1:
            for p in b["parts"]:
                pkg = p["package"]
                w, t = map(abs, rotate(pkg["body"], p["rot"]))
                g = pkg["court"] + pkg["tolerance"]
                u, v = p["at"]
                margins["body/" + p["id"]] = (
                    pt.distance(
                        sh.box(
                            u - w / 2 - g, v - t / 2 - g, u + w / 2 + g, v + t / 2 + g
                        )
                    )
                    - 810
                )
            for key, part in pads.items():
                margins["mask/" + key] = pt.distance(part) - 810 - 15 * sqrt(2)
            margins["paste"] = min(x.distance(pt) for x in paste) - 195
        nearest = min(margins, key=margins.get)
        result[k] = dict(
            at=c["at"], level=level, margin_um=margins[nearest], limit=nearest
        )
    return result


def balance(b, cols, drills):
    cut = sh.union_all([fab.rb.disc(k, v["tool"] / 2) for k, v in drills.items()])
    cavity = []
    fill = {}
    edge = sh.box(0, 0, *b["size"])
    min_edge = float("inf")
    for i, cmds in cols.items():
        if i in (2, 3):
            a = fab.rb.geometry(cmds[-1])
            clear = sh.union_all([fab.rb.geometry(c) for c in cmds if not c[0]])
            metal = a.difference(clear).union(
                sh.union_all([fab.rb.geometry(c) for c in cmds[:-1] if c[0]])
            )
        else:
            metal = sh.union_all([fab.rb.geometry(c) for c in cmds])
            for geom in sh.get_parts(metal):
                for ring in geom.interiors:
                    space = sh.Polygon(ring).difference(metal)
                    if not space.is_empty and space.buffer(-63.5).is_empty:
                        cavity.append(
                            dict(layer=i, bounds_um=space.bounds, area_um2=space.area)
                        )
        fill[i] = metal.difference(cut).area / edge.area
        min_edge = min(min_edge, metal.distance(edge.boundary))
    ratios = []
    for i, j in ((1, 4), (2, 3)):
        ratios.append(
            dict(
                layers=[i, j],
                absolute_points=100 * abs(fill[i] - fill[j]),
                relative_pct=100 * abs(fill[i] - fill[j]) / max(fill[i], fill[j]),
            )
        )
    return dict(fill=fill, pairs=ratios, edge_um=min_edge, cavities=cavity)


def direct(a, ep, pads, drills):
    ground = a["board"]["ground"]
    gn = next(r for r in a["routes"] if r["net"] == ground)
    same = {tuple(h["at"]) for h in gn["vias"]}
    adj = defaultdict(set)
    for s, z, i in gn["lines"]:
        if i == 1:
            adj[tuple(s)].add(tuple(z))
            adj[tuple(z)].add(tuple(s))
    exposed = {}
    for left, right in ep:
        a0 = pads[left][4]
        b0 = pads[right][4]
        links = adj[a0].intersection(adj[b0])
        linked = b0 in adj[a0] or any(el not in same for el in links)
        shape = fab.rb.geometry(pads[right])
        # A top-only local strap is a conservative witness to the explicit
        # instruction, not a claim of an electrical open via the plane.
        mincut = min(
            shape.distance(sh.Point(at)) - h["tool"] / 2 for at, h in drills.items()
        )
        check(mincut >= 0, "via in EP")
        exposed[right] = dict(
            top_direct=linked,
            minimum_drill_edge_um=mincut,
            ground_exit_pin_um=sorted(dist(a0, x) for x in adj[a0] if x in same),
            ground_exit_ep_um=sorted(dist(b0, x) for x in adj[b0] if x in same),
        )
    return exposed


def prove(a, exe):
    if not exe:
        return None
    req = dict(op="check", board=a["board"], routes=a["routes"])
    if callable(exe):
        response = exe(req)
    else:
        p = subprocess.run(
            [str(exe), "hdi", "-"],
            input=json.dumps(req).encode(),
            capture_output=True,
            timeout=15,
            check=True,
        )
        response = json.loads(p.stdout)
    check(
        response["ok"]
        and response["geometry_drc"]
        and response["power_paths"]["ok"]
        and not response["open"],
        "native route check",
    )
    return dict(
        request=digest(req),
        reply=digest(response),
        open=response["open"],
        power_ok=response["power_paths"]["ok"],
        geometry_drc=response["geometry_drc"],
    )


def binding(obj, t):
    a = t["access"]
    check(not a["cam"] and not a["qualified"] and not a["measured"], "scope")
    check(t["review"]["routes_sha256"] == digest(a["routes"]), "route binding")
    options = [q for q in obj["alternatives"] if digest(q) == t["trial"]]
    check(len(options) == 1, "option binding")
    s = options[0]["schematic"]
    log = t["review"]["netlist"]
    check(
        log["schematic_sha256"] == digest([s[k] for k in ("bom", "nets", "nc")]),
        "net binding",
    )
    check(s["bom"] == {p["id"]: p["mpn"] for p in a["board"]["parts"]}, "BOM")
    expected = [(k, net) for net, members in s["nets"].items() for k in members] + [
        (k, "") for k in s["nc"]
    ]
    labels = marks(a)[3]
    check(
        len(expected) == log["terminals"] == len(labels)
        and sorted(expected) == sorted((k, v or "") for k, v in labels.items()),
        "actual terminal map",
    )
    for name in a["board"]["rules"]["power"]["paths"]:
        check(
            sorted(name["terminals"]) == sorted(s["nets"][name["net"]]), "power support"
        )
    return dict(
        key=a["key"], trial=t["trial"], routes=digest(a["routes"]), schematic=log
    )


def limits(b, drills, proof):
    shift = 50 * sqrt(2)
    allholes = list(drills.items())
    sep = min(
        dist(x, y) - (v["tool"] + u["tool"]) / 2
        for j, (x, v) in enumerate(allholes)
        for y, u in allholes[j + 1 :]
    )
    ring = min(
        (v["land"] - max(v["tool"] + 75, v["finished"] + 76)) / 2 - 15 - shift - 50
        for _, v in allholes
    )
    low = min(v["finished"] - 76 - b["min_finished_um"] for _, v in allholes)
    return dict(
        tool_bore_ring=ring,
        bore=low,
        drill_spacing=sep - 180 - 75 - 2 * shift,
        tool_mask=proof["min_tent_clear_um"] - shift - 15 * sqrt(2) - 75 / 2,
        tool_foreign=proof["min_drill_foreign_clear_um"] - shift - 75 / 2 - b["gap"],
        copper_gap=proof["min_copper_clear_um"] - b["gap"],
        mask_web=proof["mask_bridge_um"] - 100,
        mask_foreign=proof["mask_foreign_clear_um"] - 75,
    )


def audit(a, exe):
    pads, mask, paste, ep, polar, cols, drills, proof, voids = projected(a)
    b = a["board"]
    stencil = stencil_policy(pads, paste)
    pi = direct(a, ep, pads, drills)
    test = dft(a, mask, paste, drills)
    fill = balance(b, cols, drills)
    margins = limits(b, drills, proof)
    missing = []
    if not all(v["top_direct"] for v in pi.values()):
        missing.append("DIRECT_EP_TIE")
    if voids:
        missing.append("SAME_NET_VOID_REVIEW")
    if fill["cavities"]:
        missing.append("ENCLOSED_SAME_NET_CAVITY")
    if any(x["relative_pct"] > 15 for x in fill["pairs"]):
        missing.append("COPPER_BALANCE_DENOMINATOR")
    if any(n < -1e-6 for n in margins.values()):
        missing.append("FAB_WINDOW")
    if any(r["margin_um"] < 0 for r in test.values()):
        missing.append("PROBE_WINDOW")
    return dict(
        route_sha=digest(a["routes"]),
        proof=prove(a, exe),
        open_review=missing,
        projected=proof,
        process_margin_um=margins,
        vias=len(drills),
        stencil=stencil,
        ep=pi,
        additional_polar=polar,
        coverage=test,
        balance=fill,
        slivers=voids,
    )


def checks(a):
    failed = {}

    def reject(label, fn):
        try:
            fn()
        except (KeyError, ValueError) as exc:
            failed[label] = str(exc)
        else:
            raise ValueError("negative accepted " + label)

    def wrong(kind):
        b = deepcopy(a)
        part = next(p for p in b["board"]["parts"] if p["mpn"] == fit.LT)
        land = part["package"]["lands"]["9"]
        edits = {
            "missing_quad": lambda: land["paste_offsets"].pop(),
            "stale_ep": lambda: part["bind"].update({"9": part["bind"]["5"]}),
            "unsupported_vip": lambda: land.update(vip_um=[[0, 0, 390, 350, 740]]),
            "incorrect_size": lambda: land.update(size=[1600, 1350]),
            "shifted_probe": lambda: b["contacts"][0].update(at=[0, 0]),
            "missing_probe": lambda: b["contacts"].pop(),
        }
        edits[kind]()
        if "probe" in kind:
            _, mask, paste, *_ = marks(b)
            drills = {tuple(v["at"]): v for r in b["routes"] for v in r["vias"]}
            dft(b, mask, paste, drills)
        else:
            marks(b)

    for k in (
        "missing_quad",
        "stale_ep",
        "unsupported_vip",
        "incorrect_size",
        "missing_probe",
        "shifted_probe",
    ):
        reject(k, lambda k=k: wrong(k))
    pads, mask, paste, _, ep, polar = marks(a)
    drills = {tuple(v["at"]): v for r in a["routes"] for v in r["vias"]}
    endpoint = ep[0][-1]
    q = deepcopy(paste)
    q[endpoint][0] = q[endpoint][1]
    reject("duplicate", lambda: stencil_policy(pads, q))
    pp = deepcopy(paste)
    pp[endpoint][0] = fab.flash((0, 0), 550, 550, True)
    reject("outside", lambda: stencil_policy(pads, pp))
    reject(
        "under_ep",
        lambda: direct(a, ep, pads, {**drills, pads[endpoint][4]: dict(tool=390)}),
    )
    if polar:
        v = deepcopy(a)
        part = next(p for p in v["board"]["parts"] if p["id"] == polar[0])
        part["bind"]["1"], part["bind"]["2"] = part["bind"]["2"], part["bind"]["1"]
        reject("polarity", lambda: marks(v))
    return failed


def graph(r):
    nodes = defaultdict(dict)
    for x, y, layer in r["lines"]:
        if layer != 1:
            continue
        p, q = tuple(x), tuple(y)
        check(
            p != q
            and (p[0] == q[0] or p[1] == q[1] or abs(p[0] - q[0]) == abs(p[1] - q[1])),
            "not octilinear",
        )
        nodes[p][q] = nodes[q][p] = ceil(dist(x, y))
    return nodes


def shortest(nodes, start, end):
    todo = [(0, start, ())]
    seen = set()
    while todo:
        cost, at, path = heappop(todo)
        if at in seen:
            continue
        seen.add(at)
        if at == end:
            return cost, list(path + (at,))
        for pt, w in nodes[at].items():
            heappush(todo, (cost + w, pt, path + (at,)))
    return None, []


def path_check(a, proposal, review=None):
    pads, _, _, labels, eps, _ = marks(a)
    b = a["board"]
    graph_by_net = {r["net"]: graph(r) for r in a["routes"]}
    ground = next(r for r in a["routes"] if r["net"] == b["ground"])
    vias = {tuple(r["at"]) for r in ground["vias"]}

    def path(source, target, near, limit):
        check(labels[source] == labels[target] and labels[source], "link owner")
        x, y = pads[source][4], pads[target][4]
        nodes = graph_by_net[labels[source]]
        cost, trace = shortest(nodes, x, y)
        return dict(
            source=source,
            target=target,
            length_um=cost,
            trace=trace,
            center_um=dist(x, y),
            limit_um=limit,
            margin_um=limit - cost if cost is not None else None,
            ok=dist(x, y) <= near and cost is not None and cost <= limit,
        )

    links = []
    for c in proposal["bypass_banks"]:
        for label in c["supply_contacts"]:
            links.append(path(c["capacitor"], label, c["near_um"], c["max_route_um"]))
    check(
        len({(v["source"], v["target"]) for v in links}) == len(links) > 0,
        "link duplicate",
    )
    bonds = []
    for start, end in eps:
        x, y = pads[start][4], pads[end][4]
        a0, b0 = sorted((abs(x[0] - y[0]), abs(x[1] - y[1])))
        bound = b0 - a0 + ceil(a0 * sqrt(2))
        v = path(start, end, bound, bound)
        nodes = graph_by_net[b["ground"]]
        sa, sz = set(nodes[x]) & vias, set(nodes[y]) & vias
        v["distinct_holes"] = any(i != j for i in sa for j in sz)
        v["short_direct"] = (
            len(v["trace"]) in (2, 3) and not set(v["trace"][1:-1]) & vias
        )
        v["ok"] = v["ok"] and v["short_direct"] and v["distinct_holes"]
        bonds.append(v)
    if review is not None:
        for log, calc in [
            (review["links"]["bypass"], links),
            (review.get("ground_bonds"), bonds),
        ]:
            if log is None:
                continue
            check(
                Counter((r["from"], r["to"], r["upper_um"], r["limit_um"]) for r in log)
                == Counter(
                    (v["source"], v["target"], v["length_um"], v["limit_um"])
                    for v in calc
                ),
                "reported vs physical path",
            )
    return dict(
        total_bypass=len(links),
        bypass_failed=[v for v in links if not v["ok"]],
        bonds=bonds,
        within=all(v["ok"] for v in links + bonds) and bool(bonds),
    )


def case_clearance(a):
    board = a["board"]
    edge = sh.box(0, 0, *board["size"])
    boxes = {}
    for p in board["parts"]:
        pkg = p["package"]
        x, y = p["at"]
        w, h = map(abs, rotate(pkg["body"], p["rot"]))
        budget = pkg["court"] + pkg["tolerance"]
        check(
            pkg["tolerance"] >= 50 and pkg["court"] >= 200, "outside assembly profile"
        )
        body = sh.box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        boxes[p["id"]] = (body, body.buffer(budget, join_style="mitre"))
    check(len(boxes) == len(board["parts"]), "component duplicates")
    edge_gap = min((q.distance(edge.boundary), k) for k, (p, q) in boxes.items())
    sep = min(
        (u[0].distance(v[0]), k, t) for (k, u), (t, v) in combinations(boxes.items(), 2)
    )
    spacing = min(
        (u[1].distance(v[1]), k, t) for (k, u), (t, v) in combinations(boxes.items(), 2)
    )
    return dict(
        min_edge_um=edge_gap,
        min_body_um=sep,
        min_envelope_um=spacing,
        edge_overlap=[k for k, (p, q) in boxes.items() if not edge.covers(q)],
        overlap=[
            (k, t)
            for (k, u), (t, v) in combinations(boxes.items(), 2)
            if u[1].intersection(v[1]).area > 0
        ],
    )


def stage(obj, t, row, exe):
    a = row["access"]
    s = t["trial"]
    proposal = next(item for item in obj["alternatives"] if digest(item) == s)
    review = row.get("review")
    ok = review is not None
    if ok:
        check(review["key"] == a["key"], "key")
        binding(obj, dict(access=a, review=review, trial=s))
    if row is not t:
        check(
            a["board"] == t["access"]["board"]
            and a["fixture"] == t["access"]["fixture"],
            "board or fixture changed",
        )
        if "final" in row:
            check(row["final"]["route_sha256"] == digest(a["routes"]), "PI revision")
    links = path_check(a, proposal, review)
    result = audit(a, exe)
    if not ok:
        result["open_review"].append("NO_FINAL_REVIEW")
    if not links["within"]:
        result["open_review"].append("LOCAL_PATHS")
    bodies = case_clearance(a)
    if bodies["overlap"] or bodies["edge_overlap"]:
        result["open_review"].append("ASSEMBLY_BODY")
    return dict(**result, assembly=bodies, links=links, review_binding=ok)


def proposal_screen(src, obj, row, lib):
    option = deepcopy(
        next(item for item in obj["alternatives"] if digest(item) == row["trial"])
    )
    # serde defaults are expanded during Board::compile. Empty offsets
    # still mean no stencil and are never normalised to a full aperture.
    placement = deepcopy(row["placement"]["board"])
    for part in option["parts"] + placement["parts"]:
        for land in part["package"]["lands"].values():
            land.setdefault("paste_offsets", None)
            land.setdefault("smd", False)
    a = row["access"]
    check(a["fixture"] == src["fixture"], "probe fixture changed")
    check(a["board"] == placement, "routing changed placement")
    result = deck.check(a["board"], src, option, lib)
    return {
        k: result[k]
        for k in (
            "min_pad_gap_um",
            "min_web_um",
            "minimum_near_margin_um",
            "pair_count",
        )
    }


def basis(srcfile, src, obj):
    check(
        obj["source_sha256"] == sha256(srcfile.read_bytes()).hexdigest()
        and obj["routes_sha256"] == digest(src["routes"]),
        "source binding",
    )
    check(
        obj["reviewed_book"] == fit.REVIEW
        and obj["schema"] == "MCUSupplyTrials/1"
        and obj["eligible_count"] == 0,
        "catalog or scope",
    )
    book = fit.load()
    fit.audit(src, obj, book)
    check(
        len(obj["layout"]) == len(obj["alternatives"]) > 0
        and Counter(t["trial"] for t in obj["layout"])
        == Counter(digest(t) for t in obj["alternatives"]),
        "missing candidates",
    )
    q = src["drill_design"]
    check(
        q["through_um"] == src["board"]["through_um"]
        and [
            q[k]
            for k in (
                "tool_plus_um",
                "finished_plus_um",
                "edge_loss_um",
                "position_axis_um",
                "ring_um",
            )
        ]
        == [75, 76, 15, 50, 50],
        "unsupported drill design",
    )
    return book


def report(srcfile, file, exe, mutate=False):
    obj = read(file)
    src = read(srcfile)
    book = basis(srcfile, src, obj)
    lib = deck.load_library(fit.ROOT / "library/hdi")
    results = []
    for t in obj["layout"]:
        row = dict(trial=t["trial"], status=t["status"], reason=t.get("error"))
        check(t["qualified"] is False and t["adopted"] is False, "promotion")
        if t.get("access", {}).get("ok") is True:
            row["deck"] = proposal_screen(src, obj, t, lib)
        for section, branch in [("initial", t), ("repair", t.get("repair"))]:
            if not branch:
                row[section] = dict(open_review=["NO_RESULT"], projection="UNKNOWN")
                continue
            check(
                branch["qualified"] is False and branch["adopted"] is False, "promotion"
            )
            if branch.get("rejected"):
                row["repair_rejected"] = branch["rejected"]
            if branch.get("access", {}).get("ok") is not True:
                row[section] = dict(
                    open_review=["MISSING_GEOMETRY"], projection="UNKNOWN"
                )
                continue
            final = stage(obj, t, branch, exe)
            if t["status"] != "ROUTED_GEOMETRY_ONLY" or t.get("error"):
                final["open_review"].append("NATIVE_REJECTION")
            if section == "repair" and (
                branch.get("rejected") or "final" not in branch
            ):
                final["open_review"].append("NO_COMPLETE_REPAIR")
            if exe is None:
                final["open_review"].append("NO_NATIVE_CHECK")
            final["projection"] = (
                "REVIEW" if final["open_review"] else "WITHIN_DECLARED_PROJECTION"
            )
            if mutate:
                final["mutations"] = checks(branch["access"])
            row[section] = final
        results.append(row)
    deps = [
        Path(__file__),
        *[Path(m.__file__) for m in (fit, deck, deck.layout, fab, fab.rb)],
    ]
    return dict(
        input_sha256=sha256(file.read_bytes()).hexdigest(),
        source_sha256=obj["source_sha256"],
        engine_sha256=exe.engine
        if callable(exe)
        else (sha256(exe.read_bytes()).hexdigest() if exe else None),
        methods={p.name: sha256(p.read_bytes()).hexdigest() for p in deps},
        evidence={k: book["parts"][k]["sources"] for k in (fit.LT, fit.TA)},
        results=results,
        scope="Nominal all-top four-layer projection only. No exported fabrication or assembly file was read. No electrical qualification, factory contract, physical measurement or production approval.",
        cam="UNKNOWN",
        assembly_document="UNKNOWN",
        factory="UNKNOWN",
        certification="UNKNOWN",
        physical_test="UNKNOWN",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("trials", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            report(args.source, args.trials, args.exe, args.mutate),
            indent=2,
            allow_nan=False,
        )
    )
