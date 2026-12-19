"""Independent graded-grid energy, direct sparse solve, same finite boundaries."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def section_values(q, step, *, graded=False):
    h = q['height_um']
    t = q['copper_um']
    gap = q.get('gap_um', 0.0)
    coupled = gap > 0
    edge = gap / 2
    end = edge + q['width_um'] / (1 if coupled else 2)

    def near(z):
        return np.linspace(0, z, 1 + int(np.ceil(z / step)))

    def far(z):
        n = 56
        if graded:
            # Grow cells away from metal even when the opposite conductor
            # is millimetres outside the local field. Scale refinement with
            # the requested spacing. Keep the exact finite boundaries.
            n = max(n, int(np.ceil(12 * np.log1p(z / (10 * step)) / min(1., step))) + 1)
        return np.geomspace(step * 10.0, step * 10.0 + z, n)[1:] - step * 10.0

    inside = edge - far(edge)[::-1] if graded and edge > 100 * step else near(edge)[:-1]
    x = np.r_[inside, edge + near(end - edge), end + far(14 * h)]
    if "upper_um" in q:
        # Put the finest cells against both copper faces. Preserve the full
        # asymmetric dielectric heights and the original lateral boundary.
        y = np.r_[h - far(h)[::-1], h + near(t), h + t + far(q["upper_um"])]
    else:
        y = np.r_[near(h)[:-1], h + near(t), h + t + far(12 * h)]
    X, Y = np.meshgrid(x, y)
    i = np.arange(X.size).reshape(X.shape)
    a = np.r_[i[:, :-1].flatten(), i[:-1].flatten()]
    z = np.r_[i[:, 1:].flatten(), i[1:].flatten()]
    dx = np.diff(x)
    dy = np.diff(y)
    zero = np.zeros_like(i, dtype=bool)
    zero[0] = True
    if "upper_um" in q:
        zero[-1] = True
    zero[:, 0] |= coupled
    electrode = (X >= edge - 1e-8) & (X <= end + 1e-8) & (Y >= h - 1e-8) & (Y <= h + t + 1e-8)
    fixed = zero.ravel() | electrode.ravel()
    free = np.flatnonzero(~fixed)

    def dual(d):
        return np.convolve(d, [0.5, 0.5])

    def energy(er):
        eps = np.where((y[1:] <= h + 1e-8) | ("upper_um" in q), er, 1.0)
        horizontal = dual(dy * eps)[:, None] / dx[None, :]
        vertical = np.outer(eps / dy, dual(dx))
        g = np.r_[horizontal.ravel(), vertical.ravel()]
        A = coo_matrix((np.r_[g, g, -g, -g], (np.r_[a, z, a, z], np.r_[a, z, z, a])),
                       shape=(i.size, i.size)).tocsr()
        v = electrode.ravel().astype(float)
        v[free] = spsolve(A[free][:, free], -(A @ v)[free])
        residual = float(np.max(np.abs((A @ v)[free])))
        if residual > 1e-8:
            raise ValueError(f'direct residual {residual}')
        return (v @ (A @ v)) * 8.8541878128e-12 * (1 if coupled else 2)

    vacuum = energy(1.0)
    filled = energy(q["er"])
    return dict(
        z_ohm=float(1.0 / (299792458.0 * np.sqrt(vacuum * filled))),
        delay_s_m=float(np.sqrt(filled / vacuum) / 299792458.0),
    )


def reference(q, step):
    return 2.0 * section_values(q, step)["z_ohm"]
