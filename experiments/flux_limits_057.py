"""Supplemental resource-boundary controls for adaptive heat."""

from pathlib import Path
import argparse
import json
import refined_coupon_056 as coupon


def fill_budget():
    q = coupon.fixture(1000)
    b = q["board"]
    b["size"] = [6000, 4000]
    left, right = 1600, 4400
    b["parts"][0]["at"] = [left, 2000]
    b["parts"][1]["at"] = [right, 2000]
    positive, ret = q["routes"]
    xs = [left, 2500, 3500, right]
    for v, x in zip(positive["vias"], xs[1:-1], strict=True):
        v["at"] = [x, 1000]
    positive["lines"] = [
        [[x, 1000], [z, 1000], layer] for x, z, layer in zip(xs, xs[1:], (1, 4, 1))
    ]
    ret["lines"] = [[[left, 3000], [right, 3000], 1]]
    q["conditions"]["watts"].update({"J.1": 0.002, "U.2": 0.002})
    q["matrices"] = False
    return q


def verify(exe):
    q = fill_budget()
    q["conditions"].update(flux_parents=1, max_rise_c=45)
    v = coupon.solve(exe, q)
    f = v["flux_refinement"]
    coupon.check(
        v["status"] == "refinement_unavailable"
        and not v["ok"]
        and f["baseline"]["ok"]
        and not f["applied"]
        and f["selected"] == 0,
        "unavailable",
    )
    c = coupon.fixture(250)
    c["conditions"]["flux_parents"] = 300000
    a = coupon.solve(exe, c)
    frame = a["flux_refinement"]
    n0 = frame["baseline"]["cells"]
    cap = frame["node_cap"]
    m = a["refined"]
    coupon.check(
        frame["applied"]
        and n0 < m["cells"] <= cap == 60000
        and frame["selected"] < frame["requested"]
        and frame["selected"] * 100 + n0 <= cap,
        "budget",
    )
    return dict(
        full=dict(
            status=v["status"],
            first=f["baseline"]["status"],
            selected=f["selected"],
            reason=f["reason"],
        ),
        export=dict(
            baseline_nodes=n0,
            selected=frame["selected"],
            nodes=m["cells"],
            requested=frame["requested"],
            cap=cap,
            status=a["status"],
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("exe", type=Path)
    print(json.dumps(verify(p.parse_args().exe), indent=2))
