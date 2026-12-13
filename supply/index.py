"""Derived indexes. No supplier row grants design privileges."""

import sqlite3
import re
from pathlib import Path
from decimal import Decimal
from io_supply import check, unlock, digest, sha

FIELDS = (
    "supplier",
    "sku",
    "manufacturer",
    "mpn",
    "package",
    "category",
    "lifecycle",
    "stock",
    "price_micro",
    "currency",
    "quoted",
    "evidence",
)


def connect(path):
    db = sqlite3.connect(path)
    db.execute("pragma trusted_schema=OFF")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS product(
          supplier TEXT,sku TEXT,manufacturer TEXT,mpn TEXT,package TEXT,category TEXT,lifecycle TEXT,
          stock INTEGER,price_micro INTEGER,currency TEXT,quoted INTEGER,evidence TEXT,PRIMARY KEY(supplier,sku));
        CREATE TABLE IF NOT EXISTS param(brand TEXT,mpn TEXT,k TEXT,x REAL, PRIMARY KEY(brand,mpn,k)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS alternative(brand TEXT,mpn TEXT,other TEXT,grade TEXT, PRIMARY KEY(brand,mpn,other)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS info(k TEXT PRIMARY KEY,value TEXT);
        """)
    return db


def optimize(db):
    for key in (
        "mpn",
        "manufacturer,mpn",
        "package,mpn",
        "lifecycle,mpn",
        "category,package,mpn",
        "currency,price_micro",
        "stock",
    ):
        db.execute(
            f"CREATE INDEX IF NOT EXISTS ix_{key.replace(',', '_')} ON product({key})"
        )
    db.execute("CREATE INDEX IF NOT EXISTS ix_value ON param(k,x,brand,mpn)")
    db.commit()


INSERT = "INSERT OR REPLACE INTO product VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"


def refresh(db, lock):
    data = unlock(lock)
    prev = {
        (s, k): h for s, k, h in db.execute("SELECT supplier,sku,evidence FROM product")
    }
    old = db.execute("SELECT value FROM info WHERE k='sha'").fetchone()
    check(not prev or old, "catalog and market indexes must stay separate")
    changed = set()
    with db:
        seen = set()
        for v in data["offers"]:
            id = v["mpn"]
            c = data["catalog"][id]
            pair = v["supplier"], v["sku"]
            check(
                pair not in seen
                and (v["manufacturer"], v["package"])
                == (c["manufacturer"], c["package"]),
                "SKU identity",
            )
            seen.add(pair)
            h = digest([v, c])
            if prev.pop(pair, None) == h:
                continue
            changed.add(pair)
            db.execute(
                INSERT,
                (
                    *pair,
                    c["manufacturer"],
                    id,
                    c["package"],
                    c.get("category", "unknown"),
                    c["lifecycle"],
                    v["stock"],
                    int(Decimal(v["breaks"][0][1]) * 1000000) if v["breaks"] else None,
                    v["currency"],
                    v["quoted"],
                    h,
                ),
            )
        db.executemany("DELETE FROM product WHERE supplier=? AND sku=?", prev)
        if old != (lock["sha256"],):
            for table in ("alternative", "param"):
                db.execute("DELETE FROM " + table)
            for id, c in data["catalog"].items():
                for k, v in c.get("attributes", {}).items():
                    if isinstance(v, (float, int, str)) and re.fullmatch(
                        r"[-+.0-9eE]+", str(v)
                    ):
                        db.execute(
                            "INSERT INTO param VALUES(?,?,?,?)",
                            (c["manufacturer"], id, k, float(v)),
                        )
                for other in c.get("verified_alternatives", []):
                    db.execute(
                        "INSERT INTO alternative VALUES(?,?,?,?)",
                        (c["manufacturer"], id, other, "review"),
                    )
            db.execute("INSERT OR REPLACE INTO info VALUES('sha',?)", (lock["sha256"],))
    optimize(db)
    return dict(
        changed=len(changed), removed=len(prev), rows=len(seen), snapshot=lock["sha256"]
    )


def lookup(db, q):
    fields = q.get(
        "fields",
        ["supplier", "sku", "manufacturer", "mpn", "currency", "price_micro", "stock"],
    )
    check(bool(fields) and all(s in FIELDS for s in fields), "fields")
    cond = []
    args = []
    for k, v in q.items():
        if k in FIELDS:
            cond.append("p." + k + "=?")
            args.append(v)
        elif k == "prefix":
            cond.extend(["p.mpn>=?", "p.mpn<?"])
            args.extend([v, v + chr(0x10FFFF)])
        elif k == "contains":
            check(len(v) >= 3, "minimum fragment")
            cond.append("instr(p.mpn,?)>0")
            args.append(v)
        elif k == "ranges":
            for field, (a, b) in v.items():
                check(a <= b, "range order")
                if field in ("stock", "price_micro"):
                    if field == "price_micro":
                        check("currency" in q, "currency required")
                    cond.append("p." + field + " BETWEEN ? AND ?")
                    args.extend((a, b))
                else:
                    cond.append(
                        "EXISTS(SELECT 1 FROM param i WHERE i.brand=p.manufacturer AND i.mpn=p.mpn AND k=? AND x BETWEEN ? AND ?)"
                    )
                    args.extend((field, a, b))
        elif k == "alternative_to":
            check(isinstance(v, list) and len(v) == 2, "expected brand, MPN")
            cond.append(
                "p.mpn IN (SELECT other FROM alternative WHERE brand=? AND mpn=?)"
            )
            args.extend(v)
        elif k not in ("fields", "limit", "offset"):
            raise ValueError("unknown filter " + k)
    hint = (
        " INDEXED BY ix_category_package_mpn"
        if "category" in q and "package" in q
        else ""
    )
    stmt = (
        "SELECT "
        + ",".join(fields)
        + " FROM product p"
        + hint
        + " WHERE "
        + (" AND ".join(cond) or "1")
        + " ORDER BY mpn,supplier,sku LIMIT ? OFFSET ?"
    )
    args.extend([max(1, min(100, q.get("limit", 8))), max(0, q.get("offset", 0))])
    return [dict(zip(fields, r, strict=True)) for r in db.execute(stmt, args)]


def source(file):
    src = sqlite3.connect(
        Path(file).resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    )
    src.execute("pragma trusted_schema=OFF")
    check(
        src.execute(
            "SELECT type FROM sqlite_master WHERE name='jlc_components'"
        ).fetchone()
        == ("table",),
        "unknown adapter schema",
    )
    return src


def tiers(text):
    last = 0
    pairs = []
    for field in text.split(","):
        m = re.fullmatch(r"(\d+)-(\d*):([0-9.]+)", field)
        if not m or not re.fullmatch(r"\d+(?:\.\d{1,6})?", m[3]) or Decimal(m[3]) <= 0:
            return []
        if pairs and last + 1 != int(m[1]):
            return []
        last = int(m[2]) if m[2] else 0
        pairs.append([int(m[1]), m[3]])
    return pairs


def jlc_index(file, output):
    check(not Path(output).exists(), "choose fresh index")
    import hashlib

    with open(file, "rb") as f:
        stamp = hashlib.file_digest(f, "sha256").hexdigest()
    src = source(file)
    db = connect(output)
    try:

        def records():
            for sku, brand, mpn, pkg, cat, stock, text, when in src.execute(
                "SELECT lcsc,manufacturer,mfr,package,subcategory,stock,price,fetched_at FROM jlc_components ORDER BY lcsc"
            ):
                m = re.match(r"^1-\d*:([0-9]+(?:\.[0-9]{1,6})?)(?:,|$)", text)
                price = (
                    int(Decimal(m[1]) * 1000000) if m and Decimal(m[1]) > 0 else None
                )
                yield (
                    "JLCPCB",
                    "C" + str(sku),
                    brand,
                    mpn,
                    pkg,
                    cat,
                    "unknown",
                    stock,
                    price,
                    "USD",
                    when,
                    sha(text.encode()),
                )

        with db:
            db.executemany(INSERT, records())
            db.execute("INSERT INTO info VALUES('source',?)", (stamp,))
        optimize(db)
        count, brand, price = db.execute(
            "SELECT count(*),count(nullif(trim(manufacturer),'')),count(price_micro) FROM product"
        ).fetchone()
        unique = db.execute(
            "SELECT count(*) FROM (SELECT DISTINCT manufacturer,mpn FROM product WHERE trim(manufacturer)!='' AND trim(mpn)!='')"
        ).fetchone()[0]
        return dict(
            rows=count,
            brand_rows=brand,
            unique_branded_mpn=unique,
            price_rows=price,
            source_sha256=stamp,
            bytes=Path(output).stat().st_size,
            scope="third-party catalog only, no qualification",
            example=lookup(db, {"mpn": "TLV9002IDR"}),
        )
    finally:
        src.close()
        db.close()


def jlc_snapshot(q, exe):
    """Refresh only mappings a reviewer has approved in the source snapshot."""
    import json
    from io_supply import save, engine, lock
    import hashlib

    with open(q["file"], "rb") as f:
        stamp = hashlib.file_digest(f, "sha256").hexdigest()
    check(stamp == q["expected_source"], "catalog version changed")
    data = unlock(q["base"])
    src = source(q["file"])
    changed = []
    try:
        for row in data["offers"]:
            if row["supplier"] != "JLCPCB":
                continue
            code = row["sku"]
            check(re.fullmatch("C[0-9]+", code), "product code")
            record = src.execute(
                "select mfr,manufacturer,package,stock,price,fetched_at,attrition from jlc_components where lcsc=?",
                (int(code[1:]),),
            ).fetchone()
            check(
                record is not None
                and record[:3]
                == (row["mpn"], row["source_manufacturer"], row["source_package"]),
                "review changed product " + code,
            )
            _, _, _, stock, price, at, loss = record
            check(at >= row["quoted"], "older source " + code)
            attr = json.loads(loss)
            moq = max(
                [1]
                + [
                    int(attr.get(k) or 0)
                    for k in ("leastNumber", "leastPatchNumber", "minPurchaseNum")
                ]
            )
            values = dict(
                stock=stock,
                breaks=tiers(price),
                moq=moq,
                attrition=attr,
                quoted=at,
                availability="available" if stock else "unavailable",
            )
            check(values["breaks"], "review price tiers " + code)
            if any(row[k] != value for k, value in values.items()):
                row.update(
                    values,
                    price_state="estimated",
                    raw_sha256=digest(list(record)),
                    valid_until=None,
                )
                changed.append(code)
    finally:
        src.close()
    if changed:
        data.update(
            version=stamp,
            as_of=q["as_of"],
            scope="Historical JLCPCB and unchanged imported observations. Verify all pricing, dates, stock, fees, taxes and logistics.",
        )
    s = lock(data)
    engine(
        exe,
        "supply",
        "-",
        body=dict(
            op="stock_check",
            mpn=next(iter(data["catalog"])),
            as_of=q["as_of"],
            snapshot=s,
        ),
    )
    save(q["out"], s)
    return dict(sha256=s["sha256"], changed=changed, source=stamp)
