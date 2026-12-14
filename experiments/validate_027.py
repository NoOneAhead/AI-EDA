"""Reconcile engineering outcomes against the frozen inputs, independently read CAM, retain failures."""

import sys
from freeze_027 import lock
from common_024 import EXE, read, save, run, sha, Path
from cam_024 import audit
import validate_024 as prior
from validate_026 import legacy as old_examples
import validate_026 as old

O = Path("output/v0.27.0")
W = Path("build/s27")


def legacy():
    old.O = O
    old_examples()


def acceptance():
    engine = sha(EXE)
    prior.WORK = W
    prior.OUT = W / "reg24"
    a = prior.history(engine)
    for n, total, path in [
        (24, 422, W / "reg24"),
        (25, 581, W / "reg25"),
        (26, 1315, W / "reg26"),
        (27, None, O),
    ]:
        v = read(path / "cases.json")
        assert (
            v["engine"] == engine and not v["failures"] and v["total"] == len(v["rows"])
        )
        if total is not None:
            assert total == v["total"]
        else:
            assert v["total"] >= 500
        a["targeted"][n] = dict(total=v["total"], passed=v["total"])
    a.update(
        engine=engine,
        debug=prior.rust("debug"),
        release=prior.rust("release"),
        clippy="-D warnings",
        fmt="--all --check",
    )
    assert a["debug"] == a["release"] and "Finished" in (W / "clippy.log").read_text()
    route = read(O / "routing/stress.json")
    assert (
        route["engine"] == engine
        and route["high"]["passed"] >= 28
        and route["high"]["connected"] >= 6021
        and route["high"]["total"] == 6220
    )
    a["high"] = route["high"]
    heat = {}
    for key in ("fixed", "boundary", "independent", "cross"):
        study = read(O / f"history32/thermal-{key}.json")
        assert (
            study["engine"] == engine
            and study["passed"]
            and max(study["spread_k"]) <= 0.5
        )
        heat[key] = max(study["spread_k"])
    for pad, row in read(O / "C/grid.json").items():
        assert row["passed"] and row["span_k"] <= 0.5
        heat["C" + pad] = row["span_k"]
    a["thermal_k"] = heat
    assert lock() == read(O / "freeze-before.json") == read(O / "freeze-after.json")
    baseline = read(O / "baseline.json")
    assert all(sha(name) == digest for name, digest in baseline["files"].items())
    a["historical_files"] = len(baseline["files"])
    integrals = read(O / "A/independent.json")
    assert len(integrals) == 42 and all(i["ok"] for i in integrals)
    a["max_relative"] = max(max(i["relative"].values()) for i in integrals)
    assert a["max_relative"] < 0.02
    assert max(r["residual"] for r in read(O / "A/field.json")) < 1e-10
    outputs = [
        read(O / f"B/{i}/{j}/result.json") for i in [0, 1, 7, 27] for j in range(16)
    ]
    outputs.extend(read(O / f"C/conditioned/{i}/result.json") for i in range(8))
    for v in outputs:
        c = v["cycle"]
        assert (
            c["converged"]
            and c["ledger"]["balanced"]
            and c["ok"]
            and c["max_ratio"] <= 1
            and c["charge_flux_ratio"] <= 1
            and c["history"][-1]["natural"]
        )
    a["noncontracting"] = [
        dict(
            case="B/" + str([0, 1, 7, 27][n // 16]) + "/" + str(n % 16)
            if n < 64
            else "C/" + str(n - 64),
            ratio=v["cycle"]["last_natural_ratio"],
        )
        for n, v in enumerate(outputs)
        if (v["cycle"]["last_natural_ratio"] or 0) > 1
    ]
    a["snubber"] = read(O / "B/decision.json")
    old_c = read(O / "C/old.json")
    assert (
        len(old_c["intermediate"]) == 54
        and sum(t["met"] for t in old_c["dynamic"]) == 108
    )
    assert sum(t["within"] for t in read(O / "C/static.json")["rows"]) == 180
    c = read(O / "C/coverage.json")
    a["sampling"] = dict(stats=c["stats"], scenarios=len(c["scenarios"]))
    assert len(c["scenarios"]) >= 100 and sum(c["stats"].values()) == 6 * len(
        c["scenarios"]
    )
    a["assembly"] = {}
    for k in ["E", "F", "E/stress/replay", "E/stress/refined", "E/stress/thick"]:
        d = O / k
        erc = read(d / "erc.json")
        assert erc["ok"] and not erc["qualified"] and not erc["failures"]
        assert run(read(d / "system.json")) == erc
        assert sum(r["pins"] for r in erc["links"]) == 20
        for b, f in zip(erc["boards"], [d / "power", O / "D"], strict=True):
            actual = audit(f / "cam")
            assert actual == read(f / "verified.json")
            assert actual["terminals"] == b["required"] + b["nc"] == b["pads"]
            assert actual["nets"] == b["nets"] and actual["source"] == b["revision"]
        a["assembly"][k] = erc["boards"]
    fault = read(O / "E/faults.json")
    a["fault"] = {k: fault[k] for k in ["pass", "total", "qualified"]}
    assert (
        fault == run(read("examples/system27/faults.json")) and not fault["qualified"]
    )
    selected = read(O / "E/selected.json")
    assert selected["revision"] == a["assembly"]["E"][0]["revision"]
    assert selected["pass_power"] and not selected["pass_system"]
    assert (
        read(O / "F/changes.json")["fixed"]
        and not read(O / "F/first-failure.json")["result"]["ok"]
    )
    assert sha(EXE) == read(O / "bench.json")["engine"]
    for name, item in read(O / "traces.json")["files"].items():
        if item["included_in_full"]:
            assert sha(O / name) == item["sha256"]
    check = read(O / "recheck.json")
    assert check["engine"] == engine and len(check["rows"]) >= 76
    for r in check["rows"]:
        assert r["same"] and r["request"] == sha(O / r["path"] / "request.json"), r
    a["periodic_replay"] = len(check["rows"])
    a["branches"] = {}
    for k in ["E/stress", "E/stress/refined", "E/stress/thick"]:
        decision = read(O / k / "decision.json")
        rows = decision["rows"]
        assert not decision["qualified"]
        for r in rows:
            if "revision" in r:
                assert (
                    r["revision"]
                    == a["assembly"][k if k != "E/stress" else k + "/replay"][0][
                        "revision"
                    ]
                )
        a["branches"][k] = dict(
            total=len(rows),
            power=sum(r["pass_power"] for r in rows),
            sampling=sum(r.get("valid", -1) == r.get("required", 0) for r in rows),
        )
    assert not read(O / "E/stress/refined/decision.json")["qualified"]
    assert read(O / "accounting.json")["engine"] == engine
    for n in [7, 27]:
        board = O / f"B/{n}/hardware"
        assert audit(board / "cam") == read(board / "verified.json")
    d = O / "E/stress/thick"
    meshes = read(d / "contact.json")
    other = read(d / "additional.json")
    focus = [r["rise_k"] for r in meshes if r["ok"] and r["factor"]]
    assert len(focus) == 9 and len(other) == 9
    a["local_heat_k"] = dict(
        low=min(focus),
        high=max(focus),
        span=max(focus) - min(focus),
        upper_margin=55 - max(focus),
    )
    rows = read(d / "decision.json")["rows"]
    flags = dict(
        copper_and_pin_contract=read(d / "erc.json")["ok"],
        base_grid_power=all(r["pass_power"] for r in rows),
        localized_rise=max(focus) <= 55,
        localized_span=max(focus) - min(focus) <= 0.5,
        sampling=all(r["valid"] == r["required"] for r in rows),
        protection=fault["ok"] and fault["qualified"],
        soa=False,
        mechanical_fit=False,
        fabrication=False,
        measured=False,
    )
    save(
        O / "disposition.json",
        dict(
            candidate=d.as_posix(),
            checks=flags,
            peak_v=max(r["peak_v"] for r in rows),
            local_heat=a["local_heat_k"],
            scope="Secondary mesh check at fixed deposited powers. Uncalibrated physical screen.",
            blocked=[k for k in flags if not flags[k]],
            qualified=False,
        ),
    )
    a["hardware_qualified"] = False
    save(O / "acceptance.json", a)
    print(a["thermal_k"], a["periodic_replay"], a["debug"])


def screen():
    ref = read("output/v0.26.0/C/screen.json")
    v = run(read("examples/field26/C.json"))
    keys = []
    for trial, before in zip(v["trials"], ref["trials"], strict=True):
        for row, original in zip(trial["rows"], before["rows"], strict=True):
            keys.append([original["key"], row["key"]])
            row["key"] = original["key"]
    assert v == ref
    save(O / "keys26.json", keys)


def inventory():
    files = {
        f.relative_to(O).as_posix(): sha(f)
        for f in sorted(O.rglob("*"))
        if f.is_file() and f.name != "inventory.json"
    }
    assert "review.html" in files and len(files) > 200
    save(O / "inventory.json", dict(engine=sha(EXE), files=files))
    print(len(files), "evidence files")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        globals()[name]()
