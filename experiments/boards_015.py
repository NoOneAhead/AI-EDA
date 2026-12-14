"""A/B/C/D board experiments. No hardware, no change to archived jobs or library."""

from pathlib import Path
import tempfile
import math
import random
import shutil
import numpy as np
from lab_015 import (
    DUT,
    EX,
    CONDITIONS,
    OUT,
    run,
    lab,
    channel,
    capture,
    read,
    dump,
    SPEC,
)
from boards_014 import verify_exchange
from boards_012 import sealed, stress_check
import reference_010


def mechanical(root):
    d = read(DUT)
    guide = read("examples/assembly/poses.json")["base"]
    guide["board"] = read(d["assembly"])["board"]
    d["assembly"] = guide
    plan = lab("plan", dut=d, view="full")
    did = plan["provenance"]["dut"]
    table = root / "dimensions.json"
    rows = [
        dict(
            object="R1",
            dimension="clearance",
            nominal_um=100,
            um=-100,
            sigma_um=15,
            away=[-1, 0],
        )
    ]
    for obj, axis in [
        ("J1", "mating"),
        ("J2", "pin_projection"),
        ("U2", "height"),
        ("pcb", "warp"),
        ("case", "width"),
        ("fixture", "contact"),
    ]:
        rows.append(dict(object=obj, dimension=axis, um=120, sigma_um=20))
    dump(
        table,
        dict(
            dut=did,
            source="synthetic fixture injection; no instrument",
            conditions={"temp_c": 25},
            rows=rows,
        ),
    )
    data = root / "dims"
    rec = lab("mechanical", dut=d, table=table, out=data, view="full")
    assert rec["status"] == "unknown" and not rec["applied"]
    out = root / "repair"
    q = dict(
        op="repair",
        dut=d,
        evidence=data,
        evidence_sha256=rec["record"],
        classification="fixture",
        ref="R1",
        grid_um=125,
        out=out,
        view="full",
    )
    run(dict(q, evidence_sha256="forged"), fail=True)
    result = run(q)
    trials = []
    print("mechanical", result.get("review_first"), flush=True)
    for trial in result["branches"]["trials"]:
        row = {
            k: trial.get(k)
            for k in ["path", "status", "error", "metrics", "cold_match", "conflicts"]
        }
        print(row, flush=True)
        if trial.get("cold_match"):
            assert (
                trial.get("design", {}).get("board")
                and Path(trial["design"]["board"]).exists()
            )
            actual = run(
                dict(op="check", design=trial["design"], view="full"), tool="assembly"
            )
            assert actual["revision"] == trial["revision"]
            row["replayed"] = actual["status"]
            folder = out / "branches" / trial["path"]
            row["stress"] = verify_job(folder / "job")
            row["cam"] = run_verify(folder / "cam")
            c = dict(d, assembly=trial["design"], job=(folder / "job").as_posix())
            row["retest"] = lab("fixture", dut=c)
        trials.append(row)
    assert any(t.get("replayed") == "unknown" for t in trials)
    return dict(
        observations=rows,
        base=did,
        mechanical_status=rec["status"],
        orders=result["branches"]["orders"],
        trials=trials,
        selected=result["selected"],
        physical=False,
    )


def verify_job(path):
    h, s, e = sealed(path)
    a = e["analysis"]["intent"]
    assert len(a["corners"]) == 32 and all(r["in_mask"] for r in a["corners"])
    checks = stress_check(s, a)
    return dict(corners=32, stress=checks, goals=s["intent"]["output"])


def run_verify(path):
    import subprocess
    import json
    from lab_015 import EXE

    r = json.loads(subprocess.check_output([EXE, "manufacturing_verify", path]))
    assert r["status"] == "exact_replay"
    return r["status"]


def control():
    path = Path("output/v0.9.0/sensor_gain")
    spec, _, load = reference_010.bind(path)
    report, *ctx = reference_010.prev.verify_case(path)
    original = reference_010.sweep(spec, ctx)
    old = read("output/v0.9.0/engineering.json")["sensor_gain"]["additional_scenarios"][
        "joint"
    ]
    assert (
        load == 100000
        and original["failed"] == old["failed"] > 0
        and original.pop("fail_map_b64_zlib") == old["fail_map_b64_zlib"]
    )
    return dict(
        divider=original,
        nominal=report["ranges"],
        reference=verify_job(Path(read(DUT)["job"])),
    )


def calibration(root):
    rng = random.Random(SPEC["seed"])
    rf = 100000.0
    rin = 47008.0
    cap = 1.003e-8
    frequencies = np.geomspace(1, 3000, 64)
    samples = []
    points = []
    for i, f in enumerate(frequencies):
        impedance = 1 / (1 / rf + 2j * np.pi * f * cap)
        y = -abs(impedance / (rin + 10)) + rng.gauss(0, 0.00004)
        points.append(
            dict(hz=f, input=0.35, output=y * 0.35, sigma_in=1e-5, sigma_out=0.00002)
        )
        samples.append(
            dict(
                id=f"ac-{i}",
                band="low" if i < 40 else "high",
                set="train" if i < 40 else "holdout",
                x=f,
                y=y,
                sigma=0.00008,
            )
        )
    q = dict(
        model="pole",
        scope="sample",
        bounds=[[-2.18, -2.05], [140, 175]],
        initial=[-2.12714, 159.157],
        split="band",
        samples=samples,
        dut=DUT,
        evidence_source="synthetic",
    )
    overlay = root / "overlay"
    r = lab("calibrate", **q, out=overlay, view="full")
    print("fit", r["status"], r.get("eir"), flush=True)
    assert r["status"] == "validated", r.get("recheck")
    repeat = lab("validate", record=overlay)
    assert repeat["reproduced"]
    pred = lab(
        "simulate",
        dut=DUT,
        overlay=overlay,
        overlay_sha256=r["record"],
        conditions=CONDITIONS,
    )
    for k in ["nominal", "recheck"]:
        assert r[k]["corners"] == 32 and [x["samples"] for x in r[k]["sweeps"]] == [
            65536,
            2097152,
        ]
    before = abs(159.157 - 1 / (2 * math.pi * rf * cap))
    assert abs(pred["metrics"]["fc"] - 1 / (2 * math.pi * rf * cap)) < before
    for k in ["request", "provenance", "out"]:
        r.pop(k, None)
    return dict(
        fit=r,
        prediction=pred,
        repeat=repeat,
        truth=[rin, cap],
        sweep=lab("response", points=points),
    )


def electrical(root):
    plan = lab("plan", dut=DUT, view="full", out=root / "plan")
    points = plan["nets"]
    assert (
        set(points) == set("VIN GND IN OUT VREF REF VCC".split())
        and plan["blocked"] == 0
    )
    f = lab(
        "fixture",
        dut=DUT,
        barrels_um=[2800, 2000, 1400],
        view="full",
        out=root / "fixture",
    )
    assert (
        f["trials"][0]["pair_conflicts"]
        and f["selected"] > 0
        and f["status"] == "clear"
    )
    mesh = verify_exchange(root / "fixture/fixture")
    assert mesh["objects"] > 14
    p = root / "prediction"
    a = lab("simulate", dut=DUT, conditions=CONDITIONS, out=p)
    m = a["metrics"]
    assert 1.6 < m["bias"] < 1.7 and -2.18 < m["gain"] < -2.05 and 140 < m["fc"] < 175
    dc = {}
    captures = []
    rng = np.random.default_rng(SPEC["seed"])
    for serial, vref in enumerate([3.30, 3.366, 3.301]):
        d = read(DUT)
        d["serial"] = f"virtual-{serial + 1:02d}"
        if serial == 2:
            d["lot"] = "synthetic-B"
        # Independent dc via ideal op amp, high gain. Ripple and Gaussian instrument error retained.
        bias = (1 + 100000 / 47010) * vref / 2 - 100000 / 47010 * 1.65
        truth = dict(VIN=5, GND=0, IN=1.65, OUT=bias, REF=vref / 2, VREF=vref, VCC=3.3)
        raw = root / f"capture{serial}.csv"
        times = np.arange(64) / 1000
        data = np.stack(
            [
                times,
                *[
                    truth[k]
                    + 0.0003 * np.sin(2 * np.pi * 50 * times)
                    + rng.normal(0, 0.0001, len(times))
                    for k in points
                ],
            ],
            axis=1,
        )
        np.savetxt(
            raw, data, delimiter=",", header="time_s," + ",".join(points), comments=""
        )
        dst = root / f"scope{serial}"
        q = capture(
            raw,
            dst,
            dut=d,
            format="csv",
            rate_hz=1000,
            bandwidth_hz=200,
            implicit_time=False,
            channels=[channel(k, low=0, high=5) for k in points],
            evidence_source="synthetic_fault",
        )
        r = run(q)
        assert lab("replay", record=dst)["status"] == "reproduced"
        if serial == 1:
            a = lab("simulate", dut=d, conditions=CONDITIONS, out=root / "prediction-b")
            pred = root / "prediction-b"
        else:
            pred = p
        pairs = [dict(channel=k, metric=k) for k in points]
        result = lab(
            "report",
            prediction=pred,
            observation=dst,
            unit="V",
            pairs=pairs,
            out=root / f"report{serial}",
            view="full",
        )
        expected = ["within_screen", "deviation", "incomparable"][serial]
        assert result["status"] == expected, result
        captures.append(str(dst))
        dc[d["serial"]] = dict(
            status=expected, raw=r["provenance"]["source"], comparison=result
        )
        if serial == 1:
            sig = lab("inspect", record=dst, view="full")["index"]["metrics"]
            measures = {"bias": sig["OUT"]["mean"]}
            first = lab("next", dut=d, observations=measures)
            measures.update(
                vref=sig["VREF"]["mean"], ref=sig["REF"]["mean"], vin=sig["VIN"]["mean"]
            )
            diag = lab("diagnose", dut=d, capture=dst)
            assert diag["top"][0] == "reference"
            dc["trace"] = [first, diag]
    cohort = lab("cohort", records=captures, by="lot", channel="OUT", metric="mean")
    assert len(cohort["groups"]) == 2
    grid = []
    for temp in [-20, 25, 70]:
        for load in [50000, 100000, 200000]:
            z = lab(
                "simulate",
                dut=DUT,
                conditions=dict(CONDITIONS, temp_c=temp, load_ohm=load),
            )
            grid.append([temp, load, z["metrics"]])
    probe = lab(
        "simulate",
        dut=DUT,
        conditions=dict(
            CONDITIONS,
            probe_ohm=1e6,
            probe_net="REF",
            probe_f=1e-11,
            probe_load="1M || 10pF",
        ),
    )
    return dict(
        plan=plan["count"],
        groups=plan["capture_groups"],
        contacts=points,
        mesh=mesh,
        fixture=f["trials"],
        nominal=m,
        dc=dc,
        cohort=cohort,
        grid=grid,
        probe=probe["metrics"],
    )


def adc(root):
    dut = (EX / "adc.json").as_posix()
    plan = lab("plan", dut=dut, view="full")
    chans = ["OUT", *[f"CH{i}_OUT" for i in range(2, 5)]]
    t = np.arange(8192) / 8192
    src = 0.1 * np.sin(2 * np.pi * 64 * t)
    rows = []
    for shared, local in [(False, False), (True, False), (False, True), (True, True)]:
        k = len(rows)
        ref = 3.3 + 0.02 * shared
        nominal = -100000 / 47010
        sens = (1 - nominal) / 2
        base = 1.65 + sens * (ref - 3.3)
        waves = [
            1.65 + src,
            *[
                base + nominal * src + (0.035 - 0.25 * src) * (local and j == 2)
                for j in range(4)
            ],
            np.full_like(t, ref),
        ]
        names = ["IN", *chans, "VREF"]
        raw = root / f"adc{k}.bin"
        np.stack(waves, axis=1).astype("<f8").tofile(raw)
        dst = root / f"adc{k}"
        spec = capture(
            raw,
            dst,
            dut=dut,
            channels=[channel(id) for id in names],
            conditions=dict(
                CONDITIONS, stimulus="synchronous sine 64 Hz", window_s=[0, t[-1]]
            ),
            evidence_source="synthetic_fault",
        )
        run(spec)
        stats = lab("inspect", record=dst, view="full")["index"]["metrics"]
        measured = []
        for id in chans:
            peak = lab(
                "spectrum", record=dst, channel=id, reference="IN", remove_mean=True
            )["peak"]
            measured.append(
                dict(
                    id=id,
                    gain=math.cos(math.radians(peak["phase_deg"])) * peak["gain"],
                    bias=stats[id]["mean"],
                )
            )
        report = lab(
            "diagnose",
            channels=measured,
            expected_reference=3.3,
            reference=stats["VREF"]["mean"],
            expected_gain=nominal,
            expected_bias=1.65,
            sensitivity=sens,
            reference_sigma=0.001,
            bias_sigma=0.002,
            gain_sigma=0.01,
        )
        assert report["shared_reference"] == shared
        assert [r["id"] for r in report["local"]] == (["CH3_OUT"] if local else [])
        rows.append(report)
    return dict(steps=plan["count"], captures=plan["capture_groups"], cases=rows)


def controller(root):
    dut = (EX / "mcu.json").as_posix()
    plan = lab("plan", dut=dut, view="full")
    assert (
        plan["blocked"]
        and plan["functional"] == "unverified"
        and lab("simulate", dut=dut)["status"] == "blocked"
    )
    raw = root / "reset.bin"
    t = np.arange(4096) / 65536
    np.stack(
        [np.minimum(t / 0.001, 1) * 3.3, (np.sin(2 * np.pi * 2048 * t) > 0) * 3.3],
        axis=1,
    ).astype("<f8").tofile(raw)
    path = root / "mcu"
    run(
        capture(
            raw,
            path,
            dut=dut,
            channels=[
                channel("NRST", low=0, high=3.3),
                channel("SCL", low=0, high=3.3),
            ],
            conditions={"stimulus": "synthetic reset and SCL pattern only"},
            rate_hz=65536,
            bandwidth_hz=25000,
        )
    )
    stats = lab("inspect", record=path, view="full")["index"]["metrics"]
    assert np.isclose(stats["NRST"]["rise_s"], 0.0008)
    return dict(
        blocked=plan["blocked"],
        supply=[x for x in plan["bindings"] if x["net"] in ("VIN", "GND", "V33")],
        timing=[x for x in plan["steps"] if x["purpose"] == "timing"],
        synthetic=stats,
        functional=plan["functional"],
    )


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        result = {}
        for task in [electrical, control, calibration, adc, controller, mechanical]:
            print(task.__name__, flush=True)
            result[task.__name__] = task() if task == control else task(root)
        for orig, dest in [
            ("fixture/fixture", "fixture"),
            ("report1", "deviation"),
            ("overlay", "overlay"),
            ("scope1", "capture"),
            ("prediction-b", "prediction"),
            ("plan", "plan"),
            ("dims", "dimensions"),
        ]:
            shutil.copytree(root / orig, OUT / dest, dirs_exist_ok=True)
        shutil.copyfile(root / "fixture/wiring.csv", OUT / "wiring.csv")
        shutil.copyfile(root / "dimensions.json", OUT / "dimensions-input.json")
        linked = read(OUT / "deviation" / "record.json")["provenance"]
        for k, folder in [("prediction", "prediction"), ("observation", "capture")]:
            assert linked[k] == (OUT / folder / "review.sha256").read_text(
                encoding="ascii"
            )
        dump(OUT / "boards.json", result)


if __name__ == "__main__":
    main()
