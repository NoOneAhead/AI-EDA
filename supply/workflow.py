"""Local-only batch transactions. Never writes stock back to any input."""

from contextlib import contextmanager
from decimal import Decimal as D
from pathlib import Path
from copy import deepcopy
import tempfile
import os
from io_supply import (
    check,
    save,
    load,
    unlock,
    lock,
    engine,
    ROOT,
    board_bom,
    csv_out,
    digest,
)
from production import produce, money


@contextmanager
def transaction(folder):
    path = Path(folder).resolve()
    check(not path.exists(), "fresh output directory required")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as base:
        tmp = Path(base) / "ready"
        tmp.mkdir()
        yield tmp
        check(not path.exists(), "destination changed")
        os.rename(tmp, path)


def snapshot(value):
    if value == "market":
        value = ROOT / "library/supply/market.json"
    s = load(value) if isinstance(value, (str, Path)) else value
    unlock(s)
    return s


def projects(q, data):
    names = set()
    jobs = []
    items = []
    for job in q["projects"]:
        name = job["name"]
        check(name and "/" not in name and name not in names, "distinct project names")
        names.add(name)
        inactive = list(job.get("dnp", []))
        option_refs = set(inactive)
        for group in job.get("options", []):
            check(
                group["refs"]
                and not option_refs.intersection(group["refs"])
                and len(set(group["refs"])) == len(group["refs"]),
                "overlapping option or DNP",
            )
            option_refs.update(group["refs"])
            selected = group.get("selected")
            check(selected is None or selected in group["refs"], "missing option")
            inactive.extend(x for x in group["refs"] if x != selected)
        check(len(inactive) == len(set(inactive)), "duplicate DNP")
        rows = board_bom(
            job["folder"], data["catalog"], name, job["quantity"], inactive
        )
        check(
            all(
                name + "/" + x in {r["ref"] for r in rows}
                for g in job.get("options", [])
                for x in g["refs"]
            ),
            "unknown option",
        )
        items.extend(rows)
        jobs.append(dict(job, dnp=inactive))
    return jobs, items


def simulate(data, plan):
    check(
        plan.get("cost") is not None and digest(data) == plan["snapshot"],
        "incomplete transaction or changed inventory",
    )
    new = deepcopy(data)
    lots = {v["lot"]: v for v in new.get("inventory", [])}
    offers = {(v["supplier"], v["sku"]): v for v in new["offers"]}
    for order in plan["orders"]:
        orig = offers[(order["supplier"], order["sku"])]
        for v in new["offers"]:
            if v is orig or (
                orig.get("pool")
                and orig["supplier"] == v["supplier"]
                and orig["pool"] == v.get("pool")
            ):
                v["stock"] -= order["qty"]
                check(v["stock"] >= 0, "overdrawn vendor")
    for row in plan["lines"]:
        for reservation in row["inventory"]:
            b = lots[reservation["lot"]]
            b["reserved"] = b.get("reserved", 0) + reservation["quantity"]
            check(b["reserved"] <= b["on_hand"], "inventory conflict")
        if row["remaining"]:
            orders = [r for r in plan["orders"] if r["mpn"] == row["mpn"]]
            goods = sum(D(r["goods"]) for r in orders)
            key = "sim-" + digest([plan["snapshot"], row["mpn"]])[:24]
            check(key not in lots, "collision with stock")
            new.setdefault("inventory", []).append(
                dict(
                    mpn=row["mpn"],
                    lot=key,
                    package=row["package"],
                    manufacturer=row["manufacturer"],
                    on_hand=row["remaining"],
                    unit=money(goods / row["order_qty"]),
                    currency=data["currency"],
                    status="approved",
                    basis="simulated pooled surplus",
                )
            )
    return lock(new)


def plan(exe, q):
    s = snapshot(q["snapshot"])
    data = s["data"]
    request = {
        k: q[k] for k in ("as_of", "expected", "policy", "items", "boards") if k in q
    }
    jobs = []
    if q.get("projects"):
        check("boards" not in q and "items" not in q, "use only project quantities")
        jobs, items = projects(q, data)
        if len(jobs) == 1:
            request.update(
                boards=jobs[0]["quantity"], items=[dict(i, qty=1) for i in items]
            )
        else:
            request.update(items=items)
    if len(jobs) > 1:
        check(
            "max_unit" not in q.get("policy", {}),
            "mixed products have no unique per-board budget",
        )
    request.update(snapshot=s, op="procurement", detail=True)
    result = engine(exe, "supply", "-", body=request)
    if len(jobs) > 1:
        for k in ("cash_per_board", "theoretical_per_board"):
            if result["cost"]:
                result["cost"][k] = None
        result.update(
            indicative_per_board=None,
            boards=sum(j["quantity"] for j in jobs),
            basis="one mixed basket",
        )
    for row in result["lines"]:
        d = data["catalog"][row["mpn"]]
        row.update(
            attributes=d.get("attributes"),
            grade=d.get("grade"),
            binding=d.get("device"),
            offers=[v["sku"] for v in data["offers"] if v["mpn"] == row["mpn"]],
        )
    if q.get("rules") is not None:
        check(jobs, "production requires projects")
        rules = q["rules"]
        if isinstance(rules, (str, Path)):
            rules = load(rules)
        made = [produce(j, data["catalog"], rules, result["currency"]) for j in jobs]
        total = sum(D(r["total"]) for r in made)
        result.update(
            fabrication=made,
            conversion=money(total),
            production_cash=None,
            production_unit=None,
            production_state="estimate" if result["cost"] else "incomplete",
        )
        if result["cost"]:
            total += D(result["cost"]["cash"])
            result.update(
                production_cash=money(total),
                production_unit=money(total / result["boards"])
                if len(jobs) == 1
                else None,
            )
    return dict(
        model="supply-1",
        optimizer="basket-1",
        input=request,
        result=result,
        projects=[
            {k: v for k, v in j.items() if k != "folder"}
            | dict(manifest=digest(load(Path(j["folder"]) / "manifest.json")))
            for j in jobs
        ],
    )


def summary(r):
    v = {
        k: x
        for k, x in r.items()
        if k not in ("lines", "orders", "supplier_totals", "fabrication")
    }
    v["shortages"] = v["shortages"][:4]
    return v


def run(exe, q):
    reports = []
    sealed = snapshot(q["snapshot"])
    for batch in q.get("batches", [{}]):
        record = plan(exe, dict(q | batch, snapshot=sealed))
        r = record["result"]
        reports.append(record)
        if not r["cost"]:
            break
        sealed = simulate(sealed["data"], r)
    check(reports, "empty batch")
    if q.get("out"):
        with transaction(q["out"]) as dest:
            save(dest / "replay.json", lock(reports))
            if all(v["result"]["cost"] for v in reports):
                save(dest / "simulation.json", sealed)
            for i, rec in enumerate(reports):
                r = rec["result"]
                files = []
                for k, rows in [
                    ("engineering", rec["input"]["items"]),
                    ("production", r["lines"]),
                    ("procurement", r["orders"]),
                ]:
                    path = dest / (str(i) + "-" + k + ".csv")
                    csv_out(path, rows)
                    files.append(path)
                if q.get("xlsx"):
                    import openpyxl

                    book = openpyxl.Workbook()
                    book.remove(book.active)
                    for path in files:
                        import csv

                        sheet = book.create_sheet(path.stem)
                        with path.open(encoding="utf-8-sig") as fp:
                            for row in csv.reader(fp):
                                sheet.append(row)
                    book.save(dest / (str(i) + ".xlsx"))
    results = [
        v["result"] if q.get("detail") else summary(v["result"]) for v in reports
    ]
    if "batches" not in q:
        return results[0]
    return dict(
        batches=results,
        simulated=all(v["cost"] for v in results),
        cash=money(sum(D(v["cost"]["cash"]) for v in results))
        if all(v["cost"] for v in results)
        else None,
    )


def replay(exe, path):
    records = unlock(path)
    previous = None
    for rec in records:
        if previous is not None:
            check(rec["input"]["snapshot"] == previous, "batch order changed")
        r = engine(exe, "supply", "-", body=rec["input"])
        previous = simulate(rec["input"]["snapshot"]["data"], r) if r["cost"] else None
        saved = rec["result"]
        if len(rec["projects"]) > 1 and r["cost"]:
            for k in ("cash_per_board", "theoretical_per_board"):
                r["cost"][k] = None
        for k in (
            "snapshot",
            "cost",
            "orders",
            "status",
            "search",
            "coverage",
            "shortages",
            "optimality",
        ):
            check(r[k] == saved[k], "replay mismatch " + k)
    return dict(status="verified", scope="procurement", batches=len(records))
