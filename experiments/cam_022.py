"""Independent CAM reader. No Rust DLLs, route graph, DSU labels or JSON verdicts."""

import csv
import hashlib
import json
import math
import re
from pathlib import Path
from collections import Counter, defaultdict
from shapely import Polygon, Point, LineString, box, union_all, get_parts, STRtree
from library_022 import ST, TI, load


def check(v, key):
    if not v:
        raise ValueError(key)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def parse_gerber(path):
    lines = path.read_text("ascii").splitlines()
    check(lines[:2] == ["%FSLAX46Y46*%", "%MOMM*%"] and lines[-1] == "M02*", "header")
    apertures = {}
    clear = False
    pos = None
    tool = None
    commands = iter(lines[2:-1])
    linear = False
    for s in commands:
        if s in ["%LPD*%", "%LPC*%"]:
            clear = s == "%LPC*%"
        elif s == "G01*":
            linear = True
        elif s == "G36*":
            check(linear and not clear, "region mode")
            ring = []
            for op in "211111":
                xy = re.fullmatch(r"X(-?[0-9]+)Y(-?[0-9]+)D0" + op + r"\*", next(commands, ""))
                check(xy and all(int(v) % 1000 == 0 for v in xy.groups()), "region xy")
                ring.append(tuple(int(v)//1000 for v in xy.groups()))
            check(next(commands, "") == "G37*" and ring[0] == ring[-1]
                  and len(set(ring)) == 5 and Polygon(ring).is_valid, "region contour")
            ax, ay, bx, by = Polygon(ring).bounds
            # Retain the ordered path for the area operation and counter equality.
            path = contour([(x-(ax+bx)/2, y-(ay+by)/2) for x, y in ring[:-1]])
            pos = ring[-1]
            yield False, (path, bx-ax, by-ay), ((ax+bx)/2, (ay+by)/2), None
        elif m := re.fullmatch(r"%ADD(\d+)([RC]),([0-9.]+)(?:X([0-9.]+))?\*%", s):
            i, ty, x, y = m.groups()
            check(i not in apertures and bool(y) == (ty == "R"), "aperture")
            apertures[i] = (ty, round(float(x) * 1000), round(float(y or x) * 1000))
        elif m := re.fullmatch(r"D(\d+)\*", s):
            tool = apertures[m[1]]
        elif m := re.fullmatch(r"X(-?\d+)Y(-?\d+)D0([123])\*", s):
            pt = (int(m[1]) / 1000, int(m[2]) / 1000)
            if m[3] == "1":
                check(pos and tool[0] == "C", "draw")
                yield clear, tool, pos, pt
            if m[3] == "3":
                yield clear, tool, pt, None
            pos = pt
        else:
            raise ValueError("syntax " + s)


def parse_drill(path):
    group, layer, h = re.fullmatch(
        r"(LASER|CORE|PTH|NPTH)_L(\d+)-L(\d+).drl", path.name
    ).groups()
    rows = path.read_text("ascii").splitlines()
    check(rows[:2] == ["M48", "METRIC"] and rows[-1] == "M30", "excellon")
    tools = {}
    bit = None
    for s in rows[2:-1]:
        if s in ["%", "G90", "M71"]:
            continue
        if m := re.fullmatch(r"T(\d+)C(\d+\.\d{3})", s):
            check(m[1] not in tools, "tool")
            tools[m[1]] = round(float(m[2]) * 1000)
        elif m := re.fullmatch(r"T(\d+)", s):
            bit = tools[m[1]]
        elif m := re.fullmatch(r"X(\d+\.\d{3})Y(\d+\.\d{3})", s):
            yield (
                group,
                int(layer),
                int(h),
                round(float(m[1]) * 1000),
                round(float(m[2]) * 1000),
                bit,
            )
        else:
            raise ValueError("drill syntax")


def oracle(mpn):
    if mpn == ST:
        # ST independent pin XML. Top row A, first column 1.
        return {
            k: (int(k[1:]) * 800 - 4400, 3600 - 800 * "ABCDEFGHJK".index(k[0]), v)
            for k, v in load("st_oracle")["pins"].items()
        }
    if mpn == TI:
        rows = [
            "SCL ADDR P16 P15 P13",
            "SDA VCCP P17 P14 P11",
            "INT VCCI P01 P12 P10",
            "RESET - P04 P07 GND",
            "P00 P02 P03 P05 P06",
        ]
        return {
            f"{'ABCDE'[i]}{5 - j}": ((i - 2) * 500, 1000 - j * 500, n)
            for j, row in enumerate(rows)
            for i, n in enumerate(row.split())
        }
    return load("oracle-" + mpn)


def trans(part, x, y):
    if part.get("bottom"):
        x = -x
    a = math.radians(part.get("rot", 0))
    return (
        round(part["at"][0] + x * math.cos(a) - y * math.sin(a)),
        round(part["at"][1] + x * math.sin(a) + y * math.cos(a)),
    )


def normalize(n):
    if n.startswith(("VSS_", "VDD_")):
        return n[:3]
    return n.split("-")[0] if n.startswith("P") else n


def contour(pts):
    return min(tuple(v[i:] + v[:i]) for v in (pts, pts[::-1]) for i in range(len(v)))


def pad_tool(part, land, key):
    w, h = land[key]
    cut = land.get("chamfer_um") if key != "paste" else None
    k = "R" if land["rect"] else "C"
    if cut is not None:
        check(k == "R" and all(type(v) is int and 0 < abs(v) < min(w, h) for v in cut), "cut")
        x, y = (dim//2 if sign > 0 else -dim//2 for dim, sign in zip([w, h], cut, strict=True))
        points = [(x-cut[0], y), (-x, y), (-x, -y), (x, -y), (x, y-cut[1])]
        k = contour([trans(dict(part, at=(0, 0)), u, v) for u, v in points])
    return (k, h, w) if part.get("rot", 0) % 180 else (k, w, h)


def padmap(d, lib, *, synthetic_array=None):
    n = len(d["copper"])
    for p in d["parts"]:
        pkg = p.get("package") or lib[p["mpn"]]
        expected = None
        if pkg["kind"] in ["BGA", "WLCSP", "CSP", "LGA"]:
            if (
                synthetic_array is not None
                and p["mpn"] == "SYNTHETIC_ARRAY"
                and pkg.get("source", {}).get("synthetic") is True
            ):
                expected = synthetic_array
            else:
                expected = oracle(p["mpn"])
            check(set(expected) == {v[0] for v in pkg["sites"]}, "ball set")
        for key, name, role, (x, y), group in pkg["sites"]:
            if expected:
                u, v, s = expected[key]
                check(
                    (u, v) == (x, y)
                    and (
                        s == "-"
                        if role == "missing"
                        else normalize(name) == normalize(s)
                    ),
                    "oracle " + key,
                )
            if role == "missing":
                continue
            a = pkg["lands"][group]

            def tool(k, a=a, p=p):
                return pad_tool(p, a, k)

            net = p["bind"].get(key, "!" + p["id"] + "." + key)
            yield (
                net,
                n if p.get("bottom") else 1,
                trans(p, x, y),
                tool("size"),
                tool("mask"),
                [
                    (trans(p, x + u, y + v), tool("paste"))
                    for u, v in (
                        [[0, 0]]
                        if a.get("paste_offsets") is None
                        else a["paste_offsets"]
                    )
                ],
                bool(expected),
            )


def geometry(mark):
    _, (k, x, y), p, z = mark
    if z:
        return LineString([p, z]).buffer(x / 2, quad_segs=24)
    if isinstance(k, tuple):
        return Polygon([(p[0]+u, p[1]+v) for u, v in k])
    if k == "C":
        return Point(p).buffer(x / 2, quad_segs=24)
    return box(p[0] - x / 2, p[1] - y / 2, p[0] + x / 2, p[1] + y / 2)


def verify(path, d, routes, lib=None, *, synthetic_array=None):
    lib = lib or read(Path("library/hdi/index.json"))["entries"]
    n = len(d["copper"])
    x, y = d["size"]
    digests = read(path / "manifest.json")
    check(
        {p.name: sha(p) for p in path.iterdir() if p.name != "manifest.json"}
        == digests,
        "manifest",
    )
    tech = read(path / "process.json")
    check(
        tech["process"] == d["process"]
        and tech["planes"] == d["planes"]
        and tech["copper_um"] == d["copper"]
        and tech["dielectric_um"] == d["dielectric"],
        "stack",
    )
    check(
        list(csv.reader((path / "BOM.csv").read_text().splitlines()))[1:]
        == [[p["id"], p["mpn"]] for p in d["parts"]],
        "bom",
    )
    check(
        list(csv.reader((path / "placement.csv").read_text().splitlines()))[1:]
        == [
            [
                p["id"],
                *map(str, p["at"]),
                "B" if p.get("bottom") else "T",
                str(p.get("rot", 0)),
            ]
            for p in d["parts"]
        ],
        "PnP",
    )
    outline = list(parse_gerber(path / "Outline.gbr"))
    check(
        [a for _, _, a, _ in outline] == [(0, 0), (x, 0), (x, y), (0, y)]
        and all(z == outline[(i + 1) % 4][2] for i, (_, _, a, z) in enumerate(outline)),
        "edge",
    )
    holes = Counter(h for f in path.glob("*.drl") for h in parse_drill(f))
    parts_by_id = {p["id"]:p for p in d["parts"]}
    basis = d.get("rules", {}).get("pth_file_diameter", "tool")
    check(basis in ("tool", "finished", "finished_leads")
          and (basis == "tool" and "pth_file_diameter" not in tech
               or basis != "tool" and tech.get("pth_file_diameter") == basis),
          "plated drill sizes")
    holes_np = d["npth"] + [(trans(parts_by_id[owner], *at),t) for owner,at,t in d.get("mounts", [])]
    expect = Counter(("NPTH", 1, n, *at, t) for at, t in holes_np)
    flashes = defaultdict(Counter)
    endpoints = []
    balls = 0

    def mark(key, p, tool, z=None, neg=False):
        flashes[key][(neg, tool, tuple(p), tuple(z) if z else None)] += 1

    def disc(d):
        return "C", d, d

    edge = d.get("rules", {}).get("edge_um", 300)
    check(type(edge) is int and 300 <= edge <= 5000 and 2 * edge < min(x, y), "edge_um")
    rule = "npth_clearance_um"
    gap_npth = d.get("rules", {}).get(rule, 250)
    check(type(gap_npth) is int and 250 <= gap_npth <= 5000
          and (rule in d.get("rules", {})) == (rule in tech)
          and type(tech.get(rule, 250)) is int and tech.get(rule, 250) == gap_npth, rule)
    for layer, k in d["planes"].items():
        mark(int(layer), (x / 2, y / 2), ("R", x - 2 * edge, y - 2 * edge))
        for at, t in holes_np:
            mark(int(layer), at, disc(t + 2 * gap_npth), neg=True)
    for net, layer, p, cu, mask, paste, ball in padmap(
        d, lib, synthetic_array=synthetic_array
    ):
        endpoints.append((net, layer, p))
        balls += ball
        mark(layer, p, cu)
        mark("Mask" + str(layer), p, mask)
        for at, ap in paste:
            mark("Paste" + str(layer), at, ap)
    # Plated leads and copper-filled thermal holes are owned by components.
    # Reconstruct them from local pad data, independently of the CAM table.
    fixed = []
    for part in d["parts"]:
        pkg=part.get("package") or lib[part["mpn"]]
        face=n if part.get("bottom") else 1
        for label,_,role,(u,v),group in pkg["sites"]:
            if role=="missing":
                continue
            land=pkg["lands"][group]
            def aperture(dims,part=part):
                return ("R",*(dims[::-1] if part.get("rot",0)%180 else dims))
            extra=[m-c for m,c in zip(land["mask"],land["size"])]
            for dx,dy,w,h in land.get("extra_copper_um",[]):
                coord=trans(part,u+dx,v+dy)
                mark(face,coord,aperture([w,h]))
                mark("Mask"+str(face),coord,aperture([w+extra[0],h+extra[1]]))
            for dx,dy,w,h in land.get("paste_windows_um",[]):
                mark("Paste"+str(face),trans(part,u+dx,v+dy),aperture([w,h]))
            a=pkg["lands"][group]
            lead=a.get("pth_um")
            holes_in_land=a.get("vip_um",[])
            if lead:
                check(not holes_in_land and a["paste_offsets"]==[] and not a["rect"],"PTH lead type")
                check(lead[0]==lead[1]+2*lead[2],"PTH plating")
                holes_in_land=[[0,0,lead[0],lead[1],a["size"][0]]]
            net=part["bind"].get(label,"")
            for dx,dy,tool,finished,diameter in holes_in_land:
                pt=trans(part,u+dx,v+dy)
                gap=max(d["gap"],d.get("rules",{}).get("clearance",{}).get(net,0))
                anti=max(diameter+2*gap,tool+2*tech["policy"]["hole_gap"])
                diam = finished if basis == "finished" or (lead and basis == "finished_leads") else tool
                expect[("PTH",1,n,*pt,diam)]+=1
                if lead:
                    mark("Mask"+str(n+1-face),pt,disc(a["mask"][0]))
                for l in range(1,n+1):
                    if l!=face:
                        mark(l,pt,disc(diameter))
                    if d["planes"].get(str(l),net)!=net:
                        mark(l,pt,disc(anti),neg=True)
                hole=dict(at=list(pt),first=1,last=n,tool=tool,finished=finished,
                          plate=(tool-finished)//2,land=diameter,anti=anti,drill="through",
                          filled=not lead,capped=not lead,vip=not lead,nfp=[],backdrill=None)
                fixed.append((part["id"]+"."+label,hole))
    contacts = {}
    rules=d.get("rules",{})
    via_window = rules.get("through_opening_um")
    if "through_opening_um" in rules:
        check(
            type(via_window) is int and via_window > 0 and via_window % 2 == 0
            and tech.get("mechanical_finish", {}).get("routed_through") == "open_both_sides",
            "through finish",
        )
    pairs={pair["nets"][0]:pair["nets"] for pair in d.get("coupled",[])}
    widths=dict(rules.get("width_um",{}))
    for name,width in rules.get("pair_width_um",{}).items():
        check(name in pairs and width >= d["line"] and width % 2 == 0, "pair width")
        for net in pairs[name]:
            check(net not in widths, "conflicting width")
            widths[net]=width
    for r in routes:
        width=widths.get(r["net"],d["line"])
        for i,(a,z,layer) in enumerate(r["lines"]):
            mark(layer,a,disc(r.get("width_um",{}).get(str(i),width)),z)
        if r["probe"]:
            at, layer = r["probe"]
            contacts[r["net"]] = r["probe"]
            endpoints.append((r["net"], layer, at))
            mark(layer, at, disc(500))
            opening=rules.get("probe_opening_um",560)
            check(opening in (560,580,600),"probe mask opening")
            mark("Mask" + str(layer), at, disc(opening))
        for v in r["vias"]:
            kind = {"through": "PTH", "laser": "LASER", "buried": "CORE"}[v["drill"]]
            file_size = v["finished" if basis == "finished" else "tool"]
            expect[(kind, v["first"], v["last"], *v["at"], file_size)] += 1
            if via_window is not None:
                check(
                    kind == "PTH" and (v["first"], v["last"]) == (1, n)
                    and v["tool"] <= via_window <= v["land"]
                    and [v["tool"], v["finished"], v["land"]] == d["through_um"]
                    and not any(v[k] for k in ("filled", "capped", "vip", "backdrill", "nfp")),
                    "open routed via",
                )
                for face in (1, n):
                    mark("Mask" + str(face), v["at"], disc(via_window))
            for layer in range(v["first"], v["last"] + 1):
                mark(layer, v["at"], disc(v["land"]))
                if d["planes"].get(str(layer), r["net"]) != r["net"]:
                    mark(layer, v["at"], disc(v["anti"]), neg=True)
    check(contacts == tech["fixture"] and set(contacts) == set(d["probes"]), "fixture")
    check(holes == expect, "drill/span mismatch")
    check(
        [v for r in routes for v in r["vias"]]
        == [z["hole"] for z in tech["drill_table"] if "component_terminal" not in z],
        "process drill",
    )
    actual=[(row["component_terminal"],row["hole"]) for row in tech["drill_table"] if "component_terminal" in row]
    check(actual==fixed,"component drill declaration")
    for row in tech["drill_table"]:
        if "component_terminal" in row:
            check(row["assembly"]==("filled_capped" if row["hole"]["vip"] else "lead"),"hole finish")
        elif via_window is not None:
            check(row.get("finish") == "open_both_sides"
                  and row.get("mask_opening_um") == via_window, "via drill finish")
    idx = {}
    count = 0
    for layer in list(range(1, n + 1)) + [
        name + str(i) for name in ["Mask", "Paste"] for i in (1, n)
    ]:
        cmds = list(
            parse_gerber(
                path / (f"L{layer}.gbr" if isinstance(layer, int) else layer + ".gbr")
            )
        )
        check(Counter(cmds) == flashes[layer], "artwork " + str(layer))
        if not isinstance(layer, int):
            continue
        copper = union_all([])
        batch = []
        prev = False
        for cmd in cmds:
            if cmd[0] != prev:
                region = union_all(batch)
                copper = copper.difference(region) if prev else copper.union(region)
                batch = []
                prev = cmd[0]
            batch.append(geometry(cmd))
        check(not prev, "polarity")
        polys = get_parts(copper.union(union_all(batch)))
        idx[layer] = STRtree(polys), count
        count += len(polys)

    def hit(layer, at):
        tree, base = idx[layer]
        indices = tree.query(Point(at), predicate="intersects")
        check(len(indices) == 1, "missing copper")
        return base + int(indices[0])

    graph = [set() for _ in range(count)]
    for kind, a, b, c, e, t in holes:
        if kind == "NPTH":
            for layer in idx:
                check(
                    len(
                        idx[layer][0].query(
                            Point(c, e).buffer(t / 2), predicate="intersects"
                        )
                    )
                    == 0,
                    "NPTH copper",
                )
            continue
        chain = [hit(layer, (c, e)) for layer in range(a, b + 1)]
        for i, j in zip(chain, chain[1:]):
            graph[i].add(j)
            graph[j].add(i)
    labels = {}
    seen = {}
    for k, layer, p in endpoints:
        todo = [hit(layer, p)]
        found = set(todo)
        while todo:
            nxt = graph[todo.pop()] - found
            todo.extend(nxt)
            found |= nxt
        root = min(found)
        check(seen.setdefault(k, root) == root, "open " + k)
        for node in found:
            check(labels.setdefault(node, k) == k, "short " + k)
    check(len(labels) == count, "orphan copper")
    return dict(
        status="consistent",
        balls=balls,
        pads_and_probes=len(endpoints),
        nets=len([k for k in seen if not k.startswith("!")]),
        islands=count,
        holes=sum(holes.values()),
        files=len(digests),
        measured=False,
        qualified=False,
    )
