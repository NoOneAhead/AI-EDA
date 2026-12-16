"""Conditional bound on re-inserting omitted P1 edges of unknown orientation."""

import argparse
from fractions import Fraction as F
from heapq import heappop, heappush
import json
from math import isfinite
from pathlib import Path

from rail_sign_058 import read, rounded, subject
from rail_topology_058 import native
from sheet_review.plane import need

S = 1 << 48
THRESHOLD = F.from_float(1e-10)
U = F(1, 1 << 53)
RHO = F(1724, 100000) * (1 + 55 * F(393, 100000))


def diameter(rows):
    # Each positive binary64 edge gives a rigorous (rounded-up) resistance.
    edges = {}
    for a, b, y in rows:
        need(
            type(a) is int
            and type(b) is int
            and min(a, b) >= 0
            and a != b
            and type(y) in (float, int)
            and 0 < y < 1e15
            and isfinite(y),
            "retained edge",
        )
        p, q = y.as_integer_ratio()
        weight = (q * S + p - 1) // p
        edges.setdefault(a, []).append((b, weight))
        edges.setdefault(b, []).append((a, weight))
    need(2 <= len(edges) <= 180000, "plane vertices")
    root = min(edges)
    todo = [(0, root)]
    best = {root: 0}
    while todo:
        cost, a = heappop(todo)
        if cost != best[a]:
            continue
        for b, r in edges[a]:
            value = cost + r
            if b not in best or value < best[b]:
                best[b] = value
                heappush(todo, (value, b))
    need(len(best) == len(edges), "disconnected sheet")
    return F(2 * max(best.values()), S)


def limit(path, count, mass, thickness):
    need(
        type(thickness) is int
        and thickness > 0
        and type(count) is int
        and 0 <= count <= 1200000
        and type(mass) in (int, float)
        and isfinite(mass)
        and mass >= 0
        and path > 0,
        "omission budget",
    )
    sheet = RHO / thickness
    # A nonnegative sum of n binary64 numbers rounds to at least
    # (1-n*2^-53) times the exact sum under round-to-nearest.
    measured = F(mass) / (1 - count * U)
    worst = count * THRESHOLD
    need(F(mass) * (1 - count * U) <= worst, "reported sum exceeds cutoff")

    def certificate(norm):
        eta = path * norm / sheet
        need(eta < 1, "perturbation too large")
        return dict(
            eta=rounded(eta, True),
            inverse_relative_error=rounded(eta / (1 - eta), True),
            lower_factor=rounded(1 / (1 + eta), False),
            upper_factor=rounded(1 / (1 - eta), True),
        )

    return dict(
        path_upper_ohm=rounded(path, True),
        omitted=count,
        cutoff_only=certificate(worst),
        reported_sum=certificate(min(worst, measured)),
    )


def transfer(cert, g, plane_rows, ports):
    """All omitted endpoints lie in one connected retained sheet component.
    If it excludes the cut, rejoining them cannot bypass this cut.
    """
    full = diameter(g["conductance_s"])
    cert["full_path_upper_ohm"] = rounded(full, True)
    for key in ("cutoff_only", "reported_sum"):
        error = F(cert[key]["inverse_relative_error"]) * full * 1000
        cert[key]["max_gain_error_uv_per_ma"] = rounded(error, True)
    if ports is None:
        return
    h = g["ports"][ports["high"]]
    need(all(h != a and h != b for a, b, _ in plane_rows), "cut belongs to sheet")
    minimum = {}
    for label, c in native(g, ports).items():
        need(c["status"] == "ONE_BOUNDARY", "missing articulation")
        proof = c["proof"]
        lo = F(proof["trunk_min_uv_per_ma"]) - F(
            cert["cutoff_only"]["max_gain_error_uv_per_ma"]
        )
        minimum[label] = dict(
            isolated=proof["isolated"],
            downstream=proof["downstream"],
            minimum_downstream_uv_per_ma=rounded(lo, False),
            direction_resolved=lo > 0,
        )
    cert["cutoff_only"]["articulation"] = minimum


def verify(project, folder, continuum, expected_sha256, study_sha256):
    sealed = read(continuum, expected_sha256)
    src = read(project / "cold/initial/package/source.json", sealed["source"])
    study = read(folder / "study.json", study_sha256)
    need(
        len(study) >= 2 and len(set(x["pitch"] for x in study)) == len(study),
        "grid coverage",
    )
    [engine] = {row["engine"] for row in study}
    planes = src["board"]["planes"]
    ports = subject(src)
    rows = []
    for entry in study:
        pitch = entry["pitch"]
        need(type(pitch) is int and pitch > 0, "pitch")
        y = read(folder / str(pitch) / "answer.json", entry["sha"])
        need(
            y["board"] == src["key"]
            and y["polar_sheet"] is True
            and y["pitch_um"] == pitch
            and y["copper_c"] == 75
            and y["ok"] is True,
            "source binding",
        )
        for layer, net in planes.items():
            g = y["conductors"][net]
            meta = g["plane"]
            need(
                meta["layer"] == int(layer)
                and meta["tap_model"] == "polygonal_p1"
                and 0 < meta["links"] <= len(g["conductance_s"])
                and entry["met"][net][2] == meta,
                "sheet identity",
            )
            path = diameter(g["conductance_s"][-meta["links"] :])
            cert = limit(
                path,
                meta["negligible_links"],
                meta["omitted_squares_inverse"],
                src["board"]["copper"][int(layer) - 1],
            )
            transfer(
                cert,
                g,
                g["conductance_s"][-meta["links"] :],
                ports if net == ports["net"] else None,
            )
            rows.append(
                dict(
                    pitch_um=pitch,
                    net=net,
                    layer=int(layer),
                    matrix=entry["sha"],
                    **cert,
                )
            )
    return dict(
        schema="PolarOmission/1",
        source=sealed["source"],
        continuum=expected_sha256,
        study=study_sha256,
        engine=engine,
        rows=rows,
        qualified=False,
        scope="Relative energy bound for the mathematical graph obtained by re-inserting only the omitted signed normalized links on the same nodes at the nominal 75 C sheet resistance. Conditional on native omission counts, cutoff and optionally the absolute mass sum. Requires independently matched physical ports and positive retained weights. No certificate for geometric approximation, retained-weight rounding or other sources of error.",
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "folder", "continuum"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--expect-sha256", required=True)
    cli.add_argument("--study-sha256", required=True)
    args = cli.parse_args()
    print(
        json.dumps(
            verify(
                args.project,
                args.folder,
                args.continuum,
                args.expect_sha256,
                args.study_sha256,
            ),
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
    )
