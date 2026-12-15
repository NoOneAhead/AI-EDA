"""Replay held-layer DDR requests with only the bus_mesh switch changed."""

import argparse
from collections import Counter
from pathlib import Path

from common_024 import read, run, save, sha
from ddr_access_043 import negative, verify
from ddr_lanes_045 import covers


def guards(before, previous, exe):
    q = before | {"bus_mesh": True}
    checks = []
    absent = q.copy()
    absent.pop("bus_control_layer")
    for name, trial in [
        ("no_control", absent),
        ("wrong_type", q | {"bus_mesh": "true"}),
        ("no_recovery", q | {"bus_recover": False}),
        ("not_cluster", q | {"bus_access": "matching"}),
        (
            "plane_layer",
            q | {"bus_control_layer": int(next(iter(q["board"]["planes"])))},
        ),
    ]:
        assert "error" in run(trial, strict=False, exe=exe), name
        checks.append(name)
    for limit in (0, 1, 103, 10_000):
        res = run(q | {"board_limit": limit}, strict=False, exe=exe)
        assert (
            not res["ok"]
            and sum(res["diagnostic"]["work"].values()) == res["expanded"] <= limit
        )
        checks.append(f"budget_{limit}")
    replay = run(before | {"bus_mesh": False}, strict=False, exe=exe)
    for field in ("routes", "expanded", "open", "connected", "coupled"):
        assert replay[field] == previous[field], field
    assert not any(v.get("mesh") for v in replay["diagnostic"]["rounds"])
    return checks + ["disabled_replay"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="Output directory of ddr_lanes_045.py",
    )
    p.add_argument("--placements", type=Path, required=True)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--names", nargs="+")
    args = p.parse_args()
    exe = args.exe.resolve()
    reference = args.baseline / "summary.json"
    data = read(reference)
    rows = {r["case"]: r for r in data["cases"]}
    names = args.names or sorted(rows)
    assert names and len(rows) == len(data["cases"]) and len(set(names)) == len(names)
    if not args.names:
        assert set(rows) == {
            f.parent.name for f in args.placements.glob("*/request.json")
        }
    counts = Counter()
    report = dict(
        binary_sha256=sha(exe),
        reference_sha256=sha(reference),
        policy="bus_mesh",
        layer=data["layer"],
        cases=[],
        qualified=False,
        measured=False,
    )
    for name in names:
        old = rows[name]
        folder = args.baseline / name
        source = args.placements / name / "request.json"
        assert old["source_sha256"] == sha(source)
        original = read(source) | dict(
            bus_access="cluster_match",
            bus_recover=True,
            bus_control_layer=data["layer"],
            detail=True,
        )
        assert original == read(folder / "request.json") and "bus_mesh" not in original
        assert (
            original["board_limit"] == 1_500_000
            and original["board"]["budget"] == 30_000
        )
        assert (
            len(original["board"]["parts"]) == 173
            and len(original["board"]["pairs"]) == 90
            and "routes" not in original
        )
        prior = read(folder / "solution.json")
        assert prior["open"] == old["open"] and prior["connected"] == old["connected"]
        if not report["cases"]:
            report.update(guards=guards(original, prior, exe), default_replay=name)
        target = args.out / name
        req = original | dict(bus_mesh=True)
        save(target / "request.json", req)
        res = run(req, strict=False, exe=exe)
        save(target / "solution.json", res)
        row = verify(req, res, exe, target)
        stages = res["diagnostic"]["rounds"]
        (mesh,) = [s for s in stages if s.get("mesh")]
        proposals = next(
            (s["return_changes"] for s in stages if "return_changes" in s), []
        )
        preflight = next(s["preflight"] for s in stages if "preflight" in s)
        assert len(mesh["assigned"]) <= len(mesh["groups"]) <= mesh["tracks"]
        assert set(mesh["assigned"]) <= set(mesh["groups"])
        assert not (
            set(mesh["assigned"])
            & {k for a, b, _ in req["board"]["pairs"] for k in (a, b)}
        )
        row["counterexamples"] = negative(req, res, exe)
        delta = row["connected"] - old["connected"]
        counts["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
        counts["prior_planes_pairs_timing"] += int(covers(old))
        counts["planes_pairs_timing"] += int(covers(row))
        counts["full"] += int(row["full"])
        counts["planes"] += int(row["groups"]["plane"]["accepted"] == 2)
        counts["prior_planes"] += int(old["groups"]["plane"]["accepted"] == 2)
        row.update(
            case=name,
            source_sha256=sha(source),
            prior_connected=old["connected"],
            delta=delta,
            planes_pairs_timing=covers(row),
            changes=dict(
                gained=sorted(set(old["open"]) - set(row["open"])),
                lost=sorted(set(row["open"]) - set(old["open"])),
            ),
            proposals=dict(stitches=proposals, preflight=preflight, graph=mesh),
        )
        report["cases"].append(row)
        report["counts"] = dict(counts)
        save(args.out / "summary.json", report)
        print(
            name,
            row["connected"],
            row["matched"],
            row["evaluated"],
            row["groups"]["plane"]["accepted"],
            delta,
            row["expanded"],
            covers(row),
            flush=True,
        )


if __name__ == "__main__":
    main()
