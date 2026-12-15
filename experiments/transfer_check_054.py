"""Independent signed transfer check for the final two-grid copper candidate.

The contract supplies in-memory primal responses from its own sparse solve.
Standalone replay uses only two reciprocal right hand sides on the supply rail.
All coefficients are in uV/mA. No signed voltage is clamped to zero.
"""

from math import fsum, isclose, isfinite

from feed_graph_054 import terminals
from regulator_budget_054 import canonical, need, unique

# Absolute cross-solver tolerances. Native summaries are checked separately,
# against the original signed values, including negative roundoff close to zero.
COEFF_ERROR = 1e-7
VOLTAGE_ERROR = 1e-4
FRACTION_ERROR = 1e-7


def numeric(x):
    need(type(x) in (float, int) and isfinite(x), "non-finite transfer number")
    return x


def relative(response, source):
    origin = numeric(response[source])
    return {p: numeric((origin - numeric(v)) * 1000.0) for p, v in response.items()}


def fraction(required, other):
    if required < 0:
        return -1.0
    return required / (required - other) if other < 0 else 1.0


def profile(c, source, targets):
    a = min(c[t] for t in targets)
    b = min(c[t] for t in c.keys() - set(targets) - {source})
    return a, b, fraction(a, b)


def from_primal(solved, ports, source, high, targets):
    # For a positive rail the existing primal current columns are S -> pin.
    # Subtract (S -> high) from (S -> low) to recover high -> low.
    pairs, rows, residual = solved
    index = {pair: j for j, pair in enumerate(pairs)}
    need(
        len(pairs) == len(index)
        and ports <= rows.keys()
        and all(len(rows[p]) == len(index) for p in ports)
        and all((source, p) in index for p in (high, *targets)),
        "primal columns",
    )
    out = {}
    i = index[source, high]
    for low in targets:
        j = index[source, low]
        v = {p: float(rows[p][j]) - float(rows[p][i]) for p in ports}
        out[low] = relative(v, source)
        # Independent observation at H and L for every available primal drive.
        for (s, p), column in index.items():
            if s == source:
                direct = 1000 * (float(rows[high][column]) - float(rows[low][column]))
                need(
                    p in ports and abs(direct - out[low][p]) <= COEFF_ERROR,
                    "primal reciprocity",
                )
    return out, float(residual)


def reciprocal(g, source, high, targets):
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import splu

    n = g["nodes"]
    ids = g["ports"]
    a, b, w = np.asarray(g["conductance_s"]).T
    a, b = a.astype(int), b.astype(int)
    matrix = coo_matrix(
        (np.r_[w, w, -w, -w], (np.r_[a, b, a, b], np.r_[a, b, b, a])), shape=(n, n)
    ).tocsc()
    rhs = np.zeros((n, len(targets)))
    rhs[ids[high], :] = 1
    for j, p in enumerate(targets):
        rhs[ids[p], j] = -1
    v = np.zeros_like(rhs)
    try:
        v[:-1] = splu(matrix[:-1, :-1].tocsc()).solve(rhs[:-1])
    except RuntimeError as exc:
        raise ValueError("disconnected transfer matrix") from exc
    residual = float(np.max(np.abs(matrix @ v - rhs)))
    return {
        t: relative({p: float(v[i, j]) for p, i in ids.items()}, source)
        for j, t in enumerate(targets)
    }, residual


def native(final, net, ports, source, high, targets, pitch):
    meshes = final["after"]
    bound = final["bound"]
    need(
        sorted(m["pitch_um"] for m in meshes) == [400, 500]
        and pitch in (400, 500)
        and bound["cuts"] == [m["cut"] for m in meshes],
        "transfer pitches or cut binding",
    )
    indexed = {(r["pitch_um"], r["lower"]): r for r in bound["rows"]}
    need(
        len(indexed) == len(bound["rows"])
        and indexed.keys() == {(p, t) for p in (400, 500) for t in targets},
        "missing or duplicate transfer summary",
    )
    result = {}
    for m in meshes:
        step = m["pitch_um"]
        cut = m["cut"]
        need(
            m["net"] == net
            and m["copper_c"] == 75
            and m["refinement"] == 4
            and cut["source"] == source
            and cut["higher"] == high
            and sorted(cut["lower"]) == sorted(targets)
            and len(m["transfer"]) == len(targets)
            and {t["lower"] for t in m["transfer"]} == set(targets),
            "native transfer contacts",
        )
        for row in m["transfer"]:
            low = row["lower"]
            x = indexed[step, low]
            raw = row["volts_per_amp"]
            need(
                row["higher"] == x["higher"] == high and raw.keys() == ports,
                "response terminals",
            )
            c = relative(raw, source)
            a, b, ratio = profile(c, source, targets)
            # Exact internal replay catches rounding a tiny negative to zero
            # or reporting 1 for a slightly smaller permitted fraction.
            need(
                numeric(x["required_uv_per_ma"]) == a
                and numeric(x["other_uv_per_ma"]) == b
                and numeric(x["other_fraction"]) == ratio,
                "native signed coefficient or fraction",
            )
            if step == pitch:
                result[low] = c
        need(
            numeric(m["minimum_uv"]) == min(numeric(r["margin_uv"]) for r in m["rows"]),
            "mesh minimum",
        )
    need(
        numeric(bound["minimum_uv"]) == min(m["minimum_uv"] for m in meshes)
        and numeric(bound["other_fraction"])
        == min(r["other_fraction"] for r in indexed.values()),
        "aggregate transfer bound",
    )
    return result, unique(m for m in meshes if m["pitch_um"] == pitch)


def endpoints(c, src, net, source):
    # Each bank can independently distribute its nonnegative current among
    # its actual physical pads. Include both full and 0..full bank envelopes.
    out = {}
    for key in ("domains", "declared_domains"):
        lo, hi = [], []
        for d in src["supply_audit"][key]:
            if d["net"] != net:
                continue
            ma = numeric(d["current_a"]) * 1000.0
            pads = d["feed"]
            need(
                ma >= 0
                and d["source"][0] == source
                and pads
                and set(pads) <= c.keys() - {source},
                "invalid supply domain",
            )
            lo.append(min(c[p] for p in pads) * ma)
            hi.append(max(c[p] for p in pads) * ma)
        need(lo, "empty supply domain")
        out[key] = [
            fsum(lo),
            fsum(hi),
            fsum(min(0.0, v) for v in lo),
            fsum(max(0.0, v) for v in hi),
        ]
    return out


def check(src, trial, answer, pitch, *, solved=None):
    branch = trial["reinforcement"]
    final = branch["final"]
    net, _, loc, _, source, high, _ = terminals(src)
    groups = src["supply_audit"]["supply_groups"]["pairs"]
    targets = [groups[n][0] for n in ("VDD_1", "VDD_2")]
    graph = answer["conductors"][net]
    ports = set(graph["ports"])
    n = graph["nodes"]
    need(
        trial["ok"] is True
        and branch["accepted"] is True
        and answer["ok"] is True
        and src["key"] == trial["key"] == final["board"] == answer["board"]
        and trial["route_sha256"]
        == branch["balance"]["after_sha256"]
        == final["route_sha256"]
        == canonical(src["routes"])
        and answer["pitch_um"] == pitch
        and answer["copper_c"] == 75
        and answer["plane_refinement"] == 4
        and answer["contact_retries"] == [],
        "transfer geometry or copper condition",
    )
    need(
        ports == loc.keys()
        and len(set(graph["ports"].values())) == len(ports)
        and type(n) is int
        and len(ports) <= n
        and len({source, high, *targets}) == 4
        and all(type(i) is int and 0 <= i < n for i in graph["ports"].values())
        and graph["edges"] == len(graph["conductance_s"])
        and all(
            type(a) is int
            and type(b) is int
            and a != b
            and 0 <= a < n
            and 0 <= b < n
            and numeric(w) > 0
            for a, b, w in graph["conductance_s"]
        ),
        "invalid transfer conductance",
    )
    stated, mesh = native(final, net, ports, source, high, targets, pitch)
    solver = mesh["solver"]
    need(
        solver["nodes"] == n
        and solver["edges"] == graph["edges"]
        and solver["responses"] == len(targets)
        and 0 <= numeric(solver["residual_a"]) < 1e-7,
        "native transfer solve",
    )
    reference, residual = (
        from_primal(solved, ports, source, high, targets)
        if solved is not None
        else reciprocal(graph, source, high, targets)
    )
    need(0 <= residual < 1e-7, "transfer residual")
    a, b = targets
    mutual = (reference[a][b] - reference[a][high]) - (
        reference[b][a] - reference[b][high]
    )
    need(
        abs(mutual) <= COEFF_ERROR
        and all(reference[t][t] > reference[t][high] for t in targets),
        "non-reciprocal or nonpositive resistance",
    )
    cases = src["physical"]["cases"]
    rows = {(r["case"], r["lower"]): r for r in mesh["rows"]}
    need(
        len({c["id"] for c in cases}) == len(cases)
        and all(r["higher"] == high for r in mesh["rows"])
        and len(rows) == len(mesh["rows"])
        and rows.keys() == {(c["id"], t) for c in cases for t in targets},
        "transfer case coverage",
    )
    errors = []
    details = []
    observed = []
    for t in targets:
        c, k = reference[t], stated[t]
        peak, pad = max((abs(c[p] - k[p]), p) for p in ports)
        need(peak <= COEFF_ERROR, "signed terminal response")
        required, other, ratio = profile(c, source, targets)
        sx, sy, reported = profile(k, source, targets)
        need(abs(reported - ratio) <= FRACTION_ERROR, "independent partition bound")
        bounds = endpoints(c, src, net, source)
        projected = endpoints(k, src, net, source)
        extremum = max(
            abs(a - b)
            for name in bounds
            for a, b in zip(bounds[name], projected[name], strict=True)
        )
        need(extremum <= VOLTAGE_ERROR, "independent extreme response")
        for case in cases:
            loads = case["conditions"]["loads"]
            terms = [
                (r["sink"][0], 1000 * numeric(r["amps"]))
                for r in loads
                if r["source"][0] == source
            ]
            need(terms and any(i > 0 for _, i in terms), "missing supply current")
            expected = fsum(c[p] * i for p, i in terms)
            raw = fsum(k[p] * i for p, i in terms)
            saved = numeric(rows[case["id"], t]["margin_uv"])
            need(
                isclose(raw, saved, rel_tol=1e-12, abs_tol=1e-10),
                "native voltage reconstruction",
            )
            errors.append(abs(expected - saved))
            observed.append(expected)
        details.append(
            dict(
                lower=t,
                worst_terminal=pad,
                max_error_uv_per_ma=peak,
                required_uv_per_ma=required,
                signed_other_uv_per_ma=other,
                other_fraction=ratio,
                signed_delta_uv_per_ma=[sx - required, sy - other],
                other_fraction_delta=reported - ratio,
                max_extreme_error_uv=extremum,
            )
        )
    need(max(errors) <= VOLTAGE_ERROR, "independent voltage reconstruction")
    return dict(
        pitch_um=pitch,
        net=net,
        source=source,
        higher=high,
        ports=len(ports),
        extra_rhs=0 if solved is not None else len(targets),
        residual_a=residual,
        reciprocal_error_uv_per_ma=abs(mutual),
        responses=details,
        minimum_uv=min(observed),
        max_error_uv=max(errors),
        max_extreme_error_uv=max(d["max_extreme_error_uv"] for d in details),
        max_error_uv_per_ma=max(d["max_error_uv_per_ma"] for d in details),
        other_fraction=min(d["other_fraction"] for d in details),
    )
