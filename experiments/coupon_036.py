"""Routing coupon. Every used MCU contact has a fixed destination. No functional claim."""

import math
import os
from pathlib import Path
from common_024 import EXE, deepcopy, read, run, save, sha, enc
from cam_022 import verify
from tempfile import TemporaryDirectory
import hashlib

MCU = Path(os.getenv("MCU036", "library/bga/parts.json"))
OUT = Path(os.getenv("ROUTE36_OUT", "build/s36/coupon"))


def stack():
    return dict(
        size=[80000, 60000],
        process="ML",
        line=120,
        gap=120,
        grid=100,
        copper=[18] * 8,
        dielectric=[80, 240, 240, 240, 240, 240, 80],
        through_um=[240, 200, 400],
        min_finished_um=200,
        planes={"2": "GND", "7": "V33"},
        ground="GND",
        pairs=[],
        probes=[],
        strategy="center",
        budget=50000,
        npth=[],
        parts=[],
    )


def assignments(mcu, full):
    binds = dict(mcu["required"])
    for ball in "A11 A12 J3 M3 K3 L3 M11 M12 L11 L12 D11 D12 L2 M2".split():
        binds[ball] = mcu["balls"][ball]["name"].split("-")[0].strip()
    available = [
        key for key, v in mcu["balls"].items() if key not in binds and v["gpio"]
    ]
    # Include several internal rows, independent of the product assignment.
    chosen = (
        available if full else [available[i * len(available) // 16] for i in range(16)]
    )
    for key in chosen:
        binds[key] = mcu["balls"][key]["name"].split("-")[0].strip()
    return binds


def radial(ball):
    x, y = ball
    return math.atan2(y, x)


def coupon(mcu, full=False, angle=0, bottom=False):
    d = stack()
    centre = [z // 2 for z in d["size"]]
    package = deepcopy(mcu["package"])
    bind = assignments(mcu, full)
    terminals = {}
    for site in package["sites"]:
        pin, _, role, (x, y), _ = site
        if pin not in bind:
            assert role == "signal"
            site[2] = "unused"
            continue
        net = bind[pin]
        terminals.setdefault(net, (x, y))
    d["parts"].append(
        dict(
            id="U1",
            mpn=mcu["mpn"],
            at=centre,
            rot=angle,
            bottom=bottom,
            bind=bind,
            package=package,
        )
    )
    # Generate fixed bare SMD test contacts at 2.54 mm spacing, never probes.
    # Pitch and frame set the available sites before looking at the netlist.
    pitch = 2540
    positions = []
    for ring in (1, 2):
        a, b = (h // pitch - ring for h in centre)
        for sign in (-1, 1):
            positions.extend([(x * pitch, sign * b * pitch) for x in range(-a, a + 1)])
            positions.extend([(sign * a * pitch, y * pitch) for y in range(1 - b, b)])
    names = sorted(terminals, key=lambda k: (radial(terminals[k]), k))
    positions.sort(key=radial)
    assert len(names) <= len(positions)
    for j, net in enumerate(names):
        x, y = positions[j * len(positions) // len(names)]
        at = [x + centre[0], y + centre[1]]
        role = "source" if net in ("V33", "GND") else "passive"
        package = dict(
            kind="contact",
            body=[1400, 1400],
            height=100,
            tolerance=0,
            court=100,
            sites=[["1", net, role, [0, 0], "t"]],
            lands={
                "t": dict(
                    size=[1400] * 2,
                    mask=[1500] * 2,
                    paste=[1200] * 2,
                    paste_offsets=[],
                    rect=False,
                    smd=False,
                )
            },
            source={"scope": "2.54 mm routing coupon, bare copper only"},
        )
        d["parts"].append(
            dict(id=f"T{j + 1}", mpn="COUPON", at=at, bind={"1": net}, package=package)
        )
    d["rules"] = {"fixed": [p["id"] for p in d["parts"]]}
    return dict(op="solve", solver="endpoints", detail=True, board=d)


def policies(q):
    # The first strategy is the original board. Geometry, bindings, layer and
    # process data stay fixed. Additional candidates have distinct cost records.
    assert q["solver"] == "endpoints" and q["board"]["strategy"] == "center"
    yield "center", q
    local = deepcopy(q)
    local["board"]["strategy"] = "channel"
    yield "channel", local
    if q["board"]["rules"].get("priority"):
        return
    # Rank inner balls by distance to the nearest edge. Never override an
    # explicit priority from a board. The contacts are not changed.
    inner = deepcopy(local)
    scores = {}
    for part in inner["board"]["parts"]:
        p = part.get("package") or {}
        if p.get("kind") not in ("BGA", "WLCSP", "CSP", "LGA"):
            continue
        u, v = p["body"]
        for pin, _, _, (x, y), _ in p["sites"]:
            name = part["bind"].get(pin)
            if name:
                scores[name] = max(
                    scores.get(name, 0), min(u // 2 - abs(x), v // 2 - abs(y))
                )
    if scores:
        inner["board"]["rules"]["priority"] = scores
        yield "inner_channel", inner


def metric(q, r):
    b = q["board"]
    assert r["geometry_drc"] and r["erc"] and not b["probes"]
    assert not any(t["probe"] for t in r["routes"])
    check = run(dict(op="check", board=b, routes=r["routes"]), strict=False)
    assert check["ok"] == r["ok"] and sorted(check["open"]) == sorted(r["open"])
    assert all(
        (h["drill"], h["tool"], h["finished"], h["land"], h["first"], h["last"])
        == ("through", *b["through_um"], 1, len(b["copper"]))
        for t in r["routes"]
        for h in t["vias"]
    )
    m = r["diagnostic"]
    assert m["method"] == "fixed" and sum(m["work"].values()) == r["expanded"]
    assert max(m["work"].values()) <= b["budget"]
    cap = min(q.get("board_limit", 10**20), b["budget"] * r["nets"])
    assert r["expanded"] + m["remaining"] == cap
    row = {
        k: r[k]
        for k in (
            "key",
            "nets",
            "connected",
            "open",
            "errors",
            "expanded",
            "via",
            "length_um",
            "return_risk",
            "balls",
            "escaped_confirmed",
        )
    }
    row.update(
        cap=cap,
        rounds=m["rounds"],
        work=m["work"],
        route_hash=hashlib.sha256(enc(r["routes"])).hexdigest(),
        request_hash=hashlib.sha256(enc(q)).hexdigest(),
    )
    return row


def summarize(name, q):
    rows = {}
    baseline = None
    best = None
    for method, query in policies(q):
        v = run(query, strict=False)
        if "error" in v:
            raise RuntimeError((name, method, v["error"]))
        row = metric(query, v)
        if baseline is None:
            baseline = set(row["open"])
        dropped = set(row["open"]) - baseline
        row["newly_open"] = sorted(dropped)
        row["affected_pins"] = sorted(p["id"] for p in v["pins"] if p["net"] in dropped)
        row["newly_closed"] = sorted(baseline - set(row["open"]))
        # Primary criteria in order. Dictionary iteration resolves exact ties.
        score = (len(row["open"]), row["via"], row["length_um"])
        if best is None or score < best[0]:
            best = (score, method, v, query)
        rows[method] = row
    _, choice, result, request = best
    report = dict(
        id=name,
        policies=rows,
        selected=choice,
        total_expanded=sum(r["expanded"] for r in rows.values()),
        total_cap=sum(r["cap"] for r in rows.values()),
    )
    if result["ok"]:
        with TemporaryDirectory(dir=OUT) as tmp:
            path = Path(tmp) / "art"
            repeat = run(request, path)
            assert repeat["routes"] == result["routes"]
            lib = read("library/hdi/index.json")["entries"] | read(
                "library/hdi/parts23.json"
            )
            report["readback"] = verify(path, request["board"], result["routes"], lib)
    save(OUT / (name + ".json"), report)
    print(
        name,
        [r["connected"] for r in rows.values()],
        result["nets"],
        choice,
        flush=True,
    )
    return report


def failures(q):
    old = q["board"]
    blocked = deepcopy(q)
    blocked["board"].update(
        strategy="channel", min_finished_um=old["through_um"][1] + 1
    )
    error = run(blocked, strict=False)
    assert "minimum finished bore" in error["error"]
    for limit in (0, 1, 500):
        probe = dict(q, board=dict(old, strategy="channel"), board_limit=limit)
        v = run(probe, strict=False)
        assert not v["ok"] and v["expanded"] + v["diagnostic"]["remaining"] == limit
    return dict(bore=error["error"], interrupted=[0, 1, 500])


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    OUT.mkdir(parents=True, exist_ok=True)
    mcu = read(MCU)["interfaces"]["mcu"]
    rows = []
    extra = []
    for full in (False, True):
        for angle, bottom in (
            (0, False),
            (90, False),
            (180, False),
            (270, False),
            (0, True),
        ):
            name = f"{int(full)}-{angle}-{int(bottom)}"
            rows.append(summarize(name, coupon(mcu, full, angle, bottom)))
    for i, path in enumerate(
        filter(None, os.getenv("ROUTE36_REQUESTS", "").split(os.pathsep))
    ):
        extra.append(summarize(f"application-{i}", read(path)))
    save(
        OUT / "summary.json",
        dict(
            coupon=rows,
            additional=extra,
            guards=failures(coupon(mcu)),
            engine=sha(EXE),
            mcu=sha(MCU),
            qualified=False,
            measured=False,
        ),
    )


if __name__ == "__main__":
    main()
