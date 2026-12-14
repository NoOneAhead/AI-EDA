"""Run isolated module upgrades through the actual solver. Never write to the device library."""

from copy import deepcopy
from pathlib import Path

from common_016 import product
from common_017 import (
    EXE,
    OUT,
    Probe,
    definition,
    digest,
    example,
    family,
    frozen,
    go,
    read,
    result,
    write,
)


def qualification():
    original = product("D")
    request = example("industry")
    blocked = result(dict(op="solve", product=original), "system")
    assert blocked["status"] == "blocked" and len(blocked["gaps"]) == 5
    assert original == read(request["parent"])
    items = {x["id"]: x for x in request["modules"]}
    assert (
        len(items) == 6
        and items["input24"]["requirement"]["nominal_v"] == original["vin_v"]
    )
    assert items["current"]["requirement"]["ma"] == original["input"]["current_ma"]
    assert items["voltage"]["requirement"]["v"] == original["input"]["voltage_v"]
    assert items["buck"]["requirement"]["output_v"] == original["rail_v"]
    missing = {}
    for k, m in items.items():
        assert (
            len(m["ports"]) >= 2
            and len(m["verification"]) >= 3
            and m["thermal"]["model"]
        )
        checks = {
            "rated_limits": m["rating_limits"],
            "MPN": m["qualified_mpn"],
            "thermal": m["thermal"]["parameters"],
            "evidence": m["evidence"],
        }
        missing[k] = [n for n, v in checks.items() if not v]
        assert missing[k] and m["status"] == "blocked"
    c = example("replacement")
    assert c["old"] == definition("mcu")["parts"][-1]["mpn"]
    height = read("library/system/envelopes.json")[c["old"]]["dimensions"][2][-1]
    assert c["old_height_mm"] == height / 1000
    new = c["nominal_mm"][2] + c["tolerance_mm"][2]
    assert new > height / 1000 and c["min_effective_uf_at_3v3"] is None
    assert not c["supply_qualified"] and not c["qualified"]
    assert not Path("library", c["part_no"] + ".json").exists()
    return dict(
        industrial=blocked,
        missing=missing,
        capacitor=dict(candidate=c, max_mm=new, eligible=False),
    )


def proposals():
    def change(k, index, mpn):
        a = definition(k)
        a["parts"][index]["mpn"] = mpn
        return a

    yield "filter", "feedback", change("feedback", 1, "ERA6AEB473V")
    yield "capacitor", "mcu", change("mcu", -1, example("replacement")["part_no"])
    yield "bias", "reference", change("reference", 2, "C2012X7R1C225K085AB")
    yield "resources", "mcu", None
    yield "communication", "rs485", None
    yield "header", "input", change("input", 0, "TSW-103-07-G-D")
    yield (
        "power",
        "ldo",
        dict(definition("ldo"), version="1.0.1", limits={"rating_review": "pending"}),
    )
    yield (
        "test",
        "scanner",
        dict(definition("scanner"), test=definition("scanner")["test"] + ["SWCLK"]),
    )
    variant = definition("mount")
    variant["holes"][0]["guard"] += 500
    yield "mounts", "mount", variant
    yield "incompatible", "ldo", dict(definition("ldo"), version="2.0.0")


def run():
    frozen()
    info = read(OUT / "engineering.json")
    dep = info["dependencies"]
    products = result(example("products"))
    data = dict(
        engine=digest(EXE), qualification=qualification(), changes={}, comparisons=[]
    )
    branches = data["changes"]
    for tag, k, v in proposals():
        rec = branches[tag] = dict(module=k, depends=dep[k], attempted=[])
        if v is not None:
            rec["compatibility"] = result(dict(op="compare", a=definition(k), b=v))
            rec["replacement"] = v
    pool = {k: dict(product=v) for k, v in products.items()}
    for k in ["gateway", "independent"]:
        pool[k] = example(k)["design"]
    for k, source in pool.items():
        source["trial"] = info["results"][k]["trial"]
        p = Probe(EXE)
        try:
            base, cost = family(p, op="build", design=source)
            assert cost["ok"] and base["status"] == "review_required", (k, base)
            for tag, entry in branches.items():
                if k not in entry["depends"]:
                    continue
                d = deepcopy(source)
                if tag == "resources":
                    if "product" not in d:
                        continue
                    d["product"]["reserve"] = [dict(unit="USART1")]
                elif tag == "communication":
                    if "product" in d:
                        d["product"]["allow"]["transceiver"] = ["THVD1450DR"]
                    else:
                        line = next(
                            x
                            for x in d["definitions"][d["module"]]["instances"]
                            if x["module"] == "rs485"
                        )
                        line["params"]["driver"] = (
                            "THVD1450DR"
                            if line["params"]["driver"] == "THVD1410DR"
                            else "THVD1410DR"
                        )
                else:
                    d.setdefault("definitions", {})[entry["module"]] = entry[
                        "replacement"
                    ]
                entry["attempted"].append(k)
                q = dict(op="build", design=d)
                warm, w = family(p, **q, base=base["rev"], preview=True)
                cold, c = go(q)
                after = family(p, op="query", field="/geometry_hash")[0]
                assert (
                    after["rev"] == base["rev"] and after["value"] == base["geometry"]
                )
                if w["ok"]:
                    same = bool(cold) and all(
                        warm[t] == cold[t]
                        for t in ("geometry", "rev", "nets", "vias", "status", "pi")
                    )
                    detail = {
                        a: warm[a]
                        for a in (
                            "status",
                            "changed",
                            "changed_instances",
                            "hits",
                            "executed",
                            "reused",
                            "geometry",
                            "rev",
                        )
                    }
                    detail["board_changed"] = warm["geometry"] != base["geometry"]
                else:
                    same = cold is None and warm.get("code", "E_") in c.get("error", "")
                    detail = dict(
                        status="rejected", cause=warm["error"], cold=c.get("error")
                    )
                row = dict(
                    product=k,
                    eco=tag,
                    isolated=True,
                    same=same,
                    warm_ms=w["ms"],
                    cold_ms=c["ms"],
                    **detail,
                )
                data["comparisons"].append(row)
                print(k, tag, same, row["status"], flush=True)
                write(OUT / "eco.json", data)
        finally:
            p.close()
    for tag, e in branches.items():
        e["pending"] = sorted(set(e["depends"]) - set(e["attempted"]))
        assert len(e["attempted"]) >= 2
    rows = data["comparisons"]
    write(OUT / "eco.json", data)
    assert all(r["same"] for r in rows)
    assert all(
        r["status"] == "rejected"
        for r in rows
        if r["eco"] in ("capacitor", "incompatible")
    )


if __name__ == "__main__":
    run()
