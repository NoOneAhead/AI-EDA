"""Independent Decimal settlement of release estimates and integrity of commercial evidence."""

import sys
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
import tempfile
import json
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "supply"))
from io_supply import engine, load, unlock, digest
from workflow import run, replay
from index import jlc_snapshot


def quant(v):
    return v.quantize(D("0.000001"), rounding=ROUND_HALF_UP)


def check_order(s, data):
    offers = {(o["supplier"], o["sku"]): o for o in data["offers"]}
    if not s["cost"]:
        assert not s["orders"] and s["status"] in ("blocked", "budget")
        assert not s.get("production_cash")
        return
    cash = D(0)
    pools = Counter()
    received = Counter()
    vendor = Counter()
    paid = Counter()
    for row in s["orders"]:
        key = row["supplier"], row["sku"]
        o = offers[key]
        assert (
            o["mpn"] == row["mpn"]
            and o["source"] == row["source"]
            and row["currency"] == o["currency"] == data["currency"]
        )
        assert row["state"] == "estimated" and s["status"] == "estimate"
        q = row["qty"]
        assert (
            q >= o["moq"]
            and q % o["multiple"] == 0
            and o["availability"] == "available"
        )
        pool = key[0], o.get("pool", key[1])
        pools[pool] += q
        assert pools[pool] <= o["stock"]
        threshold, price = max(t for t in o["breaks"] if t[0] <= q)
        assert threshold == row["at"] and D(price) == D(row["unit"])
        cost = quant(D(price) * q)
        assert D(row["goods"]) == cost and D(row["landed"]) == cost
        vendor[key[0]] += cost
        received[o["mpn"]] += q
        paid[o["mpn"]] += cost
        cash += cost
    surplus = D(0)
    for line in s["lines"]:
        n = line["mpn"]
        assert line["net"] == line["demand"] - line["used"] and not line["loss"]
        assert received[n] == line["order_qty"] == line["remaining"] + line["net"]
        if line["remaining"]:
            surplus += quant(paid[n] * line["remaining"] / received[n])
    for k, total in vendor.items():
        assert total >= D(data["suppliers"][k]["minimum"])
        cash += D(data["suppliers"][k]["shipping"])
    assert D(s["cost"]["cash"]) == cash and D(s["cost"]["surplus_value"]) == surplus
    if s.get("fabrication"):
        assert D(s["production_cash"]) == cash + sum(
            D(f["total"]) for f in s["fabrication"]
        )
    if s["cost"]["material_cost"] is not None:
        assert D(s["cost"]["material_cost"]) + surplus == sum(vendor.values()) + D(
            s["cost"]["inventory_cost"]
        )


def verify(exe, out, db=None):
    lock = load(ROOT / "library/supply/market.json")
    data = unlock(lock)
    reports = load(out / "procurement.json")
    assert reports["snapshot"] == digest(data)
    cases = list(reports["production"].values()) + [reports["shared"]["combined"]]
    for p in (out / "optimization").glob("*-cost.json"):
        cases.append(load(p))
    for r in cases:
        check_order(r, data)
    joint = load(out / "joint-lab.json")
    check_order(joint["joint"], unlock(joint["snapshot"]))
    refs = load(out / "reference.json")
    assert (
        refs["sensor"]["load_ohm"] == 1000000
        and refs["sensor_gain"]["load_ohm"] == 100000
    )
    assert refs["sensor_gain"]["joint"]["failed"] == 36480
    for v in [refs["candidate"], *load(out / "screened.json")["attempts"]]:
        if "full" in v or v.get("stress_status") == "pass_model":
            assert (
                v["nominal_reference"]["samples"] == 65536
                and not v["nominal_reference"]["failed"]
            )
            s = v.get("full", v.get("stress"))
            assert (
                not s["failed"] and not s["rail_crossings"] and s["samples"] == 2097152
            )
    errors = json.loads((out / "faults.json").read_bytes())
    for k, v in errors.items():
        p = out / "faults" / k
        d = unlock(p / "snapshot.json")
        assert d["scope"].startswith("SYNTHETIC")
        check_order(load(p / "original.json"), d)
        for f in p.glob("*-cost.json"):
            check_order(load(f), d)
        assert digest(d) == v["result"]["snapshot"] != digest(data)
    for folder in out.rglob("search.json"):
        expected = load(folder)
        assert engine(exe, "designcheck", folder.parent)["status"] == "verified"
        if "sourcing" in expected["query"]:
            assert (
                expected["query"]["sourcing"]["snapshot"]["sha256"]
                == load(folder.parent.parent / "snapshot.json")["sha256"]
            )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        job = dict(
            folder=next((ROOT / "output/v0.9.0/sensor_gain").glob("*/bom.csv")).parent,
            name="B2",
            quantity=100,
        )
        q = dict(
            snapshot=lock,
            as_of=data["as_of"],
            policy=dict(allow_estimates=True),
            projects=[job],
        )
        r = run(exe, dict(q, out=path / "check"))
        assert r["cost"] == reports["production"]["B2-100"]["cost"]
        replay(exe, path / "check/replay.json")
        assert (
            run(exe, dict(q, projects=[job | dict(dnp=["C4"])]))["coverage"]["units"]
            == 1200
        )
        if db:
            catalog = load(out / "catalog.json")
            refresh = jlc_snapshot(
                dict(
                    file=db,
                    expected_source=catalog["source_sha256"],
                    base=ROOT / "library/supply/market.json",
                    as_of=data["as_of"],
                    out=path / "refresh.json",
                ),
                exe,
            )
            assert not refresh["changed"] and refresh["sha256"] == digest(data)
    print(
        "Verified projected monetary totals, unsupported estimates, stock, candidate hashes and offline replay",
        len(cases),
        "primary cases",
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    verify(*map(Path, sys.argv[1:]))
