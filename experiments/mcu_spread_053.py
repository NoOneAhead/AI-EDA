"""Geometric screens directly on design IR before any CAM. No manufacturing certification."""

from pathlib import Path
from itertools import combinations
from collections import defaultdict
import argparse
import math
import json
import shapely as sh
import mcu_pose_053 as pose
from mcu_fab_053 import check, read, fab, nlist
from readback_034 import sha, geometry


def features(b, routes, select=None):
    """Yield attributed external-layer pads, barrels, trace capsules and probe pads."""
    for p in b["parts"]:
        pkg = p["package"]
        check(not p["bottom"], "E_LAYER")
        for s in pkg["sites"]:
            if s[2] == "missing":
                continue
            label = p["id"] + "." + s[0]
            net = p["bind"].get(s[0]) or "NC:" + label
            if select is not None and net != select:
                continue
            dx, dy = fab.oracle.dt.turn(*s[3], p["rot"])
            at = (p["at"][0] + dx, p["at"][1] + dy)
            land = pkg["lands"][s[4]]
            check(not land.get("extra_copper_um"), "E_COMPOSITE")
            w, h = fab.flip(land["size"], p["rot"])
            c = fab.flash(at, w, h, land["rect"])
            yield 1, net, c, label
            if land.get("pth_um"):
                yield 4, net, c, label
    for row in routes:
        net = row["net"]
        if select is not None and net != select:
            continue
        for j, via in enumerate(row["vias"]):
            check(via["first"] == 1 and via["last"] == 4, "E_VIA_TYPE")
            for i in (1, 4):
                yield i, net, fab.flash(via["at"], via["land"]), f"{net}:via{j}"
        for j, (a, z, i) in enumerate(row["lines"]):
            check(i in (1, 4), "E_ROUTING_LAYER")
            w = row.get("width_um", {}).get(
                str(j), b["rules"]["width_um"].get(net, b["line"])
            )
            yield i, net, (True, "round", w, w, tuple(a), tuple(z)), f"{net}:seg{j}"
        if row.get("probe"):
            at, i = row["probe"]
            yield i, net, fab.flash(at, 500), "TP:" + net


def describe(k, i, c, t, d, u, sep, united):
    def kind(tag):
        return (
            "via"
            if tag.startswith(k + ":via")
            else "trace"
            if tag.startswith(k + ":seg")
            else "test"
            if tag.startswith("TP:")
            else "pad"
        )

    def geometry_data(cmd):
        return dict(shape=cmd[1], size_um=cmd[2:4], at_um=cmd[4], end_um=cmd[5])

    bridge = sh.shortest_line(geometry(c), geometry(d))
    free = bridge.difference(united).length
    return dict(
        layer=i,
        net=k,
        features=[t, u],
        feature_types=[kind(t), kind(u)],
        geometry=list(map(geometry_data, [c, d])),
        gap_um=sep,
        free_um=free,
        coords=list(bridge.coords),
    )


def same_net_open(board, routes, net=None):
    """Open segments shorter than the specified gap; external layers before drill."""
    check(len(board["copper"]) == 4, "E_STACK")
    groups = defaultdict(list)
    for i, k, c, t in features(board, routes, net):
        groups[i, k].append((c, t))
    out = []
    for (i, k), items in groups.items():
        axes = [fab.primitive(c) for c, _ in items]
        limit = board["gap"]
        maxr = max(r for _, r in axes)
        tree = sh.STRtree([g for g, _ in axes])
        united = None
        for j, (g, r) in enumerate(axes):
            for h in tree.query(g, predicate="dwithin", distance=limit + r + maxr):
                if h <= j:
                    continue
                a, s = axes[h]
                gap = g.distance(a) - r - s
                if gap <= 1e-6 or gap >= limit - 1e-6:
                    continue
                if united is None:
                    united = sh.union_all([geometry(c) for c, _ in items])
                c, t = items[j]
                d, u = items[h]
                issue = describe(k, i, c, t, d, u, gap, united)
                if issue["free_um"] > 1e-6:
                    out.append(issue)
    return sorted(out, key=lambda r: (r["layer"], r["net"], r["features"]))


def screen(x, y, z):
    b = z["board"]
    pl = x["placement"]
    placement = pose.inspect(x)
    check(
        pl["board"]["parts"] == b["parts"]
        and b == y["board"]
        and pl["board"]["size"] == b["size"],
        "E_MISMATCH",
    )
    links = nlist(pose.normalized(x)["schematic"])
    pins = placement["pins_um"]
    data = {i: [] for i in (1, 2, 3, 4)}
    masks = {i: [] for i in (1, 4)}
    holes = []
    expansions = []
    gaps = []
    tent = []
    edge = []
    foreign = []
    maskclear = []
    same = []
    cavities = []
    toolclear = []
    cuts = []
    widths = []
    size = b["size"]
    gap = b["gap"]

    def add(i, net, cmd, label):
        data[i].append((net, cmd, label))

    def hole(at, drill, land, anti, net, label, via):
        holes.append((at, drill, label, via))
        for i in data:
            add(i, net, fab.flash(at, land), label)
            if i in (2, 3) and b["planes"][str(i)] != net:
                cuts.append(((anti - land) / 2, i, label))
                toolclear.append(((anti - drill) / 2, i, label, "plane"))

    for p in b["parts"]:
        for s in p["package"]["sites"]:
            if s[2] == "missing":
                continue
            t = p["id"] + "." + s[0]
            at = tuple(pins[t])
            net = links[t] or "NC:" + t
            land = p["package"]["lands"][s[4]]
            w, h = fab.flip(land["size"], p["rot"])
            a, d = fab.flip(land["mask"], p["rot"])
            expansions.append((min(a - w, d - h) / 2, t))
            if "pth_um" in land and land["pth_um"]:
                hole(at, land["pth_um"][0], w, w + 2 * gap, net, t, False)
                masks[4].append((net, fab.flash(at, a), t))
            else:
                add(1, net, fab.flash(at, w, h, True), t)
            masks[1].append((net, fab.flash(at, a, d, land["rect"]), t))
    contacts = {c["net"]: c for c in y["contacts"]}
    check(
        set(contacts) == set(b["probes"]) and len(contacts) == len(y["contacts"]),
        "E_CONTACTS",
    )
    for r in z["routes"]:
        k = r["net"]
        for j, v in enumerate(r["vias"]):
            hole(
                tuple(v["at"]), v["tool"], v["land"], v["anti"], k, f"{k}:via{j}", True
            )
        for j, (a, c, i) in enumerate(r["lines"]):
            w = r.get("width_um", {}).get(
                str(j), b["rules"]["width_um"].get(k, b["line"])
            )
            widths.append((w, k, j))
            add(i, k, (True, "round", w, w, tuple(a), tuple(c)), f"{k}:seg{j}")
        if r["probe"]:
            at, i = r["probe"]
            c = contacts[k]
            check(at == c["at"] and i == c["layer"], "E_PROBE")
            add(i, k, fab.flash(at, c["copper_um"]), "TP:" + k)
            masks[i].append((k, fab.flash(at, c["opening_um"]), "TP:" + k))
            expansions.append(((c["opening_um"] - c["copper_um"]) / 2, "TP:" + k))
        else:
            check(k not in contacts, "E_NO_PROBE")
    drills = {a: w for a, w, _, _ in holes}
    for i, items in data.items():
        axes = [fab.primitive(cmd) for _, cmd, _ in items]
        maxr = max(r for _, r in axes)
        tree = sh.STRtree([g for g, _ in axes])
        net_polygons = defaultdict(list)
        for k, c, t in items:
            net_polygons[k].append(geometry(c))
        unions = {k: sh.union_all(o) for k, o in net_polygons.items()}
        for j, (k, c, t) in enumerate(items):
            g, r = axes[j]
            x0, y0, x1, y1 = g.bounds
            edge.append((min(x0, y0, size[0] - x1, size[1] - y1) - r, i, t))
            for other in tree.query(g, predicate="dwithin", distance=r + maxr + 800):
                if other <= j:
                    continue
                other_net, d, u = items[other]
                a, s = axes[other]
                sep = g.distance(a) - r - s
                if k != other_net:
                    foreign.append((sep, i, t, u))
                    for obj, rad, label in [(c, r, t), (d, s, u)]:
                        if not obj[5] and obj[4] in drills:
                            toolclear.append(
                                (
                                    sep + rad - drills[obj[4]] / 2,
                                    i,
                                    label,
                                    u if t == label else t,
                                )
                            )
                elif i in (1, 4) and 1e-6 < sep < gap - 1e-6:
                    same.append(describe(k, i, c, t, d, u, sep, unions[k]))
        if i not in (1, 4):
            continue
        art = sh.union_all(list(unions.values()))
        for island in sh.get_parts(art):
            for ring in island.interiors:
                opening = sh.Polygon(ring).difference(art)
                if not opening.is_empty and opening.buffer(-63.5).is_empty:
                    cavities.append((i, opening.bounds, opening.area))
        mo = [(*fab.primitive(c), k, t) for k, c, t in masks[i]]
        for (g, r, k, t), (a, s, other_net, u) in combinations(mo, 2):
            gaps.append((g.distance(a) - r - s, i, t, u))
        for g, r, k, t in mo:
            for other in tree.query(g, predicate="dwithin", distance=r + maxr + 800):
                other_net, d, u = items[other]
                if other_net != k:
                    a, s = axes[other]
                    maskclear.append((g.distance(a) - r - s, i, t, u))
            for at, tool, label, via in holes:
                if via:
                    tent.append((g.distance(sh.Point(at)) - r - tool / 2, i, t, label))
    hole_gap = min(
        (math.dist(a, c) - (d + e) / 2, t, u)
        for (a, d, t, _), (c, e, u, _) in combinations(holes, 2)
    )
    return dict(
        trace=min(widths),
        edge=min(edge),
        pad_expansion=min(expansions),
        minimum_other_net=min(foreign),
        plane_clearance=min(cuts),
        mask_bridge=min(gaps),
        mask_foreign=min(maskclear),
        via_to_opening=min(tent),
        tool_to_foreign=min(toolclear),
        hole_gap=hole_gap,
        holes=len(holes),
        same_net_pairs=len(same),
        open_same_net=[r for r in same if r["free_um"] > 1e-6],
        small_cavities=cavities,
    )


def brief(candidate):
    board = candidate["board"]
    routes = candidate["routes"]
    issues = same_net_open(board, routes)
    return dict(
        open_count=len(issues),
        total_free_um=sum(v["free_um"] for v in issues),
        open_same_net=issues,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--capture", type=Path)
    p.add_argument("--access", type=Path)
    p.add_argument("--candidate", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    check(bool(a.capture) == bool(a.access), "E_PAIR")
    x = read(a.capture.read_bytes()) if a.capture else None
    y = read(a.access.read_bytes()) if a.access else None
    results = []
    for path in a.candidate:
        raw = path.read_bytes()
        z = read(raw)
        row = brief(z)
        if x is not None:
            detail = screen(x, y, z)
            check(
                sorted(row["open_same_net"], key=lambda o: o["features"])
                == sorted(detail["open_same_net"], key=lambda o: o["features"]),
                "E_FEATURES",
            )
            detail.pop("open_same_net")
            row.update(detail)
        results.append(dict(name=path.name, sha256=sha(raw), **row))
        print(
            path.name,
            row["open_count"],
            round(row["total_free_um"], 4),
            len(row.get("small_cavities", [])) if x is not None else "not checked",
        )
    report = dict(
        method_sha256=sha(Path(__file__).read_bytes()),
        inputs={f.name: sha(f.read_bytes()) for f in (a.capture, a.access) if f},
        units="um",
        results=results,
        scope="Four-layer top assembly with through holes and 500um probe pads. Pre-CAM only. No file readback, production or acceptance status.",
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(report, fp, allow_nan=False, indent=2)
        fp.write("\n")
