"""Trial stricter reference policies, retaining every rejected candidate.
Exercise space queries and rollback in an independent, persistent MCP process.
"""
import json
from pathlib import Path
import sys

from bench_040 import Probe, ROOT


def audit(exe):
    source = (ROOT / "examples/f405.board").read_text(encoding="utf-8")
    hard = source.replace("priority=90 max_vias=0", "priority=90 max_vias=0 ref=L2")
    trials = {}
    probe = Probe(exe)
    try:
        for name, text in [("HSE", hard), ("HSE_SCK", hard.replace("priority=50 max_vias=4",
                                                                  "priority=50 max_vias=4 ref=L2"))]:
            trials[name] = probe.call("explore", code=text, count=8)[0]
        extra = hard.replace("path SCK priority=50 max_vias=4",
                             "path SCK,SCK_SRC priority=50 max_vias=4 ref=L2")
        trials["HSE_both_sides_SCK"] = probe.call("explore", code=extra, count=8)[0]
        trials["repair"] = probe.call("inspect", topic="space", query={
            "op": "repair", "trials": 6, "code": source.replace("variant = 1", "variant = 0")})[0]
        original = (ROOT / "examples/stm32.board").read_text(encoding="utf-8")
        other = (ROOT / "examples/stm32-4.board").read_text(encoding="utf-8")
        initial, status = probe.call("eval", code=original)
        assert status["ok"]
        before = initial["rev"]
        want = dict(freeze=[f"J{i}" for i in range(1, 8)], objective="vias", limit=3, trials=18)
        for query in [dict(op="compare", code=other), dict(op="optimize", **want),
                      dict(op="hotspots", objective="changed_nets", limit=3, trials=6),
                      dict(op="net", net="GND"), dict(op="near", part="U1", radius_um=800),
                      dict(op="region", net="TX", box_um=[10000, 20000, 18000, 24000]),
                      dict(op="distance", net="GND", other="V33"),
                      dict(op="via", net="GND", at_um=[21000, 14000])]:
            data, item = probe.call("inspect", topic="space", query=query)
            assert item["ok"] and data["rev"] == before, data
            trials[query["op"]] = dict(data=data, transfer=item)
        probe.call("tx", action="checkpoint", base=before, tag="original")
        result, status = probe.call("eval", base=before, optimize=want, delta=True)
        assert status["ok"], result
        trials["apply"] = result
        if result["rev"] > before:
            assert result["constraints"]["hard"] == "pass"
            assert not set(result["delta"]["parts"]).intersection(want["freeze"])
            probe.call("tx", action="rollback", tag="original", base=result["rev"])
        assert probe.call("inspect", topic="source")[0]["code"] == original
        trials["verified_source_restored"] = True
        now = probe.call("inspect", topic="source")[0]["rev"]
        four, work = probe.call("eval", base=now, code=other)
        assert work["ok"]
        tag = "four"
        probe.call("tx", action="checkpoint", tag=tag, base=four["rev"])
        opts = dict(want, trials=48)
        response, status = probe.call("eval", base=four["rev"], optimize=opts, delta=True)
        assert status["ok"]
        trials["four_layer_optimization"] = response
        if response["rev"] > four["rev"]:
            assert not set(response["delta"]["parts"]).intersection(opts["freeze"])
            assert response["constraints"]["hard"] == "pass"
            probe.call("tx", action="rollback", tag=tag, base=response["rev"])
        assert probe.call("inspect", topic="source")[0]["code"] == other
    finally:
        probe.close()
    return trials


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("requires assertions")
    print(json.dumps(audit(Path(sys.argv[1]).resolve()), indent=2))
