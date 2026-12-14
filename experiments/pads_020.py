"""Independent source-shape sensitivity with exported conductance and real CAM pad rectangles."""

import numpy as np
from common_020 import EXE, OUT, digest, read, save, solve
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve


def check(k, pitch):
    d = OUT / "supplies" / k
    rectangles = [
        r for r in read(d / "cam/ir.json")["base"]["F_Cu.gbr"] if r[2] == "pad"
    ]
    q = read(d / "request.json")
    a = solve(
        dict(q, h_um=500, thermal_um=pitch, field=True, limit=300000, matrix=True),
        d / "source.board",
    )
    m = a["system"]
    i, j, g = np.array(m["edges"]).T
    i = i.astype(int)
    j = j.astype(int)
    assert all(x is None for x in m["fixed"])
    G = coo_matrix(
        (np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i]))
    ).tocsc() + diags(m["shunt"])
    xs, ys = [sorted({v[0][i] for v in a["field"]}) for i in [0, 1]]
    nx = len(xs)
    ny = len(ys)
    intent = read(d / "intent.json")
    qx = np.linspace(0, intent["width_mm"] * 1000, nx + 1)
    qy = np.linspace(0, intent["height_mm"] * 1000, ny + 1)
    P = np.array([v[3] for v in a["field"]])
    assert all(
        (x, y, l) == (xs[n % nx], ys[n // nx % ny], 1 + n // (nx * ny))
        for n, ((x, y, l), _, _, _) in enumerate(a["field"])
    )
    for target, power in a["loss_w"].items():
        mask = np.zeros((ny, nx))
        for pad in rectangles:
            if pad[0].split(".")[0] != target:
                continue
            assert pad[3] == "R"
            _, _, _, _, x, y, _, _, w, h = pad
            dx = np.maximum(
                0, np.minimum(qx[1:], x + w / 2) - np.maximum(qx[:-1], x - w / 2)
            )
            dy = np.maximum(
                0, np.minimum(qy[1:], y + h / 2) - np.maximum(qy[:-1], y - h / 2)
            )
            mask += np.outer(dy, dx)
        assert mask.sum() > 0
        P[: nx * ny] += power * mask.ravel() / mask.sum()
    assert abs(P.sum() - sum(m["rhs"])) < 1e-9
    # Share the LU and independently check the original centroid solve too.
    sol = spsolve(G, np.column_stack([P, m["rhs"]]))
    amb = q["ambient_c"]
    rc = float(sol[:, 1].max() + amb)
    tc = float(sol[:, 0].max() + amb)
    assert abs(rc - a["metrics"]["max_c"]) < 1.0e-4
    row = dict(
        key=k,
        thermal_um=pitch,
        cells=len(P),
        max_center_c=rc,
        max_area_c=tc,
        heat_w=float(P.sum()),
        residual_w=float(abs(G @ sol[:, 0] - P).max()),
        mapping_w=float(abs(P.sum() - sum(m["rhs"]))),
    )
    print(k, pitch, rc, tc, flush=True)
    return row


if __name__ == "__main__":
    save(
        OUT / "pad_area.json",
        dict(
            engine=digest(EXE),
            scope="SciPy independent linear re-solve only. Fixed final FEM and component powers at each pitch. Area-overlap over rectangular CAM lands instead of centroid deposits. No new electrical iteration, no package or case model.",
            cases=[
                check(k, p)
                for k in ["p00", "p06"]
                for p in [1000, 750, 500, 400, 300, 250, 200]
            ],
        ),
    )
