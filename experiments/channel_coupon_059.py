"""Small CPU-only synthetic controls for channel_parents and rebuild_channels."""

import argparse
import math
from pathlib import Path
from copy import deepcopy
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from common_024 import save, sha
from refined_coupon_056 import solve, fixture
from channel_gate_059 import compare, inputs, need, controls, unsigned, bind


def sample(width, turn=True):
    q = fixture(500)
    q["matrices"] = False
    b = q["board"]
    b.update(npth=[], line=width)
    for p in b["parts"]:
        p.update(rot=0, bottom=False)
        p["package"]["lands"]["pad"].update(
            size=[400, 400], mask=[500, 500], paste=[400, 400]
        )
    b["parts"][1]["at"] = [6700, 2200 if turn else 3000]
    paths = [[(1300, y), (6700, y)] for y in (2000, 4000)]
    if turn:
        paths = [
            [(1300, 2000), (3200, 2000), (4000, 1200), (6700, 1200)],
            [(1300, 4000), (5900, 4000), (6700, 3200)],
        ]
    for route, path in zip(q["routes"], paths, strict=True):
        route["lines"] = [[list(u), list(v), 1] for u, v in zip(path, path[1:])]
        route["vias"] = []
    q["conditions"].update(
        plane_refinement=1,
        face_copper=True,
        wall_anchor=True,
        watts={"J.1": 0.003, "J.2": 0.004, "U.1": 0.028, "U.2": 0.002},
    )
    return q


def probe_graph(q, r, entry):
    # Reconstruct the top-sheet enhanced graph independently from the
    # exported matrix. Every coupon is drill-free and has open boundaries.
    xy = r["refined"]["xy_rectangles_um"]
    n = len(xy)
    row = []
    col = []
    cost = []
    for i, j, g in r["heat_system"]["edges"]:
        if max(i, j) >= n:
            continue
        a, b = xy[i], xy[j]
        d = 0 if a[2] == b[0] else 1
        t = 1 - d
        side = min(a[t + 2], b[t + 2]) - max(a[t], b[t])
        length = (b[d + 2] - b[d] + a[d + 2] - a[d]) / 2
        need(side > 0 and length > 0, "geometry")
        copper = g - 30e-6 * side / length
        need(
            copper >= -1e-12
            and copper * length <= 390e-6 * q["board"]["copper"][0] * side + 1e-10,
            "cross section",
        )
        if copper > 1e-12:
            row.extend((i, j))
            col.extend((j, i))
            cost.extend((1 / copper,) * 2)

    def locate(p):
        matches = [
            i for i, (x, y, a, b) in enumerate(xy) if x <= p[0] < a and y <= p[1] < b
        ]
        need(len(matches) == 1, "anchor")
        return matches[0]

    start, end = map(locate, entry["stroke"]["anchors"])
    matrix = coo_matrix((cost, (row, col)), shape=(n, n)).tocsr()
    path = dijkstra(matrix, indices=(start, end))
    need(
        path[0, end] == path[1, start] or abs(path[0, end] - path[1, start]) < 1e-8,
        "symmetry",
    )
    return float(path[0, end]) if np.isfinite(path[0, end]) else None


def barrel(exe, legacy=False):
    records = []
    for d in [100, 200, 280, 350, 750]:
        q = fixture(500)
        q["conditions"].update(face_copper=True, wall_anchor=True, channel_parents=1)
        q["matrices"] = False
        run = q["routes"][0]
        a, z, level = run["lines"][0]
        midpoint = [z[0] - d, z[1]]
        run["lines"][:1] = [[a, midpoint, level], [midpoint, z, level]]
        answer = solve(exe, q)
        info = answer["channel_refinement"]
        if not legacy:
            indices = info["stroke_indices"]
            key = [run["net"], level, 1]
            need(key not in indices["separated"], "air credited as separation")
            is_short = (
                math.dist(midpoint, z)
                <= 1 + (run["vias"][0]["land"] + run["vias"][0]["tool"]) / 4
            )
            if is_short:
                need(key in indices["ambiguous_or_void"], "short barrel passed")
            else:
                r = run["vias"][0]
                anchor = z[0] - math.floor(0.25 * (r["land"] + r["tool"]) + 0.5)
                step = q["conditions"]["pitch_um"]
                same = anchor // step == midpoint[0] // step
                # The centred line straddles the cell boundary. A partial
                # same-cell witness intentionally stays unclassified.
                need(
                    (key in indices["ambiguous_or_void"]) is same,
                    "single cell ambiguity",
                )
            need(
                info["ambiguous_or_void"] + info["same_component"] + info["separated"]
                == 5,
                "denominator",
            )
        records.append(
            dict(
                distance_um=d,
                ambiguous=info["ambiguous_or_void"],
                separated=info["separated"],
                same=info.get("same_component"),
                index=info.get("stroke_indices"),
            )
        )
    return records


def review(exe, prior=None):
    cases = []
    reject = []
    for width, turn, no_ground_heat in (
        (300, True, False),
        (200, True, False),
        (200, True, True),
        (300, False, False),
    ):
        q = sample(width, turn)
        if no_ground_heat:
            power = q["conditions"]["watts"]
            for part in ("J", "U"):
                power[part + ".1"] += power.pop(part + ".2")
        req = inputs(q, 1)
        replies = [solve(exe, p) for p in req]
        pilot, dry, rebuilt = replies
        record = compare(
            dict(board=q["board"], routes=q["routes"], key=pilot["board"]), req, replies
        )
        if prior is not None:
            old = solve(prior, req[0])
            need(old == pilot, "disabled mode drift")
        d = dry["channel_refinement"]
        if not turn:
            need(not d["separated"] and not record["ids"], "straight false positive")
        elif no_ground_heat:
            need(d["separated"] and not record["ids"], "single tile reversal")
        elif width == 200:
            need(
                d["separated"] == 2
                and rebuilt["channel_refinement"]["after"]["separated"] == 1
                and d["ranked"][0]["stroke"]["net"] == "G",
                "other net not retained",
            )
        else:
            need(
                len(record["ids"]) == 1
                and d["separated"]
                > rebuilt["channel_refinement"]["after"]["separated"],
                "no improvement",
            )
            first = d["ranked"][0]
            for h in (req[0], req[2]):
                request = bind(dict(unsigned(h), matrices=True))
                result = solve(exe, request)
                need(
                    result["max_rise_k"]
                    == replies[0 if h is req[0] else 2]["max_rise_k"],
                    "export drift",
                )
                kr = probe_graph(q, result, first)
                if h is req[0]:
                    need(kr is None, "intact parent")
                else:
                    need(
                        kr is not None and abs(kr - first["path_series_k_w"]) < 1e-8,
                        "independent series",
                    )
                    record["verified_k_w"] = kr
                del result
            reject = controls(
                dict(board=q["board"], routes=q["routes"], key=pilot["board"]),
                req,
                replies,
            )
        cases.append(
            dict(
                width_um=width,
                diagonal=turn,
                return_heat=not no_ground_heat,
                separated=d["separated"],
                report=record,
            )
        )
    bad = sample(300)
    invalid = []
    for name, flags in [
        ("without budget", dict(rebuild_channels=True)),
        ("without wall", dict(channel_parents=1, wall_anchor=False)),
        ("with flux", dict(channel_parents=1, flux_parents=1)),
        ("over budget", dict(channel_parents=300001)),
    ]:
        failure = solve(exe, bind(unsigned(bad, **flags)))
        need(
            failure.get("error") and "channel" in failure["error"],
            "invalid option " + name,
        )
        invalid.append([name, failure["error"]])
    for gap in (1, 20, 150):
        fake = deepcopy(bad)
        fake["routes"][0]["lines"][0:1] = [
            [[1300, 2000], [2000, 2000], 1],
            [[2300 + gap, 2000], [3200, 2000], 1],
        ]
        for h in inputs(fake, 1):
            result = solve(exe, h)
            need(
                result.get("code") == "E_HDI"
                and "PI needs complete board" in result["error"]
                and "channel_refinement" not in result,
                "gap hidden",
            )
            invalid.append([str(gap) + "um open", result["error"]])
    return dict(
        engine=sha(exe),
        barrel_controls=barrel(exe),
        previous=sha(prior) if prior else None,
        cases=cases,
        negative=reject,
        invalid=invalid,
        scope="Synthetic software checks. End-to-end thermal diagnostics only.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("exe", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--prior", type=Path)
    args = p.parse_args()
    rep = review(args.exe, args.prior)
    save(args.out, rep)
    print(len(rep["cases"]), len(rep["negative"]), len(rep["invalid"]))
