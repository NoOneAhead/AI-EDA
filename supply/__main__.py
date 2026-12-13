"""Local adapters for aieda supply. Never connects to ERP, supplier or checkout services."""

import argparse
import json
import sys
import sqlite3
from pathlib import Path
from io_supply import (
    ROOT,
    import_snapshot,
    load,
    delta,
    select_snapshot,
    engine,
    encode,
    check,
)
from workflow import snapshot, run, replay
from optimize import explore
import index


def dispatch(exe, op, q):
    if op in ("supplier_import", "inventory_import", "enterprise_import"):
        return import_snapshot(q, exe)
    if op == "supplier_snapshot":
        if "root" in q:
            return select_snapshot(q)
        if "other" in q:
            return delta(snapshot(q["snapshot"]), snapshot(q["other"]))
        s = snapshot(q["snapshot"])
        return dict(
            sha256=s["sha256"],
            suppliers=sorted(s["data"]["suppliers"]),
            offers=len(s["data"]["offers"]),
        )
    if op == "jlc_snapshot":
        return index.jlc_snapshot(q, exe)
    if op == "jlc_index":
        return index.jlc_index(q["file"], q["out"])
    if op in ("index", "lookup"):
        db = (
            index.connect(q["db"])
            if op == "index"
            else sqlite3.connect(
                Path(q["db"]).resolve().as_uri() + "?mode=ro", uri=True
            )
        )
        try:
            db.execute("pragma trusted_schema=OFF")
            if op == "index":
                return index.refresh(db, snapshot(q["snapshot"]))
            if "expected" in q:
                check(
                    db.execute(
                        "select value from info where k in ('sha','source')"
                    ).fetchone()
                    == (q["expected"],),
                    "unexpected index",
                )
            return index.lookup(db, q["filter"])
        finally:
            db.close()
    if op in ("price_lookup", "stock_check", "offer_search"):
        return engine(
            exe, "supply", "-", body=dict(q, op=op, snapshot=snapshot(q["snapshot"]))
        )
    if op == "alternate":
        return engine(exe, "component", encode(dict(q, op="find_alternative")).decode())
    if op == "compare_sourcing":
        return [dict(name=s["name"], result=run(exe, q | s)) for s in q["scenarios"]]
    if op == "replay":
        return replay(exe, q["file"])
    if op in ("cost_optimize", "repair_supply"):
        if "branches" not in q:
            q["branches"] = [
                {"keep": True},
                {"objective": q.get("policy", {}).get("objective", "cash")},
            ]
        return explore(exe, q)
    if op == "production_cost":
        check("rules" in q, "explicit pricing model required")
    if op in ("bom", "bom_cost", "procurement", "supply_risk", "production_cost"):
        return run(exe, q)
    raise ValueError("unknown supply operation")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("op")
    p.add_argument("json", help="file, JSON object or - for stdin")
    default = ROOT / "dist/aieda.exe"
    p.add_argument(
        "--exe",
        default=ROOT / "target/release/aieda.exe"
        if (ROOT / "Cargo.toml").is_file()
        else default,
    )
    args = p.parse_args()
    try:
        data = args.json
        q = (
            json.load(sys.stdin)
            if data == "-"
            else json.loads(data)
            if data.lstrip().startswith("{")
            else load(data)
        )
        result = dispatch(args.exe, args.op, q)
        sys.stdout.buffer.write(encode(result) + b"\n")
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        ArithmeticError,
        AttributeError,
        sqlite3.Error,
        OSError,
        ImportError,
    ) as e:
        sys.stdout.buffer.write(
            encode(dict(status="error", code="E_SUPPLY", error=str(e)[:480])) + b"\n"
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
