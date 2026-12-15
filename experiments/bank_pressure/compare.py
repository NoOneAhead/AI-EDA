"""Pair distinct mesh runs on the same final post-access geometry only."""

from pathlib import Path
from math import ceil, hypot, isclose
import sys

if __package__:
    from .bank import need
    from .evaluate import top_ground
    from .extract import cases, read, sha, write, request, dump
    from .selection import blocked
else:
    from bank import need
    from evaluate import top_ground
    from extract import cases, read, sha, write, request, dump
    from selection import blocked


def read_stage(run, source, trials, src, book, rows):
    m = read(run / "receipt.json")
    s = read(run / "summary.json")
    p = read(run / "primal.json")
    need(
        s["receipt_sha256"] == sha(run / "receipt.json")
        and p["summary_sha256"] == sha(run / "summary.json"),
        "unbound results",
    )
    need(sha(source) == m["source"] and sha(trials) == m["trials"], "archive mismatch")
    for i, ((trial, row), s1, p1, info) in enumerate(
        zip(rows, s["cases"], p["cases"], m["cases"], strict=True)
    ):
        if "blocked" in row:
            need(s1 == p1 == info == blocked(i, row), "rejected trial mismatch")
            continue
        k = run / str(i)
        need(
            sha(k / "answer.json") == info["answer"]
            and sha(k / "request.json") == info["request"]
            and sha(k / "pressure.json") == s1["detail_sha256"],
            "matrix or detail hash",
        )
        need(
            (k / "request.json").read_bytes()
            == dump(request(src, trial, row, book, m["pitch_um"])),
            "different copper",
        )
        need(
            s1["key"] == p1["key"] == info["key"] == row["access"]["key"],
            "layout mismatch",
        )
        pressure = read(k / "pressure.json")
        for name, summary in s1["pressure"].items():
            orig = pressure["pressure"][name]
            need(
                {k: v for k, v in orig.items() if k not in ("inputs", "outputs")}
                == summary,
                "summary fields",
            )
        need(pressure["vdduv"] == s1["vdduv"], "VDDA mismatch")
    return m, s["cases"], p["cases"]


def verify_paths(t, row):
    access = row["access"]
    pins = {p["id"]: p for p in access["board"]["parts"]}

    def point(key):
        owner, pin = key.split(".")
        pkg = pins[owner]
        [(_, _, _, (x, y), _)] = [
            site for site in pkg["package"]["sites"] if site[0] == pin
        ]
        x, y = [(x, y), (-y, x), (-x, -y), (y, -x)][(pkg["rot"] % 360) // 90]
        return x + pkg["at"][0], y + pkg["at"][1]

    def check(net, pair, limit, dist):
        evidence = top_ground(access, net, pair)
        length = evidence["top_path_um"]
        need(length is not None and length <= limit, "no explicit top path")
        a, b = map(point, pair)
        d = hypot(a[0] - b[0], a[1] - b[1])
        need(d <= dist, "distance")
        return dict(
            pins=pair, upper_um=length, limit_um=limit, radius_um=dist, center_um=d
        )

    def verify(saved, paths):
        actual = {(r["from"], r["to"]): r for r in saved}
        need(len(actual) == len(saved) == len(paths), "path count")
        for r in paths:
            line = actual[tuple(r["pins"])]
            need(
                all(line[k] == r[k] for k in ("upper_um", "limit_um", "radius_um"))
                and isclose(line["center_um"], r["center_um"], abs_tol=1e-8),
                "path drift",
            )

    net = {p: n for n, v in t["schematic"]["nets"].items() for p in v}
    links = []
    for group in t["bypass_banks"]:
        cap = group["capacitor"]
        for pin in group["supply_contacts"]:
            need(net[pin] == net[cap], "bypass net")
            links.append(
                check(net[pin], [cap, pin], group["max_route_um"], group["near_um"])
            )
    verify(row["review"]["links"]["bypass"], links)
    grounds = []
    missing = []
    for rail, b in t["power_banks"].items():
        pair = b["ports"]["ground"]
        (x, y), (u, v) = map(point, pair)
        dx, dy = abs(x - u), abs(y - v)
        limit = abs(dx - dy) + ceil(hypot(min(dx, dy), min(dx, dy)))
        if top_ground(access, net[pair[0]], pair)["top_path_um"] is None:
            missing.append(rail)
        else:
            grounds.append(check(net[pair[0]], pair, limit, limit))
    if "final" in row or "ground_bonds" in row["review"]:
        need(not missing, "EP path missing")
        verify(row["review"]["ground_bonds"], grounds)
    return dict(
        bypass=len(links),
        maximum_bypass_um=max(x["upper_um"] for x in links),
        ep_links=grounds,
        ep_unproven=missing,
    )


def pair(source, trials, lib, x, y, result):
    stage = read(x / "receipt.json").get("stage", "initial")
    src, book, rows = cases(source, trials, lib, stage)
    data = [read_stage(run, source, trials, src, book, rows) for run in (x, y)]
    mesh = [z[0]["pitch_um"] for z in data]
    need(
        set(mesh) == {400, 500}
        and all(z[0].get("stage", "initial") == stage for z in data),
        "mesh or stage",
    )
    need(len({z[0]["exe"] for z in data}) == 1, "mixed solver build")
    report = []
    for i, (t, row) in enumerate(rows):
        if "blocked" in row:
            report.append(blocked(i, row))
            continue
        links = verify_paths(t, row)
        pitch = {}
        for manifest, stored, primal in data:
            s, p = stored[i], primal[i]
            if stage == "repair":
                need(
                    "bounds" in p
                    and p["bounds"]["boundaries"] > 0
                    and p["bounds"]["max_delta_v"] < 1e-10,
                    "missing independent endpoint evidence",
                )
            point = p["analog"]["sweep"]
            equal = {
                k: [
                    min(x["declared_uv"][k] for x in point),
                    max(x["declared_uv"][k] for x in point),
                ]
                for k in point[0]["declared_uv"]
            }
            conditional = []
            for name, v in s["pressure"].items():
                lo, hi = src["supply_audit"]["output_spec_v"]
                conditional.extend(
                    [
                        v["output_at_zero_aux"]["low"] - lo,
                        hi - v["output_at_zero_aux"]["high"],
                    ]
                )
            pitch[str(manifest["pitch_um"])] = dict(
                refinement=s["refinement"],
                cut=all(v["cut"] for v in s["vdduv"]),
                conditional_min_output_margin_at_zero_aux_v=min(conditional),
                fixed_pressure_min_uv=min(x["fixed_total_uv"][0] for x in s["vdduv"]),
                declared_uv=equal,
                contact_cut=s.get("contact_cut"),
                copper_loss_zero_aux_w=s.get("copper_loss_zero_aux", {}).get(
                    "sum_independent_upper_w"
                ),
                independent_boundaries=p.get("bounds"),
                maximum_reverse_in_ma=max(
                    p["extrema_ma"][1] for p in p["vin"]["pins"].values()
                ),
                primal_kcl_a=max(p[k]["residual_a"] for k in ["vin", "analog"]),
                primal_power_w=max(p[k]["energy_w"] for k in ["vin", "analog"]),
                reduction_kcl_a=max(c["residual_a"] for c in s["conductors"].values()),
            )
        drift = max(
            abs(a - b)
            for pin in pitch["400"]["declared_uv"]
            for a, b in zip(
                pitch["400"]["declared_uv"][pin], pitch["500"]["declared_uv"][pin]
            )
        )
        cuts = all(x["cut"] for x in pitch.values())
        negative = any(
            r[0] < -1e-5 for z in pitch.values() for r in z["declared_uv"].values()
        )
        need(not (cuts and negative), "topology and direct solver disagree")
        report.append(
            dict(
                index=i,
                key=row["access"]["key"],
                route=row["review"]["routes_sha256"],
                paths=links,
                meshes=pitch,
                ordered_all_splits=cuts,
                declared_negative=negative,
                max_delta_declared_uv=drift,
                pressure_only=True,
                scope="DC copper diagnostic only; load, ratings, model validation unresolved",
            )
        )
    write(
        result,
        dict(
            source=sha(source),
            trials=sha(trials),
            stage=stage,
            primal_hashes=[sha(z / "primal.json") for z in (x, y)],
            results=report,
        ),
    )
    return report


if __name__ == "__main__":
    for item in pair(*map(Path, sys.argv[1:])):
        print(
            item["index"],
            item.get("ordered_all_splits"),
            item.get("declared_negative"),
            item.get("max_delta_declared_uv"),
        )
