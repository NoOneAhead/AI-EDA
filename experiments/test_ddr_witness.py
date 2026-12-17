"""Offline negative controls for a recorded, committed DDR geometry retune."""

from copy import deepcopy
from pathlib import Path
import argparse
import json
import ddr_witness as w


def reject(label, expected, fn, result):
    try:
        fn()
    except ValueError as exc:
        if str(exc) == expected:
            result[label] = expected
            return
        raise
    raise AssertionError("not rejected: " + label)


def controls(before, after, root=Path(".")):
    proof = w.compare(before, after, root)
    x = w.audit(before, root)
    y = w.audit(after, root)
    result = {}
    route_name = next(
        k for k in proof["changed"] if y["paths"][k]["unused_barrel_um"] > 0
    )

    def check(label, expected, change):
        q = deepcopy(after)
        s = q["design"]["solution"]
        change(s, q["route_screen"]["copper"], s["diagnostic"])
        reject(label, expected, lambda: w.compare(before, q, root), result)

    def actual_via(s):
        return next(r for r in s["routes"] if r["net"] == route_name)["vias"][0]

    def barrel(s):
        return next(
            v
            for v in s["physics"]["barrels"]
            if v["net"] == route_name and v["stub_um"] > 0
        )

    def fake_via(s, c, g):
        actual_via(s)["last"] -= 1
        s["revision"] = c["revision"] = w.digest([s["key"], s["routes"]])

    check(
        "different_revision",
        "copper identity",
        lambda s, c, g: s.update(routes=before["design"]["solution"]["routes"]),
    )
    check("signed_partial_wall", "through wall required", fake_via)
    check(
        "wrong_used_layers",
        "wall span or stub",
        lambda s, c, g: barrel(s).update(used=barrel(s)["span"]),
    )
    check(
        "hidden_stub", "wall span or stub", lambda s, c, g: barrel(s).update(stub_um=0)
    )
    check(
        "incomplete_length_ledger",
        "pair measurement",
        lambda s, c, g: g["length_pairs"].pop(),
    )
    check(
        "altered_delta",
        "pair measurement",
        lambda s, c, g: g["length_pairs"][0].update(delta_um=-1),
    )
    check(
        "removed_failure",
        "pair inventory",
        lambda s, c, g: c["failed_pair_index_delta_um"].pop(),
    )
    check(
        "false_physical_pass",
        "physical connectivity",
        lambda s, c, g: c["physical_open"].pop(),
    )
    check(
        "false_strict_count",
        "strict inventory",
        lambda s, c, g: c.update(connected=s["connected"] + 1),
    )
    check(
        "false_budget", "work ledger", lambda s, c, g: g["work"].update({route_name: 0})
    )
    check(
        "free_rejected_work",
        "round debit",
        lambda s, c, g: next(
            r
            for r in g["rounds"]
            if r.get("provisional") is False and "local_timing" in r
        ).update(cost=0),
    )
    check(
        "double_charge",
        "final transaction",
        lambda s, c, g: g["rounds"][-1].update(
            spent_in_rounds=2 * proof["work"]["extra"]
        ),
    )
    check(
        "different_final_wall",
        "accepted residual wall",
        lambda s, c, g: next(r for r in g["rounds"] if r.get("balance"))["adjusted"][
            -1
        ].update(unused_barrel_um=[0.0, -1.0]),
    )
    check(
        "drop_operating_limits",
        "scope must remain a blocked geometry screen",
        lambda s, c, g: c.update(flight_time="verified"),
    )
    check(
        "erase_worst",
        "worst length error",
        lambda s, c, g: s["errors"].update(
            {proof["remaining_pairs"][0]["nets"][0]: "ok"}
        ),
    )
    # A smaller failure count alone must never overrule a lost previously passing edge.
    fewer = deepcopy(y)
    edge = x["passed"][0]
    fewer["passed"].remove(edge)
    fewer["failed"][edge] = (
        before["design"]["solution"]["board"]["pairs"][edge][2] + 1.0
    )
    assert len(fewer["failed"]) < len(x["failed"])
    reject(
        "lost_match_despite_net_gain",
        "lost passing pair",
        lambda: w.gains(x, fewer),
        result,
    )
    worse = deepcopy(y)
    edge = next(iter(y["failed"]))
    worse["failed"][edge] = x["failed"][edge] + 1.0
    reject(
        "larger_remaining_error",
        "worse failing pair",
        lambda: w.gains(x, worse),
        result,
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    q = parser.parse_args()
    report = w.verify_dirs(q.baseline, q.trial, q.root, checks=controls)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
