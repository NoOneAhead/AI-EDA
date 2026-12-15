"""Replay opt-in augmenting transactions on frozen complete boards or terminated coupons."""

from collections import Counter
from pathlib import Path
from copy import deepcopy
import argparse
from common_024 import read, run, save, sha
from ddr_access_043 import verify, negative
from ddr_lanes_045 import covers
from ddr_domains_048 import targets, condition
from ddr_domain_transfer_048 import check


def guards(q, old, exe):
    d = q["bus_domains"]
    checks = {}
    for key, change in [
        ("typo", {"bus_domains": d | {"augmnt": True}}),
        ("null", {"bus_domains": d | {"augment": None}}),
        ("numeric", {"bus_domains": d | {"augment": 1}}),
        ("string", {"bus_domains": d | {"augment": "false"}}),
        ("bad_ref", {"bus_domains": d | {"references": ["bad-unknown-rail"]}}),
        ("no_mesh", {"bus_mesh": False}),
        ("wrong_solver", {"solver": "adaptive"}),
        ("check", {"op": "check", "routes": []}),
    ]:
        value = run(q | {"board_limit": 0} | change, strict=False, exe=exe)
        assert value.get("error"), key
        checks[key] = value["error"]
    replay = run(q | {"bus_domains": d | {"augment": False}}, strict=False, exe=exe)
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


def verify_augmentation(old, sol):
    """Only a creditable, strictly monotone postpass satisfies this contract."""
    assert old["board"] == sol["board"] and old["pins"] == sol["pins"]
    d = sol["diagnostic"]
    assert d["captured"] == old["diagnostic"]["captured"]
    stages = [s for s in d["rounds"] if "augment" in s]
    assert len(stages) <= 1
    assert (
        d["rounds"][: len(old["diagnostic"]["rounds"])] == old["diagnostic"]["rounds"]
    )
    assert len(d["rounds"]) == len(old["diagnostic"]["rounds"]) + len(stages)
    work = Counter(d["work"])
    work.subtract(old["diagnostic"]["work"])
    assert min(work.values(), default=0) >= 0
    assert set(sol["open"]) <= set(old["open"])
    records = {r["net"]: r for r in sol["routes"]}
    prior = {r["net"]: r for r in old["routes"]}
    assert prior.keys() <= records.keys()
    assert len(records) == len(sol["routes"]) and len(prior) == len(old["routes"])
    changed = {k for k in prior if records[k] != prior[k]}
    added = records.keys() - prior.keys()
    assert added == set(old["open"]) - set(sol["open"])
    goals = d["domains"]
    mandatory = set(goals["power"] + goals["references"])
    protected = {n for a, z, _ in sol["board"]["pairs"] for n in (a, z)}
    protected.update(n for c in sol["board"]["coupled"] for n in c["nets"])
    assert changed.isdisjoint(protected) and added.isdisjoint(protected | mandatory)
    touched = set()
    won = set()
    bills = Counter()
    stats = Counter()
    errors = Counter()
    for stage in stages:
        assert (
            stage["cost"]
            == sum(job["work"] for job in stage["augment"])
            == sol["expanded"] - old["expanded"]
        )
        for j in stage["augment"]:
            stats["jobs"] += 1
            key = j["net"]
            assert key in old["open"] and key not in mandatory | protected
            terminals = [p for p in sol["pins"] if p["net"] == key]
            assert len(terminals) == 2 and all(p["array"] for p in terminals)
            assert len({p["id"].split(".")[0] for p in terminals}) == 2
            assert j["work"] == sum(t["cost"] for t in j["trials"])
            released = set()
            for t in j["trials"]:
                n = t["net"]
                assert n not in protected
                bills[n] += t["cost"]
                if "released" in t:
                    stats["proposed_paths"] += 1
                    assert len(t["released"]) <= 3
                    released.update(t["released"])
                elif "depth" in t:
                    assert t["result"] == "no_path"
                    stats["exhausted_searches"] += 1
                else:
                    assert n in mandatory
                    stats["tree_trials"] += 1
            if j["accepted"]:
                assert j["error"] == "" and key in added
                won.add(key)
                touched.update(released)
            elif j["error"]:
                stats["cold_reject"] += 1
                errors[j["error"].split("[")[0].strip()] += 1
            else:
                stats["not_inserted"] += 1
    assert changed <= touched and added == won
    assert bills == work and sum(bills.values()) == sol["expanded"] - old["expanded"]
    if not won:
        assert sol["routes"] == old["routes"]
    return dict(
        **stats,
        operations=sum(bills.values()),
        gained=sorted(won),
        edited=sorted(changed),
        edited_power=sorted(changed & mandatory),
        rejected=dict(errors),
    )


def counterexamples(old, result):
    # Test audit logic independently of the native output format guards.
    d = deepcopy(result)
    d["diagnostic"]["work"]["false_charge"] = 1
    bad = deepcopy(result)
    bad["routes"] = bad["routes"] + bad["routes"][:1]
    tests = {"extra_charge": d, "duplicate": bad}
    if set(old["open"]) != set(result["open"]):
        lie = deepcopy(result)
        lie["open"] = old["open"]
        tests["uncredited_gain"] = lie
    for key, d in tests.items():
        try:
            verify_augmentation(old, d)
        except AssertionError:
            continue
        raise AssertionError(key)
    return sorted(tests)


def measure(item, opt, q, old, sol, exe, path):
    audit = verify_augmentation(old, sol)
    if opt.coupons:
        after = check(q, sol, exe, path)
        diag = sol["diagnostic"]["domains"]
        assert (
            not diag["references"]
            and diag["reference_ok"] is None
            and diag["joint_with_reference"] is None
        )
        assert diag["power_open"] == after["missing_planes"]
        before = item["after"]
        assert before["nets"] == after["nets"] == 51
        row = dict(name=item["name"], before=before, after=after)
    else:
        row = verify(q, sol, exe, path)
        refs = q["bus_domains"]["references"]
        rails = targets(sol, refs)
        assert rails == targets(old, refs)
        prior = condition(item, rails, refs)
        assert prior == item["after"]
        state = condition(row, rails, refs)
        d = sol["diagnostic"]["domains"]
        assert d["power"] == sorted(rails) and d["references"] == sorted(refs)
        for key in ("power_ok", "reference_ok", "power_open", "reference_open"):
            assert d[key] == state[key]
        assert d["joint_with_reference"] == state["joint"]
        row["counterexamples"] = negative(q, sol, exe)
        before = item
        after = row
        row.update(
            case=item["case"],
            source_sha256=item["source_sha256"],
            before=prior,
            after=state,
        )
    delta = after["connected"] - before["connected"]
    assert delta == len(audit["gained"]) >= 0
    row.update(
        prior_connected=before["connected"],
        previous_work=before["expanded"],
        delta=delta,
        augment=audit,
        gained=audit["gained"],
        lost=[],
        audit_negatives=counterexamples(old, sol),
    )
    return row


def totals(rows, priors, coupons):
    counts = Counter()
    for row in rows:
        prev = priors[row["name" if coupons else "case"]]
        counts["better" if row["delta"] else "tie"] += 1
        for label, item, state in [
            ("before", prev, row["before"]),
            ("after", row, row["after"]),
        ]:
            if coupons:
                item = state
            else:
                counts[f"{label}_timing_planes_pairs"] += int(covers(item))
                for key in ("power_ok", "reference_ok", "power_and_reference"):
                    counts[f"{label}_{key}"] += int(state[key])
            counts[f"{label}_joint"] += int(state["joint"])
            counts[f"{label}_planes"] += int(
                not item["missing_planes"]
                if coupons
                else item["groups"]["plane"]["accepted"] == 2
            )
            for key in ("connected", "expanded", "full"):
                counts[f"{label}_{key}"] += int(item[key])
        audit = row["augment"]
        for key in (
            "jobs",
            "operations",
            "proposed_paths",
            "exhausted_searches",
            "tree_trials",
            "cold_reject",
            "not_inserted",
        ):
            counts[key] += audit.get(key, 0)
        for key in ("gained", "edited", "edited_power"):
            counts[key] += len(audit[key])
    assert counts["after_expanded"] - counts["before_expanded"] == counts["operations"]
    assert counts["after_connected"] - counts["before_connected"] == counts["gained"]
    return dict(counts, worse=0)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--placements", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--names", nargs="+")
    p.add_argument("--coupons", action="store_true")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--merge", nargs="+", type=Path)
    opt = p.parse_args()
    exe = opt.exe.resolve()
    source = opt.baseline / "summary.json"
    original = read(source)
    key = "name" if opt.coupons else "case"
    priors = {item[key]: item for item in original["cases"]}
    assert len(priors) == len(original["cases"]) == (16 if opt.coupons else 73)
    if opt.coupons:
        assert {n.rsplit("-", 1)[0] for n in priors if n.endswith("-180")} == {
            n.rsplit("-", 1)[0] for n in priors if n.endswith("-0")
        }
    else:
        assert opt.placements and set(priors) == {
            p.parent.name for p in opt.placements.glob("*/request.json")
        }
    assert 0 <= opt.shard < opt.shards
    names = opt.names or sorted(priors)
    assert len(names) == len(set(names)) and set(names) <= set(priors)
    names = names[opt.shard :: opt.shards]
    assert names
    report = dict(
        exe=sha(exe),
        baseline=sha(source),
        cases=[],
        measured=False,
        qualified=False,
        coupons=opt.coupons,
        complete_matrix=False,
    )
    if not opt.coupons:
        report["references"] = original["references"]
    rows = report["cases"]
    if opt.merge:
        assert not opt.names and opt.shards == 1
        combined = {}
        for folder in opt.merge:
            other = read(folder / "summary.json")
            assert all(other[k] == report[k] for k in ["exe", "baseline", "coupons"])
            assert other["counts"] == totals(other["cases"], priors, opt.coupons)
            report.setdefault("guards", other["guards"])
            for row in other["cases"]:
                name = row[key]
                assert name not in combined
                for filename in ("solution", "request"):
                    assert row[filename + "_sha256"] == sha(
                        folder / name / (filename + ".json")
                    )
                report.setdefault("shards", {})[name] = folder.name
                combined[name] = row
        assert set(combined) == set(priors)
        rows.extend(combined[k] for k in sorted(combined))
    else:
        for name in names:
            prior = priors[name]
            base = opt.baseline / name
            req = read(base / "request.json")
            assert (
                "routes" not in req and req["op"] == "solve" and req["solver"] == "bus"
            )
            assert (
                req["bus_mesh"]
                and req["bus_recover"]
                and req["bus_access"] == "cluster_match"
            )
            assert req["board_limit"] == 1500000 and req["board"]["budget"] == 30000
            if opt.coupons:
                assert req["bus_domains"] == {"remap": True}
            else:
                src = opt.placements / name / "request.json"
                assert sha(src) == prior["source_sha256"]
                assert req == read(src) | dict(
                    bus_access="cluster_match",
                    bus_recover=True,
                    bus_control_layer=3,
                    bus_mesh=True,
                    detail=True,
                    bus_domains={"references": original["references"], "remap": True},
                )
                assert (
                    len(req["board"]["parts"]) == 173
                    and len(req["board"]["pairs"]) == 90
                )
            old = read(base / "solution.json")
            before = prior["after"] if opt.coupons else prior
            assert all(old[k] == before[k] for k in ("expanded", "open", "connected"))
            q = req | {"bus_domains": req["bus_domains"] | {"augment": True}}
            if not rows:
                report["guards"] = guards(q, old, exe)
            path = opt.out / name
            save(path / "request.json", q)
            sol = run(q, strict=False, exe=exe)
            save(path / "solution.json", sol)
            row = measure(prior, opt, q, old, sol, exe, path)
            row.update(
                request_sha256=sha(path / "request.json"),
                solution_sha256=sha(path / "solution.json"),
                old_sha256=sha(base / "solution.json"),
            )
            rows.append(row)
            report["counts"] = totals(rows, priors, opt.coupons)
            save(opt.out / "summary.json", report)
            print(
                name,
                sol["connected"],
                row["delta"],
                sol["expanded"],
                row["gained"],
                row["after"]["joint"],
                flush=True,
            )
    report["counts"] = totals(rows, priors, opt.coupons)
    report["complete_matrix"] = len(rows) == len(priors)
    save(opt.out / "summary.json", report)
    print(report["counts"], flush=True)


if __name__ == "__main__":
    main()
