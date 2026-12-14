"""Finite uniform rectangular bars as a separate quadrature oracle."""

from robust_026 import *
import numpy as np
from math import pi
from functools import lru_cache


@lru_cache(None)
def integrate(l, w, t, dy=0.0, dz=0.0, n=96):
    # Longitudinal pair integrated in closed form. Split the transverse convolution
    # at the diagonal and integrate distance to the singular line on a squared scale.
    z, p = np.polynomial.legendre.leggauss(n)
    a = (z[:, None] + 1) * 0.5
    b = (z[None, :] + 1) * 0.5
    u, v = a * a, a * a * b
    weight = 2 * a**3 * p[:, None] * p[None, :] / 4 * (1 - u) * (1 - v)
    value = 0.0
    for x, y in ((u, v), (v, u)):
        for sx in (-1, 1):
            for sy in (-1, 1):
                r = np.hypot(dy + sx * w * x, dz + sy * t * y)
                value += np.sum(weight * (l * np.arcsinh(l / r) - np.hypot(l, r) + r))
    return 2e-7 * value


def strip(l=0.01, w=0.001, t=7e-5, y=0.0, z=0.0, nx=40, ny=4, rev=False):
    return dict(
        line_m=[[0, y, z], [l, y, z]][:: -1 if rev else 1],
        width_m=w,
        thickness_m=t,
        nx=nx,
        ny=ny,
    )


def ports(*bars, **kw):
    return dict(
        op="distributed",
        bars=[
            dict(kind="port" + str(i), segments=seg if isinstance(seg, list) else [seg])
            for i, seg in enumerate(bars)
        ],
        detail=True,
        **kw,
    )


def square(l, d, w, t, **kw):
    a = strip(l, w, t, **kw)
    b = strip(d, w, t, **kw)
    b["line_m"] = [[l, 0, 0], [l, d, 0]]
    c = strip(l, w, t, y=d, rev=True, **kw)
    e = strip(d, w, t, **kw)
    e["line_m"] = [[0, d, 0], [0, 0, 0]]
    return ports([a, b, c, e])


def specimen():
    q = ports(
        strip(),
        strip(y=0.0015),
        sweep=dict(start_hz=1e3, end_hz=1e8, points=18),
        slab_um=[70, 70],
        shunt_f=[12e-12, 20e-12],
        shunt_s=[1e-6, 1e-6],
        refinements=2,
    )
    save(P / "A.json", q)
    a = run(q)
    save(O / "A/ports.json", a)
    parts = a["network"]["parts"] + [
        dict(type="I", id="excite", p="0", n="p0", value=1)
    ]
    deck = dict(op="pulse_mna", parts=parts, step_s=1e-9, stop_s=1e-8, detail=True)
    test = run(deck, strict=False)
    save(O / "A/realization.json", dict(deck=deck, test=test))
    print("realization", str(test)[:120])
    r = []
    for nx, ny in [(24, 3), (48, 5), (96, 8)]:
        for name, job in [
            ("bar", ports(strip(nx=nx, ny=ny))),
            ("loop", square(0.01, 0.006, 0.001, 70e-6, nx=nx, ny=ny)),
            (
                "vertical",
                ports(strip(nx=nx, ny=ny), strip(z=0.0005, rev=True, nx=nx, ny=ny)),
            ),
        ]:
            ans = run(job)
            ref = integrate(0.01, 0.001, 7e-5)
            actual = ans["l_h"][0][0]
            if name == "loop":
                ref = 2 * (
                    ref
                    + integrate(0.006, 0.001, 7e-5)
                    - integrate(0.01, 0.001, 7e-5, 0.006)
                    - integrate(0.006, 0.001, 7e-5, 0.01)
                )
            if name == "vertical":
                ref = 2 * (ref - integrate(0.01, 0.001, 7e-5, 0, 0.0005))
                actual = np.sum(ans["l_h"])
            r.append(
                dict(
                    nx=nx,
                    ny=ny,
                    name=name,
                    reference_h=ref,
                    actual_h=actual,
                    error=actual / ref - 1,
                    result=ans,
                    request=job,
                )
            )
    save(O / "A/coupons.json", r)
    print("bars", [(x["name"], round(x["error"], 5)) for x in r])


def field():
    base = read("examples/pulse25/C.json")
    q = dict(
        base,
        op="distributed",
        switch_net="SW0",
        reference="GND",
        detail=True,
        temp_c=25,
    )
    grid = []
    for m, s in [(1050, 8), (750, 12), (500, 16)]:
        request = dict(q, mesh_um=m, sectors=s)
        result = run(request)
        grid.append(dict(request=request, result=result))
    save(O / "A/mesh.json", grid)
    x = [a["result"]["l_h"][0][0] for a in grid]
    print(x, np.ptp(x) / min(x))
    probes = [
        [x * 0.001, y * 0.001, 0.004] for y in range(0, 49, 2) for x in range(0, 55, 2)
    ]
    request = dict(
        q,
        mesh_um=750,
        sectors=12,
        current_map=True,
        observe_m=probes,
        sweep=dict(start_hz=100, end_hz=2e8, points=24),
        refinements=2,
    )
    a = run(request)
    samples = a.pop("samples")
    dest = O / "A"
    np.savez_compressed(
        dest / "map.npz",
        **{k: np.asarray(samples[k]) for k in ("current_a_m2", "probe_t_per_a")},
    )
    save(dest / "map.json", dict(request=request, result=a))
    # same board, change only the opening criterion
    save(
        dest / "opening.json",
        [run(dict(q, mesh_um=1050, sectors=8, theta=t)) for t in (0.25, 0.42, 0.6)],
    )


def model():
    q = read("examples/pulse25/B.json")
    records = {}
    for mpn in read(P / "audit.json"):
        rows = []
        for mode in ["legacy", "graph", "charge"]:
            model = dict(mpn=mpn, compact=mode)
            job = q | model | dict(detail=True, rtol=0.0005, atol=0.00005)
            if mode != "legacy":
                job.update(package_corner=1)
            a = run(job, strict=False)
            if "wave" in a:
                (O / "B").mkdir(exist_ok=True, parents=True)
                np.savez_compressed(
                    O / f"B/{mpn}-{mode}.npz", wave=np.array(a.pop("wave"))
                )
            rows.append(
                dict(model=run(dict(op="dynamic_model", **model)), request=job, dpt=a)
            )
        records[mpn] = dict(
            audit=run(dict(op="model_audit", mpn=mpn, detail=True)), rows=rows
        )
    save(O / "B/models.json", records)
    save(P / "B.json", records[q["mpn"]]["rows"][1]["request"])


def time_error():
    from oracle_026 import work

    rows = []
    for key, path in [
        ("legacy", B / "C/tol-4/request.json"),
        ("bootstrap", B / "causal/driver/0/request.json"),
    ]:
        for mode in ["all"] if key == "legacy" else ["all", "storage"]:
            for tol in (
                [0.0005, 0.00025, 0.000125, 0.0000625]
                if key == "legacy"
                else [0.002, 0.001, 0.0005]
            ):
                q = dict(
                    read(path),
                    estimator=mode,
                    rtol=tol,
                    atol=tol / 10,
                    detail=True,
                    max_steps=175000,
                )
                a = run(q, strict=False)
                if "wave" in a:
                    a["integral"] = work(np.array(a.pop("wave")))
                    a.pop("deck")
                    a.pop("extraction", None)
                rows.append(
                    dict(
                        test=key,
                        source=str(path.as_posix()),
                        mode=mode,
                        rtol=tol,
                        result=a,
                    )
                )
                print(
                    key,
                    mode,
                    tol,
                    a.get("integral", {}).get("work_nj"),
                    str(a.get("error", ""))[:50],
                    flush=True,
                )
    save(O / "oracle/native.json", rows)


if __name__ == "__main__":
    for task in sys.argv[1:]:
        globals()[task]()
