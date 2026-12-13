"""Independent bounded enumeration. Data in this file are synthetic, never market evidence."""

import sys
import random
import itertools
import tempfile
from pathlib import Path
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "supply"))
from io_supply import check, engine, lock, save, load, import_snapshot, ROOT, board_bom


def fixture(n=1, sellers=1):
    data = dict(
        schema=1, currency="USD", inventory=[], offers=[], catalog={}, suppliers={}
    )
    items = []
    for i in range(n):
        id = f"SYN{i:08d}"
        d = dict(
            package="0805", manufacturer="Test", lifecycle="unknown", status="approved"
        )
        data["catalog"][id] = d
        items.append(dict(mpn=id, ref="R" + str(i)))
        for j in range(sellers):
            k = "S" + str(j)
            data["suppliers"][k] = dict(minimum="0", shipping="0")
            data["offers"].append(
                dict(
                    mpn=id,
                    manufacturer=d["manufacturer"],
                    package=d["package"],
                    supplier=k,
                    sku=k + id,
                    region="US",
                    packing="tape",
                    moq=1,
                    multiple=1,
                    breaks=[[1, "0.10"]],
                    stock=1000,
                    currency="USD",
                    tax="excluded",
                    verification="verified",
                    price_state="known",
                    availability="available",
                    quoted=1,
                    valid_until=20,
                    source="synthetic",
                    days=1,
                )
            )
    return dict(
        op="procurement", as_of=10, items=items, boards=1, detail=True, policy={}
    ), data


def solve(exe, q, d):
    return engine(exe, "supply", "-", body=dict(**q, snapshot=lock(d)))


def oracle(q, data):
    needed = {i["mpn"]: i.get("qty", 1) * q["boards"] for i in q["items"]}
    offers = data["offers"]
    best = None
    choices = [
        [0] + [n for n in range(o["moq"], o["stock"] + 1) if n % o["multiple"] == 0]
        for o in offers
    ]
    for combo in itertools.product(*choices):
        got = dict.fromkeys(needed, 0)
        totals = {}
        for qty, o in zip(combo, offers):
            if not qty:
                continue
            k = o["supplier"]
            price = next(
                D(p) for threshold, p in reversed(o["breaks"]) if threshold <= qty
            )
            totals[k] = totals.get(k, 0) + price * qty + D(o.get("pack_fee", "0"))
            got[o["mpn"]] += qty
        if any(got[k] < v for k, v in needed.items()):
            continue
        if any(v < D(data["suppliers"][k]["minimum"]) for k, v in totals.items()):
            continue
        cost = sum(v + D(data["suppliers"][k]["shipping"]) for k, v in totals.items())
        if best is None or cost < best:
            best = cost
    return best


def compare(exe, q, d):
    ref = oracle(q, d)
    result = solve(exe, q, d)
    val = D(result["cost"]["cash"]) if result["cost"] else None
    check(
        ref == val and (val is None or result["optimality"] == "optimal"),
        str((ref, val, q, d, result)),
    )
    return val


def lot(d, n=50):
    o = d["offers"][0]
    return dict(
        mpn=o["mpn"],
        manufacturer=o["manufacturer"],
        package=o["package"],
        lot="L",
        on_hand=n,
        safety=4,
        reserved=1,
        in_transit=20,
        status="approved",
        unit="0.0198",
        currency="USD",
    )


def test(exe):
    rng = random.Random(10009)
    cases = {}
    for i in range(100):
        q, d = fixture(2, 2)
        for v in d["suppliers"].values():
            v.update(
                shipping=str(rng.randrange(4) / 10), minimum=str(rng.randrange(8) / 10)
            )
        for v in d["offers"]:
            v.update(
                moq=rng.randrange(1, 4),
                multiple=rng.randrange(1, 4),
                stock=rng.randrange(2, 9),
                breaks=[
                    [1, str(rng.randrange(1, 20) / 100)],
                    [4, str(rng.randrange(1, 12) / 100)],
                ],
            )
        q["boards"] = rng.randrange(1, 9)
        price = compare(exe, q, d)
        cases[str(i)] = str(price)
    q, d = fixture()
    o = d["offers"][0]
    o.update(breaks=[[1, "0.10"], [400, "0.07"]])
    for n, v in (
        (279, "27.9"),
        (280, "28"),
        (300, "28"),
        (399, "28"),
        (400, "28"),
        (401, "28.07"),
    ):
        q["boards"] = n
        assert compare(exe, q, d) == D(v)
    q, d = fixture(1, 2)
    a, b = d["offers"]
    a.update(stock=3, breaks=[[1, "0.02"]])
    b.update(stock=8, packing="reel", multiple=4, moq=4)
    q["boards"] = 7
    assert compare(exe, q, d) == D("0.46")
    d["suppliers"]["S0"]["shipping"] = "2"
    assert compare(exe, q, d) == D("0.8")
    q, d = fixture()
    q["boards"] = 3
    o = d["offers"][0]
    o.update(tax_ppm=100000, duty_ppm=50000, pack_fee="0.30", currency="EUR")
    d["fx"] = dict(EUR=dict(rate="1.5", as_of=1, valid_until=12, source="synthetic"))
    assert D(solve(exe, q, d)["cost"]["cash"]) == D("1.01475")

    def error(f):
        try:
            f()
        except (ValueError, KeyError):
            return
        raise AssertionError("unexpected acceptance")

    d["fx"]["EUR"]["valid_until"] = 9
    error(lambda: solve(exe, q, d))
    q, d = fixture()
    for fields in (
        dict(stock=-1),
        dict(package="0603"),
        dict(manufacturer="Other"),
        dict(mpn="Other"),
        dict(moq=0),
        dict(breaks=[[1, "0"]]),
        dict(multiple=0),
        dict(source=""),
        dict(tax="included", tax_ppm=10),
    ):
        error(lambda: solve(exe, q, d | dict(offers=[d["offers"][0] | fields])))
    error(lambda: solve(exe, q, d | dict(offers=d["offers"] * 2)))
    error(lambda: solve(exe, q | dict(items=q["items"] * 2), d))
    error(lambda: solve(exe, q | dict(items=[q["items"][0] | dict(grade="wrong")]), d))
    error(
        lambda: engine(
            exe, "supply", "-", body=q | dict(snapshot=dict(lock(d), sha256="0" * 64))
        )
    )
    for fields in (
        dict(stock=None),
        dict(breaks=[]),
        dict(valid_until=9),
        dict(availability="unavailable"),
    ):
        assert solve(exe, q, d | dict(offers=[d["offers"][0] | fields]))["cost"] is None
    x = d["offers"][0]
    x.update(pool="shared", stock=5)
    d["offers"].append(x | dict(sku="other", packing="reel"))
    assert solve(exe, q | dict(boards=6), d)["cost"] is None
    q, d = fixture(2)
    d["offers"][0]["breaks"] = []
    r = solve(exe, q, d)
    assert (
        r["cost"] is None
        and r["coverage"]["quoted"] == 1
        and r["indicative_per_board"] is None
    )
    q, d = fixture()
    d["inventory"] = [lot(d, 8)]
    q.update(
        items=[
            dict(ref=k, mpn=q["items"][0]["mpn"], qty=2, dnp=k == "C") for k in "ABC"
        ]
    )
    z = solve(exe, q, d)
    assert z["coverage"]["used"] == 3 and z["dnp"] == 1 and z["orders"][0]["qty"] == 1
    assert solve(exe, q | dict(policy={"inventory": False}), d)["coverage"]["used"] == 0
    assert (
        solve(exe, q | dict(policy=dict(loss_ppm=1000, feeder=1, spare=2)), d)["lines"][
            0
        ]["demand"]
        == 8
    )
    error(lambda: solve(exe, q, d | dict(inventory=d["inventory"] * 2)))
    from workflow import run, replay
    from index import connect, refresh, lookup

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        parent = p / "lock.json"
        save(parent, lock(d))
        before = parent.read_bytes()
        t = dict(q, snapshot=parent, batches=[{}, {}], out=p / "sim")
        result = run(exe, t)
        assert result["cash"] == "0.500000" and parent.read_bytes() == before
        replay(exe, p / "sim/replay.json")
        error(lambda: run(exe, t))
        error(lambda: run(exe, t | dict(out=p / "bad", batches=[{}, {"boards": 0}])))
        assert not (p / "bad").exists() and parent.read_bytes() == before
        q, d = fixture()
        d["offers"][0]["moq"] = 10
        r = run(exe, q | dict(snapshot=lock(d), batches=[{}, {"boards": 9}]))
        assert r["batches"][1]["cost"]["cash"] == "0.000000"
        src = ROOT / "library/supply/market.json"
        db = connect(":memory:")
        data = load(src)
        assert (
            refresh(db, data)["changed"] == len(data["data"]["offers"])
            and refresh(db, data)["changed"] == 0
        )
        part = data["data"]["offers"][0]
        assert lookup(db, dict(mpn=part["mpn"]))
        part["quoted"] -= 1
        assert refresh(db, lock(data["data"]))["changed"] == 1
        db.close()
        folder = next((ROOT / "output/v0.9.0/sensor_gain").glob("*/bom.csv")).parent
        import shutil

        shutil.copytree(folder, p / "board")
        bom = p / "board/bom.csv"
        manifest = load(p / "board/manifest.json")
        bom.write_bytes(bom.read_bytes().replace(b"ERA6AEB104V", b"ERA6AEB473V", 1))
        from io_supply import sha

        manifest["sha256"]["bom.csv"] = sha(bom.read_bytes())
        save(p / "board/manifest.json", manifest, True)
        error(lambda: board_bom(p / "board", data["data"]["catalog"]))
        quote = load(src)["data"]["offers"][0]
        csv = p / "stock.csv"
        csv.write_text(
            "mpn,manufacturer,package,lot,on_hand,reserved,status\n"
            + ",".join(quote[k] for k in ("mpn", "manufacturer", "package"))
            + ",batch01,50,4,approved\n",
            encoding="utf8",
        )
        spec = dict(base=src, inventory=csv, out=p / "next.json", as_of=1797168660)
        assert import_snapshot(spec, exe)["lots"] == 1
        csv.write_text(csv.read_text().replace(",50,", ",3,"), encoding="utf8")
        error(lambda: import_snapshot(spec | dict(out=p / "invalid.json"), exe))
        assert not (p / "invalid.json").exists()
        # Even the cheapest candidate must pass the electrical and routed-board checks.
        intent = ROOT / "examples/intent/sensor_gain.intent"
        initial = intent.read_bytes()
        tests = {}
        for case in ["tight_gain", "no_vias", "packing"]:
            spec = load(intent)
            if case == "tight_gain":
                spec["output"]["gain"] = [-2.180, -2.179]
            if case == "no_vias":
                spec["hard"] = dict(vias=0)
            if case == "packing":
                spec["board"].update(size=["21mm", "15mm"], width="0.5mm", gap="0.35mm")
            f = p / (case + ".intent")
            save(f, spec)
            options = dict(
                catalog="qualified",
                reference="REF3433IDBVR",
                corners=True,
                budget=dict(parameters=5000000, candidates=1, beam=6),
                sourcing=dict(
                    snapshot="market",
                    as_of=1797168660,
                    boards=100,
                    policy=dict(allow_estimates=True),
                ),
            )
            v = engine(exe, "generate", f, "-", "--out", p / case, body=options)
            r = load(p / case / "search.json")
            assert v["status"] != "feasible" and not r["candidates"]
            reasons = [x["reason"] for x in r["attempts"] if "reason" in x]
            if case == "no_vias":
                assert v["calls"][1] and any("E_TARGET vias" in why for why in reasons)
            if case == "packing":
                assert any("E_AUTO" in why for why in reasons)
            tests[case] = dict(
                input=spec,
                query=options,
                status=v["status"],
                calls=v["calls"],
                reasons=reasons,
            )
        assert intent.read_bytes() == initial
    print(
        "independent optima",
        len(cases),
        "blocked",
        sum(v == "None" for v in cases.values()),
        "and directed checks passed",
    )
    return dict(seed=10009, synthetic=True, random_cases=cases, design_rejections=tests)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    result = test(Path(sys.argv[1]))
    if len(sys.argv) > 2:
        save(Path(sys.argv[2]) / "oracle.json", result, True)
