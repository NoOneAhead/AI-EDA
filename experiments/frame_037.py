"""Public fixed-endpoint inputs. Rotate input geometry independently, never the cost cap."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from common_024 import EXE, read, save, run, sha, deepcopy, enc
from coupon_036 import coupon
from perimeter_035 import variants, square_oracle
from endpoints_030 import cards, fixed
from cam_022 import verify
from math import isqrt

OUT = Path(os.getenv("FRAME37_OUT", "build/s37/results"))
CATALOG = Path(os.getenv("FRAME37_PARTS", "library/bga/parts.json"))


def spin(q):
    q = deepcopy(q)
    b = q["board"]
    width, height = b["size"]

    def transform(pt):
        return [height - pt[1], pt[0]]

    def edge(key):
        return dict(top="right", right="bottom", bottom="left", left="top")[key]

    b["size"] = [height, width]
    for p in b["parts"]:
        p["at"] = transform(p["at"])
        p["rot"] = (p.get("rot", 0) + 90) % 360
    for h in b["npth"]:
        h[0] = transform(h[0])
    rules = b.get("rules", {})
    for item in b.get("overhang", {}).values():
        item[0] = edge(item[0])
    for m in rules.get("edge", {}).values():
        for row in m:
            row[0] = edge(row[0])
            row[2] = (row[2] + 90) % 360
    for a in rules.get("rotation", {}).values():
        a[:] = [(k + 90) % 360 for k in a]
    for window in rules.get("window", {}).values():
        low, high = map(transform, window)
        window[:] = [[high[0], low[1]], [low[0], high[1]]]
    for name in ("exclusion", "no_body"):
        for row in rules.get(name, []):
            row[1] = transform(row[1])
            row[2] = row[2][::-1]
    return q


def rotate_routes(routes, height):
    routes = deepcopy(routes)

    def turn(p):
        return [height - p[1], p[0]]

    for r in routes:
        for h in r["vias"]:
            h["at"] = turn(h["at"])
        for line in r["lines"]:
            line[:2] = [turn(p) for p in line[:2]]
    return routes


def execute(q, method):
    payload = dict(q, solver=method, detail=True)
    r = run(payload, strict=False)
    assert r["geometry_drc"] and r["erc"] and not q["board"]["probes"]
    assert all(t["probe"] is None for t in r["routes"])
    check = run(dict(op="check", board=q["board"], routes=r["routes"]), strict=False)
    assert r["ok"] == check["ok"] == (not r["open"]) and sorted(
        check["open"]
    ) == sorted(r["open"])
    m = r["diagnostic"]
    cap = q["board"]["budget"] * r["nets"]
    assert sum(m["work"].values()) == r["expanded"]
    assert max(m["work"].values(), default=0) <= q["board"]["budget"]
    assert r["expanded"] + m["remaining"] == min(cap, q.get("board_limit", cap))
    if method == "frame":
        frame = m["frame"]
        assert (
            frame["solves"] == 1
            and frame["verified"]
            and frame["degrees"] in (0, 90, 180, 270)
        )
    return r


def row(name, q):
    case = dict(id=name, request_hash=hashlib.sha256(enc(q)).hexdigest())
    for method in ("endpoints", "frame"):
        r = execute(q, method)
        case[method] = {
            k: r[k]
            for k in (
                "key",
                "ok",
                "connected",
                "nets",
                "via",
                "length_um",
                "expanded",
                "open",
                "errors",
                "diagnostic",
            )
        }
        case[method]["routes_hash"] = hashlib.sha256(enc(r["routes"])).hexdigest()
    p = case["endpoints"]
    assert p["key"] == r["key"]
    case["new_open"] = sorted(set(r["open"]) - set(p["open"]))
    case["new_closed"] = sorted(set(p["open"]) - set(r["open"]))
    case["affected_pins"] = sorted(
        pin["id"] for pin in r["pins"] if pin["net"] in case["new_open"]
    )
    if r["ok"]:
        b = q["board"]
        synth = next((t for t in b["parts"] if t["mpn"] == "SYNTHETIC_ARRAY"), None)
        oracle = square_oracle(isqrt(len(synth["bind"]))) if synth else None
        lib = read("library/hdi/index.json")["entries"] | read(
            "library/hdi/parts23.json"
        )
        with TemporaryDirectory(dir=OUT) as td:
            path = Path(td) / "readback"
            cold = run(dict(q, solver="frame", detail=True), path)
            assert cold["routes"] == r["routes"]
            case["readback"] = verify(path, b, r["routes"], lib, synthetic_array=oracle)
    print(name, p["connected"], r["connected"], r["nets"], r["expanded"], flush=True)
    return case


def orbit(q):
    current = q
    first = execute(current, "frame")
    ref = first["routes"]
    angle = first["diagnostic"]["frame"]["degrees"]
    for _ in range(4):
        ref = rotate_routes(ref, current["board"]["size"][1])
        current = spin(current)
        v = execute(current, "frame")
        assert (
            v["routes"] == ref
            and first["expanded"] == v["expanded"]
            and first["open"] == v["open"]
        )
        angle = (angle - 90) % 360
        assert v["diagnostic"]["frame"]["degrees"] == angle
    return dict(
        expanded=first["expanded"], nets=first["nets"], open=first["open"], rotations=4
    )


def guards():
    q = fixed(4, 4, True, 90, False, False)
    b = q["board"]
    b["rules"].update(
        window={"U1": [[8000, 10000], [19000, 29000]]},
        rotation={"U1": [0]},
        exclusion=[[2, [27000, 17000], [700, 16000]]],
        no_body=[[1, [30000, 20000], [2000, 4000], 0]],
    )
    b["rules"]["edge"] = {"J1": [["right", 12000, 90]]}
    result = [orbit(q)]
    for limit in (0, 1, 500):
        result.append(orbit(dict(q, board_limit=limit)))
    for invalid in (-1, 1.5, True):
        check = run(dict(q, board_limit=invalid, solver="frame"), strict=False)
        assert "error" in check
    cold = execute(q, "frame")
    broken = deepcopy(cold["routes"])
    broken.pop()
    assert not run(dict(op="check", board=b, routes=broken), strict=False)["ok"]
    result.append(orbit(fixed(8, 6, False, 180, False, True)))
    return result


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    OUT.mkdir(parents=True, exist_ok=True)
    mcu = read(CATALOG)["interfaces"]["mcu"]
    cases = {"fixed": ((tag, q) for tag, q, _ in cards()), "variants": variants()}
    for full in (False, True):
        cases["stress" if full else "coupon"] = [
            (
                f"full-{int(full)}-{angle}-{int(bottom)}",
                coupon(mcu, full, angle, bottom),
            )
            for angle, bottom in (
                (0, False),
                (90, False),
                (180, False),
                (270, False),
                (0, True),
            )
        ]
    cases["application"] = [
        (f"application-{i}", read(path))
        for i, path in enumerate(
            filter(None, os.getenv("FRAME37_REQUESTS", "").split(os.pathsep))
        )
    ]
    data = dict(engine=sha(EXE), guards=guards(), qualified=False, measured=False)
    for label, deck in cases.items():
        rows = [row(name, q) for name, q in deck]
        data[label] = rows
        print(
            label,
            [
                (
                    sum(r[method]["ok"] for r in rows),
                    sum(r[method]["connected"] for r in rows),
                )
                for method in ("endpoints", "frame")
            ],
            flush=True,
        )
        save(OUT / "summary.json", data)


if __name__ == "__main__":
    main()
