"""Predeclared software oracles: numpy, elementary complex impedance, exponential transients."""

import tempfile
import math
import random
import copy
from pathlib import Path
import numpy as np
from lab_015 import SPEC, SEAL, OUT, EXE, capture, channel, run, lab, dump
from bench_040 import Probe


def dataset(model, scale, rng):
    nominal = dict(
        ohm=[47000],
        capacitance=[1e-8],
        esr=[0.2],
        dcr=[0.08],
        path=[0.04],
        offset=[0.0008],
        gain=[-2.12],
        reference=[0.003],
        pole=[-2.12, 159],
        thermal=[24, 6],
        line=[-0.5, 0.4],
    )[model]
    truth = np.array(nominal) * scale
    bounds = [sorted([v * 0.5, v * 1.5]) for v in nominal]
    rows = []
    for j in range(48):
        u = (j + 1) / 48
        x = u
        a = truth[0]
        drive = 1.0
        sig = abs(a) * 0.001
        if model == "pole":
            x = 10 ** (1 + 2 * u)
            transfer = truth[0] / complex(1, x / truth[1])
            y = -abs(transfer)
            sig = 0.001
        elif model == "thermal":
            x = u * 30
            drive = 0.4 + 0.3 * (j % 3)
            y = -drive * a * math.expm1(-x / truth[1])
        elif model == "line":
            y = np.polyval(truth, x)
        elif model == "capacitance":
            x *= 3e-8
            y = -math.expm1(-x / a)
            sig = 0.0003
        elif model == "esr":
            drive = 1e-5
            x = 2e5 * u
            y = abs(a + 1 / complex(0, 2 * math.pi * x * drive))
        elif model in ("offset", "reference"):
            drive = 1 if model == "reference" else 3 + u
            y = math.fsum([a * drive, x])
        else:
            y = x * a
        rows.append(
            dict(
                id=f"{model}-{j}",
                x=x,
                y=y + rng.gauss(0, sig),
                drive=drive,
                sigma=sig,
                serial=j % 3,
                set="holdout" if j % 3 == 0 else "train",
            )
        )
    return dict(
        model=model,
        initial=nominal,
        bounds=bounds,
        samples=rows,
        split="serial",
        evidence_source="synthetic",
        huber=1.5,
    ), truth


def fits(rng):
    records = []
    for m in SPEC["fit"]["models"]:
        for scale in SPEC["fit"]["scales"]:
            q, truth = dataset(m, scale, rng)
            r = lab("calibrate", **q)
            e = max(abs(r["parameters"] / truth - 1))
            corrupt = copy.deepcopy(q)
            for row in corrupt["samples"]:
                if row["set"] == "holdout":
                    row["y"] += SPEC["fit"]["wrong_holdout_sigma"] * row["sigma"]
            bad = lab("calibrate", **corrupt)
            records.append(
                dict(
                    model=m,
                    scale=scale,
                    truth=truth.tolist(),
                    estimate=r["parameters"],
                    max_relative=e,
                    before=r["holdout_before"]["rmse"],
                    after=r["holdout_after"]["rmse"],
                    z=r["holdout_after"]["normalized_rmse"],
                    status=r["status"],
                    passed=bool(
                        e < SPEC["fit"]["relative_error_max"]
                        and r["status"] == "holdout_pass"
                    ),
                    wrong_accepted=bad["status"] == "holdout_pass",
                )
            )
    return records


def waves(folder):
    f = SPEC["wave"]
    n = f["n"]
    fs = f["sample_rate_hz"]
    t = np.arange(n) / fs
    raw = folder / "raw"
    records = []
    for hz in f["hz"]:
        for a in f["amplitude"]:
            x = a * np.sin(2 * np.pi * hz * t)
            y = 1.5 * a * np.sin(2 * np.pi * hz * t + 0.31)
            np.stack([x, y], axis=1).astype("<f8").tofile(raw)
            dst = folder / f"sin{a}-{hz}"
            r = run(capture(raw, dst, channels=[channel("IN"), channel()]))
            z = lab(
                "spectrum",
                record=dst,
                channel="OUT",
                reference="IN",
                fft=n,
                view="full",
            )
            assert lab("replay", record=dst)["status"] == "reproduced"
            psd = np.array([v["psd"] for v in z["spectrum"]])
            w = np.hanning(n + 1)[:-1]
            oracle = abs(np.fft.rfft(y * w)) ** 2 / (fs * (w @ w))
            oracle[1:-1] *= 2
            errors = [
                abs(r["first"]["rms"] / np.std(x) - 1),
                abs(z["peak"]["hz"] / hz - 1),
                abs(z["peak"]["phase_deg"] / math.degrees(0.31) - 1),
                abs(z["peak"]["gain"] / 1.5 - 1),
                float(np.max(abs(psd - oracle)) / max(oracle)),
            ]
            records.append(
                dict(
                    a=a,
                    hz=hz,
                    max_relative=max(errors),
                    passed=bool(max(errors) < f["max_relative_error"]),
                )
            )
    return records


def perturb(folder):
    f = SPEC["wave"]
    n = f["n"]
    fs = f["sample_rate_hz"]
    t = np.arange(n) / fs
    a = np.sin(2 * np.pi * 64 * t)
    delta = 2 * np.pi * 64 / fs
    rng = np.random.default_rng(SPEC["seed"])
    rows = []
    for kind in f["perturbations"]:
        for k in f["severity"]:
            b = a.copy()
            u = t.copy()
            opts = channel(range=1.5)
            idx = 100
            if kind in ("white", "colored", "multiple"):
                noise = rng.normal(size=n) * k * 0.01
                if kind == "colored":
                    noise = np.convolve(noise, [1, 0.6, 0.4], mode="same")
                b += noise
            if kind in ("multiple", "drift"):
                b += k * 0.01 * t
            if kind == "quantization":
                b = np.round(b * (8 * k)) / (8 * k)
            if kind == "jitter":
                u += rng.uniform(-0.02, 0.02, n) * k / fs
            if kind == "loss":
                u = np.delete(u, slice(idx, idx + k))
                b = np.delete(b, slice(idx, idx + k))
            if kind in ("glitch", "multiple"):
                b[idx] = 2.0 * k
            if kind == "clip":
                opts["range"] = 1 - 0.1 * k
                b = np.clip(b, -opts["range"], opts["range"])
            if kind == "shift":
                b = np.roll(b, k)
            if kind == "swap":
                b = -k * a
            if kind == "units":
                b *= 1000**k
            if kind == "probe":
                b *= 1 / (1 + 0.05 * k)
            if kind == "meter":
                b += 0.005 * k
            path = folder / f"{kind}-{k}"
            raw = folder / "raw"
            np.stack([u, b], axis=1).astype("<f8").tofile(raw)
            r = run(
                capture(
                    raw,
                    path,
                    implicit_time=False,
                    channels=[opts],
                    evidence_source="synthetic_fault",
                )
            )
            stats = r["first"]
            ok = all(
                np.isclose(stats[key], v, atol=1e-9)
                for key, v in [
                    ("mean", b.mean()),
                    ("std", b.std()),
                    ("pp", np.ptp(b)),
                    ("rms", np.sqrt(b @ b / len(b))),
                ]
            )
            if kind in ("jitter", "loss"):
                ok &= r["irregular"] and r["gaps"] == int(kind == "loss")
            if kind == "clip":
                ok &= stats["clipped_samples"] == int(sum(abs(b) >= opts["range"]))
            if kind in ("glitch", "multiple"):
                ok &= stats["short_pulses"] >= 1
            if kind in ("shift", "swap", "units", "probe"):
                z = lab("spectrum", record=path, channel="OUT", fft=n)
                ok &= np.isclose(z["peak"]["amplitude"], max(abs(b)), rtol=1e-6)
            rows.append(
                dict(
                    case=kind,
                    severity=k,
                    passed=bool(ok),
                    gaps=r["gaps"],
                    std=stats["std"],
                    clips=stats["clipped_samples"],
                    short=stats["short_pulses"],
                    one_sample=stats["single_sample_excursions"],
                    phase_shift_if_applied=k * delta if kind == "shift" else None,
                )
            )
    return rows


CIRCUIT = dict(
    ri=47000,
    rf=100000,
    c=1e-8,
    rs=10,
    vin=5,
    vcc=3.3,
    reference=3.3,
    input=1.65,
    load=1e5,
)
UNC = [
    0.002,
    0.01,
    1,
    0.002,
    0.01,
    0.005,
    0.002,
    0.002,
    0.01,
    50,
    100,
    1e-10,
    0.02,
    100,
    0.02,
    100,
    0.01,
    0.01,
    0.01,
]


def inject(case, severity, rng):
    # Independent finite gain nodal solution; 0.2*severity is deliberately not the search result.
    a = 0.2 * severity
    ri = 47000 * (1 + a * (case in ("wrong_r", "multiple")))
    if case == "open":
        ri = 1e9
    rf = 100000 * (1 + a * (case == "wrong_part"))
    cap = 0 if case == "missing" else 1e-8 * (1 + a * (case == "wrong_c"))
    stray = a * 1e-8 if case == "parasitic" else 0
    ref = 3.3 * (1 + 0.1 * a * (case in ("reference", "multiple")))
    vin = 5 * (1 - 0.4 * a * (case == "supply"))
    offset = 0.03 * a * (case == "offset")
    rc = a * 47000 if case == "contact" else 0
    rl = 1e5 / (1 + 10 * a * (case == "load"))
    gi = 1 / (ri + rc + 10)
    gf = 1 / rf

    def solve(v, f):
        y = gf + 2j * np.pi * f * max(cap + stray, 1e-12)
        # Differential equation KCL at summing junction and independent controlled-source row.
        return np.linalg.solve([[gi + y, -y], [1, 1e-5]], [v * gi, ref / 2 + offset])[1]

    bias = solve(1.65, 0).real
    slope = (solve(2, 0) - solve(1, 0)).real
    gain = slope
    lo, hi = 0.0, 1e8
    for _ in range(48):
        mid = (lo + hi) * 0.5
        if abs(solve(2, mid) - solve(1, mid)) * 2**0.5 > abs(gain):
            lo = mid
        else:
            hi = mid
    src = 1.65
    probe = unit = channel_id = 1
    if case == "short":
        bias = gain = slope = rl = 0
    if case == "swap":
        src, bias = bias, src
        gain = 1 / gain
        channel_id = 0
    if case == "attenuation":
        probe = 0.1
    if case == "units":
        unit = 1000
    cont = 0 if case == "open" else (1 / (1 + a) if case == "contact" else 1)
    raw = [
        bias * probe * unit,
        gain * probe * unit,
        mid,
        ref,
        vin,
        3.3,
        src,
        ref / 2,
        slope,
        ri,
        rf,
        cap,
        cont,
        rl,
        probe,
        200 if case == "undersample" else 100000,
        unit,
        int(case != "revision"),
        channel_id,
    ]
    return {
        key: float(v)
        + rng.gauss(0, SPEC["diagnosis"]["independent_noise_sigma"] * sigma)
        for key, v, sigma in zip(
            SPEC["diagnosis"]["observations"], raw, UNC, strict=True
        )
    }


def diagnosis():
    spec = SPEC["diagnosis"]
    rand = random.Random(SPEC["seed"])
    noise = random.Random(SPEC["seed"])
    p = Probe(EXE)
    rows = []

    def query(obs):
        r, row = p.call(
            "inspect",
            topic="experiment",
            query=dict(op="next", observations=obs, circuit=CIRCUIT),
        )
        assert row["ok"], r
        return dict(
            status=r["status"],
            top=r["top"],
            alarm=r["alarm"],
            next=r["next"] and r["next"]["test"],
        )

    try:
        for name in spec["faults"]:
            for k in spec["severity"]:
                all_x = inject(name, k, noise)
                rec = dict(fault=name, severity=k, full=query(all_x))
                for policy in spec["policies"]:
                    tests = list(all_x)
                    if policy == "random":
                        rand.shuffle(tests)
                    obs = {}
                    r = query(obs)
                    while r["status"] == "unknown" and len(obs) < spec["budget"]:
                        key = r["next"] if policy == "active" else tests[len(obs)]
                        if key is None:
                            break
                        assert key not in obs
                        obs[key] = all_x[key]
                        r = query(obs)
                    rec[policy] = dict(**r, order=list(obs))
                rows.append(rec)
    finally:
        p.close()
    summary = {}
    for policy in ["full", *spec["policies"]]:
        singles = [x for x in rows if x["fault"] not in ("healthy", "multiple")]
        injected = [x for x in rows if x["fault"] != "healthy"]
        controls = [x for x in rows if x["fault"] == "healthy"]
        summary[policy] = dict(
            n=len(rows),
            rank_n=len(singles),
            top1=sum(x["fault"] == x[policy]["top"][0] for x in singles),
            top3=sum(x["fault"] in x[policy]["top"] for x in singles),
            positive_n=len(injected),
            miss=sum(not x[policy]["alarm"] for x in injected),
            control_n=len(controls),
            false_alarm=sum(x[policy]["alarm"] for x in controls),
            unknown=sum(x[policy]["status"] == "unknown" for x in rows),
            mean_tests=sum(
                len(x[policy].get("order", spec["observations"])) for x in rows
            )
            / len(rows),
        )
    return rows, summary


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as name:
        d = Path(name)
        samples = waves(d)
        faults = perturb(d)
    fit = fits(random.Random(SPEC["seed"]))
    diag, stats = diagnosis()
    results = dict(
        protocol_sha256=SEAL,
        seed=SPEC["seed"],
        evidence_source="synthetic",
        fits=fit,
        waves=samples,
        perturbations=faults,
        diagnosis=diag,
        summary=stats,
    )
    dump(OUT / "accuracy.json", results)
    print(stats)
    for case in [fit, samples, faults]:
        print(len(case), "failed", [x for x in case if not x["passed"]])
    print("accepted corrupt holds", sum(x["wrong_accepted"] for x in fit))
    assert len(fit) * 2 + len(samples) + len(faults) + len(diag) >= 100


if __name__ == "__main__":
    main()
