"""Each row is an expectation with its own key, not a count of projects."""

from cycles_027 import *
from common_024 import EXE
from collections import Counter

records = []


def expect(group, id, x, y, tol=0.0):
    if isinstance(x, (float, np.floating)):
        x = float(x)
        y = float(y)
        passed = abs(x - y) <= tol
    else:
        passed = x == y
    records.append(
        dict(
            group=group,
            key=str(id),
            actual=x,
            expected=y,
            atol=tol,
            passed=bool(passed),
        )
    )


def reference():
    rows = read(O / "A/independent.json")
    for test in rows:
        key = test["kind"] + str(test["index"])
        for k, e in test["relative"].items():
            expect("long", key + "/" + k, e, 0, 0.02)
    jobs = read(O / "A/field.json")
    for j, x in enumerate(jobs):
        expect("Rdc", j, x["series"][0][1], x["dc"], x["dc"] * 0.001)
        expect("mesh_kkt", j, x["residual"], 0, 1e-7)
        assert "error" not in x
    for path in sorted((O / "A/bias").glob("*.json")):
        for j, row in enumerate(read(path)["result"]["rows"]):
            # Charge conservation and nonnegative incremental energy.
            mat = np.array(row["jac_f"])
            expect(
                "charge", path.stem + "/" + str(j), float(sum(row["q_dgs_c"])), 0, 1e-19
            )
            assert np.linalg.eigvalsh(mat).min() > -1e-18 and (mat == mat.T).all()
    q = read(P / "A-RC.json")

    def reject(label, q):
        result = run(q, strict=False)
        expect("reject", label, "error" in result, True)

    for x in [
        "abs",
        "charge_c",
        "energy_rel",
        "energy_j",
        "flux_wb",
        "rel",
        "cycles",
        "damping",
    ]:
        z = deepcopy(q)
        z["pss"][x] = -1
        reject(x, z)
    for k, v in [
        ("common_period", False),
        ("initial", dict(names=[], x=[])),
        ("method", "magic"),
        ("bins_s", [1e-6, 1e-6]),
    ]:
        reject(k, dict(q, pss=dict(q["pss"], **{k: v})))
    z = deepcopy(q)
    z["parts"][0]["pwl"][-1][1] = 2
    reject("not_periodic", z)
    z["pss"].update(method="window", cycles=1)
    expect("window", "forced", run(z)["cycle"]["converged"], False)
    z = read(P / "field-strip.json")
    reject("duplicate", dict(z, ports=z["ports"] * 2))
    reject("negative", dict(z, hz=[-10]))


def inject():
    q = read(P / "faults.json")
    v = run(q, strict=False)
    save(O / "E/faults.json", v)
    counts = Counter()
    for t, r in zip(q["cases"], v["rows"], strict=True):
        idx = t["channel"]
        mode = t["mode"]
        # Compute detector state directly from independent divider resistances.
        level = t["value"]
        a, b = (3.3 * 10 / 38.7, 3.3 * 28.7 / 38.7)
        low, high = a, b
        if idx.startswith("AMP"):
            vin = 1.65 + 0.2 * level
        elif idx == "VMON":
            vin = level * 10 / 110
            low = 1.65
        elif idx == "DMON":
            vin = level * 10 / 50.2
        elif idx == "AMON":
            vin = level * 10 / 25
            low = 1.65
        elif idx == "POR":
            vin = level
            low, high = 2.93, 10
        else:
            vin = level
            high = 10
        vin += t["error_v"]
        if mode in ["short", "stuck_low"]:
            vin = 0
        elif mode == "stuck_high":
            vin = 3.3
        elif mode == "stuck_mid":
            vin = (low + high) / 2
        active = not (low - 0.05 * t["corner"] <= vin <= high + 0.05 * t["corner"])
        if mode in ["logic_loss", "open"]:
            active = False
        safe = active and mode not in ["clear_open", "oe_stuck", "latch_stuck"]
        if mode in ["input_loss", "cold"]:
            safe = True
        expect("fault", t["id"], [r["detected"], r["disabled"]], [active, safe])
        assert not r["qualified"] and r["soa"] is None
        counts[mode] += r["conditional"]
    assert len(q["cases"]) == len(v["rows"])
    save(
        O / "E/coverage.json",
        dict(
            by_mode=counts,
            exposures=len(q["cases"]),
            unknown=sum(t["unknown"] for t in v["rows"]),
            scope="Exposure samples including normal conditions. A safe outcome in this conditional model cannot constitute certified diagnostic coverage.",
        ),
    )
    z = read(P / "assembly.json")
    for key in [
        "role",
        "position",
        "mirror",
        "order",
        "bom",
        "nc",
        "missing",
        "overload",
        "chain",
        "return",
    ]:
        a = deepcopy(z)
        s = a["boards"][0]
        l = a["links"][0]
        if key == "role":
            s["ports"]["J0.1"]["role"] = "out"
        if key == "position":
            s["ports"]["J0.1"]["at"][0] += 1
        if key == "mirror":
            l["orientation"] = "mirror"
        if key == "order":
            l["map"][0]["right"] = "J0.2"
        if key == "bom":
            s["bom"]["KL"] = "unbound"
        if key == "nc":
            s["expected"]["KL.5"] = "TRIP"
        if key == "missing":
            l["map"].pop(0)
        if key == "overload":
            l["map"][1]["amps"] = 1.1
        if key == "chain":
            s["text"] = (
                s["text"].replace("KL.1,", "KL.5,").replace("KL.5,KL.8", "KL.1,KL.8")
            )
        if key == "return":
            l["map"].pop()
        result = run(a, strict=False)
        expect("connection", key, result.get("ok", False), False)
        save(O / f"E/fault-{key}.json", result)


def main():
    reference()
    inject()
    assert len(records) == len({(x["group"], x["key"]) for x in records})
    errors = [x for x in records if not x["passed"]]
    out = dict(
        engine=sha(EXE),
        total=len(records),
        groups=Counter(x["group"] for x in records),
        failures=errors,
        rows=records,
    )
    save(O / "cases.json", out)
    print(out["total"], out["groups"], len(errors), errors[:1])
    assert not errors


if __name__ == "__main__":
    main()
