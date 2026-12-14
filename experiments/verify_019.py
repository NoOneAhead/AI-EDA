"""Release evidence gate. Run after the numerical, board, portable-input and historical runs."""

import os
import re
import statistics
from collections import Counter
from pathlib import Path

from common_019 import DATA, EXE, FROZEN, OUT, TMP, digest, read, save


def tests(log):
    text = (TMP / (log + ".log")).read_text()
    assert "FAILED" not in text and "error:" not in text
    return sum(map(int, re.findall(r"test result: ok\. (\d+) passed", text)))


def main():
    rust = tests("debug")
    optimized = tests("rf_test")
    assert rust == optimized and rust >= 184
    history = Path(os.getenv("AIEDA_EM_REG", TMP / "final"))
    old = read(history / "archive17/cases.json")
    prior = read(history / "results18/cases.json")
    engine = digest(EXE)
    assert (
        engine == prior["engine"] == old["sha256"] == read(OUT / "bench.json")["engine"]
    )
    assert (
        old["count"] == old["passed"] == 198
        and prior["total"] == prior["passed"] == 238
    )
    cases = read(OUT / "cases.json")
    expected = FROZEN["tests"]
    assert cases["sha256"] == digest(DATA / "oracles.json")
    assert [v["id"] for v in expected] == [v["id"] for v in cases["cases"]]
    failures = []
    errors = []
    for q, r in zip(expected, cases["cases"]):
        if r["ok"]:
            if r["worst_fraction"] is not None:
                errors.append(r["worst_fraction"])
            continue
        assert q["family"] == "touchstone" and q["q"]["ports"] == 2
        failures.append(q["id"])
    assert failures == cases["failed"]
    assert len(expected) == 260 and len(failures) == 12
    supplemental = {}
    for family in ["order", "cascade", "galerkin", "time_checks"]:
        a = read(OUT / (family + ".json"))
        supplemental[family] = dict(count=len(a), passed=sum(v["ok"] for v in a))
        if family != "galerkin":
            assert all(v["ok"] for v in a)
        else:
            assert a[-1]["ok"]
    assert len(read(OUT / "vendor.json")["results"]) == 6
    assert all(
        v["metrics"]["c_comp_f"] > 0 for v in read(OUT / "vendor.json")["results"]
    )
    assert (
        read(OUT / "scipy.json")["dc"]["ok"]
        and read(OUT / "independent.json")["dc"]["ok"]
    )
    assert len(read(OUT / "independent.json")["targeted"]) == 35
    assert all(
        t["old"] and not t["new"] for t in read(OUT / "independent.json")["targeted"]
    )
    assert len(read(OUT / "cluster/tracking.json")) == 305
    rows = read(OUT / "cluster/summary.json")
    checks = read(OUT / "crosscheck.json")
    assert set(rows) == set(checks) == set("ABCDE")
    axes = ["cuts", "adc", "over", "length", "vias", "drop", "rise", "analog"]
    vectors = {}
    for k, r in rows.items():
        v = read(OUT / f"cluster/{k}/validation.json")
        assert v["engine"] == engine
        assert (
            v["board"]
            == digest(OUT / f"cluster/{k}/system.board")
            == v["external"]["board"]
        )
        assert len(checks[k]["fine"]["cuts"]) == r["cuts"]
        assert v["stack"]["height"] == sum(
            c["copper"] + (c["below"] or {}).get("thickness", 0)
            for c in v["stack"]["layers"]
        )
        if (
            r["eco"] in ("pass", "review_required")
            and r["status"] == "computed"
            and v["info"]["erc"] == "pass"
            and v["external"]["cam_verified"]
            and not read(OUT / "assembly.json")[k]["counts"]["fail"]
        ):
            vectors[k] = [r[s] for s in axes[:5]] + [
                r["dc"]["max_drop_v"],
                r["thermal"]["rise_k"],
                v["pcb"]["analog_max_um"],
            ]
    front = [
        k
        for k, a in vectors.items()
        if not any(
            a != b and all(x >= y for x, y in zip(a, b)) for b in vectors.values()
        )
    ]
    assert (
        rows["A"]["cuts"] == 305
        and rows["A"]["reroute"] == 35
        and rows["A"]["vias"] == 628
    )
    assert (
        read(OUT / "cluster/A/validation.json")["cam"]
        == read(OUT / "cluster/B/validation.json")["cam"]
    )
    assert "E" in front and rows["E"]["cuts"] < rows["A"]["cuts"]
    f = read(OUT / "f405.json")
    assert (
        abs(
            f["usb"]["metrics"]["length_um"]
            - f["usb"]["mate_metrics"]["length_um"]
            - 414
        )
        < 1
    )
    assert f["usb"]["four_port"]["passive_samples"]
    assert all(v["edge_limited"] for v in read(OUT / "pdn.json")["alternatives"])
    assert read(OUT / "incremental.json")["response"]["valid"] == 3
    for name, n in [("4ch", 4), ("8ch", 8)]:
        for k, v in read(OUT / (name + ".json")).items():
            if k == "local":
                assert "front" in v
                continue
            assert len(v["paths"]) == 3 * n and all("metrics" in t for t in v["paths"])
            assert (
                len(v["simultaneous"]["r_ohm"]) == n
                and v["pdn"]["metrics"]["max_transfer_ohm"] > 0
            )
    coupons = read(OUT / "coupons/index.json")
    assert len(coupons) == 15
    for row in coupons:
        folder = OUT / "coupons" / row["name"]
        for path, sha in row["files"].items():
            assert digest(folder / path) == sha
        assert len(list(folder.glob("*_Cu.gbr"))) == 6 and list(folder.glob("*.drl"))
        a = read(folder / "analysis.json")
        assert a["verify"]["status"] == "pass" and a["readback"]["passive_samples"]
        if row["name"] in ("split", "slot"):
            assert row["metrics"]["reference_cut_edges"] >= 1
        if row["name"] in ("via", "stripline"):
            assert row["metrics"]["vias"] >= 2
        if row["name"] in ("branch", "stub"):
            assert row["metrics"]["off_path_edges"] > 0
    data = dict(
        engine=engine,
        rust_debug=rust,
        rust_release=optimized,
        old_targeted=prior["total"],
        earlier_targeted=old["count"],
        seed=FROZEN["seed"],
        families=dict(Counter(x["family"] for x in expected)),
        frozen_passed=cases["passed"],
        frozen_failed=failures,
        recheck="separate S2P S12 oracle order conflict, see order.json",
        valid_numeric_error_fraction=dict(
            n=len(errors),
            median=statistics.median(errors),
            p95=sorted(errors)[int(0.95 * len(errors))],
            maximum=max(errors),
        ),
        supplemental=supplemental,
        open_numeric=[
            "galerkin-%dum" % x["pitch"]
            for x in read(OUT / "galerkin.json")
            if not x["ok"]
        ],
        pareto=dict(
            axes=axes,
            vectors=vectors,
            front=front,
            scope="Engineering review only. Manufacturing block and numerical nonconvergence excluded. Unknowns retained.",
        ),
        coupons=len(coupons),
        measured=False,
        emc_certified=False,
    )
    save(OUT / "verification.json", data)
    files = {
        p.relative_to(OUT).as_posix(): digest(p)
        for p in sorted(OUT.rglob("*"))
        if p.is_file() and p != OUT / "inventory.json"
    }
    assert all(not p.endswith((".ibs", ".exe", ".zip", ".log", ".pyc")) for p in files)
    save(OUT / "inventory.json", dict(engine=engine, files=files))
    print(rust, optimized, prior["total"], old["count"], front, len(files))


if __name__ == "__main__":
    main()
