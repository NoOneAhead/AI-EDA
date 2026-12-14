"""Analytic filament integral, curve verification and thermal periodic recurrence."""

from engineering_025 import OUT, DB, P, read, run, save, np
import math


def a():
    q = read(P / "A.json")
    length, h, r = [q[k] for k in ("length_m", "gap_m", "radius_m")]

    def exact(x, d):
        return 2e-7 * (x * math.asinh(x / d) - math.hypot(x, d) + d)

    def diff(x, y):
        return 2 * (exact(x, r) - exact(x, math.hypot(y, r)))

    points = [[0, 0, 0], [length, 0, 0], [length, h, 0], [0, h, 0], [0, 0, 0]]
    z = [[0, 0, 0], [0, 0, h]]
    via = [[length, 0, 0], [length, 0, h]]
    rows = []
    for panel in q["panel_m"]:
        mat = run(
            dict(
                op="peec",
                radius_m=r,
                panel_m=panel,
                basis_m=[points[:2], points[2:4], z, via],
            )
        )
        x = np.array(mat["l_h"])
        b = run(dict(op="peec", radius_m=r, panel_m=panel, basis_m=[points]))["l_h"][0][
            0
        ]
        items = dict(
            single=(x[0, 0], exact(length, r)),
            pair=(x[:2, :2].sum(), diff(length, h)),
            rectangle=(b, diff(length, h) + diff(h, length)),
            via_parallel=(
                x[2:, 2:].sum() / 4,
                (exact(h, r) + exact(h, math.hypot(length, r))) / 2,
            ),
        )
        assert np.allclose(x, x.T, rtol=0, atol=0) and np.linalg.eigvalsh(x).min() > 0
        rows.append(
            dict(
                panel_m=panel,
                matrix=mat,
                values=items,
                errors={k: abs(t - u) / u for k, (t, u) in items.items()},
            )
        )
    save(OUT / "A/integral.json", rows)
    assert max(rows[-1]["errors"].values()) < 0.05


def verify():
    cases = read(OUT / "cases.json")["rows"]
    stats = {}
    for r in cases:
        k = r["group"]
        if r.get("relative") is not None:
            stats[k] = max(stats.get(k, 0), r["relative"])
    save(OUT / "A/errors.json", stats)


def models():
    table = {}
    for path in sorted(DB.glob("*.json")):
        m = read(path)
        t = m["table"]
        k = path.stem
        dc = run(dict(op="dynamic_model", mpn=k, vgs=0, vds=30))
        diag = dict(
            ciss_pf=(dc["cgs_f"] + dc["cgd_f"]) * 1e12,
            coss_pf=(dc["cds_f"] + dc["cgd_f"]) * 1e12,
            crss_pf=dc["cgd_f"] * 1e12,
            qoss_nc=dc["qoss_vgs0_c"] * 1e9,
        )
        # Compare model channel to an entirely different plot not consumed by the channel law.
        output = []
        for x, y in m["curves"]["output"]["raw"]:
            s = run(dict(op="dynamic_model", mpn=k, vgs=10, vds=x))
            output.append([x, y, s["channel_a"]])
        curve = {}
        for n, rec in m["curves"].items():
            assert len(rec["fit"]) + len(rec["holdout"]) == len(rec["raw"])
            curve[n] = {
                x: rec[x]
                for x in [
                    "page",
                    "units",
                    "condition",
                    "holdout_max_abs",
                    "half_stroke_y",
                    "half_stroke_kind",
                    "fit_residual",
                ]
            }
            curve[n].update(fitted=len(rec["fit"]), reserved=len(rec["holdout"]))
        thermal = run(
            dict(
                op="switch_thermal",
                mpn=k,
                case_c=65,
                periodic=True,
                detail=True,
                dwell_s_w=[[1e-6, 1], [49e-6, 0.1]],
            )
        )
        table[k] = dict(
            sha=dc["sha"],
            revision=m["revision"],
            source=m["source"],
            curves=curve,
            output_10v=output,
            channel_max_abs_a=max(abs(y - u) for x, y, u in output),
            table=t,
            estimated=diag,
            comparison={n: (v - t[n]) / t[n] for n, v in diag.items()},
            thermal=thermal,
            holdout_z=m["zth"]["holdout_abs"],
            condition=m["regression"]["condition"],
            gaps=m["gaps"],
        )
    save(OUT / "models.json", table)


if __name__ == "__main__":
    a()
    verify()
    models()
