"""Untrusted, bounded input. Native PDF code is loaded only in the optional importer."""

import csv
import hashlib
import io
import json
import math
import os
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path

SCHEMA = 3
MAX_BYTES = 64 << 20
SECTIONS = {
    "absolute": r"absolute maximum ratings",
    "recommended": r"recommended operating conditions",
    "electrical": r"electrical characteristics",
    "switching": r"switching characteristics",
    "thermal": r"thermal (?:information|characteristics)",
    "mechanical": r"(?:mechanical information|package outline|dimensions|example board layout)",
    "typical": r"typical characteristics",
    "application": r"application (?:information|and implementation)",
    "ordering": r"(?:ordering information|package option addendum|packaging information)",
    "pins": r"pin (?:functions|configuration|assignments)",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked(test, why):
    if not test:
        raise ValueError(why)


def dump(path, obj):
    data = (
        json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    atom(path, data)
    return sha(data)


def atom(path, data):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def load(path):
    return json.loads(Path(path).read_bytes())


def clean(s):
    return re.sub(
        r"[\s\u00a0]+",
        " ",
        s.replace("\u200b", "").replace("−", "-").replace("–", "-").replace("µ", "μ"),
    ).strip()


def classify(s):
    label = re.sub(r"^(?:(?:table|section) )?[\d.\-]+\s*", "", clean(s).lower())
    for name, pattern in SECTIONS.items():
        if re.fullmatch(pattern + r"(?:\s*\(continued\))?", label):
            return name


class StaticHTML(HTMLParser):
    """No rendering, URLs, entity files or embedded actions."""

    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell, self.skip = [], [], [], 0

    def finish(self):
        if self.cell:
            s = clean(" ".join(self.cell))
            if s:
                self.row.append(s)
            self.cell = []

    def boundary(self, tag):
        if tag in ("th", "td", "tr", "div", "li", "p", "h1", "h2", "h3", "br", "title"):
            self.finish()
            if tag not in ("th", "td") and self.row:
                self.rows.append(self.row)
                self.row = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "iframe", "object", "svg", "template"):
            self.skip += 1
        if not self.skip:
            self.boundary(tag)

    def handle_endtag(self, tag):
        if not self.skip:
            self.boundary(tag)
        if tag in ("script", "style", "iframe", "object", "svg", "template"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, s):
        if not self.skip and s.strip():
            self.cell.append(s)


def annotate(lines):
    section = None
    for row in lines:
        t = row["text"]
        header = classify(t)
        if header:
            section = header
            row["kind"] = "heading"
        elif re.match(r"^(?:Figure|Fig\.|Table)\s+\d+", t, re.I):
            row["kind"] = "caption"
        elif re.match(r"^(?:\(\d+\)|\*\d+)", t):
            row["kind"] = "note"
        row["section"] = section
        refs = re.findall(r"(?:Table|Figure|Section|Fig\.)\s+[\d.-]+", t)
        if refs:
            row["refs"] = refs
    return lines


def pdf_page(page, tables=False, clip=None):
    box = page.rect
    checked(0 < box.width <= 20000 and 0 < box.height <= 20000, "page size")
    lines = []
    # Original stream order and block numbers are retained. No joining adjacent columns.
    for i, block in enumerate(page.get_text("dict", flags=0, clip=clip)["blocks"]):
        for line in block.get("lines", []):
            spans = line["spans"]
            raw = "".join(s["text"] for s in spans)
            if clean(raw):
                lines.append(
                    dict(
                        text=clean(raw),
                        raw=raw,
                        block=i,
                        bbox=[round(x, 2) for x in line["bbox"]],
                        font_pt=round(spans[0]["size"], 1),
                    )
                )
    checked(len(lines) <= 30000, "excessive text")
    result = dict(
        page=page.number + 1,
        size=[round(x, 2) for x in (box.width, box.height)],
        lines=annotate(lines),
        status="indexed" if lines else "unknown",
        rotation=page.rotation,
    )
    if not lines:
        result["reason"] = "no text layer, supply reviewed OCR or region"
    if tables:
        result["tables"] = []
        for t in page.find_tables(clip=clip).tables:
            cells = t.extract()
            result["tables"].append(
                dict(
                    bbox=list(t.bbox),
                    cells=cells,
                    merged_or_empty=any(None in r for r in cells),
                    status="unreviewed",
                )
            )
    return result


def ingest(file, cache, pages=None, tables=False, clip=None):
    file = Path(file)
    checked(
        file.is_file() and 0 < file.stat().st_size <= MAX_BYTES, "size or missing file"
    )
    data = file.read_bytes()
    key = sha(data)
    base = Path(cache) / key
    fmt = file.suffix.lower().lstrip(".")
    if data.startswith(b"%PDF-"):
        fmt = "pdf"
    checked(fmt in ("pdf", "csv", "html", "htm"), "unsupported document")
    meta = base / f"meta-{SCHEMA}.json"
    if meta.exists():
        obj = load(meta)
        checked(
            obj["sha256"] == key and obj["format"] == fmt and obj["schema"] == SCHEMA,
            "cache metadata mismatch",
        )
    else:
        if fmt == "pdf":
            import pymupdf

            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                checked(
                    not pdf.needs_pass and not pdf.is_repaired and 0 < len(pdf) <= 5000,
                    "encrypted, damaged or excessive pages",
                )
                obj = dict(
                    count=len(pdf), metadata=pdf.metadata, parser=pymupdf.VersionBind
                )
        else:
            obj = dict(count=1, metadata={}, parser="stdlib")
        obj.update(sha256=key, size=len(data), format=fmt, schema=SCHEMA)
        atom(base / "original", data)
        dump(meta, obj)
    wanted = list(
        dict.fromkeys(pages if pages is not None else range(1, obj["count"] + 1))
    )
    checked(
        len(wanted) <= 300
        and all(type(p) is int and 1 <= p <= obj["count"] for p in wanted),
        "select at most 300 existing pages",
    )
    if clip is not None:
        checked(
            len(clip) == 4
            and all(math.isfinite(x) for x in clip)
            and clip[2] > clip[0]
            and clip[3] > clip[1],
            "invalid region",
        )
    variant = sha(json.dumps([SCHEMA, tables, clip, obj["parser"]]).encode())[:16]
    pdf, hits, out = None, 0, []
    try:
        for n in wanted:
            fn = base / f"{n}-{variant}.json"
            if fn.exists():
                raw = fn.read_bytes()
                checked(
                    sha(raw) == fn.with_suffix(".sha256").read_text().strip(),
                    "page cache changed",
                )
                row = json.loads(raw)
                hits += 1
            elif fmt == "pdf":
                if pdf is None:
                    import pymupdf

                    pdf = pymupdf.open(stream=data, filetype="pdf")
                row = pdf_page(pdf[n - 1], tables, clip)
                atom(fn.with_suffix(".sha256"), (dump(fn, row) + "\n").encode())
            else:
                s = data.decode("utf-8-sig")
                if fmt == "csv":
                    cells = list(csv.reader(io.StringIO(s)))
                else:
                    parser = StaticHTML()
                    parser.feed(s)
                    parser.close()
                    parser.boundary("tr")
                    cells = parser.rows
                checked(0 < len(cells) <= 100000, "empty or large document")
                row = dict(
                    page=1,
                    lines=annotate(
                        [
                            dict(text=clean(" | ".join(r)), cells=r, row=i + 1)
                            for i, r in enumerate(cells)
                        ]
                    ),
                    status="indexed",
                )
                atom(fn.with_suffix(".sha256"), (dump(fn, row) + "\n").encode())
            checked(row["page"] == n, "page mismatch")
            out.append(row)
    finally:
        if pdf is not None:
            pdf.close()
    return {**obj, "pages": out, "cache_hits": hits}


def locate(doc, pattern, label=None, scope=None, group=0):
    """Declarative selectors are supplied by a trusted local recipe, never a document."""
    hits = []
    for p in doc["pages"]:
        lines = p["lines"]
        text = "\n".join(x["text"] for x in lines)
        for m in re.finditer(pattern, text, re.M):
            a, b = m.span(group)
            i = text.count("\n", 0, a)
            end = text.count("\n", 0, b)
            span = lines[i : end + 1]
            if scope and span[0]["section"] != scope:
                continue
            item = dict(
                raw=m[group],
                page=p["page"],
                lines=[i + 1, end + 1],
                doc=doc["sha256"],
                section=span[0]["section"],
                method="text",
                table=label,
            )
            if "bbox" in span[0]:
                boxes = [row["bbox"] for row in span]
                item["bbox"] = [
                    fn(col) for fn, col in zip((min, min, max, max), zip(*boxes))
                ]
            hits.append(item)
    return hits


def unique(doc, pattern, **kwargs):
    hits = locate(doc, pattern, **kwargs)
    checked(
        len(hits) == 1,
        f"expected one bounded match, got {len(hits)} for {pattern[:90]}",
    )
    return hits[0]


# The unit is part of the match. In particular mA, A and MA are distinct.
UNITS = {
    "V": "voltage",
    "A": "current",
    "F": "capacitance",
    "H": "inductance",
    "Ω": "resistance",
    "Hz": "frequency",
    "W": "power",
    "s": "time",
    "m": "length",
    "°C": "temperature",
    "%": "fraction",
    "dB": "gain",
    "ppm/K": "coefficient",
    "V/μs": "slew",
}
SCALE = {
    "": 1,
    "p": 1e-12,
    "n": 1e-9,
    "μ": 1e-6,
    "u": 1e-6,
    "m": 0.001,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
}
NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def quantity(raw, dim=None):
    s = (
        clean(raw)
        .replace("VDC", "V")
        .replace("Ohm", "Ω")
        .replace("Ω", "Ω")
        .replace("ppm/C", "ppm/K")
    )
    m = re.fullmatch(rf"({NUM})\s*([pnuμmkMG]?)({'|'.join(map(re.escape, UNITS))})", s)
    checked(m, "invalid quantity: " + raw)
    n, pre, u = m.groups()
    checked(not pre or u not in ("%", "°C", "ppm/K", "dB", "V/μs"), "invalid prefix")
    checked(not dim or UNITS[u] == dim, "dimension mismatch")
    value = float(n) * SCALE[pre] * {"%": 0.01, "ppm/K": 1e-6, "V/μs": 1e6}.get(u, 1)
    checked(math.isfinite(value), "nonfinite quantity")
    return dict(raw=raw, unit=pre + u, si=float(f"{value:.14g}"), dimension=UNITS[u])


def expression(text):
    s = clean(text).replace("+/-", "±")
    for pattern, keys in [
        (rf"({NUM})\s*(?:to|\.\.)\s*({NUM})\s*([^\s]+)", ("min", "max")),
        (rf"({NUM})\s*(\S+?)\s*\+([\d.]+)\s*/\s*-([\d.]+)\s*(%)", ("asymmetric",)),
        (rf"({NUM})\s*(\S+?)\s*±\s*([\d.]+)\s*(%)", ("symmetric",)),
    ]:
        if m := re.fullmatch(pattern, s):
            if len(keys) == 2:
                lo, hi, unit = m.groups()
                a, b = quantity(lo + unit), quantity(hi + unit)
                checked(a["si"] <= b["si"], "inverted range")
                return dict(min=a, max=b)
            a, unit, up, *rest = m.groups()
            return dict(
                nominal=quantity(a + unit),
                plus=quantity(up + "%"),
                minus=quantity((up if len(rest) == 1 else rest[0]) + "%"),
            )
    if m := re.fullmatch(r"(<=|>=|≤|≥|<|>)\s*(.+)", s):
        return {"operator": m[1], "bound": quantity(m[2])}
    return {"nominal": quantity(s)}


def table_fields(doc):
    """Explicit headers only. Never infer a missing condition or an implied unit."""
    result, skipped = [], []
    aliases = {
        "parameter": "name",
        "symbol": "name",
        "test conditions": "conditions",
        "condition": "conditions",
        "minimum": "min",
        "maximum": "max",
        "typical": "typ",
        "units": "unit",
        "part number": "mpn",
    }
    prev = None
    for page in doc["pages"]:
        tables = page.get("tables", [])
        if doc["format"] != "pdf":
            tables = [{"cells": [line["cells"] for line in page["lines"]]}]
        if not tables:
            skipped.append(
                dict(page=page["page"], reason=page.get("reason", "no detected table"))
            )
        for idx, t in enumerate(tables):
            headers, section = [], None
            for num, row in enumerate(t["cells"], 1):
                cells = [clean(str(s or "")) for s in row]
                loc = {"page": page["page"], "table": idx + 1, "row": num}
                if len([s for s in cells if s]) == 1:
                    s = next(s for s in cells if s)
                    if classify(s):
                        section = classify(s)
                        headers = []
                        if (
                            "continued" in s.lower()
                            and prev
                            and prev[:2] == (page["page"] - 1, section)
                        ):
                            headers = prev[2]
                        continue
                h = [aliases.get(s.lower(), s.lower()) for s in cells]
                if "name" in h or "unit" in h:
                    if len(set(h)) != len(h) or "" in h:
                        headers = []
                        skipped.append(dict(**loc, reason="ambiguous header"))
                    else:
                        headers = h
                        prev = (page["page"], section, h)
                    continue
                r = dict(zip(headers, cells))
                try:
                    checked(
                        len(headers) == len(cells) and r.get("name") and r.get("unit"),
                        "header or row",
                    )
                    values = {
                        a: quantity(r[a] + r["unit"])
                        for a in ("min", "typ", "max", "nominal")
                        if r.get(a) not in (None, "", "-", "—")
                    }
                    seq = [z["si"] for z in values.values()]
                    checked(seq and seq == sorted(seq), "bounds")
                    result.append(
                        dict(
                            **loc,
                            parameter=r["name"],
                            mpn=r.get("mpn"),
                            section=section,
                            conditions=r.get("conditions"),
                            values=values,
                            status="extracted",
                            guarantee=False,
                        )
                    )
                except ValueError as e:
                    skipped.append(dict(**loc, reason=str(e)))
    return dict(fields=result, unresolved=skipped)


def curve(file, recipe, overlay=None):
    """Extract a single unambiguous monotone-x vector path per labelled recipe."""
    import pymupdf

    box = recipe["box"]
    x0, y0, x1, y1 = box
    checked(
        x1 > x0 and y1 > y0 and recipe.get("label") and recipe.get("condition"),
        "axis/legend",
    )

    def convert(r, axis):
        lo, hi = recipe[axis]
        checked(0 <= r <= 1 and lo < hi, "outside calibrated axes")
        scale = recipe.get(axis + "_scale", "linear")
        if scale == "linear":
            return lo + (hi - lo) * r
        checked(scale == "log" and lo > 0, "unknown scale")
        return lo * (hi / lo) ** r

    with pymupdf.open(filetype="pdf", stream=Path(file).read_bytes()) as pdf:
        checked(
            not pdf.needs_pass
            and not pdf.is_repaired
            and 1 <= recipe["page"] <= len(pdf) <= 5000,
            "invalid curve page",
        )
        page = pdf[recipe["page"] - 1]
        candidates = []
        for d in page.get_drawings():
            if d["type"] != "s" or len(d["items"]) < 2:
                continue
            if "color" in recipe and list(d["color"] or []) != recipe["color"]:
                continue
            pts = []
            for kind, *item in d["items"]:
                if kind != "l" or (pts and pts[-1] != item[0]):
                    pts = []
                    break
                pts.extend(item if not pts else item[1:])
            if pts and all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in pts):
                candidates.append(pts)
        checked(len(candidates) == 1, "unknown vector path or overlapping traces")
        xy = candidates[0]
        if xy[0].x > xy[-1].x:
            xy.reverse()
        checked(all(a.x < b.x for a, b in zip(xy, xy[1:])), "nonfunctional trace")
        pts = [
            [convert((p.x - x0) / (x1 - x0), "x"), convert((y1 - p.y) / (y1 - y0), "y")]
            for p in xy
        ]
        if overlay:
            checked(page.rect.width * page.rect.height < 4e6, "render size")
            page.draw_polyline(xy, color=(0, 0.6, 0.45), width=1.4)
            page.get_pixmap(clip=box, matrix=pymupdf.Matrix(2, 2)).save(str(overlay))
    return dict(
        points=pts,
        calibration=recipe,
        kind="curve",
        guaranteed=False,
        domain=[pts[0][0], pts[-1][0]],
        half_pt_axis_fraction=[0.5 / (x1 - x0), 0.5 / (y1 - y0)],
    )


def interpolate(c, x):
    pts = c["points"]
    checked(pts[0][0] <= x <= pts[-1][0], "extrapolation prohibited")
    for (a, b), (d, e) in zip(pts, pts[1:]):
        if a <= x <= d:
            spec = c["calibration"]
            k = (
                math.log(x / a) / math.log(d / a)
                if spec.get("x_scale") == "log"
                else (x - a) / (d - a)
            )
            return b * (e / b) ** k if spec.get("y_scale") == "log" else b + k * (e - b)


def evidence_region(cache, doc, number, bbox, dest):
    """Render only an explicitly requested PDF evidence region from its pinned original."""
    import pymupdf

    checked(re.fullmatch(r"[a-f0-9]{64}", doc), "document hash")
    original = Path(cache) / doc / "original"
    checked(original.stat().st_size <= MAX_BYTES, "file size")
    data = original.read_bytes()
    checked(sha(data) == doc and data.startswith(b"%PDF-"), "expected original PDF")
    checked(len(bbox) == 4 and all(math.isfinite(x) for x in bbox), "invalid bbox")
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        checked(
            not pdf.is_repaired
            and not pdf.needs_pass
            and type(number) is int
            and 1 <= number <= len(pdf) <= 5000,
            "invalid page",
        )
        page = pdf[number - 1]
        rect = pymupdf.Rect(bbox)
        checked(
            rect.is_valid and not rect.is_empty and not rect.is_infinite, "empty bbox"
        )
        rect = (rect * page.rotation_matrix) & page.rect
        checked(
            not rect.is_empty
            and max(rect.width, rect.height) <= 2048
            and rect.get_area() <= 2_000_000,
            "region outside budget",
        )
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(2, 2), clip=rect, alpha=False, annots=False
        )
        png = pix.tobytes("png")
    checked(dest.suffix.lower() == ".png", "expected PNG path")
    with dest.open("xb") as target:
        target.write(png)
    return dict(
        doc=doc,
        page=number,
        bbox=bbox,
        width_px=pix.width,
        height_px=pix.height,
        sha256=sha(png),
        status="rendered",
    )
