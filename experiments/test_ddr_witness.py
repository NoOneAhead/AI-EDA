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
    if "channels" in proof["work"]:
        return face_controls(before, after, root, proof["work"])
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
        lambda s, c, g: (c["failed_pair_index_delta_um"].pop() if c["failed_pair_index_delta_um"]
                         else c["failed_pair_index_delta_um"].append([0, 1.0])),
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
    if "relief" in proof["work"]:
        check("free_relief", "relief debit", lambda s,c,g: g["rounds"][-1].update(cost=0))
        check("changed_prefix", "relief prefix", lambda s,c,g: g["rounds"][0].update(hidden=True))
        check("changed_window", "relief flight", lambda s,c,g: g["rounds"][-1].update(bounds_um=[0,1]))
        check("lost_transfer", "relief section",
              lambda s,c,g: g["rounds"][-1]["change"].update(section=[]))
        check("false_contact", "relief wall contact",
              lambda s,c,g: g["rounds"][-1]["change"].update(layers=[g["rounds"][-1]["change"]["layers"][0], 1]))
        check("hidden_wall", "relief flight",
              lambda s,c,g: g["rounds"][-1]["change"].update(unused_barrel_um=[0,0]))
        check("protected_donor", "relief protected or unbilled",
              lambda s,c,g: g["rounds"][-1]["change"].update(straightened=route_name))
        def hide_returns(s,c,g):
            for v in (s, s["reports"][0]):
                v.update(return_risk=[0,0,0])
            s["physics"].update(risk_counts=[0,0,0])

        check("false_return", "face projection", hide_returns)
        check("drop_operating_limits", "scope must remain a blocked geometry screen",
              lambda s,c,g: c.update(flight_time="verified"))
        return result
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


def face_controls(before, after, root, proof):
    old = before["design"]["solution"]
    base = len(old["routes"])
    prefix = len(old["diagnostic"]["rounds"])
    result = {}

    def check(name, reason, mutation):
        trial = deepcopy(after)
        sol = trial["design"]["solution"]
        mutation(sol, sol["routes"][base], sol["diagnostic"]["rounds"][prefix:])
        sol["revision"] = trial["route_screen"]["copper"]["revision"] = w.digest(
            [sol["key"], sol["routes"]]
        )
        reject(name, reason, lambda: w.compare(before, trial, root), result)

    def reallocate(sol, run, rows):
        work = sol["diagnostic"]["work"]
        other = next(k for k in work if k != run["net"] and work[k] < sol["board"]["budget"])
        work[run["net"]] -= 1
        work[other] += 1

    check(
        "change_old_copper",
        "face changed prior copper",
        lambda s, r, t: s["routes"][0]["lines"].reverse(),
    )
    check("false_filled", "face launch", lambda s, r, t: r["vias"][0].update(filled=True))
    check(
        "false_antipad",
        "face width or antipad",
        lambda s, r, t: r["vias"][0].update(anti=r["vias"][0]["land"]),
    )
    check(
        "false_leg",
        "face return path",
        lambda s, r, t: r["lines"][0].__setitem__(slice(2), list(reversed(r["lines"][0][:2]))),
    )
    check(
        "wrong_face_summary",
        "face domain inventory",
        lambda s, r, t: s["diagnostic"].update(domains=old["diagnostic"]["domains"]),
    )
    if "opposite_face" in proof["attempts"][0]:
        check("wrong_charge", "face debit", lambda s, r, t: t[0].update(cost=0))
        check(
            "unbounded_tests",
            "face debit",
            lambda s, r, t: t[0].update(visibility_tests=18 * t[0]["cost"] + 1),
        )
        check(
            "renamed_attempt",
            "face attempt order",
            lambda s, r, t: t[0].update(opposite_face=s["routes"][0]["net"]),
        )
        check(
            "missing_attempt",
            "face attempt inventory",
            lambda s, r, t: s["diagnostic"]["rounds"].remove(
                next(a for a in reversed(t) if "opposite_face" in a)
            ),
        )
    check(
        "changed_prefix",
        "face prefix",
        lambda s, r, t: s["diagnostic"]["rounds"][0].update(expanded=-1),
    )
    if any(t["accepted"] and "opposite_face" in t for t in proof["attempts"]):
        check(
            "failed_accept",
            "face attempt outcome",
            lambda s, r, t: next(x for x in t if x["accepted"]).update(rejection="no clear face"),
        )
    if "donors" in proof:
        trade_controls(check, proof)
    check("unbilled_net", "face per-net ledger", reallocate)
    check("short_wall", "through wall required", lambda s, r, t: r["vias"][0].update(last=1))
    check(
        "false_timing",
        "pair measurement",
        lambda s, r, t: s["diagnostic"]["length_pairs"][0].update(delta_um=-1),
    )
    return result


def trade_controls(check, proof):
    def first(rows):
        return next(t for t in rows if "face_trade" in t)

    def risk(s, r, t):
        for row in (s["return_risk"], s["reports"][0]["return_risk"], s["physics"]["risk_counts"]):
            row[0] += 1

    def barrel(s, r, t):
        v = next(v for v in s["physics"]["barrels"] if v["net"] == r["net"])
        v["model"]["depth_um"] += 1

    check("forged_projection", "face projection", risk)
    check("false_barrel_model", "face barrel binding", barrel)
    check(
        "false_measurement",
        "scope must remain a blocked geometry screen",
        lambda s, r, t: s.update(measured=True),
    )
    check("stale_layer_totals", "solver summary", lambda s, r, t: s["reports"][0].update(layer_um=[]))
    check("trade_old_runs", "trade identity", lambda s, r, t: first(t)["prior"].reverse())
    check(
        "trade_false_corner", "trade identity", lambda s, r, t: first(t).update(site=first(t)["old_via"])
    )
    check("trade_hidden_combination", "trade identity", lambda s, r, t: first(t).update(combinations=0))
    check(
        "trade_unbilled_shift",
        "trade debit",
        lambda s, r, t: first(t)["charges"].update({first(t)["shift"]: 0}),
    )
    check(
        "trade_inflated_tests",
        "trade debit",
        lambda s, r, t: first(t).update(visibility_tests=first(t)["cost"] * 18),
    )
    check(
        "trade_outcome",
        "trade outcome",
        lambda s, r, t: first(t).update(rejection="invalid" if first(t)["accepted"] else None),
    )
    if proof["donors"]:

        def shift(s, r, t):
            name = next(x["shift"] for x in t if "face_trade" in x and x["accepted"])
            lines = next(a["lines"] for a in s["routes"] if a["net"] == name)
            lines[-1], lines[-2] = lines[-2], lines[-1]

        check("trade_resigned_shift", "trade projected shift", shift)
        check(
            "trade_prune_log",
            "face attempt inventory",
            lambda s, r, t: s["diagnostic"]["rounds"].remove(
                next(x for x in t if "face_trade" in x and x["accepted"])
            ),
        )


def checkpoint(report, revision, attempts):
    # Trust this digest only when frozen separately from the final reply.
    return w.digest([report["input_sha256"], report["baseline"]["reply_sha256"], revision, attempts])


def check_prefix(report, before, after, expected):
    # The trade may only replace original donors. All first-stage escapes are frozen.
    work = report["work"]
    rows = [r for r in work["attempts"] if "opposite_face" in r]
    w.need(rows and work.get("donors"), "two-stage gain required")
    old = before["design"]["solution"]
    new = after["design"]["solution"]
    start = len(old["routes"])
    count = sum(r["accepted"] for r in rows)
    first = old["routes"] + new["routes"][start : start + count]
    revision = w.digest([old["key"], first])
    w.need(count and checkpoint(report, revision, rows) == expected, "face checkpoint")
    return dict(sha256=expected, revision=revision, expanded=rows[-1]["expanded"])


def verify(baseline, trial, root=Path("."), *, prefix_sha256=None):
    captured = []

    def check(a, b, book):
        captured.extend((a, b))
        return controls(a, b, book)

    report = w.verify_dirs(baseline, trial, root, checks=check)
    if prefix_sha256 is not None:
        before, after = captured
        report["face_checkpoint"] = check_prefix(report, before, after, prefix_sha256)
        # Shift one charge between attempts of the same net while preserving every final total.
        shifted = deepcopy(report)
        rows = shifted["work"]["attempts"]
        trade = next(r for r in rows if "face_trade" in r and r["accepted"])
        key = trade["face_trade"]
        prev = next(r for r in rows if r.get("opposite_face") == key)
        prev["cost"] += 1
        trade["cost"] -= 1
        trade["charges"][key] -= 1
        for row in rows[rows.index(prev) : rows.index(trade)]:
            row["expanded"] += 1
        reject(
            "cross_stage_charge",
            "face checkpoint",
            lambda: check_prefix(shifted, before, after, prefix_sha256),
            report["rejected"],
        )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--prefix-sha256", help="trusted earlier stage checkpoint")
    q = parser.parse_args()
    report = verify(q.baseline, q.trial, q.root, prefix_sha256=q.prefix_sha256)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
