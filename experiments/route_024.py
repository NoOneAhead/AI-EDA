"""A priori dispatch. The full 70-deck SHA set and failed candidates stay intact."""

from common_024 import run, sha, save, OUT, EXE, read, deepcopy, ThreadPoolExecutor
from stress_023 import requests, encode, call, ROOT
import sys
import hashlib


def paired():
    ref = read("examples/route23/D.json")
    rows = []
    for count, angle in [
        (1, False),
        (3, False),
        (5, False),
        (1, True),
        (3, True),
        (2, False),
        (4, False),
    ]:
        q = deepcopy(ref)
        q["detail"] = True
        b = q["board"]
        for k, z in enumerate(b["coupled"]):
            z["transitions"] = count
            p = next(v for v in b["parts"] if v["id"] == f"J{k + 2}")
            if angle:
                p.update(at=[33000, 1900 if k == 0 else 30100], rot=0)
            if count % 2 == 0:
                p.update(bottom=False, rot=(p["rot"] + 180) % 360)
        v = run(q, strict=False)
        print(
            count,
            angle,
            v.get("ok"),
            str(v.get("error") or v.get("errors"))[:140],
            v.get("coupled"),
            flush=True,
        )
        if v.get("ok"):
            assert (
                all(r["paired_transitions"] == count for r in v["coupled"])
                and len(v["coupled"]) == 2
            )
            assert run(dict(op="check", board=b, routes=v["routes"]))["ok"]
        rows.append(dict(query=q, answer=v))
    save(OUT / "pair.json", rows)


def stress():
    old = read(ROOT / "A/guided.json")["cases"]
    ids = {(v["type"], v["layers"], v["budget"]): v for v in old}

    def one(z):
        key, q, _ = z
        src = ids[key]
        assert hashlib.sha256(encode(q)).hexdigest() == src["digest"]
        q = dict(q, detail=True)
        v, t = call(q, EXE)
        check = run(
            dict(op="check", board=q["board"], routes=v["routes"]), strict=False
        )
        assert sorted(check["open"]) == sorted(v["open"])
        assert v["geometry_drc"] and src["summary"]["key"] == v["key"]
        summary = {
            k: v[k]
            for k in [
                "key",
                "connected",
                "nets",
                "expanded",
                "ok",
                "geometry_drc",
                "via",
                "search_us",
                "open",
                "layer_um",
                "length_um",
                "failure",
            ]
        }
        print(key, summary["connected"], summary["expanded"], flush=True)
        return dict(
            key=key,
            digest=src["digest"],
            summary=summary,
            perf=t,
            errors=v["errors"],
            previous={
                k: src["summary"][k] for k in ("connected", "expanded", "search_us")
            },
        )

    with ThreadPoolExecutor(3) as ex:
        rows = list(ex.map(one, requests()))
    assert len(rows) == 70

    def summary(t):
        r = [v["summary"] for v in rows if v["key"][2] == t]
        return dict(
            connected=sum(v["connected"] for v in r),
            total=sum(v["nets"] for v in r),
            passed=sum(v["ok"] for v in r),
            expanded=sum(v["expanded"] for v in r),
            search_us=sum(v["search_us"] for v in r),
        )

    save(
        OUT / "stress.json",
        dict(cases=rows, engine=sha(EXE), low=summary(1200), high=summary(20000)),
    )
    print(summary(20000))


if __name__ == "__main__":
    for arg in sys.argv[1:] or ["paired", "stress"]:
        globals()[arg]()
