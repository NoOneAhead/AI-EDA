"""Cross-section diagnostics for the optional HDI face_copper path."""

from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from copy import deepcopy
from math import fsum, sqrt
import json

import numpy as np
from scipy.sparse import coo_matrix, diags
import refined_coupon_056 as coupon
from refined_coupon_056 import check
from flux_coupon_057 import raw


def straight(pitch):
    q = coupon.fixture(pitch)
    b = q["board"]
    b["parts"][1]["at"][0] = 6700
    b["line"] = 200
    for p in b["parts"]:
        p["package"]["lands"]["pad"].update(
            size=[400, 400], mask=[500, 500], paste=[400, 400]
        )
    for i, r in enumerate(q["routes"]):
        y = 2000 + i * 2000
        r["lines"] = [[[1300, y], [6700, y], 1]]
        r["vias"] = []
    q["conditions"].update(
        face_copper=True, watts={"J.1": 0.003, "J.2": 0.004, "U.1": 0.028, "U.2": 0.002}
    )
    return q


def solve_matrix(m):
    a, z, g = m["edges"]
    n = len(m["input_w"])
    off = coo_matrix((np.r_[-g, -g], (np.r_[a, z], np.r_[z, a])), shape=(n, n)).tocsc()
    m["A"] = off + diags(m["shunt"] - np.asarray(off.sum(axis=0)).ravel())


def reference(q):
    """Exact straight, stepped trace cross sections. All ends hidden in rectangular pads."""
    m = coupon.build(q)
    pads, holes = coupon.geometry(q)
    check(not holes, "straight case")
    rects = m["rects"]
    n = len(rects)
    bars = []
    for route in q["routes"]:
        (((x, y), (u, v), layer),) = route["lines"]
        r = q["board"]["line"] / 2
        check(layer == 1 and y == v and x < u, "straight trace")
        bars.append((x, y - r, u, y + r))
    bars.extend(pads.values())
    # Partition every dual cross-section at the exact rectangle edges.
    # A strip is occupied if the full centre-to-centre segment fits inside
    # the union. These unbranched traces have no isolated copper islands.
    widths = {}
    for axis, i, j, opening in coupon.links(rects, holes):
        p, r = rects[i], rects[j]
        t = 1 - axis
        u = (p[axis] + p[axis + 2]) / 2
        v = (r[axis] + r[axis + 2]) / 2
        a = max(p[t], r[t])
        b = min(p[t + 2], r[t + 2])
        cuts = sorted({a, b, *[k for part in bars for k in part[t::2] if a < k < b]})
        filled = 0
        for lo, hi in zip(cuts, cuts[1:]):
            bound = u
            for left, right in sorted(
                (part[axis], part[axis + 2])
                for part in bars
                if part[t] <= lo < hi <= part[t + 2]
            ):
                if left <= bound:
                    bound = max(right, bound)
            if bound >= v:
                filled += hi - lo
        widths[i, j] = (opening, filled, v - u)
    left, right, g = m["edges"]
    for k, (i, j) in enumerate(zip(left, right, strict=True)):
        if i // n != j // n:
            continue
        opening, filled, length = widths[i % n, j % n]
        thickness = q["board"]["copper"][i // n]
        g[k] = (
            30e-6 * opening + (390e-6 * thickness * filled if i < n else 0)
        ) / length
    solve_matrix(m)
    return m


def disk_chord(x, center, r):
    return sqrt(max(r * r - (x - center) ** 2, 0))


def upper_width(q, pads, holes, axis, x, lower, h, layer):
    """Exact available metal on a shared edge. No half-strip approximation."""
    intervals = []
    t = 1 - axis
    if layer == 1:
        intervals.extend(
            (r[t], r[t + 2]) for r in pads.values() if r[axis] <= x <= r[axis + 2]
        )
    for r in q["routes"]:
        for a, b, k in r["lines"]:
            if k != layer:
                continue
            width = disk_chord(x, min(max(x, a[axis]), b[axis]), q["board"]["line"] / 2)
            if width > 0:
                intervals.append((a[t] - width, b[t] + width))
    erased = 0.0
    for v in holes:
        y = v["at"][t]
        half = disk_chord(x, v["at"][axis], v["land"] / 2)
        if half > 0:
            intervals.append((y - half, y + half))
        half = disk_chord(x, v["at"][axis], v["finished"] / 2)
        erased += max(0, min(y + half, h) - max(y - half, lower))
    end = lower
    total = 0.0
    for a, b in sorted(intervals):
        total += max(0, min(b, h) - max(end, a))
        end = max(end, b)
    return max(total - erased, 0)


def checked_barrels(q, v, m, *, legacy=False):
    pads, holes = coupon.geometry(q)
    rects = m["rects"]
    n = len(rects)
    left, right, g = m["edges"]
    metals = []
    avail = []
    native = {(i, j): z for i, j, z in v["heat_system"]["edges"]}
    indices = list(coupon.links(rects, holes))
    count = len(indices)
    for layer, copper in enumerate(q["board"]["copper"], 1):
        for axis, i, j, opening in indices:
            a, z = rects[i], rects[j]
            length = 0.5 * (a[axis + 2] - a[axis] + z[axis + 2] - z[axis])
            t = 1 - axis
            available = upper_width(
                q,
                pads,
                holes,
                axis,
                z[axis],
                max(a[t], z[t]),
                min(a[t + 2], z[t + 2]),
                layer,
            )
            key = (i + (layer - 1) * n, j + (layer - 1) * n)
            width = (native[key] * length - 30e-6 * opening) / (390e-6 * copper)
            if not legacy:
                check(
                    -1e-7 <= width <= available + 1e-7,
                    "copper exceeds occupied cross section",
                )
            avail.append(available)
            metals.append(max(0, width))
    if legacy:
        return dict(
            faces=len(metals),
            equivalent_width_above_metal=sum(
                int(w > a + 1e-7) for w, a in zip(metals, avail, strict=True)
            ),
            excess_on_empty_face=sum(
                int(w > 1e-7 and a <= 1e-8) for w, a in zip(metals, avail, strict=True)
            ),
            max_excess_um=float(max(w - a for w, a in zip(metals, avail, strict=True))),
            scope="Equivalent excess above dielectric-only links inferred from legacy scalar series conductance. Does not imply a physical short or measure thermal error.",
        )
    report = v["refined"]["face_copper"]
    check(
        len(metals) == report["lateral_faces"] == count * len(q["board"]["copper"])
        and abs(fsum(metals) - report["copper_width_um"]) < 1e-5,
        "reported face balance",
    )
    # Rebuild vertical links, sources and boundary from clipped aperture geometry.
    # Only the lateral link values are reused in this via-network check.
    for k, (i, j) in enumerate(zip(left, right, strict=True)):
        if i // n == j // n:
            g[k] = native[i, j]
    solve_matrix(m)
    return dict(
        interfaces=len(metals),
        available_um=fsum(avail),
        retained_um=fsum(metals),
        bare_edges=sum(bool(x < 1e-8) for x in avail),
        omitted_edges=int(
            sum(a > 1e-7 and m < 1e-7 for m, a in zip(metals, avail, strict=True))
        ),
    )


def verify(exe, legacy=None):
    token = sha256(exe.read_bytes()).hexdigest()
    base = coupon.fixture(250)
    unmodified = raw(exe, base)
    zero = deepcopy(base)
    zero["conditions"]["face_copper"] = False
    check(unmodified == raw(exe, zero), "explicit default")
    if legacy:
        check(raw(legacy, base) == unmodified, "legacy path")
    full = []
    for pitch in (500, 250, 200):
        q = straight(pitch)
        value = coupon.solve(exe, q)
        check("refined" in value, str(value)[:160])
        report = value["refined"]["face_copper"]
        model = reference(q)
        exact = coupon.independent(q, model)
        full.append(coupon.compare(q, value, model, exact))
        check(
            report["source_cells"] == np.count_nonzero(model["input_w"])
            and report["qualified"] is False
            and report["disconnected_cells"] == 0,
            "straight sources",
        )
    for bad in (dict(face_copper=True, heat_model="slices"), dict(face_copper=1)):
        q = coupon.fixture(250)
        q["conditions"].update(bad)
        check("error" in coupon.solve(exe, q), "accepted invalid condition")
    q = coupon.fixture(250)
    q["conditions"]["face_copper"] = True
    value = coupon.solve(exe, q)
    check("refined" in value, str(value)[:160])
    model = coupon.build(q)
    comparison = checked_barrels(base, json.loads(unmodified), model, legacy=True)
    audit = checked_barrels(q, value, model)
    fixed = coupon.compare(q, value, model, coupon.independent(q, model))
    # A fake copper bridge on a nominally blank lateral edge must be rejected
    # before using its weight to reconstruct the independent solve.
    altered = deepcopy(value)
    edges = altered["heat_system"]["edges"]
    n = len(model["rects"])
    blank = next(r for r in edges if r[0] < n and r[1] < n and r[2] <= 30e-6)
    blank[2] += 1.0
    try:
        checked_barrels(q, altered, model)
    except ValueError as exc:
        check("cross section" in str(exc), "unexpected fault")
    else:
        raise ValueError("accepted false copper bridge")
    q["conditions"]["flux_parents"] = 24
    adaptive = coupon.solve(exe, q)
    check(
        "refined" in adaptive
        and "face_copper" in adaptive["refined"]
        and adaptive["flux_refinement"]["applied"]
        and adaptive["flux_refinement"]["selected"] == 24
        and adaptive["flux_refinement"]["baseline"]["max_rise_k"] == value["max_rise_k"]
        and adaptive["refined"]["cells"] <= 60000,
        "adaptive binding",
    )
    check(token == sha256(exe.read_bytes()).hexdigest(), "changed binary")
    return dict(
        engine=token,
        negatives=["wrong_model", "boolean_type", "unsupported_link"],
        straight=full,
        via=fixed,
        previous_stencil=comparison,
        coverage=audit,
        legacy_checked=legacy is not None,
        adaptive_nodes=adaptive["refined"]["cells"],
        qualified=False,
        measured=False,
        scope="Analytic trace links and independent SciPy electrothermal solve. Via coupon bounds lateral copper by available metal and reuses the exported lateral conductance. No board or junction qualification.",
    )


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("exe", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--legacy", type=Path)
    args = p.parse_args()
    result = verify(args.exe, args.legacy)
    args.out.write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf8")
    print(result["coverage"])
