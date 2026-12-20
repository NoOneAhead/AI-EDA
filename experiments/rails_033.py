"""Independently factor exported equations and compare physical ports and power."""

from pathlib import Path
import os
import time
import math
import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve

from common_024 import EXE, read, run, enc, save, sha, deepcopy

OUT = Path(os.environ.get("RAIL33_OUT", "build/s33/results/rail"))
SAMPLE = Path("examples/acceptance/can485.json")


def energy_dot(a, b):
    # Avoid BLAS thread-dependent reductions when comparing archive bytes.
    return math.fsum(a * b)


def direct(branches, rhs, shunts=None, *, dot=np.dot, ordering=None):
    # Incidence matrix assembly and SuperLU use neither the Rust grid
    # representation nor the incomplete Cholesky / CG solve.
    rhs = np.asarray(rhs)
    data = np.asarray(branches)
    assert np.isfinite(data).all() and data[:, 2].min() > 0
    m = len(branches)
    n = len(rhs)
    cols = data[:, :2].astype(int).ravel()
    a = coo_matrix(
        (np.tile([1.0, -1.0], m), (np.repeat(np.arange(m), 2), cols)), shape=(m, n)
    ).tocsr()
    lap = (a.T @ diags(data[:, 2]) @ a).tocsc()
    if shunts is not None:
        lap += diags(shunts)
        x = spsolve(lap, rhs, permc_spec=ordering)
    else:
        assert abs(sum(rhs)) < 1e-10
        x = np.r_[0.0, spsolve(lap[1:, 1:], rhs[1:])]
    assert np.all(np.isfinite(x))
    residual = float(np.max(np.abs(lap @ x - rhs)))
    assert residual < 1e-8
    diss = float(dot(data[:, 2], np.square(a @ x)))
    return x, dict(
        size=n,
        nnz=int(lap.nnz),
        branches=m,
        residual_inf=residual,
        gradient_energy=diss,
    )


def electrical(v, c, *, dot=np.dot):
    rows = {}
    potentials = {}
    for f in v["conductors"]:
        x, row = direct(f["conductance_s"], f["injection_a"], dot=dot)
        nodes = f["nodes"]
        assert abs(sum(f["joule_w"].values()) - row["gradient_energy"]) < 1e-8
        assert f["kcl_a"] < 1e-7 and f["energy_error_w"] < 1e-8
        assert not set(nodes).intersection(potentials)
        potentials.update({k: x[i] for k, i in nodes.items()})
        rows[f["net"]] = row
    assert abs(sum(r["gradient_energy"] for r in rows.values()) - v["copper_w"]) < 1e-8
    err = []
    for r, d in zip(v["terminals"], c["loads"], strict=True):
        (a, g), (z, h) = d["source"], d["sink"]
        feed = potentials[a] - potentials[z]
        ret = potentials[h] - potentials[g]
        err.extend(
            [
                abs(r["feed_mv"] / 1000 - feed),
                abs(r["return_mv"] / 1000 - ret),
                abs(r["actual_v"] - (d["voltage_v"] - feed - ret)),
            ]
        )
    if c.get("bias_injections_a"):
        bias = v["bias_port_offset_v"]
        assert bias.keys() == c["bias_injections_a"].keys()
        err.extend(abs(value-potentials[pad]) for pad, value in bias.items())
    assert max(err) < 1e-7
    return rows, max(err)


def review(v, c, *, dot=np.dot):
    rows, error = electrical(v, c, dot=dot)
    heat = v["heat_system"]
    assert all(k is None for k in heat["fixed"])
    temp, thermal = direct(heat["edges"], heat["rhs"], heat["shunt"], dot=dot)
    thermal.update(
        max_delta_k=float(np.max(np.abs(temp - v["rise_k"]))),
        input_w=sum(heat["rhs"]),
        export_w=float(dot(temp, heat["shunt"])),
    )
    assert thermal["max_delta_k"] < 1e-5
    assert abs(thermal["input_w"] - sum(c["watts"].values()) - v["copper_w"]) < 1e-8
    assert abs(thermal["input_w"] - thermal["export_w"]) < 1e-8
    assert abs(v["balance_w"]) < 1e-6
    return dict(conductors=rows, thermal=thermal, max_delta_v=error)


def checks(query):
    mutations = {}
    for key, patch in [
        ("grid", {"pitch_um": 371}),
        ("no-load", {"loads": []}),
        ("damping", {"damping": 0}),
        ("hotspot", {"watts": {"missing.1": 1.0}}),
        ("role", {}),
        ("unknown", {"outside_model": True}),
        ("conflict", {}),
        ("wrong_net", {}),
        ("open", {}),
        ("polarity", {}),
    ]:
        b = deepcopy(query)
        b["conditions"].update(patch)
        ports = b["conditions"]["loads"]
        if key == "role":
            ports[0]["source"][0], ports[0]["sink"][0] = (
                ports[0]["sink"][0],
                ports[0]["source"][0],
            )
        if key == "wrong_net":
            ports[1]["sink"][0] = ports[0]["sink"][0]
        if key == "open":
            b["routes"] = [v for v in b["routes"] if v["net"] != "GND"]
        if key == "conflict":
            ports[-1]["voltage_v"] += 0.12
        if key == "polarity":
            ports[0]["source"].reverse()
        v = run(b, strict=False)
        assert v.get("error"), (key, list(v))
        mutations[key] = v["error"]
    halted = deepcopy(query)
    halted["conditions"]["max_iterations"] = 1
    v = run(halted)
    assert v["status"] == "not_converged" and not v["ok"]
    mutations["interrupted"] = v["status"]
    return mutations


def main():
    assert __debug__
    OUT.mkdir(parents=True, exist_ok=False)
    sample = read(SAMPLE)
    assert sample["screening"]["coupled"]
    brief = run(sample, OUT / "hot")
    assert not brief["ok"] and not (OUT / "hot").exists()
    record = run(dict(sample, detail=True))
    assert record["status"] == "screen_failed" and record["solution"]["ok"]
    assert record["coupled"]["status"] == "limit_exceeded"
    solution = record["solution"]
    c = record["recommended_conditions"]
    query = dict(
        op="rail_audit",
        board=solution["board"],
        routes=solution["routes"],
        conditions=c,
    )
    save(OUT / "request.json", query)
    result = dict(
        engine=sha(EXE),
        source=sha(SAMPLE),
        query=sha(OUT / "request.json"),
        carrier_summary_bytes=len(enc(brief)),
        board=record["key"],
        cases={},
        negative=checks(query),
    )
    for pitch in (1000, 500, 250):
        cond = dict(c, pitch_um=pitch)
        start = time.perf_counter()
        v = run(dict(query, detail=True, conditions=cond, matrices=pitch >= 500))
        seconds = time.perf_counter() - start
        row = {
            k: x
            for k, x in v.items()
            if k not in ("rise_k", "heat_system", "conductors")
        }
        assert (
            not v["ok"]
            and v["converged"]
            and v["status"] == "limit_exceeded"
            and not v["measured"]
        )
        assert v["iterations"] >= 2 and v["iteration_log"][0]["warm"] is False
        assert all(t["warm"] for t in v["iteration_log"][1:])
        assert all(t["drop_margin_mv"] > 0 for t in v["terminals"])
        if pitch >= 500:
            row["independent"] = review(v, cond)
        if pitch == 500:
            # Compare the in-memory computation with the independently parsed
            # decimal JSON. Repeated execution of the same payload is exact.
            other = record["coupled"]
            assert v["board"] == other["board"] and v["status"] == other["status"]
            difference = []
            for x, y in zip(v["terminals"], other["terminals"], strict=True):
                assert x["source"] == y["source"] and x["sink"] == y["sink"]
                difference.append(abs(x["actual_v"] - y["actual_v"]))
                difference.extend(
                    abs(x[k] - y[k]) * 1e-3
                    for k in ("feed_mv", "return_mv", "drop_margin_mv")
                )
            delta_k = abs(v["max_rise_k"] - other["max_rise_k"])
            row["decimal_replay"] = dict(
                max_delta_v=max(difference),
                max_delta_k=delta_k,
                bit_equal=v["terminals"] == other["terminals"],
            )
            assert max(difference) < 1e-10 and delta_k < 1e-7
            summary = run(query)
            assert summary["terminals"] == v["terminals"] and not summary["ok"]
            result["summary_bytes"] = len(enc(summary))
        row.update(seconds=seconds)
        result["cases"][str(pitch)] = row
        print(pitch, v["iterations"], v["max_rise_k"], v["copper_w"], flush=True)
    # Same copper. Apply a separate, explicitly declared lower loading.
    # Do not change the over-limit primary case.
    cool = deepcopy(sample)
    cool["screening"].update(can_ma=10, rs485_ma=5)
    d = run(dict(cool, detail=True))
    assert d["key"] == record["key"] and d["solution"]["routes"] == solution["routes"]
    assert d["coupled"]["converged"] and not d["qualified"]
    result["lighter_load"] = dict(
        conditions=cool["screening"],
        ok=d["ok"],
        thermal=d["coupled"]["max_rise_k"],
        terminals=d["coupled"]["terminals"],
    )
    result["mesh_spread_k"] = float(
        np.ptp([s["max_rise_k"] for s in result["cases"].values()])
    )
    save(OUT / "result.json", result)


if __name__ == "__main__":
    main()
