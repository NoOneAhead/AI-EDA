"""Check dependent assemblies and each node contract before reusing any parent evidence."""

from copy import deepcopy

from common_017 import EXE, OUT, Probe, digest, family, go, read, write


def run():
    data = read(OUT / "eco.json")
    assert data["engine"] == digest(EXE)
    runs = read(OUT / "products.json")["runs"]
    changes = data["changes"]
    checks = []
    for name, run in runs.items():
        pending = {k: v for k, v in changes.items() if name in v["pending"]}
        if not pending:
            continue
        spec = run["request"]
        # Use only the effective product or the node. The parent evidence
        # cannot be substituted for a new shared board or DNP release.
        if name.startswith("common-"):
            design = dict(product=spec["product"], trial=0)
            scope = "populated electrical design before shared-PCB projection"
        elif name == "cluster":
            design = dict(
                product=spec["product"],
                trial=read(OUT / "cluster/system.json")["node_trials"][-1]["trial"],
            )
            scope = "one repeated node before global planes"
        else:
            design = dict(spec["design"], trial=run["summary"]["selected"])
            scope = "controller"
        p = Probe(EXE)
        try:
            a, w = family(p, op="search", design=design)
            assert w["ok"] and a["status"] == "review_required", (name, a)
            design["trial"] = a["selected"]
            for tag, item in pending.items():
                x = deepcopy(design)
                if tag == "resources":
                    if "product" in x:
                        x["product"]["reserve"] = [dict(unit="USART1")]
                    else:
                        x["firmware"]["units"].append("USART1")
                elif tag == "communication":
                    x["product"]["allow"]["transceiver"] = ["THVD1450DR"]
                else:
                    x.setdefault("definitions", {})[item["module"]] = item[
                        "replacement"
                    ]
                q = dict(op="build", design=x)
                warm, w = family(p, **q, preview=True, base=a["rev"])
                cold, c = go(q)
                if w["ok"]:
                    same = bool(cold) and all(
                        warm[k] == cold[k]
                        for k in ("rev", "geometry", "status", "pi", "nets", "vias")
                    )
                else:
                    same = cold is None and warm.get("code", "E_") in c.get("error", "")
                assert (
                    family(p, op="query", field="/geometry_hash")[0]["rev"] == a["rev"]
                )
                checks.append(
                    dict(
                        product=name,
                        scope=scope,
                        eco=tag,
                        trial=a["selected"],
                        base=a["rev"],
                        same=same,
                        warm=warm,
                        cold=cold or c.get("error"),
                        warm_ms=w["ms"],
                        cold_ms=c["ms"],
                        parent_verified=False,
                    )
                )
                print(name, tag, same, warm["status"], flush=True)
        finally:
            p.close()
    assert all(x["same"] for x in checks)
    assert {(r["product"], r["eco"]) for r in checks} == {
        (name, k) for k, item in changes.items() for name in item["pending"]
    }
    data["dependent_preflight"] = checks
    write(OUT / "eco.json", data)


if __name__ == "__main__":
    run()
