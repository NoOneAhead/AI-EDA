"""Independent 4-layer synthetic coupon. No Rust matrix, response or geometry is
used as input to the Python solver. Fixed series current and exposed faces.
Run with python -B experiments/refined_coupon_056.py path/to/aieda.exe.
"""

import argparse
from collections import defaultdict
import hashlib
import math
import numpy as np
from scipy.integrate import quad
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import splu
import json
import subprocess
from pathlib import Path


def fixture(h=250, amps=0.025, phase=0):
    def mount(k, x):
        return dict(
            id=k,
            at=[x, 3000 + phase],
            mpn="SYNTHETIC",
            bind={"1": "V", "2": "G"},
            package=dict(
                body=[850, 2800],
                height=1250,
                court=200,
                tolerance=50,
                source={"synthetic": True},
                kind="thermal",
                sites=[
                    [
                        str(i + 1),
                        "AB"[i],
                        "source" if k == "J" else ("power", "ground")[i],
                        [0, 2000 * i - 1000],
                        "pad",
                    ]
                    for i in range(2)
                ],
                lands=dict(
                    pad=dict(
                        rect=True, mask=[520, 540], size=[420, 440], paste=[420, 440]
                    )
                ),
            ),
        )

    b = dict(
        size=[8000, 6000],
        planes={},
        process="ML23",
        line=150,
        gap=150,
        grid=125,
        ground="G",
        budget=32000,
        copper=[35] * 4,
        dielectric=[93, 230, 93],
        through_um=[390, 350, 740],
        min_finished_um=250,
        parts=[mount("J", 1300), mount("U", 6625)],
    )

    def via(x):
        return dict(
            at=[x, 2000 + phase],
            drill="through",
            tool=390,
            finished=350,
            plate=20,
            land=740,
            anti=1040,
            first=1,
            last=4,
        )

    def run(k, x, ls):
        y = (2000 if k == "V" else 4000) + phase
        lines = [[[a, y], [b, y], layer] for a, b, layer in zip(x, x[1:], ls)]
        return dict(net=k, lines=lines, vias=[via(a) for a in x[1:-1]])

    routes = [
        run("V", [1300, 2700, 5300, 6625], [1, 4, 1]),
        run("G", [1300, 6625], [1]),
    ]
    c = dict(
        ambient_c=25,
        basis="Synthetic thermal coupon",
        h_w_m2k=60,
        heat_model="refined",
        pitch_um=h,
        max_rise_c=30,
        max_drop_fraction=0.03,
        watts={"U.1": 0.028, "J.2": 0.004},
        loads=[
            dict(source=["J.1", "J.2"], sink=["U.1", "U.2"], amps=amps, voltage_v=3.3)
        ],
    )
    return dict(
        op="rail_audit",
        board=b,
        routes=routes,
        conditions=c,
        detail=True,
        matrices=True,
    )


def solve(exe, q):
    run = subprocess.run(
        [str(exe), "hdi", "-"],
        input=json.dumps(q).encode(),
        capture_output=True,
        timeout=20,
    )
    if not run.stdout:
        raise ValueError((run.returncode, run.stderr[:210]))
    return json.loads(run.stdout)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def geometry(q):
    b = q["board"]
    pads = {}
    holes = [v for r in q["routes"] for v in r["vias"]]
    for part in b["parts"]:
        x, y = part["at"]
        for k, _, _, (dx, dy), role in part["package"]["sites"]:
            w, h = part["package"]["lands"][role]["size"]
            pads[part["id"] + "." + k] = (
                x + dx - w // 2,
                y + dy - h // 2,
                x + dx + w // 2,
                y + dy + h // 2,
            )
    return pads, holes


def partition(q, pads, mode):
    # Independent partition in physical space. In the optional sensitivity
    # run also refine the copper tracks and annuli to the same local pitch.
    h = q["conditions"]["pitch_um"]
    b = q["board"]
    w, t = b["size"]
    sources = [pads[k] for k, v in q["conditions"]["watts"].items() if v]

    def touches(a, z):
        return all(a[k] < z[k + 2] and z[k] < a[k + 2] for k in (0, 1))

    extra = []
    if mode == "copper":
        extra.extend(pads.values())
    if mode in ("copper", "via", "trace"):
        for run in q["routes"]:
            for (x, y), (u, v), _ in run["lines"]:
                r = b["line"] // 2
                if mode in ("copper", "trace"):
                    extra.append((x - r, y - r, u + r, v + r))
            for via in run["vias"]:
                x, y = via["at"]
                r = via["land"] // 2
                if mode in ("copper", "via"):
                    extra.append((x - r, y - r, x + r, y + r))

    def split(x, k, local):
        a = {x, x + h}
        for pad in local:
            a.update(v for v in (pad[k], pad[k + 2]) if x < v < x + h)
        for t in range(x + 50, x + h, 50):
            if min(abs(b - t) for b in a) >= 8:
                a.add(t)
        return sorted(a)

    rects = []
    for y in range(0, t, h):
        for x in range(0, w, h):
            tile = (x, y, x + h, y + h)
            halo = (x - h, y - h, x + 2 * h, y + 2 * h)
            if not any(touches(halo, z) for z in sources) and not (
                any(touches(tile, z) for z in extra)
            ):
                rects.append(tile)
                continue
            local = [z for z in sources if touches(tile, z)]
            xx = split(x, 0, local)
            yy = split(y, 1, local)
            rects.extend(
                (a, z, c, d) for z, d in zip(yy, yy[1:]) for a, c in zip(xx, xx[1:])
            )
    return np.asarray(rects)


def disc_area(rect, x, y, r):
    """Integrate clipped chords instead of signed disk primitives."""
    a, b, c, d = rect
    low = max(a - x, -r)
    high = min(c - x, r)
    if low >= high:
        return 0.0
    cuts = set()
    for line in (b - y, d - y):
        if abs(line) < r:
            t = math.sqrt(r * r - line * line)
            cuts.update(z for z in (-t, t) if low < z < high)

    def width(s):
        section = math.sqrt(max(r * r - s * s, 0.0))
        return max(0.0, min(d - y, section) - max(b - y, -section))

    return quad(width, low, high, epsabs=2e-10, epsrel=2e-12, points=sorted(cuts))[0]


def apertures(rects, holes):
    x, y, u, v = rects.T
    full = (u - x) * (v - y)
    cuts = np.zeros((len(rects), len(holes), 2))
    for j, via in enumerate(holes):
        a, z = via["at"]
        for k, key in enumerate(("tool", "finished")):
            r = via[key] / 2
            for i in np.flatnonzero(
                (x < a + r) & (y < z + r) & (u > a - r) & (v > z - r)
            ):
                cuts[i, j, k] = disc_area(rects[i], a, z, r)
            check(abs(cuts[:, j, k].sum() - math.pi * r**2) < 1e-6, "hole integral")
    base = full - cuts[:, :, 0].sum(axis=1)
    rim = cuts[:, :, 0] - cuts[:, :, 1]
    solid = base + rim.sum(axis=1)
    active = solid > 1e-7
    return rects[active], base[active], rim[active], solid[active]


def links(rects, holes):
    # Intersect the intervals on every shared X or Y line independently
    # of tile order. Subtract the aperture chord from the common length.
    for axis in (0, 1):
        b = 1 - axis
        path = defaultdict(lambda: [[], []])
        for i, z in enumerate(rects):
            for k in (0, 1):
                path[z[axis + 2 * k]][k].append((z[b], z[2 + b], i))
        for x, (right, left) in path.items():
            left.sort()
            right.sort()
            j = 0
            for a, z, i in left:
                while j < len(right) and right[j][1] <= a:
                    j += 1
                for t in range(j, len(right)):
                    u, v, r = right[t]
                    if u >= z:
                        break
                    lo, hi = max(a, u), min(z, v)
                    length = float(hi - lo)
                    for hole in holes:
                        d2 = (hole["finished"] / 2) ** 2 - (hole["at"][axis] - x) ** 2
                        if d2 <= 0:
                            continue
                        center = hole["at"][b]
                        delta = math.sqrt(d2)
                        length -= max(
                            0.0, min(hi, center + delta) - max(lo, center - delta)
                        )
                    if length > 1e-7:
                        yield axis, i, r, length


def circular_pads(q):
    return {
        part["id"] + "." + site[0]
        for part in q["board"]["parts"]
        for site in part["package"]["sites"]
        if not part["package"]["lands"][site[-1]]["rect"]
    }


def halves(q, rects, pads, holes, layer, exact):
    b = q["board"]
    x, y, u, v = rects.T

    def points(start, size):
        a = size[:, None] * (np.arange(8) + 0.5) / 8
        if not exact:
            a = np.minimum(np.floor(a + 0.5), size[:, None] - 1)
        return start[:, None] + a

    xx = points(x, u - x)[:, None, :]
    yy = points(y, v - y)[:, :, None]
    metal = np.zeros((len(x), 8, 8), dtype=bool)
    if layer == 1:
        circles = circular_pads(q)
        for pin, (a, z, c, d) in pads.items():
            if pin in circles:
                check(c - a == d - z, "coupon expects circular land")
                metal |= (2 * xx - a - c) ** 2 + (2 * yy - z - d) ** 2 <= (c - a) ** 2
            else:
                metal |= (xx >= a) & (xx <= c) & (yy >= z) & (yy <= d)
    for run in q["routes"]:
        for (a, z), (c, d), k in run["lines"]:
            if k != layer:
                continue
            check(z == d and a < c, "coupon only supports horizontal traces")
            metal |= (xx - xx.clip(a, c)) ** 2 + (yy - z) ** 2 <= (b["line"] / 2) ** 2
    for via in holes:
        a, z = via["at"]
        d2 = (xx - a) ** 2 + (yy - z) ** 2
        metal |= d2 <= (via["land"] / 2) ** 2
        metal &= d2 > (via["finished"] / 2) ** 2
    g = 390e-6 * b["copper"][layer - 1]

    def series(dim):
        row = 1.0 / (30e-6 + g * metal.mean(axis=dim)) / 8
        return row.reshape(len(x), 2, 4).sum(axis=2)

    return np.stack((series(1), series(2)))


def electrical_overlap(rects, holes, h, nx):
    """Intersect each fine rectangle with the original electrical bins."""
    rr, cc, weights = [], [], []
    for k, (x, y, u, v) in enumerate(rects):
        for i in range(x // h, (u - 1) // h + 1):
            for j in range(y // h, (v - 1) // h + 1):
                a, b, c, d = (
                    max(i * h, x),
                    max(j * h, y),
                    min((i + 1) * h, u),
                    min((j + 1) * h, v),
                )
                solid = (c - a) * (d - b) - sum(
                    disc_area((a, b, c, d), *z["at"], z["finished"] / 2) for z in holes
                )
                check(solid >= -1e-7, "negative bin support")
                if solid > 1e-7:
                    rr.append(i + j * nx)
                    cc.append(k)
                    weights.append(solid)
    return rr, cc, weights


def build(q, mode="native"):
    pads, holes = geometry(q)
    b = q["board"]
    c = q["conditions"]
    aligned = c.get("face_copper") and "child_pitch_um" in c
    if aligned:
        import refined_056

        rectangles, _, vacant = refined_056.mesh(q, c)
        tiles = np.asarray(rectangles)
    else:
        tiles = partition(q, pads, mode)
    rects, base, rim, solid = apertures(tiles, holes)
    x, y, u, v = rects.T
    layers = len(b["copper"])
    count = len(x)
    n = count * layers
    h = c["pitch_um"]
    nx = b["size"][0] // h
    m = nx * (b["size"][1] // h)
    parent = x // h + y // h * nx
    # Conservative area-weighted projection and its transpose.
    rr = parent.tolist()
    cc = list(range(count))
    weights = solid.tolist()
    if aligned:
        rr,cc,weights = electrical_overlap(rects,holes,h,nx)
    empty = np.setdiff1d(np.arange(m), rr)
    for i in empty:
        point = np.array([(i % nx + 0.5) * h, (i // nx + 0.5) * h])
        owner = [
            j
            for j, z in enumerate(holes)
            if np.linalg.norm(point - z["at"]) < z["finished"] / 2
        ]
        check(len(owner) == 1, "erased parent")
        row = rim[:, owner[0]]
        for j in np.flatnonzero(row > 1e-7):
            rr.append(i)
            cc.append(j)
            weights.append(row[j])
    areas = coo_matrix((weights, (rr, cc)), shape=(m, count)).tocsr()
    W = diags(1 / np.asarray(areas.sum(axis=1)).ravel()) @ areas
    check(np.max(abs(W @ np.ones(count) - 1)) < 1e-11, "projection")
    sink = np.zeros(n)
    sink[:count] = sink[-count:] = solid * 1e-12 * c["h_w_m2k"]
    input_w = np.zeros(n)
    for k, watts in c["watts"].items():
        a, z, cx, cy = pads[k]
        inside = (a <= x) & (u <= cx) & (z <= y) & (v <= cy)
        full = (cx - a) * (cy - z)
        check(abs(solid[inside].sum() - full) < 1e-7, "clipped source")
        indices = np.flatnonzero(inside)
        if k in circular_pads(q):
            check(cx - a == cy - z and cx > a, "round source dimensions")
            radius = (cx - a) / 2
            full = math.pi * radius**2
            # Integrate actual chords, independently of Rust's primitives.
            fraction = np.array([
                disc_area(rects[j], a + radius, z + radius, radius) for j in indices
            ])
            check(abs(fraction.sum() - full) < 1e-7, "disc area")
        else:
            fraction = solid[inside]
        input_w[indices] += watts * fraction / full
    axes, i, j, open_um = map(np.asarray, zip(*links(rects, holes)))
    widths = (rects[:, 2:] - rects[:, :2]).T
    groups = []
    for layer, t in enumerate(b["copper"]):
        R = halves(q, rects, pads, holes, layer + 1, mode == "exact")
        side = widths[axes, i] * R[axes, i, 1] + widths[axes, j] * R[axes, j, 0]
        groups.append((i + layer * count, j + layer * count, open_um / side))
        if layer:
            dz = b["dielectric"][layer - 1]
            thick = dz + 0.5 * (t + b["copper"][layer - 1])
            g = 1e-6 * (0.3 * base / dz + 390 * rim.sum(axis=1) / thick)
            row = layer * count + np.arange(count)
            groups.append((row - count, row, g))
    aa, zz, gg = (np.concatenate(seq) for seq in zip(*groups))
    rows = np.arange(len(gg))
    C = coo_matrix(
        (np.repeat([1.0, -1.0], len(rows)), (np.tile(rows, 2), np.r_[aa, zz])),
        shape=(len(rows), n),
    ).tocsr()
    A = (C.T @ diags(gg) @ C + diags(sink)).tocsc()
    return dict(
        A=A,
        rects=rects,
        W=W,
        shunt=sink,
        input_w=input_w,
        edges=(aa, zz, gg),
        erased=vacant if aligned else len(empty),
        wall=float(rim.sum()),
        hanging=int((widths[axes, i] != widths[axes, j]).sum()),
    )


def branches(q):
    # One unbranched path per load and return. The same I traverses all
    # edges, so there is no need to reuse any exported electrical matrix.
    b = q["board"]
    c = q["conditions"]
    h = c["pitch_um"]
    w, t = b["size"]
    nx = w // h

    def cell(x, y, layer):
        return (layer - 1) * nx * (t // h) + (y // h) * nx + x // h

    for r in q["routes"]:
        for (x, y), (z, _), layer in r["lines"]:
            n = math.ceil((z - x) / h)
            bins = np.array(
                [
                    cell(int(x + (z - x) * (j + 0.5) / n + 0.5), y, layer)
                    for j in range(n)
                ]
            )
            yield 0.01724 * (z - x) / b["line"] / b["copper"][layer - 1], bins
        for v in r["vias"]:
            area = math.pi / 4 * (v["tool"] ** 2 - v["finished"] ** 2)
            for k, d in enumerate(b["dielectric"]):
                depth = d + sum(b["copper"][k : k + 2]) * 0.5
                yield (
                    0.01724 * depth / area,
                    np.array([cell(*v["at"], k + 1), cell(*v["at"], k + 2)]),
                )


def independent(q, model):
    c = q["conditions"]
    W = model["W"]
    m = W.shape[0]
    layers = len(q["board"]["copper"])
    current = c["loads"][0]["amps"]
    A = model["A"]
    rhs = model["input_w"]
    inv = splu(A, permc_spec="MMD_AT_PLUS_A")
    field = np.zeros(len(rhs))
    edges = list(branches(q))
    for iteration in range(1, c.get("max_iterations", 15) + 1):
        coarse = (W @ field.reshape(layers, -1).T).T.ravel() + c["ambient_c"]
        watts = np.zeros(m * layers)
        for cold, bins in edges:
            R = cold * (1 + 0.00393 * (coarse[bins].mean() - 20.0))
            np.add.at(watts, bins, current**2 * R / len(bins))
        heat = rhs + (W.T @ watts.reshape(layers, m).T).T.ravel()
        rise = inv.solve(heat)
        delta = np.max(abs(rise - field))
        field += c.get("damping", 0.8) * (rise - field)
        if delta < 0.01 and iteration > 1:
            break
    residual = np.max(abs(A @ rise - heat))
    balance = abs(float(rise @ model["shunt"] - heat.sum()))
    check(
        residual < 1e-10 and balance < 1e-9 and np.all(rise >= 0), "reference residual"
    )
    return dict(
        rise=rise,
        load=heat,
        iterations=iteration,
        peak=float(rise.max()),
        balance=balance,
        residual=float(residual),
        joule=float(watts.sum()),
    )


def compare(q, v, m, z):
    c = q["conditions"]
    check(
        "error" not in v
        and v["converged"]
        and v["heat_model"] == "refined"
        and v["iterations"] == z["iterations"],
        "convergence",
    )
    check(
        not any(v[k] for k in ("measured", "qualified", "mesh_qualified")),
        "unsupported promotion",
    )
    r = v["refined"]
    system = v["heat_system"]
    check(
        np.array_equal(m["rects"], r["xy_rectangles_um"])
        and r["void_xy_parents"] == m["erased"]
        and r["stride_per_layer"] == len(m["rects"]),
        "partition",
    )
    W = m["W"]
    mapping = r["parent_to_fine_xy"]
    check(len(mapping) == W.shape[0], "projection length")
    for i, row in enumerate(mapping):
        a, b = W.indptr[i : i + 2]
        expected = dict(zip(W.indices[a:b], W.data[a:b]))
        check(
            len(dict(row)) == len(row) == len(expected)
            and all(j in expected and abs(expected[j] - w) < 1e-9 for j, w in row),
            "projection",
        )

    def order(values):
        return values[np.lexsort((values[:, 0], values[:, 1]))]

    e = order(np.array(system["edges"]))
    g = order(np.stack(m["edges"]).T)
    check(e.shape == g.shape and np.array_equal(e[:, :2], g[:, :2]), "interface set")
    dg = float(np.max(abs(e[:, 2] - g[:, 2])))
    check(dg < 1e-12 and np.all(e[:, 2] > 0), "conductance")
    check(
        all(x is None for x in system["fixed"])
        and np.max(abs(m["shunt"] - system["shunt"])) < 1e-15,
        "boundary",
    )
    rise = np.array(v["rise_k"])
    check(rise.shape == z["rise"].shape and r["cells"] == len(rise), "field shape")
    dh = float(np.max(abs(z["load"] - system["rhs"])))
    check(
        dh < 1e-11
        and abs(v["copper_w"] - z["joule"]) < 1e-10
        and abs(sum(system["rhs"]) - sum(c["watts"].values()) - v["copper_w"]) < 1e-10,
        "load",
    )
    dt = float(np.max(abs(z["rise"] - rise)))
    residual = float(np.max(abs(m["A"] @ rise - z["load"])))
    balance = abs(float(m["shunt"] @ rise - z["load"].sum()))
    check(dt < 1e-5 and residual < 1e-9 and np.min(rise) >= 0.0, "temperature")
    check(abs(v["balance_w"]) < 1e-8 and balance < 1e-8, "conservation")
    i = int(np.argmax(z["rise"]))
    layer, j = divmod(i, len(m["rects"]))
    rect = m["rects"][j]
    center = (rect[:2] + rect[2:]) / 2
    check(
        i == r["hotspot_fine_index"]
        and rect.tolist() == r["hotspot_region_um"]
        and center.tolist() == r["hotspot_xy_um"]
        and v["hotspot"][:2] == [center.astype(int).tolist(), layer + 1]
        and abs(v["hotspot"][2] - c["ambient_c"] - rise[i]) < 1e-10
        and abs(v["max_rise_k"] - rise[i]) < 1e-10,
        "hotspot",
    )
    passed = (z["peak"] <= c["max_rise_c"]) and all(
        t["drop_margin_mv"] >= 0 for t in v["terminals"]
    )
    check(
        v["ok"] == passed
        and v["status"] == ("screened" if passed else "limit_exceeded"),
        "status",
    )
    return dict(
        pitch_um=c["pitch_um"],
        case_sha256=hashlib.sha256(json.dumps(q, sort_keys=True).encode()).hexdigest(),
        board=v["board"],
        status=v["status"],
        nodes=len(rise),
        edges=len(e),
        erased_xy=m["erased"],
        unequal_width_faces_xy=m["hanging"],
        wall_um2=m["wall"],
        device_w=sum(c["watts"].values()),
        joule_w=z["joule"],
        native_peak_k=v["max_rise_k"],
        scipy_peak_k=z["peak"],
        hotspot_um=center.tolist(),
        hotspot_layer=layer + 1,
        peak_error_k=abs(z["peak"] - v["max_rise_k"]),
        field_error_k=dt,
        edge_error_w_k=dg,
        source_error_w=dh,
        residual_inf_w=residual,
        balance_w=balance,
        scipy_balance_w=z["balance"],
        scipy_residual_inf_w=z["residual"],
    )


def use_round_land(probe):
    probe["board"]["parts"][-1]["package"]["lands"]["pad"].update(
        rect=False, size=[420] * 2, mask=[520] * 2, paste=[420] * 2
    )


def circular_case(exe):
    # Same request as the historical curved rejection, now a supported
    # heat source. Check the whole physical field even on a limit violation.
    q = fixture()
    use_round_land(q)
    model = build(q)
    reference = independent(q, model)
    v = solve(exe, q)
    check(v.get("refined", {}).get("round_sources") == 1, "missing disc projection")
    report = compare(q, v, model, reference)
    wrong = fixture()
    wrong["board"]["parts"][-1]["package"]["lands"]["pad"].update(
        size=[420] * 2, mask=[520] * 2, paste=[420] * 2
    )
    # The enclosing square has the same partition and total source power.
    # Replacing just the source map must still be detected by the field audit.
    diff = build(wrong)["input_w"] - model["input_w"]
    v["heat_system"]["rhs"] = (np.asarray(v["heat_system"]["rhs"]) + diff).tolist()
    try:
        compare(q, v, model, reference)
    except ValueError as exc:
        check(str(exc) == "load", "wrong disc rejection")
    else:
        raise ValueError("accepted enclosing square as disc heat source")
    return dict(report, rejected_square=True)


def reject_controls(exe, q, v, m, z, *, round_lands=False):
    rejected = {}
    for name, want, place, value in [
        ("zero", "no active rectangular sources", "watts", {"U.1": 0}),
        ("negative", "invalid land or power", "watts", {"U.1": -0.01}),
        ("unresolved", "unresolved land boundary", None, None),
        ("surface", "fine grid observer", "surface", {}),
        (("curved_face", "circular heat lands require slice conduction", "pad", True)
         if round_lands else ("curved", "simple top rectangular lands", "pad", None)),
        ("unconverged", "not_converged", "max_iterations", 1),
    ]:
        probe = fixture(250, phase=25 if not place else 0)
        if place == "surface":
            probe[place] = value
        elif place == "pad":
            use_round_land(probe)
            if value:
                probe["conditions"]["face_copper"] = True
        elif place:
            probe["conditions"][place] = value
        out = solve(exe, probe)
        actual = out.get("error", out["status"])
        check(want in actual and not out.get("ok"), "native negative " + name)
        rejected[name] = actual
    system = v["heat_system"]
    mesh = v["refined"]
    vert = max(
        (
            k
            for k, row in enumerate(system["edges"])
            if row[1] - row[0] == len(m["rects"])
        ),
        key=lambda k: system["edges"][k][2],
    )
    for name, container, key, replacement, want in [
        ("shift", mesh["xy_rectangles_um"][0], 0, 1, "partition"),
        ("wrong_parent", mesh["parent_to_fine_xy"][0][0], 1, 0.95, "projection"),
        (
            "double_wall",
            system["edges"][vert],
            2,
            system["edges"][vert][2] * 2,
            "conductance",
        ),
        ("missing_interface", system["edges"], 0, system["edges"][1], "interface set"),
        ("wrong_heat", system["rhs"], 0, 0.01, "load"),
        ("single_face_loss", system["shunt"], 0, 0.0, "boundary"),
        ("hidden_peak", mesh, "hotspot_fine_index", 0, "hotspot"),
        ("field_spike", v["rise_k"], 0, 150.0, "temperature"),
        ("promotion", v, "mesh_qualified", True, "unsupported promotion"),
        ("status_flip", v, "ok", not v["ok"], "status"),
    ]:
        prior = container[key]
        container[key] = replacement
        try:
            compare(q, v, m, z)
        except ValueError as exc:
            if str(exc) != want:
                raise
            rejected[name] = str(exc)
        else:
            raise ValueError("accepted mutation " + name)
        finally:
            container[key] = prior
    return rejected


def sweep(exe, sensitivity=False, *, round_lands=False):
    cases = []
    rejects = {}
    variants = {}
    for h in (100, 125, 200, 250, 500):
        q = fixture(h)
        m = build(q)
        z = independent(q, m)
        v = solve(exe, q)
        cases.append(compare(q, v, m, z))
        if h == 250:
            rejects = reject_controls(exe, q, v, m, z, round_lands=round_lands)
        del m, z, v
        if sensitivity:
            variants[str(h)] = {}
            for mode in ("via", "trace", "copper"):
                model = build(q, mode)
                result = independent(q, model)
                variants[str(h)][mode] = dict(
                    nodes=len(result["rise"]),
                    peak_k=result["peak"],
                    balance_w=result["balance"],
                )
                del result, model
    return dict(
        executable_sha256=hashlib.sha256(Path(exe).read_bytes()).hexdigest(),
        cases=cases,
        rejected=rejects,
        **(dict(circular=circular_case(exe)) if round_lands else {}),
        sensitivity=variants,
        range_k=float(np.ptp([r["native_peak_k"] for r in cases])),
        scope="Synthetic four-layer series coupon, turn-by-turn TCR, no plane. Agreement with the declared model only. Mesh sensitivity is not a hardware or signoff result.",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("exe", type=Path)
    ap.add_argument("--sensitivity", action="store_true")
    ap.add_argument("--round-lands", action="store_true")
    args = ap.parse_args()
    print(json.dumps(sweep(args.exe, args.sensitivity, round_lands=args.round_lands), indent=2))
