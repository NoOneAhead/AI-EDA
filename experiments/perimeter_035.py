"""Frozen endpoint corpus and separate orientation/permutation stress. No seed routes."""

import hashlib
import os
import random
from math import isqrt
from pathlib import Path
from tempfile import TemporaryDirectory

from cam_022 import verify
from common_024 import EXE, deepcopy, enc, run, save, sha
from endpoints_030 import cards, fixed, guards
from stress_023 import encode

BASE = Path(os.getenv("PERIMETER_BASE", "build/s34/ship.exe")).resolve()
OUT = Path(os.getenv("PERIMETER_OUT", "build/s35/perimeter"))


def variants():
    # Keep the original 180-degree top receiver in the historical denominator.
    for bottom in (False, True):
        for angle in (0, 90, 180, 270):
            if angle == 180 and not bottom:
                continue
            yield (
                f"receiver-{int(bottom)}-{angle}",
                fixed(8, 6, False, angle, bottom, True),
            )
    for turns in (1, 2, 3):
        q = fixed(8, 6, False, 180, False, True)
        d = q["board"]
        for _ in range(turns):
            x, y = d["size"]
            d["size"] = [y, x]
            for p in d["parts"]:
                p["at"] = [y - p["at"][1], p["at"][0]]
                p["rot"] = (p.get("rot", 0) + 90) % 360
            for h in d["npth"]:
                h[0] = [y - h[0][1], h[0][0]]
        yield f"global-{turns * 90}", q
    for n in (7, 8, 9):
        for seed in (31, 229, 401):
            q = fixed(n, 6, False, 180, False, False)
            bind = q["board"]["parts"][-1]["bind"]
            names = list(bind.values())
            random.Random(seed).shuffle(names)
            bind.update(zip(bind, names))
            yield f"permutation-{n}-{seed}", q


def square_oracle(n):
    # Independent 0.8 mm full square array. The remaining CAM checks include
    # pin map, placement, artwork, layer connectivity and Excellon drill spans.
    assert 2 <= n <= 20
    origin = (n - 1) * 400
    return {
        row + str(i + 1): (800 * i - origin, origin - 800 * j, row + str(i + 1))
        for j, row in enumerate("ABCDEFGHJKLMNPRTUVWY"[:n])
        for i in range(n)
    }


def evidence(r, d, q, exe):
    assert "error" not in r and r["geometry_drc"] and r["erc"], str(r)[:350]
    check = run(dict(op="check", board=d, routes=r["routes"]), strict=False, exe=exe)
    assert check["geometry_drc"] and sorted(check["open"]) == sorted(r["open"])
    assert check["ok"] == r["ok"] == (not r["open"])
    assert not d["probes"] and all(v["probe"] is None for v in r["routes"])
    diag = r["diagnostic"]
    assert diag["method"] == "fixed"
    assert sum(diag["work"].values()) == r["expanded"]
    assert max(diag["work"].values(), default=0) <= d["budget"]
    assert r["expanded"] + diag["remaining"] == min(
        d["budget"] * r["nets"], q.get("board_limit", 10**20)
    )
    if exe == EXE:
        steps = diag["perimeter"]
        overhead = sum(steps[k] for k in ("arms", "candidates", "turns", "drills"))
        assert (
            steps["feasible"]
            <= steps["attempts"]
            <= overhead
            <= r["expanded"] - diag["access"]
        )
    return {
        k: r[k]
        for k in (
            "key",
            "ok",
            "nets",
            "connected",
            "open",
            "expanded",
            "via",
            "length_um",
            "errors",
            "diagnostic",
        )
    } | dict(routes_sha256=hashlib.sha256(enc(r["routes"])).hexdigest())


def readback(q, r, inject):
    d = q["board"]
    synth = [p for p in d["parts"] if p["mpn"] == "SYNTHETIC_ARRAY"]
    expected = square_oracle(isqrt(len(synth[0]["bind"]))) if synth else None
    with TemporaryDirectory(dir=OUT) as tmp:
        path = Path(tmp) / "cam"
        fresh = run(q, path)
        assert fresh["routes"] == r["routes"] and fresh["diagnostic"] == r["diagnostic"]
        report = verify(path, d, r["routes"], synthetic_array=expected)
        assert report["nets"] == r["nets"]
        if inject:
            bad = deepcopy(d)
            bind = bad["parts"][-1]["bind"]
            keys = list(bind)
            i, j = keys[:2]
            bind[i], bind[j] = bind[j], bind[i]
            try:
                verify(path, bad, r["routes"], synthetic_array=expected)
            except ValueError as err:
                assert str(err).startswith(("open ", "short ")), str(err)
                report["swapped_rejected"] = str(err)
            else:
                raise AssertionError("CAM accepted swapped IOs")
            corrupt = deepcopy(expected)
            x, y, s = corrupt[i]
            corrupt[i] = (x + 1, y, s)
            try:
                verify(path, d, r["routes"], synthetic_array=corrupt)
            except ValueError as err:
                assert str(err).startswith("oracle "), str(err)
                report["misplaced_rejected"] = str(err)
            else:
                raise AssertionError("CAM accepted 1 um contact shift")
    return report


def compare(tag, q):
    payload = dict(q, solver="endpoints", detail=True)
    d = q["board"]
    row = dict(
        id=tag,
        sha256=hashlib.sha256(encode(q)).hexdigest(),
        payload_sha256=hashlib.sha256(enc(payload)).hexdigest(),
    )
    for label, exe in (("old", BASE), ("new", EXE)):
        r = run(payload, strict=False, exe=exe)
        row[label] = evidence(r, d, payload, exe)
    legacy = run(dict(payload, solver="endpoints_v34"), strict=False)
    same = evidence(legacy, d, payload, EXE)
    new, old = row["new"], row["old"]
    for key in ("key","open","connected","expanded","routes_sha256","length_um","via"):
        assert same[key] == old[key], (tag,key)
    row["legacy_reproduced"] = True
    assert old["key"] == new["key"] and old["nets"] == new["nets"]
    row["newly_closed"] = sorted(set(old["open"]) - set(new["open"]))
    row["newly_open"] = sorted(set(new["open"]) - set(old["open"]))
    row["same_routes"] = new["routes_sha256"] == old["routes_sha256"]
    special = tag == "peer-8x8-6"
    if new["ok"]:
        row["readback"] = readback(payload, r, special)
    if special:
        start, end = (a["expanded"] for a in new["diagnostic"]["rounds"][:2])
        row["caps"] = []
        for limit in (start, (start + end) // 2, end - 1, end):
            trial = dict(payload, board_limit=limit)
            cut = evidence(run(trial, strict=False), d, trial, EXE)
            assert not cut["ok"]
            row["caps"].append(
                dict(
                    limit=limit,
                    expanded=cut["expanded"],
                    open=cut["open"],
                    perimeter=cut["diagnostic"]["perimeter"],
                )
            )
    print(
        tag,
        old["connected"],
        new["connected"],
        "/",
        new["nets"],
        row["newly_open"],
        flush=True,
    )
    return row


def total(rows, variant):
    items = [r[variant] for r in rows]
    return {
        k: sum(v[k] for v in items)
        for k in ("ok", "connected", "nets", "expanded", "via", "length_um")
    }


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    if not BASE.is_file() or sha(BASE) == sha(EXE):
        raise ValueError("Set PERIMETER_BASE to the v0.34.0 engine")
    OUT.mkdir(parents=True, exist_ok=True)
    result = dict(engine=sha(EXE), baseline=sha(BASE), guards=guards())
    for key, collection in (
        ("fixed", ((name, q) for name, q, _ in cards())),
        ("transfer", variants()),
    ):
        rows = [compare(name, q) for name, q in collection]
        result[key] = dict(cases=rows, old=total(rows, "old"), new=total(rows, "new"))
        print(key, result[key]["old"], result[key]["new"], flush=True)
        save(OUT / "perimeter.json", result)


if __name__ == "__main__":
    main()
