"""One common drive and load schedule for all D alternatives."""

from robust_026 import *
import numpy as np
import itertools

D = O / "D"


def generate():
    q = read(P / "D.json")
    q.update(estimator="storage", detail=True)
    m = q["monitor"]
    m["filters"] = m["filters"][:7] + [
        dict(id="out" + str(z), rin_ohm=0, cin_f=0, rout_ohm=z, cout_f=1e-9)
        for z in (560, 820, 1200)
    ]
    m["trace_filter"] = 5
    save(P / "D.json", q)
    save(P / "monitor.json", m)
    drives = []
    for i, name in enumerate(
        ["offset", "single", "two", "simultaneous", "reverse", "alternate_load"]
    ):
        a = deepcopy(q["phases"])
        for j, ph in enumerate(a):
            if i in (1, 2, 3):
                ph["edges"] = deepcopy(q["phases"][0]["edges"]) if j < i else []
            if i == 4:
                ph["emf_v"] *= -1
            if i == 5:
                ph.update(load_ohm=0.22, load_h=0.00065)
        drives.append(dict(name=name, phases=a))
    save(P / "drives.json", drives)


def request(label, j):
    q = read(P / "D.json")
    q["phases"] = read(P / "drives.json")[j]["phases"]
    if label == "all":
        q["estimator"] = "all"
    elif label != "base":
        g = int(label)
        q.update(rg_ohm=g, rg_high_ohm=g, text=q["text"].replace('"4R7"', f'"{g}"'))
    return q


def one(pair):
    label, j = pair
    q = (
        realized(30, j, int(label[-1]))
        if label.startswith("pcb")
        else request(label, j)
    )
    t = time.time()
    a = run(q, strict=False)
    root = D / label / str(j)
    save(root / "request.json", q)
    if "wave" in a:
        data = {"power": np.asarray(a.pop("wave"))}
        for tr in a["sampling"]["traces"]:
            data[f"f{tr['filter']}_p{tr['phase']}"] = np.asarray(tr.pop("wave"))
        if j == 0 or (label in ("base", "pcb0") and j == 3):
            np.savez_compressed(root / "trace.npz", **data)
        else:
            a.pop("deck")
    save(root / "result.json", a)
    print(
        label,
        j,
        round(time.time() - t, 2),
        a.get("error", a.get("sampling", {}).get("winner")),
        a.get("peaks_v"),
        flush=True,
    )


def scan(labels):
    with ThreadPoolExecutor(5) as pool:
        list(
            pool.map(
                one,
                [
                    (name, j)
                    for name in labels
                    for j in range(1 if name == "all" else 6)
                ],
            )
        )


def report(labels):
    results = []
    for label in labels:
        rows = [read(D / label / str(j) / "result.json") for j in range(6)]
        if not all("sampling" in r for r in rows):
            results.append(
                dict(
                    label=label,
                    failed=[i for i, r in enumerate(rows) if "sampling" not in r],
                    passed=False,
                )
            )
            continue
        for j in range(len(rows[0]["sampling"]["filters"])):
            filters = [r["sampling"]["filters"][j] for r in rows]
            tests = [v for f in filters for v in f["tests"]]
            results.append(
                dict(
                    label=label,
                    filter=j,
                    tests=len(tests),
                    met=sum(v["met"] for v in tests),
                    passed=all(x["met"] for x in filters),
                    peak_v=max(x["worst_v"] for x in filters),
                    bw_hz=filters[0]["bw_hz"],
                    lsb=max(abs(x["deadline"]["error_lsb"]) for x in tests),
                    total_a=max(abs(x["deadline"]["total_a"]) for x in tests),
                    static_a=max(abs(x["deadline"]["static_a"]) for x in tests),
                    window_s=max((x["first_window_s"] or 0) for x in tests),
                    peak_switch_v=max(max(x["peaks_v"]) for x in rows),
                    qualified=False,
                )
            )
    valid = sorted([x for x in results if x["passed"]], key=lambda x: x["peak_v"])
    if valid:
        print(valid[0])
        print(
            [
                (
                    x["label"],
                    x["filter"],
                    round(x["peak_v"], 5),
                    round(x["window_s"] * 1e6, 3),
                )
                for x in valid[:8]
            ]
        )
    save(
        D / "search.json",
        dict(winner=valid[0] if valid else None, baseline=results[0], trials=results),
    )


def main():
    if "generate" in sys.argv:
        generate()
    labels = [k for k in sys.argv[2:] if k != "all"]
    if sys.argv[1] == "scan":
        scan(sys.argv[2:])
    if labels:
        report(labels)


def realized(g, j, variant=0):
    q = request(str(g), j)
    lines = q["text"].replace("variant = 0", f"variant = {variant}").splitlines()
    for i, leg in enumerate(q["phases"]):
        for part, kind, v, k in [
            ("RP", "R", "10", 3),
            ("RN", "R", "10", 4),
            ("CF", "C", "22n", 3),
            ("RO", "R", "47", 1),
            ("CO", "C", "1n", 1),
        ]:
            lines.insert(
                next(n for n, line in enumerate(lines) if line.startswith("net ")),
                f'{part}{i} = part("{kind}0805", "{v}") | near(A{i}.{k},max=10mm)',
            )
        for n, line in enumerate(lines):
            if line.startswith(f"net AMP{i} "):
                lines[n] = f"net AMP{i} = [J{i}.3,RO{i}.2,CO{i}.1]"
            if line.startswith("net GND "):
                lines[n] = line[:-1] + f",CO{i}.2]"
            if line.startswith(f"net KP{i} "):
                lines[n] = f"net KP{i} = [RS{i}.3,RP{i}.1]"
            if line.startswith(f"net KN{i} "):
                lines[n] = f"net KN{i} = [RS{i}.4,RN{i}.1]"
        lines.extend(
            [
                f"net OUT{i} = [A{i}.1,RO{i}.1]",
                f"net FP{i} = [RP{i}.2,A{i}.3,CF{i}.1]",
                f"net FN{i} = [RN{i}.2,A{i}.4,CF{i}.2]",
            ]
        )
        next(x for x in leg["loops"] if x["kind"] == "sense")["paths"] = [
            [f"RS{i}.3", f"RP{i}.1"],
            [f"RP{i}.2", f"A{i}.3"],
            [f"A{i}.4", f"RN{i}.2"],
            [f"RN{i}.1", f"RS{i}.4"],
        ]
    q["text"] = "\n".join(lines) + "\n"
    q["monitor"].update(trace_filter=0, filters=[q["monitor"]["filters"][5]])
    return q


def evidence():
    from engineering_025 import board

    data = read(D / "search.json")
    original = read(B / "D/measurement.json")["rows"]
    tag = min(
        (x for x in data["trials"] if x["passed"] and x["label"].startswith("pcb")),
        key=lambda r: r["peak_v"],
    )["label"]
    out = []
    for name in ("base", tag):
        root = D / name
        a = read(root / "0/result.json")
        m = read(P / "monitor.json")
        amp, sh, b = m["amp"], m["shunt"], m["boundary"]
        tests = []
        for i, row in enumerate(original):
            idx = a["extraction"]["kinds"].index(f"{i}/sense")
            for test in row["corners"]:
                t, g, x = test["temp_c"], test["corner"], test["current_a"]

                def adc(r):
                    resistance = sh["r"] * (
                        1 + g * (sh["tolerance"] + abs(t - 25) * sh["ppm"] * 1e-6)
                    )
                    gain = amp["gain"] * (1 + g * amp["gain_limit"])
                    sense = x * resistance
                    offs = (
                        amp["offset_limit_v"]
                        + amp["drift_v_c"] * abs(t - 25)
                        + abs(sense / 2) * 10 ** (-amp["cmrr_db"] / 20)
                        + amp["bias_abs_a"] * r
                    )
                    return b["ref_v"] + g * b["ref_error_v"] + gain * (sense + g * offs)

                assert abs(adc(row["loop_r"]) - test["adc_v"]) < 1e-12
                v = adc(a["extraction"]["r_ohm"][idx][idx])
                tests.append(
                    dict(
                        phase=i,
                        temp_c=t,
                        current_a=x,
                        sign=g,
                        legacy_v=test["adc_v"],
                        adc_v=v,
                        within=0.5 < v < min(4.5, b["adc_v"]),
                        error_a=(v - b["ref_v"]) / (amp["gain"] * sh["r"]) - x,
                    )
                )
        assert len(tests) == 180
        save(
            root / "static.json", dict(source=sha(B / "D/measurement.json"), rows=tests)
        )
        q = read("examples/pulse25/D.json")
        z = read(root / "0/request.json")
        q["text"] = z["text"]
        q["loops"] = [
            dict(loop, kind=str(i) + "/" + loop["kind"])
            for i, leg in enumerate(z["phases"])
            for loop in leg["loops"]
            if loop["kind"] != "bootstrap"
        ]
        board(q, root / "hardware")
        for j in range(6):
            r = read(root / f"{j}/result.json")
            f = r["sampling"]["filters"][0]
            phase = max(abs(t["deadline"]["phase_error_a"]) for t in f["tests"])
            out.append(
                dict(
                    label=name,
                    schedule=j,
                    key=r["key"],
                    max_phase_error_a=phase,
                    max_v=max(r["peaks_v"]),
                    kcl=r["star_kcl_a"],
                    peak_v=f["worst_v"],
                    met=f["met"],
                    max_lsb=max(abs(t["deadline"]["error_lsb"]) for t in f["tests"]),
                )
            )
    save(
        D / "hardware.json",
        dict(
            selected=tag,
            rows=out,
            relative_reduction=1
            - max(r["peak_v"] for r in out[6:]) / max(r["peak_v"] for r in out[:6]),
        ),
    )

    def checks(name):
        z = read(D / name / "0/request.json")
        results = []
        for override in [
            dict(rtol=0.001, atol=0.0001),
            dict(rtol=0.0005, atol=0.00005),
            dict(compact="charge"),
            dict(clamp_v=3.0),
        ]:
            v = deepcopy(z)
            if "clamp_v" in override:
                v["monitor"].update(override)
            else:
                v.update(override)
            v["detail"] = False
            results.append(dict(change=override, result=run(v, strict=False)))
        save(D / name / "sensitivity.json", results)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(checks, ("base", tag)))


if __name__ == "__main__":
    if sys.argv[1] == "evidence":
        evidence()
    else:
        main()
