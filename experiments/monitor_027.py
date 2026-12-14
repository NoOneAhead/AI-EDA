"""Keep all 54 non-final intervals. Assess actual switch position and recovery."""

from cycles_027 import *
from collections import Counter


def legacy(j):
    d = B / f"D/pcb4/{j}"
    q = read(d / "request.json")
    old = read(d / "result.json")
    v = run(q)
    power = np.array(v["wave"])[1:]
    assert np.allclose(v["peaks_v"], old["peaks_v"], rtol=1e-8)
    slots = []
    histories = v["sampling"]["filters"][0]["tests"]
    assert len(histories) == 18 and all(m["met"] for m in histories)
    for i, tr in enumerate(v["sampling"]["traces"]):
        assert tr["windows"] == old["sampling"]["traces"][i]["windows"]
        base = 4 + 10 * i
        for window in tr["windows"][:-1]:
            a, b = window["event_s"], window["until_s"]
            mask = (power[:, 0] >= a) & (power[:, 0] < b)
            w = power[mask]
            m = np.array(tr["wave"])[mask]
            observable = (
                (w[:, base + 6] >= 4.5)
                & (w[:, base + 7] < 1)
                & (abs(w[:, base + 1] + w[:, base + 2]) <= 0.02)
            )
            close = abs(m[:, 10]) <= 0.5
            good = observable & close
            width = 0
            start = None
            for t, ok in zip(w[:, 0], good):
                if ok:
                    if start is None:
                        start = t
                    width = max(width, t - start)
                else:
                    start = None
            reason = (
                "short"
                if b - a < 0.25e-6
                else "unobservable"
                if not observable.any()
                else "not_settled"
                if width < 0.25e-6
                else "possible"
            )
            slots.append(
                dict(
                    drive=j,
                    phase=i,
                    required=False,
                    reason=reason,
                    points=len(w),
                    observable=int(observable.sum()),
                    within=int(good.sum()),
                    duration=b - a,
                    window=window,
                    span=width,
                )
            )
    return slots, histories


def main():
    with ThreadPoolExecutor(3) as pool:
        z = list(pool.map(legacy, range(6)))
    a = sum([i for i, _ in z], [])
    d = sum([x for _, x in z], [])
    assert len(a) == 54 and len(d) == 108
    save(
        O / "C/old.json",
        dict(intermediate=a, dynamic=d, stats=Counter(i["reason"] for i in a)),
    )
    s = read(B / "D/pcb4/static.json")
    m = read(B / "D/pcb4/0/request.json")["monitor"]
    field = read(B / "D/pcb4/0/result.json")["extraction"]
    for test in s["rows"]:
        u, k, i, t = (
            test["current_a"],
            test["sign"],
            test["phase"],
            abs(test["temp_c"] - 25),
        )
        idx = field["kinds"].index(f"{i}/sense")
        r = field["r_ohm"][idx][idx]
        sense = 0.01 * u * (1 + k * (0.01 + 35e-6 * t))
        offset = 0.00015 + 1e-6 * t + abs(sense / 2) * 10 ** (-84 / 20) + 6e-6 * r
        measured = 1.65 + 0.005 * k + 20 * (1 + 0.01 * k) * (sense + k * offset)
        assert abs(measured - test["adc_v"]) < 1e-10 and m["amp"]["gain"] == 20
    assert len(s["rows"]) == 180
    save(O / "C/static.json", s)
    table = []
    for i in range(8):
        p = O / f"C/conditioned/{i}"
        q = read(p / "request.json")
        v = read(p / "result.json")
        assert v["cycle"]["ok"]
        f = v["sampling"]["filters"][0]
        for a in f["tests"]:
            row = a["schedule"]
            assert len(row["points"]) == 6
            table.append(
                dict(
                    drive=i,
                    phase=a["phase"],
                    corner=a["corner"],
                    bw=f["bw_hz"],
                    rating=v["ok"],
                    window=row,
                )
            )
    scenarios = []
    for i in range(6):
        for c in range(6):
            for j in range(3):
                pts = [
                    t["window"]["points"][index]
                    for t in table
                    if t["drive"] == i and t["corner"] == c
                    for index in (j, j + 3)
                ]
                assert len(pts) == 6
                scenarios.append(
                    dict(
                        drive=i,
                        corner=c,
                        schedule=j,
                        valid=sum(p["valid"] for p in pts),
                        total=6,
                        worst_a=max(abs(p["phase_error_a"]) for p in pts),
                        counts=Counter(p["status"] for p in pts),
                    )
                )
    save(
        O / "C/coverage.json",
        dict(
            rows=table,
            scenarios=scenarios,
            stats=sum((Counter(s["counts"]) for s in scenarios), Counter()),
        ),
    )


if __name__ == "__main__":
    main()
