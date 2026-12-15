"""Independent time-grid FFT, divider and electrothermal path audit."""
import argparse
import copy
import itertools
import json
import math
from pathlib import Path

import numpy as np


def check(ok, label):
    if not ok:
        raise ValueError(label)


def near(actual, expected, name):
    check(math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12), name)


def feedback(q, data, channel, paths):
    # Reconstruct the FB equation using two independent mesh loops.
    # The local control pin and ground offsets are retained in both loops.
    key = channel["id"]
    branch = next(b for b in data["branches"] if b["id"] == key)
    specs = {k: data["parts"][branch[k]]["parameters"] for k in ("top", "bottom", "regulator")}
    ic = specs["regulator"]
    drops = {(p, r): dv for _, p, r, _, dv in paths}
    t, r, u, j, l = [symbol+key for symbol in "TRUJL"]
    vfb_wire = drops[t+".2", u+".4"]
    low_wire = drops[t+".2", r+".1"]
    return_wire = drops[r+".2", u+".1"]
    sense = drops[l+".2", t+".1"]

    def extremes(part):
        x = specs[part]
        theta = max(abs(v-x["reference_c"]) for v in
                    (q["ambient_c"][0], q["ambient_c"][1]+q["max_rise_k"]))
        return [x["r_ohm"]*(1+sign*x["tolerance"])*(1+sign*x["tcr_ppm_per_k"]*theta*1e-6)
                for sign in (-1, 1)]

    volts = []
    for vf, high, low, sign, pin in itertools.product(
            ic["feedback_v"], extremes("top"), extremes("bottom"), (-1, 1), (1, 3)):
        # Solve for upper/lower divider currents with the observed node voltages.
        ih, il = np.linalg.solve([[1., -1.], [0., low]],
                                 [ic["fb_bias_max_na"]*sign*1e-9,
                                  vf-return_wire+vfb_wire-low_wire])
        top_pad = ih*high + il*low + return_wire + low_wire
        volts.append(top_pad+sense-drops[l+".2", f"{j}.{pin}"]-drops[f"{j}.{pin+1}", u+".1"])
    for got, expected in zip(channel["output_range_v"], [min(volts), max(volts)], strict=True):
        near(got, expected, "terminal span")
    error = max(abs(v/branch["voltage_v"]-1) for v in volts)
    near(error, channel["accuracy"], "feedback")
    return error


def trace(row, bandwidth, n=32768):
    # Sample inductor current directly and transform numerically. No analytic
    # Fourier coefficients from the core are needed here.
    x = row["point"]
    k = math.floor(bandwidth/row["hz"])
    check(k == row["harmonics"], "band edge")
    d = x["duty"]
    phase = np.arange(n)/n
    current = x["valley_a"]+np.where(phase < d, phase/d, (1-phase)/(1-d))*x["delta_a"]
    ac = np.fft.rfft(current)
    omega = np.arange(1, k+1)*math.tau*row["hz"]
    v = np.zeros_like(ac)
    v[1:k+1] = ac[1:k+1]*(x["bank_esr"] + 1j*omega*x["bank_esl_h"] + 1/(1j*omega*x["bank_f"]))
    pp = float(np.ptp(np.fft.irfft(v)))
    error = pp-row["sampled_pp_v"]
    check(-1e-7 <= error <= row["interpolation_bound_v"]+1e-7, "spectral disagreement")
    return pp, abs(error)


def audit(q, result):
    data, a = result["design"], result["audit"]
    check(not any(a[k] for k in ("qualified", "measured", "guaranteed", "release")), "scope")
    check(result["geometry"]["revision"] == a["copper"]["revision"], "copper revision")
    runs = a["copper"]["results"]
    check(len(runs) == a["summary"]["cases"], "case count")
    for run in runs:
        m = run["metrics"]
        work = math.fsum(amps*dv for _, _, _, amps, dv in run["paths"])
        near(work, m["sheet_w"]+m["barrel_w"]+m["contact_w"], "DC power")
        check(run["numeric"]["converged"], "FEM convergence")
    banks = {row["id"]: row for row in data["branches"]}
    count = 0
    worst = worst_fft = disagreement = accuracy = 0.
    rating = {}
    for row in a["branches"]:
        spec = banks[row["id"]]
        k = row["case"]
        accuracy = max(accuracy, feedback(q, data, row, runs[k]["paths"]))
        measured = {}
        for point in row["points"]:
            x = point["point"]
            total = math.fsum(x[f"{key}_w"] for key in
                              ("switch", "overlap", "dead", "control", "winding", "core", "caps", "divider"))
            near(x["total_w"], total, "loss")
            measured[point["profile"]] = max(total, measured.get(point["profile"], 0))
            pp, diff = trace(point, q["bandwidth_hz"])
            worst_fft = max(worst_fft, pp)
            worst = max(worst, point["sampled_pp_v"]+point["interpolation_bound_v"])
            disagreement = max(disagreement, diff)
            count += 1
        if math.isclose(row["amps"], spec["rated_a"]):
            rating.setdefault(k, []).append((row["vin_v"], row["output_range_v"][0]*row["amps"], measured))
    full = [k for k, rated in rating.items() if len(rated) == len(banks)]
    check(bool(full) and bool(a["full_load"]), "missing rated case")
    for item in a["full_load"]:
        k = next(k for k in full if item["vin_v"] == rating[k][0][0])
        out = math.fsum(val for _, val, _ in rating[k])
        loss = math.fsum(watts[item["profile"]] for _, _, watts in rating[k])
        cu = runs[k]["metrics"]["heat_w"]-runs[k]["metrics"]["devices_w"]
        near(item["loss_w"], loss+cu, "overall losses")
        near(item["efficiency"], out/(out+loss+cu), "overall efficiency")
    near(worst, a["worst_pp_v"], "ripple objective")
    near(accuracy, a["worst_accuracy"], "accuracy objective")
    near(min(item["efficiency"] for item in a["full_load"]), a["min_full_efficiency"], "efficiency objective")
    return dict(status="numeric_review_only", release=False, cases=len(runs), waveforms=count,
                max_fft_pp_v=worst_fft, max_grid_diff_v=disagreement,
                worst_conditional_accuracy=accuracy, min_conditional_efficiency=a["min_full_efficiency"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--result", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    q = json.loads(args.input.read_bytes())
    result = json.loads(args.result.read_bytes())
    report = audit(q, result)
    rejected = []
    for rule, label in [("scope", "scope"), ("path", "DC power"), ("divider", "terminal span"),
                        ("current", "spectral disagreement"), ("energy", "loss")]:
        x = copy.deepcopy(result)
        a = x["audit"]
        first = a["branches"][0]
        if rule == "scope":
            a["qualified"] = True
        elif rule == "path":
            a["copper"]["results"][0]["paths"][0][4] += .1
        elif rule == "divider":
            first["output_range_v"][0] += .01
        elif rule == "current":
            first["points"][0]["point"]["delta_a"] *= 2
        else:
            first["points"][0]["point"]["core_w"] += .01
        try:
            audit(q, x)
        except ValueError as exc:
            check(str(exc) == label, str(exc))
            rejected.append(rule)
        else:
            raise ValueError("escaped "+rule)
    report["rejected"] = rejected
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
