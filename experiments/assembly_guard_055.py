"""Independent display semantics of the native top-view AssemblyMap/1.
Complements electrical pin/net and pad checks in mcu_fab_052.legend.
Only the documented renderer subset is admitted, not arbitrary SVG.
"""

import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET


NS = "{http://www.w3.org/2000/svg}"
AXES = "x right, y up, angles CCW; coordinates on design copper"
KEY = "TOP VIEW   +Y UP   CCW     1 PIN ONE     A ANODE     K CATHODE     GND RETURN"


def require(ok, rule):
    if not ok:
        raise ValueError("E_DRAW_" + rule)


def element(node, tag, words=None, **attrs):
    """Match the entire attribute set and direct content. No inherited overrides."""
    expected = {k.replace("_", "-"): str(v) for k, v in attrs.items()}
    require(node.tag == NS + tag and node.attrib == expected, tag.upper())
    require(not (node.tail or "").strip(), "EXTRA")
    require(not len(node) or tag in ("svg", "g"), "NESTED")
    if words is None:
        require(not (node.text or "").strip(), "EXTRA")
    else:
        require(node.text == words, "LABEL")


def body(p, *, bottom=False, board_width=None):
    pkg = p["package"]
    x, y = p["at"]
    dx, dy = pkg.get("body_offset") or (0, 0)
    w, h = pkg["body"]
    require(p["rot"] in (0, 90, 180, 270) and p["bottom"] is bottom, "SIDE")
    if bottom:
        dx = -dx
    for _ in range(p["rot"] // 90):
        dx, dy = -dy, dx
        w, h = h, w
    return (board_width - x - dx if bottom else x + dx), y + dy, w, h


def pin_label(part, idx):
    package = part["package"]
    if package.get("kind") == "BGA":
        return package["sites"][idx - 1][0], "A1"
    return str(idx), "1"


def check_drawing(raw, design, assembly, *, bottom=False):
    """Reject extra paint, shifted glyphs, recolouring and hidden text."""
    doc = raw.decode("utf8")
    require("<?" not in doc and "<!" not in doc and "\0" not in doc, "ACTIVE")
    svg = ET.fromstring(doc)
    b = design["board"]
    w, h = b["size"]
    view = "bottom" if bottom else "top"
    axes = ("Design copper coordinates and rotations. Drawing mirrors x = width - x, y unchanged, "
            "displayed rotation = -rotation mod 360.") if bottom else AXES
    require(
        assembly["schema"] == "AssemblyMap/1"
        and assembly["units"] == "um"
        and assembly["board"] == design["key"]
        and assembly["axes"] == axes
        and assembly["view"] == view,
        "FRAME",
    )
    parts = assembly["parts"]
    count = sum(1 + len(p["pins"]) for p in parts if p["header"] or p["polar"])
    vw, vh = w + 32100, max(h, count * 1330 + 2700) + 5800
    element(
        svg, "svg", viewBox=f"-1600 -4300 {vw} {vh}", font_family="Consolas,monospace"
    )
    require(len(svg) >= 5, "LAYERS")
    element(svg[0], "rect", x=-1600, y=-4300, width=vw, height=vh, fill="#ffffff")
    element(
        svg[1],
        "text",
        view.upper()+" ASSEMBLY / PIN MAP",
        y=-2450,
        font_size=1110,
        fill="#153443",
    )
    element(svg[2], "text", KEY.replace("TOP",view.upper()), y=-920, font_size=650, fill="#3d5962")
    element(
        svg[3],
        "rect",
        width=w,
        height=h,
        fill="#f2f8f7",
        stroke="#143340",
        stroke_width=78,
    )
    group = svg[4]
    element(group, "g", transform=f"translate(0 {h}) scale(1 -1)")
    # Ordered body/land layer, then all captions, then the table.
    geom = iter(group)
    text = iter(svg[5:])

    def take(seq):
        n = next(seq, None)
        require(n is not None, "MISSING")
        return n

    rows = []
    pins = captions = 0
    visible = [part for part in b["parts"] if part["bottom"] is bottom]
    require(len(visible)==len(parts),"SIDE")
    for p, m in zip(visible, parts, strict=True):
        ref = p["id"]
        require(
            m["id"] == ref
            and m["rotation"] == p["rot"]
            and m["at"] == p["at"]
            and m["mpn"] == p["mpn"],
            "PART",
        )
        x, y, width, height = body(p, bottom=bottom,board_width=w)
        element(
            take(geom),
            "rect",
            x=x - width // 2,
            y=y - height // 2,
            width=width,
            height=height,
            rx=90,
            fill="#dcece9",
            stroke="#277065",
            stroke_width=42,
        )
        size = min(width * 5 // (4 * (len(ref.encode()) + 1)), height // 2, 700)
        require(size > 0, "SIZE")
        element(
            take(text),
            "text",
            ref,
            x=x,
            y=h - y + size // 3,
            text_anchor="middle",
            font_weight="bold",
            font_size=size,
            fill="#143340",
            stroke="#fff",
            paint_order="stroke",
            stroke_width=56,
        )
        header, polar = m["header"], m["polar"]
        if header or polar:
            angle = (-p["rot"]) % 360 if bottom else p["rot"]
            rows.append((True, f"{ref}   {p['mpn']}    {angle} deg CCW"))
        require(len(m["pins"]) == len(p["package"]["sites"]), "PINS")
        for idx, pin in enumerate(m["pins"], 1):
            key, mark = pin["id"], pin["mark"]
            label, first = pin_label(p, idx)
            require(key == f"{ref}.{label}", "INDEX")
            if not polar:
                require(mark == ("1" if label == first else ""), "INDEX")
            px, py = pin["at"]
            if bottom:
                px = w - px
            ink = {"K": "#80398a", "A": "#bd2932", "1": "#ad4600", "": "#507582"}[mark]
            r = 760 if header else 410 if polar else 190 if mark else 115
            element(take(geom), "circle", data_pin=key, cx=px, cy=py, r=r, fill=ink)
            if header or mark:
                size = 6 * r // 5
                element(
                    take(text),
                    "text",
                    str(idx) if header else mark,
                    x=px,
                    y=h - py + size // 3,
                    fill="#fff",
                    text_anchor="middle",
                    font_size=size,
                )
                captions += 1
            if header or polar:
                rows.append(
                    (False, f"{key}   {mark if polar else ''}   {pin['net'] or 'NC'}")
                )
            pins += 1
    for i, (title, line) in enumerate(rows):
        element(
            take(text),
            "text",
            line,
            x=w + 1700,
            y=900 + 1330 * i,
            font_size=765,
            fill="#16574e" if title else "#213e50",
            font_weight=700 if title else 400,
        )
    require(next(geom, None) is None and next(text, None) is None, "EXTRA")
    return dict(parts=len(parts), pins=pins, captions=captions, rows=len(rows))


def controls(raw, d, a):
    rejected = {}

    def trial(name, code, change):
        root = ET.fromstring(raw)
        change(root)
        reject(name, code, ET.tostring(root))

    def reject(name, code, modified):
        try:
            check_drawing(modified, d, a)
        except ValueError as exc:
            if str(exc) != "E_DRAW_" + code:
                raise
            rejected[name] = str(exc)
        else:
            raise ValueError("accepted drawing mutation " + name)

    def swap(s):
        first, second = [e for e in s[5:] if e.text in ("A", "K")][:2]
        for el, other in ((first, second), (second, first)):
            for k in ("x", "y"):
                el.set("d" + k, str(int(other.get(k)) - int(el.get(k))))

    def pin(s):
        return next(e for e in s[5:] if e.text == "1")

    trial("polarity_shift", "TEXT", swap)
    trial("opaque_overlay", "EXTRA", lambda s: s.append(s[0]))
    trial("hidden_number", "TEXT", lambda s: pin(s).set("fill", "none"))
    trial(
        "offscreen_table",
        "TEXT",
        lambda s: s[-1].set("x", str(d["board"]["size"][0] + 29999)),
    )
    trial("illegible_table", "TEXT", lambda s: s[-1].set("font-size", "1"))
    trial(
        "mirror_legend",
        "LABEL",
        lambda s: setattr(s[2], "text", KEY.replace("+Y UP", "-Y UP")),
    )
    trial("anchor", "TEXT", lambda s: pin(s).set("text-anchor", "end"))
    trial("style", "TEXT", lambda s: s[5].set("style", "visibility:hidden"))
    trial("nested_overlay", "NESTED", lambda s: s[-1].append(s[0]))
    trial("crop", "SVG", lambda s: s.set("width", "0"))
    trial("paint_order", "RECT", lambda s: s.insert(3, s[0]))
    trial("mask_circle", "CIRCLE", lambda s: s[4].find(NS + "circle").set("r", "9999"))
    trial("group_transform", "G", lambda s: s[4].set("transform", "scale(-1 1)"))
    trial("group_overlay", "EXTRA", lambda s: s[4].append(s[0]))
    trial(
        "table_transform", "TEXT", lambda s: s[-1].set("transform", "translate(-800 0)")
    )
    reject(
        "stylesheet",
        "ACTIVE",
        b'<?xml-stylesheet type="text/css" href="#missing"?>' + raw,
    )
    return rejected


def verify(package):
    """Run as an extra offline gate after nominal net-to-land binding."""
    package = Path(package)
    receipt = (package / "receipt.json").read_bytes()
    r = json.loads(receipt)

    def checked(name):
        data = (package / name).read_bytes()
        require(hashlib.sha256(data).hexdigest() == r["entries"][name], "RECEIPT")
        return data

    d = json.loads(checked("design.json"))
    a = json.loads(checked("assembly.json"))
    raw = checked("assembly.svg")
    require(d["key"] == r["board"], "BOARD")
    result = check_drawing(raw, d, a)
    # Formatting and attribute order are not display semantics.
    normalized = ET.fromstring(raw)
    for item in normalized.iter():
        item.attrib = dict(reversed(list(item.attrib.items())))
    require(check_drawing(ET.tostring(normalized), d, a) == result, "SERIALIZE")
    return dict(
        board=d["key"],
        revision=r["revision"],
        receipt_sha256=hashlib.sha256(receipt).hexdigest(),
        svg_sha256=r["entries"]["assembly.svg"],
        method_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        **result,
        rejected=controls(raw, d, a),
        scope="native top-view drawing structure and text; no physical markings or assembly trial",
    )


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        raise SystemExit("supply one or more MCU package directories")
    print(json.dumps([verify(Path(p)) for p in sys.argv[1:]], indent=2))
