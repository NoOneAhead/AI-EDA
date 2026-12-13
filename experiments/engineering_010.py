"""Reproduce A-E offline. Projected usage only. Synthetic scenarios always use new snapshots."""

import sys
import json
import copy
from pathlib import Path
from decimal import Decimal as D
from oracle_010 import ROOT
from io_supply import engine, lock, load, save, tables, check, sha
from workflow import plan, run
from optimize import explore
from reference_010 import sweep, prev

MARKET = load(ROOT / "library/supply/market.json")
WHEN = MARKET["data"]["as_of"]
BASE = dict(snapshot=MARKET, as_of=WHEN, policy=dict(allow_estimates=True))
MODEL = load(ROOT / "supply/estimate.json")
OLD = ROOT / "output/v0.9.0"
SYSTEM = ROOT / "output/v0.7.0"


def board(folder):
    report = load(folder / "search.json")
    return folder / report["candidates"][0]["id"]


def job(folders, k, n=100):
    return dict(folder=folders[k], name=k, quantity=n)


def screen(exe, id):
    try:
        return engine(exe, "component", json.dumps(dict(op="find_alternative", mpn=id)))
    except ValueError as e:
        if "E_" not in str(e):
            raise
        return dict(status="not_in_knowledge", mpn=id, error=str(e)[:150])


def evidence(exe, dest):
    folders = dict(
        B1=board(OLD / "sensor"),
        B2=board(OLD / "sensor_gain"),
        REF=board(dest / "reference"),
        F103=SYSTEM / "stm32",
        F103_4=SYSTEM / "stm32-4",
        F405=SYSTEM / "f405",
    )
    for folder in folders.values():
        check(engine(exe, "verify", folder)["status"] == "pass", str(folder))
    reports = {}
    for key in folders:
        for n in [1, 10, 100, 1000, 10000] if key in ("B1", "B2", "REF") else [100]:
            q = dict(BASE, projects=[job(folders, key, n)], rules=MODEL)
            r = plan(exe, q)["result"]
            reports[f"{key}-{n}"] = r
            if r["cost"]:
                assert sum(D(v["total"]) for v in r["supplier_totals"]) == D(
                    r["cost"]["cash"]
                )
            else:
                assert r["production_cash"] is None
            if n == 100:
                print(
                    key,
                    r["coverage"]["sourced"],
                    r["cost"]["cash"] if r["cost"] else r["shortages"],
                    r["conversion"],
                )
    sources = load(SYSTEM / "systems.json")
    assert sources["stm32"]["dc"]["request"] == sources["stm32-4"]["dc"]["request"]
    assert tables(folders["F103"] / "bom.csv") == tables(folders["F103_4"] / "bom.csv")
    assert reports["F103-100"]["shortages"] == reports["F103_4-100"]["shortages"]
    comparison = {
        k: {
            s: sources[k]["dc"][s]
            for s in ("metrics", "pitch_um", "request", "level", "status")
        }
        for k in ("stm32", "stm32-4")
    }
    alt = {r["mpn"]: screen(exe, r["mpn"]) for r in reports["F405-100"]["lines"]}
    independent = [reports[k + "-100"] for k in ("B1", "B2", "F103", "F405")]
    grouped = run(
        exe,
        dict(
            BASE,
            projects=[job(folders, k) for k in ("B1", "B2", "F103", "F405")],
            detail=True,
        ),
    )
    assert (
        sum(r["coverage"]["units"] for r in independent) == grouped["coverage"]["units"]
    )
    shared = dict(
        independent_partial=sum(D(r["partial_order_subtotal"]) for r in independent),
        independent_items=sum(r["coverage"]["items"] for r in independent),
        combined=grouped,
    )
    shared["independent_partial"] = str(shared["independent_partial"])
    data = copy.deepcopy(MARKET["data"])

    def lot(k):
        return dict(
            mpn=k,
            package=data["catalog"][k]["package"],
            manufacturer=data["catalog"][k]["manufacturer"],
            lot="test-" + k,
            on_hand=87,
            reserved=6,
            safety=5,
            status="approved",
        )

    data["scope"] = "synthetic shared inventory, logistics and multiple experiment"
    data["inventory"] = [lot("ERA6AEB104V")]
    for vendor in data["suppliers"].values():
        vendor.update(shipping="4.9", basis="synthetic flat fee")
    for o in data["offers"]:
        if o["mpn"] == "TSW-102-07-G-D":
            o.update(multiple=25)
    pair = [job(folders, k, 31) for k in ("B1", "B2")]
    v = lock(data)
    q = dict(
        BASE,
        snapshot=v,
        detail=True,
        policy=dict(allow_estimates=True, nodes=1500, line_budget=400),
    )
    joint = run(exe, dict(q, projects=pair))
    sequential = run(exe, dict(q, batches=[dict(projects=[p]) for p in pair]))
    assert (
        sum(
            lot["quantity"]
            for r in sequential["batches"]
            for line in r["lines"]
            for lot in line["inventory"]
            if lot["lot"] == "test-ERA6AEB104V"
        )
        == joint["coverage"]["used"]
        == 76
    )
    assert joint["cost"] and sequential["cash"]
    print("synthetic split / joint", sequential["cash"], joint["cost"]["cash"])
    save(
        dest / "joint-lab.json",
        dict(
            synthetic=True,
            snapshot=v,
            joint=joint,
            sequential=sequential,
            policy=q["policy"],
        ),
        True,
    )
    result = dict(
        snapshot=MARKET["sha256"],
        as_of=WHEN,
        policy=BASE["policy"],
        model=MODEL,
        production=reports,
        f103=comparison,
        f103_source_sha256=sha((SYSTEM / "systems.json").read_bytes()),
        f405_screening=alt,
        shared=shared,
        exports={
            k: sha((f / "manifest.json").read_bytes()) for k, f in folders.items()
        },
    )
    save(dest / "procurement.json", result, True)


def review(path, entry):
    if not entry["accepted"]:
        return
    folder = (
        OLD / "sensor_gain"
        if entry["status"] == "preserved"
        else path / str(entry["branch"])
    )
    report, *ctx = prev.verify_case(folder)
    assert report["misses"] == 0 and len(report["corners"]) == 32
    spec = load(folder / "source.intent")
    entry["independent"] = {
        k: report[k] for k in ("misses", "ac_points", "complex_max_abs", "cam", "parts")
    }
    ids = list(report["parts"].values())
    if (
        all(i.startswith("ERA") for i in ids[:4])
        and prev.decode(ids[-1])["dielectric"] == "C0G"
    ):
        ref = (
            load(ROOT / "library/options/electrical/REF3433IDBVR.json")
            if entry["strategy"].get("reference")
            else None
        )
        if ref:
            nominal = sweep(spec, ctx, ref, mode="nominal_reference")
            entry["nominal_reference"] = dict(
                samples=nominal["samples"], failed=nominal["failed"]
            )
        value = sweep(spec, ctx, ref)
        entry["stress"] = {
            k: v for k, v in value.items() if not k.startswith("fail_map")
        }
        entry["stress_status"] = (
            "pass_model"
            if not value["failed"] and not value["rail_crossings"]
            else "failed"
        )
    else:
        entry["stress_status"] = "unsupported_temperature_model"


def redesign(exe, dest):
    folder = OLD / "sensor_gain"
    scenarios = {
        "resistor": ("ERA6AEB473V", "short"),
        "capacitor": ("C0805C103F5GACTU", "none"),
        "amplifier": ("TLV9002IDR", "none"),
        "regulator": ("TLV75533PDBVR", "delay"),
        "supplier": ("TSW-102-07-G-D", "supplier"),
        "enterprise": ("ERA6AEB104V", "blocked"),
    }
    answers = {}
    for key, (mpn, mode) in scenarios.items():
        data = copy.deepcopy(MARKET["data"])
        data["scope"] = "SYNTHETIC " + key + " fault"
        policy = dict(allow_estimates=True)
        if mode == "blocked":
            data["catalog"][mpn]["status"] = "blocked"
        if mode == "delay":
            policy.update(max_days=60)
        for o in data["offers"]:
            if mode == "delay":
                o["days"] = 180 if o["mpn"] == mpn else 10
            if o["mpn"] != mpn:
                continue
            if mode == "short":
                o["stock"] = min(1, o["stock"])
            if mode == "none" or mode == "supplier" and o["supplier"] == "DigiKey":
                o.update(availability="unavailable", stock=0)
        path = dest / "faults" / key
        sealed = lock(data)
        request = dict(
            base=folder,
            snapshot=sealed,
            as_of=WHEN,
            boards=50,
            policy=policy,
            detail=True,
            rules=MODEL,
            out=path,
        )
        if mode == "supplier":
            request["branches"] = [{"keep": True}]
        result = explore(exe, request)
        entry = result["attempts"][0]
        if mode == "supplier":
            assert entry["status"] == "preserved" and not entry["edits"]
            orders = load(path / "original.json")["orders"]
            assert {o["supplier"] for o in orders if o["mpn"] == mpn} == {"JLCPCB"}
        else:
            assert not result["original"]["cost"]
        review(path, entry)
        print(
            "fault",
            key,
            entry["status"],
            entry.get("stress_status"),
            entry.get("error", "")[:75],
            flush=True,
        )
        answers[key] = dict(
            synthetic=True, mpn=mpn, mode=mode, screen=screen(exe, mpn), result=result
        )
    assert MARKET == load(ROOT / "library/supply/market.json")
    assert not any(answers[k]["result"]["pareto"] for k in ("amplifier", "regulator"))
    assert any(v["result"]["pareto"] for v in answers.values())
    save(dest / "faults.json", answers)
    parts = MARKET["data"]["catalog"]
    # Restrict two branches to the original qualified passives plus C0G alternatives.
    original = {r["MPN"] for r in tables(board(folder) / "bom.csv")}
    deny = sorted(
        set(parts) - original - {"REF3433IDBVR", "C0805C103G5GACTU", "C0805C103J5GACTU"}
    )
    branches = [
        {},
        dict(objective="risk"),
        dict(exclude=deny),
        dict(exclude=deny, reference="REF3433IDBVR"),
    ]
    path = dest / "optimization"
    result = explore(
        exe,
        dict(
            BASE,
            base=folder,
            boards=100,
            branches=branches,
            rules=MODEL,
            detail=True,
            out=path,
        ),
    )
    for e in result["attempts"]:
        review(path, e)
        print(
            "optimization",
            e["branch"],
            e["status"],
            e.get("goals", {}).get("cash"),
            e.get("stress_status"),
            flush=True,
        )
    report_screen(result, dest)


def report_screen(result, dest):
    from optimize import front

    ids, picks = front(
        [e for e in result["attempts"] if e.get("stress_status") == "pass_model"]
    )
    result["stress_qualified"] = dict(
        pareto=ids,
        winners=picks,
        scope="B2 joint stress and applicable reference axes, model only",
    )
    assert ids and all(
        e["stress"]["samples"] >= 65536 and e["stress"]["failed"] == 0
        for e in result["attempts"]
        if e.get("id") in ids
    )
    save(dest / "screened.json", result, True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    exe, out = map(Path, sys.argv[1:3])
    if "faults" not in sys.argv:
        evidence(exe, out)
    if "cost" not in sys.argv:
        redesign(exe, out)
