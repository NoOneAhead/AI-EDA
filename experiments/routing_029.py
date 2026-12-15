"""Isolate the legacy local repair gate and account for guided search budgets."""

import hashlib
import sys
from collections import Counter
from pathlib import Path
from common_024 import EXE, ThreadPoolExecutor, read, run, save, sha
from stress_023 import requests, encode, call

OUT = Path("build/s29")


def frozen():
    baseline = read("output/v0.28.0/routing/stress.json")["cases"]
    cases = {tuple(r["key"]): r for r in baseline}
    assert len(cases) == 70
    for key, q, _ in requests():
        row = cases.pop(key)
        assert hashlib.sha256(encode(q)).hexdigest() == row["digest"]
        if key[2] == 20000:
            yield key, q, row
    assert not cases


def prepare():
    selected = [
        q
        for (name, layers, _), q, _ in frozen()
        if layers == 4 and name in ("16", "20")
    ]
    assert len(selected) == 2
    save(OUT / "ablation-input.json", selected)


def guided():
    def one(item):
        key, q, baseline = item
        v, perf = call(dict(q, solver="guided", detail=True), EXE)
        check = run(
            dict(op="check", board=q["board"], routes=v["routes"]), strict=False
        )
        assert sorted(check["open"]) == sorted(v["open"])
        assert v["geometry_drc"] and check["geometry_drc"]
        assert baseline["summary"]["key"] == v["key"]
        d = v["diagnostic"]
        nets = d["net"]
        cap = key[2] * len(nets)
        assert len(nets) == v["nets"]
        assert sum(m["expanded"] for m in nets.values()) == v["expanded"]
        assert cap == v["expanded"] + d["remaining"]
        assert all(m["expanded"] <= key[2] for m in nets.values())
        reasons = Counter(e.split()[0] for e in v["errors"].values())
        assert len(v["open"]) == sum(reasons.values())
        blockers = Counter()
        for k in v["open"]:
            blockers.update(nets[k]["blockers"])
        results = dict(
            key=key,
            digest=baseline["digest"],
            nets=len(nets),
            open=v["open"],
            reasons=reasons,
            cap=cap,
            expanded=v["expanded"],
            available=d["remaining"],
            saturated=sum(nets[k]["expanded"] == key[2] for k in v["open"]),
            top_denials=blockers.most_common(5),
            rounds=[
                [r["round"], len(r["open"]), r["expanded"]] for r in d["iterations"]
            ],
            search_us=v["search_us"],
            peak_bytes=perf["peak_bytes"],
        )
        print(key, len(v["open"]), v["expanded"], flush=True)
        return results

    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(one, frozen()))
    assert len(rows) == 35
    save(OUT / "guided-result.json", dict(engine=sha(EXE), rows=rows))


def guards():
    from copy import deepcopy

    qs = {(key[0], key[1]): q for key, q, _ in frozen()}
    rows = []

    def check(name, q, cap):
        v = run(dict(q, detail=True, board_limit=cap), strict=False)
        z = run(dict(op="check", board=q["board"], routes=v["routes"]), strict=False)
        assert z["geometry_drc"] and v["geometry_drc"]
        assert sorted(z["open"]) == sorted(v["open"])
        assert v["ok"] == (not z["open"])
        d = v["diagnostic"]
        assert cap == v["expanded"] + d["remaining"]
        rows.append(
            dict(
                case=name,
                cap=cap,
                expanded=v["expanded"],
                connected=v["connected"],
                nets=v["nets"],
                reason=d.get("channel_rejected"),
            )
        )
        print(rows[-1], flush=True)
        return v

    for n in (0, 1, 12000):
        r = check("interrupted", qs["12", 4], n)
        assert not r["ok"] and r["expanded"] <= n

    blocked = deepcopy(qs["12", 4])
    # An exclusion fence outside the array leaves every original pad legal.
    blocked["board"]["rules"] = dict(
        exclusion=[
            [layer, [28000 + x, 18000 + y], [w, h]]
            for layer in range(1, 5)
            for x, y, w, h in [
                (0, 5100, 10400, 200),
                (0, -5100, 10400, 200),
                (5100, 0, 200, 10400),
                (-5100, 0, 200, 10400),
            ]
        ]
    )
    r = check("fenced", blocked, 24000)
    assert not r["ok"] and r["diagnostic"]["channel_rejected"]["expanded"] > 0

    q = deepcopy(qs["12", 4])
    b = q["board"]
    p = b["parts"][0]
    p["at"][0] = 15000
    z = deepcopy(p)
    z.update(
        id="U2",
        at=[41000, 18000],
        bind={k: "other_" + name for k, name in p["bind"].items()},
    )
    b["parts"].append(z)
    b["probes"].extend(z["bind"].values())
    r = check("dual field", q, 180000)
    assert r["ok"] and r["diagnostic"]["method"] == "channel_flow"

    for flip in (False, True):
        for angle in (0, 90, 180, 270):
            q = deepcopy(qs["irregular", 4])
            q["board"]["parts"][0].update(rot=angle, bottom=flip)
            r = check(f"stagger-{flip}-{angle}", q, 180000)
            assert r["ok"] and r["diagnostic"]["method"] == "channel_flow"

    save(OUT / "routing-guards.json", dict(engine=sha(EXE), rows=rows))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    for op in sys.argv[1:] or ["prepare", "guided", "guards"]:
        {"prepare": prepare, "guided": guided, "guards": guards}[op]()
