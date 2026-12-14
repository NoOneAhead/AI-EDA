"""Replay the additional declared stack through the same frozen primitives."""

from freeze_027 import lock
from system_027 import *


def run_option():
    assert lock() == read(O / "freeze-before.json")
    p = O / "F"
    req = dict(read(P / "requirements.json"), **read(P / "F.json"))
    opt = read(P / "F-options.json")
    c = opt["choice"]
    z = plans(req)
    z["choices"].append(c)
    design_ir = design(req, c, opt["variant"])
    q = dict(
        op="hardware_synthesize",
        budget=z,
        requirements=req,
        variants=[dict(id=c["id"], system=design_ir)],
        detail=True,
    )
    v = run(q)
    save(p / "additional.json", dict(request=q, result=v))
    assert v["ok"]
    save(p / "system.json", design_ir)
    a = revised(
        design_ir["boards"][0]["text"],
        c["gate_ohm"],
        req["external_emf_factor"],
        req["external_dead_ns"],
    )
    a["reservoir"].update(
        c_f=c["bulk_f"], esr_ohm=0.035 / c["cap_count"], parallel=c["cap_count"]
    )
    d = p / "feedback"
    rows = feedback(a, d, req["bus_envelope_a"], req["ambient_c"])
    if rows[-1].get("converged"):
        deliver(design_ir, p, d, O / "D")
    else:
        save(p / "blocked.json", rows)
    previous = read(P / "assembly.json")["boards"][0]
    fresh = design_ir["boards"][0]
    save(
        p / "changes.json",
        dict(
            requirements=read(P / "F.json"),
            added={k: v for k, v in fresh["bom"].items() if k not in previous["bom"]},
            fixed=fresh["ports"] == previous["ports"],
            history=rows,
        ),
    )
    after = lock()
    assert read(O / "freeze-before.json") == after
    save(O / "freeze-after.json", after)


if __name__ == "__main__":
    run_option()
