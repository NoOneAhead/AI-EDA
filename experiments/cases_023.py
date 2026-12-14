"""Black-box oracles, deterministic faults and transaction tests. Assertions required."""

import json
from copy import deepcopy
from pathlib import Path
from stress_023 import ROOT, EXE, save, sha, call, read
from common_017 import Probe
from boards_023 import interface, entries, CAN, RS, AMP, LDO, ADC, MCU
from holdout_023 import MPN

rows = []


def test(kind, name, actual, expected):
    ok = actual == expected
    rows.append(
        dict(id=kind + "/" + str(name), actual=actual, expected=expected, ok=ok)
    )
    if not ok:
        print("FAIL", kind, name, str(actual)[:130], str(expected)[:130], flush=True)


def ask(q):
    reply, _ = probe.rpc(
        "tools/call", dict(name="inspect", arguments=dict(topic="hdi", query=q))
    )
    if reply["isError"]:
        return {}
    return json.loads(reply["content"][0]["text"])


def coupon():
    parts = []
    for i, x in enumerate([3000, 17000]):
        a = dict(
            id="J" + str(i),
            mpn="port",
            at=[x, 6500],
            bind={"1": "A", "2": "B"},
            package=dict(
                source={"coupon": True},
                kind="dual",
                height=1000,
                court=0,
                tolerance=0,
                body=[800, 5000],
                lands=dict(p=dict(size=[400, 400], mask=[470, 470], paste=[360, 360])),
                sites=[
                    ["1", "P", "signal", [0, 2000], "p"],
                    ["2", "N", "signal", [0, -2000], "p"],
                ],
            ),
        )
        parts.append(a)
    b = dict(
        parts=parts,
        size=[20000, 13000],
        grid=100,
        line=120,
        gap=90,
        copper=[18] * 4,
        dielectric=[80, 950, 80],
        planes={},
        ground="GND",
        process="ML",
    )
    runs = [
        dict(net=k, lines=[[[3000, y], [17000, y], 1]], vias=[])
        for k, y in [("A", 8500), ("B", 4500)]
    ]
    return b, runs


def geometry():
    b, r = coupon()
    for layer in (1, 2, 3, 4):
        for i, x in enumerate([4700, 9200, 15400]):
            for delta in [-312, -261, -260, -259, -100, 0, 100, 259, 260, 261, 312]:
                # Rectangular exclusion half-height 200. The closed stroke radius is 60.
                t = dict(
                    b, rules={"exclusion": [[layer, [x, 8500 + delta], [600, 400]]]}
                )
                a = ask(dict(op="check", board=t, routes=r))
                test(
                    "stroke-v-closed-box",
                    f"{layer}-{i}-{delta}",
                    bool(a.get("ok")),
                    layer != 1 or abs(delta) > 260,
                )
    for i in [0, 1]:
        for bound in (1000, 1001, 2000):
            for half in [0, 1, 2, 3]:
                for face in [1, 4]:
                    # If the floor equals the height, the mounted envelope fits.
                    t = dict(
                        b,
                        rules=dict(
                            no_body=[
                                [
                                    face,
                                    [3000 + 14000 * i, 6500],
                                    [800, 800],
                                    bound - 2 + half,
                                ]
                            ]
                        ),
                    )
                    v = ask(dict(op="check", board=t, routes=r))
                    test(
                        "assembly",
                        f"{i}-{face}-{bound}-{half}",
                        bool(v.get("ok")),
                        face == 4 or bound - 2 + half >= 1000,
                    )
    for lo in (0, 13999, 14000, 14001, 19000):
        for hi in (13000, 13999, 14000, 14001, 20000):
            a = ask(
                dict(
                    op="check",
                    board=dict(b, rules={"distance": [["J0", "J1", lo, hi]]}),
                    routes=r,
                )
            )
            test("distance", f"{lo}-{hi}", bool(a.get("ok")), lo <= 14000 <= hi)
    for limit in [0, 1, 2, 10, 5000]:
        v = ask(dict(board=b, board_limit=limit))
        test("board-budget", limit, v.get("expanded", limit + 1) <= limit, True)
        if limit in (0, 5000):
            test("budget-result", limit, v.get("ok"), limit > 0)
    for rot in range(0, 360, 90):
        for angle in range(0, 360, 90):
            t = deepcopy(b)
            t["parts"][0]["rot"] = rot
            t["rules"] = dict(rotation=dict(J0=[angle]))
            a = ask(dict(board=t, op="check", routes=[]))
            test(
                "orientation",
                f"{rot}-{angle}",
                bool(a.get("geometry_drc")),
                rot == angle,
            )
    for shift in (0, 1, 2, 5, 10, 44, 60, 100, 201):
        for gap in (89, 90, 140, 200, 2001):
            runs = deepcopy(r)
            runs[0]["lines"][0][1][0] = 16740 - shift
            v = ask(
                dict(
                    board=dict(b, rules=dict(clearance={"A": gap})),
                    op="check",
                    routes=runs,
                )
            )
            test(
                "land-contact",
                f"{gap}-{shift}",
                bool(v.get("ok")),
                90 <= gap <= 2000 and shift == 0,
            )


def pads():
    for k, labels in [
        (CAN, "TXD GND V33 RXD NC CANL CANH NC"),
        (RS, "R RE DE D GND A B V33"),
        (AMP, "OUT1 IN1- IN1+ GND IN2+ IN2- OUT2 V33"),
        (LDO, "VIN GND EN NC V33"),
        (ADC, "ADDR ALERT GND AIN0 AIN1 AIN2 AIN3 V33 SDA SCL"),
        (MPN, "SDA SCL ALERT GND A2 A1 A0 VDD"),
    ]:
        for i, label in enumerate(labels.split()):
            x, y = (
                (2700, [1905, 635, -635, -1905, -1905, -635, 635, 1905][i])
                if k not in (ADC, LDO)
                else (2200, [1000, 500, 0, -500, -1000, -1000, -500, 0, 500, 1000][i])
                if k == ADC
                else (1300, [950, 0, -950, -950, 950][i])
            )
            if i < (5 if k == ADC else 3 if k == LDO else 4):
                x = -x
            pack = entries()[k]
            test(
                "manufacturer",
                k + str(i + 1),
                pack["sites"][i][:2] + [pack["sites"][i][3]],
                [str(i + 1), label, [x, y]],
            )
            for face in [True, False]:
                a = ask(
                    dict(
                        op="map",
                        part=dict(
                            id="U",
                            mpn=k,
                            at=[13000, 13000],
                            rot=90,
                            bottom=face,
                            bind={},
                        ),
                    )
                )
                if not isinstance(a, list):
                    a = call(
                        dict(
                            op="map",
                            part=dict(
                                id="U",
                                mpn=k,
                                at=[13000, 13000],
                                rot=90,
                                bottom=face,
                                bind={},
                            ),
                        )
                    )[0]
                z = a[i]
                test(
                    "pin-transform",
                    k + str(i + 1) + str(face),
                    [z["at"], z["l"]],
                    [[13000 - y, 13000 + (-x if face else x)], 4 if face else 1],
                )


def pairs():
    q = dict(op="solve", board=interface(), detail=True)
    original = ask(q)
    test("pair", "connected", original.get("connected"), 11)
    for idx, nets in enumerate([["CANH", "CANL"], ["A", "B"]]):
        for mode in (
            "polarity",
            "gap",
            "single",
            "asymmetry",
            "reference",
            "stitch",
            "free",
            "length",
            "off",
            "wrong-role",
            "group",
            "missing",
            "branch",
        ):
            b = deepcopy(q["board"])
            r = deepcopy(original["routes"])
            c = b["coupled"][idx]
            p, n = [next(v for v in r if v["net"] == net) for net in nets]
            if mode == "polarity":
                c["pins"][1].reverse()
            if mode == "gap":
                c["pitch"] += 40
            if mode == "single":
                p["vias"] = []
            if mode == "asymmetry":
                p["vias"][0]["at"][0] += 10
            if mode == "reference":
                # 0.6 mm lateral separation keeps track DRC; expanded NPTH void touches its projection.
                a, z, layer = max(p["lines"], key=lambda t: abs(t[0][0] - t[1][0]))
                b["npth"].append(
                    [[(a[0] + z[0]) // 2, a[1] + (600 if idx == 0 else -600)], 700]
                )
            if mode == "stitch":
                c["stitch"] = 50
            if mode == "free":
                c["free"] = 1
            if mode == "length":
                a, z, layer = p["lines"][0]
                p["lines"].append([a, [a[0] + 200, a[1]], layer])
            if mode == "off":
                c["reference"] = 3
            if mode == "wrong-role":
                c["nets"].reverse()
            if mode == "group":
                c["group"][1] = 0
                c["min_length"] = 50000
            if mode == "missing":
                r.remove(n)
            if mode == "branch":
                b["parts"][0]["bind"]["1"] = nets[0]
            check = ask(dict(op="check", board=b, routes=r))
            test("pair-fault", f"{idx}-{mode}", bool(check.get("ok")), False)
        v = original["coupled"][idx]
        test("pair-skew", idx, v["skew_um"], 0)
        test("pair-length", idx, v["length_um"], [26626, 26626])
        test("pair-coupled", idx, v["coupled_um"], 20730)
    b = interface()
    for c in b["coupled"]:
        c.update(min_length=29000, free=10000)
    tuned = ask(dict(board=b, detail=True))
    test(
        "tuning",
        "serpentine",
        tuned.get("ok") and min(z["length_um"][0] for z in tuned["coupled"]) >= 29000,
        True,
    )
    save(ROOT / "tuning.json", tuned)


def transaction():
    events = []

    def req(**q):
        r, m = probe.call("inspect", topic="hdi", query=q)
        events.append(dict(request=q, reply=r, perf=m))
        return r

    x = req(op="begin", board=interface())
    rev = x["revision"]
    edit = dict(op="move", id="C1", at=[7000, 4500])
    for name, ed in [
        ("locked", dict(edit, id="J1")),
        ("outside", dict(edit, at=[100, 100])),
        ("open", dict(op="bind", id="C1", pin="1", net="BAD")),
        ("stale", edit),
        ("id", dict(edit, id="C9")),
        ("orientation", dict(edit, rot=47)),
        ("badfield", dict(edit, typo="C1")),
        ("overlap", dict(edit, at=[12200, 7900])),
    ]:
        z = req(op="patch", edits=[ed], revision="bad" if name == "stale" else rev)
        test("txn-reject", name, "error" in z, True)
        test("txn-head", name, req(op="peek")["revision"], rev)
    a = req(op="patch", revision=rev, edits=[edit], preview=True)
    test(
        "preview",
        "ok",
        [a.get("ok"), a.get("committed"), req(op="peek")["revision"]],
        [True, False, rev],
    )
    s = req(op="patch", revision=rev, edits=[edit])
    test(
        "publish",
        "atomic",
        [s["revision"] == a["revision"], s["committed"], s["retained"] > 0],
        [True, True, True],
    )
    check = req(op="peek", detail=True)
    cold = ask(dict(op="solve", board=check["board"], detail=True))
    test(
        "cold",
        "drc-open-key",
        [cold["open"], cold["geometry_drc"], cold["key"]],
        [check["open"], True, check["key"]],
    )
    test(
        "cold",
        "pair",
        [v["length_um"] for v in cold["coupled"]],
        [v["length_um"] for v in check["coupled"]],
    )
    test(
        "peek", "slice", req(op="peek", net="CANH", detail=True)["route"]["net"], "CANH"
    )
    test("undo", "key", req(op="undo", revision=s["revision"])["revision"], rev)
    v = req(
        op="patch", edits=[dict(op="lock", parts=["C1"], nets=["V33"])], revision=rev
    )
    test(
        "lock",
        "part",
        "error" in req(op="patch", edits=[edit], revision=v["revision"]),
        True,
    )
    test(
        "lock",
        "repair",
        "error"
        in req(
            op="patch", edits=[dict(op="repair", nets=["V33"])], revision=v["revision"]
        ),
        True,
    )
    save(ROOT / "transactions.json", events)


def bridge():
    v = ask(dict(op="project", mpn=MCU, height_um=1600))
    d = read(Path("examples/route23/E.json"))["board"]
    ref = next(p["package"] for p in d["parts"] if p["mpn"] == MCU)
    for a, z in zip(v["sites"], ref["sites"], strict=True):
        test(
            "catalog-hdi",
            a[0],
            (a[:2], a[3], v["lands"][a[4]]["size"]),
            (z[:2], z[3], ref["lands"][z[4]]["size"]),
        )
    bad = call(
        dict(
            op="project", text=Path("examples/coupon6.board").read_text(), height_um=200
        )
    )[0]
    test(
        "legacy",
        "plated-ground",
        bad.get("error"),
        "E_PROJECTION G1 PTH component requires plated pin model",
    )
    b = ask(
        dict(
            op="project",
            text=Path("examples/crossing.board").read_text(),
            height_um=200,
        )
    )
    test(
        "legacy",
        "pins",
        b.get("pins"),
        [
            ["A1.1", [1000, 10000], "H", 1],
            ["A2.1", [19000, 10000], "H", 1],
            ["B1.1", [10000, 19000], "V", 1],
            ["B2.1", [10000, 1000], "V", 1],
        ],
    )
    test(
        "legacy",
        "pth-rejected",
        bool(
            ask(
                dict(
                    op="project",
                    text=Path("examples/filter4.board").read_text(),
                    height_um=5000,
                )
            )
        ),
        False,
    )
    save(ROOT / "projection.json", dict(legacy=b, catalog=v, coupon6=bad))


def main():
    global probe
    probe = Probe(EXE)
    try:
        geometry()
        pads()
        pairs()
        transaction()
        bridge()
    finally:
        probe.close()
    failures = [r["id"] for r in rows if not r["ok"]]
    assert len(set(r["id"] for r in rows)) == len(rows) >= 300
    print(len(rows), failures, flush=True)
    save(
        ROOT / "cases.json",
        dict(total=len(rows), engine=sha(Path(EXE)), rows=rows, failures=failures),
    )
    assert not failures


if __name__ == "__main__":
    main()
