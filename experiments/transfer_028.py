"""Freeze the entire generator and rule set before accepting the new contract."""

from cam_028 import *
from boundaries_028 import bank
from common_024 import EXE


def freeze():
    files = [
        Path("Cargo.toml"),
        Path("Cargo.lock"),
        P / "rules.json",
        P / "dependencies.json",
        *Path("src").rglob("*.rs"),
        *LIB.glob("*.json"),
    ]
    for n in [
        "baseline",
        "boards",
        "loop",
        "search",
        "complete",
        "voltage",
        "improved",
        "refine",
        "boundaries",
        "transfer",
        "cam",
        "fault",
    ]:
        files.append(Path(f"experiments/{n}_028.py"))
    m = dict(files={p.as_posix(): sha(p) for p in sorted(files)})
    return m


def lock():
    p = O / "freeze-before.json"
    if p.exists():
        assert freeze() == read(p)
    else:
        assert not (P / "new.json").exists()
        save(p, freeze())


def verify_lock():
    assert freeze() == read(O / "freeze-before.json")
    save(O / "freeze-after.json", freeze())


def top():
    lock()
    d = O / "G"
    profile = read(P / "new.json")
    old = read(O / "F/voltage/choice.json")["state"]
    r = dict(R, **profile["requirements"])

    def test(k):
        q = bank(r["regeneration_j"], k, profile["repeat"], initial=r["max_v"])
        q.update(max_v=profile["ceiling_v"])
        v = run(q)
        return verify(
            dict(max_v=q["max_v"]),
            dict(storage=v["summary"]),
            [
                binding(
                    "max_v",
                    "bus",
                    "storage",
                    "max",
                    "V",
                    "storage",
                    "/peak_v",
                    source="new.json",
                    parts=["CBUS"],
                    ports=["BUS"],
                )
            ],
        ), dict(request=q, result=v)

    baseline, info = test(old["caps"])
    save(d / "baseline.json", info)
    req = proposal(old, baseline)
    candidates = run(req)
    save(d / "repairs.json", dict(request=req, result=candidates))
    opts = []
    branches = {}
    for item in candidates["branches"]:
        state = apply(old, item)
        k = state["caps"]
        path = d / "trials" / item["candidate"]
        b, c = board(**state)
        s = assemble_pair(r, b, c)
        s["assembly"].update(mounting_holes=state["fixture"])
        save(path / "system.json", s)
        check = run(s, strict=False)
        save(path / "erc.json", check)
        q, v = test(k)
        save(path / "storage.json", v)
        if not check.get("ok"):
            continue
        branches[item["candidate"]] = (s, state)
        opts.append(
            dict(
                id=item["candidate"],
                verification=q,
                metrics=dict(count=k, peak=v["result"]["summary"]["peak_v"]),
            )
        )
    winner = select(d / "rank.json", opts, ["count", "peak"])
    s, state = branches[winner]
    save(d / "choice.json", dict(id=winner, state=state))
    save(d / "system.json", s)
    save(d / "erc.json", run(s))
    q = convert(
        read(D / "graph-24-1/60.4/0/request.json"),
        s["boards"][0]["text"],
        state["sense"],
        state["caps"],
    )
    q.update(bus_v=r["max_v"])
    q["pss"]["initial"] = initial(
        read(O / "F/voltage" / str(state["gate"]) / "result.json")
    )
    p = d / "cases" / profile["requirements"]["id"]
    hist = feedback(q, p, state["entry"], meshes[1], aux_losses)
    assert hist[-1]["converged"]
    v = read(end(p) / "result.json")
    save(
        d / "samples.json", audit(list(samples(profile["requirements"]["id"], v)), 108)
    )
    from fault_028 import coupled

    coupled(d)
    integrate(d, p)
    verify_lock()


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
