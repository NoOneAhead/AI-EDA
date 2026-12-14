"""Check reproducibility, explicit unresolved gates and inventory, without hiding non-passes."""

import re
from collections import Counter

from common_020 import EXE, LIB, OLD, OUT, TMP, call, digest, read, save
from verify_011 import verify


def passed(log):
    text = (TMP / (log + ".log")).read_text()
    assert "FAILED" not in text and "0 ignored" in text
    return sum(map(int, re.findall(r"test result: ok\. (\d+) passed", text)))


def main():
    engine = digest(EXE)
    nr = passed("optimized")
    nd = passed("debug")
    assert nr == nd and nd >= 194 and call_version() == "aieda 0.20.0"
    path = TMP / "final"
    v16 = read(path / "archive16/validation.json")
    v17 = read(path / "archive17/cases.json")
    v18 = read(path / "results18/cases.json")
    assert (
        engine
        == read(path / "archive16/regression.json")["engine"]
        == v17["sha256"]
        == v18["engine"]
    )
    assert (
        v16["industrial_block"]
        and v16["counts"]["passed"] == v16["counts"]["cases"] == 154
    )
    assert v17["count"] == v17["passed"] == 198 and v18["total"] == v18["passed"] == 238
    v19 = read(TMP / "reg19/cases.json")
    orig = read(OLD / "cases.json")
    assert (
        v19["sha256"] == orig["sha256"]
        and v19["failed"] == orig["failed"]
        and v19["passed"] == 248
        and v19["count"] == 260
    )
    for cls in ["order", "cascade"]:
        assert all(q["ok"] for q in read(TMP / f"reg19/{cls}.json"))
    assert read(TMP / "reg19/scipy.json")["dc"]["ok"]
    assert len(read(TMP / "reg19/coupons/index.json")) == 15
    historical = dict(
        v016=154,
        v017=198,
        v018=238,
        v019=v19["passed"],
        v019_total=v19["count"],
        v019_failed=v19["failed"],
        coupons=15,
        industrial_block=True,
    )
    oracle = read(LIB / "oracles.json")
    limit = oracle["engineering"]
    cases = read(OUT / "cases.json")
    assert cases["engine"] == engine == read(OUT / "bench.json")["engine"]
    assert (
        cases["frozen"] == digest(LIB / "oracles.json")
        and cases["total"] == cases["passed"] == len(oracle["tests"]) == 336
    )
    assert [t["id"] for t in oracle["tests"]] == [
        t["id"] for t in cases["rows"] if t["passed"]
    ]
    orders = Counter(
        v["q"]["order"] for v in oracle["tests"] if v["q"]["op"] == "touchstone"
    )
    assert orders == {"12_21": 16, "21_12": 16}
    old = read(OUT / "replay.json")
    assert (
        old["current"]["engine"] == engine
        and old["prior"]["engine"] == read(OLD / "bench.json")["engine"]
    )
    for key in ["pi", "cam", "status", "em", "manufacture", "board"]:
        assert old["prior"][key] == old["current"][key], key
    assert old["prior"]["manufacture"] == "blocked"

    def gate(v):
        n = v["numeric"]
        assert (
            v["status"] == "computed"
            and n["electrical_w"] <= limit["electrical_w"]
            and n["mapping_w"] < limit["mapping_w"]
            and n["thermal_w"] < limit["heat_w"]
        )
        assert n["kcl_a"] < 1e-7 and n["residual_a"] < 1e-7 and n["residual_w"] < 1e-7
        assert n["converged"] and n["delta_k"] < limit["thermal_k"]

    def relative(a, b):
        return abs(a - b) / abs(b)

    open_items = []
    peak = {}
    series = []

    def grid(k, x, y):
        e = relative(x, y)
        series.append(dict(check=k, relative=e, ok=e < limit["relative_mesh"]))
        if e >= limit["relative_mesh"]:
            open_items.append(k)

    for key in "ABCDE":
        d = OUT / "cluster" / key
        audit = read(d / "comparison.json")
        r = read(d / "peak.json")
        assert (
            digest(OLD / "cluster" / key / "system.board") == audit["board"]
            and audit["engine"] == engine
        )
        assert r["junction_c"] is None and len(r["field"]) == r["numeric"]["cells"]
        assert len(audit["states"]) == (16 if key in "AE" else 9)
        for mode, v in audit["states"].items():
            if mode != "constant":
                gate(v)
            else:
                assert not v["numeric"]["converged"]
        assert (
            r["numeric"]["reuse"] > 0
            and abs(r["metrics"]["heat_w"] - 4 * 0.68529) < 1e-7
            and abs(r["tree"]["routed"]["balance_w"]) < 1e-7
        )
        assert [len(read(d / f)["field"]) for f in ["rail.json"]] == [2]
        for col in ["sync", "stagger"]:
            assert (
                audit[col]["status"] == "computed"
                and abs(audit[col]["metrics"]["balance_j"]) < 1e-5
            )
        assert (
            abs(
                audit["sync"]["metrics"]["input_j"]
                - audit["stagger"]["metrics"]["input_j"]
            )
            < 1e-5
        )
        if key in "AE":
            s = audit["states"]
            assert (
                abs(s["warm"]["metrics"]["max_c"] - r["metrics"]["max_c"])
                < limit["thermal_k"]
            )
            for item in ["sheet_w", "max_drop_v", "mean_peak_a_mm2"]:
                grid(
                    key + "-electrical-" + item,
                    s["medium"]["metrics"][item],
                    s["fine"]["metrics"][item],
                )
            grid(
                key + "-thermal",
                r["metrics"]["rise_k"],
                s["smaller_cells"]["metrics"]["rise_k"],
            )
        peak[key] = dict(
            metrics=r["metrics"],
            critical=r["critical"],
            cost=r["cost"],
            numeric=r["numeric"],
            gradient=read(d / "mapping.json")["gradient_k_mm"],
        )
    search = read(OUT / "supplies/search.json")
    assert (
        search["engine"] == engine
        and not search["release"]
        and len(search["candidates"]) == 14
        and search["chosen"] in search["pareto"]
    )
    assert len(search["footprints"]) == 6 and len(search["sinks"]) == 2
    valid = []
    reject = []
    for row in (
        [search["linear"]]
        + search["candidates"]
        + search["footprints"]
        + search["sinks"]
    ):
        k = row["name"]
        d = OUT / "supplies" / k
        if not row.get("valid"):
            assert row.get("reason") and (d / "intent.json").exists()
            reject.append(k)
            continue
        valid.append(k)
        v = read(d / "electrothermal.json")
        gate(v)
        assert row["design"] == digest(d / "source.board") == v["trace"]["design"]
        review = read(d / "review.json")
        assert (
            review["valid"]
            and review["independent"]["cam_verified"]
            and review["verify"]["status"] == "exact_replay"
        )
        assert (
            review["info"]["constraints"]["hard"] == "pass"
            and review["mechanical"]["counts"]["fail"] == 0
        )
        if k in ["p00", "linear", search["chosen"]]:
            assert (
                call("manufacturing_verify", d / "cam")["status"] == "exact_replay"
                and verify(d / "cam")["cam_verified"]
            )
            lu = read(d / "rail.json")["lu"]
            assert lu["work_error_w"] < 1e-7 and lu["max_drop_error_v"] < 1e-7
    assert reject == ["p12", "p13", "area4", "area5"]
    envelope = read(OUT / "supplies/envelope.json")
    assert len(envelope["rows"]) == 36 and envelope["engine"] == engine
    for row in envelope["rows"]:
        gate(row)
        assert abs(row["balance_w"]) < 1e-7 and row["max_abs"] < 1e-8
    sensitivity = read(OUT / "supplies/sensitivity.json")
    assert len(sensitivity["cases"]) == 30 and sensitivity["engine"] == engine
    for row in sensitivity["cases"]:
        gate(row)
    assert min(sensitivity["delta_k"]) > 0
    cascade = read(OUT / "cascade/comparison.json")
    assert engine == cascade["engine"] and len(cascade["cases"]) == 2
    for row in cascade["cases"].values():
        assert abs(row["balance_w"]) < 1e-7
        for part in row["variants"]:
            assert (
                part["buck"]["vin_v"] == 24 and 4.75 < part["buck"]["terminal_v"] < 5.25
            )
            assert abs(part["balance_w"]) < 1e-7
    for f in (OUT / "cascade").glob("*/*.json"):
        gate(read(f))
    coupons = read(OUT / "coupons/index.json")
    assert len(coupons["records"]) == 23 and coupons["engine"] == engine
    for row in coupons["records"]:
        d = OUT / "coupons" / row["key"]
        x = read(d / "prediction.json")
        gate(x)
        assert (
            len(list(d.glob("*_Cu.gbr"))) == 6
            and list(d.glob("*.drl"))
            and row["verified"] == "pass"
        )
        for file, sha in row["files"].items():
            assert digest(d / file) == sha
        assert digest(d / "source.board") == x["trace"]["design"]
        if "transient" in x:
            assert x["transient"]["metrics"]["balance_j"] < 1e-6
    ind = read(OUT / "independent.json")
    assert ind["engine"] == engine and len(ind["thermal"]) == 28
    for row in ind["thermal"]:
        assert (
            row["ok"]
            and row.get("peak_error_k", 0) < limit["thermal_k"]
            and row.get("end_error_k", 0) < limit["thermal_k"]
        )
    for section in ind["section"]:
        if not section["original_ok"]:
            open_items.append("galerkin-" + str(section["pitch_um"]))
        assert max(section[n]["vs_box"] for n in ["c", "l"]) < 1e-6
    for k, levels in ind["mesh"].items():
        for r in levels:
            gate(r)
        for item in ["sheet_w", "max_drop_v", "mean_peak_a_mm2"]:
            grid(
                k + "-electrical-" + item,
                levels[1]["metrics"][item],
                levels[2]["metrics"][item],
            )
        grid(
            k + "-thermal",
            levels[-2]["metrics"]["rise_k"],
            levels[-1]["metrics"]["rise_k"],
        )
    assert all(
        a["metrics"]["rise_k"] > b["metrics"]["rise_k"]
        for a, b in zip(ind["mesh"]["p00"], ind["mesh"]["p06"])
    )
    refined = read(OUT / "refinement.json")
    area = read(OUT / "pad_area.json")
    assert refined["engine"] == area["engine"] == engine
    assert len(area["cases"]) == 14
    for r in area["cases"]:
        assert r["residual_w"] < 1e-7 and r["mapping_w"] < 1e-10
    for k, levels in refined["boards"].items():
        for row in levels:
            gate(row)
            if row.get("ok") is False:
                open_items.append(k + "-thermal-step-" + str(row["pitch_um"]))
    for a, b in zip(refined["boards"]["p00"], refined["boards"]["p06"]):
        assert (
            a["pitch_um"] == b["pitch_um"]
            and a["metrics"]["rise_k"] > b["metrics"]["rise_k"]
        )
    page = read(OUT / "offline.json")
    assert (
        page["html"] == digest(OUT / "index.html")
        and page["views"] == 40
        and not page["errors"]
        and not page["requests"]
    )
    assert read(OUT / "models.json")["input"] == digest(LIB / "models.json")
    for case in ["startup", "step"]:
        assert (
            abs(read(OUT / "models.json")["result"][case]["transient"]["balance_j"])
            < 1e-10
        )
    checks = dict(
        engine=engine,
        rust_debug=nd,
        rust_release=nr,
        historic=historical,
        seed=oracle["seed"],
        total=cases["total"],
        passed=cases["passed"],
        families=Counter(v["id"].rsplit("-", 1)[0] for v in cases["rows"]),
        orders=orders,
        peak=peak,
        valid_for_review=valid,
        rejected=reject,
        mesh=series,
        open_numeric=open_items,
        hardware_release=False,
        mechanical_release=False,
        measured=False,
    )
    save(OUT / "verification.json", checks)
    inventory = {
        p.relative_to(OUT).as_posix(): digest(p)
        for p in sorted(OUT.rglob("*"))
        if p.is_file() and p != OUT / "inventory.json"
    }
    assert not any(
        k.endswith((".tmp", ".zip", ".exe", ".log", ".pyc", ".pdf")) for k in inventory
    )
    save(OUT / "inventory.json", dict(engine=engine, files=inventory))
    print(nr, len(inventory), open_items)


def call_version():
    import subprocess

    return subprocess.check_output([EXE, "--version"]).decode().strip()


if __name__ == "__main__":
    main()
