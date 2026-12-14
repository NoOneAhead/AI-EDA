"""Cross-check exported equation systems. Independent linear algebra, shared CAD and boundary data."""

import numpy as np
import scipy
from common_020 import EXE, OLD, OUT, TMP, digest, read, save, solve
from scipy.constants import c, epsilon_0
from scipy.integrate import solve_ivp
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve


def section():
    records = []
    for r in read(TMP / "reg19/galerkin.json"):
        h = r["pitch"]
        nx = 1000 // h + 1
        ny = 400 // h + 1
        ids = np.arange(nx * ny).reshape(ny, nx)
        y, x = np.indices(ids.shape) * h
        # Each grid edge spans a complete dual face except at the perimeter.
        u = np.r_[ids[:, :-1].ravel(), ids[:-1, :].ravel()]
        v = np.r_[ids[:, 1:].ravel(), ids[1:, :].ravel()]
        g = np.r_[
            np.where((y[:, 0] == 0) | (y[:, 0] == 400), 0.5, 1.0).repeat(nx - 1),
            np.tile(np.where((x[0] == 0) | (x[0] == 1000), 0.5, 1.0), ny - 1),
        ]
        G = coo_matrix(
            (np.r_[g, g, -g, -g], (np.r_[u, v, u, v], np.r_[u, v, v, u]))
        ).tocsc()
        fixed = [((x >= a) & (x <= a + 140) & (y == 200)).ravel() for a in [200, 660]]
        V = np.column_stack(fixed).astype(float)
        free = ~(fixed[0] | fixed[1] | (y == 0).ravel() | (y == 400).ravel())
        V[free] = spsolve(G[free][:, free], -(G @ V)[free])
        C0 = epsilon_0 * V.T @ (G @ V)
        row = dict(pitch_um=h, original_relative=r["relative"], original_ok=r["ok"])
        for name, ref, key in [
            ("c", C0 * 3.8, "c_f_m"),
            ("l", np.linalg.inv(C0) / c**2, "l_h_m"),
        ]:
            native = np.array(r["solver"][key])
            q1 = np.array(r["external_" + name])
            row[name] = dict(
                box=ref.tolist(),
                q1=q1.tolist(),
                native=native.tolist(),
                vs_box=float(abs(native / ref - 1).max()),
                vs_q1=abs(native / q1 - 1).tolist(),
                normalized=float(abs(native - q1).max() / abs(q1).max()),
            )
        records.append(row)
    return records


def thermal(kind, name):
    d = OUT / kind / name
    if kind == "cluster":
        f = OLD / kind / name / "system.board"
        ref = read(d / "peak.json")
    else:
        f = d / "source.board"
        ref = read(
            d / ("prediction.json" if kind == "coupons" else "electrothermal.json")
        )
    q = dict(ref["request"], matrix=True, field=True, cold=True)
    r = solve(q, f)
    s = r["system"]
    rhs = np.array(s["rhs"])
    n = len(rhs)
    i, j, g = np.array(s["edges"]).T
    i = i.astype(int)
    j = j.astype(int)
    K = coo_matrix(
        (np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i])), (n, n)
    ).tocsc() + diags(s["shunt"])
    x = np.array(s["fixed"], float)
    free = np.isnan(x)
    x[free] = 0
    x[free] = spsolve(K[free][:, free], (rhs - K @ x)[free])
    y = np.array([p[1] for p in r["field"]]) - q["ambient_c"]
    heat = np.array([p[3] for p in r["field"]])
    work = sum(a * v for _, _, _, a, v in r["paths"])
    error = float(abs(y - x).max())
    audit = dict(
        source=digest(f),
        group=kind,
        name=name,
        unknowns=n,
        nonzeros=K.nnz,
        delta_k=error,
        global_w=float(abs((K @ y - rhs)[free]).max()),
        work_w=work,
        mapping_w=float(abs(work - heat.sum())),
        restart_k=abs(ref["metrics"]["max_c"] - r["metrics"]["max_c"]),
        status=r["status"],
    )
    audit["ok"] = bool(
        error < 1e-4
        and audit["global_w"] < 1e-7
        and audit["mapping_w"] < 1e-7
        and audit["restart_k"] < 1e-5
        and r["status"] == "computed"
    )
    if q.get("schedule"):
        assert free.all()
        scale = diags(1 / np.array(r["capacity_j_k"]))
        J = -(scale @ K)
        z = np.zeros(n)
        peak = 0.0
        probe = r["probe"]
        for e in q["schedule"] * q["cycles"]:
            a = e["scale"]
            b = e.get("current_scale", a)
            u = scale @ ((rhs - heat) * a + heat * b * b)
            ts = solve_ivp(
                lambda t, T: J @ T + u,
                [0, e["seconds"]],
                z,
                jac=J,
                method="BDF",
                rtol=1e-8,
                atol=1e-9,
            )
            assert ts.success
            z = ts.y[:, -1]
            peak = max(peak, float(ts.y.max()))
        measures = r["transient"]["metrics"]
        amb = q["ambient_c"]
        audit.update(
            bdf_peak_c=peak + amb,
            bdf_end_c=z[probe] + amb,
            peak_error_k=abs(measures["max_c"] - peak - amb),
            end_error_k=abs(measures["end_c"] - z[probe] - amb),
        )
        audit["ok"] = bool(
            audit["ok"] and audit["peak_error_k"] < 0.02 and audit["end_error_k"] < 0.02
        )
    print(name, audit["ok"], error, audit.get("peak_error_k"), flush=True)
    return audit


def mesh(name):
    d = OUT / "supplies" / name
    q = read(d / "request.json")
    result = []
    for fem, thermal_pitch in [
        (1500, 1000),
        (900, 1000),
        (500, 1000),
        (500, 1500),
        (500, 750),
        (500, 500),
    ]:
        r = solve(
            dict(q, h_um=fem, thermal_um=thermal_pitch, field=False), d / "source.board"
        )
        print(name, fem, thermal_pitch, r["status"], r["metrics"]["rise_k"], flush=True)
        result.append(
            dict(
                electrical_um=fem,
                thermal_um=thermal_pitch,
                metrics=r["metrics"],
                numeric=r["numeric"],
                status=r["status"],
            )
        )
    return result


if __name__ == "__main__":
    obj = dict(
        engine=digest(EXE),
        scipy=scipy.__version__,
        section=section(),
        mesh={k: mesh(k) for k in ["p00", "p06"]},
        thermal=[],
        limits="Shared conductance, capacity, geometry and source vector. SciPy independent assembly from edge list, LU steady, BDF pulses, independent dual-cell stencil.",
    )
    for group, names in [
        ("coupons", [v["key"] for v in read(OUT / "coupons/index.json")["records"]]),
        ("supplies", ["linear", "p00", "p06"]),
        ("cluster", "AE"),
    ]:
        for k in names:
            obj["thermal"].append(thermal(group, k))
            save(OUT / "independent.json", obj)
