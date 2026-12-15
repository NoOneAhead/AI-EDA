"""Audit the isolated q2 prototype on small structures, using independent energies."""

from pathlib import Path
from fractions import Fraction as Q
from hashlib import sha256
import sys
import importlib
import json
import numpy as np

root = Path("experiments").resolve()
if str(root) not in sys.path:
    sys.path.insert(0, str(root))
fp = importlib.import_module("fraction_plate_058")
df = importlib.import_module("sheet_review.disk_fast")
ef = importlib.import_module("sheet_review.enrich")
pt = importlib.import_module("sheet_review.test_polynomial")
ex = importlib.import_module("edge_flux_058")
energy, need, psd, shape, sub = ex.energy, ex.need, ex.psd, ex.shape, ex.sub
need(
    all(
        Path(m.__file__).resolve().parent == root / "sheet_review" for m in (df, ef, pt)
    )
    and Path(fp.__file__).resolve().parent == root
    and Path(ex.__file__).resolve().parent == Path(__file__).resolve().parent,
    "module resolution",
)


def fixture(kind, n, primal):
    if kind != "four":
        return fp.domain(kind, n, primal)
    # Four independent contacts on an irregularly stretched rectangle.
    # Closed insulating aperture in the middle. All edges are integer.
    x, y = [0, 2, 3, 7, 10, 12, 15, 17, 19], [0, 1, 2, 4, 5, 8, 10]
    t = []
    for i in range(len(x) - 1):
        for j in range(len(y) - 1):
            if i in (3, 4) and j in (2, 3):
                continue
            a, b, c, d = (
                (x[i], y[j]),
                (x[i + 1], y[j]),
                (x[i + 1], y[j + 1]),
                (x[i], y[j + 1]),
            )
            t.extend([(a, b, c), (a, c, d)] if (i + j) % 2 else [(a, b, d), (b, c, d)])
    ends = [
        [(0, i) for i in y[1:4]],
        [(19, i) for i in y[3:6]],
        [(i, 0) for i in x[2:5]],
        [(i, 10) for i in x[4:7]],
    ]
    return t, ends


def capture(t, ends, primal):
    # Read the fitted trial coefficients directly at the return from tighten.
    # No monkey-patching of implementation code or data files.
    states, edges, tags = [], {}, {}
    vertices = {}
    faces = {}
    for term, end in enumerate(ends):
        for p in end:
            tags[p] = term + 1
    tri = []
    ids = []
    k = []
    for cell in t:
        d, g, local = shape(cell)
        tri.append([vertices.setdefault(p, len(vertices)) for p in cell])
        ids.append([edges.setdefault(e, len(edges)) for e in local])
        for e in local:
            faces[e] = faces.get(e, 0) + 1
        g = np.asarray(g, dtype=float)
        k.append((g @ g.T) / (2 * d))
    k = np.asarray(k)
    m = np.asarray([tags.get(p, 0) for p in vertices])
    c = np.asarray(
        [
            tags[a] if faces[a, b] == 1 and a in tags and tags[a] == tags.get(b) else 0
            for a, b in edges
        ]
    )
    f = np.asarray([faces[e] for e in edges])
    ids = np.asarray(ids)
    if primal:
        arg = (np.asarray(tri), m, k, (ids, c == 0, True))
    else:
        arg = (ids, c, k * 4, (ids, (f == 2) | (c > 0), False))
    seen = {}

    def record(frame, event, value):
        if event == "return" and frame.f_code is ef.tighten.__code__:
            seen.update({k: frame.f_locals[k] for k in ("x", "state", "v")})

    old = sys.getprofile()
    try:
        sys.setprofile(record)
        z, stats = df.solve(*arg)
    finally:
        sys.setprofile(old)
    columns = len(ends) - 1
    u = np.vstack([np.zeros((1, columns)), seen["state"]])
    keep = arg[3][1]
    allx = np.zeros((len(edges), columns))
    allx[keep] = seen["x"]
    bubbles = [{e: allx[i, k] for e, i in edges.items()} for k in range(columns)]
    for col in range(columns):
        state = {}
        for i, cell in enumerate(t):
            for j, p in enumerate(cell if primal else shape(cell)[2]):
                x = u[seen["v"][i, j], col]
                need(state.setdefault(p, x) == x, "discontinuous data")
        states.append(state)
    return z, stats, states, bubbles


def matrix(a):
    return [[float(x) for x in row] for row in a]


def result(kind, n):
    values = []
    log = {}
    strip = kind == "strip"
    for p in (True, False):
        t, ends = fixture(kind, n, p)
        z, stats, states, x = capture(t, ends, p)
        m, u, bad, changes = energy(t, ends, p, states, x)
        need(
            np.max(abs(np.array(stats["initial"]) - np.array(matrix(u)))) < 2e-10,
            "raw q2 disagreement",
        )
        values.append(m)
        err = max(
            abs(float(m[i][j]) - z[i, j]) for i in range(len(m)) for j in range(len(m))
        )
        need(err < 2e-10, "q2 energy disagreement")
        good = psd(sub(m, u) if p else sub(u, m))
        wrong = psd(sub(bad, u) if p else sub(u, bad))
        if not strip:
            need(good and not wrong, "field sign")
        log["potential" if p else "flux"] = dict(
            outward_squares=ex.outward(m, p),
            exact_energy_display=matrix(m),
            raw_energy_display=matrix(u),
            float_residual=stats["residual"],
            max_absolute_difference=float(err),
            recovered_integer_imbalance=0 if changes else None,
            max_flux_change_A=max((d / 10**12 for _, d in changes), default=None),
            tightens=good,
            opposite_tightens=wrong,
            strict_float_miss=float(Q.from_float(float(z[0, 0])) - Q(n, 3))
            if strip
            else None,
        )
    need(psd(values[0]) and psd(sub(values[1], values[0])), "Loewner")
    report = dict(kind=kind, n=n, ordered=True, **log)
    if kind != "four":
        a, b = fp.reference(kind, n)
        lo, hi = values[0][0][0], values[1][0][0]
        need(lo <= a <= b <= hi, "exact enclosure")
        report.update(outward=fp.outward(lo, hi), relative_width=float((hi - lo) / a))
    return report


def controls():
    failures = []
    for p in (True, False):
        t, ends = fixture("four", 0, p)
        z, stats, states, x = capture(t, ends, p)
        _, _, pins, _, _, _ = ex.topology(t, ends)
        key = next(iter(pins)) if p else ((0, 0), (0, 1))
        x[0][key] = 0.1
        try:
            energy(t, ends, p, states, x)
        except ValueError as err:
            need(str(err) == "contact or insulated boundary", "unexpected negative")
            failures.append("changed_potential_contact" if p else "insulated_flux")
        else:
            raise AssertionError(key)
    need(not psd([[1, 2], [2, 1]]), "false diagonal")
    failures.append("inverted_eigenvalue")
    return failures


def strip_roundoff(n):
    nominal = Q(n, 3)
    lo, hi = [float(pt.specimen("strip", n, p)[0][0, 0]) for p in (True, False)]
    return dict(
        n=n,
        lo_minus_exact=float(Q.from_float(lo) - nominal),
        hi_minus_exact=float(Q.from_float(hi) - nominal),
        enclosed=Q.from_float(lo) <= nominal <= Q.from_float(hi),
        ordered=lo <= hi,
    )


def run():
    return dict(
        files={
            Path(m.__file__).name: sha256(Path(m.__file__).read_bytes()).hexdigest()
            for m in (ef, df, pt, fp, ex)
        },
        scope="Exact energies after integer equilibration. Floating q2 compared separately, no board claim.",
        rows=[
            result(k, n)
            for k, n in [
                ("strip", 7),
                ("strip", 63),
                ("ring", 8),
                ("ring", 16),
                ("ring", 32),
                ("ring", 64),
                ("four", 0),
            ]
        ],
        direct_strip=[strip_roundoff(n) for n in (7, 63)],
        controls=controls(),
    )


if __name__ == "__main__":
    print(json.dumps(run(), allow_nan=False, sort_keys=True))
