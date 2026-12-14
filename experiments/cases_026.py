"""Independent references and error injection. Every assertion has a recorded input and tolerance."""

from field_026 import *
import itertools, tempfile

checks = []


def expect(group, key, actual, ref, rtol=0.0, atol=0.0):
    x = np.asarray(actual)
    y = np.asarray(ref)
    error = float(np.max(np.abs(x - y)))
    tol = atol + rtol * float(np.max(np.abs(y)))
    checks.append(
        dict(
            group=group,
            id=str(key),
            passed=bool(np.isfinite(error) and error <= tol),
            actual=x.tolist(),
            expected=y.tolist(),
            abs_error=error,
            tolerance=tol,
        )
    )


def fail(group, key, q):
    v = run(q, strict=False)
    checks.append(
        dict(
            group=group,
            id=key,
            expected="diagnosed rejection",
            observed=v.get("error"),
            passed=bool(v.get("error")),
        )
    )


def strips():
    for i, (l, w, t) in enumerate(
        itertools.product(
            [0.005, 0.0075, 0.01, 0.0125, 0.015],
            [0.00075, 0.001, 0.0015, 0.002],
            [35e-6, 70e-6, 105e-6],
        )
    ):
        q = ports(
            strip(l, w, t, nx=max(28, int(l / w * 4)), ny=4), temp_c=25, theta=0.26
        )
        v = run(q)
        expect(
            "finite_R",
            (l, w, t),
            v["r_ohm"][0][0],
            1.724e-8 * (1 + 0.00393 * 5) * l / w / t,
            rtol=0.001,
        )
        expect("finite_L", (l, w, t), v["l_h"][0][0], integrate(l, w, t), rtol=0.03)
    for i, (sep, rev, l) in enumerate(
        itertools.product(
            [0.0011, 0.0015, 0.002, 0.003, 0.004],
            (False, True),
            [0.006, 0.01, 0.015, 0.018],
        )
    ):
        q = ports(strip(l), strip(l, y=sep, rev=rev), theta=0.26)
        v = run(q)
        expect(
            "mutual",
            (l, sep, rev),
            v["l_h"][0][1],
            integrate(l, 0.001, 70e-6, sep) * (-1 if rev else 1),
            rtol=0.03,
        )
    for j in read(O / "A/coupons.json"):
        if j["name"] != "bar":
            expect(
                "return",
                (j["name"], j["nx"]),
                j["actual_h"],
                j["reference_h"],
                rtol=0.03,
            )


def matrices():
    q = read(P / "A.json")
    v = run(q)
    n = v["network"]
    res = np.asarray(v["r_ohm"])
    L = np.asarray(v["l_h"])
    for row in n["rows"]:
        f = row["hz"]
        s = 2j * np.pi * f
        # Independent closed evaluation of the finite coth approximation.
        poles = (
            4
            * np.pi**2
            * np.arange(1, 5) ** 2
            * v["rho_ohm_m"]
            / (4e-7 * np.pi * (70e-6) ** 2)
        )
        z = res + s * L - 2 * res * np.sum(s * s / (poles * (poles + s)))
        y = np.linalg.inv(z) + np.diag([1e-6 + s * 12e-12, 1e-6 + s * 20e-12])
        z = np.linalg.inv(y)
        eye = np.eye(2)
        for key, a in [
            ("y", y),
            ("z", z),
            ("s", np.linalg.solve(z + 50 * eye, z - 50 * eye)),
        ]:
            expect(
                "port_" + key,
                f,
                row[key],
                np.stack((a.real, a.imag), axis=-1),
                rtol=2e-8,
                atol=1e-12,
            )
        for title, x in [
            ("dm_ohm", np.array([1, -1])),
            ("cm_ohm", np.array([0.5, 0.5])),
        ]:
            a = x @ z @ x
            expect(title, f, row["pair"][title], [a.real, a.imag], rtol=2e-8)
    a = read(O / "A/realization.json")["test"]
    expect(
        "realization",
        "dc",
        a["end"][a["names"].index("p0")],
        res[0, 0] / (1 + res[0, 0] * 1e-6),
        atol=1e-9,
    )
    for k, v in [
        ("radius_m", 0.0001),
        ("theta", -0.1),
        ("theta", 0.71),
        ("slab_um", [-1, 1]),
        ("shunt_f", [1]),
        ("shunt_s", [0, -1]),
        ("modes", 12),
        ("z0", -1),
        ("sweep", {"start_hz": 10, "end_hz": 1}),
    ]:
        fail("field_fault", k + str(v), q | {k: v})


def device():
    for mpn, a in read(O / "B/models.json").items():
        for mode in ("graph", "charge"):
            q = dict(op="dynamic_model", mpn=mpn, compact=mode)
            for d in [1.0, 5.0, 18.0, 29.0]:
                h = 1e-4
                u, x, y = [run(dict(q, vds=v, vgs=0)) for v in (d, d + h, d - h)]
                for key, mult in [("qoss_vgs0_c", 1), ("eoss_vgs0_j", d)]:
                    expect(
                        "conservation_" + key,
                        (mpn, mode, d),
                        (x[key] - y[key]) / (2 * h),
                        mult * (u["cgd_f"] + u["cds_f"]),
                        rtol=0.003,
                    )
            for g, d in [(4.32, 0.4), (5.0, 0.25), (8.0, 0.1), (9.0, 1.0)]:
                h = 2e-5

                def val(gate, v):
                    return run(dict(q, vds=v, vgs=gate, temp_c=83.0))

                x = val(g, d)
                expect(
                    "jac_d",
                    (mpn, mode, g),
                    x["gd_s"],
                    (val(g, d + h)["channel_a"] - val(g, d - h)["channel_a"]) / (2 * h),
                    rtol=0.001,
                )
                expect(
                    "jac_g",
                    (mpn, mode, g),
                    x["gm_s"],
                    (val(g + h, d)["channel_a"] - val(g - h, d)["channel_a"]) / (2 * h),
                    rtol=0.001,
                    atol=1e-6,
                )
        for k, v in [
            ("temp_c", 24),
            ("temp_c", 126),
            ("compact", "unknown"),
            ("r_scale", -1),
        ]:
            fail("model_fault", mpn + str(v), q | {k: v})


def switching():
    tag = read(O / "D/hardware.json")["selected"]
    for label in ("base", tag):
        for j in range(6):
            r = read(O / f"D/{label}/{j}/result.json")
            expect("star", (label, j), r["star_kcl_a"], 0, atol=1e-7)
            for a in r["sampling"]["filters"][0]["tests"]:
                d = a["deadline"]
                k = (label, j, a["phase"], a["corner"])
                code = np.clip(np.floor(4096 * d["hold_v"] / 3.3), 0, 4095)
                expect(
                    "ADC",
                    k,
                    d["total_a"],
                    ((code + 0.5) * 3.3 / 4096 - 1.65) / 0.2 - d["actual_a"],
                    atol=2e-11,
                )
                terms = sum(
                    d[t]
                    for t in (
                        "gain_term_v",
                        "shunt_term_v",
                        "offset_v",
                        "reference_v",
                        "cm_v",
                        "clean_settle_v",
                        "switch_v",
                        "quantization_v",
                    )
                )
                expect("error_budget", k, terms, d["total_a"] * 0.2, atol=1e-9)
    for i, a in enumerate(read(O / "C/screen.json")["trials"]):
        for j, r in enumerate(a["rows"]):
            m = r["metrics"]
            ratios = [
                m[k] / v
                for k, v in read(P / "C.json")["limits"].items()
                if k not in ("rise_k", "max_drop_v")
            ]
            expect("screen", (i, j), r["burden"], max(ratios), rtol=1e-10)


def heat():
    from scipy.linalg import expm

    q = read(P / "thermal.json")
    for c in [0.1, 0.2, 0.5, 1.0, 2.0]:
        q["nodes"][0]["j_k"] = c
        a = run(q)
        mat = np.array([[-0.5 / c, 0.5 / c, 1 / c], [0.5, -1.0, 0], [0, 0, 0]])
        x = (expm(mat) @ np.array([0, 0, 1]))[:2]
        expect("Cauer", c, np.asarray(a["end_c"]) - 25, x, rtol=0.003)
        expect(
            "heat_balance", c, a["source_j"] - a["boundary_j"], a["delta_j"], atol=2e-7
        )
    fail("thermal_fault", "badlink", dict(q, links=[[0, 2, 1]]))
    fail(
        "thermal_fault", "wrong dimensions", dict(q, power=[dict(w=[0], duration_s=1)])
    )


if __name__ == "__main__":
    for test in (strips, matrices, heat, device, switching):
        test()
        bad = [x for x in checks if not x["passed"]]
        print(test.__name__, len(checks), len(bad), str(bad[:1])[:320], flush=True)
    save(
        O / "cases.json",
        dict(total=len(checks), engine=sha(EXE), rows=checks, failures=bad),
    )
    assert (
        len(set((a["group"], a["id"]) for a in checks)) == len(checks) >= 400
        and not bad
    )
