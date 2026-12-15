"""Portable CPU-only variational bound and Pierce sensitivity on reduced data."""

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from itertools import product
import json
from math import sqrt, tau
import platform
from pathlib import Path
import time


def require(check, msg):
    if not check:
        raise ValueError(msg)


def check(d):
    require(d["schema"] == "D-clock/1" and len(d["features"]) == 2, "schema")
    for item in d["features"]:
        require(
            min(
                item[k]
                for k in (
                    "count",
                    "sum_area_mm2",
                    "sum_perimeter_mm",
                    "clearance_um",
                    "rim_um",
                )
            )
            > 0,
            "features",
        )
        # A tangent circle removes zero area. It is not a registration margin.
        require(item["l2_void_clearance_um"] >= 0, "missing reference under electrode")
    require(
        min(
            d[k]
            for k in (
                "pair_gap_um",
                "face_um",
                "face_er",
                "copper_um",
                "frequency_hz",
                "max_esr_ohm",
                "gm_ma_v",
                "anchor_pf",
            )
        )
        > 0,
        "positive inputs",
    )
    require(
        len(d["plate_delta_pf"]) == 2
        and len(d["cap_endpoints_pf"]) == 2
        and min(d["cap_endpoints_pf"]) > 0,
        "capacitance",
    )


def bound(d, resolution, er, mask_um):
    # Fields are arbitrary admissible trial fields. A nonoptimal trial still
    # gives an upper bound. Distance support tubes are disjoint in 3D.
    c = d["features"]
    count = sum(v["count"] for v in c)
    area = sum(v["sum_area_mm2"] for v in c)
    perim = sum(v["sum_perimeter_mm"] for v in c)
    limit = min(d["pair_gap_um"] / 2, min(v["clearance_um"] for v in c)) * 0.001
    h = d["face_um"] * 0.001
    thickness = d["copper_um"] * 0.001
    top = mask_um * 0.001
    # Units pF/mm, mm. 8.855e-3 rounds epsilon_0 upward.
    eps = 0.008855
    bottom = d["face_er"]
    winner = None
    tested = 0
    for i, j in product(range(1, resolution + 1), range(resolution + 1)):
        width = limit * i / resolution
        p = 1 + 1.5 * j / resolution
        tail = perim * width / (2 * p + 1) + tau * count * width**2 / (
            (2 * p + 1) * (2 * p + 2)
        )
        gradient = (
            p * p * (perim / width / (2 * p - 1) + tau * count / ((2 * p - 1) * 2 * p))
        )
        # Common-mode lower bound cancels the vertical energy inside the
        # exact union of the electrodes. Upper-bound only the exterior tail.
        lower = (tail / h + gradient * h / 3) * bottom
        edge = gradient * thickness * er
        for k in range(resolution + 1):
            q = 1 + 2 * k / resolution

            def upper(height):
                # g=(1-z/H)^q. Integrate g² and (g')² exactly in air
                # and the upper mask slab, all distances in mm.
                a = max(0, 1 - top / height)
                m = height * (er - (er - 1) * a ** (2 * q + 1)) / (2 * q + 1)
                n = q * q * (er - (er - 1) * a ** (2 * q - 1)) / (height * (2 * q - 1))
                return gradient * m + (area + tail) * n

            lo, hi = 0.02, 3.0
            for _ in range(16):
                x = (2 * lo + hi) / 3
                y = (lo + 2 * hi) / 3
                if upper(x) < upper(y):
                    hi = y
                else:
                    lo = x
            H = (lo + hi) / 2
            air = upper(H)
            pf = (lower + edge + air) * eps / 4
            tested += 1
            point = (pf, width, p, H, q, lower, edge, air)
            if winner is None or point[0] < winner[0]:
                winner = point
    pf, width, p, H, q, lower, edge, air = winner
    require(width <= limit + 1e-12 and p >= 1 and q >= 1 and pf > 0, "invalid trial")
    return dict(
        grid=resolution,
        trials=tested,
        upper_pf=pf,
        radius_mm=width,
        p=p,
        height_mm=H,
        q=q,
        components_pf=[v * eps / 4 for v in (lower, edge, air)],
    )


def frequency(d):
    x = d["plate_delta_pf"]
    base, h = d["cap_endpoints_pf"]

    def total(c):
        return d["anchor_pf"] + 1 / (1 / (c + x[0]) + 1 / (c + x[1]))

    a, b = total(base), total(h)
    f = d["frequency_hz"]
    tol = d["rated_positive_ppm"] * 1e-6
    rated = 18.0
    u = tau * f * (1 + tol) * d["max_esr_ohm"] * (max(rated, b) + 7) * 1e-12
    require(0 <= u < 0.5, "resonance branch")
    e = 0.5 / sqrt(1 - 4 * u * u)
    return [
        f * (1 - tol) * min(1, (rated / b) ** e),
        f * (1 + tol) * max(1, (rated / a) ** e),
    ]


def ratios(d, mutual):
    # k is allocated to the pin-to-pin branch within the assumed anchor.
    # Keep total load unchanged. These are stress grid points, not extrema
    # over all possible continuous active-device parameters.
    anchor = d["anchor_pf"]
    require(0 <= mutual <= anchor, "mutual allocation")
    c = d["cap_endpoints_pf"]
    caps = (c[0], sum(c) / 2, c[1])
    f = frequency(d)
    gm = d["gm_ma_v"] * 0.001
    loss = d["max_esr_ohm"] + d["t0_copper_ohm"]
    worst = None
    error = 0
    n = 0
    for ca, cb, c0, fr, rf in product(
        caps, caps, [0.0, 3.5, 7.0], (f[0], sum(f) / 2, f[1]), (None, 200000.0)
    ):
        a, b = ca + d["plate_delta_pf"][0], cb + d["plate_delta_pf"][1]
        rest = anchor + a * b / (a + b) - mutual
        add = rest - (a + b) * 0.5 + sqrt(rest**2 + ((a - b) * 0.5) ** 2)
        A = (a + add) * 1e-12
        B = (b + add) * 1e-12
        w = tau * fr
        y = complex(1 / rf if rf else 0, w * (c0 + mutual) * 1e-12)
        z = complex(-gm / (w * w * A * B), -(1 / A + 1 / B) / w)
        z = z / (1 + z * y)
        aa, bb, cc, dd = 1j * w * A + y, -y, gm - y, 1j * w * B + y
        det = aa * dd - bb * cc
        direct = (aa + bb + cc + dd) / det
        error = max(error, abs(z - direct) / abs(z))
        ratio = -z.real / loss
        if worst is None or ratio < worst[0]:
            worst = (ratio, ca, cb, c0, fr, rf)
        n += 1
    require(error < 1e-10, "complex two-node check")
    return dict(
        mutual_pf=mutual,
        points=n,
        ratio_min=worst[0],
        worst=list(worst[1:]),
        max_relative_error=error,
    )


def case(job):
    d, levels, er, t = job
    trace = [bound(d, k, er, t) for k in levels]
    for a, b in zip(trace, trace[1:]):
        require(b["upper_pf"] <= a["upper_pf"] + 1e-10, "nested trials")
    pf = trace[-1]["upper_pf"]
    return dict(
        mask_er=er,
        cover_um=t,
        levels=trace,
        if_all_board=ratios(d, min(pf, d["anchor_pf"])),
    )


def sanity(d):
    rejected = []
    import copy

    for key, val in (
        ("l2_void_clearance_um", -0.01),
        ("clearance_um", 0.0),
        ("count", 0),
    ):
        m = copy.deepcopy(d)
        m["features"][0][key] = val
        try:
            check(m)
        except ValueError:
            rejected.append(key)
        else:
            raise AssertionError(key)
    try:
        ratios(d, d["anchor_pf"] + 0.01)
    except ValueError:
        rejected.append("overflow")
    else:
        raise AssertionError("allocation")
    return rejected


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--levels", default="4,8,16,32")
    a = p.parse_args()
    raw = a.input.read_bytes()
    d = json.loads(raw)
    check(d)
    levels = list(map(int, a.levels.split(",")))
    require(
        1 <= a.workers <= 8
        and levels
        and all(2 <= n <= 64 for n in levels)
        and all(j == i * 2 for i, j in zip(levels, levels[1:])),
        "limits",
    )
    scenarios = [
        (1.0, 0.0),
        (3.5, 20.0),
        (4.45, 20.0),
        (4.45, 40.0),
        (5.0, 60.0),
        (4.45, 3000.0),
        (5.0, 3000.0),
    ]
    jobs = [(d, levels, er, t) for er, t in scenarios]
    t0 = time.perf_counter()
    if a.workers == 1:
        rows = list(map(case, jobs))
    else:
        with ProcessPoolExecutor(max_workers=a.workers) as pool:
            rows = list(pool.map(case, jobs))
    # Scan total mutual allocation independently of the geometry upper bounds.
    sampled = [ratios(d, d["anchor_pf"] * i / 200) for i in range(201)]
    jumps = []
    for s, t in zip(sampled, sampled[1:]):
        if (s["ratio_min"] > 5) == (t["ratio_min"] > 5):
            continue
        start = s["mutual_pf"]
        end = t["mutual_pf"]
        for _ in range(28):
            mid = (start + end) / 2
            if (ratios(d, mid)["ratio_min"] > 5) == (s["ratio_min"] > 5):
                start = mid
            else:
                end = mid
        jumps.append([start, end])
    summary = dict(
        input_sha256=sha256(raw).hexdigest(),
        script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        revision=d["revision"],
        route_sha256=d["routes_sha256"],
        machine=platform.machine(),
        python=platform.python_version(),
        workers=a.workers,
        elapsed_s=time.perf_counter() - t0,
        trials=sum(z["trials"] for v in rows for z in v["levels"]),
        height_tolerance_note="Upper cover 3000 um stands for homogeneous material over the full trial domain.",
        cases=rows,
        negative_resistance_scan=sampled,
        ratio_five_crossings_pf=jumps,
        rejected=sanity(d),
        guaranteed=False,
        measured=False,
        scope=[
            "Bare-board Maxwell mutual capacitance only. Ideal printed copper, no packages, finished-process offsets, nearby metal or probes.",
            "Nominal face dielectric homogeneous, assumed mask, other conductors grounded. The trial radius is at most half the two-clock separation.",
            "One L2 void tangency is allowed only for the zero-offset drawn geometry. No registration tolerance implied.",
            "The board-only upper bound does not cover silicon, assembly and can coupling.",
            "Fixed gm, feedback, lumped stray and discrete sensitivity samples. No real startup or drive proof.",
        ],
    )
    with a.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(summary, f, indent=2, allow_nan=False)
        f.write("\n")
    print(
        summary["machine"],
        summary["elapsed_s"],
        summary["trials"],
        [round(v["levels"][-1]["upper_pf"], 6) for v in rows],
        jumps,
    )


if __name__ == "__main__":
    main()
