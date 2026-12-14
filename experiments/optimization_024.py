"""Reroute schematic variants or locally grow copper while preserving footprints and terminals."""

from common_024 import SRC, OUT, run, save, sha, EXE
from industry_024 import distribution
from legs_024 import bridge


def optimize_b():
    q = distribution()
    patch = dict(
        net="V5",
        layer=1,
        points=[[32000, 26000], [43800, 26000], [43800, 33400], [32000, 33400]],
        voids=[[[37500, 30000], [37900, 30000], [37900, 32000], [37500, 32000]]],
    )
    matrix = dict(
        net="V5",
        origin=[40400, 30000],
        pitch=[950, 950],
        cols=1,
        rows=1,
        land=600,
        bore=300,
    )
    w = dict(
        widths={n: dict(width_um=1400, max_neck_um=40000) for n in ["RAW", "SW", "V33"]}
    )
    c = [w, dict(patches=[patch]), dict(w, patches=[patch])]
    for location in [[38000, 30000], matrix["origin"]]:
        for i, j in [(1, 1), (2, 1), (3, 2)]:
            c.append(
                dict(
                    w,
                    patches=[patch],
                    arrays=[dict(matrix, origin=location, cols=i, rows=j)],
                )
            )
    spec = dict(
        net="SW",
        layer=1,
        amps=1.1,
        drop_v=0.003,
        loss_w=0.004,
        temp_c=65,
        length_mm=12,
        available_um=2400,
        max_neck_um=20000,
    )
    q["conditions"]["limits"] = {"rise_k": {"max": 40}, "max_drop_v": {"max": 0.020}}
    v = dict(
        q,
        op="power_optimize",
        objective="copper",
        candidates=c,
        design=spec,
        detail=False,
    )
    save(SRC / "B-search.json", v)
    rows = []
    for t in [70, 35]:
        job = dict(v, text=v["text"].replace("copper=0.07mm", f"copper={t / 1000}mm"))
        a = run(job)
        rows.append(dict(thickness=t, **a))
        print(
            t,
            a["selected"],
            [x.get("metrics", x.get("error")) for x in a["trials"]],
            flush=True,
        )
        if t == 70:
            assert a["ok"] and a["selected"] and a["change"].get("patches")
            save(SRC / "B.json", dict(q, reinforce=a["change"]))
    save(OUT / "search-B.json", dict(engine=sha(EXE), rows=rows))


def optimize_c():
    q = bridge()
    v = dict(
        q, op="power_optimize", objective="area", variants=[1, 2, 3, 4, 5], detail=False
    )
    save(SRC / "C-search.json", v)
    a = run(v)
    print(
        "layout",
        a["selected"],
        [x.get("metrics", x.get("error")) for x in a["trials"]],
        flush=True,
    )
    save(OUT / "search-C.json", dict(engine=sha(EXE), **a))
    for i, row in enumerate(a["trials"]):
        if row["ok"]:
            z = run(bridge(variant=i))
            assert z["revision"] == row["revision"] and z["ok"]
            row["loops"] = [
                {k: v for k, v in p.items() if k != "paths"} for p in z["loops"]
            ]
    save(OUT / "search-C.json", dict(engine=sha(EXE), **a))
    assert a["ok"]
    save(SRC / "C.json", bridge(variant=a.get("variant", 0)))


if __name__ == "__main__":
    optimize_b()
    optimize_c()
