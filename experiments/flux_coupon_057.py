"""Regression and negative controls for optional HDI incident-link heat refinement.
Set PYTHONPATH to experiments, or copy beside refined_coupon_056.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve

import refined_coupon_056 as coupon
from refined_coupon_056 import check


def raw(exe, q):
    p = subprocess.run(
        [str(exe), "hdi", "-"],
        input=json.dumps(q).encode(),
        capture_output=True,
        timeout=30,
    )
    check(p.returncode == 0 and b'"error":' not in p.stdout, "heat command failed")
    return p.stdout


def verify(exe, legacy=None):
    pilot = coupon.fixture(250)
    old = raw(exe, pilot)
    zero = coupon.fixture(250)
    zero["conditions"]["flux_parents"] = 0
    check(old == raw(exe, zero), "explicit zero altered baseline")
    if legacy is not None:
        check(old == raw(legacy, pilot), "omission regression")
    a = json.loads(old)
    b = coupon.fixture(250)
    b["conditions"]["flux_parents"] = 72
    v = json.loads(raw(exe, b))
    f = v["flux_refinement"]
    base = f["baseline"]
    check(
        f["applied"]
        and base["cells"] == a["refined"]["cells"]
        and all(
            a[k] == base[k]
            for k in (
                "status",
                "ok",
                "hotspot",
                "balance_w",
                "terminals",
                "max_rise_k",
                "thermal_margin_k",
                "iterations",
                "copper_w",
            )
        ),
        "pilot binding",
    )
    grid = a["refined"]
    r = np.array(grid["xy_rectangles_um"])
    n = len(r)
    x, y, u, z = r.T
    first = np.array(a["rise_k"])
    i, j, g = np.array(a["heat_system"]["edges"]).T
    i = i.astype(int)
    j = j.astype(int)
    flow = g * abs(first[i] - first[j])
    score = (
        np.bincount(np.r_[i, j], np.tile(flow * 0.5, 2), minlength=4 * n)
        .reshape(4, n)
        .sum(axis=0)
    )
    eligible = np.flatnonzero((u - x == 250) & (z - y == 250) & (score > 0))
    floor = score[eligible].sum() * 1e-6
    expected = sorted(
        (-score[t], int(x[t] // 250 + 32 * (y[t] // 250)))
        for t in eligible
        if score[t] >= floor
    )[:72]
    check(
        f["selected"] == 72 and f["xy_indices"] == [t for _, t in expected],
        "heat ranking",
    )
    for (ip, w), (neg, jp) in zip(f["top_xy_index_and_w"], expected[:8], strict=True):
        check(ip == jp and abs(w + neg) < 1e-13, "score")

    def collect(obj):
        parents = {}
        for xx, yy, uu, vv in obj["refined"]["xy_rectangles_um"]:
            parents.setdefault(xx // 250 + 32 * (yy // 250), []).append(
                (xx, yy, uu, vv)
            )
        return parents

    orig = collect(a)
    fine = collect(v)
    selected = set(f["xy_indices"])
    check(
        set(orig) == set(fine) and {k for k in orig if orig[k] != fine[k]} == selected,
        "extra only",
    )
    check(
        v["refined"]["cells"] <= 60000
        and v["refined"]["refined_xy_parents"] == grid["refined_xy_parents"] + 72,
        "export cap",
    )
    check(
        v["converged"]
        and not v["mesh_qualified"]
        and not v["measured"]
        and not v["qualified"]
        and not v["iteration_log"][0]["warm"],
        "independent solve",
    )
    s = v["heat_system"]
    i, j, g = np.array(s["edges"]).T
    i = i.astype(int)
    j = j.astype(int)
    A = coo_matrix(
        (np.r_[-g, -g], (np.r_[i, j], np.r_[j, i])), shape=(len(s["rhs"]),) * 2
    ).tocsc()
    A += diags(np.array(s["shunt"]) - np.asarray(A.sum(axis=0)).ravel())
    t = spsolve(A, s["rhs"], permc_spec="MMD_AT_PLUS_A")
    err = float(np.max(abs(t - v["rise_k"])))
    balance = float(abs(np.dot(t, s["shunt"]) - sum(s["rhs"])))
    delta = v["max_rise_k"] - a["max_rise_k"]
    check(
        err < 1e-5 and balance < 1e-8 and abs(f["delta_k"] - delta) < 1e-10,
        "direct solution",
    )
    check(
        v["ok"]
        == (
            np.max(t) <= b["conditions"]["max_rise_c"]
            and min(t["drop_margin_mv"] for t in v["terminals"]) >= 0
        ),
        "new screen",
    )
    rejected = {}
    for name, edits in (
        ("negative", dict(flux_parents=-1)),
        ("null", dict(flux_parents=None)),
        ("oversize", dict(flux_parents=300001)),
        ("wrong_model", dict(heat_model="land")),
        ("pilot_failed", dict(max_iterations=1)),
    ):
        q = dict(b, conditions=dict(b["conditions"], **edits))
        res = coupon.solve(exe, q)
        if name == "pilot_failed":
            check(
                res.get("status") == "not_converged"
                and not res["flux_refinement"]["applied"],
                name,
            )
        else:
            check("error" in res, name)
        rejected[name] = res.get("error", res.get("status"))
    return dict(
        engine=hashlib.sha256(Path(exe).read_bytes()).hexdigest(),
        legacy_compared=legacy is not None,
        omitted_matches_zero=True,
        baseline_sha256=hashlib.sha256(old).hexdigest(),
        pilot=base,
        selected=len(selected),
        cells=v["refined"]["cells"],
        second_peak_k=v["max_rise_k"],
        second_status=v["status"],
        delta_k=delta,
        field_error_k=err,
        balance_w=balance,
        rejected=rejected,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("exe", type=Path)
    ap.add_argument("--legacy", type=Path)
    args = ap.parse_args()
    print(json.dumps(verify(args.exe, args.legacy), indent=2))
