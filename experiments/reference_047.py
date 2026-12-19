"""Check the ADC reduced multiport against a sparse direct solve and state evolution."""
import argparse
from pathlib import Path
import numpy as np
from scipy.linalg import expm
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu
from common_024 import run, save, read, sha


def pulse(z, params):
    """Eliminate branch currents, solve the capacitor periodic fixed point."""
    r = z + params["source_mohm"] / 1000
    imp = r[1:, 1:] + np.diag(params["esr_mohm"]) / 1000
    caps = np.diag(np.array(params["effective_nf"]) * 1e-9)
    a = -np.linalg.inv(imp @ caps)
    on = expm(a * params["on_us"] * 1e-6)
    off = expm(a * (params["period_us"] - params["on_us"]) * 1e-6)
    i = params["delta_ma"]
    # Units mV, mA, ohm. No frequency-domain fit to modal coefficients.
    dc = i * r[1:, 0]
    end = np.linalg.solve(np.eye(2) - on @ off, dc - on @ dc)
    start = off @ end

    def observe(state, ma):
        current = np.linalg.solve(imp, r[1:, 0] * ma - state)
        return float(ma * r[0, 0] - r[0, 1:] @ current)

    return observe(start, 0), observe(end, i)


def solve(rail):
    ports = rail["port_matrix"]
    z = np.zeros((3, 3))
    volts = {}
    checks = []
    for side, net in enumerate(("VREF", "GND")):
        g, = [g for g in rail["conductors"] if g["net"] == net]
        first, second, y = np.asarray(g["conductance_s"]).T
        assert np.all(y > 0)
        i = first.astype(int)
        j = second.astype(int)
        b = np.array(g["injection_a"])
        assert abs(b.sum()) < 1e-11
        n = len(b)
        lap = coo_matrix((np.r_[y, y, -y, -y], (np.r_[i, j, i, j], np.r_[i, j, j, i])),
                         shape=(n, n)).tocsc()
        node = g["nodes"]
        inj = np.zeros((n, 3))
        for k, p in enumerate(ports["ports"]):
            inj[node[p[side]], k] = 1
        src = ports["source"][side]
        for p in src:
            inj[node[p], :] -= 1 / len(src)
        rhs = np.column_stack([b, inj])
        # Pin the LAST node. Native solver uses the first.
        sol = np.zeros_like(rhs)
        sol[:-1] = splu(lap[:-1, :-1]).solve(rhs[:-1])
        kcl = np.max(np.abs(lap @ sol - rhs))
        assert kcl < 1e-8, kcl
        z += inj.T @ sol[:, 1:]
        err = 0
        for pin, row in node.items():
            volts[pin] = sol[row, 0] - sol[0, 0]
            err = max(err, abs(volts[pin] - rail["port_volts"][pin]))
        assert err < 1e-8, err
        checks.append(dict(net=net, unknowns=n-1, nnz=lap.nnz, kcl_a=kcl, voltage_error_v=err))
    assert np.min(np.linalg.eigvalsh(z)) > 0
    return z, volts, checks


def channel_errors(design, wire, cond, v):
    """Enumerate independent signs at both input endpoints on a solved mesh."""
    e = design["electrical"]
    c = e["converter"]
    bias_na = c["bias_mv_typ"] * 1e6 / e["filter"]["total_r_max_ohm"]
    lo, hi = e["input_v"]
    gain = c["gain_fraction"]
    ref = e["reference"]
    base = ref["static_ppm"] * 1e-6 + ref["required_mv_pp"] * 1e-3 / ref["v"]
    g = sum(v[f"UR.{k}"] for k in (3, 4, 5, 8)) / 4
    delta = v["U1.30"] - v["UR.6"] - v["U1.29"] + g
    dev = base + abs(delta) / ref["v"] + cond.get("extra_ref_ppm", 0) * 1e-6
    errors = []
    assert len(wire) == design["channels"]
    for i, ohm in enumerate(wire, 1):
        r = e["filter"]["total_r_max_ohm"] + ohm
        tau_us = r * e["filter"]["c_max_f"] * 1e6
        flat = sum(c[k] for k in ("offset_mv", "psrr_mv", "cmrr_mv"))
        flat += (c["inl_mv"] + 0.5 * c["lsb_mv"]) * (1+dev) / (1+base)
        flat += (hi-lo) * 1e3 * np.exp(-e["schedule"]["min_delay_us"] / tau_us)
        flat += abs(v[f"J{i}.2"] - v["U1.1"]) * 1e3
        flat += (bias_na + cond.get("extra_leak_na", 0)) * r * 1e-6
        # Enumerate both endpoints and independent sign corners.
        worst = max(abs((vin * 1e3 + f) * (1+h) / (1+t) - vin * 1e3)
                    for vin in (lo, hi) for f in (flat, -flat)
                    for h in (gain, -gain) for t in (dev, -dev))
        errors.append(worst)
    return delta, errors


def check(a):
    assert len(a["meshes"]) == 2 and not a["qualified"] and not a["ripple_verified"]
    cond, design = a["conditions"], a["design"]
    evidence = []
    for row in a["meshes"]:
        rail = row["rail"]
        assert a["board"] == rail["board"] == design["key"]
        z, v, residual = solve(rail)
        err = np.max(np.abs(z - rail["port_matrix"]["ohm"]))
        assert err < 1e-8
        low, high = pulse(z, cond["pulse"])
        pp = high - low
        p = row["pulse"]
        assert max(abs(pp-p["ripple_mv_pp"]), abs(high-p["end_on_mv"]),
                   abs(low-p["before_rise_mv"])) < 1e-7
        wire = [ch["series_ohm"] for ch in row["channels"]]
        delta, errors = channel_errors(design, wire, cond, v)
        assert abs(delta * 1e6 - row["reference_delta_uv"]) < 0.01
        for worst, ch in zip(errors, row["channels"], strict=True):
            assert abs(worst - ch["error_mv"]) < 1e-5
        evidence.append(dict(factor=row["factor"], checks=residual, z_ohm=z.tolist(),
                             max_matrix_error_ohm=err, reference_uv=delta*1e6,
                             ripple_pp_mv=pp, channel_errors_mv=errors))
    return evidence


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if not __debug__ or args.out.exists():
        raise SystemExit("fresh output directory and enabled assertions required")
    q = read("examples/acceptance/precision-review.json")
    detail = dict(q, detail=True, conditions=dict(q["conditions"], matrices=True))
    a = run(detail, exe=args.exe)
    crosscheck = check(a)
    assert a["ok"] and a["status"] == "conditional"
    cases = {}
    sweep = []
    import time
    start = time.perf_counter()
    for name, extra in [("nominal", {}), ("leak", {"extra_leak_na": 10}),
                        ("drift", {"extra_ref_ppm": 45}),
                        ("pulse", {"pulse": dict(q["conditions"]["pulse"], delta_ma=4)})]:
        sweep.append(dict(q["conditions"], **extra))
        d = run(dict(q, conditions=sweep[-1]), strict=False, exe=args.exe)
        assert "error" not in d and d["board"] == a["board"] and not d["measured"] and not d["guaranteed"]
        assert d["ok"] == (name == "nominal")
        if name == "nominal":
            assert d["worst_mv"] == a["worst_mv"]
        elif name == "pulse":
            assert d["pulse_margin_mv"] < 0 < d["margin_uv"]
        else:
            assert d["margin_uv"] < 0
        cases[name] = d
    separate_s = time.perf_counter() - start
    start=time.perf_counter()
    batch = run(dict(q, sweep=sweep[1:]), strict=False, exe=args.exe)
    batch_s=time.perf_counter()-start
    assert "error" not in batch and batch["board"] == a["board"] and batch["primary_ok"] and not batch["ok"]
    assert batch["cost"]["port_reductions"] == 2 and len(batch["sweep"]) == 3
    for r, v in zip(batch["sweep"], list(cases.values())[1:]):
        assert all(x==v[k] for k,x in r.items())
    for trial in [[{}]*33, [{"matrices": False}], [False], [{"pulse": None}]]:
        assert run(dict(q,sweep=trial), strict=False, exe=args.exe)["status"] == "error"
    invalid = [{"extra_ref_ppm": -1}, {"extra_leak_na": -1}, {"detail": True},
               {"pulse": None}, {"typo": 2}]
    for k in ("period_us", "on_us", "effective_nf", "esr_mohm", "source_mohm", "delta_ma"):
        trial = dict(q["conditions"]["pulse"])
        trial[k] = [0, 1] if isinstance(trial[k], list) else -1
        invalid.append({"pulse": trial})
    for cond in invalid:
        fault = run(dict(q, conditions=cond), strict=False, exe=args.exe)
        assert fault["status"] == "error"
    save(args.out / "summary.json", dict(engine=sha(args.exe), cases=cases,
            source=sha(Path("examples/acceptance/precision-review.json")), checks=crosscheck,
            conditions=a["conditions"], rejected=invalid, qualified=False, batch=batch, separate_s=separate_s, batch_s=batch_s))
    print({k: (d["margin_uv"], d["pulse_margin_mv"]) for k, d in cases.items()})


if __name__ == "__main__":
    main()
