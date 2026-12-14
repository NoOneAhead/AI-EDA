"""Independent reference calculations. One expectation per unique group/key."""

from complete_028 import *
from boundaries_028 import bank, record, tree, direct
import random

observations = []


def expect(group, key, given, expected, atol=0):
    ok = given == expected if not atol else abs(given - expected) <= atol
    observations.append(
        dict(
            group=group,
            key=str(key),
            actual=given,
            expected=expected,
            atol=atol,
            passed=bool(ok),
        )
    )


def fault():
    q = read(P / "faults.json")
    q["traces"] = []
    v = run(q)
    seen = set()
    for f, y in zip(q["cases"], v["rows"], strict=True):
        assert y["id"] == f["id"] and y["id"] not in seen
        channel = f["channel"]
        x = f["value"]
        seen.add(f["id"])
        a, b = 3.3 * 10 / 38.7, 3.3 * 28.7 / 38.7
        if channel.startswith("AMP"):
            x = 1.65 + x * 0.2
        elif channel == "TEMP":
            b = 10
        elif channel == "POR":
            a = 2.93
            b = 10
        elif channel == "VMON":
            a = 1.65
            x /= 11
        elif channel == "DMON":
            x *= 10 / 50.2
        elif channel == "AMON":
            a = 1.65
            x *= 10 / 25
        else:
            raise ValueError(channel)
        gap = min(b - x, x - a)
        if f["mode"] in [
            "logic_loss",
            "input_loss",
            "supply_loss",
            "restart",
            "ground_loss",
            "cold",
        ]:
            expected = "trip"
        else:
            expected = (
                "uncertain" if abs(gap) <= 0.05 else "trip" if gap < 0 else "normal"
            )
        expect("window_policy", f["id"], y["expected"], expected)
        if f["mode"] in ["open", "logic_loss", "ground_loss"]:
            expect("indeterminate", f["id"], y["conditional"], "UNKNOWN")
        if f["mode"] == "cold":
            expect("reset", f["id"], y["gate_off_s"], 0)
        if f["mode"] == "clear_open":
            expect("broken_latch", f["id"], y["latched"], False)
        if f["mode"] == "oe_stuck":
            expect("enable", f["id"], y["enabled"], True)
        if y["gate_off_s"] and y["capture_s"]:
            d = q["dynamics"]
            transition = d["gate_f"] * d["gate_ohm"] * math.log(4)
            expect(
                "gate_RC",
                f["id"],
                y["gate_off_s"],
                (d["step_s"] if f["mode"] in ["input_loss","supply_loss","restart","enable_open"] else y["capture_s"]+d["disable_s"]) + d["driver_s"] + transition,
                1.001 * d["step_s"],
            )
    expect(
        "common",
        "global",
        sorted(a["object"] for a in v["common"] if len(a["channels"]) == 8),
        ["GND", "KE", "KL", "TRIP", "V33"],
    )


def numerical():
    rng = random.Random(280)
    for j in range(36):
        e = rng.uniform(1e-4, 0.02)
        n = rng.randrange(1, 5)
        q = bank(e, n)
        q.update(esr=0, initial_v=rng.uniform(18, 28), detail=False)
        z = run(q)
        expect(
            "joule",
            j,
            z["end_v"],
            math.sqrt(q["initial_v"] ** 2 + 2 * e / q["cap_f"]),
            2e-10,
        )
        q.update(esr=0.018)
        z = run(q)
        expect(
            "balance",
            j,
            0.5 * q["cap_f"] * (z["end_v"] ** 2 - q["initial_v"] ** 2) + z["esr_j"],
            e,
            2e-10,
        )
    for j in range(25):
        segs = [
            dict(
                segments=[
                    dict(
                        terminal_v=[rng.uniform(0, 24) for _ in range(3)],
                        emf_v=[rng.uniform(-4, 4) for _ in range(3)],
                        s=rng.uniform(1e-6, 3e-5),
                    )
                    for _ in range(5)
                ]
            )
            for _ in range(6)
        ]
        q = record(segs, [0.3, -0.5, 0.2])
        u = run(q)
        exp = direct(q)
        for i in range(3):
            expect(
                "external_RK4",
                f"{j}/{i}",
                u["cycles"][-1]["end_a"][i],
                exp[-1][i],
                1e-10,
            )
        expect("winding_energy", j, u["summary"]["residual_j"], 0, 1e-10)
    for t in [1e-5, 1e-4, 0.001, 0.01, 0.1]:
        d = read(LIB / "rating.json")
        pts = next(a["va"] for a in d["soa"] if a["s"] == t)
        req = []
        ref = []
        for j, ((u, a), (w, b)) in enumerate(zip(pts, pts[1:])):
            req.append(
                dict(id=str(j), voltage_v=math.sqrt(u * w), pulse_a=1, duration_s=t)
            )
            ref.append(math.sqrt(a * b))
        v = run(dict(op="rating_audit", detail=True, rating=d, stresses=req))
        for x, k in zip(v["ratings"], ref):
            expect("soa_interpolate", str(t) + "/" + x["id"], x["soa_a"], k, 1e-8)
            expect("missing_boundary", str(t) + "/" + x["id"], x["status"], "UNKNOWN")


def engineering():
    for title in ["original", "thick"]:
        points = read(O / f"A/{title}.json")
        v = audit(points)
        x = tally(points)
        for key in [
            "total",
            "valid",
            "combined",
            "rejected",
            "accurate",
            "simultaneous",
            "groups",
        ]:
            expect("coverage", title + "/" + key, v["summary"][key], x[key])
        if title == "thick":
            old = read(O / "A/accuracy.json")
            expect(
                "rejection",
                "set",
                [points[j] for j in v["counterexamples"]],
                [z["point"] for z in old],
            )
            for j, bad in enumerate(old):
                expect(
                    "budget",
                    j,
                    sum(bad["parts_a"].values()),
                    bad["point"]["phase_error_a"],
                    1e-10,
                )
    for k in [0.1, 0.9, 1.0, 1.1, 1.5]:
        v = run(question(dict(coverage=k)))
        expect("acceptance", k, v["summary"]["status"], "FAIL" if k < 1 else "PASS")
    p = question(dict(rise_k=99))
    p["requirements"]["orphan"] = 1
    expect("unbound", "orphan", run(p)["unbound"], ["orphan"])
    del p["evidence"]["metrics"]
    expect("unknown", "missing", run(p)["checks"][0]["status"], "UNKNOWN")
    req = proposal(BASE, question(dict(rise_k=60)))
    rows = run(req)["branches"]
    for b in rows:
        state = apply(BASE, b)
        expect("rebuild", b["candidate"], state["entry"], b["candidate"])
        expect(
            "invalidation",
            b["candidate"],
            sorted(set(["cam", "pss", "thermal", "sampling"]) - set(b["invalidated"])),
            [],
        )
    req["failed"] = [b["key"] for b in rows]
    expect("prune", "retries", run(req)["branches"], [])
    s = read(O / "F/system.json")
    q = dict(
        op="repair",
        state=s,
        transaction=dict(base="", edits=[dict(path="/boards/0/bom/K0", to="no_part")]),
        route=True,
        detail=True,
    )
    # Obtain the exact canonical key from the kernel, including float serialization.
    q["transaction"]["base"] = run(proposal(s, question(dict(rise_k=0))))["summary"][
        "key"
    ]
    out = run(q, strict=False)
    expect("transaction", "failed_erc", out.get("summary", {}).get("rolled_back"), True)
    expect("transaction", "preimage", out.get("state") == s, True)

    def reject(tag, q):
        z = run(q, strict=False)
        expect("reject", tag, "error" in z, True)

    q["transaction"]["base"] = "stale"
    reject("revision", q)
    for key, value in [
        ("step_s", 0),
        ("cap_f", 0),
        ("esr", -1),
        ("supply_sink_w", 1),
        ("reverse_block", None),
        ("pulses", []),
    ]:
        reject(key, dict(bank(0.002), **{key: value}))
    for key, value in [
        ("gate_f", 0),
        ("step_s", 1e-20),
        ("gate_ohm", -1),
        ("delay_spread", 3),
        ("gate_threshold_v", 12),
    ]:
        f = read(P / "faults.json")
        f["dynamics"][key] = value
        reject("fault-" + key, f)
    q = read(P / "tree.json")
    q["rails"][0]["parent"] = "V33"
    reject("rail_cycle", q)
    b = read(O / "B/inline/request.json")
    b["phases"][0]["bind"]["terminal"] = "P0.2"
    reject("sense_port", b)
    for name in ["dual", "bus", "inline", "hall", "fast", "low"]:
        path = O / "B" / name
        z = read(path / "result.json")
        for j, t in enumerate(samples(name, z)):
            if t.get("instrument") in ["bus", "absent"]:
                expect("no_reconstruction", f"{name}/{j}", t["observable"], False)
            elif t.get("instrument") in ["hall", "inline"]:
                expect(
                    "direct_polarity", f"{name}/{j}", t["shunt_a"], -t["phase_a"], 1e-10
                )


def main():
    fault()
    numerical()
    engineering()
    assert len(observations) == len({(r["group"], r["key"]) for r in observations})
    failures = [r for r in observations if not r["passed"]]
    save(
        O / "cases.json",
        dict(
            engine=sha(EXE),
            groups=Counter(r["group"] for r in observations),
            total=len(observations),
            failures=failures,
            rows=observations,
        ),
    )
    print(len(observations), len(failures), str(failures[:3])[:370])
    assert not failures and len(observations) >= 500


if __name__ == "__main__":
    main()
