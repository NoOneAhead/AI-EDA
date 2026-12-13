"""Reproducible snapshot construction. Never writes into an existing library."""

from pathlib import Path
import re
from sheet import (
    ingest,
    checked,
    locate,
    unique,
    dump,
    atom,
    quantity,
    expression,
    curve,
    load,
)
from parts import mlcc, precision, option, junction, field, blank, page
from qualify import qualify

ROOT = Path(__file__).resolve().parent
REVISION = r"(?:SB[A-Z]{2}\d{3}[A-Z]|SCES\d+[A-Z]+|Generated \d+/\d+/\d+|Rev No: [\w.]+|Rev\. \d+|DS\d{8}[A-Z]|DS\d+ Rev \d+|Revision: [\w-]+|1-Jul-21)"


def inputs(raw, cache, manifest=None):
    sources = load(manifest or ROOT / "sources.json")
    docs, details = {}, {}
    for k, m in sources.items():
        checked(
            re.fullmatch(r"[a-zA-Z0-9._+-]+", k) and k not in (".", ".."), "source key"
        )
        p = ROOT / "facts" / Path(m["snapshot"]).name if "snapshot" in m else raw / k
        if not p.is_file():
            p = cache / m["sha256"] / "original"
        d = ingest(p, cache, m["pages"])
        checked(
            d["sha256"] == m["sha256"],
            "source changed, create a new reviewed revision: " + k,
        )
        docs[k] = d
        text = " ".join(z["text"] for p in d["pages"] for z in p["lines"])
        revision = re.search(REVISION, text)
        details[d["sha256"]] = dict(
            id=k,
            url=m["url"],
            manufacturer=m["manufacturer"],
            version=revision[0]
            if revision
            else m.get("reference", "web facts, revision unknown"),
            digest_of="normalized facts CSV" if "snapshot" in m else "PDF",
            bytes=m["size"],
        )
    return sources, docs, details


def variants(m, d, docs):
    key = m.get("profile")
    if key == "precision":
        return [precision(m, d, docs["ERA"], docs["panpdf"])]
    if key == "mlcc":
        return [mlcc(m, d)]
    if key == "option":
        return option(m, d)
    if key in ("led", "schottky"):
        return [junction(m, d)]
    return []


def regression(sources, docs):
    """Additional observations from old families. Do not qualify a family as an orderable device."""
    result = []

    def context(key, mpn, pkg, anchor):
        item = dict(
            format=1,
            revision="1.0.0",
            mpn=mpn,
            manufacturer=sources[key]["manufacturer"],
            family=sources[key]["family"],
            category=sources[key]["category"],
            package=pkg,
            status="parsed",
            lifecycle="unknown",
            order="rule_only",
            evidence=[anchor],
            pins=[],
            fields={},
            missing=["independent orientation and land review", "exact order row"],
            capabilities=["search"],
            model_level=0,
        )
        result.append(item)
        return item

    v = docs["CRCW08051K00FKEA"]
    a = unique(page(v, 1), r"^D12/\nCRCW0805\ne3$", label="Technical Specifications")
    c = context("CRCW08051K00FKEA", "CRCW08051K00FKEA", "R0805", a)
    for key, prefix, unit in [
        ("rated_w", "Rated dissipation,", "W"),
        ("rated_v", "Operating voltage,", "V"),
    ]:
        x = unique(
            page(v, 1),
            "^" + prefix + r"\n.*\n(?:[\d.]+ " + unit + r"\n){8}",
            label="Technical Specifications",
        )
        field(
            c,
            key,
            quantity(x["raw"].splitlines()[4]),
            x,
            "maximum",
            "P70 / Umax, third size column",
        )
    for key, mpn, pkg, pattern, condition in [
        (
            "ATtiny412-SSN",
            "ATtiny412-SSN",
            "SOIC8",
            r"^0-5 MHz @ ([\d.]+V - [\d.]+V)$",
            "0..5 MHz",
        ),
        (
            "STM32F405VGT6",
            "STM32F405VGT6",
            "LQFP100",
            r"^([\d.]+ V to [\d.]+ V) application supply.*$",
            "family features, options apply",
        ),
        (
            "DS5319",
            "STM32F103C8T6",
            "LQFP48",
            r"^STM32F103x8 \| ([\d.]+ to [\d.]+ V) \| LQFP48$",
            "DS5319 p10",
        ),
    ]:
        a = unique(docs[key], pattern, group=1)
        c = context(key, mpn, pkg, a)
        for n, y in zip(
            ("supply_min", "supply_max"), re.findall(r"[\d]+\.\d+", a["raw"])
        ):
            field(c, n, quantity(y + "V"), a, "recommended", condition)
        if key == "ATtiny412-SSN":
            hits = locate(
                page(docs[key], 18),
                r"^([1-8])\n(PA\d|GND|VDD)$",
                label="Table 5-2 SOIC-8",
            )
            start = unique(docs[key], r"^Table 5-2\..*Eight Pins$")["lines"][0]
            hits = [r for r in hits if r["lines"][0] > start]
            c["pins"] = sorted(
                [
                    dict(number=int(r["raw"][0]), name=r["raw"][2:], source=r)
                    for r in hits
                ],
                key=lambda x: x["number"],
            )
            checked(len(c["pins"]) == 8, "MCU table")
    for k in ("MLZ", "TDK"):
        a = unique(
            docs[k], r"^[A-Z]+\d[A-Z0-9]+ \| .+$", label="Electrical characteristics"
        )
        mpn, value, *attrs = a["raw"].split(" | ")
        c = blank(sources[k], mpn, a, "L0805" if k == "MLZ" else "C0805")
        q = expression(value)
        field(
            c,
            "nominal",
            q["nominal"],
            a,
            "nominal",
            attrs[0] if k == "MLZ" else "see product page",
        )
        field(c, "tolerance", q["plus"], a, "tolerance")
        if k == "MLZ":
            field(c, "dcr", quantity(attrs[1]), a, "typical")
            field(c, "dcr_max", quantity(attrs[2]), a, "maximum")
            field(c, "current", quantity(attrs[3]), a, "maximum", "50% inductance loss")
        else:
            field(c, "rated_v", quantity(attrs[0]), a, "maximum", "DC")
            field(c, "dielectric", attrs[1], a, "identity")
        c["missing"] = ["variant land review", "bias dependence"]
        result.append(c)
    return result


def index_entry(c, digest):
    entry = {
        k: c[k]
        for k in (
            "category",
            "manufacturer",
            "family",
            "package",
            "status",
            "lifecycle",
            "capabilities",
            "order",
            "revision",
        )
    }
    entry.update(
        sha256=digest,
        params={
            k: v[0].get("si", v[0].get("value"))
            for k, v in c["fields"].items()
            if len(v) == 1 and v[0]["state"] != "conflicting"
        },
    )
    return entry


def build(raw, cache, exe, out):
    checked(not out.exists(), "provide a new output directory")
    sources, docs, details = inputs(raw, cache)
    idx = dict(format=1, revision="0.9.0", parts={}, documents=details)
    rows = [c for k, m in sources.items() for c in variants(m, docs[k], docs)]
    reviews = load(ROOT / "review.json")["references"]
    for c in rows:
        for key, (expected, kind, number) in reviews.get(c["mpn"], {}).items():
            entries = c["fields"][key]
            checked(
                len(entries) == 1
                and entries[0]["si"] == expected
                and entries[0]["kind"] == kind
                and c["evidence"][entries[0]["evidence"]]["page"] == number,
                "independent review mismatch",
            )
            entries[0].update(
                state="verified_source", review="review.json#" + c["mpn"] + "/" + key
            )
        qualify(c, exe, out, details)
    for c in regression(sources, docs):
        if c["category"] == "inductor":
            qualify(c, exe, out, details)
        rows.append(c)
    for c in rows:
        mpn = c["mpn"]
        checked(mpn not in idx["parts"], "unresolved variant conflict")
        digest = dump(out / "records" / (mpn + ".json"), c)
        idx["parts"][mpn] = index_entry(c, digest)
    for spec in load(ROOT / "curves.json"):
        k = spec["document"]
        data = curve(cache / sources[k]["sha256"] / "original", spec)
        data["doc"] = sources[k]["sha256"]
        dump(out / "curves" / (spec["id"] + ".json"), data)
    atom(out / "index.sha256", (dump(out / "index.json", idx) + "\n").encode())
    return dict(
        status="staged",
        documents=len(docs),
        records=len(rows),
        fixtures=sum("test" in c for c in rows),
        qualified=sum(c["status"] == "qualified" for c in rows),
    )
