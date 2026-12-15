"""Compare required supply endpoints separately from all ordinary signal networks."""

from pathlib import Path
from collections import Counter
import argparse
from common_024 import read, run, save, sha
from ddr_access_043 import verify, negative
from ddr_lanes_045 import covers


def targets(sol, refs):
    labels = {}
    for p in sol["pins"]:
        if p["net"]:
            labels.setdefault(p["net"], set()).add(p["role"])
    rails = set(sol["board"]["planes"].values()) | {
        k for k, roles in labels.items() if roles & {"power", "ground"}
    }
    rails.update(k for k, roles in labels.items() if roles == {"source", "passive"})
    assert not rails & set(refs)
    assert all(n in labels and "input" in labels[n] for n in refs)
    return rails


def condition(row, rails, refs):
    lost = set(row["open"])
    return dict(
        power_open=sorted(lost & rails),
        reference_open=sorted(lost & set(refs)),
        power_ok=not lost & rails,
        reference_ok=None if not refs else not lost & set(refs),
        power_and_reference=bool(refs) and not lost & (rails | set(refs)),
        joint=covers(row) and bool(refs) and not lost & (rails | set(refs)),
    )


def faults(q, old, exe):
    trials = []
    domain = q["bus_domains"]
    ref = domain["references"][0]
    for k, test in [
        ("no_mesh", q | {"bus_mesh": False}),
        ("no_control", q | {"bus_control_layer": None}),
        ("not_an_object", q | {"bus_domains": True}),
        ("unknown_key", q | {"bus_domains": domain | {"refernces": [ref]}}),
        (
            "bad_reference",
            q | {"bus_domains": domain | {"references": ["UNKNOWN/NET"]}},
        ),
        ("repeated", q | {"bus_domains": domain | {"references": [ref, ref]}}),
        (
            "supply_rail",
            q | {"bus_domains": domain | {"references": [q["board"]["ground"]]}},
        ),
        (
            "clock_pair",
            q
            | {
                "bus_domains": domain
                | {"references": [q["board"]["coupled"][0]["nets"][0]]}
            },
        ),
        ("invalid_type", q | {"bus_domains": domain | {"references": ref}}),
    ]:
        error = run(test, exe=exe, strict=False)
        assert error.get("error"), k
        trials.append(k)
    for limit in (0, 1, 103, 10_000):
        result = run(q | dict(board_limit=limit), exe=exe, strict=False)
        assert (
            result["expanded"] == sum(result["diagnostic"]["work"].values()) <= limit
            and not result["ok"]
        )
        trials.append(f"budget_{limit}")
    absent = run(q | dict(bus_domains={}), exe=exe, strict=False)
    assert absent["diagnostic"]["domains"]["references"] == []
    assert absent["diagnostic"]["domains"]["reference_ok"] is None
    replay = q.copy()
    replay.pop("bus_domains")
    disabled = run(replay, exe=exe, strict=False)
    for key in ("routes", "expanded", "connected", "open", "coupled"):
        assert disabled[key] == old[key], key
    assert "domains" not in disabled["diagnostic"]
    return trials + ["unspecified_reference", "disabled_replay"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--placements", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--names", nargs="+")
    parser.add_argument(
        "--reference",
        action="append",
        required=True,
        help="Explicit voltage-reference net from the design",
    )
    opt = parser.parse_args()
    exe = opt.exe.resolve()
    source = opt.baseline / "summary.json"
    dataset = read(source)
    rows = {r["case"]: r for r in dataset["cases"]}
    names = opt.names or sorted(rows)
    assert (
        names and len(rows) == len(dataset["cases"]) and len(names) == len(set(names))
    )
    if not opt.names:
        assert set(names) == {
            p.parent.name for p in opt.placements.glob("*/request.json")
        }
    counts = Counter()
    report = dict(
        exe=sha(exe),
        baseline=sha(source),
        references=opt.reference,
        cases=[],
        measured=False,
        qualified=False,
    )
    for name in names:
        d = opt.baseline / name
        prior = rows[name]
        original = read(d / "request.json")
        src = opt.placements / name / "request.json"
        assert sha(src) == prior["source_sha256"]
        assert original == read(src) | dict(
            bus_access="cluster_match",
            bus_recover=True,
            bus_mesh=True,
            bus_control_layer=dataset["layer"],
            detail=True,
        )
        assert (
            "routes" not in original
            and "bus_domains" not in original
            and "bus_exchange" not in original
        )
        assert (
            len(original["board"]["parts"]) == 173
            and len(original["board"]["pairs"]) == 90
        )
        assert (
            original["board_limit"] == 1500000 and original["board"]["budget"] == 30000
        )
        baseline = read(d / "solution.json")
        assert (
            prior["open"] == baseline["open"]
            and prior["connected"] == baseline["connected"]
        )
        q = original | dict(bus_domains=dict(references=opt.reference))
        if not report["cases"]:
            report["guards"] = faults(q, baseline, exe)
        folder = opt.out / name
        save(folder / "request.json", q)
        result = run(q, strict=False, exe=exe)
        save(folder / "solution.json", result)
        row = verify(q, result, exe, folder)
        rails = targets(result, opt.reference)
        assert rails == targets(baseline, opt.reference)
        before = condition(prior, rails, opt.reference)
        after = condition(row, rails, opt.reference)
        diag = result["diagnostic"]["domains"]
        assert (
            sorted(rails) == diag["power"]
            and sorted(opt.reference) == diag["references"]
        )
        for key in ("power_ok", "reference_ok", "power_open", "reference_open"):
            assert diag[key] == after[key]
        assert diag["joint_with_reference"] == after["joint"]
        row["counterexamples"] = negative(q, result, exe)
        delta = row["connected"] - prior["connected"]
        counts["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
        for step, old, state in [("before", prior, before), ("after", row, after)]:
            for key in ("power_ok", "reference_ok", "power_and_reference", "joint"):
                counts[f"{step}_{key}"] += int(state[key])
            counts[f"{step}_timing_planes_pairs"] += int(covers(old))
            counts[f"{step}_planes"] += int(old["groups"]["plane"]["accepted"] == 2)
            for key in ("expanded", "connected", "full"):
                counts[f"{step}_{key}"] += int(old[key])
        row.update(
            case=name,
            source_sha256=sha(src),
            prior_connected=prior["connected"],
            before=before,
            after=after,
            delta=delta,
            gained=sorted(set(prior["open"]) - set(row["open"])),
            lost=sorted(set(row["open"]) - set(prior["open"])),
        )
        report["cases"].append(row)
        report["counts"] = dict(counts)
        save(opt.out / "summary.json", report)
        print(
            name,
            row["connected"],
            delta,
            row["expanded"],
            row["matched"],
            row["captured"],
            row["groups"]["plane"]["accepted"],
            after["power_open"],
            after["reference_open"],
            after["joint"],
            flush=True,
        )


if __name__ == "__main__":
    main()
