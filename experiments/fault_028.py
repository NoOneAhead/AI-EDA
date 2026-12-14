"""FMEA stimuli share the actual comparator and latch net contract."""

from search_028 import *


def inputs():
    f = read("examples/system27/faults.json")
    f.update(op="dynamic_fault")
    path = O / "F/system.json"
    board = read(path)["boards"][0]
    pins = board["expected"]
    for pin in [f"K{k}.{j}" for k in range(3) for j in (1, 2, 13, 14)] + [
        "KT.4",
        "POR.2",
        "KL.1",
        "RPULL0.1",
    ]:
        assert pins[pin] == "TRIP"
    for pin in ["KL.6", "KE.1", "KE.19", "RPULL2.1"]:
        assert pins[pin] == "INHIBIT"
    for j, s in enumerate(f["chain"]["detectors"]):
        amp = j < 3
        sensor = ("K" + str(j // 2)) if j < 6 else ("KT" if j == 6 else "POR")
        ids = [4, 7] if j % 2 == 0 else [8, 11]
        for pin in ids if j < 6 else [1 if j == 6 else 3]:
            assert pins[sensor + "." + str(pin)] == (s["id"] if j != 7 else "V33")
        extra = ["UREF"] if amp or j in [3, 5] else []
        if amp:
            extra.append("A" + str(j))
        path = [sensor, "V33", "GND", "TRIP", "KL", "KE", "U" + str(min(j, 2)), *extra]
        s.update(
            object=sensor,
            path=path,
            delay_s=30e-6 if j == 7 else 560e-9,
            tau_s=1 / (2 * math.pi * 1.1e6)
            + 72 * read(O / "F/choice.json")["state"]["cout"] * 1e-12
            if amp
            else 100e-9,
        )
    modules = ["V33", "GND", "TRIP", "KL", "KE", "UREF"]
    for a in f["cases"]:
        a["domain"] = "channel"
    for common, mode, val, shift in [
        ("V33", "supply_loss", 0, 0),
        ("GND", "ground_loss", 0, 0),
        ("TRIP", "pull_open", 0, 0),
        ("KL", "latch_stuck", -6, 0),
        ("KE", "oe_stuck", -6, 0),
        ("UREF", "ref_shift", 4.5, 0.24),
        ("JX", "contact", 5.9, 0),
        ("KE", "enable_open", 0, 0),
        ("V33", "restart", 0, 0),
    ]:
        targets = [s["id"] for s in f["chain"]["detectors"] if common in s["path"]] or [
            "AMP0"
        ]
        for corner in [-1, 0, 1]:
            x = deepcopy(f["cases"][0])
            x.update(
                id=f"{common}/{mode}/{corner}",
                mode=mode,
                domain="common" if len(targets) > 1 else "interconnect",
                affected=targets,
                corner=corner,
                value=val,
                shift_v=shift,
            )
            f["cases"].append(x)
    f.update(
        shared=[
            dict(object=x, risk="single electrical or logical dependency")
            for x in modules
        ],
        dynamics=dict(
            step_s=1e-8,
            recovery_s=5e-6,
            hysteresis_v=0,
            delay_spread=0.3,
            pull_ohm=4700,
            sink_ohm=60,
            line_f=50e-12,
            latch_s=30e-9,
            disable_s=20e-9,
            driver_s=22e-9,
            gate_f=5.3e-9,
            gate_ohm=61.4,
            gate_v=10,
            gate_threshold_v=2.5,
            load_h=0.001,
            load_ohm=0.30,
            rds=0.0022,
        ),
        traces=[f["cases"][j]["id"] for j in (0, 7, 35, 62, 215, 373, 477, 486, 510)],
        sources=dict(
            board=sha(O / "F/system.json"),
            bom={
                k: board["bom"][k]
                for k in ["KL", "KE", "K0", "KT", "POR", "U0", "A0", "RPULL0"]
            },
            devices={
                k: "https://www.ti.com/lit/ds/symlink/" + k + ".pdf"
                for k in [
                    "tlv1704",
                    "sn74hcs74",
                    "sn74lvc244a",
                    "tlv803e",
                    "ucc27211a",
                    "csd18540q5b",
                    "ina241a",
                ]
            },
            boundary="Healthy detector window independent of injection. Gate charge 53 nC at 10 V. Comparator typical 560 ns. Supervisor 30 us typical fall at 10% OD, A reset 130-270 ms beyond record; POR/logic near collapse unverified. Delay spread, RC parasitics, hysteresis=0, threshold envelope, joint rail loss and freewheel are scenarios. Channel stimuli, common fanout dependencies, no simultaneous multi-fault probability.",
        ),
    )
    save(P / "faults.json", f)
    rows = [
        [1e-5, [[3, 400], [36, 400], [60, 250]]],
        [1e-4, [[3, 400], [10, 400], [27, 140], [60, 25]]],
        [0.001, [[3, 340], [8.5, 120], [60, 4.2]]],
        [0.01, [[3, 180], [4.5, 115], [60, 1.5]]],
        [0.1, [[1, 100], [3, 38], [60, 1.1]]],
    ]
    rating = dict(
        mpn="CSD18540Q5B",
        source="https://www.ti.com/lit/ds/symlink/csd18540q5b.pdf",
        sha256=sha(W / "csd18540q5b.pdf"),
        figure=10,
        scope="Visual log-axis vertices, approximate single pulse, RthetaJC 0.8 K/W. 25 C screening reference only. Rectangular simultaneous maxima are conservative, not actual avalanche.",
        reference_c=25,
        limits=[
            dict(quantity=k, absolute=v)
            for k, v in dict(
                voltage_v=60,
                pulse_a=400,
                continuous_a=100,
                gate_v=20,
                power_w=None,
                temperature_c=175,
            ).items()
        ],
        soa=[dict(s=t, va=p) for t, p in rows],
    )
    save(LIB / "rating.json", rating)


def simulate():
    f = read(P / "faults.json")
    v = run(f)
    save(O / "D/fmea.json", v)
    old = read(B / "E/faults.json")["rows"]
    paired = []
    for i, (x, y) in enumerate(zip(old, v["rows"][:486], strict=True)):
        assert x["id"] == y["id"]
        paired.append(
            dict(
                id=y["id"],
                expected=y["expected"],
                legacy="UNKNOWN"
                if x["unknown"]
                else "PASS"
                if x["conditional"]
                else "FAIL",
                dynamic=y["conditional"],
                evidence=f"fmea.json#/rows/{i}",
            )
        )
    save(O / "D/replay.json", paired)
    stats = dict(
        all=v["summary"],
        legacy_dynamic=Counter(x["dynamic"] for x in paired),
        legacy_required=Counter(x["expected"] for x in paired),
    )
    # Temporal refinement over the entire population, not only successes.
    fine = deepcopy(f)
    fine["traces"] = []
    fine["dynamics"]["step_s"] /= 2
    w = run(fine)
    stats.update(
        changed=[
            x["id"]
            for x, y in zip(v["rows"], w["rows"])
            if x["conditional"] != y["conditional"]
        ],
        max_overlap_delta_j=max(
            abs(x["overlap_j"] - y["overlap_j"]) for x, y in zip(v["rows"], w["rows"])
        ),
        max_off_delta_s=max(
            abs(x["gate_off_s"] - y["gate_off_s"])
            for x, y in zip(v["rows"], w["rows"])
            if x["gate_off_s"] and y["gate_off_s"]
        ),
    )
    save(O / "D/summary.json", stats)
    print(str(stats)[:530])
    save(O / "D/halfstep.json", w)
    stresses = [
        dict(
            id=x["id"],
            voltage_v=x["peak_v"],
            pulse_a=max(row[6] for row in x["wave"]),
            gate_v=max(row[5] for row in x["wave"]),
            duration_s=x["condition"]["duration_s"],
            power_w=x["peak_w"],
            single=True,
        )
        for x in v["rows"]
        if x.get("wave") and x["peak_v"] > 0
    ]
    for vpath in sorted((O / "F/search").glob("*/result.json")):
        v = read(vpath)
        if "cycle" not in v:
            continue
        for j, (peak, gate) in enumerate(zip(v["peaks_v"], v["gates_v"])):
            ch = v["cycle"]["ledger"]["branches"][
                str(j // 2) + ("hi" if j % 2 else "lo") + "_channel"
            ]
            stresses.append(
                dict(
                    id=vpath.parent.name + "/" + str(j),
                    voltage_v=peak,
                    gate_v=gate,
                    pulse_a=ch["peak_a"],
                    continuous_a=ch["rms_a"],
                    power_w=ch["max_w"],
                    duration_s=v["cycle"]["period_s"],
                    single=False,
                )
            )
    q = dict(
        op="rating_audit",
        rating=read(LIB / "rating.json"),
        stresses=stresses,
        detail=True,
    )
    save(O / "D/rating.json", dict(request=q, result=run(q)))


def coupled(path):
    from complete_028 import end

    f = read(P / "faults.json")
    board = read(path / "system.json")["boards"][0]
    assert all(board["bom"][k] == v for k, v in f["sources"]["bom"].items())
    f["sources"]["board"] = sha(path / "system.json")
    f["dynamics"]["gate_ohm"] = 1 + float(board["bom"]["RL0"])
    a = run(f)
    save(path / "faults.json", dict(request=f, result=a))
    stresses = [
        dict(
            id=x["id"],
            voltage_v=x["peak_v"],
            pulse_a=x["peak_a"],
            gate_v=f["dynamics"]["gate_v"],
            duration_s=x["condition"]["duration_s"],
            power_w=x["peak_w"],
            single=True,
        )
        for x in a["rows"]
        if x["peak_v"] > 0
    ]
    for label in sorted((path / "cases").glob("*")):
        v = read(end(label) / "result.json")
        for j, (peak, gate) in enumerate(zip(v["peaks_v"], v["gates_v"], strict=True)):
            ch = v["cycle"]["ledger"]["branches"][
                str(j // 2) + ("hi" if j % 2 else "lo") + "_channel"
            ]
            stresses.append(
                dict(
                    id=label.name + "/" + str(j),
                    voltage_v=peak,
                    gate_v=gate,
                    pulse_a=ch["peak_a"],
                    continuous_a=ch["rms_a"],
                    power_w=ch["max_w"],
                    duration_s=v["cycle"]["period_s"],
                    single=False,
                )
            )
    q = dict(
        op="rating_audit",
        rating=read(LIB / "rating.json"),
        stresses=stresses,
        detail=True,
    )
    save(path / "rating.json", dict(request=q, result=run(q)))


def devices():
    models = read("output/v0.26.0/B/models.json")
    vendor = read("library/power/servo27/second-model.json")["data"]
    rows = []
    for mpn, x in models.items():
        u = vendor[mpn]
        a = x["audit"]["audit"]
        error = abs(a["predicted_nc"] / a["reference_nc"] - 1)
        assert abs(error - abs(a["predicted_rel"])) < 1e-12
        rows.append(
            dict(
                mpn=mpn,
                table_nc=a["reference_nc"],
                curve_nc=a["old_nc"],
                independent_nc=a["predicted_nc"],
                vendor_nc=u["vendor_pair_nc"],
                trained_nc=a["alternate_nc"],
                vendor=u["vendor"],
                sha256=u["sha256"],
                relative=error,
                within_10pct=error <= 0.1,
            )
        )
    save(O / "A/charge.json", rows)
    assert sum(x["within_10pct"] for x in rows) == 1


if __name__ == "__main__":
    inputs()
    simulate()
    devices()
