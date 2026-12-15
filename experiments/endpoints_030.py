"""Paired tests for constrained, fixed endpoints. Run from the repository root."""

import hashlib
import os
import random
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from boards_022 import board, part, source
from cam_022 import verify
from common_024 import EXE, read, run, save, sha
from stress_022 import array
from stress_023 import call, encode

OUT = Path(os.getenv("ENDPOINTS30_OUT", "build/s30/results"))


def fixed(n, layers, fixture, angle, flip, shuffle):
    d = board(56000, 42000, layers, [], False)
    d.update(budget=20000)
    fp = array(n, "square")
    pins = [p[0] for p in fp["sites"]]
    names = [f"IO{i}" for i in range(len(pins))]
    part(d, "U1", "SYNTHETIC_ARRAY", 14000, 21000, dict(zip(pins, names)), fp)
    if shuffle:
        random.Random(167).shuffle(names)
    if fixture:
        groups = (len(names) + 15) // 16
        for i in range(groups):
            source(d, 44000, 42000 * (2 * i + 1) // (2 * groups), names[i::groups])
            d["parts"][-1].update(id=f"J{i + 1}", rot=angle, bottom=flip)
    else:
        part(
            d,
            "U2",
            "SYNTHETIC_ARRAY",
            42000,
            21000,
            dict(zip(pins, names)),
            fp,
            angle,
            flip,
        )
    d["rules"] = {"fixed": [p["id"] for p in d["parts"]]}
    return dict(op="solve", board=d)


def cards():
    for i in range(5):
        data = read(f"output/v0.23.0/C/trial-{i}.json")["result"]
        yield f"historical-{i}", dict(op="solve", board=data["board"]), data
    for n, L, fixture, angle, flip, shuffle in [
        (4, 4, True, 90, False, False),
        (5, 6, True, 270, True, True),
        (5, 4, False, 180, False, False),
        (6, 6, False, 90, True, True),
        (8, 8, False, 270, False, True),
        (8, 6, False, 180, False, True),
    ]:
        tag = f"{'pad' if fixture else 'peer'}-{n}x{n}-{L}"
        yield tag, fixed(n, L, fixture, angle, flip, shuffle), None


def check(case):
    tag, q, historical = case
    d = q["board"]
    row = dict(id=tag, sha256=hashlib.sha256(encode(q)).hexdigest())
    for mode in ("guided", "endpoints"):
        r, t = call(dict(q, solver=mode, detail=True), EXE)
        assert r["geometry_drc"] and r["erc"]
        confirm = run(dict(op="check", board=d, routes=r["routes"]), strict=False)
        assert confirm["geometry_drc"] and sorted(confirm["open"]) == sorted(r["open"])
        assert confirm["ok"] == r["ok"] == (not r["open"])
        assert not d["probes"] and all(v["probe"] is None for v in r["routes"])
        if historical:
            assert historical["key"] == r["key"]
            if mode == "guided":
                assert historical["open"] == r["open"]
        row[mode] = {
            k: r[k]
            for k in (
                "key",
                "nets",
                "connected",
                "open",
                "expanded",
                "via",
                "length_um",
                "errors",
            )
        }
        row[mode].update(ms=t["ms"], peak_bytes=t["peak_bytes"])
        if mode == "endpoints":
            diag = r["diagnostic"]
            assert diag["method"] == "fixed"
            assert sum(diag["work"].values()) == r["expanded"]
            assert max(diag["work"].values()) <= d["budget"]
            assert r["expanded"] + diag["remaining"] == d["budget"] * r["nets"]
            row[mode]["rounds"] = diag["rounds"]
            row[mode]["access"] = diag["access"]
            if historical:
                assert r["ok"]
                with TemporaryDirectory(dir=OUT) as tmp:
                    p = Path(tmp) / "cam"
                    repeated, _ = call(dict(q, solver=mode, detail=True), EXE, p)
                    assert repeated["routes"] == r["routes"]
                    row["readback"] = verify(p, d, r["routes"])
        else:
            assert r["expanded"] <= d["budget"] * r["nets"]
    print(
        tag,
        row["guided"]["connected"],
        row["endpoints"]["connected"],
        row["endpoints"]["nets"],
        flush=True,
    )
    return row


def guards():
    q = fixed(4, 4, True, 90, False, False)
    q.update(solver="endpoints", detail=True)
    d = q["board"]
    for cap in (0, 1, 500):
        r = run(dict(q, board_limit=cap), strict=False)
        assert not r["ok"] and r["expanded"] + r["diagnostic"]["remaining"] == cap
    v = run(q)
    bad = deepcopy(d)
    bind = bad["parts"][-1]["bind"]
    bind["1"], bind["2"] = bind["2"], bind["1"]
    changed = run(dict(op="check", board=bad, routes=v["routes"]), strict=False)
    assert not changed.get("ok") and ("error" in changed or changed["open"])

    # Both closed rectangles span the complete height together. No layer
    # admits a path from the array on the left to the pads on the right.
    d["rules"]["exclusion"] = [
        [layer, [d["size"][0] // 2, y], [600, 22000]]
        for layer in range(1, len(d["copper"]) + 1)
        for y in (10500, 31500)
    ]
    r = run(q, strict=False)
    assert not r["ok"] and r["connected"] == 0 and r["geometry_drc"]
    return dict(cut_open=r["open"], swapped_rejected=True)


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(check, cards()))
    save(OUT / "endpoints.json", dict(engine=sha(EXE), cases=rows, guards=guards()))


if __name__ == "__main__":
    main()
