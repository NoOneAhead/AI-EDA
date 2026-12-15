"""No preassigned part coordinates. Independent placement, anomaly and replay checks."""

from pathlib import Path
from copy import deepcopy
from argparse import ArgumentParser
from common_024 import save, run, sha, EXE
from boards_022 import board, passive, part
from stress_022 import array


def fixture(size=14, count=96):
    d = board(112000, 84000, 8, ["GND", "VDD"], False)
    d.update(
        line=110,
        gap=104,
        planes={"2": "GND", "4": "VDD", "7": "GND"},
        through_um=[254, 214, 460],
        min_finished_um=200,
        coupled=[],
        budget=30000,
    )
    fp = array(size, "square")
    fp["lands"]["a"]["mask"] = [500, 500]
    g = [s[0] for s in fp["sites"]]
    pins = {g[0]: "GND", g[-1]: "VDD", g[size + 1]: "P", g[2 * size + 1]: "N"}
    for j in range(5, size * size // 2, size):
        pins[g[j]] = "VDD"
        pins[g[j + 1]] = "GND"
    for site in fp["sites"]:
        if site[0] not in pins:
            site[2] = "unused"
    for ref in ("X", "Y"):
        part(d, ref, "SYNTHETIC_ARRAY", 0, 0, pins, fp)
    d["coupled"].append(
        dict(
            nets=["P", "N"],
            pins=[
                [f"{id}.{g[p]}" for p in (size + 1, 2 * size + 1)] for id in ("X", "Y")
            ],
            pitch=300,
            skew=500,
            free=9000,
            via_pitch_um=800,
            transitions=2,
            reference=2,
            stitch=2400,
        )
    )
    groups = []
    for j in range(count):
        ref = "C" + str(j + 1)
        passive(d, ref, "CAP", 0, 0, "VDD", "GND")
        if j % 8 == 0:
            groups.append(dict(owner=("X", "Y")[j // 8 % 2], members=[], kind="bypass"))
        groups[-1]["members"].append(ref)
    for p in d["parts"]:
        del p["at"]
    return dict(
        op="arrange",
        board=d,
        groups=groups,
        placement=dict(step=700, beam=2, budget=1600000, corridor=15000),
    )


def audit(q, v):
    assert v["ok"] and not v["routed"] and not v["qualified"]
    expected = {p["id"]: p for p in q["board"]["parts"]}
    actual = v["board"]["parts"]
    assert len(expected) == len(actual) == len(v["order"]) == len(set(v["order"]))
    assert len(v["anchors"]) == sum(len(g["members"]) for g in q["groups"])
    assert sum(v["stages"]) == v["tried"] <= q["placement"]["budget"]
    placed = {}
    board = q["board"]
    for item in actual:
        id = item["id"]
        p = expected[id]
        assert "at" not in p and p["bind"] == item["bind"] and p["mpn"] == item["mpn"]
        fp = p["package"]
        half = [k // 2 + fp["court"] + fp["tolerance"] for k in fp["body"]]
        if item["rot"] % 180:
            half.reverse()
        low = [x - k for k, x in zip(half, item["at"])]
        high = [x + k for k, x in zip(half, item["at"])]
        assert min(low) >= 300 and all(
            a <= b - 300 for a, b in zip(high, board["size"])
        )
        for a, b in placed.values():
            assert any(high[i] < a[i] or low[i] > b[i] for i in range(2))
        placed[id] = (low, high)
    assert len(placed) == len(expected)


def main(output):
    output.mkdir(exist_ok=False, parents=True)
    summary = dict(
        exe_sha256=sha(EXE), samples={}, failures={}, physical=False, qualified=False
    )
    for size, n in [(8, 6), (12, 42), (14, 98), (16, 158)]:
        q = fixture(size, n)
        stage = output / str(n)
        save(stage / "input.json", q)
        r = run(q, strict=False)
        save(stage / "result.json", r)
        if r.get("ok"):
            audit(q, r)
            assert r["board"] == run(q)["board"]
            summary["samples"][n] = dict(
                placed=n + 2, anchors=n, tested=r["tried"], parts_sha=r["key"]
            )
            if n < 10:
                route = dict(
                    op="solve",
                    solver="mixed",
                    board=r["board"],
                    detail=True,
                    bus_prune=True,
                )
                wires = run(route)
                save(stage / "routes.json", wires)
                assert sum(wires["diagnostic"]["work"].values()) == wires["expanded"]
                replay = run(dict(op="check", board=r["board"], routes=wires["routes"]))
                assert wires["open"] == replay["open"]
                summary["samples"][n].update(
                    connected=wires["connected"], nets=wires["nets"], open=wires["open"]
                )
        else:
            summary["samples"][n] = {"error": r["error"]}
        print(n, summary["samples"][n], flush=True)
    for name in (
        "bad_kind",
        "unknown_member",
        "owner_self",
        "double",
        "cycle",
        "empty",
        "foreign_pin",
        "budget",
    ):
        request = fixture(8, 6)
        g = request["groups"][0]
        if name == "bad_kind":
            g["kind"] = "unknown"
        elif name == "unknown_member":
            g["members"].append("Z")
        elif name == "owner_self":
            g["members"].append("X")
        elif name == "double":
            request["groups"].append(deepcopy(g))
        elif name == "cycle":
            request["groups"].append(dict(owner="C1", kind="clock", members=["X"]))
        elif name == "empty":
            g["members"] = []
        elif name == "foreign_pin":
            g["pin"] = "Y.A1"
        elif name == "budget":
            request["placement"]["budget"] = 1
        fail = run(request, strict=False)
        assert not fail.get("ok") and fail.get("error")
        summary["failures"][name] = fail["error"]
    save(output / "summary.json", summary)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    main(parser.parse_args().out)
