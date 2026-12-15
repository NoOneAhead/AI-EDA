"""Compare explicit aperture reassignment with previously measured domain trees."""

from pathlib import Path
from collections import Counter
import argparse
from common_024 import read, run, save, sha
from ddr_access_043 import verify, negative
from ddr_lanes_045 import covers
from ddr_domains_048 import targets, condition


def guards(q, old, exe):
    d = q["bus_domains"]
    checks = {}
    for key, change in [
        ("typo", {"bus_domains": d | {"re_map": True}}),
        ("null", {"bus_domains": d | {"remap": None}}),
        ("numeric", {"bus_domains": d | {"remap": 1}}),
        ("string", {"bus_domains": d | {"remap": "false"}}),
        ("bad_ref", {"bus_domains": d | {"references": ["bad-unknown-rail"]}}),
        ("no_mesh", {"bus_mesh": False}),
        ("wrong_solver", {"solver": "adaptive"}),
        ("check", {"op": "check", "routes": []}),
    ]:
        value = run(q | {"board_limit": 0} | change, strict=False, exe=exe)
        assert value.get("error"), key
        checks[key] = value["error"]
    replay = run(q | {"bus_domains": d | {"remap": False}}, strict=False, exe=exe)
    for key in ("routes", "expanded", "open", "coupled", "diagnostic"):
        assert replay[key] == old[key], key
    checks["disabled_matches_baseline"] = True
    for amount in [0, 1, 123, 10000]:
        r = run(q | {"board_limit": amount}, strict=False, exe=exe)
        assert (
            not r["ok"]
            and sum(r["diagnostic"]["work"].values()) == r["expanded"] <= amount
        )
        checks[f"budget_{amount}"] = r["expanded"]
    return checks


def verify_remap(sol):
    d = sol["diagnostic"]
    changed = [x for x in d["rounds"] if "remap" in x]
    assert len(changed) <= 1
    pairs = {k for a, z, _ in sol["board"]["pairs"] for k in (a, z)}
    protected = pairs | {k for c in sol["board"]["coupled"] for k in c["nets"]}
    goal = d["domains"]
    mandatory = set(goal["power"] + goal["references"])
    allowed = mandatory - set(goal["planes"])
    trials = accepted = work = 0
    confirmed = []
    touched = set()
    for stage in changed:
        assert (
            sum(j["work"] for j in stage["remap"]) == stage["work"] <= sol["expanded"]
        )
        work += stage["work"]
        for job in stage["remap"]:
            k = job["net"]
            assert k not in mandatory | protected
            pads = [p for p in sol["pins"] if p["net"] == k]
            assert len(pads) == 2 and all(p["array"] for p in pads)
            assert len({p["id"].split(".")[0] for p in pads}) == 2
            assert sum(t["work"] for t in job["trials"]) <= job["work"]
            assert len(job["trials"]) <= 4
            assert sum(t["accepted"] for t in job["trials"]) <= 1
            for t in job["trials"]:
                trials += 1
                victims = t["trial"]["group"]
                assert len(victims) <= 2 and set(victims) <= allowed
                assert 1 <= t["work"] <= 1 + 5200 * len(victims)
                if t["accepted"]:
                    assert "gap" not in t["trial"]
                    assert t is job["trials"][-1]
                    touched.update(victims)
                    accepted += 1
                    if k not in sol["open"]:
                        confirmed.append(k)
    return dict(
        operations=work,
        trials=trials,
        accepted=accepted,
        confirmed=confirmed,
        edited=sorted(touched),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--placements", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--names", nargs="+")
    opt = p.parse_args()
    exe = opt.exe.resolve()
    source = opt.baseline / "summary.json"
    dataset = read(source)
    refs = dataset["references"]
    priors = {r["case"]: r for r in dataset["cases"]}
    names = opt.names or sorted(priors)
    assert (
        names and len(set(names)) == len(names) and len(priors) == len(dataset["cases"])
    )
    if not opt.names:
        assert set(names) == {
            p.parent.name for p in opt.placements.glob("*/request.json")
        }
    counts = Counter()
    report = dict(
        exe=sha(exe),
        baseline=sha(source),
        references=refs,
        cases=[],
        measured=False,
        qualified=False,
    )
    for name in names:
        prior = priors[name]
        src = opt.placements / name / "request.json"
        assert sha(src) == prior["source_sha256"]
        base = opt.baseline / name
        original = read(base / "request.json")
        assert original == read(src) | dict(
            bus_access="cluster_match",
            bus_recover=True,
            bus_control_layer=3,
            bus_mesh=True,
            detail=True,
            bus_domains={"references": refs},
        )
        assert "routes" not in original and "test_mesh" not in original
        assert (
            len(original["board"]["parts"]) == 173
            and len(original["board"]["pairs"]) == 90
        )
        assert (
            original["board_limit"] == 1500000 and original["board"]["budget"] == 30000
        )
        old = read(base / "solution.json")
        assert all(old[k] == prior[k] for k in ("connected", "open", "expanded"))
        q = original | {"bus_domains": original["bus_domains"] | {"remap": True}}
        if not report["cases"]:
            report["guards"] = guards(q, old, exe)
        path = opt.out / name
        save(path / "request.json", q)
        sol = run(q, strict=False, exe=exe)
        save(path / "solution.json", sol)
        row = verify(q, sol, exe, path)
        rails = targets(sol, refs)
        assert rails == targets(old, refs)
        before = condition(prior, rails, refs)
        assert before == prior["after"]
        after = condition(row, rails, refs)
        domain = sol["diagnostic"]["domains"]
        assert domain["power"] == sorted(rails) and domain["references"] == sorted(refs)
        for k in ("power_ok", "reference_ok", "power_open", "reference_open"):
            assert domain[k] == after[k]
        assert domain["joint_with_reference"] == after["joint"]
        remap = verify_remap(sol)
        row["counterexamples"] = negative(q, sol, exe)
        delta = row["connected"] - prior["connected"]
        counts["better" if delta > 0 else "worse" if delta < 0 else "tie"] += 1
        for step, data, state in [("before", prior, before), ("after", row, after)]:
            for key in ("power_ok", "reference_ok", "power_and_reference", "joint"):
                counts[f"{step}_{key}"] += int(state[key])
            counts[f"{step}_timing_planes_pairs"] += int(covers(data))
            counts[f"{step}_planes"] += int(data["groups"]["plane"]["accepted"] == 2)
            for k in ("expanded", "connected", "full"):
                counts[f"{step}_{k}"] += int(data[k])
        for key in ("operations", "trials", "accepted"):
            counts[key] += remap[key]
        counts["confirmed"] += len(remap["confirmed"])
        row.update(
            case=name,
            source_sha256=sha(src),
            prior_connected=prior["connected"],
            before=before,
            after=after,
            delta=delta,
            remap=remap,
            gained=sorted(set(prior["open"]) - set(row["open"])),
            lost=sorted(set(row["open"]) - set(prior["open"])),
            previous_work=prior["expanded"],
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
            remap["accepted"],
            len(remap["confirmed"]),
            flush=True,
        )


if __name__ == "__main__":
    main()
