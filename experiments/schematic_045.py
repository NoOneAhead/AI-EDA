"""Visible-text SVG and independent physical pin readback. No graphics libraries."""

import argparse
import collections
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import xml.etree.ElementTree as ET


def verify(test, issue):
    if not test:
        raise ValueError(issue)


def load(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def flatten(s):
    entries = [(p, n) for n, t in s["nets"].items() for p in t] + [
        (p, "") for p in s["nc"]
    ]
    verify(len(dict(entries)) == len(entries), "duplicate schematic terminal")
    return dict(entries)


def physical(design, packages):
    source = design.get("schematic", design)
    board = next(
        v["board"]
        for v in (
            design.get("solution"),
            design,
            design.get("placement"),
            design.get("request"),
        )
        if isinstance(v, dict) and v.get("board")
    )
    connections = flatten(source)
    result, bom = {}, {}
    for part in board["parts"]:
        ref, mpn = part["id"], part["mpn"]
        verify(ref not in bom, "duplicate ref")
        bom[ref] = mpn
        pkg = part.get("package") or packages[mpn]
        r, bottom = part.get("rot", 0), part.get("bottom", False)
        for suffix, name, role, (x, y), group in pkg["sites"]:
            if role == "missing":
                continue
            key = ref + "." + suffix
            net = part["bind"].get(suffix, "")
            verify(
                (not net) == (role in ("unused", "reserved", "nc", "dnu")), "NC role"
            )
            verify(key not in result and net == connections[key], "unbound " + key)
            w, h = pkg["lands"][group]["size"]
            if bottom:
                x = -x
            for _ in range(r // 90):
                x, y, w, h = -y, x, h, w
            result[key] = dict(
                part=ref,
                pin=suffix,
                role=role,
                name=name,
                net=net,
                layer=len(board["copper"]) if bottom else 1,
                at_um=[part["at"][0] + x, part["at"][1] + y],
                size_um=[w, h],
            )
    verify(
        bom == source["bom"] and connections.keys() == result.keys(),
        "total physical coverage",
    )
    return result, bom


SVG = "{http://www.w3.org/2000/svg}"
TEXT = SVG + "text"
ALLOWED = {
    "svg": "width height viewBox font-family {http://www.w3.org/XML/1998/namespace}space",
    "g": "class",
    "line": "x1 y1 x2 y2 stroke stroke-width",
    "path": "d fill stroke stroke-width",
    "circle": "cx cy r fill",
    "rect": "x y width height fill rx",
    "text": "x y fill class text-anchor font-size font-weight textLength lengthAdjust",
}


def visible(node, kind):
    return [el.text for el in node.findall(TEXT) if el.get("class") == kind]


def label(node, kind):
    lines = visible(node, kind)
    verify(lines and all(lines), "visible label " + kind)
    return "".join(lines)


def parse_svg(data, canvas):
    # Read visible text only. Never use title, metadata, ids, data-* fields or hidden nodes.
    verify(not re.search(rb"<!|<\?", data), "active XML")
    root = ET.fromstring(data)
    w, h = canvas
    verify(
        root.tag == SVG + "svg"
        and root.get("viewBox") == f"0 0 {w} {h}"
        and (int(root.get("width")), int(root.get("height"))) == (w, h),
        "canvas",
    )
    rows = collections.defaultdict(list)
    for e in root.iter():
        t = e.tag.removeprefix(SVG)
        verify(
            t in ALLOWED
            and e.tag == SVG + t
            and set(e.attrib) == set(ALLOWED[t].split()),
            "unexpected SVG markup " + t,
        )
        for key in ("fill", "stroke"):
            if key in e.attrib:
                verify(re.fullmatch("#[a-fA-F0-9]{6}|none", e.get(key)), "unsafe color")
        if t in ("g", "svg"):
            continue
        verify(len(e) == 0, "nested active or hidden graphics")
        if t == "line":
            x, y, a, b = (int(e.get(k)) for k in ("x1", "y1", "x2", "y2"))
        elif t == "circle":
            cx, cy, r = (int(e.get(k)) for k in ("cx", "cy", "r"))
            x, y, a, b = cx - r, cy - r, cx + r, cy + r
        elif t == "path":
            m = re.fullmatch(
                r"M (\d+) (\d+) a (6 6 0 0 1 12 0|5 5 0 0 1 0 10)", e.get("d")
            )
            verify(m, "path command")
            x, y = map(int, m.groups()[:2])
            if m.group(3).startswith("5"):
                x, y, a, b = x - 5, y, x + 5, y + 10
            else:
                x, y, a, b = x, y - 6, x + 12, y + 6
        else:
            x, y = int(e.get("x")), int(e.get("y"))
            if t == "rect":
                a, b = x + int(e.get("width")), y + int(e.get("height"))
            else:
                font, advance = int(e.get("font-size")), int(e.get("textLength"))
                nch = sum(1 if c.isascii() else 2 for c in e.text)
                verify(
                    font >= 10
                    and advance == ((font * 3 + 2) // 5) * nch
                    and e.get("fill") != "none",
                    "text width or visibility",
                )
                x -= {"start": 0, "end": advance, "middle": advance / 2}[
                    e.get("text-anchor")
                ]
                rows[y].append((x, x + advance))
                a, b, y = x + advance, y + font / 3, y - font
        verify(
            0 <= min(x, a) <= max(x, a) <= w and 0 <= min(y, b) <= max(y, b) <= h,
            "outside page",
        )
    for row in rows.values():
        spans = sorted(row)
        verify(
            all(x[1] <= y[0] for x, y in zip(spans, spans[1:])),
            "same-baseline text overlap",
        )
    return root


def read_page(data, mapping, p):
    tree = parse_svg(data, mapping["canvas"])
    review, n = mapping["review"], p["number"]
    held = "HOLD" if review["held"] else "REVIEW"
    flagged = set(review["reported_open"]) | set(review["cold_open"] or [])
    state = review["route_state"].upper().replace("_", " ")
    verify(
        label(tree, "page") == f"{n:03} / {len(mapping['pages']):03}"
        and label(tree, "status").split()
        == f"{held} {state} {len(flagged)} FLAGGED".split(),
        "visible status",
    )
    verify(label(tree, "board") == "PCB  " + mapping["board"][:16], "visible board")
    terminals, blocks, rectangles = {}, [], []
    for symbol in tree.findall(SVG + "g"):
        verify(symbol.get("class") == "symbol", "symbol")
        ref, mpn = label(symbol, "part"), label(symbol, "mpn")
        part = mapping["parts"][ref]
        verify(part["mpn"] == mpn, "visible MPN")
        if visible(symbol, "value"):
            verify(label(symbol, "value") == part["nominal"]["label"], "passive value")
        split = [int(s) for s in label(symbol, "slice").split("/")]
        frame = symbol.find(SVG + "rect")
        x, y, w, h = (int(frame.get(k)) for k in ("x", "y", "width", "height"))
        for left, top, right, bottom in rectangles:
            verify(
                x >= right or x + w <= left or y >= bottom or y + h <= top,
                "overlapping symbols",
            )
        rectangles.append((x, y, x + w, y + h))
        blocks.append(dict(part=ref, slice=split, x=x, y=y, width=w, height=h))
        row, side = 0, None
        for pin in symbol.findall(SVG + "g"):
            old, side = side, pin.get("class").removeprefix("pin ")
            verify(side == "left" or (side == "right" and old == "left"), "pin row")
            row += side == "left"
            suffix, function = label(pin, "number"), label(pin, "function")
            role, net = label(pin, "role"), label(pin, "net")
            k = ref + "." + suffix
            verify(k not in terminals, "duplicate visible pin")
            if role in ("unused", "dnu", "nc", "reserved"):
                verify(net == "NC" and len(pin.findall(SVG + "line")) == 3, "NC mark")
                net = ""
            for item in pin.findall(TEXT):
                if item.get("class") == "net":
                    verify(
                        (item.get("fill") == "#a42d25") == (net in flagged),
                        "open indication",
                    )
                verify(
                    x < int(item.get("x")) < x + w and y < int(item.get("y")) < y + h,
                    "pin outside symbol",
                )
            terminals[k] = dict(
                part=ref,
                pin=suffix,
                role=role,
                name=function,
                net=net,
                page=n,
                row=row,
                side=side,
                slice=split[0],
            )
    verify(blocks == p["blocks"], "block placement")
    if n == 1 and mapping["chain"]:
        chain = mapping["chain"]
        for cls, names in (
            ("node", chain["nets"]),
            ("series", chain["series"]),
            ("end", [chain["from"], chain["to"]]),
            ("return", chain["return_pins"]),
            ("shunt", [x for k in chain["nets"] for x in chain["ground_branches"][k]]),
        ):
            verify(visible(tree, cls) == names, f"visible {cls}")
        for cls, component in (("value", "series"), ("nominal", "shunt")):
            verify(
                visible(tree, cls)
                == [
                    mapping["parts"][k]["nominal"]["label"]
                    for k in visible(tree, component)
                ],
                "chain passive values",
            )
        verify(
            int(label(tree, "unknown").split()[0]) == len(chain["unmodelled_taps"]),
            "tap count",
        )
    return terminals


def check_pages(data, mapping, source, bom, selected):
    rows, index = {}, collections.defaultdict(set)
    for number, page in enumerate(mapping["pages"], 1):
        filename = f"page-{number:03}.svg"
        verify(page["number"] == number and page["file"] == filename, "page sequence")
        image = data[filename]
        verify(digest(image) == page["svg_sha256"], "page digest")
        for k, row in read_page(image, mapping, page).items():
            verify(
                k not in rows and k in selected,
                "visible duplicate or out of scope " + k,
            )
            rows[k] = row
            if row["net"]:
                index[row["net"]].add(number)
    verify(rows.keys() == selected, "visible terminal partition")
    verify(
        {k: sorted(v) for k, v in index.items()} == mapping["net_pages"],
        "net page index",
    )
    table = {x["id"]: x for x in mapping["terminals"]}
    verify(
        len(table) == len(mapping["terminals"]) and table.keys() == selected,
        "logical coverage",
    )
    for k, row in rows.items():
        for expected in (source[k], row):
            verify(
                all(table[k][key] == v for key, v in expected.items()),
                f"physical or visible {k}",
            )
    refs = {source[k]["part"] for k in selected}
    verify(mapping["schematic"]["bom"] == {k: bom[k] for k in refs}, "BOM scope")
    verify(
        flatten(mapping["schematic"]) == {k: source[k]["net"] for k in selected},
        "schematic projection",
    )


def altered_svg(data, mapping, source, bom, selected):
    page = mapping["pages"][0]["file"]
    original = data[page]
    # Relabel without changing the text length. Recompute page digests deliberately.
    cases = {
        "function": re.sub(
            rb"(class='function'[^>]*>)([^<])", rb"\g<1>!", original, count=1
        ),
        "number": re.sub(
            rb"(class='number'[^>]*>)([^<])", rb"\g<1>!", original, count=1
        ),
        "net": re.sub(rb"(class='net'[^>]*>)([^<])", rb"\g<1>!", original, count=1),
        "omission": re.sub(rb"<g class='pin left'>.*?</g>", b"", original, count=1),
        "off_canvas": original.replace(b"x='52'", b"x='3000'", 1),
        "markup": original.replace(b"</svg>", b"<script/></svg>"),
        "visibility": original.replace(b"<text ", b"<text opacity='0' ", 1),
        "invalid_declaration": b"<!DOCTYPE svg>" + original,
    }
    for issue, image in cases.items():
        verify(image != original, "ineffective mutation")
        claim = copy.deepcopy(mapping)
        claim["pages"][0]["svg_sha256"] = digest(image)
        try:
            check_pages(data | {page: image}, claim, source, bom, selected)
        except ValueError:
            continue
        raise ValueError("silent visible mutation " + issue)
    return list(cases)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--library", type=Path)
    ap.add_argument("--sensor", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    root, exe, out = (p.resolve() for p in [args.root, args.exe, args.out])
    examples = root / "examples/acceptance"
    lib = args.library.resolve() if args.library else root / "library"
    env = dict(os.environ, AIEDA_LIBRARY=str(lib))
    packages = load(lib / "hdi/index.json")["entries"] | load(lib / "hdi/parts23.json")
    out.mkdir(parents=True)
    results, rejected = {}, []
    books = ["analog", "precision", "ether", "ddr", "can485"]

    def call(q, folder=None, reject=False):
        cmd = [str(exe), "hdi", "-"]
        if folder:
            cmd.extend(["--out", str(folder)])
        p = subprocess.run(
            cmd,
            input=json.dumps(q).encode(),
            capture_output=True,
            cwd=root,
            env=env,
            timeout=180,
        )
        try:
            result = json.loads(p.stdout)
        except json.JSONDecodeError:
            verify(
                reject and p.returncode > 0 and b"E_" in p.stderr,
                "no reply " + str(p.stderr[:500]),
            )
            return {"error": p.stderr.decode("utf8", errors="replace")[:500]}
        if reject:
            verify(
                result.get("error") or result.get("status") == "binding_conflict",
                "unexpected success",
            )
        else:
            verify("error" not in result and "ok" in result, str(result)[:220])
        return result

    def exercise(name, design, *, refs=None, **options):
        q = dict(op="schematic_review", design=design, **options)
        folder = out / name
        start = time.perf_counter()
        answer = call(q, folder)
        elapsed = round(1000 * (time.perf_counter() - start), 2)
        verify(
            answer["ok"]
            and answer["written"]
            and answer["qualified"] is False
            and answer["measured"] is False
            and answer["electrical_pass"] is None,
            "review only",
        )
        body = (folder / "schematic.json").read_bytes()
        m = json.loads(body)
        verify(
            digest(body) == answer["mapping_sha256"]
            and m["schema"] == "SchematicReview/1"
            and m["binding"]["binding"] == "exact"
            and m["review"]["held"] == answer["held"],
            "mapping",
        )
        verify(
            answer["upstream_ok"] == design.get("ok")
            and answer["upstream_status"] == design.get("status"),
            "upstream status",
        )
        verify(
            m["review"]["upstream"]["hard_failures"] == design.get("hard_failures"),
            "upstream failures",
        )
        src, bom = physical(design, packages)
        expected = set(src)
        if "net" in options:
            expected = {k for k, v in src.items() if v["net"] == options["net"]}
        if "part" in options:
            expected = {k for k, v in src.items() if v["part"] == options["part"]}
        if refs is not None:
            expected = set(refs)
        data = {p.name: p.read_bytes() for p in folder.glob("*.svg")}
        verify(
            len(list(folder.iterdir())) == len(data) + 1
            and len(data) == answer["pages"] == len(m["pages"]),
            "directory contents",
        )
        check_pages(data, m, src, bom, expected)
        verify(
            len(expected) == answer["terminals"]
            and answer["nc"] == len(m["schematic"]["nc"]),
            "summary counters",
        )
        if name == "sensor":
            rejected.extend(
                "svg_" + label for label in altered_svg(data, m, src, bom, expected)
            )
            preview = call(q | {"preview_page": 1, "detail": True})
            verify(
                preview["preview_svg"].encode() == data["page-001.svg"]
                and preview["mapping"]["terminals"] == m["terminals"]
                and preview["written"] is False,
                "cold preview",
            )
            compact = call(q)
            verify(
                len(json.dumps(compact, separators=(",", ":")).encode()) < 2048
                and compact["written"] is False
                and "mapping" not in compact,
                "compact",
            )
        results[name] = {
            k: answer[k]
            for k in (
                "board",
                "pages",
                "parts",
                "terminals",
                "nets",
                "nc",
                "held",
                "open_count",
                "upstream_ok",
                "upstream_status",
                "route_state",
                "conflict_count",
                "mapping_sha256",
            )
        }
        results[name].update(
            process_ms=elapsed,
            svg_bytes=sum(map(len, data.values())),
            mapping_bytes=len(body),
        )
        print(
            name,
            answer["pages"],
            len(expected),
            answer["open_count"],
            answer["route_state"],
            flush=True,
        )
        return m

    def generate(name, request):
        q = request | {"detail": True}
        if name != "can485":
            q["stage"] = "route"
        d = call(q)
        save(out / f"{name}.source.json", q)
        save(out / f"{name}.design.json", d)
        return d

    def reject(name, design, binding=False, **options):
        dest = out / ("invalid-" + name)
        answer = call(
            dict(op="schematic_review", design=design, **options), dest, reject=True
        )
        if binding:
            verify(
                answer["status"] == "binding_conflict"
                and answer["conflicts"]
                and not answer["written"],
                "missing pin diagnostics",
            )
        verify(not dest.exists(), "wrote files for invalid " + name)
        rejected.append(name)

    sensor = generate("sensor", load(args.sensor or examples / "sensor.json"))
    m = exercise("sensor", sensor, books=books)
    verify(m["coverage"]["complete"] and m["review"]["cold_open"] == [], "sensor route")
    exercise("clock", sensor, net="SCLK")
    exercise("adc", sensor, part="U1")
    v = {"from": "J2.1", "to": "U1.6", "return_pins": ["J2.2", "U1.1"]}
    i = {"from": "J1.1", "to": "U1.7", "return_pins": ["J1.2", "U1.1"]}
    vset = "J2.1 J2.2 XT2.1 XT2.2 R2.1 R2.2 XB2.1 XB2.2 C2.1 C2.2 U1.1 U1.6".split()
    iset = "J1.1 J1.2 XS1.1 XS1.2 R1.1 R1.2 C1.1 C1.2 U1.1 U1.7".split()
    mv = exercise("voltage", sensor, books=books, path=v, refs=vset)
    mi = exercise("current", sensor, books=books, path=i, refs=iset)
    for mapping, series, branches in (
        (mv, ["XT2", "R2"], {"RAW2": [], "IN2": ["XB2"], "AIN2": ["C2"]}),
        (mi, ["R1"], {"IN1": ["XS1"], "AIN1": ["C1"]}),
    ):
        chain = mapping["chain"]
        verify(
            chain["series"] == series
            and chain["ground_branches"] == branches
            and chain["nets"] == list(branches)
            and not chain["unmodelled_taps"],
            "analog topology",
        )
    for ref, val in {"R2": 4700, "XT2": 100000, "XB2": 49900, "C2": 1e-8}.items():
        verify(mv["parts"][ref]["nominal"]["value"] == val, "physical value " + ref)
    partial = exercise(
        "unidentified_load",
        sensor,
        books=[b for b in books if b != "ether"],
        path=v,
        refs=set(vset) - {"XB2.2"},
    )
    verify(partial["chain"]["unmodelled_taps"] == ["XB2.1"], "unidentified load lost")

    def move_pin(design, ref, pin, old, new):
        nets = design["schematic"]["nets"]
        nets[old].remove(f"{ref}.{pin}")
        nets[new].append(f"{ref}.{pin}")
        parts = design["solution"]["board"]["parts"]
        next(p for p in parts if p["id"] == ref)["bind"][pin] = new

    ambiguous = copy.deepcopy(sensor)
    move_pin(ambiguous, "R1", "1", "IN1", "IN2")
    move_pin(ambiguous, "R1", "2", "AIN1", "AIN2")
    reject("parallel_paths", ambiguous, books=books, path=v)
    tapped = copy.deepcopy(sensor)
    move_pin(tapped, "U1", "7", "AIN1", "AIN2")
    active = exercise("active_tap", tapped, books=books, path=v, refs=vset + ["U1.7"])
    verify(
        active["chain"]["unmodelled_taps"] == ["U1.7"] and active["review"]["held"],
        "active side branch or stale key lost",
    )
    for name, stack in (("bga", ["bga"]), ("can485", ["can485"])):
        d = generate(name, load(examples / f"{name}.json"))
        x = exercise(name, d, books=stack)
        if not d["ok"]:
            verify(x["review"]["held"], "fail-open")
    old = root / "output/v0.39.0/memory"
    ddr = load(old / "buffered-precision.json") | {
        "solution": load(old / "route-result.json")
    }
    dm = exercise("ddr", ddr, books=["ddr", "bga"])
    verify(
        dm["review"]["held"]
        and dm["review"]["cold_open"]
        and dm["review"]["reported_open"],
        "DDR historical opens",
    )
    ether = load(root / "output/v0.40.0/ether/micro_b-edge.json")
    exercise("ether", ether)

    flat = sensor["schematic"] | {"board": sensor["solution"]["board"]}
    plain = exercise("flat", flat)
    verify(
        plain["review"]["route_state"] == "unrouted" and plain["review"]["held"],
        "unrouted",
    )
    broken = copy.deepcopy(sensor)
    broken["solution"]["routes"] = []
    bc = exercise("opens", broken)
    verify(
        bc["review"]["held"]
        and set(bc["review"]["cold_open"]) == set(sensor["schematic"]["nets"])
        and "open_list_changed" in {s["issue"] for s in bc["review"]["conflicts"]},
        "omitted route",
    )
    claimed = exercise("reported", sensor | {"open": ["SCLK"]}, net="SCLK")
    verify(
        claimed["review"]["reported_open"] == ["SCLK"] and claimed["review"]["held"],
        "reported open lost",
    )
    suspect = exercise(
        "inconsistent", sensor | {"routes": [], "status": "screen_failed"}, part="J2"
    )
    verify(
        suspect["review"]["cold_open"] == []
        and suspect["review"]["held"]
        and "different_route_sets"
        in {x["issue"] for x in suspect["review"]["conflicts"]},
        "multiple routes",
    )
    malformed = copy.deepcopy(sensor)
    malformed["solution"]["routes"] = [{"net": 42}]
    bad = exercise("malformed", malformed, part="U1")
    verify(
        bad["review"]["route_state"] == "invalid" and bad["review"]["held"],
        "malformed route",
    )
    injected = copy.deepcopy(sensor)
    first = next(p for p in injected["solution"]["board"]["parts"] if p["id"] == "U1")[
        "package"
    ]["sites"][0]
    first[1] = """中文<script>"&'</script>""" + "Ω" * 72
    hostile = exercise("escaped", injected, part="U1")
    verify(
        any(t["name"] == first[1] for t in hostile["terminals"])
        and hostile["review"]["held"],
        "label escaping",
    )
    for name, value in (
        ("control", "x\x01y"),
        ("direction", "x\u202ey"),
        ("oversize", "x" * 513),
    ):
        first[1] = value
        reject(name, injected)

    for name in ("missing_nc", "duplicate", "mpn", "swapped", "conflicting_nc"):
        fake = copy.deepcopy(sensor)
        s = fake["schematic"]
        if name == "missing_nc":
            s["nc"].pop()
        elif name == "duplicate":
            s["nets"]["AIN1"].append(s["nets"]["AIN1"][0])
        elif name == "mpn":
            s["bom"]["U1"] = "WRONG"
        elif name == "swapped":
            a, b = s["nets"]["AIN1"], s["nets"]["AIN2"]
            a[0], b[0] = b[0], a[0]
        else:
            s["nc"].append("U1.6")
        reject(name, fake, binding=True)
    for name, change in (
        ("unknown_net", dict(net="ABSENT")),
        ("unknown_part", dict(part="UNASSIGNED")),
        ("double_filter", dict(part="U1", net="GND")),
        ("page", dict(preview_page=10000)),
        ("book_path", dict(books=["../ddr"])),
        ("duplicate_book", dict(books=["ddr", "ddr"])),
        ("chain_unknown", dict(path=v)),
        ("cross_channel", dict(books=books, path=v | {"to": "U1.7"})),
        ("return", dict(books=books, path=v | {"return_pins": ["J1.2", "U1.1"]})),
    ):
        reject(name, sensor, **change)
    dest = out / "preexisting"
    dest.mkdir()
    sentinel = dest / "sentinel"
    sentinel.write_bytes(b"retained")
    call({"op": "schematic_review", "design": sensor}, dest, reject=True)
    verify(
        list(dest.iterdir()) == [sentinel] and sentinel.read_bytes() == b"retained",
        "clobbered output",
    )
    rejected.append("overwrite")
    summary = dict(
        engine=hashlib.sha256(exe.read_bytes()).hexdigest(),
        schema="SchematicEvidence/1",
        readback="visible_text_and_placement_match",
        reviews=results,
        rejected=rejected,
        count=len(rejected),
        measured=False,
        qualified=False,
        timing="One fresh process per projection, includes JSON input and disk. Excludes board synthesis.",
        exclusions=[
            "No raster font rendering guarantee",
            "No transfer, SI or manufacturing qualification",
        ],
    )
    save(out / "summary.json", summary)
    print(len(results), "reviews;", len(rejected), "negative checks", flush=True)


if __name__ == "__main__":
    main()
