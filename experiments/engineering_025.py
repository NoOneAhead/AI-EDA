"""Recompute from source every time. No changes to v0.24 evidence."""

from common_024 import (
    EXE,
    sha,
    save,
    read,
    Path,
    run,
    ThreadPoolExecutor,
    SRC,
)
import numpy as np
import os
import sys
import itertools
import time

P = Path("examples/pulse25")
OUT = Path(os.getenv("POWER25_OUT", "output/v0.25.0"))
DB = Path("library/power/dynamic25")
JOBS = int(os.getenv("PULSE_JOBS", 4))


def parallel(f, x):
    with ThreadPoolExecutor(JOBS) as ex:
        return list(ex.map(f, x))


def archive(row):
    name, q = row
    folder = OUT / name
    q = dict(q, detail=True)
    save(folder / "request.json", q)
    start = time.perf_counter()
    ans = run(q, strict=False)
    ms = (time.perf_counter() - start) * 1e3
    report = dict(
        name=name, engine=sha(EXE), ran="wave" in ans, ok=ans.get("ok", False), ms=ms
    )
    if "wave" in ans:
        v = np.asarray(ans.pop("wave"))
        assert np.all(np.isfinite(v)) and np.all(np.diff(v[:, 0]) > 0)
        np.savez_compressed(folder / "trace.npz", si=v)
        assert np.array_equal(np.load(folder / "trace.npz")["si"], v)
        m = ans["metrics"]
        report.update(
            samples=len(v),
            summary=m,
            sha=sha(folder / "trace.npz"),
            numeric=ans["numeric"],
        )
        # Separate vectorized reduction including interpolated endpoints.
        replay = {}
        for key in ["off", "on", "total"]:
            a, b = ans["events"][key]["window_s"]
            t = v[:, 0]
            u = np.r_[a, t[(t > a) & (t < b)], b]
            y = np.stack([np.interp(u, t, z) for z in v.T], axis=1)
            work = np.trapezoid(y, u, axis=0)
            data = dict(
                device_j=work[13] + work[15],
                high_j=work[14] + work[16],
                port_j=work[20],
                source_net_j=work[17],
                dissipated_j=work[18],
                delta_store_j=y[-1, 19] - y[0, 19],
                snubber_j=work[25],
            )
            for k, x in data.items():
                assert abs(x - ans["events"][key][k]) < 1e-14, (name, k, x)
            replay[key] = data
        assert abs(max(v[:, 1]) - m["peak_v"]) < 1e-10
        report.update(replay=replay, pcb=ans.get("pcb"))
        if "extraction" in ans:
            report["projected_mm2"] = ans["extraction"]["paths"][0]["projected_mm2"]
    else:
        report["error"] = ans.get("error")
    save(folder / "result.json", ans)
    save(folder / "check.json", report)
    print(
        name,
        report["ran"],
        report["ok"],
        report.get("samples"),
        report.get("error", ""),
        flush=True,
    )
    return report


def optimization():
    q = read(P / "optimization.json")
    v = run(q)
    assert v["ok"] and v["accepted"] > 0
    save(OUT / "optimization.json", v)
    best = v["trials"][v["best"]]
    base = v["trials"][0]
    print("optimizer", v["change"], v["accepted"], v["pareto"])
    gain = 1 - best["metrics"]["overshoot_v"] / base["metrics"]["overshoot_v"]
    assert gain >= 0.1 and not best["violations"]
    for label, row in [("optimized", best), ("original", base)]:
        x = archive(("C/" + label, row["query"]))
        assert x["summary"] == row["metrics"] or all(
            row["metrics"][k] == u for k, u in x["summary"].items()
        )
        q = row["thermal_query"]
        board(q, OUT / "C" / label)
    save(
        OUT / "comparison.json",
        dict(
            gain=gain,
            limits=q["limits"],
            before=base["metrics"],
            after=best["metrics"],
            cost=v["change"],
        ),
    )


def board(q, path):
    path.mkdir(parents=True, exist_ok=True)
    dest = path / "cam"
    from cam_024 import audit
    from review_024 import render

    q = dict(
        q,
        detail=True,
        conditions=dict(
            q["conditions"], field=True, flux=True, limit=300000, flux_limit=350000
        ),
    )
    a = run(q, None if dest.exists() else dest)
    assert a["ok"] and not a["qualified"] and a["ir"] == read(dest / "physical.json")
    ck = audit(dest)
    assert ck["status"] == "consistent"
    save(path / "verified.json", ck)
    render(path, a["ir"], a["results"][0], a["loops"])
    save(path / "thermal.json", a)
    save(path / "thermal-request.json", q)
    (path / "source.board").write_bytes(q["text"].encode())
    return a


def gates(q, r):
    s = q["text"].replace(
        'RL0 = part("R0805", "4R7")',
        'RL0 = part("R0805", "' + str(r).replace(".", "R") + '")',
    )
    return dict(q, text=s, rg_ohm=r)


def studies():
    c = read(P / "C.json")
    b = read(P / "B.json")
    opt = read(OUT / "optimization.json")
    rows = [
        ("causal/gate/" + str(r), gates(c, r)) for r in [2.2, 3.3, 4.7, 6.8, 10, 15]
    ]
    choices = [dict(), dict(variant=0), dict(placement=dict(QH0=[26, 28, 39, 38]))]
    for j, alt in enumerate(choices):
        v = (
            opt["trials"][0]
            if not alt
            else next(t for t in opt["trials"] if t["change"] == alt)
        )
        rows.append(("causal/layout/" + str(j), dict(c, text=v["query"]["text"])))
    for mpn in read(P / "calibration.json"):
        rows.append(("causal/mos/" + mpn, dict(b, mpn=mpn)))
    for h in [100, 278, 600]:
        d = "".join(
            f"dielectric L{j} thickness={h / 1000}mm er=4.2\n" for j in range(1, 6)
        )
        rows.append(
            (
                "causal/return/" + str(h),
                dict(c, text=c["text"].replace("class heavy", d + "class heavy")),
            )
        )
    for stage, nl, rr in [
        ("ideal", False, False),
        ("bare", True, True),
        ("package", True, True),
        ("pcb", True, True),
        ("pcb", True, False),
        ("pcb", False, True),
        ("pcb", False, False),
    ]:
        rows.append(
            (
                f"causal/ablation/{stage}-{int(nl)}-{int(rr)}",
                dict(
                    b,
                    stage=stage,
                    nonlinear=nl,
                    recovery=rr,
                    driver=dict(b["driver"], bootstrap_c_f=3e-12),
                ),
            )
        )
    for p in [0, 1, 10]:
        rows.append(
            (
                f"causal/driver/{p}",
                dict(
                    b,
                    stage="package",
                    driver=dict(b["driver"], bootstrap_c_f=p * 1e-12),
                ),
            )
        )
    for k in [0.9, 1.1]:
        for var in ["r_scale", "c_scale"]:
            rows.append((f"causal/uncertainty/{var}-{k}", dict(b, **{var: k})))
    v = parallel(archive, rows)
    save(OUT / "causal.json", v)
    r = [s for s in v if s["name"].startswith("causal/return/")]
    assert (
        len({s["projected_mm2"] for s in r}) == 1
        and len({s["pcb"]["power_h"] for s in r}) > 1
    )
    assert len({x["pcb"]["power_h"] for x in v if "/layout/" in x["name"]}) == 3
    assert len({x["pcb"]["power_h"] for x in v if "/gate/" in x["name"]}) == 1


def convergence():
    opt = read(OUT / "optimization.json")
    sets = [
        ("B", read(P / "B.json")),
        ("C", read(P / "C.json")),
        ("optimized", opt["trials"][opt["best"]]["query"]),
    ]
    rows = [
        (f"{k}/tol-{i}", dict(q, rtol=0.002 / i, atol=0.0002 / i, max_steps=175000))
        for k, q in sets
        for i in (1, 2, 4)
    ]
    report = parallel(archive, rows)
    spans = {}
    for k, _ in sets:
        a = [v["summary"] for v in report if v["name"].startswith(k + "/")]
        spans[k] = {}
        for n in ["peak_v", "high_peak_v", "eon_j", "eoff_j", "ring_hz"]:
            x = [m[n] for m in a]
            spans[k][n] = (max(x) - min(x)) / abs(x[-1])
    save(OUT / "convergence.json", dict(rows=report, relative=spans))
    print(spans)


def transfer():
    f = read(P / "F.json")
    rows = [
        (
            "F/" + mpn + "-" + str(b),
            dict(read(P / "B.json"), mpn=mpn, bus_v=b, max_steps=160000),
        )
        for mpn, b in itertools.product(read(P / "transfer.json"), f["bus_v"])
    ]
    v = parallel(archive, rows)
    save(OUT / "transfer.json", v)


def thermal():
    q = read(SRC / "C.json")
    baseline = read("output/v0.24.0/C/sensitivity.json")
    source = run(dict(q, detail=False))["results"][0]["critical"]["source"][0]

    def one(t):
        h, g, pin, factor, r = t
        ref = dict(anchored=True, pin=pin, factor=factor, radius_um=r, contact_um=150)
        a = run(
            dict(
                q,
                conditions=dict(q["conditions"], h_um=h, thermal_um=g, refine=ref),
                detail=False,
            )
        )
        assert a["ok"]
        return dict(h=h, g=g, refine=ref, revision=a["revision"], data=a["results"][0])

    out = {}
    for pad, fac, r in [("1", 5, 3500), ("9", 4, 5000)]:
        rows = parallel(
            one,
            [
                (z["h"], z["thermal"], source + "." + pad, fac, r)
                for z in baseline["rows"]
            ],
        )
        spread = np.ptp([x["data"]["metrics"]["rise_k"] for x in rows])
        out[pad] = dict(
            rows=rows, span_k=spread, threshold_k=0.5, passed=bool(spread <= 0.5)
        )
    save(OUT / "C/grid.json", out)
    assert all(x["passed"] for x in out.values())


if __name__ == "__main__":
    for mode in sys.argv[1:] or [
        "optimization",
        "convergence",
        "studies",
        "thermal",
        "transfer",
    ]:
        globals()[mode]()
