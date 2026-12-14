"""Analytic, invariance, fault injection and end-to-end checks. Unique expectations are saved."""

from common_024 import run, read, save, sha, EXE, Path, ThreadPoolExecutor
import math
import os
import numpy as np
from scipy.linalg import expm
from scipy.optimize import brentq
from scipy.integrate import quad
import itertools

P = Path("examples/pulse25")
OUT = Path(os.getenv("POWER25_OUT", "output/v0.25.0"))


def part(k, p, n, v, **more):
    return dict(type=k, id=k, p=p, n=n, value=v, **more)


def mna(parts, t, method="trbdf2", **kw):
    return dict(
        op="pulse_mna",
        parts=parts,
        method=method,
        step_s=t / 15,
        stop_s=t,
        rtol=0.00002,
        atol=2e-9,
        max_steps=100000,
        **kw,
    )


def tasks():
    # A linear ramp with finite input slope. The exact solution is a state transition
    # followed by constant forcing. No ideal jump at the operating point.
    for kind, method, r, f, scale in itertools.product(
        ["RC", "RL", "RLC"],
        ["trap", "be", "trbdf2"],
        [10, 75, 220],
        [0.5, 1.5, 3.5],
        [1e-9, 1e-6],
    ):
        t = f * scale
        rise = 0.1 * scale
        v = part("V", "in", "0", 0, pwl=[[0, 0], [rise, 1]])
        a = part("R", "in", "o", r)
        inductor = part("L", "o", "z", r * scale)
        c = part("C", "z", "0", scale / r)
        if kind == "RL":
            inductor["n"] = "0"
        if kind == "RC":
            c["p"] = "o"
        if kind == "RLC":
            A = np.array(
                [
                    [-1.0, -1.0, 1.0, 0],
                    [1.0, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.0, 10.0],
                    [0.0, 0.0, 0.0, 0.0],
                ]
            )
            init = expm(A * 0.1)[:, 3]
            A[2, 3] = 0
            want = (expm(A * (f - 0.1)) @ init)[1]
        else:
            want = 1 - 10 * math.expm1(0.1) * math.exp(-f)
        parts = [v, a] + (
            [c] if kind == "RC" else [inductor] if kind == "RL" else [inductor, c]
        )
        yield (
            kind,
            mna(parts, t, method),
            "@L" if kind == "RL" else "z" if kind == "RLC" else "o",
            want / r if kind == "RL" else want,
            0.01,
        )
    for isat, vt, voltage in itertools.product(
        [1e-14, 1e-11, 1e-9], [0.026, 0.04], [0.4, 0.65, 0.75]
    ):
        v = part("V", "in", "0", voltage)
        diode = part("D", "o", "0", 0, **{"is": isat, "vt": vt})
        target = brentq(
            lambda x: isat * math.expm1(x / vt) + (x - voltage) / 1000, 0, voltage
        )
        yield (
            "diode",
            mna([v, part("R", "in", "o", 1000), diode], 1e-6),
            "o",
            target,
            0.001,
        )
    for v, k, t in itertools.product([1, 2, 3], [0.2, 1, 2], [0.4, 1.2, 2.4]):
        ramp = part("V", "in", "0", 0, pwl=[[0, 0], [1e-12, v]])
        cap = part("CQ", "o", "0", 0, cv=[[0, 1e-9], [v, (1 + k) * 1e-9]])
        # Exact voltage-dependent RC step response, timing bracket <= input ramp.
        target = v * brentq(
            lambda x: -(1 + k) * math.log1p(-x) - k * x - t, 0, 1 - 1e-12
        )
        yield (
            "nonlinear-Q",
            mna([ramp, part("R", "in", "o", 1000), cap], t * 1e-6),
            "o",
            target,
            0.001,
        )
    for typ, x, m in itertools.product(["G", "E", "S"], [-1, 1, 2], [0.5, 2, 4]):
        parts = [part("V", "in", "0", x), part("R", "o", "0", 100)]
        e = part(typ, "o", "0", m, cp="in", cn="0")
        want = x * m if typ == "E" else -100 * x * m
        if typ == "S":
            e.update(n="in", ron=m, roff=1000 * m, threshold=0, slope_v=0.01)
            want = x * 100 / (100 + (m if x > 0 else 1000 * m))
        yield "controlled", mna(parts + [e], 1e-6), "o", want, 1e-6
    for q in [
        dict(stop_s=0),
        dict(step_s=-1),
        dict(method="dc"),
        dict(rtol=0.3),
        dict(min_s=1),
        dict(max_steps=1),
        dict(atol=0),
    ]:
        yield "reject", dict(mna([part("V", "n", "0", 1)], 1e-6), **q), "code", "E_", 0
    for bad in [
        part("R", "x", "x", 1),
        part("R", "x", "0", -1),
        part("C", "x", "0", 1),
        part("V", "x", "0", 1, pwl=[[1, 1], [2, 2]]),
        part("I", "x", "0", 1),
        part("CQ", "x", "0", 0, cv=[[1, 2], [1, 3]]),
        part("CQ", "x", "0", 0, cv=[[1, 2], [2, -1]]),
        part("D", "x", "0", 0, vt=0),
        part("unknown", "x", "0", 1),
        part("R", "x", "y", 10),
    ]:
        yield "reject", mna([bad], 1e-6), "code", "E_", 0
    for k in [-1, 1, 1.01, -1.01]:
        yield (
            "reject",
            mna(
                [
                    part("L", "a", "0", 1),
                    dict(part("L", "b", "0", 1), id="Y"),
                    dict(type="K", id="M", a="L", b="Y", value=k),
                ],
                1e-6,
            ),
            "code",
            "E_",
            0,
        )
    for t in [0, 126, -40]:
        yield (
            "reject",
            dict(op="dynamic_model", mpn="CSD18540Q5B", temp_c=t),
            "code",
            "E_",
            0,
        )
    for key, value in [
        ("mpn", ".."),
        ("stage", "unknown"),
        ("rg_ohm", 0),
        ("gate_v", 22),
        ("bus_v", 65),
        ("load_h", -1),
        ("pulse_s", [1, 2, 3, 4]),
        ("body", {}),
    ]:
        yield "reject", dict(read(P / "B.json"), **{key: value}), "code", "E_", 0
    for x, L, a in itertools.product(
        [0.1, 0.3, 1.0, 3.0], [0.7, 1.6, 3.2, 8.0], [0.05, 0.08, 0.125]
    ):
        h = x * 1e-3
        length = L * 1e-3
        r = a * 1e-3

        def integral(d):
            return (
                2e-7
                * quad(
                    lambda z: (length - z) / math.hypot(z, d), 0, length, epsabs=1e-15
                )[0]
            )

        line = [[[0, 0, 0], [length, 0, 0]], [[0, h, 0], [length, h, 0]]]
        yield (
            "partial",
            dict(op="peec", basis_m=line, radius_m=r, panel_m=0.5 * r),
            (0, 0),
            integral(r),
            0.05,
        )
        yield (
            "mutual",
            dict(op="peec", basis_m=line, radius_m=r, panel_m=0.5 * r),
            (0, 1),
            integral(math.hypot(r, h)),
            0.05,
        )
        line = [[[0, 0, 0], [0, 0, length]], [[h, 0, length], [h, 0, 0]]]
        yield (
            "reverse-via",
            dict(op="peec", basis_m=line, radius_m=r, panel_m=0.5 * r),
            (1, 0),
            -integral(math.hypot(r, h)),
            0.05,
        )
    for er, area, gap in itertools.product(
        [1.0, 2.5, 4.2], [1e-6, 3e-5, 2e-4], [1e-4, 3e-4, 1e-3]
    ):
        yield (
            "plate",
            dict(op="peec", er=er, area_m2=area, gap_m=gap),
            "plate_f",
            8.8541878128e-12 * er * area / gap,
            1e-10,
        )
    for r, outer, er in itertools.product(
        [0.0001, 0.0002], [0.0005, 0.0008, 0.002], [1.0, 2.25, 4.2]
    ):
        yield (
            "coax",
            dict(op="peec", er=er, radius_m=r, outer_m=outer),
            "Z0",
            59.9584916 * math.log(outer / r) / math.sqrt(er),
            0.001,
        )
    for mpn in read(P / "calibration.json"):
        for t, v in itertools.product([25, 70, 125], [0.01, 10.0, 25.0, 40.0]):
            yield (
                "odd-channel",
                dict(op="dynamic_model", mpn=mpn, temp_c=t, vgs=5, vds=v),
                "odd",
                0,
                1e-12,
            )
        for v in [1, 4, 12, 22, 30, 45]:
            yield "storage", dict(op="dynamic_model", mpn=mpn, vds=v), "dE/dV", 1, 0.001
        for t in [25, 80]:
            for watts in [0.1, 0.5, 2]:
                m = read("library/power/dynamic25/" + mpn + ".json")
                want = t + watts * sum(y for _, y in m["zth"]["foster_s_k_w"])
                yield (
                    "thermal-fixed",
                    dict(
                        op="switch_thermal",
                        mpn=mpn,
                        case_c=t,
                        dwell_s_w=[[1e-6, watts]],
                        periodic=True,
                    ),
                    "junction_c",
                    want,
                    1e-9,
                )


def check(a):
    k, q, key, target, tol = a
    v = run(q, strict=False)
    if k == "reject":
        actual = v.get("code", "no rejection")
        passed = actual.startswith(target)
        err = None
    else:
        if "ok" not in v:
            return dict(group=k, input=q, error=v, passed=False)
        if isinstance(key, tuple):
            actual = v["l_h"][key[0]][key[1]]
        elif "names" in v:
            actual = v["end"][v["names"].index(key)]
        elif key == "Z0":
            actual = (v["l_h_m"] / v["c_f_m"]) ** 0.5
        elif key == "odd":
            actual = v["channel_a"] + run(dict(q, vds=-q["vds"]))["channel_a"]
        elif key == "dE/dV":
            x = q["vds"]
            u = [run(dict(q, vds=x + h)) for h in [-0.0001, 0.0001]]
            actual = (u[1]["eoss_vgs0_j"] - u[0]["eoss_vgs0_j"]) / (
                x * (u[1]["qoss_vgs0_c"] - u[0]["qoss_vgs0_c"])
            )
        else:
            actual = v[key]
        err = abs(actual - target) / (abs(target) or 1)
        passed = bool(err <= tol)
    return dict(
        group=k,
        input=q,
        key=key,
        expected=target,
        actual=actual,
        tol=tol,
        relative=err,
        passed=passed,
    )


def main():
    with ThreadPoolExecutor(6) as ex:
        rows = list(ex.map(check, tasks()))
    for key in ["B", "C"]:
        for stage in ["bare", "package", "pcb"]:
            q = dict(read(P / (key + ".json")), stage=stage, detail=True)
            q["driver"]["bootstrap_c_f"] = 3e-12
            v = run(q)
            m = v["metrics"]
            for item, test in [
                ("charge", m["qrr_c"] >= 0),
                (
                    "event_order",
                    v["events"]["off"]["window_s"][1]
                    == v["events"]["on"]["window_s"][0],
                ),
                ("balance", m["balance_rel"] < 0.001),
                ("knots", v["numeric"]["events"] == 9),
                (
                    "stress",
                    v["outside_rating"]
                    == bool(
                        max(m["peak_v"], m["high_peak_v"]) >= 60
                        or max(m["gate_max_v"], -m["gate_min_v"], m["high_vgs_v"]) >= 20
                    ),
                ),
            ]:
                rows.append(
                    dict(
                        group="integration",
                        key=key,
                        stage=stage,
                        check=item,
                        passed=test,
                    )
                )
    failures = [i for i, x in enumerate(rows) if not x["passed"]]
    out = dict(engine=sha(EXE), total=len(rows), failures=failures, rows=rows)
    save(OUT / "cases.json", out)
    print(len(rows), len(failures), failures[:12])
    for i in failures[:3]:
        print(str(rows[i])[:480])
    assert not failures and len(rows) >= 400


if __name__ == "__main__":
    main()
