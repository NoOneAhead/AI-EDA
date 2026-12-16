"""Repeat the inverse search and retain independent rejection witnesses."""

import argparse
from copy import deepcopy
from fractions import Fraction as F
import json
from math import log
from pathlib import Path
from unittest.mock import patch

import clock_split_060 as split

need, svc, q = split.need, split.svc, split.q


def scalar(p, domain):
    # Closed-form one-capacitor cross-check. These samples are not used to
    # establish the all-network certificate.
    c = p["frozen"]["total_pf"] / 1000
    v, w = p["rails_v"]
    ua = max(x["assumed_leak_ua"] for x in p["lines"])
    count = 0
    for n in range(1, 200):
        lo, hi = domain["domain_ohm"]
        r = lo + (hi - lo) * n / 200
        for pull in (v, w):
            for sign in (-1, 0, 1):
                vtop = pull + sign * ua * r / 1e6
                t0 = log(vtop / (vtop - 0.3 * w))
                tr = log((vtop - 0.3 * w) / (vtop - 0.7 * v))
                need(
                    t0 <= domain["release_to_30_over_RC_up"]
                    and tr >= domain["rise_over_RC_down"]
                    and r * c * (tr - t0) >= domain["zero_fall_guard_gap_ns_down"],
                    "analytic RC",
                )
                count += 1
    return count


def controls(pkg, receipt):
    rejected = []

    def reject(name, func):
        try:
            func()
        except ValueError:
            rejected.append(name)
            return
        raise AssertionError(name)

    p = split.j.release.audit(pkg, receipt)
    baseline = split.audit(pkg, receipt)
    trial = split.audit(pkg, receipt, 100)
    k = svc.load(pkg)["source"]["timing"]["contract"]["limits"]
    check = baseline["controller_infeasibility"]
    count = scalar(p, check)
    need(
        not check["original_dual_bound_feasible"]
        and check["zero_fall_guard_gap_ns_down"] > 0,
        "continuous exclusion",
    )
    main = baseline["search"]
    stronger = trial["search"]
    for data in [baseline, trial]:
        svc.same(data["m07"], p["m07"], "M07 is independent")
        svc.same(data["m06"], p["m06"], "M06 is independent")
        need(
            not data["external_port"]["peer_installed"]
            and not data["external_port"]["applied"],
            "peer",
        )
        good = data["search"]["joint_branches"]["single"]
        need(
            not good["controller_in_all_pressures"]
            and good["external_addressed_if_declared"]
            and not good["applied_change"]
            and good["current_ma_up"]
            <= data["search"]["joint_branches"]["matched_single"]["current_ma_up"],
            "role transfer",
        )
        need(
            all(row["controller"] == 0 for row in data["search"]["screens"].values()),
            "controller conflict",
        )
        for slot in good["clock_ranges"]["rows"]:
            need(
                slot["n_max_finite_fall"]
                <= slot["n_max_zero_fall"]
                < slot["n_min_at_certified_onset"],
                "count lattice",
            )
        for item in good["proposal"]["actions"]:
            site = svc.one(
                x["fitted"]
                for x in p["lines"]
                if x["fitted"]["ref"] == item["reference"]
            )
            need(
                site["net"] == item["net"]
                and site["route_sha256"] == item["route_sha256"]
                and item["expected"] == p["pull"]["mpn"],
                "pad assignment",
            )
    first = main["joint_branches"]["single"]
    second = stronger["joint_branches"]["single"]
    need(
        not main["prior_symmetric"]["external_addressed_if_declared"],
        "symmetric DC-only false positive",
    )
    need(
        first["proposed"][0]["proposed"] != first["proposed"][1]["proposed"],
        "one common pull",
    )
    sda = first["external_path"]["per_line"]["SDA"]
    limit, fail = sda["covered"], sda["next_unproved"]
    need(
        fail
        and fail["extra_mohm"] == limit["extra_mohm"] + 1
        and fail["room_ns_down"] < 0 <= limit["room_ns_down"]
        and fail["extra_mohm"] <= trial["external_port"]["extra_per_signal_mohm"]
        and first["proposed"][1]["proposed"] != second["proposed"][1]["proposed"],
        "wire adaptation",
    )
    row = p["lines"][0]
    low, _ = split.grade_line(row, p, k, F(1000), F(0))
    high, _ = split.grade_line(row, p, k, F(3300), F(0))
    need(
        low["stop"] == "DC"
        and low["peer_margin_ma_down"] < 0
        and high["stop"] == "RISE_CORNER"
        and high["witness_ns_down"] > p["frozen"]["rise_limit_ns"],
        "electrical rejection",
    )
    reject("negative wire", lambda: split.audit(pkg, receipt, -1))
    reject("bool wire", lambda: split.audit(pkg, receipt, False))
    reject("unknown receipt", lambda: split.audit(pkg, "0" * 64))
    reject(
        "invalid envelope",
        lambda: split.separation(F(3), F(4), F(100), F(2000), F(1), F(100), F(0)),
    )
    reject("missing drive", lambda: split.continuum(p, k | {"peer_iol_ma": 0}))
    with patch.object(svc, "sha", return_value="0" * 64):
        reject("catalog digest", lambda: split.catalog(p))
    # Use the identical canonical comparator as --verify. The reference is
    # regenerated above from the trusted package, never read from a cache.
    for path, new in [
        (("identity", "revision"), "wrong revision"),
        (("external_port", "peer_installed"), True),
        (("search", "joint_branches", "single", "applied_change"), True),
        (
            (
                "search",
                "joint_branches",
                "single",
                "proposal",
                "actions",
                0,
                "route_sha256",
            ),
            "wrong copper",
        ),
        (
            (
                "search",
                "joint_branches",
                "single",
                "proposal",
                "actions",
                0,
                "requested",
            ),
            "wrong pull",
        ),
        (("search", "joint_branches", "single", "controller_in_all_pressures"), True),
        (("controller_infeasibility", "zero_fall_guard_gap_ns_down"), 0),
        (("external_port", "extra_per_signal_mohm"), 100),
        (("external_port", "required_total_pf_per_wire"), 100),
        (("m07", "guaranteed_hz"), 400000),
    ]:
        bad = deepcopy(baseline)
        ref = bad
        for key in path[:-1]:
            ref = ref[key]
        ref[path[-1]] = new
        reject(
            "/".join(map(str, path)), lambda bad=bad: svc.same(baseline, bad, "altered")
        )
    return dict(
        identity=p["identity"],
        scalar_corners=count,
        rejected=rejected,
        electrical_counterexamples=[low, high],
        extra_path_counterexample=fail,
        base_search=main["screens"],
        constrained_search=stronger["screens"],
        status=p["m07"]["status"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            controls(args.package, args.expect_receipt),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
        )
    )
