"""Deterministic black-box expectations. Requires Python assertions enabled."""

from common_024 import read, save, OUT, SRC, EXE, sha, deepcopy, run, env, power, Path
from common_017 import Probe
from itertools import product
from math import pi
import json

rows = []
timing = []


def ask(**q):
    block, s = probe.rpc(
        "tools/call", dict(name="inspect", arguments=dict(topic="hdi", query=q))
    )
    a = json.loads(block["content"][0]["text"])
    timing.append(dict(op=q["op"], **s))
    return a if not block["isError"] else {"error": a.get("error", str(a)[:180])}


def test(kind, key, actual, want=True, rel=0.0, atol=0.0):
    ok = (
        actual == want
        if not rel and not atol
        else abs(actual - want) <= atol + rel * abs(want)
    )
    row = dict(
        id=f"{kind}/{key}", ok=ok, expected=want, actual=actual, rtol=rel, atol=atol
    )
    if not ok:
        print(row, flush=True)
    rows.append(row)


def rho(t):
    return 1.724e-8 * (1 + 0.00393 * (t - 20))


def bar(l, w, d):
    return dict(length_um=l, width_um=w, thickness_um=d)


def via(d, t):
    return dict(length_um=1520, bore_um=d, plate_um=t)


def conductors():
    for l, w, d, t in product(
        [1100, 4000, 9600], [200, 500, 1200], [18, 35, 70], [-20, 20, 85, 120]
    ):
        a = ask(op="conductor", bars=[[bar(l, w, d)]], temp_c=t, amps=2)
        ref = rho(t) * l * 1e6 / (w * d)
        test("sheet", f"{l}-{w}-{d}-{t}", a["ohm"], ref, 0.01)
    for n, d, t in product([1, 2, 3, 4, 6], [120, 300, 500], [15, 25]):
        a = ask(op="conductor", bars=[[via(d, t)]] * n, amps=9)
        # Diameter before drilling metal vs after plating. Full annulus, not thin-wall.
        area = pi * ((d / 2 + t) ** 2 - (d / 2) ** 2)
        ref = rho(20) * 1520e6 / (area * n)
        test("barrel", f"{n}-{d}-{t}", a["drop_v"], 9 * ref, 1e-10)
        if n > 1:
            test(
                "barrel-split",
                f"{n}-{d}-{t}",
                max(abs(v["amps"] - 9 / n) for v in a["branches"]),
                0,
                atol=1e-10,
            )
    for w, d, g in product([200, 400, 800, 1200], [35, 70], [200, 500, 800]):
        a = ask(
            op="conductor",
            bars=[[bar(5000, w, d), bar(1200, g, d)], [bar(6200, w, d)]],
            amps=4,
        )
        r1 = rho(20) * 1e6 / d * (5000 / w + 1200 / g)
        r2 = rho(20) * 1e6 / d * 6200 / w
        k = f"{w}-{d}-{g}"
        test("neck", k, a["branches"][0]["amps"], 4 * r2 / (r1 + r2), 1e-8)
        test("watts", k, a["loss_w"], 16 / (1 / r1 + 1 / r2), 1e-8)
        assert (
            a["kcl_a"] < 1e-8 + 4e-6 and a["work_error_w"] < 1e-8 + 1e-6 * a["loss_w"]
        )
    for i, t, l in product([0.4, 1, 4, 10], [-30, 60, 100], [5, 22, 76]):
        a = ask(
            op="conductor",
            amps=i,
            temp_c=t,
            length_mm=l,
            drop_v=0.009,
            loss_w=0.03,
            available_um=1800,
            stacks_um=[[70], [35, 35], [18]],
        )

        def valid(v):
            x = v["width_um"]
            area = rho(t) * l * 1e9 * max(i / 0.009, i * i / 0.03)
            return (
                x % 50 == 0
                and (x - 50) * sum(v["stack_um"]) < area <= x * sum(v["stack_um"])
                and v["fits"] == (x <= 1800)
            )

        test("plan", f"{i}-{t}-{l}", all(map(valid, a["candidates"])))


def switches():
    cfg = dict(
        op="switching",
        temp_c=25,
        **read(SRC / "C.json")["conditions"]["switching"]["QH0"],
    )
    for t, g, d, i in product(
        [25, 45, 75, 125], [4.5, 7.25, 10], [0.1, 0.5, 0.75], [1, 5]
    ):
        q = dict(cfg, gate_v=g, temp_c=t, period=[[d, True, i], [1 - d, False, 0]])
        m = ask(**q)
        x = (t - 25) / 100
        y = (g - 4.5) / 5.5
        expected = (
            (2.6 * (1 - y) + 1.8 * y) * (1 - x) + (3.85 * (1 - y) + 2.9 * y) * x
        ) * 0.001
        test(
            "switch",
            f"{t}-{g}-{d}-{i}",
            m["terms_w"]["conduction"],
            expected * d * i * i,
            1e-10,
        )
    for n in range(1, 13):
        q = dict(cfg, period=[[0.35 / n, True, 2], [0.65 / n, False, 0]] * n)
        m = ask(**q)
        event = 24 * 3 * 30e-9 / 2 + 24 * 70e-9 + 10 * 42e-9
        test("period", n, m["subtotal_w"], 0.35 * 4 * 0.0018 + 20000 * n * event, 1e-10)
        test("gate", n, m["driver_w"], n * 0.0084, 1e-10)
    conditions = dict(gate_v=10, bus_v=24, edge_a=3, temp_c=25, rg_ohm=5)
    e = dict(mode="inclusive", test=conditions, on_j=10e-6, off_j=5e-6)
    inc = {**cfg, **conditions, "events": e}
    test("inclusive", "pair", ask(**inc)["terms_w"]["turn_on"], 0.2, 1e-10)
    for k in conditions:
        test(
            "reject-test",
            k,
            "error"
            in ask(
                **dict(
                    inc,
                    events=dict(e, test=dict(conditions, **{k: conditions[k] + 0.01})),
                )
            ),
        )
    for k in ["qrr_c", "rise_s", "fall_s", "eoss_j", "amps", "dead_s", "diode_v"]:
        test("duplicate", k, "error" in ask(**dict(inc, events=dict(e, **{k: 0.0}))))
    for k, v in dict(
        bus_v=[0, -1, 60, 65],
        gate_v=[-1, 0, 4.4, 10.1, 20],
        hz=[0, -1000],
        temp_c=[24, 126],
        period=[
            [],
            [[1, True, 1000]],
            [[0.2, False, 0]],
            [[1, False, 0], [0, True, 2]],
        ],
        mpn=["..", "SS36-E3-57T", "absent", ""],
        events=[
            {},
            dict(cfg["events"], on_j=1),
            dict(cfg["events"], qrr_c=-1),
            dict(cfg["events"], dead_s=0.2),
            dict(cfg["events"], other=1),
        ],
    ).items():
        for i, x in enumerate(v):
            test("reject-switch", k + str(i), "error" in ask(**dict(cfg, **{k: x})))


def engineering():
    q = read(SRC / "C.json")
    m = ask(**dict(q, op="power_open", detail=False))
    assert m["ok"], str(m)[:240]
    request = dict(op="power_query", revision=m["revision"], conditions=q["conditions"])
    r = ask(**request, detail=True)["results"][0]
    test("group", "split", sum(v[2] for v in r["sharing"]), 3, atol=1e-7)
    test(
        "group",
        "watts",
        sum(0.0003 * v[2] ** 2 for v in r["sharing"]),
        r["metrics"]["contact_w"],
        1e-9,
    )
    test("group", "not-even", max(v[2] for v in r["sharing"]) > 1.1)
    test(
        "group",
        "joule",
        sum(v[-1] * v[-2] for v in r["paths"]),
        sum(r["metrics"][s] for s in ["sheet_w", "barrel_w", "contact_w"]),
        1e-6,
        1e-8,
    )
    for key, item in dict(
        revision="old",
        text="bad",
        reinforce={},
        cases=[q["conditions"]],
        view="missing",
    ).items():
        test("invalid-live", key, "error" in ask(**dict(request, **{key: item})))
    for view in [
        "tracks",
        "barrels",
        "sharing",
        "paths",
        "switches",
        "loss_w",
        "flux",
        "field",
    ]:
        v = ask(
            **request,
            view=view,
            limit=2,
            **({"net": "BUS"} if view in ["barrels", "tracks", "flux"] else {}),
        )
        test(
            "view",
            view,
            "items" in v and 0 < len(v["items"]) <= 2
            if view != "loss_w"
            else "QH0" in v.get("items", {}),
        )
    for bad in ["mpn", "pin", "ohm", "duplicate", "driver", "qrr", "unknown"]:
        z = deepcopy(q["conditions"])
        g = z["contacts"][0]["pins"]
        a = z["switching"]
        if bad == "mpn":
            a["QL0"]["mpn"] = "UNKNOWN"
        if bad == "pin":
            g[1]["id"] = "QH0.9"
        if bad == "ohm":
            g[1]["ohm"] = 0
        if bad == "duplicate":
            g[2]["id"] = g[0]["id"]
        if bad == "driver":
            z["watts"] = {"U0": 1}
        if bad == "qrr":
            a["QL0"]["events"].update(qrr_c=1e-9, recovery_owner="commutation0")
        if bad == "unknown":
            z["limits"] = {"junction_c": {"max": 60}}
        a = ask(**dict(request, conditions=z))
        test("rejected", bad, not a.get("ok"))
    for i, temp in enumerate([35, 40, 30]):
        z = dict(q["conditions"], ambient_c=temp)
        hot = ask(**dict(request, conditions=z))
        cold = run(dict(q, conditions=z))
        for k in ["sheet_w", "max_drop_v", "rise_k", "devices_w"]:
            test(
                "cold",
                f"{i}-{k}",
                hot["results"][0]["metrics"][k],
                cold["results"][0]["metrics"][k],
                1e-6,
                1e-8,
            )
    coupon = power(
        Path("examples/coupon6.board").read_text(),
        conditions=env([("G1.1", "G2.1", 1), ("G2.2", "G1.2", 1)]),
    )
    a = ask(**coupon)
    test("board", "coupon6", a.get("ok"), True)
    for k, v in enumerate(
        [
            [[1, 2]],
            [[1000, 1000], [3000, 3000], [1000, 3000], [3000, 1000]],
            [[1000, 1000], [3000, 3000], [2000, 2000]],
            [[1000, 1000], [3000, 3000], [3000, 3000]],
        ]
    ):
        test(
            "reject-poly",
            k,
            "error"
            in ask(
                **dict(
                    coupon, reinforce=dict(patches=[dict(net="H", layer=1, points=v)])
                )
            ),
        )


def main():
    global probe
    probe = Probe(EXE)
    try:
        conductors()
        switches()
        engineering()
    finally:
        probe.close()
    failures = [r["id"] for r in rows if not r["ok"]]
    assert len(set(r["id"] for r in rows)) == len(rows) >= 300
    save(
        OUT / "cases.json",
        dict(
            total=len(rows),
            engine=sha(EXE),
            rows=rows,
            failures=failures,
            timing=timing,
            peak=probe.rss,
        ),
    )
    print(len(rows), failures, flush=True)
    assert not failures


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    main()
