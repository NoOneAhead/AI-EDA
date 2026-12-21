"""Offline engineering delivery audit. Run from repository root, never with -O."""

import argparse
import csv
import hashlib
import json
import re
import sys
import traceback
import xml.etree.ElementTree as ET
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path("experiments").resolve()))
LIB = Path("library")
ENGINES = {
    "usb_uart": "usb_parts",
    "bga_controller": "bga",
    "can485_design": "can485",
    "analog_capture": "analog",
    "precision_adc": "precision",
}
UNKNOWN = [
    "No manufacturing, measured hardware, acquisition, or fitted component evidence.",
    "Local library digest and provenance only. No fresh vendor document audit or rating guarantee.",
]


class AuditError(Exception):
    def __init__(self, code, location, status="FAIL"):
        super().__init__(code, location)
        self.code, self.location, self.status = code, str(location), status


def require(ok, code, location, status="FAIL"):
    if not ok:
        raise AuditError(code, location, status)


def match(actual, expected, code, loc):
    if actual != expected:
        if isinstance(actual, (set, dict)) and isinstance(expected, (set, dict)):
            diff = set(actual) ^ set(expected)
            if not diff and isinstance(actual, dict) and isinstance(expected, dict):
                diff = {k for k in actual if actual[k] != expected[k]}
            loc = f"{loc} {sorted(map(str, diff))[:6]}"
        raise AuditError(code, loc)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE", key)
        result[key] = value
    return result


def read(path):
    def reject(s):
        raise AuditError("NONFINITE", s)

    return json.loads(
        path.read_bytes(), object_pairs_hook=unique, parse_constant=reject
    )


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified(path):
    match(
        digest(path),
        path.with_suffix(".sha256").read_text().strip(),
        "LIBRARY_DIGEST",
        path,
    )
    return read(path)


def rows(path, head):
    with path.open(newline="", encoding="utf-8-sig") as f:
        table = csv.reader(f, strict=True)
        match(next(table, []), head.split(","), "CSV_HEADER", path.name)

        def pairs():
            for n, row in enumerate(table, 2):
                require(
                    len(row) == len(head.split(","))
                    and all(v.strip() == v and v for v in row),
                    "CSV_ROW",
                    f"{path.name}:{n}",
                )
                yield row[0], row[1:]

        return unique(pairs())


def mm(s):
    v = Decimal(str(s).removesuffix("mm")) * 1000
    require(v.is_finite() and v == int(v), "UNITS", s)
    return int(v)


def turn(x, y, deg):
    require(type(deg) is int and deg in (0, 90, 180, 270), "ROTATION", deg)
    for _ in range(deg // 90):
        x, y = -y, x
    return x, y


def absolute(place, xy, wh):
    x, y = xy
    a = place["angle"]
    dx, dy = turn(-x if place["face"] == "B" else x, y, a)
    return [place["at_um"][0] + dx, place["at_um"][1] + dy], (
        wh[::-1] if a % 180 else wh
    )


def partition(nets, nc, alias=None):
    def resolve(x):
        require(isinstance(x, str) and x.count(".") == 1, "PIN", x)
        if alias is not None:
            require(x in alias, "BAD_ALIAS", x)
            return alias[x]
        return x

    require(
        type(nets) is dict and bool(nets) and type(nc) is list, "SCHEMATIC", "netlist"
    )
    for name, terms in nets.items():
        require(
            bool(re.fullmatch("[a-zA-Z][a-zA-Z0-9_]*", name))
            and name != "NC"
            and type(terms) is list
            and len(terms) >= 2,
            "NET",
            name,
        )
    return unique(
        [(resolve(x), net) for net, terms in nets.items() for x in terms]
        + [(resolve(x), None) for x in nc]
    )


def terminal(part, slot, label, fn, role, xy, wh, net, **extra):
    at, size = absolute(part["placement"], xy, wh)
    part["pins"][slot] = dict(
        label=label,
        function=fn,
        role=role,
        local_um=xy,
        at_um=at,
        size_um=size,
        net=net,
        **extra,
    )


def board_contract(out, size, layers):
    if out.get("request") is not None:
        req = out["request"]
        match(size, list(map(mm, req["size_mm"])), "BOARD_SIZE", "request")
        match(layers, req["layers"], "BOARD_LAYERS", "request")
    out["board"] = {"size_um": size, "layers": layers}


def evidence(out, key, path, source, scope=None, **details):
    require(source and "https://" in str(source), "SOURCE", key)
    out["evidence"][key] = dict(
        file=path.as_posix(), sha256=digest(path), source=source, scope=scope, **details
    )


def manifest(cam, doc, legacy):
    require(cam.is_dir() and not cam.is_symlink(), "CAM_DIRECTORY", cam.name)
    files = list(cam.iterdir())
    require(
        all(f.is_file() and not f.is_symlink() for f in files), "CAM_TREE", cam.name
    )
    path = cam / "manifest.json"
    data = read(path)
    listed = data["sha256"] if legacy else data
    match(
        {f.name: digest(f) for f in files if f != path},
        listed,
        "FILE_SET",
        "manifest.json",
    )
    if not legacy:
        match(
            doc["artifact"]["manifest_sha256"],
            digest(path),
            "MANIFEST_DIGEST",
            "review.json",
        )
    return data


def footprint(raw):
    """Regenerate local pad envelopes from the source geometry, independently of CAM."""
    m = re.fullmatch(r"(\w+)\(([^)]+)\)( reverse)?", raw)
    require(m is not None, "GEOMETRY", raw, "UNSUPPORTED")
    kind, args, reverse = m.groups()
    args = [mm(v) if v.endswith("mm") else int(v) for v in args.split(",")]

    def half(v):
        require(v % 2 == 0, "HALF_MICRON", raw, "UNSUPPORTED")
        return v // 2

    if kind == "chip":
        pitch, w, h, _, _ = args
        return [
            (s * half(pitch), 0, w, h, 0) for s in ((1, -1) if reverse else (-1, 1))
        ]
    require(not reverse, "MIRROR", raw, "UNSUPPORTED")
    if kind == "header":
        nr, nc, pitch, d, hole = args[:5]
        return [
            (half((2 * c + 1 - nc) * pitch), half((nr - 1 - 2 * r) * pitch), d, d, hole)
            for c in range(nc)
            for r in range(nr)
        ]
    if (kind == "soic" and args[0] % 2 == 0) or (kind == "sot" and args[0] == 6):
        n, pitch, span, w, h = args
        return [
            (side * half(span), side * half((2 * i + 1 - n // 2) * pitch), w, h, 0)
            for side in (-1, 1) for i in range(n // 2)
        ]
    if kind == "sot" and args[0] == 3:
        # The double-lead side straddles the origin. Pad 3 is centred
        # on the opposite side. Pitch is the distance between 1 and 2.
        require(len(args) == 5 and min(args) > 0, "GEOMETRY", raw, "UNSUPPORTED")
        _, pitch, span, w, h = args
        x, y = half(span), half(pitch)
        require(span > w and pitch > h, "GEOMETRY", raw, "UNSUPPORTED")
        return [(-x, y, w, h, 0), (-x, -y, w, h, 0), (x, 0, w, h, 0)]
    if kind == "sot" and args[0] == 5:
        _, pitch, span, w, h = args
        return [
            (sx * half(span), sy * pitch, w, h, 0)
            for sx, sy in [(-1, 1), (-1, 0), (-1, -1), (1, -1), (1, 1)]
        ]
    if kind == "lqfp" and args[0] % 4 == 0:
        n, pitch, span, w, h = args
        return [
            (
                *turn(-half(span), half((n // 4 - 1 - 2 * k) * pitch), s * 90),
                *((w, h) if s % 2 == 0 else (h, w)),
                0,
            )
            for s in range(4)
            for k in range(n // 4)
        ]
    raise AuditError("GEOMETRY", raw, "UNSUPPORTED")


def svg_parts(path):
    raw = path.read_bytes()
    require(b"<!DOCTYPE" not in raw and b"<!ENTITY" not in raw, "SVG_XML", path.name)
    tree = ET.fromstring(raw)
    ns = "{http://www.w3.org/2000/svg}"

    def collect():
        for g in tree.findall(ns + "g"):
            head, sub = g.findall(ns + "text")
            ref, mpn = head.text.split()
            labels = g.findall(f"{ns}g/{ns}text")
            require(len(labels) > 0 and len(labels) % 2 == 0, "SVG_LABEL", ref)
            pins = []
            for name, line in zip(labels[::2], labels[1::2], strict=True):
                if name.get("class") == "net":
                    name, line = line, name
                tokens = name.text.split()
                require(
                    name.get("class") is None and len(tokens) in (1, 2),
                    "SVG_FORMAT",
                    ref,
                )
                if not tokens[0].isdigit():
                    tokens.reverse()
                slot, fn = tokens[0], tokens[-1] if len(tokens) == 2 else None
                match(line.get("class"), "net", "SVG_LABEL", ref)
                pins.append((slot, (fn, None if line.text == "NC" else line.text)))
            yield ref, (mpn, sub.text, unique(pins))

    return unique(collect())


def legacy_stack(cam, lines, board, bom, nets):
    """Cross-check layer definitions, routing constraints and conflicts."""
    path = cam / "stackup.json"
    data = read(path)
    match(data["unit"], "um", "STACK_UNIT", path.name)
    n = board["layers"]
    assignments = unique(
        (int(i), (role, net or None, int(reference) if reference else None))
        for i, role, net, reference in lines(
            r"layer L(\d+) (\w+)(?: net=(\w+)| ref=L(\d+))?"
        )
    )
    match(set(assignments), set(range(1, n + 1)), "STACK_LAYER", path.name)
    dielectric = unique(
        (int(i), dict(thickness=mm(t), er=float(er)))
        for i, t, er in lines(r"dielectric L(\d+) thickness=(\S+) er=([\d.]+)")
    )
    match(set(dielectric), set(range(1, n)), "STACK_DIELECTRIC", path.name)
    match(len(data["layers"]), n, "STACK_LAYER", path.name)
    z = 0
    for i, layer in enumerate(data["layers"], 1):
        match(
            (layer["id"], layer["z"], layer["below"]),
            (i, z, dielectric.get(i)),
            "LAYER_ORDER",
            i,
        )
        match(
            (layer["role"], layer["net"], layer["ref"]),
            assignments[i],
            "LAYER_USAGE",
            i,
        )
        require(layer["copper"] > 0, "COPPER", i)
        z += layer["copper"] + dielectric.get(i, {}).get("thickness", 0)
    match((data["height"], data["via"]["barrel"]), (z, z), "STACK_DEPTH", path.name)
    match(
        (data["via"]["diameter"], data["via"]["drill"]),
        (600, 300),
        "STACK_DRILL",
        path.name,
    )
    board["stackup"] = data
    erc = read(cam / "erc.json")
    match(erc["devices"], bom, "ERC_BOM", "erc.json")
    drc = read(cam / "drc.json")
    match((drc["layers"], drc["nets"]), (n, len(nets)), "DRC_SIZE", "drc.json")
    for kind, obj, problems in [
        ("DRC", drc, drc["violations"]),
        ("ERC", erc, erc["issues"]),
    ]:
        require(obj["status"] == "pass" and not problems, "DECLARED_CONFLICT", kind)
    return erc["pins"]


def legacy(doc, cam, files, out):
    data = doc["design"]["design"]
    trace = data["trace"]
    path = cam / "source.board"
    source = path.read_text(encoding="utf8")
    match(source, data["text"], "SOURCE_TEXT", "review.json")
    for sha in (doc["design"]["sha256"], doc["artifact"]["source"]):
        match(sha, digest(path), "SOURCE_DIGEST", "source.board")

    def lines(rx):
        return re.findall("^" + rx + "$", source, re.MULTILINE)

    def one(rx):
        values = lines(rx)
        require(len(values) == 1, "DSL", rx, "UNSUPPORTED")
        return values[0]

    width, height, layers = one(
        r"board \w+ = rect\(([\d.]+mm),([\d.]+mm)\) \| layers\((\d+)\)"
    )
    size = [mm(width), mm(height)]
    board_contract(out, size, int(layers))
    spec = doc["spec"]["board"]
    match(size, list(map(mm, spec["size"])), "BOARD_SIZE", "spec")
    match(int(layers), spec["layers"], "BOARD_LAYERS", "spec")
    signal, gap, via, drill = map(
        mm, one(r"rules .* width=(\S+) gap=(\S+) .* via=(\S+) drill=(\S+) .*")
    )
    match(
        (signal, gap, drill),
        tuple(mm(spec[k]) for k in ("width", "gap", "drill")),
        "RULE",
        "spec",
    )
    require((via, drill) == (600, 300), "RULE", "via", "UNSUPPORTED")
    out["board"]["rules_um"] = {
        "line": signal,
        "gap": gap,
        "drill": drill,
        "finished": None,
    }
    rail, railgap, names = one(r"class \w+ power width=(\S+) gap=(\S+) = (\S+)")
    require(mm(railgap) == gap, "RULE", "rail gap", "UNSUPPORTED")
    bom = unique(lines(r'(\w+) = device\("([A-Za-z0-9_#()+.-]+)"\) \| auto\([^)]*\)'))
    nets = unique((k, v.split(",")) for k, v in lines(r"net (\w+) = \[([^]]+)\]"))
    nc = one(r"nc = \[([^]]*)\]")
    nc = nc.split(",") if nc else []
    match(
        bom,
        {k: x["mpn"] for k, x in trace["parts"].items()},
        "TRACE_PARTS",
        "review.json",
    )
    match(
        set(nets), set(read(cam / "routes.json")["routes"]), "ROUTE_NETS", "routes.json"
    )
    match(set(files["models"]), set(bom.values()), "MODELS", "manifest.json")
    sales = rows(cam / "bom.csv", "Ref,Footprint,Value,Qty,MPN")
    picks = rows(cam / "placement.csv", "Ref,X_mm,Y_mm,Angle_ccw,Side,Mount")
    svg = svg_parts(cam / "schematic.svg")
    erc = unique(
        (x["pin"], (x["name"], x["role"], x["net"]))
        for x in legacy_stack(cam, lines, out["board"], bom, nets)
    )
    for kind, table in [("BOM", sales), ("PLACEMENT", picks), ("SVG", svg)]:
        match(set(table), set(bom), "REF_SET", kind)
    alias = {}
    cards = {}
    for ref, mpn in bom.items():
        card_path = LIB / (mpn + ".json")
        card = verified(card_path)
        cards[ref] = card
        z = trace["parts"][ref]
        match(z["device"], digest(card_path), "DEVICE_DIGEST", ref)
        match(
            (card["mpn"], card["sources"], card["revision"]),
            (mpn, z["sources"], z["revision"]),
            "DEVICE_TRACE",
            ref,
        )
        match(
            files["models"][mpn],
            dict(revision=z["revision"], sha256=z["device"]),
            "MODEL_REVISION",
            ref,
        )
        model = LIB / "electrical" / card_path.name
        if z["model"] is not None:
            verified(model)
            match(digest(model), z["model"], "ELECTRICAL_MODEL", ref)
        evidence(
            out,
            mpn,
            card_path,
            card["sources"],
            revision=z["revision"],
            manufacturer=card["manufacturer"],
            parameters=card["parameters"],
            model=z["model"],
        )
        match(
            sales[ref],
            [card["package"], card["parameters"].get("value", mpn), "1", mpn],
            "BOM_PART",
            ref,
        )
        match(svg[ref][:2], (sales[ref][1], card["package"]), "SVG_PART", ref)
        for pin in card["pins"]:
            key = f"{ref}.{pin['number']}"
            for label in (str(pin["number"]), pin["name"]):
                token = f"{ref}.{label}"
                match(alias.setdefault(token, key), key, "AMBIGUOUS_ALIAS", token)
    owners = partition(nets, nc, alias)
    match(owners, partition(trace["nets"], nc, alias), "TRACE_NETS", "review.json")
    overrides = unique((alias[t], r) for t, r in lines(r"pin (\S+) = (\S+)"))
    match(set(owners), set(alias.values()), "PIN_SET", "source.board")
    match(set(erc), set(owners), "ERC_SET", "erc.json")
    pads = []
    for ref, card in cards.items():
        x, y, angle, side, mount = picks[ref]
        lands = footprint(card["geometry"])
        match((side, mount), ("Top", "THT" if lands[0][4] else "SMT"), "MOUNT", ref)
        match(
            [x["number"] for x in card["pins"]],
            list(range(1, len(lands) + 1)),
            "FOOTPRINT",
            ref,
        )
        match(
            set(svg[ref][2]), {str(p["number"]) for p in card["pins"]}, "SVG_SET", ref
        )
        place = dict(at_um=[mm(x), mm(y)], angle=int(angle), face="T", mount=mount)
        part = dict(mpn=bom[ref], package=card["package"], placement=place, pins={})
        out["parts"][ref] = part
        for pin, (u, v, w, h, hole) in zip(card["pins"], lands, strict=True):
            slot = str(pin["number"])
            key = f"{ref}.{slot}"
            net = owners[key]
            role = overrides.get(key, pin["role"]).split("(")[0]
            require(pin["role"] != "nc" or net is None, "NC", key)
            match(erc[key], (pin["name"], role, net), "ERC_PIN", key)
            fn, n = svg[ref][2][slot]
            match(n, net, "SVG_NET", key)
            if fn is not None:
                match(fn, pin["name"], "SVG_PIN", key)
            terminal(
                part, slot, slot, pin["name"], role, [u, v], [w, h], net, drill_um=hole
            )
            pad = part["pins"][slot]
            pads.append(
                (*pad["at_um"], *pad["size_um"], hole, bool(hole), net or "~" + key)
            )
    for hdr in trace["headers"].values():
        for pos, net in enumerate(hdr["pins"], 1):
            key = f"{hdr['id']}.{pos}"
            match(owners[key], net, "HEADER", key)
    mux = trace["mux"]
    for iface in mux["selected"]:
        for pin in iface["assignments"].values():
            label = f"{mux['controller']}.{pin['pad']}"
            contact = f"{iface['header']}.{pin['header_pin']}"
            match(
                (owners[contact], erc[label]),
                (pin["net"], (pin["pin"], pin["role"], pin["net"])),
                "MUX_BIND",
                label,
            )
    out["interfaces"] = {
        "headers": trace["headers"],
        "assignments": [t["assignments"] for t in mux["selected"]],
    }
    out["unknown"].extend(
        "Legacy export: " + str(k) for k in files.get("unchecked", [])
    )
    oracle = dict(
        size=tuple(x / 1000 for x in size),
        layers=int(layers),
        pads=pads,
        rail_nets=set(names.split(",")),
        power_width_um=mm(rail),
        signal_and_gap_um=(signal, gap),
    )

    def check():
        from verify_050 import check

        return check(cam, "board", supplied=oracle)

    return check


def signal_role(base, role, net, key):
    if role in ("nc", "unused"):
        require(net is None and (base == "nc") == (role == "nc"), "NC", key)
        require(
            base in ("signal", "gpio", "input", "output", "passive", "io", "nc"),
            "FLOATING",
            key,
        )
        return
    allowed = {
        "power_in": ("power",),
        "ground_in": ("ground",),
        "ground": ("source",),
        "io": ("signal",),
        "gpio": ("input", "output", "signal"),
        "signal": ("input", "output", "signal"),
        "source": ("source",),
        "passive": ("passive", "source", "input", "output"),
    }
    name = base.split("(")[0]
    require(net is not None and role in allowed.get(name, (name,)), "PIN_ROLE", key)


def hdi_card(card, pkg, ref, external):
    require(
        not any(
            card.get(k)
            for k in ("npth_um", "pth_um", "extra_copper_um", "paste_windows_um")
        ),
        "COMPLEX_LANDS",
        ref,
        "UNSUPPORTED",
    )
    if not external:
        match(
            (pkg["kind"], pkg["body"], pkg["source"]["ref"]),
            (card["package"], card["body_um"], card["source"]),
            "PACKAGE",
            ref,
        )
        expected = [0, 0]
        if card["origin"] == "pcb_edge_center":
            expected = [0, card["body_um"][1] // 2 - card.get("overhang_um", 0)]
        match(pkg.get("body_offset") or [0, 0], expected, "BODY_OFFSET", ref)
    else:
        match(pkg["source"].get("url"), card["source"], "PACKAGE_SOURCE", ref)
        if card.get("source_sha256"):
            match(
                pkg["source"]["sha256"], card["source_sha256"], "PACKAGE_EVIDENCE", ref
            )
    lands = {}
    ep = card.get("ep") or {}
    clearance = ep.get("mask_clearance_min_um", card.get("mask_clearance_um", 30))
    for i, (label, name, base, (x, y, w, h)) in enumerate(
        zip(
            card["pins"], card["functions"], card["roles"], card["pads_um"], strict=True
        ),
        1,
    ):
        slot = str(i)
        land = dict(
            size=[w, h],
            mask=[w + 2 * clearance, h + 2 * clearance],
            rect=True,
            paste=[w, h],
            paste_offsets=None,
            smd=False,
        )
        if ep.get("pin") == i:
            require(not ep.get("vip_um"), "VIP", ref, "UNSUPPORTED")
            a, b = ep["paste_array"]
            pitch = ep["paste_pitch_um"]
            land.update(
                paste=2 * [ep["paste_square_um"]],
                paste_offsets=[
                    [(2 * u + 1 - a) * pitch // 2, (2 * v + 1 - b) * pitch // 2]
                    for u in range(a)
                    for v in range(b)
                ],
            )
        lands[slot] = (label, name, base, [x, y], land)
    return lands


def hdi_mcu(mcu, pkg, design, ref, bind):
    src = mcu["package"]
    for field in ("kind", "body", "height", "source"):
        match(pkg[field], src[field], "BALL_PACKAGE", ref)
    lands = unique(
        (slot, (slot, fn, role, loc, src["lands"][group]))
        for slot, fn, role, loc, group in src["sites"]
    )
    match(set(lands), set(mcu["balls"]), "BALL_SET", ref)
    match(len(lands), mcu["ball_count"], "BALL_COUNT", ref)
    mux = unique((row["ball"], (net, row)) for net, row in design["mux"].items())
    match(
        {s: bind.get(s) for s in mcu["required"]}, mcu["required"], "REQUIRED_PIN", ref
    )
    for s, (net, row) in mux.items():
        ball = mcu["balls"][s]
        match((bind[s], ball["name"]), (net, row["pin"]), "MUX_BIND", ref + "." + s)
        if row["function"] is not None:
            match(ball["af"][row["function"]], row["af"], "MUX_AF", ref + "." + s)
        else:
            require(row["af"] is None and ball["gpio"], "MUX_GPIO", ref + "." + s)
    for s, (_, name, base, _, _) in lands.items():
        match(
            (name, base),
            (mcu["balls"][s]["name"], mcu["balls"][s]["role"]),
            "BALL_SOURCE",
            ref + "." + s,
        )
        if base == "signal" and s in bind and mcu["balls"][s]["gpio"]:
            require(s in mux, "MUX_MISSING", ref + "." + s)
    return lands


def normal_land(land):
    require(
        not any(
            land.get(k)
            for k in ("vip_um", "extra_copper_um", "paste_windows_um", "pth_um")
        ),
        "LAND",
        "non-planar or composite",
        "UNSUPPORTED",
    )
    return {
        k: land.get(k)
        for k in ("size", "mask", "rect", "paste", "paste_offsets", "smd")
    }


def process_table(cam, board, state, out):
    path = cam / "process.json"
    tech = read(path)
    match(tech["key"], state["key"], "PROCESS_KEY", path.name)
    require(tech["review_only"] is True, "CLAIM", path.name)
    routes = state["routes"]
    probes = {r["net"]: r["probe"] for r in routes if r.get("probe") is not None}
    match(tech["fixture"], probes, "FIXTURE", path.name)
    n = len(board["copper"])
    layer_um = sum(board["copper"]) + sum(board["dielectric"])
    match(len(board["dielectric"]), n - 1, "STACK_LAYERS", path.name)
    expected = Counter(json_hash(v) for r in routes for v in r["vias"])
    table = tech["drill_table"]
    actual = Counter(json_hash(row["hole"]) for row in table)
    match(actual, expected, "DRILL_TABLE", path.name)
    for row in table:
        hole = row["hole"]
        require(
            hole["drill"] == "through" and not hole.get("backdrill"),
            "DRILL_KIND",
            path.name,
            "UNSUPPORTED",
        )
        match(
            (hole["first"], hole["last"], row["depth_um"], row["file"]),
            (1, n, layer_um, f"PTH_L1-L{n}.drl"),
            "DRILL_SPAN",
            path.name,
        )
        match(
            [hole["tool"], hole["finished"], hole["land"]],
            board["through_um"],
            "DRILL_TOOL",
            path.name,
        )
        match(
            hole["finished"] + 2 * hole["plate"], hole["tool"], "DRILL_PLATE", path.name
        )
        match(
            hole["land"] - hole["tool"],
            2 * row["annulus_um"],
            "DRILL_ANNULUS",
            path.name,
        )
        require(
            hole["finished"] >= board["min_finished_um"], "DRILL_MINIMUM", path.name
        )
    out["board"].update(
        copper_um=board["copper"],
        dielectric_um=board["dielectric"],
        planes=board["planes"],
        declared_fixture=probes,
        depth_um=layer_um,
    )


def hdi(doc, cam, files, out):
    design = doc["design"]
    original = design.get("solution", design)["board"]
    state = doc["review"]["candidate"]
    board, routes = state["board"], state["routes"]

    def nonprobe(d):
        return {k: v for k, v in d.items() if k != "probes"}

    match(nonprobe(board), nonprobe(original), "PCB_REVISION", "candidate.board")
    require(
        set(original.get("probes", [])) <= set(board["probes"]),
        "LOST_PROBE",
        "candidate.board",
    )
    board_contract(out, board["size"], len(board["copper"]))
    drill, finished, _ = board["through_um"]
    out["board"]["rules_um"] = {
        "line": board["line"],
        "gap": board["gap"],
        "drill": drill,
        "finished": finished,
    }
    spec = doc["spec"]
    if "size_um" in spec:
        match(board["size"], spec["size_um"], "BOARD_SIZE", "spec")
    if "layers" in spec:
        match(len(board["copper"]), spec["layers"], "BOARD_LAYERS", "spec")
    sch = design.get("schematic", design)
    bom = sch["bom"]
    owners = partition(sch["nets"], sch["nc"])
    tracks = unique((t["net"], t) for t in routes)
    match(set(tracks), set(sch["nets"]), "ROUTE_NETS", "routes")
    probes = sorted(net for net, t in tracks.items() if t.get("probe") is not None)
    match(probes, sorted(board["probes"]), "PROBE_NETS", "board")
    process_table(cam, board, state, out)
    sale = rows(cam / "BOM.csv", "ref,part")
    picks = rows(cam / "placement.csv", "ref,x_um,y_um,face,ccw_after_mirror")
    pcs = unique((p["id"], p) for p in board["parts"])
    match({k: t["mpn"] for k, t in pcs.items()}, bom, "PCB_BOM", "board")
    match(sale, {ref: [mpn] for ref, mpn in bom.items()}, "BOM_PART", "BOM.csv")
    match(set(picks), set(bom), "REF_SET", "placement.csv")
    key = ENGINES[doc["engine"]]
    path = LIB / key / "parts.json"
    book = verified(path)
    mcu = book["interfaces"].get("mcu", {})
    lib = {}
    libs = {}
    for slug in ("index", "parts23"):
        file = LIB / "hdi" / (slug + ".json")
        bundle = verified(file)
        if slug == "index":
            bundle = bundle["entries"]
        for mpn, pkg in bundle.items():
            match(lib.setdefault(mpn, pkg), pkg, "PACKAGE_CONFLICT", mpn)
            libs[mpn] = file
    used = set()
    out["unknown"].append(
        "Native schematic terminals checked. HDI review exports do not include an independent schematic drawing."
    )
    for ref, a in pcs.items():
        mpn = a["mpn"]
        require(re.fullmatch("[A-Za-z0-9_#()+.-]+", mpn), "MPN", ref)
        x, y, face, angle = picks[ref]
        match(
            ([int(x), int(y)], face, int(angle)),
            (a["at"], "B" if a.get("bottom") else "T", a.get("rot", 0)),
            "PLACEMENT",
            ref,
        )
        place = dict(at_um=a["at"], face=face, angle=int(angle))
        pkg = a.get("package") or lib[mpn]
        external = not a.get("package")
        part = dict(mpn=mpn, package=pkg["kind"], placement=place, pins={})
        out["parts"][ref] = part
        if mpn == mcu.get("mpn"):
            expected = hdi_mcu(mcu, pkg, design, ref, a["bind"])
            evidence(
                out,
                mpn,
                path,
                mcu["package"]["source"],
                mcu.get("current_scope"),
                limits=mcu.get("limits"),
            )
        else:
            require(
                mpn in book["parts"],
                "CARD_MISSING",
                mpn,
                "UNKNOWN" if "imports" in book["interfaces"] else "FAIL",
            )
            card = book["parts"][mpn]
            evidence(
                out,
                mpn,
                path,
                card["source"],
                card.get("scope"),
                manufacturer=card["maker"],
                locator=card.get("locator"),
                parameters=card.get("parameters"),
                limits=card.get("limits"),
            )
            expected = hdi_card(card, pkg, ref, external)
        if external:
            part["library_footprint"] = dict(
                file=libs[mpn].as_posix(),
                sha256=digest(libs[mpn]),
                source=pkg["source"],
            )
            diffs = {}
            if (pkg["kind"], pkg["body"]) != (card["package"], card["body_um"]):
                diffs["package"] = [
                    (pkg["kind"], pkg["body"]),
                    (card["package"], card["body_um"]),
                ]
        sites = unique((s, (f, r, xy, g)) for s, f, r, xy, g in pkg["sites"])
        match(set(sites), set(expected), "SITE_SET", ref)
        match(
            set(a["bind"]),
            {s for s in sites if owners.get(ref + "." + s) is not None},
            "BIND_SET",
            ref,
        )
        for slot, (fn, role, xy, group) in sites.items():
            label, name, base, orig, declared = expected[slot]
            net = a["bind"].get(slot)
            term = ref + "." + slot
            require(term in owners, "SCHEMATIC_PIN", term)
            match(net, owners[term], "PIN_OWNER", term)
            used.add(term)
            land = normal_land(pkg["lands"][group])
            match((xy, land["size"]), (orig, declared["size"]), "PAD", term)
            if external:
                if (fn, land) != (name, normal_land(declared)):
                    diffs[slot] = [(fn, land), (name, normal_land(declared))]
                require(
                    (base == "nc") == (role == "nc")
                    and (role == "nc") == (net is None),
                    "NC",
                    term,
                )
            else:
                match(fn, name, "PIN_NAME", term)
                match(land, normal_land(declared), "LAND", term)
                if mpn == mcu.get("mpn") and not mcu["balls"][slot]["gpio"]:
                    match(role, base, "BALL_ROLE", term)
                else:
                    signal_role(base, role, net, term)
                if (
                    mpn == mcu.get("mpn")
                    and base == "signal"
                    and net is not None
                    and mcu["balls"][slot]["gpio"]
                ):
                    match(role, design["mux"][net]["role"], "MUX_ROLE", term)
            terminal(
                part,
                slot,
                label,
                fn,
                role,
                xy,
                land["size"],
                net,
                card_role=base,
                land=land,
            )
        if external and diffs:
            part["library_discrepancies"] = diffs
            out["unknown"].append(
                f"{ref}: external HDI footprint and part card agree on copper coordinates only. See library_discrepancies."
            )
    match(used, set(owners), "SCHEMATIC_SET", "schematic")
    if doc["engine"] == "usb_uart":
        from usb_parts_032 import wiring

        try:
            out["interfaces"] = wiring(sch, book)
        except (AssertionError, ValueError) as exc:
            raise AuditError("WIRING", str(exc)) from exc
    if doc["engine"] == "bga_controller":
        out["interfaces"] = design["mux"]

    def check():
        from cam_022 import verify

        return verify(cam, board, routes, lib)

    return check


def json_hash(obj):
    return hashlib.sha256(
        json.dumps(
            obj,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def bind_input(out, design, doc, public):
    record_path = design.with_name("record.json")
    if not record_path.exists():
        out["unknown"].append("No original request record.")
        require(public is None, "REQUEST_MISSING", "record.json", "UNKNOWN")
        return
    rec = read(record_path)
    req = rec["request"]
    out["request"] = req
    match(rec["result"], digest(design), "RESULT_DIGEST", design.name)
    require(re.fullmatch("[0-9a-f]{64}", rec["engine"]), "ENGINE", "record.json")
    out["reported_executable_sha256"] = rec["engine"]
    match(req["stage"], "review", "STAGE", "request")
    match(
        json_hash(dict(req, detail=True)),
        doc["source_sha256"],
        "REQUEST_DIGEST",
        "request",
    )
    if public is not None:
        fixtures = read(public)
        candidates = [
            x
            for x in fixtures["projects"]
            if x["requirement"] == req["text"]
            and x["size_mm"] == req["size_mm"]
            and x["layers"] == req["layers"]
        ]
        require(len(candidates) == 1, "REQUIREMENT", "public")
        p = candidates[0]
        out["physical"]["conditions"] = fixtures["common"] | p.get("process", {})
        out["public"] = {"id": p["id"], "sha256": digest(public)}
    summary = design.with_name("summary.json")
    match(digest(summary), rec["brief"], "SUMMARY_DIGEST", summary.name)
    s = read(summary)
    match(json_hash(req), s["source_sha256"], "SUMMARY_REQUEST", summary.name)
    for name in (
        "engine",
        "stage",
        "spec_sha256",
        "policy_sha256",
        "qualified",
        "production",
        "measured",
        "acceptance",
        "power",
        "holds",
        "access",
        "ok",
    ):
        match(s.get(name), doc.get(name), "SUMMARY_MISMATCH", name)
    compiled = design.with_name("compile.json")
    if compiled.exists():
        original = read(compiled)
        match(
            json_hash(dict(req, stage="compile")),
            original["source_sha256"],
            "COMPILE_REQUEST",
            compiled.name,
        )
        for name in (
            "spec",
            "spec_sha256",
            "policy_sha256",
            "engine",
            "interpretation",
        ):
            match(original[name], doc[name], "COMPILE_MISMATCH", name)
        out["compile_sha256"] = digest(compiled)
    else:
        out["unknown"].append("No independent compile-stage snapshot.")
    out["reported_cost"] = {k: rec.get(k) for k in ("cli", "mcp")}
    for name in ("manifest_sha256", "source"):
        match(
            s["artifact"].get(name), doc["artifact"].get(name), "SUMMARY_MISMATCH", name
        )


def physical(out):
    p = out["physical"]
    if "conditions" not in p:
        out["unknown"].append("No independent physical contract loaded.")
        return
    common = p["conditions"]
    required = dict(
        zip(("line", "gap"), map(mm, common["minimum_trace_gap_mm"]), strict=True)
    )
    required["finished"] = mm(common["min_finished_via_mm"])
    actual = out["board"]["rules_um"]
    margins = {
        k: (None if actual[k] is None else actual[k] - v) for k, v in required.items()
    }
    p["declared_margins_um"] = margins
    p["scope"] = (
        "Declared minima only. No independent process, thermal, signal or test access qualification."
    )
    if any(v is not None and v < 0 for v in margins.values()):
        p["status"] = "FAIL"
    if any(v is None for v in margins.values()):
        out["unknown"].append("Finished via diameter not derived from drill tool.")


def audit(design, cam, public=None):
    """Audit one explicit detailed review. Returns the complete JSON-serializable ledger."""
    out = dict(
        schema="delivery/1",
        status="UNKNOWN",
        binding="UNKNOWN",
        cam="UNKNOWN",
        identity="UNKNOWN",
        physical=dict(status="UNKNOWN"),
        unknown=UNKNOWN.copy(),
        issues=[],
        parts={},
        evidence={},
        engine=None,
        production="UNKNOWN",
        hardware="UNKNOWN",
        certification="UNKNOWN",
    )
    phase = "input"
    try:
        require(__debug__, "PYTHON_OPTIMIZED", "requires assertions", "UNSUPPORTED")
        doc = read(design)
        out.update(engine=doc["engine"], review_sha256=digest(design))
        match(doc["stage"], "review", "STAGE", design.name)
        require(
            doc.get("qualified") is False
            and doc.get("production") is False
            and doc.get("measured") is False,
            "CLAIM",
            design.name,
        )
        out["physical"]["reported_only"] = {
            k: doc[k]
            for k in ("access", "power", "power_status", "electrical", "holds", "scope")
            if k in doc
        }
        adapter = doc["engine"]
        require(
            adapter in ENGINES or adapter == "mcu_brief",
            "ADAPTER",
            adapter,
            "UNSUPPORTED",
        )
        require("design" in doc and "spec" in doc, "DETAIL", "detail=true", "UNKNOWN")
        match(doc["spec"]["op"], adapter, "ENGINE", "spec")
        match(json_hash(doc["spec"]), doc["spec_sha256"], "SPEC_DIGEST", "spec")
        bind_input(out, design, doc, public)
        require(
            doc["artifact"]["status"] == "review_export",
            "NO_EXPORT",
            adapter,
            "UNKNOWN",
        )
        phase = "manifest"
        classic = adapter == "mcu_brief"
        files = manifest(cam, doc, classic)
        out["manifest_sha256"] = digest(cam / "manifest.json")
        out["files"] = files["sha256"] if classic else files
        phase = "binding"
        probe = (legacy if classic else hdi)(doc, cam, files, out)
        refs = {}
        for ref, part in out["parts"].items():
            refs.setdefault(part["mpn"], []).append(ref)
        match(set(refs), set(out["evidence"]), "EVIDENCE_SET", "parts")
        for m, ids in refs.items():
            out["evidence"][m].update(refs=sorted(ids), quantity=len(ids))
        pins = [x for a in out["parts"].values() for x in a["pins"].values()]
        out["counts"] = dict(
            parts=len(out["parts"]),
            mpns=len(refs),
            terminals=len(pins),
            nc=sum(p["net"] is None for p in pins),
            nets=len({p["net"] for p in pins if p["net"] is not None}),
        )
        out.update(
            binding="PASS",
            identity="PASS",
            footprint="UNKNOWN"
            if any("library_discrepancies" in a for a in out["parts"].values())
            else "PASS",
        )
        phase = "cam"
        out["readback"] = probe()
        match(out["readback"]["nets"], out["counts"]["nets"], "CAM_COUNT", "nets")
        out["cam"] = "PASS"
        phase = "physical"
        physical(out)
        if out["physical"]["status"] == "FAIL":
            raise AuditError("PROCESS_MINIMA", "declared_margins_um")
    except Exception as exc:
        if isinstance(exc, AuditError):
            code, loc, status = exc.code, exc.location, exc.status
        else:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            code = "READBACK" if phase == "cam" else "INVALID_DATA"
            loc = f"{Path(frame.filename).name}:{frame.lineno} {type(exc).__name__} {str(exc)[:140]}"
            status = "UNSUPPORTED" if isinstance(exc, ImportError) else "FAIL"
        out["issues"].append(dict(phase=phase, code=code, where=loc))
        out["status"] = status
        if phase in ("manifest", "cam"):
            out["cam"] = status
        elif phase != "physical":
            out["binding"] = status
    return out


def compact(out):
    return {
        k: out[k]
        for k in (
            "engine",
            "public",
            "counts",
            "issues",
            "status",
            "binding",
            "identity",
            "footprint",
            "cam",
            "physical",
            "unknown",
        )
        if k in out
    }


def save(path, data):
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(
            data, f, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2
        )
        f.write("\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, action="append", default=[])
    cli.add_argument("--design", type=Path)
    cli.add_argument("--cam", type=Path)
    cli.add_argument(
        "--public", type=Path, help="Optional public project contract JSON"
    )
    cli.add_argument("--out", type=Path, required=True)
    opt = cli.parse_args()
    if bool(opt.design) != bool(opt.cam) or bool(opt.case) == bool(opt.design):
        cli.error("Use one or more --case or one --design with --cam")
    inputs = [(p / "review.json", p / "review") for p in opt.case] or [
        (opt.design, opt.cam)
    ]
    opt.out.mkdir(parents=True, exist_ok=False)
    reports = []
    for j, (design, cam) in enumerate(inputs, 1):
        result = audit(design, cam, opt.public)
        path = opt.out / f"ledger-{j:03d}.json"
        save(path, result)
        reports.append(dict(compact(result), ledger=path.name, sha256=digest(path)))
    save(opt.out / "audit.json", dict(schema="delivery-batch/1", reports=reports))
    print(
        json.dumps(
            [
                {
                    k: t.get(k)
                    for k in (
                        "ledger",
                        "engine",
                        "binding",
                        "identity",
                        "cam",
                        "status",
                        "issues",
                    )
                }
                for t in reports
            ],
            ensure_ascii=False,
        )
    )
    return (
        1
        if any(x["status"] == "FAIL" for x in reports)
        else 2
        if any(x["binding"] != "PASS" or x["cam"] != "PASS" for x in reports)
        else 0
    )


if __name__ == "__main__":
    sys.exit(main())
