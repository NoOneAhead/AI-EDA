"""Independent, read-only CAM verifier for the AI-EDA 0.11 subset. Requires Shapely 2.1.
No engine calls. Do not run with -O. Optionally pin an externally held board digest.
"""

from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import csv
import json
import re
import sys
import shapely as geo
from shapely.geometry import Point, LineString, Polygon, box

if not __debug__:
    raise RuntimeError("assertions required")


def mm(s):
    x = Decimal(s) * 1000
    assert x == int(x)
    return int(x)


def gerber(path, expected):
    data = iter(path.read_text("ascii").splitlines())
    assert next(data).startswith("G04 ")
    assert next(data) == f"%TF.FileFunction,{expected}*%"
    assert (
        next(data)
        == "%TF.FilePolarity,"
        + ("Negative" if "Soldermask" in expected else "Positive")
        + "*%"
    )
    assert [next(data) for i in range(3)] == ["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%"]
    apertures = {}
    for line in data:
        if line == "G01*":
            break
        idx, kind, w, h = re.fullmatch(
            r"%ADD(\d+)(C|R),([\d.]+)(?:X([\d.]+))?\*%", line
        ).groups()
        assert idx not in apertures and bool(h) == (kind == "R")
        apertures[idx] = kind, mm(w), mm(h or w)

    def cmd():
        x, y, d = re.fullmatch(r"X(-?\d+)Y(-?\d+)D0([123])\*", next(data)).groups()
        assert int(x) % 1000 == int(y) % 1000 == 0
        return (int(x) // 1000, int(y) // 1000), int(d)

    out = []
    for line in data:
        if line == "M02*":
            assert not list(data)
            return out
        shape, w, h = apertures[re.fullmatch(r"D(\d+)\*", line)[1]]
        a, d = cmd()
        z = a
        if d == 2:
            assert shape == "C"
            shape = "L"
            z, d = cmd()
            assert d == 1 and a != z
        else:
            assert d == 3
        out.append((shape, *a, *z, w, h))
    raise ValueError("truncated image")


def nc(path):
    data = iter(path.read_text("ascii").splitlines())
    assert next(data) == "M48"
    assert next(data) == (
        ";TYPE=PLATED" if path.name.startswith("PTH") else ";TYPE=NON_PLATED"
    )
    assert next(data) == "METRIC"
    tools = {}
    for line in data:
        if line == "%":
            break
        code, d = re.fullmatch(r"(T\d+)C([\d.]+)", line).groups()
        assert code not in tools
        tools[code] = mm(d)
    assert next(data) == "G05"
    out = []

    def xy(s):
        return tuple(map(mm, re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", s).groups()))

    for line in data:
        if line == "M30":
            assert not list(data)
            return out
        if line.startswith("T"):
            w = tools[line]
        elif line.startswith("G00"):
            assert next(data) == "M15"
            end = next(data)
            assert end.startswith("G01") and next(data) == "M16"
            out.append(("L", *xy(line[3:]), *xy(end[3:]), w, w))
        else:
            at = xy(line)
            out.append(("C", *at, *at, w, w))
    raise ValueError("truncated drill")


def rot(x, y, angle):
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle]


def transform(x, y, u):
    a, b = rot(x, y, u["rotation"])
    return a + u["delta"][0], b + u["delta"][1]


def inverse(row, u):
    k, x, y, a, b, w, h = row
    angle = u["rotation"]

    def back(x, y):
        return rot(x - u["delta"][0], y - u["delta"][1], -angle % 360)

    if angle % 180:
        w, h = h, w
    return (k, *back(x, y), *back(a, b), w, h)


def core(row):
    k, x, y, a, b, w, h = row
    if k == "R":
        return box(x - w / 2, y - h / 2, x + w / 2, y + h / 2), 0
    return (LineString([(x, y), (a, b)]) if k == "L" else Point(x, y)), w / 2


def touch(objects):
    if not objects:
        return
    shapes, radii = zip(*(core(x) for x in objects))
    tree = geo.STRtree(shapes)
    pairs = tree.query(
        shapes, predicate="dwithin", distance=[r + max(radii) for r in radii]
    )
    i, j = pairs[:, pairs[0] < pairs[1]]
    dist = geo.distance(tree.geometries[i], tree.geometries[j])
    for x, y, d in zip(i, j, dist):
        if d <= radii[x] + radii[y] + 1e-7:
            yield x, y


def electrical(layers, meta, pins):
    # Derive connectivity from the decoded shapes, no net edges from the router.
    roots = {}

    def root(a):
        while a != roots.setdefault(a, a):
            roots[a] = roots[roots[a]]
            a = roots[a]
        return a

    def join(a, b):
        roots[root(a)] = root(b)

    plated = {(u, row[0]) for u, row in meta.get("PTH.drl", [])}
    lands = defaultdict(set)
    terminals = defaultdict(set)
    counts = 0
    for layer in layers:
        pairs = meta[layer]
        for i, j in touch([x[3:] for u, x in pairs]):
            u, x = pairs[i]
            v, y = pairs[j]
            assert u == v and x[1] and x[1] == y[1], (
                "short",
                layer,
                u,
                x[:3],
                v,
                y[:3],
            )
            join((layer, i), (layer, j))
            counts += 1
        for i, (u, row) in enumerate(pairs):
            if (u, row[0]) in plated:
                lands[u, row[0]].add(layer)
                join((u, row[0]), (layer, i))
            if row[2] == "pad":
                terminals[u, row[1]].add((layer, i))
    assert all(len(lands[k]) == len(layers) for k in plated)
    for key, group in terminals.items():
        assert len(set(map(root, group))) == 1, ("open", key)
    assert len({net for u, net in terminals}) == len({p["net"] for p in pins})
    return dict(contact_edges=counts, verified_nets=len(terminals), barrels=len(plated))


def board_check(ir, base, pins, layers, routes):
    # Rebuild unrotated component lands, drill classification, route widths, fills and planes.
    parts = {x["id"]: x for x in ir["parts"]}
    spec = ir["mechanical"] or {}
    settings = ir["parameters"]
    mask = {
        (layer, x[0]): x for layer, rows in base.items() for x in rows if x[2] == "mask"
    }
    paste = defaultdict(list)
    for file, rows in base.items():
        for x in rows:
            if x[2] == "paste":
                paste[file, x[0]].append(x)
    expected = defaultdict(list)
    for p in pins:
        pin = p["id"]
        part = parts[pin.split(".")[0]]
        x, y = p["offset"]
        top = part["face"] == 1
        ang = part["rotation"]
        u, v = rot(x if top else -x, y, ang)
        a, b = part["at"][0] + u, part["at"][1] + v
        w, h = map(abs, rot(*p["size"], ang))
        if p["bore"]:
            d = p["bore"]
            expected["PTH.drl"].append(
                (pin, p["net"], "pin_hole", "C", a, b, a, b, d, d)
            )
        for layer in layers if p["bore"] else [layers[0 if top else -1]]:
            side = layer[0]
            expected[layer].append(
                (pin, p["net"], "pad", "C" if p["round"] else "R", a, b, a, b, w, h)
            )
            if side not in "FB":
                continue
            rule = settings.get("mask", {}).get(pin, {})
            e = rule.get("expand", settings.get("mask_um", 50))
            ox, oy = rule.get("offset", [0, 0])
            assert mask[side + "_Mask.gbr", pin][4:] == [
                a + ox,
                b + oy,
                a + ox,
                b + oy,
                *rule.get("size", [w + 2 * e, h + 2 * e]),
            ]
            win = paste[side + "_Paste.gbr", pin]
            st = settings.get("paste", {}).get(pin, {})
            omit = p["round"] or p["bore"] or part["dnp"] or st.get("exclude")
            assert bool(win) != bool(omit), (pin, win)
            if win:
                count = int(len(win) ** 0.5)
                assert count * count == len(win) and count == st.get("windows", count)
                scale = (
                    st.get("area_ppm", settings.get("paste_ppm", 1000000)) / 1e6
                ) ** 0.5
                web = st.get("web", 200)
                dx, dy = st.get("offset", [0, 0])
                sw, sh = [
                    2 * int((size - (count - 1) * web) * scale / count / 2)
                    for size in (w, h)
                ]
                coords = [
                    (
                        a + dx + (2 * i + 1 - count) * (sw + web) // 2,
                        b + dy + (2 * j + 1 - count) * (sh + web) // 2,
                        sw,
                        sh,
                    )
                    for i in range(count)
                    for j in range(count)
                ]
                assert sorted(coords) == sorted((r[4], r[5], r[8], r[9]) for r in win)
    for h in spec.get("holes", []):
        a = h["at"]
        z = h.get("end", a)
        d = h["diameter"]
        expected[h["type"] + ("_Slots" if a != z else "") + ".drl"].append(
            (h["id"], "", "mechanical", "C" if a == z else "L", *a, *z, d, d)
        )
    for file in set(base) | set(expected):
        assert sorted(expected[file]) == sorted(
            tuple(r)
            for r in base.get(file, [])
            if r[2] in {"pin_hole", "pad", "mechanical"}
        ), ("land mismatch", file)
    shape = lambda file, role: Counter(
        (r[1], *r[4:]) for r in base.get(file, []) if r[2] == role
    )
    for l, layer in enumerate(layers, 1):
        traces = Counter(
            (net, *seg[:4], w, w)
            for net, path in routes["routes"].items()
            for seg, w in zip(path["segments"], path["widths_um"], strict=True)
            if seg[4] == l
        )
        assert traces == shape(layer, "trace")
        zones = Counter(
            (
                z["net"],
                (x + a) // 2,
                (y + b) // 2,
                (x + a) // 2,
                (y + b) // 2,
                a - x,
                b - y,
            )
            for z in routes["zones"]
            if z["layer"] == l
            for x, y, a, b in z["rects"]
        )
        assert zones == shape(layer, "zone")
        pour = routes.get("pour", {})
        assert Counter(
            (pour["net"], *x, pour["width_um"], pour["width_um"])
            for x in pour.get("strokes", [])
            if pour["layer"] == l
        ) == shape(layer, "fill")
    assert Counter(
        (net, *pos) for net, path in routes["routes"].items() for pos in path["vias"]
    ) == Counter(
        (x[1], x[4], x[5]) for x in base.get("PTH.drl", []) if x[2] == "via_hole"
    )
    loops = defaultdict(list)
    for row in base["Edge_Cuts.gbr"]:
        loops[row[0]].append(tuple(row[4:8]))
    polys = []
    for path in loops.values():
        assert all(x[2:] == y[:2] for x, y in zip(path, path[1:] + path[:1]))
        polys.append(Polygon([x[:2] for x in path]))
    domain = Polygon(polys[0].exterior, [x.exterior for x in polys[1:]])
    assert domain.is_valid and domain.area > 0
    for l in layers:
        # A routed layer may be physically empty. Its Gerber is still
        # mandatory and every decoded primitive must be consumed below.
        for r in base.get(l, []):
            g, rad = core(r[3:])
            assert domain.covers(g) and domain.boundary.distance(g) >= rad - 1e-5, (
                "outside",
                r,
            )
    return parts


def verify(folder, pinned=None):
    root = Path(folder)
    load = lambda f: json.loads((root / f).read_bytes())
    manifest = load("manifest.json")
    assert {p.name for p in root.iterdir()} == set(manifest["sha256"]) | {
        "manifest.json"
    }
    for f, digest in manifest["sha256"].items():
        assert sha256((root / f).read_bytes()).hexdigest() == digest, f
    assert manifest["board"] == manifest["sha256"]["source.board"]
    if pinned:
        assert pinned == manifest["board"]
    ir, stack, panel = map(load, ["ir.json", "stack.json", "panel.json"])
    pins = load("pins.json")
    base = ir["base"]
    n = len(stack["layers"])
    layers = ["F_Cu.gbr"] + [f"In{i}_Cu.gbr" for i in range(1, n - 1)] + ["B_Cu.gbr"]
    funcs = {
        k: f"Copper,L{i},{('Top' if i == 1 else 'Bot' if i == n else 'Inr')}"
        for i, k in enumerate(layers, 1)
    }
    funcs["Edge_Cuts.gbr"] = "Profile,NP"
    for side, label in (("F", "Top"), ("B", "Bot")):
        for name, attr in (
            ("Mask", "Soldermask"),
            ("Silk", "Legend"),
            ("Paste", "Paste"),
        ):
            funcs[side + "_" + name + ".gbr"] = attr + "," + label
    if panel["method"] != "single":
        funcs["Unit_Outlines.gbr"] = "Other,UnitOutlines"
    if panel["method"] == "vcut":
        funcs["VScore.gbr"] = "Other,VScore"
    assert funcs == {
        a["Path"]: a["FileFunction"] for a in load("job.gbrjob")["FilesAttributes"]
    }
    drills = {
        k
        for k in set(base) | set(ir["frame"]) | {"NPTH.drl", "PTH.drl"}
        if k.endswith(".drl")
    }
    actual = {k: gerber(root / k, v) for k, v in funcs.items()}
    actual.update({f: nc(root / f) for f in drills})
    assert set(actual) == {
        f.name for f in root.iterdir() if f.suffix in {".drl", ".gbr"}
    }
    assert Counter((k, row[-1]) for k in drills for row in actual[k]) == Counter(
        {(t["file"], t["finished"]): t["count"] for t in load("tools.json")}
    )
    parts = board_check(ir, base, pins, layers, load("routes.json"))
    units = panel.get("instances", [dict(id="", rotation=0, delta=[0, 0])])
    assert len(units) == len(set(x["id"] for x in units)) == panel["count"]
    assert panel["production"] == panel["count"] * panel["panels"]
    # The NC exporter groups by tool. Parse independently and consume by geometry.
    remaining = {f: Counter(actual[f]) for f in drills}
    index = Counter()
    meta = defaultdict(list)

    def consume(file, x, u):
        if file in drills:
            k, a, b, c, d, w, h = x[3:]
            if u["rotation"] % 180:
                w, h = h, w
            row = k, *transform(a, b, u), *transform(c, d, u), w, h
            remaining[file][row] -= 1
            assert remaining[file][row] >= 0, (file, row)
        else:
            row = actual[file][index[file]]
        assert inverse(row, u) == tuple(x[3:]), (file, index[file], row, x, u)
        meta[file].append((u["id"], x[:3] + list(row)))
        index[file] += 1

    positions = set()
    for u in units:
        a = transform(0, 0, u)
        z = transform(*ir["size"], u)
        coord = min(a[0], z[0]), min(a[1], z[1])
        assert coord not in positions
        positions.add(coord)
        for file, rows in base.items():
            for x in rows:
                consume(
                    "Unit_Outlines.gbr"
                    if u["id"] and x[2] == "edge" and x[0] == "outline/0"
                    else file,
                    x,
                    u,
                )
    if units[0]["id"]:
        gap = panel["gap"]
        w, h = map(abs, rot(*ir["size"], units[0]["rotation"]))
        assert positions == {
            (panel["rail"] + gap + i * (w + gap), panel["rail"] + gap + j * (h + gap))
            for i in range(panel["cols"])
            for j in range(panel["rows"])
        }
    for file, rows in ir["frame"].items():
        for x in rows:
            consume(file, x, dict(id="frame", rotation=0, delta=[0, 0]))
    assert all(len(rows) == index[f] for f, rows in actual.items())
    result = electrical(layers, meta, pins)

    def csvrows(file):
        with (root / file).open(encoding="utf8", newline="") as stream:
            return list(csv.DictReader(stream))

    expected = []
    fixture = []
    contacts = load("dft.json")["points"]
    for u in units:
        for p in parts.values():
            if p["dnp"] or p["mount"] == "probe":
                continue
            a, b = transform(*p["at"], u)
            rot1 = (u["rotation"] + p["rotation"]) % 360
            if p["face"] != 1 and ir["parameters"].get("coordinates") == "component":
                a = panel["size"][0] - a
                rot1 = -rot1 % 360
            expected.append(
                (
                    u["id"],
                    p["id"],
                    "F" if p["face"] == 1 else "B",
                    a,
                    b,
                    rot1,
                    p["mount"],
                    p["part"] or "",
                    p["package"],
                )
            )
        for t in contacts:
            side = "F" if t["face"] == 1 else "B"
            assert any(
                x[0] == t["pin"] and x[1] == t["net"] and x[4:6] == t["at"]
                for x in base[side + "_Cu.gbr"]
            )
            fixture.append(
                (
                    u["id"],
                    t["pin"],
                    t["net"],
                    side,
                    *transform(*t["at"], u),
                    t["diameter"],
                    t["role"],
                )
            )
    for file, kind in [("assembly", None), ("placement", "SMT"), ("tht", "THT")]:
        assert sorted(
            (
                r["unit"],
                r["ref"],
                r["side"],
                int(r["x_um"]),
                int(r["y_um"]),
                int(r["rotation_deg"]),
                r["mount"],
                r["mpn"],
                r["package"],
            )
            for r in csvrows(file + ".csv")
        ) == sorted(t for t in expected if not kind or t[6] == kind), file
    assert sorted(
        (
            r["unit"],
            r["pin"],
            r["net"],
            r["side"],
            int(r["x_um"]),
            int(r["y_um"]),
            int(r["diameter_um"]),
            r["role"],
        )
        for r in csvrows("fixture.csv")
    ) == sorted(fixture)
    assert {x["mpn"]: int(x["production_demand"]) for x in csvrows("purchase.csv")} == {
        k: v * panel["panels"]
        for k, v in Counter(t[7] or "UNRESOLVED/" + t[1] for t in expected).items()
    }
    assert load("cost.json")["production"] == panel["production"]
    return dict(
        result,
        unit_count=len(units),
        layers=n,
        placements=len(expected),
        probes=len(fixture),
        drills=sum(len(actual[f]) for f in drills),
        primitives=sum(index.values()),
        board=manifest["board"],
        cam_verified=True,
        scope="decoded 0.11 subset, nominal connectivity; no fabrication approval",
    )


if __name__ == "__main__":
    print(json.dumps(verify(*sys.argv[1:])))
