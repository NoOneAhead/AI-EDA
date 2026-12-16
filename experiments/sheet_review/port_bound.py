"""Outward terminal resistance bounds for a fixed point/strip/barrel model."""

from fractions import Fraction as F
from math import inf, isfinite, isqrt, nextafter

import numpy as np

if __package__:
    from .components import model
    from .plane import planes, need
else:
    from sheet_review.components import model
    from sheet_review.plane import planes, need

BITS = 96
UNIT = 1 << BITS


def atan_bounds(k):
    # Alternating Taylor series for atan(1/k), strictly decreasing terms.
    total = F()
    i = 0
    while True:
        step = F((-1) ** i, (2 * i + 1) * k ** (2 * i + 1))
        if abs(step) * (UNIT << 12) < 1:
            return sorted((total, total + step))
        total += step
        i += 1


def pi_bounds():
    a, b = atan_bounds(5)
    c, d = atan_bounds(239)
    return 16 * a - 4 * d, 16 * b - 4 * c


PI_LO, PI_HI = pi_bounds()


def rounded(value, upper):
    """Convert an exact rational without inward rounding."""
    x = float(value)
    need(isfinite(x), "nonfinite result")
    if (upper and x < value) or (not upper and x > value):
        x = nextafter(x, inf if upper else -inf)
    need(isfinite(x), "range exceeded")
    return x


def grid(p):
    def half(v):
        need(
            type(v) in (float, int) and abs(v) < 2**49 and int(2 * v) == 2 * v,
            "half grid",
        )
        return int(2 * v)

    return tuple(map(half, p))


def covers(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) == (b[1] - a[1]) * (p[0] - a[0]) and all(
        min(u, v) <= w <= max(u, v) for u, v, w in zip(a, b, p, strict=True)
    )


def strip(ds, width, t):
    """Positive conductance in multiples of 2^-BITS. ds is length^2 in half-grid."""
    need(all(type(k) is int and k > 0 for k in [ds, width, t]), "strip dimensions")
    num = (2 * width * t * UNIT) ** 2
    low = isqrt(num // ds)
    need(low > 0, "strip precision")
    return low, low + int(low * low * ds != num)


def barrel(tool, hole, depth):
    need(
        all(type(k) is int and k > 0 for k in [tool, hole])
        and tool > hole
        and type(depth) in (int, F)
        and depth > 0
        and depth.denominator in (1, 2),
        "barrel dimensions",
    )
    scale = F((tool * tool - hole * hole) * UNIT, 4 * depth)
    lo, hi = scale * PI_LO, scale * PI_HI
    return lo // 1, -(-hi // 1)


def edges(src, net, arcs):
    board = src["board"]
    copper = board["copper"]
    need(all(type(x) is int and x > 0 for x in copper), "copper thickness")
    [run] = [r for r in src["routes"] if r["net"] == net]
    vias = {grid(v["at"]): v for v in run["vias"]}
    need(len(vias) == len(run["vias"]), "repeated barrel")
    default = board["rules"]["width_um"].get(net, board["line"])
    trace = [
        (grid(a), grid(b), layer, run.get("width_um", {}).get(str(j), default))
        for j, (a, b, layer) in enumerate(run["lines"])
    ]
    for a, b, _ in arcs:
        layer = a[0]
        p, q = grid(a[1:]), grid(b[1:])
        need(1 <= layer <= len(copper), "layer index")
        if layer == b[0]:
            widths = [
                w
                for x, y, at, w in trace
                if at == layer and covers(x, y, p) and covers(x, y, q)
            ]
            need(
                widths and all(type(w) is int and w > 0 for w in widths),
                "trace association",
            )
            pair = strip(
                sum((x - y) ** 2 for x, y in zip(p, q, strict=True)),
                max(widths),
                copper[layer - 1],
            )
        else:
            need(layer + 1 == b[0] and p == q and p in vias, "barrel association")
            via = vias[p]
            need(
                via["first"] == 1
                and via["last"] == len(copper)
                and not via.get("backdrill"),
                "unsupported span",
            )
            thickness = copper[layer - 1] + copper[layer]
            depth = board["dielectric"][layer - 1] + F(thickness, 2)
            pair = barrel(via["tool"], via["finished"], depth)
        yield a, b, pair


def binary(a):
    """Lift binary64 entries to Python integer numerators over 2^p."""
    x = np.asarray(a, dtype=np.float64)
    need(np.all(np.isfinite(x)), "nonfinite matrix")
    ratios = [float(v).as_integer_ratio() for v in x.flat]
    p = max(d.bit_length() - 1 for _, d in ratios)
    return np.array([n * ((1 << p) // d) for n, d in ratios], dtype=object).reshape(
        x.shape
    ), p


def positive(a, strict=True):
    """Fraction-free symmetric elimination, allowing exact zero rows for PSD."""
    need(
        a.ndim == 2 and len(a) > 0 and np.array_equal(a, a.T),
        "symmetric matrix required",
    )
    d = 1
    while a.size:
        pivot = a[0, 0]
        if pivot == 0 and not strict:
            need(not any(a[0]), "indefinite zero pivot")
            a = a[1:, 1:]
            continue
        need(pivot > 0, "nonpositive pivot")
        numer = a[1:, 1:] * pivot - np.outer(a[1:, 0], a[0, 1:])
        need(not (numer % d).any(), "fraction-free division")
        a = numer // d
        d = pivot


def ordered(lo, hi):
    need(
        lo.shape == hi.shape
        and lo.ndim == 2
        and lo.shape[0] == lo.shape[1]
        and 0 < len(lo) <= 256,
        "incompatible endpoints",
    )
    need(
        all(
            (x.dtype.kind == "f" and x.dtype.itemsize <= 8)
            or (x.dtype.kind in "iu" and max(abs(int(v)) for v in x.flat) <= 2**53)
            for x in (lo, hi)
        ),
        "binary endpoints required",
    )
    low, high = binary(np.stack([lo, hi]))[0]
    positive(low)
    positive(high - low, False)


def norm(a):
    return max(abs(a).sum(axis=1))


def dyadic_form(A, p, B, guess):
    """Exact residual enclosure for a binary inverse guess on symmetric A/2^p."""
    need(A.shape == guess.shape and np.array_equal(A, A.T), "symmetric system required")
    Y, q = binary(guess)
    scale = 1 << (p + q)
    # A is sparse and the product uses arbitrary-precision integer operations.
    E = np.zeros(A.shape, dtype=object)
    for i, a in enumerate(A):
        keep = a != 0
        E[i] = -(a[keep] @ Y[keep])
        E[i, i] += scale
    e = norm(E)
    need(e < scale, "inverse contraction not established")
    X = Y @ B
    R = E @ B
    # S=B'X+X'(B-AX). Z-S=R'A^-1R, regardless of the sign of A.
    S = scale * (B.T @ X) + X.T @ R
    need(np.array_equal(S, S.T), "exact residual symmetry")
    den = scale * (1 << q)
    radius = F(norm(R.T) * norm(R) * norm(Y), den * (scale - e))
    return S, den, radius, F(e, scale)


def outward(S, den, rho, radius, upper):
    """Dominate R'A^-1R and binary conversion errors by diagonal amounts."""
    z = np.empty(S.shape, dtype=np.float64)
    budgets = []
    for i, row in enumerate(S):
        amount = rho * radius
        for j, k in enumerate(row):
            if i != j:
                exact = F(k, den) * rho
                z[i, j] = float(exact)
                amount += abs(exact - F(float(z[i, j])))
        diag = F(row[i], den) * rho
        z[i, i] = rounded(diag + amount if upper else diag - amount, upper)
        budgets.append(abs(F(float(z[i, i])) - diag))
    return z, rounded(max(budgets), True)


def endpoint(src, nodes, drive, arcs, sheets, rho, upper):
    # Eliminating the auxiliary variable gives G + t D' Z^-1 D per sheet.
    n = len(nodes)
    total = n + sum(len(z) for _, _, (z, q) in sheets)
    p = max([BITS] + [q for _, _, (_, q) in sheets])
    need(p < 960, "unsupported scale")
    scale = 1 << p
    need(total <= 1024, "dense port verification budget")
    A = np.zeros((total, total), dtype=object)
    for a, b, pair in arcs:
        g = pair[0 if upper else 1] << (p - BITS)
        i, j = nodes[a], nodes[b]
        A[i, i] += g
        A[j, j] += g
        A[i, j] -= g
        A[j, i] -= g
    cursor = n
    for layer, contacts, (z, q) in sheets:
        t = src["board"]["copper"][layer - 1]
        end = cursor + len(z)
        A[cursor:end, cursor:end] = -z * (t << (p - q))
        ref = contacts[0]
        for k, node in enumerate(contacts[1:], cursor):
            A[node, k] = A[k, node] = t * scale
            A[ref, k] = A[k, ref] = -t * scale
        cursor = end
    need(cursor == total, "assembly")
    A = A[1:, 1:]
    B = np.zeros((total, len(drive) - 1), dtype=object)
    for i, k in enumerate(drive[1:]):
        B[k, i] = 1
        B[drive[0], i] = -1
    try:
        Y = np.linalg.inv(A.astype(np.float64) / float(scale))
    except np.linalg.LinAlgError as exc:
        raise ValueError("singular augmented system") from exc
    S, den, radius, eta = dyadic_form(A, p, B[1:], Y)
    Z, shift = outward(S, den, rho, radius, upper)
    return Z, dict(
        unknowns=total - 1,
        contraction=rounded(eta, True),
        residual_remainder_ohm=rounded(radius * rho, True),
        max_outward_diagonal_ohm=shift,
    )


def terminal_pair(src, net, celsius, layers):
    """Each layer tuple is (layer, sheet, lo, hi) with symmetric binary entries."""
    pins, raw = model(src, net)
    arcs = list(edges(src, net, raw))
    nodes = {
        p: i for i, p in enumerate(sorted({x for a, b, _ in arcs for x in (a, b)}))
    }
    need(
        set(pins.values()) <= nodes.keys()
        and len(pins) >= 2
        and len(set(pins.values())) == len(pins),
        "misaligned terminals",
    )
    names = sorted(pins)
    drive = [nodes[pins[k]] for k in names]
    need(type(celsius) in (int, float) and isfinite(celsius), "temperature")
    rho = F(1724, 100000) * (1 + F(393, 100000) * (F(celsius) - 20))
    need(rho > 0, "nonpositive resistivity")
    ends = [[], []]
    for layer, sheet, low, high in layers:
        contacts = [nodes[(layer, x, y)] for x, y, _ in sheet.contacts]
        m = len(contacts) - 1
        lo, hi = map(np.asarray, (low, high))
        need(
            m >= 1 and lo.shape == hi.shape == (m, m) and len(set(contacts)) == m + 1,
            "sheet dimensions",
        )
        ordered(lo, hi)
        for items, z in zip(ends, (lo, hi), strict=True):
            items.append((layer, contacts, binary(z)))
    lo, a = endpoint(src, nodes, drive, arcs, ends[0], rho, False)
    hi, b = endpoint(src, nodes, drive, arcs, ends[1], rho, True)
    ordered(lo, hi)
    return dict(ids=names, lo=lo, hi=hi), dict(
        lo=a, hi=b, bits=BITS, nodes=len(nodes), edges=len(arcs)
    )


def assemble(src, refs, temp, *, audit=None):
    sheets = {}
    for layer, net, sheet in planes(src["board"], src["routes"]):
        need(net not in sheets and net in refs, "sheet coverage")
        sheets[net] = [(layer, sheet, refs[net]["lo"]["z"], refs[net]["hi"]["z"])]
    need(sheets.keys() == refs.keys(), "unexpected sheet")
    nets = (
        set(sheets)
        | {src["board"]["ground"]}
        | {d["net"] for d in src["supply_audit"]["domains"]}
    )
    result = {}
    for name in sorted(nets):
        result[name], proof = terminal_pair(src, name, temp, sheets.get(name, []))
        if audit is not None:
            audit[name] = proof
    return result
