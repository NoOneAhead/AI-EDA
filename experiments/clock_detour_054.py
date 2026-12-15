"""Check the recorded signal escape beside a relocated feed via, before and after balancing.

One substep of extra nominal gap is a sensitivity test. This is not a new manufacturing rule.
"""

from argparse import ArgumentParser
from copy import deepcopy
from math import dist
from pathlib import Path
import json

from clock_feedback_053 import need, one, packet, read, wire
from clock_isolation_054 import (
    circle,
    closest,
    marks,
    original_board,
    restore,
    digest,
    route,
    trace_width,
)


def provenance(src, trial):
    branch = trial["reinforcement"]
    tree = branch["tree"]
    selected = tree["log"][tree["selected"]]
    t = branch["isolation"]
    need(
        branch["accepted"] is True
        and selected["route_sha256"] == t["routes_before_sha256"]
        and trial["route_sha256"] == digest(src["routes"]),
        "copper lineage",
    )
    old = dict(
        src,
        board=original_board(src, src["clock_placement_before_reroute"], t),
        routes=restore(src["routes"], t),
    )
    exit = selected["exit"]
    attempt = one(
        a for a in exit["attempts"] if a.get("route_sha256") == selected["route_sha256"]
    )
    feed = one(
        n for n, pins in src["schematic"]["nets"].items() if exit["higher"] in pins
    )
    need(
        exit["qualified"] is False
        and not exit["retained"]
        and attempt["expanded"] <= exit["expanded"],
        "feed evidence",
    )
    return old, attempt, feed


def inspect(d, net, path, feed, destination):
    b = d["board"]
    r = route(d, net)
    shapes = []
    last = None
    for x in path:
        idx = one(i for i, line in enumerate(r["lines"]) if line == x)
        p, q, level = x
        need(level == 1 and p != q and (last is None or last == p), "escape segments")
        last = q
        shapes.append(circle(p, trace_width(b, r, idx), q))
    top, cuts, _ = marks(d)

    def clearance(n):
        return b["rules"]["clearance"].get(n, b["gap"])

    foreign = min(
        (closest(shapes, m)[0] - max(clearance(net), clearance(n)), n)
        for n, m in top.items()
        if n != net and m
    )
    hole = one(y for y in route(d, feed)["vias"] if y["at"] == destination)
    need(
        hole["first"] == 1
        and hole["last"] >= 2
        and b["planes"]["2"] == b["ground"]
        and feed != b["ground"],
        "feed via",
    )
    anti = circle(destination, hole["anti"], clear=True)
    need(anti in cuts, "unbound opening")
    dref = closest(shapes, [anti])[0]
    pressure = closest(shapes, cuts)[0]
    return dict(
        minimum_margin_um=foreign[0],
        closest_net=foreign[1],
        gap_um=closest(shapes, top[foreign[1]])[0],
        to_feed_um=closest(shapes, top[feed])[0],
        feed_void_margin_um=dref,
        all_void_margin_um=pressure,
        via_land_margin_um=closest(shapes, [circle(destination, hole["land"])])[0]
        - max(clearance(net), clearance(feed)),
        layer_length_um=sum(dist(a, z) for a, z, _ in path),
        net_ohm=wire(d, net, max(d["timing"]["conditions"]["ambient_c"])),
    )


def check(before, src, a, feed):
    detour = a["detour"]
    path = detour["path"]
    net = detour["net"]
    b = before["board"]
    n = route(before, net)
    need(
        net not in b["locked"]
        and net != feed
        and path
        and n["lines"][-len(path) :] == path
        and all(
            str(i) not in n.get("width_um", {})
            for i in range(len(n["lines"]) - len(path), len(n["lines"]))
        ),
        "not the original detour",
    )
    via = a["via_to"]
    fp = a["path"]
    need(
        len(fp) > 1
        and fp[-1] == via
        and a["via_from"] != via
        and all(x["at"] != a["via_from"] for x in route(before, feed)["vias"])
        and route(before, feed)["lines"][-(len(fp) - 1) :]
        == [[p, q, 1] for p, q in zip(fp, fp[1:])],
        "different supply exit",
    )
    requested = detour.get("extra_gap_um")
    if requested is not None:
        need(
            type(requested) is int
            and requested in (0, max(1, b["grid"] // 5))
            and 0 <= detour["clearance_search_expanded"] < a["expanded"],
            "guard budget",
        )
    metrics = inspect(before, net, path, feed, via)
    final = inspect(src, net, path, feed, via)
    need(
        metrics["minimum_margin_um"] >= (requested or 0)
        and final["minimum_margin_um"] >= 0,
        "unsupported extra clearance",
    )
    return dict(
        net=net,
        power=feed,
        via=via,
        requested_um=requested,
        entry=metrics,
        final=final,
        extra_retained=None
        if requested is None
        else requested > 0 and final["minimum_margin_um"] >= requested,
        scope="Only the explicitly reconnected L1 signal segments. Relative void margin from nominal projected copper. Does not prove the removed length, transient behavior, on-die state or process margin.",
    )


def audit(src, trial, mutate=False):
    prior, a, feed = provenance(src, trial)
    result = check(prior, src, a, feed)
    if mutate:
        rejected = []
        for tag in (
            "foreign_terminal",
            "missing_segment",
            "via",
            "feed_path",
            "inflated_gap",
            "unsupported_gap",
        ):
            fault = deepcopy(a)
            q = fault["detour"]
            if tag == "foreign_terminal":
                q["net"] = feed
            elif tag == "missing_segment":
                q["path"].pop()
            elif tag == "via":
                fault["via_to"] = fault["via_from"]
            elif tag == "feed_path":
                fault["path"][0][0] += 1
            elif tag == "inflated_gap":
                q["extra_gap_um"] = src["board"]["grid"]
            elif tag == "unsupported_gap":
                q["extra_gap_um"] = max(1, src["board"]["grid"] // 5)
                q["clearance_search_expanded"] = a["expanded"]
            try:
                check(prior, src, fault, feed)
            except ValueError:
                rejected.append(tag)
            else:
                raise ValueError("accepted mutation " + tag)
        result["rejected"] = rejected
    return result


def main():
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    d, inputs = packet(a.package)
    idx = read(a.package / "receipt.json")
    trial = one(
        k
        for s in idx["earlier_attempts"]
        if s.get("stage") == "copper"
        and s.get("ok")
        and s["revision"] == d["key"]
        and s["clock"] == d["clock_change"]
        for k in s["trials"]
        if k.get("ok") and k["route_sha256"] == inputs["routes_sha256"]
    )
    report = dict(inputs=inputs, **audit(d, trial, True))
    with a.out.open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False, indent=2)
    print(
        report["net"], report["requested_um"], report["final"], len(report["rejected"])
    )


if __name__ == "__main__":
    main()
