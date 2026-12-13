"""python knowledge OP [JSON or -]. Offline, no commands from imported content."""

import json
from contextlib import redirect_stdout
import sys
from pathlib import Path
import sheet
import parts
import build
import store
import qualify

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "library/knowledge"


def dispatch(op, q):
    cache = Path(q.get("cache", ROOT / "build/documents"))
    if op == "evidence_region":
        return sheet.evidence_region(
            cache, q["doc"], q["page"], q["bbox"], Path(q["png"])
        )
    if op == "decode":
        return parts.decode(q["mpn"])
    if op == "quantity":
        return sheet.expression(q["text"])
    if op == "build_library":
        return build.build(
            Path(q["raw"]), cache, Path(q["exe"]).resolve(), Path(q["out"])
        )
    if op in ("catalog_search", "index", "lock", "update_component", "impact"):
        db = store.connect(q["db"])
        try:
            if op == "catalog_search":
                return store.search(db, q["query"])
            if op == "impact":
                return list(
                    db.execute(
                        "SELECT design,sha FROM dependency WHERE mpn=?", (q["mpn"],)
                    )
                )
            if op == "update_component":
                return store.delta(db, Path(q["old"]), Path(q["new"]))
            path = Path(q.get("library", LIB))
            if op == "lock":
                return store.lock_design(db, path, Path(q["design"]))
            return store.refresh(db, path)
        finally:
            db.close()
    if op in ("activate", "rollback"):
        return store.activate(Path(q["root"]), q["name"], q["sha256"])
    if op in (
        "validate_component",
        "extract_package",
        "extract_pins",
        "build_component",
        "qualify_component",
    ):
        path = Path(q.get("library", LIB))
        idx = store.snapshot(path)
        mpn = q["mpn"]
        c = store.verify(path, mpn, idx["parts"][mpn])
        if op == "extract_pins":
            return dict(pins=c["pins"], view=c.get("orientation", "unknown"))
        if op == "extract_package":
            return dict(
                land=c.get("land"), geometry=c.get("geometry"), status=c["status"]
            )
        if op == "build_component":
            model = qualify.fixture(c)
            return model[0] if model else dict(status="unknown", reason=c["missing"])
        if "test" in c:
            qualify.validate(c)
            if op == "qualify_component":
                test = qualify.fixture(c)
                sheet.checked(
                    test[0] == sheet.load(path / "fixtures" / (mpn + ".circuit")),
                    "fixture recompile",
                )
                r = qualify.run(q["exe"], "sim", path / "fixtures" / (mpn + ".circuit"))
                value = (
                    r["metrics"]["v:out"] if r["op"] == "dc" else r["waveform"][0][1]
                )
                sheet.checked(
                    r["status"] == "pass"
                    and abs(value - test[1]) <= max(1e-10, 1e-5 * abs(test[1])),
                    "fixture mismatch",
                )
        elif op == "qualify_component":
            raise ValueError("no behavior model")
        return dict(
            status=c["status"], capabilities=c["capabilities"], missing=c["missing"]
        )
    if op in (
        "datasheet_import",
        "document_inspect",
        "extract_parameters",
        "parse_component",
    ):
        pages = q.get("pages", [] if op == "datasheet_import" else [1])
        d = sheet.ingest(
            q["file"],
            cache,
            pages,
            q.get("tables", op == "extract_parameters"),
            q.get("region"),
        )
        if op == "document_inspect":
            rows = [
                (p["page"], i + 1, l)
                for p in d["pages"]
                for i, l in enumerate(p["lines"])
                if q.get("find", "").casefold() in l["text"].casefold()
            ]
            return dict(
                document=d["sha256"],
                hits=len(rows),
                excerpt=rows[: q.get("limit", 4)],
                unresolved=[p["page"] for p in d["pages"] if p["status"] == "unknown"],
            )
        if op == "parse_component":
            # Untrusted user document only produces a draft. No automatic promotion or executable paths.
            profile = q["profile"]
            meta = sheet.load(build.ROOT / "sources.json")[profile]
            sheet.checked(
                meta["profile"] in ("option", "mlcc", "led", "schottky"),
                "unsupported standalone profile",
            )
            d = sheet.ingest(q["file"], cache, meta["pages"])
            rows = build.variants(meta, d, {})
            for r in rows:
                r.update(status="draft", order="unconfirmed", capabilities=["search"])
            return dict(status="draft", records=rows)
        if op == "extract_parameters":
            result = sheet.table_fields(d)
            return dict(
                document=d["sha256"],
                status="extracted" if result["fields"] else "unknown",
                **result,
            )
        return {k: v for k, v in d.items() if k != "pages"} | dict(
            indexed=[p["page"] for p in d["pages"]]
        )
    if op == "extract_curves":
        if "file" in q:
            p = Path(q["file"])
            sheet.checked(p.stat().st_size <= sheet.MAX_BYTES, "file size")
            if output := q.get("overlay"):
                sheet.checked(
                    not Path(output).exists() and Path(output).suffix.lower() == ".png",
                    "choose a new PNG",
                )
            c = sheet.curve(p, q["calibration"], q.get("overlay"))
        else:
            spec = next(
                s for s in sheet.load(build.ROOT / "curves.json") if s["id"] == q["id"]
            )
            c = sheet.load(LIB / "curves" / (spec["id"] + ".json"))
        return (
            dict(
                value=sheet.interpolate(c, q["x"]), domain=c["domain"], guaranteed=False
            )
            if "x" in q
            else c
        )
    raise ValueError("unsupported operation")


if __name__ == "__main__":
    try:
        raw = sys.argv[2] if len(sys.argv) > 2 else "-"
        q = json.loads(sys.stdin.read() if raw == "-" else raw)
        # Libraries may emit advisory text. Reserve stdout for exactly one JSON response.
        with redirect_stdout(sys.stderr):
            answer = dispatch(sys.argv[1], q)
        if "out_json" in q:
            f = Path(q["out_json"])
            sheet.checked(not f.exists(), "choose new file")
            digest = sheet.dump(f, answer)
            answer = dict(status="saved", sha256=digest)
        print(
            json.dumps(
                answer, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        )
    except Exception as exc:
        print(
            json.dumps(
                dict(status="unknown", reason=str(exc)[:400], error=type(exc).__name__)
            )
        )
        sys.exit(1)
