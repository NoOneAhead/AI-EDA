"""Optional offline Document IR. Recipes are trusted local JSON, documents remain passive bytes."""

import argparse
import difflib
import json
import math
import re
from pathlib import Path

import sheet
from component21 import digest, dump, passive, read, require, save, sha


def document(path, cache, query):
    path = Path(path)
    ext = path.suffix.lower()
    require(path.is_file() and 0 < path.stat().st_size <= 80000000, "size")
    if ext in (".pdf", ".htm", ".html", ".csv") or path.read_bytes()[:5] == b"%PDF-":
        d = sheet.ingest(
            path,
            cache,
            pages=query.get("pages"),
            tables=query.get("tables", False),
            clip=query.get("bbox"),
        )
        if d["format"] in ("csv", "htm", "html"):
            for page in d["pages"]:
                page["tables"] = [
                    dict(
                        cells=[
                            line["cells"] for line in page["lines"] if "cells" in line
                        ]
                    )
                ]
        if d["format"] == "pdf" and (
            query.get("geometry") or query.get("ocr") or query.get("image")
        ):
            import fitz

            with fitz.open(path) as pdf:
                for p in d["pages"]:
                    page = pdf[p["page"] - 1]
                    box = fitz.Rect(query["bbox"]) if "bbox" in query else page.rect
                    if query.get("geometry"):
                        p["links"] = [
                            dict(
                                rect=list(a["from"]),
                                uri=a.get("uri"),
                                page=a.get("page"),
                            )
                            for a in page.get_links()
                        ]
                        p["vectors"] = [
                            dict(
                                box=list(a["rect"]),
                                width=a["width"],
                                segments=len(a["items"]),
                            )
                            for a in page.get_drawings()
                            if box.intersects(a["rect"])
                        ]
                        p["images"] = [a["bbox"] for a in page.get_image_info()]
                        p["chars"] = [
                            [c["c"], c["bbox"]]
                            for b in page.get_text("rawdict", clip=box, flags=0)[
                                "blocks"
                            ]
                            for line in b.get("lines", [])
                            for s in line["spans"]
                            for c in s["chars"]
                        ]
                    if query.get("ocr") and not p["lines"]:
                        words = page.get_text(
                            "words", textpage=page.get_textpage_ocr(dpi=200, full=True)
                        )
                        p["lines"] = [
                            dict(text=w[4], bbox=w[:4], method="ocr", review="required")
                            for w in words
                            if box.intersects(fitz.Rect(w[:4]))
                        ]
                    if query.get("image"):
                        require(box.get_area() * 9 < 30000000, "review image budget")
                        f = (
                            Path(cache)
                            / d["sha256"]
                            / f"page{p['page']}-{sha(str(box))[:10]}.png"
                        )
                        page.get_pixmap(matrix=fitz.Matrix(3, 3), clip=box).save(f)
                        p["image"] = str(f)
        return d
    require(
        ext in (".txt", ".json", ".ibs", ".ibis", ".ts")
        or re.fullmatch(r"\.s\d{1,3}p", ext),
        "unsupported format",
    )
    content = path.read_text(encoding="utf-8-sig")
    if ext == ".json":
        content = json.dumps(json.loads(content), ensure_ascii=False, indent=1)
    meta = {}
    if ext in (".ibs", ".ibis"):
        meta["bindings"] = re.findall(
            r"(?mi)^\[(Component|Model|Pin|Package)\]\s*([^\r\n]*)", content
        )
    if ext.startswith(".s") or ext == ".ts":
        meta["option"] = re.findall(r"(?m)^#.*$", content)
    d = dict(
        sha256=digest(path),
        format=ext,
        count=1,
        metadata=meta,
        pages=[
            dict(
                page=1,
                lines=sheet.annotate(
                    [
                        dict(text=t, raw=t, block=i)
                        for i, t in enumerate(content.splitlines())
                        if t.strip()
                    ]
                ),
            )
        ],
    )
    save(Path(cache) / d["sha256"] / "text21.json", d)
    return d


def stream(p):
    s = ""
    spans = []
    for i, line in enumerate(p["lines"]):
        a = " ".join(line["text"].split())
        if not a:
            continue
        if s:
            s += " "
        spans.append((len(s), len(s) + len(a), i, line.get("bbox")))
        s += a
    return s, spans


def occurrences(doc, pattern, pages=None):
    for p in doc["pages"]:
        if pages and p["page"] not in pages:
            continue
        s, spans = stream(p)
        for m in re.finditer(pattern, s):
            q = [a for a in spans if a[1] > m.start() and a[0] < m.end()]
            boxes = [a[3] for a in q if a[3]]
            if not q:
                continue
            rect = (
                [
                    round(fn(a[i] for a in boxes), 3)
                    for i, fn in enumerate([min, min, max, max])
                ]
                if boxes
                else None
            )
            yield (
                m,
                dict(
                    sha256=doc["sha256"],
                    page=p["page"],
                    bbox=rect,
                    lines=[q[0][2], q[-1][2]],
                    match_sha=sha(m[0]),
                    method="native text span",
                    confidence="pattern match; independent review required",
                ),
            )


def unique(doc, spec):
    rows = list(occurrences(doc, spec["regex"], [spec["page"]]))
    require(len(rows) == 1, (spec["page"], spec["regex"], len(rows)))
    return rows[0]


def map_pins(doc, table):
    """Pin table can repeat on successive pages. A repeat with another function is an alias only when declared."""
    pins = {}
    seen = set()
    evidence = []
    aliases = table["names"]
    role = table["roles"]
    for m, ref in occurrences(doc, table["regex"], table["pages"]):
        raw = m["label"]
        n = m["number"]
        if n in ("-", "—", "–"):
            continue
        require(raw in aliases, "unknown pin " + raw)
        name = aliases[raw]
        role_key = role[name]
        i = int(table.get("exceptions", {}).get(n, n))
        if i in pins:
            require(
                table.get("merge", False) and pins[i]["role"] == role_key,
                "duplicate pad",
            )
            if name not in pins[i]["functions"]:
                pins[i]["functions"].append(name)
        else:
            item = dict(
                number=i,
                name=name if name not in seen else f"{name}_{i}",
                role=role_key,
                logical=name,
                alias=raw,
                functions=[name],
                **table.get("properties", {}).get(name, {}),
            )
            if item.get("must_float") or item.get("forbidden"):
                require(role_key == "nc", "NC must not connect")
            pins[i] = item
            seen.add(name)
        evidence.append(dict(ref, pin=i))
    require(
        sorted(pins) == list(range(1, table["count"] + 1)), "incomplete physical table"
    )
    require(table.get("view") == "top", "bottom view needs explicit transform")
    return [pins[i] for i in sorted(pins)], evidence


def derive(doc, r):
    require(doc["sha256"] == r["sha256"], "source revision changed")
    sources = []

    def source(ref):
        sources.append(dict(ref, url=r["url"], version=r["version"]))

    ident, ev = unique(doc, r["identity"])
    require(
        ident["order"] == r["order_key"] and r["mpn"].startswith(ident["order"]),
        "wrong suffix or family",
    )
    if ident["order"] != r["mpn"]:
        require(
            any(
                x.get("order") == r["mpn"]
                and x.get("sku")
                and re.fullmatch("[a-f0-9]{64}", x.get("sha256", ""))
                for x in r.get("references", [])
            ),
            "family key requires full ordering evidence",
        )
    source(dict(ev, field="order"))
    params = {}
    for f in r["fields"]:
        m, loc = unique(doc, f)
        for j, spec in spec_items(f):
            a = m[j]
            if isinstance(spec, list):
                k, factor = spec
                value = round(float(a) * factor, 15)
                require(math.isfinite(value), k)
            else:
                k = spec
                value = a
            require(k not in params, "condition collision")
            params[k] = value
            source(dict(loc, field=k, condition=f["condition"]))
    if "pins" in r:
        pins, refs = map_pins(doc, r["pins"])
        for ref in refs:
            source(ref)
    else:
        require(
            r["category"] in ("capacitor", "inductor", "resistor"), "missing pin table"
        )
        pins = passive()
    if "drawing" in r:
        spec = r["drawing"]
        m, ev = unique(doc, spec)
        source(dict(ev, field="geometry"))
        geo = spec["template"].format(**m.groupdict())
    else:
        geo = r["geometry"]
    q = dict(
        mpn=r["mpn"],
        maker=r["maker"],
        family=r["family"],
        suffix=r["suffix"],
        category=r["category"],
        package=r["package"],
        dataset=r.get("dataset", "import"),
        pins=pins,
        sources=sources + r.get("references", []),
        parameters=params,
        geometry=geo,
        conditions={
            k if isinstance(k, str) else k[0]: f["condition"]
            for f in r["fields"]
            for _, k in spec_items(f)
        },
        lifecycle=r.get("lifecycle", "unknown"),
    )
    for k in (
        "dimensions",
        "constraints",
        "supply_mv",
        "models",
        "route_keepout_um",
        "contract",
    ):
        if k in r:
            q[k] = r[k]
    if r["category"] == "capacitor":
        params["value"] = params.pop("cap_code")
        params["cap_f"] = (
            float(params["value"][:-2]) * {"uF": 1e-6, "nF": 1e-9}[params["value"][-2:]]
        )
        params["cap_f"] = round(params["cap_f"], 15)
        q["contract"] = dict(
            kind="capacitor", cap_f=params["cap_f"], rated_v=params["rated_v"]
        )
        params.update(effective_f=None, bias_factor=None, esr_ohm=None)
    elif r["category"] == "inductor":
        params.update(
            reference_c=r["reference_c"],
            tolerance=r["tolerance"],
            value=f"{params['l_h'] * 1e6:g}uH",
            core_w=None,
        )
        if r.get("synthesis"):
            q["contract"] = dict(
                kind="inductor",
                rated_a=params["irp_40k_a"],
                bias_a=params["isat_typ_a"],
                basis=r["basis"],
            )
    elif r["category"] == "sync":
        params["feedback_v"] = [params["feedback_min_v"], params["feedback_max_v"]]
    elif r["category"] == "ldo":
        params["vout_mv"] = round(r["contract"]["out_v"] * 1000)
    params.setdefault("value", r["mpn"])
    return q


def spec_items(f):
    return f["map"].items()


def browse(d, q):
    op = q.get("op", "inspect")
    if op == "inspect" and not q.get("detail") and not ("text" in q or "section" in q):
        return {k: v for k, v in d.items() if k != "pages"} | {
            "pages": [
                [p["page"], len(p["lines"]), p.get("status"), p.get("image")]
                for p in d["pages"]
            ]
        }
    if op in ("missing", "conflicts", "conditions", "package"):
        recipe = q["recipe"]
        require(recipe["sha256"] == d["sha256"], "source revision changed")
        found = []
        missing = []
        conflicts = []
        specs = [("order", recipe["identity"])]
        if "drawing" in recipe:
            specs.append(("geometry", recipe["drawing"]))
        for item in recipe["fields"]:
            specs.append(("field", item))
        for kind, f in specs:
            if op == "package" and kind != "geometry":
                continue
            records = list(occurrences(d, f["regex"], [f["page"]]))
            for key, label in f.get("map", {None: kind}).items():
                field = label if isinstance(label, str) else label[0]
                if q.get("field", field) != field:
                    continue
                evidence = [
                    dict(
                        location=ev,
                        captured=m[key] if key is not None else m.groupdict(),
                    )
                    for m, ev in records
                ]
                row = dict(
                    field=field,
                    page=f["page"],
                    condition=f.get("condition"),
                    evidence=evidence[:10],
                    count=len(records),
                )
                if len(records) == 0:
                    missing.append(row)
                elif len(records) > 1:
                    conflicts.append(row)
                else:
                    found.append(row)
        if op == "missing":
            return missing
        if op == "conflicts":
            return conflicts
        return dict(
            matches=found,
            missing=missing,
            ambiguous=conflicts,
            review="recipe spans only, no eligibility",
        )
    if op == "pins":
        return map_pins(d, q["table"])
    if op == "extract" and "recipe" in q:
        return derive(d, q["recipe"])
    if op == "tables":
        result = []
        for p in d["pages"]:
            for t in p.get("tables", []):
                cells = t["cells"]
                if (
                    cells
                    and result
                    and cells[0] == result[-1]["cells"][0]
                    and p["page"] == result[-1]["pages"][-1] + 1
                ):
                    result[-1]["cells"].extend(cells[1:])
                    result[-1]["pages"].append(p["page"])
                else:
                    result.append(
                        dict(cells=list(cells), pages=[p["page"]], status="unreviewed")
                    )
        return result
    if "text" in q:
        return [
            dict(ref, text=m[0][:300])
            for m, ref in occurrences(d, re.escape(q["text"]))
        ][:100]
    if "section" in q:
        return [
            [p["page"], line]
            for p in d["pages"]
            for line in p["lines"]
            if q["section"] in str(line.get("section", ""))
        ][:200]
    require(op == "inspect", "unknown operation or incomplete query")
    return d


def batch(file, cache, output):
    jobs = read(file)
    summary = []
    for q in jobs:
        try:
            if q.get("op") == "tables":
                q["tables"] = True
            d = document(q["file"], cache, q)
            row = browse(d, q)
            dest = Path(output) / (sha(dump(q)) + ".json")
            save(dest, row)
            summary.append(
                dict(
                    path=str(dest),
                    sha256=digest(dest),
                    hits=d.get("cache_hits", 0),
                    status="draft",
                )
            )
        except Exception as e:
            summary.append(
                dict(file=q.get("file"), status="blocked", reason=str(e)[:280])
            )
        save(Path(output) / "batch.json", summary)
    return summary


def supplement(d, q):
    require(
        q.get("origin") in ("inferred", "manufacturer")
        and 0 <= q["confidence"] <= 1
        and q["field"],
        "review metadata",
    )
    require(q["document"] == d["sha256"] and q["text"], "source mismatch")
    refs = list(occurrences(d, re.escape(q["text"]), [q["page"]]))
    require(len(refs) == 1, "ambiguous evidence")
    return dict(status="isolated_draft", claim=q, evidence=refs[0][1], eligible=False)


if __name__ == "__main__":
    import sys

    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("query")
    ap.add_argument("--cache", default="build/doc21")
    ap.add_argument("--output", default="build/drafts21")
    args = ap.parse_args()
    q = json.loads(sys.stdin.read() if args.query == "-" else args.query)
    op = q.get("op")
    if op == "batch":
        v = batch(args.file, args.cache, args.output)
    elif op == "curves":
        from plots21 import extract

        v = extract(args.file, q["recipe"], args.output)
    else:
        if op == "tables":
            q["tables"] = True
        d = document(args.file, args.cache, q)
        if op == "compare":
            a, b = (
                [line["text"] for p in x["pages"] for line in p["lines"]]
                for x in (d, document(q["other"], args.cache, q))
            )
            v = list(difflib.unified_diff(a, b, n=1))[:300]
        elif op == "draft":
            v = supplement(d, q)
            save(Path(args.output) / (sha(dump(v)) + ".json"), v)
        else:
            v = browse(d, q)
    print(dump(v))
