"""Compare a held signal layer against the unchanged cluster_match+recovery input."""

import argparse
from pathlib import Path
from collections import Counter

from common_024 import read, save, run, sha
from ddr_access_043 import verify, negative


def tests(q, exe):
    failures = []
    for name, delta in (
        ("zero_layer", dict(bus_control_layer=0)),
        ("plane", dict(bus_control_layer=int(next(iter(q["board"]["planes"]))))),
        ("too_high", dict(bus_control_layer=1 + len(q["board"]["copper"]))),
        ("bad_type", dict(bus_control_layer="automatic")),
        ("unavailable", dict(bus_control_layer=3, bus_layers=[1, 8])),
        ("without_recovery", dict(bus_recover=False)),
        ("unrelated_access", dict(bus_access="matching")),
    ):
        rejection = run(q | delta, strict=False, exe=exe)
        assert "error" in rejection, (name, rejection.keys())
        failures.append(name)
    for budget in (0, 1, 3, 100):
        r = run(q | dict(board_limit=budget), strict=False, exe=exe)
        assert not r["ok"] and 0 <= r["expanded"] <= budget
        assert sum(r["diagnostic"]["work"].values()) == r["expanded"]
        failures.append(f"limit_{budget}")
    return failures


def covers(row):
    return (
        row["matched"] == row["evaluated"] == 90
        and row["captured"] == 3
        and row["groups"]["plane"]["accepted"] == 2
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--placements", type=Path, required=True)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="Directory produced by ddr_access_043.py --recover",
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--layer", type=int, default=3)
    p.add_argument("--names", nargs="+")
    opt = p.parse_args()
    exe = opt.exe.resolve()
    reference = read(opt.baseline / "summary.json")
    rows = {v["case"]: v for v in reference["cases"]}
    names = opt.names or sorted(
        p.parent.name for p in opt.placements.glob("*/request.json")
    )
    assert names and (opt.names or set(names) == set(rows))
    report = dict(
        binary_sha256=sha(exe),
        reference_sha256=sha(opt.baseline / "summary.json"),
        layer=opt.layer,
        cases=[],
        qualified=False,
        measured=False,
    )
    compare = Counter()
    for name in names:
        source = opt.placements / name / "request.json"
        old = rows[name]
        assert (
            old["bus_recover"]
            and old["policy"] == "cluster_match"
            and old["source_sha256"] == sha(source)
        )
        unchanged = read(source) | dict(
            bus_access="cluster_match", bus_recover=True, detail=True
        )
        assert unchanged == read(opt.baseline / name / "cluster_match/request.json")
        q = unchanged | dict(bus_control_layer=opt.layer)
        assert q["board_limit"] == 1_500_000 and q["board"]["budget"] == 30_000
        assert (
            len(q["board"]["parts"]) == 173
            and len(q["board"]["pairs"]) == 90
            and "routes" not in q
        )
        target = opt.out / name
        save(target / "request.json", q)
        if not report["cases"]:
            report["guards"] = tests(q, exe)
            replay = run(unchanged, strict=False, exe=exe)
            prior = read(opt.baseline / name / "cluster_match/solution.json")
            for field in ("routes", "expanded", "open", "connected", "coupled"):
                assert replay[field] == prior[field], field
            report["default_replay"] = name
        r = run(q, strict=False, exe=exe)
        save(target / "solution.json", r)
        row = verify(q, r, exe, target)
        assert any(
            item.get("control_layer") == opt.layer for item in r["diagnostic"]["rounds"]
        )
        row["counterexamples"] = negative(q, r, exe)
        delta = row["connected"] - old["connected"]
        compare["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
        compare["full"] += int(row["full"])
        compare["prior_planes_pairs_timing"] += int(covers(old))
        compare["planes_pairs_timing"] += int(covers(row))
        report["counts"] = dict(compare)
        report["cases"].append(
            dict(
                case=name,
                source_sha256=sha(source),
                prior_connected=old["connected"],
                delta=delta,
                planes_pairs_timing=covers(row),
                **row,
            )
        )
        save(opt.out / "summary.json", report)
        print(
            name,
            row["connected"],
            row["matched"],
            row["evaluated"],
            row["expanded"],
            delta,
            covers(row),
            flush=True,
        )


if __name__ == "__main__":
    main()
