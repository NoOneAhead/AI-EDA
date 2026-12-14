"""Externally clocked offline records only. Tolerances fixed before sweeps."""

from common_024 import run, read, save, sha, Path, deepcopy, ThreadPoolExecutor, os
import numpy as np
import time

P = Path("examples/system27")
O = Path(os.getenv("POWER27_OUT", "output/v0.27.0"))
B = Path("output/v0.26.0")


def periodic(q):
    q.update(
        op="periodic",
        detail=True,
        stop_s=50e-6,
        step_s=120e-9,
        pss=dict(
            common_period=True,
            cycles=20,
            method="newton",
            abs=2e-5,
            rel=2e-4,
            charge_c=1e-10,
            flux_wb=1e-9,
            energy_j=2e-10,
            energy_rel=1e-3,
        ),
    )
    return q


def half(i=7, j=0):
    q = periodic(read(B / f"C/check/{i}-{j}.json")["trial"]["query"])
    q.update(
        edges=[[10e-6, 1.5e-7], [35e-6, 1.5e-7]],
        load_h=0.001,
        load_ohm=4,
        emf_v=0,
        basis="Same PCB, parts and corner. External continuous 50% 20kHz PWM, RL to supply return instead of DPT fixture. 3A nominal mean, not peak.",
    )
    q["pss"]["bins_s"] = [10e-6, 11e-6, 35e-6, 36e-6]
    return q


def three(i=0):
    q = periodic(read(B / f"D/pcb4/{i}/request.json"))
    q.update(
        basis="External phase-shifted commands. Same bridge, load and return. Constant back EMFs.",
        estimator="all",
    )
    for j, p in enumerate(q["phases"]):
        p["edges"] = [[(5 + j * 2) * 1e-6, 150e-9], [(30 + j * 2) * 1e-6, 150e-9]]
    return q


def execute(q, d, trace=True, exe=None):
    save(d / "request.json", q)
    t = time.perf_counter()
    v = run(q, strict=False, **({"exe": exe} if exe else {}))
    elapsed = time.perf_counter() - t
    waves = {}
    if "wave" in v:
        w = v.pop("wave")
        waves["power"] = (
            np.array(w) if "phases" in q else np.array([[t, *x] for t, x in w])
        )
    for x in v.get("sampling", {}).get("traces", []):
        waves[f"f{x['filter']}_p{x['phase']}"] = np.array(x.pop("wave"))
    if trace and waves:
        np.savez_compressed(d / "trace.npz", **waves)
    save(d / "result.json", v)
    a = v.get("cycle", {})
    l = a.get("ledger", {})
    summary = [
        str(d),
        round(elapsed, 3),
        v.get("ok"),
        a.get("iterations"),
        a.get("max_ratio"),
        l.get("error_j"),
        l.get("branches", {}).get("snub_r", {}).get("w"),
        v.get("error"),
    ]
    print(*summary, flush=True)
    return summary


def scenario(i):
    q = three()
    j = i % 6
    shift = [2, 0.75, 1, 1.5, 2.5, 1.25][j]
    for p, z in enumerate(q["phases"]):
        z["edges"] = [
            [(5 + p * shift) * 1e-6, 150e-9],
            [(30 + p * shift) * 1e-6, 150e-9],
        ]
        z["emf_v"] *= [1, -1, 1.6, -0.65, 0.7, -1.2][j]
    if i == 6:
        q.update(compact="charge")
    if i == 7:
        q.update(rg_ohm=47, rg_high_ohm=47, text=q["text"].replace('"30"', '"47"'))
    q["monitor"].update(
        samples_s=[
            (base + 2 * shift + delay) * 1e-6
            for base in (5, 30)
            for delay in (1.2, 4.5, 6.172)
        ],
        observable_a=0.02,
    )
    q["pss"]["bins_s"] = [
        t * 1e-6 for base in (5, 30) for t in [base, base + 2 * shift + 1]
    ]
    return q


def corner(i, j):
    # Terminal waveform and DC path differ from DPT. Keep all paired
    # electrical corners and store original pulsed fixture parameters too.
    q = half(7 if i == 27 else i)
    s = read("examples/field26/C.json")["scenarios"][j]
    q["original_corner"] = s.copy()
    q["driver"].update({k: s.pop(k) for k in ["up_ohm", "down_ohm"]})
    s.pop("load_h")
    q.update(s)
    if i in (7, 27):
        q["bom"] = read("library/power/servo27/snubber.json")["parts"]
        if i == 27:
            q["bom"]["Csn"] = q["bom"]["C_alt"]
        del q["bom"]["C_alt"]
        for ref, r in q["bom"].items():
            q["text"] = (
                "\n".join(
                    a.replace(a.split('"')[3], r["mpn"])
                    if a.startswith(ref + " = ")
                    else a
                    for a in q["text"].splitlines()
                )
                + "\n"
            )
            q["snubber"][r["key"]] = r["si"]
    return q


def sweep(name, exe=None):
    if name == "B":
        jobs = [
            (corner(i, j), O / f"B/{i}/{j}", j in [0, 12])
            for i in (0, 1, 7, 27)
            for j in range(16)
        ]
    elif name == "C":
        jobs = [(scenario(i), O / f"C/{i}", i in (0, 6, 7)) for i in range(8)]
    with ThreadPoolExecutor(int(os.getenv("JOBS27", "7"))) as pool:
        out = list(pool.map(lambda w: execute(*w, exe=exe), jobs))
    save(O / name / "times.json", out)
