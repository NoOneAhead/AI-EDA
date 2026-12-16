"""Outward bounds for the native grounded, two-face finite-volume stack.

No field solves. The reference response needs independent provenance, a verified
input and a true link-residual record from the fixed native operator.
"""

from collections import Counter
from fractions import Fraction as F
from math import isfinite, isqrt

from sheet_review.port_bound import rounded
from strap_dc_060 import need, digest
import feedback_060

U = F(1, 1 << 53)
# This factor exceeds the worst forward error of the elementary conductance
# formulas in physics.rs and sheet.rs, including the rounded decimal constants.
SAFETY = 1 + 64 * U
SUBNORMAL = F(1, 10**290)


def binary(x):
    need(type(x) in (int, float) and isfinite(x), "finite thermal scalar")
    return F(x)


def upward(v):
    return rounded(v, True)


def downward(v):
    return rounded(v, False)


def sqrt_upper(v):
    need(v >= 0, "negative quadratic form")
    den = 1 << 64
    return F(1 + isqrt((v.numerator * den**2) // v.denominator), den)


def spread_flow(nx, ny, gxy, rz):
    """One unit to ambient. Share over a triangular patch inside any quadrant."""
    # A corner has the least freedom. Every start has two independent axes
    # extending at least floor(nx/2), floor(ny/2) steps inside the board.
    # At shell d the arriving flow is uniform over d+1 nodes. Remove 1/N at
    # each. Split the remaining flow with weights (i+1,j+1)/(d+2).
    # Their squared sum is (2d+3)/(3(d+1)(d+2)) after uniform scaling.
    # Maintain moments so that the search over patch radii is linear.
    need(min(nx, ny) >= 1 and gxy > 0 and rz > 0, "heat paths")
    best = (rz, 1)
    a = b = c = F()
    for d in range(min(nx // 2, ny // 2)):
        done = (d + 1) * (d + 2) // 2
        count = (d + 2) * (d + 3) // 2
        coeff = F(2 * d + 3, 3 * (d + 1) * (d + 2)) / gxy
        a += coeff
        b += coeff * done
        c += coeff * done**2
        work = a - 2 * b / count + c / (count**2) + rz / count
        best = min(best, (work, d + 2))
    return best


def stack(nx, ny, lateral, vertical, sink):
    """Exact comparison for lower lateral, layer-pair and face conductances."""
    need(
        all(type(x) is int and x >= 2 for x in (nx, ny))
        and vertical
        and all(type(x) is F and x > 0 for x in (lateral, *vertical, sink)),
        "passive stack",
    )
    levels = len(vertical) + 1
    rz = (2 / sink + sum(1 / g for g in vertical)) / 4
    diagonal, side = spread_flow(nx, ny, lateral, rz)
    # Let a=L/(2s). A1 equals s on the outer layers and zero elsewhere.
    # The remainder 1-a A1 is column-balanced. Send it vertically through
    # each dielectric. Then bound e_i^T A^-1 remainder by Cauchy-Schwarz.
    work = nx * ny * sum((j - F(levels, 2)) ** 2 / g for j, g in enumerate(vertical, 1))
    eta = (
        levels / (2 * sink) + sqrt_upper(diagonal * work)
        if work
        else levels / (2 * sink)
    )
    return dict(diagonal=diagonal, uniform=eta, side=side, column=rz)


def operator(board, routes, pitch, h):
    """Comparison only. Each extra native copper or via edge is positive."""
    need(
        type(pitch) is int and 100 <= pitch <= 1500 and 0.1 <= binary(h) <= 500,
        "mesh or convection",
    )
    size = board["size"]
    copper = board["copper"]
    gap = board["dielectric"]
    levels = len(copper)
    need(
        len(size) == 2
        and all(type(n) is int and n % pitch == 0 for n in size)
        and 2 <= levels == len(gap) + 1 <= 32
        and all(type(t) is int and 9 <= t <= 105 for t in copper)
        and all(type(t) is int and 40 <= t <= 2000 for t in gap),
        "full rectangular thermal cells",
    )
    nx, ny = [n // pitch for n in size]
    n = nx * ny * levels
    need(min(nx, ny) >= 2 and n <= 300000, "mesh count")
    area = F(pitch, 10**6) ** 2
    sink = binary(h) * area
    base = F(3, 100000)
    vertical = [F(3, 10) * area * 10**6 / d for d in gap]
    proof = stack(nx, ny, base / SAFETY, [g / SAFETY for g in vertical], sink / SAFETY)
    # The upper bounds below are used only in the roundoff error of the
    # residual. Component barrels need their own count and diameter bound.
    need(
        all(
            not z.get("pth_um") and not z.get("vip_um")
            for row in board["parts"]
            for z in row["package"]["lands"].values()
        ),
        "unsupported component barrel",
    )
    count = Counter()
    vmax = F()
    for route in routes:
        for via in route["vias"]:
            x, y = via["at"]
            a, b = via["tool"], via["finished"]
            need(
                all(type(z) is int for z in (x, y, a, b))
                and 0 <= x < size[0]
                and 0 <= y < size[1]
                and 0 < b < a <= 100000
                and 1 <= via["first"] < via["last"] <= levels,
                "via domain",
            )
            count[x // pitch, y // pitch] += 1
            # pi/4 < 1. Omitting the half-copper thickness reduces the length.
            vmax = max(vmax, F(390 * (a * a - b * b), 10**6 * min(gap)))
    many = max(count.values(), default=0)
    max_xy = base + F(390, 10**6) * max(copper)
    max_abs = (sink + 2 * (4 * max_xy + 2 * max(vertical) + 2 * many * vmax)) * SAFETY
    unique = (nx * (ny - 1) + ny * (nx - 1)) * levels + nx * ny * (levels - 1)
    return dict(
        proof, nodes=n, nz=n + 2 * unique, max_degree=6 + 2 * many, max_abs=max_abs
    )


def residual(op, err, peak):
    """Convert native final maximum link residual into an absolute temperature error."""
    need(0 <= err <= F(1, 10**9) and peak >= 0, "thermal residual")
    # r=p-Ax. Error of r_hat from shunt product, RHS subtraction and one
    # difference, product and summation per neighbour. Conservative gamma_k.
    k = 4 + 3 * op["max_degree"]
    gamma = (k * U) / (1 - k * U)
    # x>=-eta*||r|| since the exact temperature response is nonnegative.
    # ||p||<=||r||+||A||*||x|| avoids assuming cancellation or using an
    # unverified heat total. Isolate the term containing ||r|| on the left.
    denom = 1 - gamma * (1 + 2 * op["max_abs"] * op["uniform"])
    need(denom > 0, "unstable residual estimate")
    flux = (err + 2 * gamma * op["max_abs"] * peak + SUBNORMAL) / denom
    return flux, flux * op["uniform"]


def incremental(op, total, cell=None):
    """Unknown additional heat, in watts. cell is a proven per-cell cap."""
    need(type(total) is F and total >= 0, "unknown power")
    options = {"any_cell": total * op["diagonal"]}
    if cell is not None:
        need(type(cell) is F and cell >= 0, "cell power")
        options["density"] = cell * op["uniform"]
    name = min(options, key=options.get)
    return name, options[name]


def template(op, peak, upper, reference, unlocated):
    """Conservative source-envelope LP without a field solve.

    upper and reference are powers multiplying the SAME nonnegative unit
    deposition vectors. Unknown conductor heat is charged separately. One
    scalar lambda multiplies the entire reference, including all copper.
    """
    need(
        set(upper) == set(reference)
        and upper
        and all(
            type(x) is F and x >= 0
            for x in (peak, unlocated, *upper.values(), *reference.values())
        ),
        "heat envelope",
    )
    # No compensated negative heat. The convex cost can only change slope
    # at zero or at a positive limit/reference ratio.
    points = {F()} | {upper[k] / a for k, a in reference.items() if a}

    def bound(factor):
        extra = unlocated + sum(
            max(F(), w - factor * reference[k]) for k, w in upper.items()
        )
        return peak * factor + extra * op["diagonal"], factor, extra

    return min(map(bound, points))


def reference(doc, q, v):
    """A bound for the one verified *numerical* heat RHS, including its rails."""
    report = feedback_060.answer(doc, q, v)
    c = q["conditions"]
    pitch, h = c["pitch_um"], c["h_w_m2k"]
    need(
        c["heat_model"] == "slices"
        and q["conditions"]["watts"] == {}
        and not q.get("surface")
        and not q.get("matrices"),
        "unsupported thermal operator",
    )
    native = report["native"]
    op = operator(q["board"], q["routes"], pitch, h)
    stats = v["thermal"]
    need(
        stats["nodes"] == op["nodes"]
        and stats["nonzero"] == op["nz"]
        and 0 <= binary(stats["residual_inf"]) <= F.from_float(1e-10),
        "native flux check",
    )
    peak = binary(v["max_rise_k"])
    flux, eps = residual(op, binary(stats["residual_inf"]), peak)
    high = peak + eps
    cap = binary(c["max_rise_c"])
    # A common amplitude change requires pointwise dominance of every
    # deposited cell, including trace, via and plane heat. No relationship
    # between an aggregate current ratio and a cellwise heat ratio is assumed.
    room = cap - high
    need(high > 0, "zero reference heat")
    # Example of a strictly weaker premise. Keep the same pad heat in a
    # normalized footprint basis but allow the reported Joule sum to appear
    # anywhere. A typical valid reference need not certify this larger set.
    # Downscale the basis because sheet::spread checks area to 1e-8 and
    # deposits O(pads) nonnegative binary64 contributions.
    heat = v["feedback"]["watts"]
    need(0 < len(heat) <= 2048, "branch budget")
    base = {k: binary(w) for k, w in heat.items()}
    fraction = 1 - F(11, 10**9)
    conservative = {k: w * fraction for k, w in base.items()}
    copper = binary(v["copper_w"])
    upper, factor, tail = template(op, high, base, conservative, copper)
    # Re-evaluation from the public rounded parameters is conservative too.
    upper = binary(upward(factor)) * binary(upward(high)) + binary(
        upward(tail)
    ) * binary(upward(op["diagonal"]))
    return dict(
        schema="DistributedHeat/1",
        q=report["request"],
        v=report["response"],
        board=doc["key"],
        routes=digest(q["routes"]),
        pitch_um=pitch,
        h_w_m2k=h,
        nodes=op["nodes"],
        layer_count=len(q["board"]["copper"]),
        patch_side=op["side"],
        column_k_w=upward(op["column"]),
        any_cell_k_w=upward(op["diagonal"]),
        uniform_k_w_per_cell=upward(op["uniform"]),
        reported_flux_inf_w=stats["residual_inf"],
        link_error_upper_w=upward(flux),
        solver_error_k=upward(eps),
        rise_k=float(peak),
        rise_interval_k=[downward(max(F(), peak - eps)), upward(high)],
        numerical_margin_k=downward(room),
        heat_ratio_if_same_operator=downward(cap / high),
        unlocated_extra_w=None if room < 0 else downward(room / op["diagonal"]),
        same_pads_relocated_copper=dict(
            copper_cap_w=float(copper),
            factor=upward(factor),
            remaining_w=upward(tail),
            upper_k=upward(upper),
            conclusive=upper <= cap,
            scope="Sensitivity only. Same normalized footprint powers plus an arbitrary lump with budget equal to reported copper power.",
        ),
        fitted_power_w=native["board_w"],
        outside_w=native["external_w"],
        thermal_scope="fixed_heat_vector",
        qualified=False,
        adopted=False,
        measured=False,
        scope="One solved deposited heat vector at the last iteration. No state or electrothermal contraction proof. A response ratio applies only when every cell's heat is bounded by that ratio on identical geometry and material coefficients, with no weaker convection.",
    )


def controls(doc, q, v):
    from copy import deepcopy

    before = digest([q, v])
    reference(doc, q, v)
    checks = []
    for key, value in (
        ("nodes", v["thermal"]["nodes"] - 1),
        ("nonzero", v["thermal"]["nonzero"] + 2),
        ("residual_inf", 1.01e-10),
        ("residual_inf", -1e-12),
        ("residual_inf", True),
    ):
        obj = deepcopy(v)
        obj["thermal"][key] = value
        try:
            reference(doc, q, obj)
        except (ValueError, KeyError):
            checks.append([key, value])
        else:
            raise ValueError("thermal mutation accepted")
    need(before == digest([q, v]), "escaped mutation")
    return checks


def envelope(
    doc,
    q,
    v,
    *,
    h_floor,
    unlocated_w,
    max_cell_w=None,
    pad_caps_w=None,
    pointwise_factor=None,
    allowance_k=0,
):
    """Conditional implication, not approval of the supplied heat assumptions.

    Document each power not covered by the specified pad or ratio premise
    in unlocated_w. Convection may only increase. Changing copper invalidates
    the reference. Do not use aggregate-current ratios as pointwise factors.
    """
    reference_state = reference(doc, q, v)
    c = q["conditions"]
    need(
        binary(h_floor) >= binary(c["h_w_m2k"]) and binary(allowance_k) >= 0,
        "weaker cooling or negative reserve",
    )
    need(
        (pointwise_factor is not None) != (pad_caps_w is not None),
        "choose one heat premise",
    )
    op = operator(q["board"], q["routes"], c["pitch_um"], c["h_w_m2k"])
    peak = binary(reference_state["rise_interval_k"][1])
    tail = binary(unlocated_w)
    need(tail >= 0, "negative unlocated heat")
    if pointwise_factor is not None:
        factor = binary(pointwise_factor)
        need(factor >= 0, "negative heat ratio")
        mode, cost = incremental(
            op, tail, None if max_cell_w is None else binary(max_cell_w)
        )
        hi = factor * peak + cost
        premise = "cellwise"
    else:
        need(max_cell_w is None, "pad excess needs separate cell-density evidence")
        available = {
            k: binary(w) * (1 - F(11, 10**9)) for k, w in v["feedback"]["watts"].items()
        }
        upper = {k: binary(w) for k, w in pad_caps_w.items()}
        hi, factor, tail = template(op, peak, upper, available, tail)
        mode = "any_cell"
        premise = "normalized_pads_plus_all_copper"
    # Round both the reported envelope and comparison against it outward.
    limit = binary(c["max_rise_c"]) - binary(allowance_k)
    return dict(
        scope="Conditional inequality only. Power and cooling assumptions are not approved by this calculation.",
        model=reference_state["q"],
        response=reference_state["v"],
        premise=premise,
        mode=mode,
        assumptions=dict(
            h_floor=h_floor,
            unlocated_w=unlocated_w,
            max_cell_w=max_cell_w,
            pad_caps_w=pad_caps_w,
            pointwise_factor=pointwise_factor,
            allowance_k=allowance_k,
        ),
        ratio=upward(factor),
        remaining_w=upward(tail),
        upper_k=upward(hi),
        margin_k=downward(limit - hi),
        sufficient_in_model=upward(hi) <= limit,
        qualified=False,
    )
