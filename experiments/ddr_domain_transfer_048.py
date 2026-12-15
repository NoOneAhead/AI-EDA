"""Assembly, route and cold topology checks for the public terminated DDR coupon."""

from pathlib import Path
from common_024 import read, run, save, sha
from ddr_access_043 import inspect, negative
import argparse
from copy import deepcopy
from collections import Counter


def rotate(q):
    out = deepcopy(q)
    b = out["board"]
    w, h = b["size"]
    assert not any(b.get(k) for k in ("rules", "probes", "locked", "npth", "overhang"))
    for p in b["parts"]:
        (x, y) = p["at"]
        p["at"] = [w - x, h - y]
        p["rot"] = (p["rot"] + 180) % 360
    return out


def check(req, sol, exe, d):
    assert sol["nets"] == len(
        {s for p in req["board"]["parts"] for s in p["bind"].values()}
    )
    assert sol["connected"] == sol["nets"] - len(sol["open"])
    work = sol["diagnostic"]["work"]
    assert sum(work.values()) == sol["expanded"] <= req["board_limit"] == 1500000
    assert max(work.values()) <= req["board"]["budget"] == 30000
    data = inspect(sol)
    assert data["remaining"] == sol["open"]
    save(d / "terminals.json", data)
    cold = run(
        dict(op="check", board=req["board"], routes=sol["routes"]),
        strict=False,
        exe=exe,
    )
    save(d / "cold.json", cold)
    assert (
        cold["geometry_drc"] and cold["open"] == sol["open"] and not cold["qualified"]
    )
    pairs = len(sol["coupled"])
    matched = data["evaluated"] - len(data["above"])
    planes = set(req["board"]["planes"].values())
    missing = sorted(planes & set(sol["open"]))
    return dict(
        connected=sol["connected"],
        nets=sol["nets"],
        open=sol["open"],
        expanded=sol["expanded"],
        matched=matched,
        evaluated=data["evaluated"],
        pairs=pairs,
        missing_planes=missing,
        joint=matched == 90 and pairs == 3 and not missing,
        full=sol["ok"],
        negative=negative(req, sol, exe),
        qualified=False,
        measured=False,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assembly", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = dict(
        assembly_sha=sha(args.assembly),
        baseline_sha=sha(args.baseline),
        binary_sha=sha(args.exe),
        cases=[],
        qualified=False,
        measured=False,
    )
    counts = Counter()
    source = read("output/v0.39.0/memory/buffered-precision.source.json")
    for key in ("power_tree", "zq"):
        source.pop(key)
    source["coupon"] = "terminated"
    historic = read("output/v0.39.0/memory/summary.json")
    for record in historic["variants"]:
        q = source | dict(
            candidate=record["ordinal"], aligned_termination=record["aligned"]
        )
        result = run(q, strict=False, exe=args.assembly.resolve())
        assert "request" in result and result["strict_length_rules"]
        request = result["request"] | dict(
            bus_control_layer=3,
            bus_recover=True,
            bus_access="cluster_match",
            bus_mesh=True,
        )
        for rot, seed in [(0, request), (180, rotate(request))]:
            suffix = f"{record['ordinal']:02}-{int(record['aligned'])}-{rot}"
            folder = args.out / suffix
            save(folder / "source.json", q)
            item = dict(name=suffix, rotation=rot)
            for policy, exe in [("mesh", args.baseline), ("domains", args.exe)]:
                job = seed.copy()
                if policy == "domains":
                    job["bus_domains"] = {}
                d = folder / policy
                save(d / "request.json", job)
                sol = run(job, strict=False, exe=exe.resolve())
                save(d / "solution.json", sol)
                item[policy] = check(job, sol, exe.resolve(), d)
                if policy == "domains":
                    state = sol["diagnostic"]["domains"]
                    assert (
                        state["references"] == []
                        and state["reference_ok"] is None
                        and state["joint_with_reference"] is None
                    )
                    assert state["power_open"] == item[policy]["missing_planes"]
            delta = item["domains"]["connected"] - item["mesh"]["connected"]
            item["delta"] = delta
            counts["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
            for key in ("mesh", "domains"):
                counts[key + "_full"] += int(item[key]["full"])
                counts[key + "_joint"] += int(item[key]["joint"])
                counts[key + "_planes"] += int(not item[key]["missing_planes"])
            assert item["mesh"]["nets"] == item["domains"]["nets"] == 51
            report["cases"].append(item)
            report["counts"] = dict(counts)
            save(args.out / "summary.json", report)
            print(
                suffix,
                item["mesh"]["connected"],
                item["domains"]["connected"],
                item["domains"]["matched"],
                item["domains"]["joint"],
                flush=True,
            )


if __name__ == "__main__":
    main()
