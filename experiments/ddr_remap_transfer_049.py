"""Replay every previously generated terminated coupon with remap enabled."""

from pathlib import Path
from collections import Counter
import argparse

from common_024 import read, run, save, sha
from ddr_domain_transfer_048 import check
from ddr_remap_049 import verify_remap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    exe = opt.exe.resolve()
    source = opt.baseline / "summary.json"
    old = read(source)
    names = {r["name"] for r in old["cases"]}
    assert len(names) == len(old["cases"]) == 16
    assert {n.rsplit("-", 1)[0] for n in names if n.endswith("-180")} == {
        n.rsplit("-", 1)[0] for n in names if n.endswith("-0")
    }
    report = dict(
        exe=sha(exe), baseline=sha(source), cases=[], measured=False, qualified=False
    )
    totals = Counter()
    for item in old["cases"]:
        name = item["name"]
        previous = opt.baseline / name / "domains"
        org = read(previous / "request.json")
        assert org["bus_domains"] == {} and "routes" not in org
        assert (
            org["bus_mesh"]
            and org["bus_recover"]
            and org["bus_access"] == "cluster_match"
        )
        before = item["domains"]
        assert before["open"] == read(previous / "solution.json")["open"]
        req = org | {"bus_domains": {"remap": True}}
        at = opt.out / name
        save(at / "request.json", req)
        sol = run(req, strict=False, exe=exe)
        save(at / "solution.json", sol)
        after = check(req, sol, exe, at)
        diag = sol["diagnostic"]["domains"]
        assert (
            not diag["references"]
            and diag["reference_ok"] is None
            and diag["joint_with_reference"] is None
        )
        assert diag["power_open"] == after["missing_planes"]
        assert before["nets"] == after["nets"] == 51
        remap = verify_remap(sol)
        delta = after["connected"] - before["connected"]
        totals["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
        for label, r in [("before", before), ("after", after)]:
            for key in ("connected", "expanded", "full", "joint"):
                totals[f"{label}_{key}"] += int(r[key])
            totals[f"{label}_planes"] += int(not r["missing_planes"])
        totals["accepted"] += remap["accepted"]
        totals["confirmed"] += len(remap["confirmed"])
        report["counts"] = dict(totals)
        report["cases"].append(
            dict(
                name=name,
                before=before,
                after=after,
                remap=remap,
                delta=delta,
                request_sha=sha(previous / "request.json"),
            )
        )
        save(opt.out / "summary.json", report)
        print(
            name,
            delta,
            after["connected"],
            after["matched"],
            after["expanded"],
            flush=True,
        )


if __name__ == "__main__":
    main()
