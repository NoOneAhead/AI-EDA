"""Compare matched-bus aperture transfers against the frozen .50 routes."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import argparse
from common_024 import read, run, save, sha
from ddr_access_043 import negative, verify
from ddr_domain_transfer_048 import check
from ddr_domains_048 import condition, targets
from ddr_lanes_045 import covers


def guard(q, old, exe):
    d = q["bus_domains"]
    observed = {}
    for name, bad in [
        ("typo", {"transffer": True}),
        ("null", {"transfer": None}),
        ("number", {"transfer": 1}),
        ("string", {"transfer": "true"}),
        ("disabled_parent", {"augment": False}),
        ("invalid_ref", {"references": ["__invalid__"]}),
    ]:
        v = run(q | {"board_limit": 0, "bus_domains": d | bad}, strict=False, exe=exe)
        assert v.get("error"), name
        observed[name] = v["error"]
    off = run(q | {"bus_domains": d | {"transfer": False}}, strict=False, exe=exe)
    assert all(
        off[k] == old[k]
        for k in ("routes", "diagnostic", "expanded", "open", "coupled")
    )
    observed["preserved"] = True
    for cap in (0, 1, 10000):
        v = run(q | {"board_limit": cap}, strict=False, exe=exe)
        assert (
            not v["ok"]
            and sum(v["diagnostic"]["work"].values()) == v["expanded"] <= cap
        )
        observed[f"cap_{cap}"] = v["expanded"]
    return observed


def audit(old, new):
    a, b = old["diagnostic"], new["diagnostic"]
    stages = b["rounds"][len(a["rounds"]) :]
    assert b["rounds"] == a["rounds"] + stages and len(stages) <= 1
    original = {r["net"]: r for r in old["routes"]}
    routes = {r["net"]: r for r in new["routes"]}
    assert len(routes) == len(new["routes"]) and original.keys() <= routes.keys()
    assert set(new["open"]) <= set(old["open"])
    gained = set(old["open"]) - set(new["open"])
    assert gained == routes.keys() - original.keys()
    changed = {n for n, r in original.items() if r != routes[n]}
    d = b["domains"]
    controlled = {n for x, y, _ in new["board"]["pairs"] for n in (x, y)}
    controlled.update(n for c in new["board"]["coupled"] for n in c["nets"])
    power = set(d["power"] + d["references"])
    planes = set(d["planes"])
    assert (gained | changed).isdisjoint(controlled)
    assert gained.isdisjoint(power) and (changed & power) <= planes
    due = Counter(b["work"])
    due.subtract(a["work"])
    assert min(due.values(), default=0) >= 0
    bills = Counter()
    claimed = set()
    allowed = set()
    stats = Counter()
    shifts = []
    for stage in stages:
        assert stage["cost"] == sum(t["work"] for t in stage["transfer"])
        for task in stage["transfer"]:
            k, n = task["net"], task["plane"]
            assert n in planes and n not in old["open"]
            assert k in old["open"] and k not in controlled | power
            assert (
                0
                <= task["spans"] + task["probes"]
                <= task["work"]
                == sum(task["charges"].values())
            )
            assert controlled.isdisjoint(task["charges"])
            bills.update(task["charges"])
            stats.update(jobs=1, spans=task["spans"], probes=task["probes"])
            winners = [e for e in task["events"] if e.get("accepted")]
            assert len(winners) == int(task["accepted"])
            if winners:
                event = winners[0]
                assert k not in claimed and event["donor"] in original
                assert event["donor"] not in controlled | power
                claimed.add(k)
                allowed.update((n, event["donor"]))
                shifts.append(dict(net=k, plane=n, **event))
            else:
                stats["rejected"] += 1
    assert gained == claimed and changed <= allowed
    assert due == bills and sum(due.values()) == new["expanded"] - old["expanded"]
    if not gained:
        assert new["routes"] == old["routes"]
    return dict(
        gained=sorted(gained),
        changed=sorted(changed),
        shifts=shifts,
        extra=sum(due.values()),
        **stats,
    )


def tamper(old, new):
    fake = deepcopy(new)
    fake["diagnostic"]["work"]["extra"] = 1
    dup = deepcopy(new)
    dup["routes"].extend(new["routes"][:1])
    tests = dict(charges=fake, duplicate=dup)
    if old["open"] != new["open"]:
        revoked = deepcopy(new)
        revoked["open"] = old["open"]
        tests["gain"] = revoked
    for k, test in tests.items():
        try:
            audit(old, test)
        except AssertionError:
            continue
        raise AssertionError(k)
    return sorted(tests)


def count(rows, priors, key, coupons):
    stats = Counter()
    for row in rows:
        stats["better" if row["delta"] else "tie"] += 1
        for k in ("jobs", "spans", "probes", "rejected", "extra"):
            stats[k] += row["transfer"].get(k, 0)
        for label, r in (("before", priors[row[key]]), ("after", row)):
            state = r["after"]
            rec = state if coupons else r
            for k in ("connected", "expanded", "full"):
                stats[f"{label}_{k}"] += int(rec[k])
            stats[f"{label}_joint"] += int(state["joint"])
            stats[f"{label}_planes"] += int(
                not rec["missing_planes"]
                if coupons
                else rec["groups"]["plane"]["accepted"] == 2
            )
            if not coupons:
                stats[f"{label}_timing_planes_pairs"] += int(covers(rec))
                stats[f"{label}_power_and_reference"] += int(
                    state["power_and_reference"]
                )
    assert stats["after_expanded"] - stats["before_expanded"] == stats["extra"]
    assert stats["after_connected"] - stats["before_connected"] == sum(
        row["delta"] for row in rows
    )
    return dict(stats, worse=0)


def measure(q, old, sol, prev, coupons, exe, target):
    test = audit(old, sol)
    if coupons:
        data = check(q, sol, exe, target)
        assert sol["diagnostic"]["domains"]["reference_ok"] is None
        assert data["nets"] == prev["after"]["nets"] == 51
        row = dict(name=prev["name"], before=prev["after"], after=data)
        delta = data["connected"] - prev["after"]["connected"]
    else:
        row = verify(q, sol, exe, target)
        refs = q["bus_domains"]["references"]
        rails = targets(sol, refs)
        assert rails == targets(old, refs)
        assert condition(prev, rails, refs) == prev["after"]
        state = condition(row, rails, refs)
        d = sol["diagnostic"]["domains"]
        assert d["joint_with_reference"] == state["joint"]
        for k in ("power_open", "power_ok", "reference_open", "reference_ok"):
            assert d[k] == state[k]
        row.update(
            case=prev["case"],
            before=prev["after"],
            after=state,
            source_sha256=prev["source_sha256"],
            counterexamples=negative(q, sol, exe),
        )
        delta = row["connected"] - prev["connected"]
    assert delta == len(test["gained"])
    row.update(delta=delta, transfer=test, lost=[], audit_negatives=tamper(old, sol))
    return row


def main():
    p = argparse.ArgumentParser()
    for k in ("baseline", "out", "exe"):
        p.add_argument("--" + k, required=True, type=Path)
    p.add_argument("--names", nargs="+")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--merge", type=Path, nargs="+")
    opt = p.parse_args()
    base = opt.baseline / "summary.json"
    prev = read(base)
    coupons = prev["coupons"]
    total = 16 if coupons else 73
    key = "name" if coupons else "case"
    priors = {v[key]: v for v in prev["cases"]}
    names = opt.names or sorted(priors)
    assert 0 <= opt.shard < opt.shards
    assert len(priors) == len(prev["cases"]) <= total
    assert set(names) <= set(priors) and len(set(names)) == len(names)
    names = names[opt.shard :: opt.shards]
    assert names
    exe = opt.exe.resolve()
    report = dict(
        baseline=sha(base),
        exe=sha(exe),
        cases=[],
        coupons=coupons,
        complete_matrix=False,
        measured=False,
        qualified=False,
    )
    rows = report["cases"]
    if not coupons:
        report["references"] = prev["references"]
    if opt.merge:
        assert not opt.names and opt.shards == 1
        seen = {}
        for root in opt.merge:
            shard = read(root / "summary.json")
            assert all(shard[k] == report[k] for k in ("baseline", "exe", "coupons"))
            assert shard["counts"] == count(shard["cases"], priors, key, coupons)
            report.setdefault("guards", shard["guards"])
            for row in shard["cases"]:
                name = row[key]
                assert name in priors and name not in seen
                for item in ("request", "solution"):
                    assert row[item + "_sha256"] == sha(root / name / (item + ".json"))
                seen[name] = row
                report.setdefault("shards", {})[name] = root.name
        assert set(seen) == set(priors)
        rows.extend(seen[k] for k in sorted(seen))
    else:
        for name in names:
            item = priors[name]
            shard_index = prev.get("shards", {})
            if isinstance(shard_index, list):
                for group in shard_index:
                    path = (
                        opt.baseline / "_shards" / str(group["index"]) / "summary.json"
                    )
                    assert sha(path) == group["digest"]
                folder = opt.baseline / name
            else:
                folder = opt.baseline / shard_index.get(name, "") / name
            for label in ("request", "solution"):
                assert sha(folder / (label + ".json")) == item[label + "_sha256"]
            req = read(folder / "request.json")
            old = read(folder / "solution.json")
            assert (
                req["op"] == "solve" and "routes" not in req and req["solver"] == "bus"
            )
            assert req["board_limit"] == 1500000 and req["board"]["budget"] == 30000
            assert (
                req["bus_recover"]
                and req["bus_mesh"]
                and req["bus_access"] == "cluster_match"
            )
            domain = dict(remap=True, augment=True)
            if not coupons:
                assert (
                    len(req["board"]["parts"]) == 173
                    and len(req["board"]["pairs"]) == 90
                )
                domain["references"] = prev["references"]
            assert req["bus_domains"] == domain
            q = req | {"bus_domains": domain | dict(transfer=True)}
            if not rows:
                report["guards"] = guard(q, old, exe)
            target = opt.out / name
            save(target / "request.json", q)
            sol = run(q, strict=False, exe=exe)
            save(target / "solution.json", sol)
            row = measure(q, old, sol, item, coupons, exe, target)
            row.update(
                request_sha256=sha(target / "request.json"),
                solution_sha256=sha(target / "solution.json"),
                old_sha256=item["solution_sha256"],
            )
            rows.append(row)
            report["counts"] = count(rows, priors, key, coupons)
            save(opt.out / "summary.json", report)
            print(
                name,
                sol["connected"],
                row["delta"],
                sol["expanded"],
                row["transfer"]["gained"],
                flush=True,
            )
    report["counts"] = count(rows, priors, key, coupons)
    report["complete_matrix"] = len(rows) == total
    save(opt.out / "summary.json", report)
    print(report["counts"], flush=True)


if __name__ == "__main__":
    main()
