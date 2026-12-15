"""Independent fixed-array coupon regression and policy comparison.

Geometry is procedural and entirely synthetic. Keep the paired constraints,
board and budget unchanged between trials. Use an unused output path.
"""

from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
from copy import deepcopy
from boards_022 import board, part, passive
from cam_022 import verify
from common_024 import EXE, save, run, sha
from stress_022 import array


def fixture(count=1, pitch=300, sz=8, dy=0, rot=0, swap=False, cut=False, skew=127):
    d = board(76000, 54000, 8, [], False)
    d.update(
        line=110,
        gap=104,
        process="ML",
        grid=100,
        budget=30000,
        copper=[18] * 8,
        dielectric=[65, 160, 180, 646, 180, 160, 65],
        planes={"2": "GND", "7": "GND", "4": "VDD"},
        through_um=[254, 214, 460],
        min_finished_um=200,
        coupled=[],
        rules={"fixed": ["X", "Y"]},
    )
    fp = array(sz, "square")
    fp["lands"]["a"]["mask"] = [500, 500]
    g = [s[0] for s in fp["sites"]]
    allnets = {}
    for j in range(count):
        row = 1 + 2 * j
        a, b = [g[r * sz + sz // 2] for r in (row, row + 1)]
        pair = [f"P{j}", f"N{j}"]
        allnets.update(dict(zip([a, b], pair)))
        d["coupled"].append(
            dict(
                nets=pair,
                pins=[
                    ["X." + a, "X." + b],
                    ["Y." + p for p in ([b, a] if swap else [a, b])],
                ],
                pitch=pitch,
                via_pitch_um=800,
                transitions=2,
                skew=skew,
                free=12000,
                reference=2,
                stitch=2400,
            )
        )
    allnets.update({g[0]: "VDD", g[-1]: "GND", g[sz - 1]: "GND", g[-sz]: "VDD"})
    for n in range(1, sz - 1):
        for m in (2, sz - 3):
            id = g[n * sz + m]
            allnets.setdefault(id, "D" + str(n * sz + m))
    for s in fp["sites"]:
        if s[0] not in allnets:
            s[2] = "unused"
    part(d, "X", "SYNTHETIC_ARRAY", 19000, 27000, allnets, fp)
    rev = deepcopy(allnets)
    if swap:
        for c in d["coupled"]:
            a, b = [p[2:] for p in c["pins"][1]]
            rev[a], rev[b] = rev[b], rev[a]
    part(d, "Y", "SYNTHETIC_ARRAY", 57000, 27000 + dy, rev, fp, rot)
    if cut:
        d["rules"]["exclusion"] = [[8, [38000, 27000], [1000, 30000]]]
    return dict(op="solve", solver="bus", detail=True, board=d)


def terminated(offset=0):
    q = fixture()
    d = q["board"]
    d["coupled"][0].update(max_stub_um=12700, stub_skew_um=127)
    for j, y in enumerate((29000, 28200)):
        passive(
            d,
            f"T{j}",
            "49R9",
            63900 + j * offset,
            y + (250 if j == 0 else -250),
            ("P0", "N0")[j],
            "VTT",
        )
    return q


def cards():
    for name, kw in [
        ("one", {}),
        ("dy", dict(dy=4800)),
        ("triple", dict(count=3)),
        ("turned", dict(rot=90)),
        ("swap", dict(swap=True)),
        ("full", dict(count=3, sz=16)),
        ("fullturn", dict(count=3, sz=16, dy=1500, rot=90)),
        ("cut", dict(cut=True)),
    ]:
        yield name, fixture(**kw)
    yield "termination", terminated(500)


def oracle(side):
    return {
        f"{row}{i + 1}": [
            (2 * i + 1 - side) * 400,
            (side - 1 - 2 * j) * 400,
            f"{row}{i + 1}",
        ]
        for j, row in enumerate("ABCDEFGHJKLMNPRTUVWY"[:side])
        for i in range(side)
    }


def review(q, folder, mode):
    d = q["board"]
    request = dict(q, solver="endpoints" if mode == "old" else "bus")
    if mode != "old":
        request["bus_access"] = mode
    save(folder / "request.json", request)
    v = run(request, strict=False)
    save(folder / "result.json", v)
    if v.get("error"):
        return {"ok": False, "error": v["error"]}
    assert not v["measured"] and not v["qualified"]
    replay = run(dict(op="check", board=d, routes=v["routes"]))
    assert replay["ok"] == v["ok"] and sorted(replay["open"]) == sorted(v["open"])
    info = {
        k: v[k]
        for k in [
            "ok",
            "connected",
            "nets",
            "via",
            "length_um",
            "expanded",
            "search_us",
            "open",
            "errors",
        ]
    }
    info["pairs"] = v["coupled"]
    if mode != "old":
        bank = v["diagnostic"]["work"]
        assert (
            sum(bank.values()) == v["expanded"]
            and max(bank.values(), default=0) <= d["budget"]
        )
        limit = min(request.get("board_limit", 10**10), v["nets"] * d["budget"])
        assert v["expanded"] + v["diagnostic"]["remaining"] == limit
        info["capture"] = v["diagnostic"]["capture"]
        if v["ok"]:
            assert len(info["pairs"]) == len(d["coupled"])
            for actual, constraint in zip(info["pairs"], d["coupled"]):
                assert actual["nets"] == constraint["nets"]
                assert (
                    actual["coupled_um"] > 0
                    and actual["uncoupled_max_um"] <= constraint["free"]
                )
                assert actual["skew_um"] <= constraint["skew"]
                assert actual["paired_transitions"] == constraint["transitions"]
                if "stub_skew_um" in constraint:
                    assert actual["stub_skew_um"] <= constraint["stub_skew_um"]
                    assert max(actual["stub_um"]) <= constraint["max_stub_um"]
            side = round(len(d["parts"][0]["package"]["sites"]) ** 0.5)
            target = folder / "CAM"
            again = run(request, target)
            assert again["routes"] == v["routes"]
            info["readback"] = verify(
                target, d, v["routes"], synthetic_array=oracle(side)
            )
    return info


def pareto(rows):
    # Only compare complete candidates. An open board cannot win by
    # omitting trace length or expensive vias.
    feasible = {
        key: (v["via"], v["length_um"], v["expanded"])
        for key, v in rows.items()
        if v["ok"] and key != "old"
    }

    def dominates(x, y):
        return x != y and all(a <= b for a, b in zip(x, y))

    return [
        k
        for k, v in feasible.items()
        if not any(dominates(p, v) for p in feasible.values())
    ]


def verify_suite(folder):
    folder.mkdir(exist_ok=False, parents=True)
    modes = ["old", "first", "reserve", "matching"]
    totals = Counter()
    report = dict(
        exe_sha256=sha(EXE), cases={}, rejections={}, qualified=False, measured=False
    )
    for name, q in cards():
        rows = {m: review(q, folder / name / m, m) for m in modes}
        frontier = pareto(rows)
        for k, v in rows.items():
            totals[k] += int(v["ok"])
        totals["union"] += int(bool(frontier))
        report["cases"][name] = dict(results=rows, pareto=frontier)
        print(name, [rows[k].get("connected") for k in modes], frontier, flush=True)
    for n in (0, 1, 6, 80):
        q = dict(fixture(), board_limit=n)
        row = review(q, folder / f"limit{n}", "reserve")
        assert not row["ok"] and row["expanded"] <= n
        report["rejections"][f"budget{n}"] = row["expanded"]
    for case, change in [
        ("bad_layers", dict(bus_layers=[1, 2, 8])),
        ("bad_policy", dict(bus_access="custom")),
        ("negative_budget", dict(board_limit=-1)),
    ]:
        fail = run(dict(fixture(), **change), strict=False)
        assert fail.get("error"), case
        report["rejections"][case] = fail["error"]
    good = run(fixture())
    assert good["ok"]
    for case in ["missing_return", "broken_pair", "polarity", "pitch", "tail_budget"]:
        q = fixture()
        routes = deepcopy(good["routes"])
        if case == "missing_return":
            routes = [v for v in routes if v["net"] != "GND"]
        elif case == "broken_pair":
            r = next(r for r in routes if r["net"] == "P0")
            r["lines"].pop()
        elif case == "polarity":
            q["board"]["coupled"][0]["pins"][1].reverse()
        elif case == "pitch":
            q["board"]["coupled"][0]["pitch"] += 32
        else:
            q = terminated(500)
            v = run(q)
            assert len(v["coupled"]) == 1
            routes = v["routes"]
            q["board"]["coupled"][0]["max_stub_um"] = 100
        check = run(dict(op="check", board=q["board"], routes=routes), strict=False)
        assert not check.get("ok"), case
        report["rejections"][case] = check.get("error") or check.get("open")
    report["totals"] = dict(totals)
    report["limits"] = (
        "Union is an offline comparison of separately budgeted policies. A coupon checks geometry, not electrical compliance."
    )
    save(folder / "summary.json", report)
    print(dict(totals))


if __name__ == "__main__":
    args = ArgumentParser()
    args.add_argument("--out", required=True, type=Path)
    verify_suite(args.parse_args().out)
