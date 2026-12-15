"""Re-run v0.28 checks on a new binary without changing historical inputs or evidence."""

import sys
from collections import Counter

import cases_028 as cases
from acceptance_029 import BASE, PE, OUT, frozen, read, save, sha
from common_024 import run


def replay():
    boards = {}
    for k in ["F", "F/revised", "F/follow", "G"]:
        d = BASE / k
        result = run(read(d / "system.json"))
        assert result == read(d / "erc.json"), k
        saved = read(d / "faults.json")
        observed = run(saved["request"])
        assert observed == saved["result"] and len(observed["rows"]) == 513, k
        boards[k] = dict(erc=result.get("ok"), faults=observed["summary"])
        if (d / "requirements.json").exists():
            req = read(d / "requirements.json")
            verdict = run(req)
            assert verdict == read(d / "verification.json"), k
            boards[k]["qualification"] = verdict["summary"]["status"]
        print(k, boards[k].get("qualification"), len(observed["rows"]), flush=True)
    samples = {}
    for name, n in (("original", 648), ("thick", 1080)):
        q = dict(
            op="sample_audit",
            expected=n,
            accuracy_a=0.1,
            points=read(BASE / "A" / f"{name}.json"),
            detail=True,
        )
        s = run(q)["summary"]
        old = read(BASE / "A/audit.json")[name]
        samples[name] = {
            k: s[k] for k in ("total", "valid", "combined", "simultaneous", "rejected")
        }
        assert all(s[k] == old[k] for k in samples[name])
    q = read(cases.P / "repair.json")
    branches = run(q)["branches"]
    assert branches
    for b in branches:
        new = run(
            dict(
                op="repair", state=q["state"], transaction=b["transaction"], detail=True
            )
        )
        assert new["state"] == b["state"]
        undo = run(
            dict(
                op="repair",
                state=new["state"],
                transaction=new["rollback"],
                detail=True,
            )
        )
        assert undo["state"] == q["state"]
    return dict(boards=boards, samples=samples, transactions=len(branches))


def targeted():
    assert cases.O.resolve() == BASE.resolve()
    cases.observations.clear()
    cases.fault()
    cases.numerical()
    cases.engineering()
    rows = cases.observations
    old = read(BASE / "cases.json")
    keys = {(x["group"], x["key"]) for x in rows}
    assert keys == {(x["group"], x["key"]) for x in old["rows"]}
    assert len(keys) == old["total"] == len(rows)
    bad = [x for x in rows if not x["passed"]]
    print("v028 checks", len(keys), "failed", len(bad), flush=True)
    return dict(total=len(rows), groups=Counter(x["group"] for x in rows), failures=bad)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 1:
        raise RuntimeError("run with assertions enabled and no arguments")
    frozen()
    results = dict(engine=sha(PE), replay=replay(), cases=targeted())
    save(OUT / "history.json", results)
    assert not results["cases"]["failures"]
