"""Locked local evidence, import adapters and design to BOM bindings."""

import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "library"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def encode(v):
    return json.dumps(
        v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(v):
    return sha(encode(v))


def load(file):
    return json.loads(Path(file).read_bytes())


def save(file, v, replace=False):
    p = Path(file)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = encode(v) + b"\n"
    if replace:
        with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
            f.write(data)
        os.replace(f.name, p)
    else:
        with p.open("xb") as f:
            f.write(data)
    return sha(data)


def engine(exe, *args, body=None, timeout=240):
    r = subprocess.run(
        [str(Path(exe).resolve()), *map(str, args)],
        input=encode(body) if body is not None else None,
        capture_output=True,
        timeout=timeout,
    )
    check(not r.returncode, (r.stdout or r.stderr)[:360].decode("utf8", "replace"))
    return json.loads(r.stdout)


def tables(path):
    p = Path(path)
    if p.suffix.lower() == ".json":
        rows = load(p)
        check(isinstance(rows, list), "expected JSON row array")
        return rows
    if p.suffix.lower() == ".xlsx":
        import openpyxl

        book = openpyxl.load_workbook(
            p, read_only=True, data_only=False, keep_links=False
        )
        try:
            cells = book.active.iter_rows(values_only=True)
            header = next(cells)
            check(len(header) == len(set(header)) and all(header), "spreadsheet header")
            return [dict(zip(header, r, strict=True)) for r in cells]
        finally:
            book.close()
    with p.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        check(
            reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
            "duplicate CSV field",
        )
        return list(reader)


def csv_out(path, rows):
    with Path(path).open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        for row in rows:

            def val(x):
                if isinstance(x, (list, dict)):
                    return encode(x).decode()
                if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")):
                    return "'" + x
                return x

            writer.writerow({k: val(v) for k, v in row.items()})


def catalog(lib=LIB):
    out = {}
    for folder in (lib, lib / "knowledge/devices", lib / "options/devices"):
        for file in sorted(folder.glob("*.json")):
            v = load(file)
            id = v["mpn"]
            key = sha(file.read_bytes())
            check(
                key == file.with_suffix(".sha256").read_text().strip()
                and id == file.stem
                and id not in out,
                "catalog lock " + id,
            )
            model = (
                folder.parent / "electrical" / file.name
                if folder != lib
                else lib / "electrical" / file.name
            )
            grade = {}
            if model.exists():
                check(
                    sha(model.read_bytes())
                    == model.with_suffix(".sha256").read_text().strip(),
                    "model digest",
                )
                for k, value in load(model).get("parameters", {}).items():
                    if k in (
                        "rated_v",
                        "tolerance",
                        "tcr_bound",
                        "dielectric",
                        "rated_w",
                        "temperature_c",
                    ):
                        grade[k] = str(value)
            out[id] = dict(
                manufacturer=v["manufacturer"],
                package=v["package"],
                device=key,
                value=v.get("parameters", {}).get("value", id),
                grade=grade,
                pins=len(v["pins"]),
                status="unknown",
                lifecycle="unknown",
            )
    return out


def lock(data):
    return {"sha256": digest(data), "data": data}


def unlock(v):
    if isinstance(v, (str, Path)):
        v = load(v)
    check(digest(v["data"]) == v["sha256"], "snapshot digest mismatch")
    return v["data"]


def rows_from(path, kind, parts):
    for raw in tables(path):
        row = {k: v for k, v in raw.items() if v is not None and v != ""}
        check(None not in row, "malformed row")
        for k in (
            "on_hand",
            "reserved",
            "safety",
            "minimum",
            "in_transit",
            "stock",
            "moq",
            "multiple",
            "quoted",
            "valid_until",
            "days",
            "tax_ppm",
            "duty_ppm",
        ):
            if k in row:
                check(str(row[k]).isdigit(), "natural number " + k)
                row[k] = int(row[k])
        if kind == "offers":
            for k in ["pack_fee"]:
                if k in row:
                    row[k] = str(row[k])
            if isinstance(row.get("breaks"), str):
                row["breaks"] = [
                    [int(s.split(":")[0]), s.split(":")[1]]
                    for s in row["breaks"].split("|")
                ]
            row.setdefault("breaks", [])
            row.setdefault("valid_until", None)
            row.setdefault("days", None)
            row.setdefault("stock", None)
            row["raw_sha256"] = digest(raw)
        elif kind == "inventory":
            if "unit" in row:
                row["unit"] = str(row["unit"])
            row.setdefault("status", "unknown")
        id = row["mpn"]
        check(
            id in parts
            and all(row.get(k) == parts[id][k] for k in ("manufacturer", "package")),
            "binding " + id,
        )
        yield row


def import_snapshot(q, exe):
    import copy

    data = (
        copy.deepcopy(unlock(q["base"]))
        if "base" in q
        else dict(
            schema=1,
            currency=q["currency"],
            suppliers=q["suppliers"],
            catalog=catalog(),
            offers=[],
            inventory=[],
            fx=q.get("fx", {}),
        )
    )
    parts = data["catalog"]
    if "base" in q:
        if "suppliers" in q:
            data["suppliers"].update(q["suppliers"])
        if "fx" in q:
            data.setdefault("fx", {}).update(q["fx"])
    seen = set()
    if q.get("enterprise"):
        for row in tables(q["enterprise"]):
            id = row["mpn"]
            check(id not in seen, "duplicate enterprise binding")
            seen.add(id)
            if id not in parts:
                parts[id] = dict(
                    manufacturer=row["manufacturer"],
                    package=row["package"],
                    value=row["value"],
                    lifecycle="unknown",
                    status="unknown",
                )
            check(
                all(
                    parts[id][k] == row[k] for k in ("manufacturer", "package", "value")
                ),
                "enterprise binding",
            )
            check(
                row["status"]
                in (
                    "preferred",
                    "approved",
                    "restricted",
                    "obsolete",
                    "blocked",
                    "experimental",
                    "unknown",
                ),
                "enterprise status",
            )
            parts[id].update(
                {
                    k: row[k]
                    for k in (
                        "status",
                        "internal",
                        "warehouse",
                        "validated_batch",
                        "history",
                    )
                    if row.get(k)
                }
            )
    internal = [v["internal"] for v in parts.values() if v.get("internal")]
    check(len(set(internal)) == len(internal), "ambiguous internal id")
    if "history" in q:
        # No conversion of historical transactions into live vendor offers.
        from decimal import Decimal

        series = {}
        for v in tables(q["history"]):
            k = v["mpn"]
            check(
                k in parts
                and v["manufacturer"] == parts[k]["manufacturer"]
                and v["package"] == parts[k]["package"]
                and v["source"],
                "history identity",
            )
            check(
                0 < int(v["when"]) <= q["as_of"] and int(v["qty"]) > 0,
                "history date/quantity",
            )
            if "unit" in v and v["unit"] not in (None, ""):
                price = Decimal(str(v["unit"]))
                check(
                    v["currency"] == data["currency"]
                    and price > 0
                    and price.is_finite(),
                    "history currency/price",
                )
                series.setdefault(k, []).append(price)
                v["unit"] = str(price)
            parts[k].setdefault("usage", []).append(v)
        for k, prices in series.items():
            if len(prices) >= 2:
                parts[k]["variation_ppm"] = min(
                    100000000, int((max(prices) / min(prices) - 1) * 1000000)
                )
    for kind in ("offers", "inventory"):
        if kind in q:
            data[kind] = list(rows_from(q[kind], kind, parts))
    if "lifecycle" in q:
        for v in tables(q["lifecycle"]):
            check(
                v["state"]
                in ("active", "NRND", "EOL", "obsolete", "last_time_buy", "unknown")
                and v["source"]
                and int(v["updated"]) <= q["as_of"],
                "lifecycle evidence",
            )
            parts[v["mpn"]].update(
                lifecycle=v["state"], life_source=v["source"], life_at=int(v["updated"])
            )
    data.update(
        as_of=q["as_of"],
        version=q.get("version", str(q["as_of"])),
        scope="offline import, independently confirm date, price and qualification",
    )
    v = lock(data)
    engine(
        exe,
        "supply",
        "-",
        body=dict(
            snapshot=v, op="stock_check", mpn=next(iter(parts)), as_of=q["as_of"]
        ),
    )
    save(q["out"], v)
    return dict(
        sha256=v["sha256"],
        offers=len(data["offers"]),
        lots=len(data["inventory"]),
        catalog=len(parts),
    )


def board_bom(folder, parts, project="", count=1, dnp=()):
    folder = Path(folder)
    m = load(folder / "manifest.json")
    for file in (
        "source.board",
        "placement.csv",
        "bom.csv",
        "stackup.json",
        "quality.json",
    ):
        check(
            sha((folder / file).read_bytes()) == m["sha256"][file],
            "export digest " + file,
        )
    board = (folder / "source.board").read_text(encoding="utf8")
    pairs = re.findall(r'^(\w+) = device\("([^"]+)"\)', board, re.M)
    assembly = tables(folder / "placement.csv")
    bom = tables(folder / "bom.csv")
    expected = dict(pairs)
    check(
        len(pairs) == len(expected) == len(assembly) == len(bom)
        and set(expected) == {r["Ref"] for r in assembly} == {r["Ref"] for r in bom},
        "missing or duplicate placement",
    )
    check(
        set(dnp) <= set(expected) and type(count) == int and count > 0,
        "variant or production quantity",
    )
    items = []
    for r in bom:
        name, id = r["Ref"], r["MPN"]
        c = parts[id]
        check(
            r["Qty"] == "1"
            and expected[name] == id
            and r["Footprint"] == c["package"]
            and r["Value"] == c["value"]
            and m["models"][id]["sha256"] == c["device"],
            "bad BOM row " + name,
        )
        items.append(
            dict(
                ref=(project + "/" if project else "") + name,
                mpn=id,
                qty=count,
                dnp=name in dnp,
                package=c["package"],
                value=c["value"],
                device=c["device"],
            )
        )
    return items


def delta(old, new):
    a, b = unlock(old), unlock(new)

    def records(d):
        return {(o["supplier"], o["sku"]): o for o in d["offers"]}

    x, y = records(a), records(b)
    return dict(
        changed=[
            dict(
                key=k,
                fields=sorted(
                    field
                    for field in x.get(k, {}).keys() | y.get(k, {}).keys()
                    if x.get(k, {}).get(field) != y.get(k, {}).get(field)
                ),
            )
            for k in sorted(x.keys() | y.keys())
            if x.get(k) != y.get(k)
        ],
        other=[
            k
            for k in sorted(a.keys() | b.keys())
            if k != "offers" and a.get(k) != b.get(k)
        ],
    )


def select_snapshot(q):
    root = Path(q["root"])
    key = q["sha256"]
    check(re.fullmatch(r"[a-f0-9]{64}", key), "snapshot key")
    path = root / (key + ".json")
    check(digest(unlock(path)) == key, "unexpected snapshot")
    file = root / "selection.json"
    value = {
        "previous": load(file)["current"] if file.exists() else None,
        "current": key,
    }
    save(file, value, True)
    return value
