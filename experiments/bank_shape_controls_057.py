"""Adversarial geometry and provenance tests. No change to the incumbent or solver rerun."""

from copy import deepcopy
from pathlib import Path
from bank_pressure.selection import identity, select
from thermal_gate_055 import read
from supply_trials_056 import need
import bank_spread_057 as spread
import bank_outlet_057 as outlet
import bank_heat_057 as base


def controls(pkg, trials, reference, profile=None):
    src, obj, book = base.inputs(pkg, trials)
    before = identity(obj)
    rejected = {}
    passed = []

    def reject(name, fn, diagnostic):
        try:
            fn()
        except (ValueError, AssertionError, RuntimeError) as exc:
            need(diagnostic in str(exc), "unexpected diagnosis " + str(exc))
            rejected[name] = str(exc)[:180]
            return
        raise ValueError("false accept " + name)

    for j, (t, row) in enumerate(zip(obj["alternatives"], obj["layout"], strict=True)):
        x = select(t, row, "repair")
        a = x["access"]
        spread.guard(a, t)
        passed.append(
            dict(trial=row["trial"], board=a["key"], routes=identity(a["routes"]))
        )
    need(len({x["trial"] for x in passed}) == len(passed) == 4, "trial multiplicity")
    t = obj["alternatives"][0]
    row = obj["layout"][0]
    a = select(t, row, "repair")["access"]

    def damage(name, mutation, reason):
        z = deepcopy(a)
        mutation(z)
        reject(name, lambda: spread.guard(z, t), reason)

    damage(
        "polygon",
        lambda z: z["board"].update(outline=[[0, 0], [10, 0], [0, 10]]),
        "unsupported board outline",
    )
    damage(
        "negative_size",
        lambda z: z["board"]["size"].__setitem__(1, -1),
        "unsupported board outline",
    )
    damage(
        "extra_layers",
        lambda z: z["board"]["copper"].extend([35, 35]),
        "unsupported plane stack",
    )
    damage(
        "empty_reference",
        lambda z: z["board"]["planes"].clear(),
        "unsupported plane stack",
    )
    damage(
        "same_plane",
        lambda z: z["board"]["planes"].update({"3": z["board"]["ground"]}),
        "unsupported plane stack",
    )
    damage(
        "special_gap",
        lambda z: z["board"]["rules"]["clearance"].update({z["board"]["ground"]: 500}),
        "unsupported coupled",
    )
    damage(
        "process_drift",
        lambda z: z["board"].update(process="unknown"),
        "unsupported process",
    )
    damage(
        "blind_via",
        lambda z: next(v for r in z["routes"] for v in r["vias"]).update(last=2),
        "unsupported hole",
    )
    damage(
        "duplicate_net",
        lambda z: z["routes"].append(z["routes"][0]),
        "ambiguous conductor",
    )
    damage(
        "duplicate_part",
        lambda z: z["board"]["parts"].append(z["board"]["parts"][0]),
        "ambiguous BOM",
    )
    damage(
        "stale_terminal",
        lambda z: z["board"]["parts"][0]["bind"].clear(),
        "terminal assignment",
    )
    damage(
        "stale_index",
        lambda z: z["routes"][0].update(width_um={"999999": 500}),
        "width map",
    )
    damage(
        "unknown_terminal", lambda z: z["missing"].append("absent"), "invalid incumbent"
    )
    damage("cam_claim", lambda z: z.update(cam=True), "invalid incumbent")
    reject(
        "another_trial", lambda: select(t, obj["layout"][1], "repair"), "trial digest"
    )
    j, d, routes, inputs, proof = next(
        spread.propose(src, obj, book, reference, profile)
    )
    need(j == 0 and len(proof) == 16, "expected case")
    m, z = inputs[0]
    r = dict(a, routes=routes)
    changed = deepcopy(routes)
    changed[0]["lines"].pop()
    reject(
        "stale_routes",
        lambda: outlet.outlet(dict(a, routes=changed), t, d),
        "stale edit",
    )
    changed_board = deepcopy(r)
    changed_board["board"]["size"][0] += a["board"]["grid"]
    reject("resized_board", lambda: outlet.outlet(changed_board, t, d), "stale edit")
    duplicate = dict(d, edits=d["edits"] + [d["edits"][0]])
    reject("duplicate_cut", lambda: outlet.outlet(r, t, duplicate), "ambiguous edit")
    reject(
        "promotion",
        lambda: outlet.outlet(r, t, dict(d, adopted=True)),
        "ambiguous edit",
    )
    moved = dict(z, board=changed_board["board"])
    reject(
        "wrong_request_shape",
        lambda: spread.shifted(m, moved, d, routes),
        "proposal identity",
    )
    nm, nz = spread.shifted(m, z, d, routes)
    reply = read(reference / "case-0" / "answer.json")
    reject(
        "stale_incumbent",
        lambda: base.validate(src, t, book, nm, nz, reply),
        "request binding",
    )
    new, report = outlet.outlet(r, t, d)
    mm, zz = outlet.shifted(m, z, report, new)
    reject(
        "removed_hole",
        lambda: outlet.shifted(m, z, report, routes),
        "proposal identity",
    )
    reject(
        "stale_after_drill",
        lambda: base.validate(src, t, book, mm, zz, reply),
        "request binding",
    )
    locked = deepcopy(a)
    locked["board"]["locked"] = list(locked["board"]["planes"].values())
    reject(
        "locked_nets",
        lambda: spread.candidate(
            locked, t, proof[0]["hotspot"][0], z["conditions"]["watts"]
        ),
        "no edits",
    )
    need(
        zz["conditions"]["basis"] != nz["conditions"]["basis"]
        and identity(obj) == before,
        "state integrity",
    )
    return dict(
        original=passed, rejected=rejected, incumbent_unmodified=True, qualified=False
    )


if __name__ == "__main__":
    import sys
    import json

    print(json.dumps(controls(*(Path(x) for x in sys.argv[1:])), indent=2))
