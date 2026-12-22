"""Independently decode physical top-legend strokes and check real clearances."""

from collections import Counter
import shapely as sh

import readback_034 as rb

# Reference strokes in a 4 x 8 grid, in visual order from the top left.
# The reader does not import the plotter. Check every physical endpoint
# including the order of each numbered signal and the pin-one marker.
LETTERS = {
    "0": "10-01-07-18-38-47-41-30-10 06-42",
    "1": "02-20-28 08-48",
    "2": "01-10-30-41-43-07-08-48",
    "3": "00-40-24-34-45-47-38-18-07",
    "4": "30-05-45 30-38",
    "5": "40-00-04-34-45-47-38-18-07",
    "6": "41-30-10-01-07-18-38-47-45-34-14-04",
    "7": "00-40-18",
    "8": "10-01-03-14-34-43-41-30-10 14-05-07-18-38-47-45-34",
    "9": "03-14-34-43-41-30-10-01-03 43-47-38-18-07",
    "A": "08-03-20-43-48 05-45",
    "B": "08-00-30-41-43-34-04 34-45-47-38-08",
    "C": "41-30-10-01-07-18-38-47",
    "D": "08-00-20-42-46-28-08",
    "E": "40-00-08-48 04-34",
    "F": "08-00-40 04-34",
    "G": "41-30-10-01-07-18-38-47-44-24",
    "H": "00-08 04-44 40-48",
    "I": "00-40 20-28 08-48",
    "J": "10-40 30-37-28-18-07",
    "K": "00-08 04-40 13-48",
    "L": "00-08-48",
    "M": "08-00-24-40-48",
    "N": "08-00-48-40",
    "O": "20-02-06-28-46-42-20",
    "P": "08-00-30-41-43-34-04",
    "Q": "20-02-06-28-46-42-20 26-48",
    "R": "08-00-30-41-43-34-04 24-48",
    "S": "41-30-10-01-02-14-34-45-47-38-18-07",
    "T": "00-40 20-28",
    "U": "00-07-18-38-47-40",
    "V": "00-03-28-43-40",
    "W": "00-08-24-48-40",
    "X": "00-48 40-08",
    "Y": "00-24-40 24-28",
    "Z": "00-40-08-48",
    " ": "",
    ".": "28",
    "-": "04-44",
    "+": "04-44 22-26",
    "/": "08-40",
    "_": "08-48",
}


def lettering(text, left, top, project):
    for i, ch in enumerate(text):
        for path in LETTERS[ch].split():
            points = [
                project(left + 880 * i + 90 + 120 * int(xx), top - 90 - 115 * int(yy))
                for xx, yy in path.split("-")
            ]
            if len(points) == 1:
                yield True, "round", 180, 180, points[0], None
            for start, end in zip(points, points[1:]):
                yield True, "round", 180, 180, start, end


def geometry(cmd):
    dark, mode, width, height, (x, y), end = cmd
    rb.check(dark and mode in ("rect", "round"), "E_PORT_SILK_INK")
    if mode == "rect":
        rb.check(end is None, "E_PORT_SILK_RECT")
        return sh.box(x - width / 2, y - height / 2, x + width / 2, y + height / 2)
    rb.check(width == height, "E_PORT_SILK_APERTURE")
    shape = sh.Point(x, y) if end is None else sh.LineString([(x, y), end])
    return shape.buffer(width / 2, quad_segs=24)


def review(files, board, *, artwork=None):
    plotted = list(rb.signals(files, "Silk1.gbr"))
    expected = Counter()
    parts = {p["id"]: p for p in board["parts"]}
    width, height = board["size"]
    obstacles = []
    for p in parts.values():
        if p["bottom"]:
            continue
        pkg = p["package"]
        xy, w, h = rb.pose(
            (*p["at"], 1, p["rot"]), *pkg.get("body_offset", (0, 0)), *pkg["body"]
        )
        x, y = xy
        pad = pkg["court"] + pkg["tolerance"]
        obstacles.append(
            sh.box(x - w / 2 - pad, y - h / 2 - pad, x + w / 2 + pad, y + h / 2 + pad)
        )
    obstacles.extend(geometry(t) for t in rb.signals(files, "Mask1.gbr", regions=True))
    for k in files:
        if k.endswith(".drl"):
            obstacles.extend(geometry(t) for t in rb.signals(files, k))
    minimum = min(width, height)
    for ref, text in board["rules"]["port_labels"].items():
        p = parts[ref]
        (edge,) = board["rules"]["edge"][ref]
        side, distance, rot = edge
        assert (
            p["rot"] == rot
            and not p["bottom"]
            and 1 <= len(text) <= 12
            and text.strip() == text
        )
        a = int(side in ("left", "right"))
        offset = {
            "left": 960,
            "right": width - 960,
            "top": 960,
            "bottom": height - 960,
        }[side]
        assert (
            abs(
                p["at"][1 - a]
                - {"left": 0, "right": width, "top": 0, "bottom": height}[side]
            )
            == distance
        )
        (first,) = [site[3] for site in p["package"]["sites"] if site[0] == "1"]
        pin = rb.pose((*p["at"], 1, rot), *first)[0][a]
        origin = p["at"][a]
        half = len(text) * 440 - 110
        mid = (
            max(origin, pin + 500 + half)
            if pin < origin
            else min(origin, pin - 500 - half)
        )
        assert abs(mid - origin) + half <= p["package"]["body"][0] / 2

        def project(u, v):
            return (offset - v, u) if a else (u, offset + v)

        strokes = [
            (True, "round", 600, 600, project(pin, 0), None),
            *lettering(text, mid - half, 550, project),
        ]
        expected.update(strokes)
        cells = [geometry(t) for t in strokes]
        ink = sh.union_all(cells)
        if artwork is not None:
            artwork["tag"][ref] = ink
        rb.check(
            cells[0].distance(sh.union_all(cells[1:])) >= 200 - 1e-6,
            "E_PORT_SILK_DOT",
            ref,
        )
        rb.check(
            sh.box(300, 300, width - 300, height - 300).covers(ink),
            "E_PORT_SILK_EDGE",
            ref,
        )
        gap = min(sh.distance(ink, obstacles))
        rb.check(gap >= 200 - 1e-6, "E_PORT_SILK_BLOCKED", ref)
        minimum = min(minimum, gap)
        obstacles.append(ink)
    details = {}
    if board["rules"].get("port_pinout"):
        keys = board["rules"]["port_pinout"]
        split = isinstance(keys[0], list)
        groups = keys if split else [keys]
        flat = [v for group in groups for v in group]
        assert len(groups) <= 4 and 0 < len(flat) == len(set(flat)) <= 12
        assert len({board["rules"]["port_labels"][k] for k in flat}) == len(flat)
        guides = []
        for refs in groups:
            table, guide = pinout(
                board,
                parts,
                Counter(plotted) - expected,
                obstacles,
                refs,
                artwork=artwork,
            )
            expected.update(table)
            guides.append(guide)
            minimum = min(minimum, guide["gap_um"])
            obstacles.append(sh.box(*guide["rect_um"]))
        details["pinout"] = guides if split else guides[0]
    rb.check(Counter(plotted) == expected, "E_PORT_SILK_CONTENT")
    return dict(
        tags=len(board["rules"]["port_labels"]),
        ink_operations=len(plotted),
        stroke_um=180,
        clearance_um=round(float(minimum), 2),
        **details,
    )


def pinout(board, parts, extra, obstacles, refs, *, artwork=None):
    """Infer the table origin from unassigned draws, never the search algorithm."""
    rules = board["rules"]
    assert 1 <= len(refs) <= 12 and len(set(refs)) == len(refs)
    width, height = board["size"]
    for p in parts.values():
        pkg = p["package"]
        if pkg["source"].get("mating", {}).get("entry") == "edge":
            a, b = p["at"]
            length, depth = pkg["body"]
            reach = length / 2 + pkg["court"] + pkg["tolerance"]
            blocks = {
                0: (a - reach, 0, a + reach, b),
                180: (a - reach, b, a + reach, height),
                90: (a, b - reach, width, b + reach),
                270: (0, b - reach, a, b + reach),
            }
            obstacles.append(sh.box(*blocks[p["rot"]]))
    rows = []
    for key in refs:
        part = parts[key]
        pins = [site[0] for site in part["package"]["sites"]]
        assert 1 <= len(pins) <= 12 and pins == list(map(str, range(1, len(pins) + 1)))
        assert "NC" not in part["bind"].values()
        rows.append(
            [rules["port_labels"][key], *[part["bind"].get(i, "NC") for i in pins]]
        )
    assert len({row[0] for row in rows}) == len(rows)
    rows.insert(0, ["PORT", *map(str, range(1, max(map(len, rows))))])
    rb.check(bool(extra), "E_SILK_TABLE_MISSING")
    # A single horizontal draw sits between the title and pin rows.
    # Decode its endpoints from the layer, then verify the whole table.
    words = []
    x = 0
    for col in range(len(rows[0])):
        cells = [r[col] if col < len(r) else "" for r in rows]
        count = max(map(len, cells))
        for i, word in enumerate(cells):
            left = x if col == 0 else x + 2 * (count - len(word))
            line = 0 if not i else 10 + 9 * (i - 1)
            if word:
                words.append((word, left * 220, line * 220))
        x += 4 * count + 5
    wide = (x - 6) * 220
    matches = []
    for item in extra:
        dark, form, w, h, (u, v), tip = item
        if (dark, form, w, h, tip) != (True, "round", 180, 180, (u + wide - 180, v)):
            continue
        origin = u - 90
        top = v + 7 * 220 + 110
        sample = Counter([item])
        for word, dx, dy in words:
            sample.update(lettering(word, origin + dx, top - dy, lambda x, y: (x, y)))
        if sample <= extra:
            matches.append((origin, top, sample))
    rb.check(len(matches) == 1, "E_SILK_TABLE_CONTENT")
    origin, top, expected = matches[0]
    if artwork is not None:
        # The line and heading aren't signal rows. All strokes, including
        # headings, must still match the actual CAM operations exactly.
        for row, ref in enumerate(refs):
            line = (10 + row * 9) * 220
            artwork["row"][ref] = sh.union_all(
                [
                    geometry(t)
                    for word, dx, dy in words
                    if dy == line
                    for t in lettering(word, origin + dx, top - dy, lambda x, y: (x, y))
                ]
            )
    box = sh.box(origin, top - 220 * (15 + 9 * (len(refs) - 1)), origin + wide, top)
    gap = min(sh.distance(box, obstacles))
    rb.check(
        gap >= 500 - 1e-6
        and sh.box(2100, 2100, width - 2100, height - 2100).covers(box),
        "E_SILK_TABLE_ACCESS",
    )
    return expected, dict(
        rows=rows, rect_um=list(box.bounds), gap_um=round(float(gap), 3)
    )
