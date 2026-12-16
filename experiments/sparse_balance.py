"""Verify a sparse bridge suffix after undoing the inner mesh and DFT."""
from itertools import combinations, pairwise
from math import isclose, pi, prod
from pathlib import Path

import shapely as sh
from inner_mesh import _reach, _clear
from peer_origin_061 import digest, need
import readback_034 as rb


def _marks(b, rows, layer):
    from carrier_physical_061 import extensions, flash
    n = len(b["copper"])
    for part in b["parts"]:
        site = (*part["at"], n if part["bottom"] else 1, part["rot"])
        for pin, _, _, xy, key in part["package"]["sites"]:
            land = part["package"]["lands"][key]
            lead = land.get("pth_um")
            if lead or site[2] == layer:
                need(not land.get("vip_um") and not land.get("chamfer_um"), "unsupported bridge land")
                pt, w, h = rb.pose(site, *xy, *land["size"])
                yield flash(pt, w, h if land["rect"] else None)
                yield from extensions(site, xy, land)
    for r in rows.values():
        need(not r["probe"], "pre-probe bridge order")
        base = b["rules"]["width_um"].get(r["net"], b["line"])
        for j,(a,z,l) in enumerate(r["lines"]):
            if l == layer:
                w = r.get("width_um", {}).get(str(j), base)
                yield (True, "round", w, w, tuple(a), tuple(z))
        for v in r["vias"]:
            yield flash(tuple(v["at"]), v["land"])


def _metric(item):
    a, z = item["fill"]
    need(0 < a <= 1 and 0 < z <= 1, "bridge coverage")
    diff = abs(a-z)
    need(item["all_within_15"] is (diff <= 0.15*min(a,z))
         and all(isclose(item[k],v,rel_tol=1e-10,abs_tol=1e-9) for k,v in
                 (("board_pp",100*diff), ("denser_pct",100*diff/max(a,z)),
                  ("lighter_pct",100*diff/min(a,z)), ("mean_pct",200*diff/(a+z)))),
         "bridge percentage")
    return diff


def _search(log, points, w, margin):
    # bends() produces one or two direct forms, then symmetric offsets.
    # Compute counts without rendering, routing or testing any candidates.
    base = shifts = 0
    for a,z in combinations(points,2):
        base += 1 + int(a[0] != z[0] and a[1] != z[1])
        shifts += 2 * sum(abs(x-y) >= w+margin for x,y in zip(a,z))
        if base > 120000:
            break
    best = _metric(log["before"])
    winner = None
    for run in log["search"]:
        stats = run["search"]
        total = base + shifts * (run["max_path_um"]//2//run["step_um"])
        generated = stats["generated"]
        need(all(type(x) is int for x in (run["bridges"],run["retained"],stats["clear"],generated))
             and stats["truncated"] is (generated < total)
             and (generated == total or generated < total and
                  (generated == 120000 or stats["clear"] == 8192)), "bridge generation")
        if "after" in run:
            need(run["bridges"] and "reason" not in run
                 and run["after"]["fill"][0] == log["before"]["fill"][0], "bridge trial")
            error = _metric(run["after"])
            if error < best:
                best, winner = error, run
        else:
            need(run.get("reason"), "bridge rejection")
    need(winner is not None and winner["step_um"] == log["step_um"], "bridge ranking")


def undo_balance(s, rows, root=Path(".")):
    log, b = s["balance"], s["board"]
    need(log["after_sha256"] == digest(list(rows.values())) and log["qualified"] is False
         and log["before_sha256"] == s.get("joints",s["power_face"])["after_sha256"],
         "bridge revision")
    if log["status"] == "baseline_retained":
        need(log["reason"] and not log["bridges"] and log["before_sha256"] == log["after_sha256"],
             "bridge rollback")
        return log["after_sha256"]
    ground, n = b["ground"], len(b["copper"])
    r = rows[ground]
    w = b["rules"]["width_um"][ground]
    margin, inset = max(b["gap"]+50, 200), b["rules"].get("edge_um",300)+100
    need(log["status"] == "candidate_requires_cold_audit" and log["net"] == ground
         and log["layer"] == n and log["width_um"] == w and log["margin_um"] == margin
         and log["inset_um"] == inset and 0 < len(log["bridges"]) <= 32
         and not b["pairs"] and not b.get("coupled") and ground not in b["locked"]
         and not b["rules"]["clearance"] and b["rules"]["power"] and ground in b["planes"].values()
         and not any(str(i) in b["planes"] for i in (1,n)), "bridge scope")
    i = log["start"]
    need(type(i) is int and i >= 0 and i + log["count"] == len(r["lines"])
         and digest(r["lines"][i:]) == log["append_sha256"]
         and all(int(j)<i for j in r.get("width_um", {})), "bridge suffix")
    step, limit = log["step_um"], log["max_path_um"]
    schedule = [(3000,40000),(2000,45000)]
    need((step,limit) in schedule and [(e["step_um"],e["max_path_um"]) for e in log["search"]] == schedule
         and all(0 <= e["bridges"] <= e["retained"] <= e["search"]["clear"] <= 8192
                 and e["search"]["clear"] <= e["search"]["generated"] <= 120000 for e in log["search"]),
         "bridge search budget")
    winner = log["search"][schedule.index((step,limit))]
    _search(log, [v["at"] for v in r["vias"] if v["land"] <= w], w, margin)
    need(winner["after"] == log["after"] and winner["bridges"] == len(log["bridges"]),
         "bridge selection")
    expected, anchors, strokes = [], set(), []
    gain, uncertainty = 0., 0.
    for action in log["bridges"]:
        contacts = []
        for name in action["anchors"]:
            k,j = name.rsplit(":via",1)
            need(k == ground and j.isdecimal() and str(int(j)) == j and int(j)<len(r["vias"]),
                 "bridge anchor ID")
            v = r["vias"][int(j)]
            need(tuple(v["at"]) not in anchors and [v["first"],v["last"]] == [1,n]
                 and v["drill"] == "through" and not any(v[z] for z in ("nfp","filled","capped","vip","backdrill"))
                 and v["land"] <= w, "bridge anchor type or reuse")
            contacts.append(v)
            anchors.add(tuple(v["at"]))
        pts = action["points"]
        need([pts[0],pts[-1]] == [v["at"] for v in contacts] and 2 <= len(pts) <= 4
             and all(len(p)==2 and all(type(t) is int for t in p)
                     and min(p[0],p[1],b["size"][0]-p[0],b["size"][1]-p[1]) >= inset+w//2
                     for p in pts), "bridge endpoints")
        direct = sum(abs(x-y) for x,y in zip(pts[0],pts[-1]))
        minimum = max(w,w//2+max(v["land"] for v in contacts)//2+margin)
        length = 0
        axes = []
        for a,z in pairwise(pts):
            leg = sum(abs(x-y) for x,y in zip(a,z))
            need(leg >= minimum and (a[0]==z[0]) != (a[1]==z[1]), "bridge leg")
            axes.append(int(a[1]!=z[1]))
            length += leg
            expected.append([a,z,n])
            strokes.append(tuple(sorted((tuple(a),tuple(z)))))
            uncertainty += 5 * (abs(a[1]-z[1])+w)
        need(length == action["length_um"] <= min(limit,4*direct)
             and all(x != y for x,y in pairwise(axes)), "bridge length")
        if len(pts) == 4:
            j = axes[0]
            lo, hi = sorted((pts[0][j],pts[-1][j]))
            turn = pts[1][j]
            shift = max(lo-turn,turn-hi)
            need(0 < shift <= limit//2 and shift % step == 0, "bridge step")
        gain += length*w + w*w/4*(pi-(len(pts)-2)*(1-pi/4)) - pi/4*sum(v["land"]**2 for v in contacts)
        uncertainty += 5*sum(v["land"] for v in contacts)
    need(expected == r["lines"][i:], "bridge copper mismatch")
    del r["lines"][i:]
    need(digest(list(rows.values())) == log["before_sha256"], "undeclared bridge edit")
    holes = {tuple(v["at"]):v for row in rows.values() for v in row["vias"]}
    _clear(strokes, holes, anchors, w, margin)
    peak, _ = _reach(strokes,anchors)
    need(peak<=limit, "bridge reach")
    # New strips may overlap only the circular lands of their own source/target.
    # Other surface copper, including pads on this same net, must remain isolated.
    axes = sh.STRtree(sh.linestrings(strokes))
    other = [rb.core(cmd) for cmd in _marks(b,rows,n) if cmd[5] or cmd[4] not in anchors]
    ids, distance = axes.query_nearest([x for x,radius in other], return_distance=True, all_matches=False)
    need(all(t >= margin+w/2+other[j][1]-1e-7 for j,t in zip(ids[0],distance)), "bridge spacing")
    # For each convex capsule the 5 µm midpoint error is bounded by 5 times
    # its vertical span. Subtract the old anchor lands; all drill cuts cancel.
    area = prod(b["size"])
    front, back = log["before"]["fill"]
    top, bottom = log["after"]["fill"]
    need(0 < back < front <= 1 and top == front and abs(top-bottom) < front-back
         and abs(log["added_area_mm2"]*1e6-gain) <= uncertainty
         and abs((bottom-back)*area-log["added_area_mm2"]*1e6) < 1e-4
         and abs((front-back)*area-log["target_mm2"]*1e6) < 1e-4, "bridge area delta")
    return log["after_sha256"]
