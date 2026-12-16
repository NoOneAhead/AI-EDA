"""Peel isolated, deleted plane-fed surface islands. Partial designs only."""

from copy import deepcopy
from math import dist
from strap_audit_060 import partition, copper_connectivity
from stack_parts_051 import deck_key
import fit_fab_057 as fit
import mcu_fab_052 as fab


def need(test, code):
    if not test:
        raise ValueError("E_PRUNE_" + code)


def widths(b, run):
    layout = run.get("width_um", {})
    need(set(layout) <= set(map(str, range(len(run["lines"])))), "WIDTH_INDEX")
    base = b["rules"]["width_um"].get(run["net"], b["line"])
    return [layout.get(str(i), base) for i, _ in enumerate(run["lines"])]


def prune_net(src, net, retired):
    board = src["board"]
    pads, _, _, owners, _, _ = fit.marks(src)
    [run] = [row for row in src["routes"] if row["net"] == net]
    need(net in board["planes"].values() and net not in board["locked"], "NOT_PLANE")
    cols = {}

    def add(tag, layer, art):
        g, r = fab.primitive(art)
        cols.setdefault(tag, []).append((layer, g, r))

    for key, v in pads.items():
        if owners[key] == net:
            add(("terminal", key), 1, v)
    for i, (v, (cmd, layer, n)) in enumerate(
        zip(run["lines"], fit.lines(dict(board=board, routes=[run])), strict=True)
    ):
        a, z, level = v
        need(level == layer and n == net and a != z and layer in (1, 4), "STROKE")
        add(("line", i), layer, cmd)
    for i, h in enumerate(run["vias"]):
        need(
            h["drill"] == "through"
            and h["first"] == 1
            and h["last"] == 4
            and h["land"] > h["tool"]
            and not h["nfp"],
            "VIA",
        )
        for layer in (1, 4):
            add(("via", i), layer, fab.flash(tuple(h["at"]), h["land"]))
    if run["probe"]:
        at, layer = run["probe"]
        add(("probe", 0), layer, fab.flash(tuple(at), 500))
    # Include positive overlap and grazing in the graph. Via lands are full
    # disks for conservative grouping. The final check subtracts the drills.
    links = {k: set() for k in cols}
    for i, (k, group) in enumerate(cols.items()):
        for other in list(cols)[:i]:
            if any(
                level == m and g.distance(h) <= u + v + 1e-8
                for level, g, u in group
                for m, h, v in cols[other]
            ):
                links[k].add(other)
                links[other].add(k)
    pending = [("terminal", key) for key in retired]
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        need(node in links, "TERMINAL")
        seen.add(node)
        pending.extend(links[node])
    need(
        not any(
            k == "probe" or (k == "terminal" and v not in retired) for k, v in seen
        ),
        "SHARED_ANCHOR",
    )
    cut = {i for k, i in seen if k == "line"}
    holes = {i for k, i in seen if k == "via"}
    need(cut and holes, "UNPROVEN_PLANE_ATTACHMENT")
    kept = [i for i, _ in enumerate(run["lines"]) if i not in cut]
    out = deepcopy(run)
    out["lines"] = [run["lines"][i] for i in kept]
    out["vias"] = [v for i, v in enumerate(run["vias"]) if i not in holes]
    if "width_um" in run:
        out["width_um"] = {
            str(j): run["width_um"][str(i)]
            for j, i in enumerate(kept)
            if str(i) in run["width_um"]
        }
    old = widths(board, run)
    need(widths(board, out) == [old[i] for i in kept], "WIDTH_REMAP")
    need(out["probe"] == run["probe"] and out["vias"], "KEEP")
    return out, dict(
        net=net,
        retired=sorted(retired),
        line_indices=sorted(cut),
        via_indices=sorted(holes),
        removed_layer_um=sum(dist(*run["lines"][i][:2]) for i in cut),
        kept_lines=len(kept),
        kept_vias=len(out["vias"]),
        width_keys_remapped=sum(
            str(i) in run.get("width_um", {}) and j != i for j, i in enumerate(kept)
        ),
    )


def verify(board, routes, contacts, assignment, pending):
    a = dict(board=board, routes=routes, contacts=contacts)
    pads, _, _, links, _, _ = fit.marks(a)
    need(links == assignment, "PIN_MAP")
    # Each terminal of a pending signal must still be isolated. This is a
    # partial-copper ownership map, not a change to the electrical netlist.
    groups = {p: None if net in pending else net for p, net in assignment.items()}
    need(set(v for v in groups.values() if v) == {r["net"] for r in routes}, "RETAINED")
    cols = {1: list(pads.values()), 2: [], 3: [], 4: []}
    holes = {}
    for r in routes:
        for via in r["vias"]:
            at = tuple(via["at"])
            need(
                at not in holes and via["drill"] == "through" and not via["nfp"],
                "REPEAT_VIA",
            )
            holes[at] = via
            for k in cols:
                cols[k].append(fab.flash(at, via["land"]))
                if k in (2, 3) and board["planes"][str(k)] != r["net"]:
                    cols[k].append((False, *fab.flash(at, via["anti"])[1:]))
        if r["probe"]:
            at, k = r["probe"]
            cols[k].append(fab.flash(tuple(at), 500))
    for c, level, _ in fit.lines(a):
        cols[level].append(c)
    w, h = board["size"]
    e = board["rules"]["edge_um"]
    for i in (2, 3):
        cols[i].append(fab.flash((w // 2, h // 2), w - 2 * e, h - 2 * e, True))
    return copper_connectivity(a, cols, holes, pads, groups), fit.balance(
        board, cols, holes
    )


def prepare(src, query):
    b = src["board"]
    new = query["board"]
    old = src["schematic"]
    q = query["schematic"]
    pins, rows = partition(old)
    assignment, now = partition(q)
    retired = set(rows) - set(now)
    need(
        retired and retired == set(query["drop"]) and set(now) < set(rows), "DELETIONS"
    )
    need(
        not b["locked"] and not b["pairs"] and not b["npth"] and len(b["copper"]) == 4,
        "SUPPORTED",
    )
    need(
        deck_key(b) == src["key"]
        and src["fixture"] == query["fixture"]
        and src["bypass"] == query["bypass"],
        "PARENT",
    )
    baseline = deepcopy(b)
    baseline["parts"] = [p for p in baseline["parts"] if p["id"] not in retired]
    parts = {p["id"]: p for p in baseline["parts"]}
    for ref, p in parts.items():
        need(
            q["bom"][ref] == old["bom"][ref] == p["mpn"]
            and len(now[ref]) == len(rows[ref]),
            "BOM",
        )
        for i, (a, z) in enumerate(zip(rows[ref], now[ref], strict=True), 1):
            if a == z:
                continue
            need(
                z is not None
                and p["package"]["sites"][i - 1][2] in ("passive", "unused"),
                "ROLE",
            )
            p["package"]["sites"][i - 1][2] = "passive"
            p["bind"][str(i)] = z
    rails = set()
    for path in baseline["rules"]["power"]["paths"]:
        net = path["net"]
        path["terminals"] = [
            k for k in path["terminals"] if k.split(".")[0] not in retired
        ]
        need(set(path["terminals"]) == set(q["nets"][net]), "POWER_PATH")
        rails.add(net)
    need(new == baseline, "NONLOCAL_EDIT")
    unchanged = []
    pending = []
    retained = []
    pruned = []
    need(
        {k: v for k, v in pins.items() if k.split(".")[0] not in retired}.keys()
        == assignment.keys(),
        "ENDPOINTS",
    )
    newnets = q["nets"]
    runs = src["routes"]
    need(
        len(runs) == len(old["nets"])
        and {x["net"] for x in runs} == set(old["nets"])
        and set(newnets) <= set(old["nets"]),
        "NETWORKS",
    )
    for r in runs:
        net = r["net"]
        x = set(old["nets"][net])
        y = set(newnets.get(net, []))
        if x == y:
            retained.append(r)
            unchanged.append(net)
        elif net in rails:
            need(y < x and all(k.split(".")[0] in retired for k in x - y), "RAIL_EDIT")
            keep, summary = prune_net(src, net, x - y)
            retained.append(keep)
            pruned.append(summary)
        elif y:
            pending.append(net)
    need(len(retained) + len(pending) == len(newnets), "COUNT")
    contacts = src["contacts"]
    need(
        {c["net"]: [c["at"], c["layer"]] for c in contacts}
        == {r["net"]: r["probe"] for r in retained if r["probe"]},
        "PROBES",
    )
    graph, fill = verify(new, retained, contacts, assignment, pending)
    return retained, dict(
        board=deck_key(new),
        routes_sha256=fit.digest(retained),
        unchanged=unchanged,
        removed_signals=sorted(set(old["nets"]) - set(newnets)),
        pending=pending,
        pruned=pruned,
        contacts=contacts,
        retained_nets=len(retained),
        length_um=sum(dist(a, z) for r in retained for a, z, _ in r["lines"]),
        partial_connectivity=graph,
        fill=fill,
        scope="Partial copper only. Pending pads isolated. No claim of routing completeness, thermal, electrical or production qualification.",
    )
