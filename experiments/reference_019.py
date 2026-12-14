"""External validations, independent of the original frozen 260. scikit-rf is development only."""

import sys
import tempfile
from pathlib import Path

import numpy as np
from common_019 import DC, FROZEN, OUT, TMP, A, physics, save

sys.path.insert(0, str(TMP / "independent"))
import skrf
from scipy.constants import c, epsilon_0
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def compare(data, expected):
    a = np.array(data)
    return float(np.max(abs(a[..., 0] + 1j * a[..., 1] - expected)))


def touchstone():
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for row in FROZEN["tests"]:
            if row["family"] != "touchstone":
                continue
            q = row["q"]
            p = Path(folder) / ("spec.s%dp" % q["ports"])
            p.write_text(q["text"])
            r = physics(None, q)
            external = skrf.Network(str(p))
            error = compare(
                r["s"],
                external.interpolate(skrf.Frequency.from_f(q["hz"], unit="hz")).s,
            )
            p.write_text(r["touchstone"])
            back = skrf.Network(str(p))
            delta = compare(r["s"], back.s)
            rows.append(
                dict(
                    id=row["id"],
                    independent=error,
                    roundtrip=delta,
                    ok=max(error, delta) < 1e-11 and np.all(back.z0 == 75).item(),
                )
            )
    return rows


def chains():
    # Power-wave network interconnection via external scikit-rf. Fixed scenarios before engine runs.
    f = [1e6, 20e6, 100e6, 333e6, 1e9, 2e9]
    grid = skrf.Frequency.from_f(f, unit="hz")
    rows = []
    for i in range(32):
        t = 1e-10 * (1 + i % 4)
        r = [10, 17, 27, 44][i // 4 % 4]
        z = [36, 69][i // 16]
        line = skrf.media.DefinedGammaZ0(
            frequency=grid, z0=z, z0_port=50, gamma=2j * np.pi * grid.f * t
        ).line(1, unit="m")
        media = skrf.media.DefinedGammaZ0(frequency=grid, z0=50)
        ref = (
            line
            ** media.resistor(r)
            ** media.shunt(media.resistor(120) ** media.short())
        )
        q = dict(
            op="sparam",
            z0=50,
            hz=f,
            chain=[
                dict(kind="line", z_ohm=z, delay_s=t),
                dict(kind="series", r_ohm=r),
                dict(kind="shunt", r_ohm=120),
            ],
            detail=True,
            convert=True,
        )
        a = physics(None, q)
        delta = compare(a["s"], ref.s)
        dz = compare(a["z"], ref.z)
        dy = compare(a["y"], ref.y)
        rows.append(
            dict(
                i=i,
                q=q,
                s_error=delta,
                z_error=dz,
                y_error=dy,
                ok=delta < 1e-9 and dz < 1e-6 and dy < 1e-9,
            )
        )
    return rows


def scipy_check(file, q):
    r = physics(file, dict(q, op="fem", matrix=True, h_um=2000, detail=True))
    rows = []
    total = None
    for n, operator in r.pop("systems").items():
        a = operator["grid"]
        x, y, g = np.array(a["edges"]).T
        nodes = len(a["rhs"])
        lhs = coo_matrix(
            (np.r_[g, g, -g, -g], (np.r_[x, y, x, y], np.r_[x, y, y, x])),
            shape=(nodes, nodes),
        ).tocsc()
        free = np.array([v is None for v in a["fixed"]])
        b = np.array(a["rhs"])
        u = np.zeros_like(b, dtype=float)
        u[free] = spsolve(lhs[free][:, free], b[free])
        answer = u[operator["loads"]]
        total = answer if total is None else total + answer
        rows.append(
            dict(
                net=n,
                nodes=nodes,
                residual=float(np.max(abs((lhs @ u - b)[free]))),
                work_w=float(u @ b),
            )
        )
    expected = np.array([v["drop_v"] for v in r["ports"]])
    rel = float(np.max(abs((total - expected) / total)))
    return dict(reference=rows, solver=r, delta=rel, ok=rel < 1e-6)


def fields():
    # Homogeneous dielectric with insulated exterior and two arbitrary electrodes.
    # Independent bilinear Q1 Galerkin element vs box method on rectangular cells.
    out = []
    for dx in [20, 10, 5]:
        nx = 1000 // dx + 1
        ny = 400 // dx + 1
        x, y = np.meshgrid(np.arange(nx) * dx, np.arange(ny) * dx)
        traces = [
            dict(x_um=200, width_um=140, y_um=200),
            dict(x_um=660, width_um=140, y_um=200),
        ]
        q = dict(
            op="section_matrix",
            width_um=1000,
            height_um=400,
            er=3.8,
            pitch_um=dx,
            detail=True,
            traces=traces,
            top_ground=True,
            field=dx == 5,
        )
        a = physics(None, q)
        e = (
            np.array(
                [[4, -1, -2, -1], [-1, 4, -1, -2], [-2, -1, 4, -1], [-1, -2, -1, 4]]
            )
            / 6
        )
        ids = np.arange(nx * ny).reshape(ny, nx)
        face = ids[:-1, :-1].ravel()[:, None] + np.array([0, 1, nx + 1, nx])
        ii = np.repeat(face, 4, axis=1)
        jj = np.tile(face, 4)
        k = coo_matrix(
            (np.tile(e.ravel(), len(face)), (ii.ravel(), jj.ravel())),
            shape=(nx * ny, nx * ny),
        ).tocsc()
        contacts = [
            ((y == 200) & (x >= v) & (x <= v + 140)).ravel() for v in [200, 660]
        ]
        free = ~(contacts[0] | contacts[1] | (y == 0).ravel() | (y == 400).ravel())
        U = np.stack(contacts, axis=1).astype(float)
        U[free] = spsolve(k[free][:, free], -(k @ U)[free])
        C0 = epsilon_0 * (U.T @ (k @ U))
        C = C0 * 3.8
        L = np.linalg.inv(C0) / c**2
        err = max(
            float(np.max(abs(np.array(a[key]) / ref - 1)))
            for key, ref in [("l_h_m", L), ("c_f_m", C)]
        )
        out.append(
            dict(
                pitch=dx,
                solver=a,
                external_c=C.tolist(),
                external_l=L.tolist(),
                relative=err,
                ok=err < 0.06,
            )
        )
    return out


if __name__ == "__main__":
    for name, fn in [("order", touchstone), ("cascade", chains), ("galerkin", fields)]:
        rows = fn()
        save(OUT / (name + ".json"), rows)
        print(
            name,
            len(rows),
            sum(r["ok"] for r in rows),
            [r.get("relative") for r in rows[:3]],
        )
    package = dict(reader=skrf.__version__, dc=scipy_check(A, DC))
    save(OUT / "scipy.json", package)
    print("dc", package["dc"]["delta"])
