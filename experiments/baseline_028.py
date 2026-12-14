"""Standalone audit of the signed-off *software* archive; never update historical data."""

from common_024 import read, save, Path, sha, run, os, ThreadPoolExecutor
from collections import Counter, defaultdict
import sys, math

P = Path("examples/repair28")
O = Path(os.getenv("POWER28_OUT", "output/v0.28.0"))
W = Path("build/s28")
B = Path("output/v0.27.0")
D = B / "E/stress/thick"
LIB = Path("library/power/repair28")
R = read("examples/system27/requirements.json")


def records():
    for trial in read(D / "decision.json")["rows"]:
        p = Path(trial["path"])
        yield trial["name"], p / str(len(read(p / "history.json")) - 1)


def freeze():
    m = read(B / "inventory.json")
    for rel, h in m["files"].items():
        assert sha(B / rel) == h, rel
    files = [
        B / "inventory.json",
        *Path("examples/system27").glob("*"),
        *Path("library/power/servo27").glob("*"),
        *Path("library/power/dynamic26").glob("*"),
    ]
    z = dict(
        commit="dbb83a4b252fee102ac948e52606ad6b5424980d",
        engine=m["engine"],
        archive=read(B / "traces.json")["sha256"],
        files={p.as_posix(): sha(p) for p in sorted(files)},
        checked=len(m["files"]),
    )
    p = O / "A/frozen.json"
    if p.exists():
        assert read(p) == z
    else:
        save(p, z)


def tally(rows):
    groups = defaultdict(dict)
    for r in rows:
        a = groups[(r["drive"], r["corner"], r["time_s"])]
        assert r["phase"] not in a
        a[r["phase"]] = r["valid"] and abs(r["phase_error_a"]) <= R["sensor_accuracy_a"]
    assert all(set(x) == {0, 1, 2} for x in groups.values())
    v = [r for r in rows if r["valid"]]
    out = [r for r in v if abs(r["phase_error_a"]) > R["sensor_accuracy_a"]]
    return dict(
        total=len(rows),
        valid=len(v),
        accurate=sum(abs(r["phase_error_a"]) <= R["sensor_accuracy_a"] for r in rows),
        rejected=len(out),
        combined=len(v) - len(out),
        groups=len(groups),
        simultaneous=sum(all(x.values()) for x in groups.values()),
        worst_valid=max(abs(r["phase_error_a"]) for r in v),
        phases=Counter(r["phase"] for r in out),
    )


def samples(name, v):
    for t in v["sampling"]["filters"][0]["tests"]:
        for a in t["schedule"]["points"]:
            yield dict(drive=name, phase=t["phase"], corner=t["corner"], **a)


def audit():
    old = [
        dict(drive=x["drive"], phase=x["phase"], corner=x["corner"], **point)
        for x in read(B / "C/coverage.json")["rows"]
        if x["drive"] < 6
        for point in x["window"]["points"]
    ]
    rows = []
    bad = []
    for name, path in records():
        q = read(path / "request.json")
        v = read(path / "result.json")
        m = q["monitor"]
        b = m["boundary"]
        a = m["amp"]
        s = m["shunt"]
        for t in samples(name, v):
            lsb = b["adc_v"] / 2 ** b["bits"]
            k = a["gain"] * s["r"]
            actual = (lsb * (t["code"] + 0.5) - b["ref_v"]) / k + t["phase_a"]
            assert abs(actual - t["phase_error_a"]) < 1e-13
            rows.append(t)
            if t["valid"] and abs(actual) > R["sensor_accuracy_a"]:
                sign = m["corners"][t["corner"]]["corner"]
                gain = a["gain"] * (1 + sign * a["gain_limit"])
                copper = v["extraction"]["r_ohm"][4 * t["phase"] + 3][
                    4 * t["phase"] + 3
                ]
                dt = q["temp_c"] - 25
                pieces = dict(
                    phase_path=t["shunt_a"] + t["phase_a"],
                    gain=t["gain_v"] / k,
                    shunt=gain * t["shunt_a"] * s["r"] * s["tolerance"] * sign / k,
                    drift=t["drift_v"] / k,
                    offset=gain
                    * sign
                    * (a["offset_limit_v"] + a["bias_abs_a"] * copper)
                    / k,
                    reference=sign
                    * (b["ref_error_v"] + m["ref_ohm"] * a["bias_abs_a"])
                    / k,
                    cm=gain * t["common_v"] * 10 ** (-a["cmrr_db"] / 20) / k,
                    settling=lsb * t["settling_lsb"] / k,
                    quantization=((t["code"] + 0.5) * lsb - t["hold_v"]) / k,
                )
                assert abs(actual - sum(pieces.values())) < 1e-10
                bad.append(dict(point=t, temperature_c=q["temp_c"], parts_a=pieces))
    f = read(B / "E/faults.json")["rows"]
    fault = Counter(
        "unknown" if i["unknown"] else "pass" if i["conditional"] else "fail" for i in f
    )
    heat = [i["rise_k"] for i in read(D / "contact.json") if i["factor"]]
    erc = read(D / "erc.json")
    g = {
        key: sum(b[key] for b in erc["boards"])
        for key in ("parts", "nets", "required", "nc")
    }
    g.update(
        pairs=sum(l["pins"] for l in erc["links"]),
        frames=[b["text"].splitlines()[0] for b in read(D / "system.json")["boards"]],
    )
    summary = dict(
        original=tally(old),
        thick=tally(rows),
        faults=fault,
        heat_peak=max(heat),
        span=max(heat) - min(heat),
        design=g,
        qualified=read(B / "disposition.json")["qualified"],
    )
    save(O / "A/original.json", old)
    save(O / "A/thick.json", rows)
    save(O / "A/accuracy.json", bad)
    save(O / "A/audit.json", summary)
    print(summary, flush=True)


def replay():
    engine = Path(os.getenv("AIEDA_027", str(W / "base.exe"))).resolve()
    assert sha(engine) == read(B / "inventory.json")["engine"]

    def check(x):
        key, d = x
        q = read(d / "request.json")
        v = run(q, exe=engine)
        past = read(d / "result.json")
        assert (
            v["cycle"]["ledger"] == past["cycle"]["ledger"]
            and v["sampling"]["filters"] == past["sampling"]["filters"]
        )
        result = dict(
            key=key,
            revision=v["revision"],
            points=len(list(samples(key, v))),
            same=True,
            request=sha(d / "request.json"),
        )
        print(key, flush=True)
        return result

    with ThreadPoolExecutor(6) as pool:
        verify = list(
            pool.map(
                check,
                [*records(), *((f"C{i}", B / f"C/conditioned/{i}") for i in range(6))],
            )
        )
    assert run(read(D / "system.json"), exe=engine) == read(D / "erc.json")
    assert run(read("examples/system27/faults.json"), exe=engine) == read(
        B / "E/faults.json"
    )
    save(O / "A/replay.json", dict(engine=sha(engine), rows=verify))


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
