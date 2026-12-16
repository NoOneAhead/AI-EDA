"""Independent cold-snapshot checks for polygonal P1 rail contacts and direction."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil, fsum, isclose, isfinite, pi, sin, sqrt
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

import rail_sign_058 as sign
import rail_topology_058 as topology
from sheet_review.components import model
from sheet_review.plane import need, planes
from sheet_review.port_bound import ordered

RHO = 0.01724 * (1 + 0.00393 * 55)


def conductors(src, net, g):
    """Bind barrel nodes by unmerged route order. Match remaining geometry
    by pinned, edge-labelled adjacency, independently of mesh vertex labels.
    """
    pins, arcs = model(src, net)
    graph = g["conductance_s"]
    n = g["nodes"]
    need(
        type(n) is int
        and 2 <= n <= 250000
        and len(graph) == g["edges"] <= 1200000
        and len(arcs) <= len(graph),
        "graph size",
    )
    need(
        all(
            type(i) is int
            and type(j) is int
            and 0 <= i < n
            and 0 <= j < n
            and i != j
            and type(y) in (float, int)
            and 0 < y < 1e15
            and isfinite(y)
            for i, j, y in graph
        ),
        "edge domain",
    )
    trunk, sheet = graph[: len(arcs)], graph[len(arcs) :]
    need(
        g["plane"] is not None and g["plane"]["links"] == len(sheet)
        if sheet
        else g["plane"] is None,
        "plane partition",
    )
    need(
        set(g["ports"]) == set(pins) == set(src["schematic"]["nets"][net])
        and all(type(i) is int and 0 <= i < n for i in g["ports"].values())
        and len(pins) == len(set(g["ports"].values())) == len(set(pins.values())),
        "port set",
    )
    # Two vertex colourings start with the same equipment anchors.
    mapping = {pins[k]: g["ports"][k] for k in pins}
    for (a, b, r), (i, j, y) in zip(arcs, trunk, strict=True):
        if a[0] != b[0]:
            need(
                mapping.setdefault(a, i) == i and mapping.setdefault(b, j) == j,
                "barrel sequence",
            )
    need(len(mapping) == len(set(mapping.values())), "aliased hardware")

    def adj(edges):
        d = defaultdict(list)
        for a, b, c in edges:
            w = float(f"{c:.10g}")
            d[a].append((w, b))
            d[b].append((w, a))
        return d

    full = [(a, b, 1 / (r * RHO)) for a, b, r in arcs]
    A = adj(full)
    B = adj(trunk)
    need(
        len(A) == len(B) and set(mapping) <= set(A) and set(mapping.values()) <= set(B),
        "metal node count",
    )
    rev = {v: k for k, v in mapping.items()}
    left = {k: mapping.get(k, -1) for k in A}
    right = {k: k if k in rev else -1 for k in B}
    for _ in range(len(A) + 1):
        palette = {}

        def refine(h, col):
            new = {}
            for a, nb in h.items():
                sig = (col[a], tuple(sorted((w, col[b]) for w, b in nb)))
                new[a] = palette.setdefault(sig, len(palette))
            return new

        u = refine(A, left)
        v = refine(B, right)
        need(
            Counter(u.values()) == Counter(v.values()),
            "inconsistent terminal or conductance",
        )
        if len(palette) == len(u):
            keys = {colour: k for k, colour in v.items()}
            pair = {k: keys[colour] for k, colour in u.items()}
            break
        need(len(palette) > len(set(left.values())), "ambiguous metal topology")
        left, right = u, v
    else:
        raise ValueError("metal matching budget")
    need(all(pair[k] == j for k, j in mapping.items()), "terminal orientation")
    expected = sorted(
        (min(pair[a], pair[b]), max(pair[a], pair[b]), y) for a, b, y in full
    )
    actual = sorted((min(a, b), max(a, b), y) for a, b, y in trunk)
    need(
        all(
            (a, b) == (i, j) and isclose(t, z, rel_tol=1e-11, abs_tol=0.0)
            for (a, b, t), (i, j, z) in zip(expected, actual, strict=True)
        ),
        "metal conductance",
    )
    # Complete coverage, including unlabelled mesh nodes.
    need({x for a, b, y in graph for x in (a, b)} == set(range(n)), "missing node")
    return (
        pair,
        sheet,
        dict(
            metal_nodes=len(A),
            metal_edges=len(full),
            terminal_count=len(pins),
            relative_difference=max(
                abs(t / z - 1)
                for (_, _, t), (_, _, z) in zip(expected, actual, strict=True)
            ),
            port_sha256=sign.digest(sorted(pins.items())),
        ),
    )


def mesh(meta, layer, area, pair, sheet, pitch, refine):
    need(
        meta["tap_model"] == "polygonal_p1"
        and meta["layer"] == layer
        and meta.get("coaxial_merges", 0) == 0,
        "unsupported plane or stacked contact",
    )
    points = list(area.contacts)
    holes = list(area.cuts) + points
    n = meta["segments"]
    expected = max(16, ceil(pi * max(d for x, y, d in holes) * refine / pitch))
    need(
        type(n) is int
        and n == (expected + 7) // 8 * 8 <= 128
        and meta["bonded"] == len(points) >= 2,
        "rim discretization",
    )
    need(len(set((x, y) for x, y, d in holes)) == len(holes), "coaxial unsupported")
    radius = sqrt((2 * pi / n) / sin(2 * pi / n)) / 2
    frame = area.edge
    width, height = (i - 2 * frame for i in area.size)
    for k, (x, y, d) in enumerate(holes):
        r = d * radius
        need(
            d > 0
            and min(x - frame, y - frame, width + frame - x, height + frame - y) > r,
            "rim outside",
        )
        need(
            all(
                (x - X) ** 2 + (y - Y) ** 2 > ((d + D) * radius) ** 2
                for X, Y, D in holes[:k]
            ),
            "rim overlap",
        )
    exact = width * height - fsum(pi * d * d / 4 for x, y, d in holes)
    area_sum = meta["area_um2"]
    error = meta["area_error_um2"]
    need(
        exact > 0
        and abs(area_sum - exact) <= 1e-9 * exact
        and abs((area_sum - error) - exact) <= 1e-12 * exact,
        "plane area",
    )
    V = meta["vertices"]
    T = meta["triangles"]
    H = len(holes)
    discarded = meta["negligible_links"]
    need(
        all(type(i) is int and i >= 0 for i in (V, T, discarded))
        and T > 0
        and V <= 180000
        and 0 <= meta["omitted_squares_inverse"] <= discarded * 1e-10,
        "mesh counts",
    )
    boundary = H * n + 2 * (ceil(width / pitch) + ceil(height / pitch))
    E = V + T + H - 1
    need(
        2 * E == 3 * T + boundary and E == len(sheet) + discarded + n * len(points),
        "Euler balance",
    )
    if "requested_pitch_um" in meta:
        need(
            all(k in meta for k in ("minimum_edge_um", "coaxial_merges"))
            and "minimum_pitch_um" not in meta
            and meta["requested_pitch_um"] == pitch / refine
            and 0
            < meta["minimum_edge_um"]
            <= (1 + 1e-12) * min(2 * radius * d * sin(pi / n) for x, y, d in holes),
            "minimum edge",
        )
        order = sorted(points)
    else:
        need(
            meta["minimum_pitch_um"] == pitch / refine
            and "minimum_edge_um" not in meta
            and "coaxial_merges" not in meta,
            "legacy requested pitch",
        )
        order = points
    taps = {(x, y, d): pair[(layer, x, y)] for x, y, d in points}
    boundary_nodes = set(taps.values())
    sheet_nodes = {k for i, j, w in sheet for k in (i, j)}
    need(
        len(boundary_nodes) == len(points)
        and sheet_nodes & set(pair.values()) == boundary_nodes
        and len(sheet_nodes) == V - (n - 1) * len(points),
        "foreign or missing contact",
    )
    fan = defaultdict(Counter)
    stream = []
    for a, b, w in sheet:
        need(
            a not in boundary_nodes or b not in boundary_nodes,
            "direct rim coupling unsupported",
        )
        if a in boundary_nodes:
            fan[a][b] += 1
            if not stream or stream[-1] != a:
                stream.append(a)
        if b in boundary_nodes:
            fan[b][a] += 1
    need(stream == [taps[k] for k in order], "contact ordering")
    need(
        all(sum(row.values()) - len(row) == n for row in fan.values()),
        "unresolved rim fan",
    )
    return [taps[k] for k in points], dict(
        segments=n,
        taps=len(taps),
        cuts=len(area.cuts),
        layer=layer,
        contact_sha256=sign.digest(points),
        planes_nodes=len(sheet_nodes),
        triangles=T,
        nonplanar_intersections=len(boundary_nodes),
        edge_minimum_um=meta.get("minimum_edge_um"),
        requested_pitch_um=pitch / refine,
        absolute_area_drift_um2=abs(area_sum - exact),
        ignored_squares_inverse=meta["omitted_squares_inverse"],
    )


def resistance(edges, taps, thickness):
    # Isolate the sheet from strip shunts. Contact ordering comes from
    # actual barrel geometry, never from the order of exported mesh labels.
    interior = sorted({p for i, j, y in edges for p in (i, j)} - set(taps))
    where = {p: k for k, p in enumerate(taps + interior)}
    n = len(where)
    m = len(taps) - 1
    need(1 <= m <= 127 and n <= 180000, "probe budget")
    a, b, w = np.asarray([(where[i], where[j], y) for i, j, y in edges]).T
    a = a.astype(int)
    b = b.astype(int)
    L = coo_matrix(
        (np.r_[w, w, -w, -w], (np.r_[a, b, a, b], np.r_[a, b, b, a])), shape=(n, n)
    ).tocsc()
    lu = splu(L[1:, 1:], permc_spec="MMD_AT_PLUS_A")
    z = np.zeros((m, m))
    err = 0.0
    rhs = np.zeros(n)
    for i in range(m):
        rhs[0] = -1
        rhs[i + 1] = 1
        v = np.r_[0.0, lu.solve(rhs[1:])]
        current = w * (v[a] - v[b])
        residual = np.bincount(a, current, n) - np.bincount(b, current, n) - rhs
        err = max(err, float(np.max(abs(residual))))
        z[:, i] = v[1 : m + 1]
        rhs[i + 1] = 0
    z *= thickness / RHO
    need(
        np.all(np.isfinite(z)) and err < 1e-7 and np.max(abs(z - z.T)) < 1e-8,
        "sheet solve or reciprocity",
    )
    return (z + z.T) * 0.5, err


def distances(z):
    r = np.pad(z, ((1, 0), (1, 0)))
    return np.diag(r)[None, :] + np.diag(r)[:, None] - 2 * r


def profiles(z, ref):
    lo, hi = (np.array(ref[k]["z"]) for k in ["lo", "hi"])
    ordered(lo, hi)
    need(z.shape == lo.shape, "sheet origin")
    D = distances(z)
    A = distances(lo)
    B = distances(hi)
    # Unlabelled resistance profiles are invariant to any reordering of
    # other contacts. Use the wider own error versus the best possible
    # competitor, for this diagnostic alone.
    U, L, H = map(np.sort, (D, A, B))
    cost = np.maximum(abs(U - L), abs(U - H)).max(axis=1)
    competitors = np.maximum(
        L[None, :, :] - U[:, None, :], U[:, None, :] - H[None, :, :]
    ).max(axis=2)
    np.fill_diagonal(competitors, np.inf)
    gap = competitors.min(axis=1) - cost
    upper = np.maximum(abs(D - A), abs(D - B)).max()
    return dict(
        pairs=len(z) * (len(z) + 1) // 2,
        separated=int(np.count_nonzero(gap > 0)),
        count=len(gap),
        min_profile_gap_squares=float(min(gap)),
        max_pair_difference_squares=float(upper),
    )


def directions(src, p, graphs):
    current, _ = sign.preload(src, p)
    ground, pins = topology.returns(src, p)
    v, proofs = sign.finite_graph(p, graphs[p["net"]])
    g, gproofs = sign.finite_graph(ground, graphs[ground["net"]])
    signed = sign.evaluate(p, current, v)
    cuts = topology.native(graphs[p["net"]], p)
    reference = topology.strip(src, p)
    for k, cut in cuts.items():
        a, b = cut["proof"], reference[k]["proof"]
        need(
            cut["status"] == reference[k]["status"] == "ONE_BOUNDARY"
            and a["downstream"] == b["downstream"]
            and a["isolated"] == b["isolated"] == signed[k]["exact_zero"]
            and signed[k]["status"] == "NONNEGATIVE"
            and proofs[k]["cut"]
            and proofs[k]["forced_zeros"] == a["isolated"]
            and all(
                signed[k]["coefficients_uv_per_ma"][x][1] >= a["trunk_min_uv_per_ma"]
                for x in a["downstream"]
            ),
            "positive side or articulation changed",
        )
    return dict(
        cuts=cuts,
        bounds=signed,
        source=p["source"],
        high=p["high"],
        low=p["low"],
        ground_reference=ground["source"],
        kcl_positive=proofs,
        kcl_ground=gproofs,
        ground=topology.local(signed, g, pins, p, current),
    )


def inspect(src, reference, request, y, anchor):
    p = sign.subject(src)
    pitch = request["pitch_um"]
    refine = request["plane_refinement"]
    need(
        request["op"] == "rail_envelope"
        and request["polar_sheet"] is True
        and y["polar_sheet"] is True
        and request["board"] == src["board"]
        and request["routes"] == src["routes"]
        and request["domains"] == src["supply_audit"]["domains"]
        and request["matrices"] is True
        and request["detail"] is True
        and y["board"] == src["key"]
        and y["ok"] is True
        and y["qualified"] is False
        and y["measured"] is False
        and not y.get("contact_retries")
        and not y.get("circular_land")
        and not request.get("circular_land")
        and request["copper_c"] == y["copper_c"] == 75
        and type(refine) is int
        and refine > 0
        and type(pitch) is int
        and pitch > 0
        and refine == y["plane_refinement"]
        and pitch == y["pitch_um"] == anchor["pitch"],
        "request or rail origin",
    )
    expected = {d["net"] for d in request["domains"]} | {src["board"]["ground"]}
    graphs = y["conductors"]
    need(set(graphs) == expected == set(anchor["met"]), "conductor coverage")
    sheets = {n: (layer, s) for layer, n, s in planes(src["board"], src["routes"])}
    need(
        len(sheets) == len(src["board"]["planes"])
        and set(sheets) == set(reference)
        and set(sheets) <= expected,
        "plane coverage",
    )
    result = {}
    variants = set()
    for net, g in graphs.items():
        need(
            anchor["met"][net] == [g["nodes"], g["residual_a"], g["plane"]]
            and 0 <= g["residual_a"] < 1e-7,
            "archived diagnostics",
        )
        pair, edges, row = conductors(src, net, g)
        need(bool(edges) == (net in sheets), "missing or extra sheet")
        if edges:
            plane = g["plane"]
            variants.add("merged" if "requested_pitch_um" in plane else "legacy")
            layer, area = sheets[net]
            taps, m = mesh(plane, layer, area, pair, edges, pitch, refine)
            z, err = resistance(edges, taps, src["board"]["copper"][layer - 1])
            diag = profiles(z, reference[net])
            need(diag["count"] == diag["separated"], "contact location ambiguous")
            row.update(sheet=m, profiles=diag, kcl_peak_a=err)
        result[net] = row
    [kind] = variants
    return dict(
        pitch=pitch,
        format=kind,
        refine=refine,
        answer=anchor["sha"],
        request_semantics=sign.digest(request),
        nets=result,
        **directions(src, p, graphs),
    )


def snapshot_request(folder, anchor, baseline):
    expected = baseline.copy()
    expected.pop("contact_refine_max", None)
    expected["polar_sheet"] = True
    path = folder / "request.json"
    raw = path.read_bytes()
    if "request_sha256" in anchor:
        need(sha256(raw).hexdigest() == anchor["request_sha256"], "request digest")
    q = json.loads(raw, object_pairs_hook=sign.unique)
    need(sign.digest(expected) == sign.digest(q), "request semantics")
    return q


def verify(project, folder, continuum, sheets, expected_sha256, study_sha256):
    c = sign.read(continuum, expected_sha256)
    study = sign.read(folder / "study.json", study_sha256)
    src = sign.read(project / "cold/initial/package/source.json", c["source"])
    receipt = sign.read(
        project / "cold/initial/package/receipt.json", c["package_sha256"]
    )
    loads = sign.read(project / "loads.json", c["loads_sha256"])
    need(
        c["source"] == receipt["entries"]["source.json"] == loads["source_sha256"]
        and receipt["revision"] == c["revision"]
        and src["key"] == receipt["board"] == loads["board"]
        and c["layers"] == src["board"]["planes"]
        and c["qualified"] is False
        and receipt["qualified"] is False,
        "source lineage",
    )
    n = max(map(int, c["refinements"]))
    stage = c["refinements"][str(n)]
    sheet = sign.certified(
        sheets / f"mesh-{n}.json", stage["matrix_artifact"], c["source"], n
    )
    [engine] = {a["engine"] for a in study}
    need(
        len(engine) == 64
        and len(bytes.fromhex(engine)) == 32
        and len(study) >= 2
        and len(study) == len({r["pitch"] for r in study})
        and {r["pitch"] for r in study} == {r["grid_um"] for r in loads["dc"]},
        "snapshot grid set",
    )
    rows = []
    for a in sorted(study, key=lambda r: -r["pitch"]):
        pitch = a["pitch"]
        [dc] = [q for q in loads["dc"] if q["grid_um"] == pitch]
        old = sign.read(project / str(pitch) / "request.json", dc["request_sha256"])
        work = folder / str(pitch)
        q = snapshot_request(work, a, old)
        y = sign.read(work / "answer.json", a["sha"])
        rows.append(inspect(src, sheet["planes"], q, y, a))
        del y
    [kind] = {row["format"] for row in rows}
    nets = rows[0]["nets"]
    for row in rows[1:]:
        for net, r in row["nets"].items():
            previous = nets[net]
            need(
                all(
                    previous[k] == r[k]
                    for k in (
                        "metal_nodes",
                        "metal_edges",
                        "terminal_count",
                        "port_sha256",
                    )
                )
                and (
                    "sheet" not in r
                    or previous["sheet"]["contact_sha256"]
                    == r["sheet"]["contact_sha256"]
                ),
                "inter-grid terminals",
            )
    return dict(
        schema="PolarPorts/1",
        board=src["key"],
        source=c["source"],
        continuum=expected_sha256,
        study=study_sha256,
        engine=engine,
        reference_segments=n,
        reference=stage["matrix_artifact"],
        format=kind,
        rows=rows,
        summary=sign.summary(rows),
        measured=False,
        qualified=False,
        adopted=False,
        scope="Offline graph and signed DC audit on through-barrel geometry. Contact resistance profiles are floating-point location diagnostics against a circular-sheet reference. No hidden coordinates, omitted weights, polygonal error bound, temperature sweep, working current or hardware certification inferred.",
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "folder", "continuum", "sheets"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--expect-sha256", required=True)
    cli.add_argument("--study-sha256", required=True)
    args = cli.parse_args()
    result = verify(
        args.project,
        args.folder,
        args.continuum,
        args.sheets,
        args.expect_sha256,
        args.study_sha256,
    )
    print(json.dumps(result, sort_keys=True, allow_nan=False, indent=2))
