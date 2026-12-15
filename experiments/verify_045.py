"""Release replay for source-derived assemblies, sheet readback, pad revisions and routing."""

import sys
from pathlib import Path
from common_024 import run, read, sha, save, EXE
from verify_041 import python
import verify_044 as old

EXAMPLES = Path("examples/acceptance")


def configure(root):
    global ROOT, OUT, SYSTEM, BOOK, PKG, LANES
    ROOT = root
    OUT = root / "results"
    SYSTEM = OUT / "systems"
    BOOK = OUT / "sheets"
    PKG = OUT / "package"
    LANES = OUT / "lanes"
    old.configure(root)


def previous():
    old.previous()


def sampling():
    old.current()


def systems():
    python("system_045", "--exe", EXE, "--out", SYSTEM)


def sheets():
    python("schematic_045", "--exe", EXE, "--out", BOOK)


def revisions():
    q = read(EXAMPLES / "bga-package.json")
    reg = q.pop("package_revisions")
    PKG.mkdir(parents=True, exist_ok=True)
    for n, req in [("legacy", q), ("revised", dict(q, package_revisions=reg))]:
        d = run(dict(req, detail=True), PKG / (n + "-CAM"))
        assert d["ok"] and not d["qualified"] and d["connected"] == d["nets"] == 38
        save(PKG / (n + ".json"), d["design"])
    python(
        "bga_loads_045",
        "--assembly",
        PKG / "revised.json",
        "--exe",
        EXE,
        "--out",
        PKG / "loads.json",
    )
    python(
        "bga_audit_045",
        "--legacy",
        PKG / "legacy.json",
        "--legacy-cam",
        PKG / "legacy-CAM",
        "--revised",
        PKG / "revised.json",
        "--revised-cam",
        PKG / "revised-CAM",
        "--loads",
        PKG / "loads.json",
        "--faults",
        "--out",
        PKG / "audit.json",
    )


def bridge():
    from hardware_037 import mcp, tokenizer

    folder = OUT / "bridge"
    python("fpga_bridge_045", "--exe", EXE, "--out", folder)
    q = read(EXAMPLES / "fpga-wide.json")
    shape = run(dict(q, stage="compile"))
    assert shape["spec"]["signal_policy"] == "bridge"
    wrong = read(EXAMPLES / "sensor-brief.json")
    assert "error" in run(
        dict(wrong, signal_policy="bridge", stage="compile"), strict=False
    )
    assert "error" in run(
        dict(q, signal_policy="unlimited", stage="compile"), strict=False
    )
    step = run(dict(q, detail=True), folder / "review-cam")
    save(folder / "brief.json", step)
    result, metrics = mcp(EXE, q, tokenizer())
    assert (
        step["ok"]
        and not step["qualified"]
        and result["ok"]
        and not result["qualified"]
    )
    assert step["signal_policy"] == result["signal_policy"] == "bridge"
    port = read(folder / "wide/bridge/design.json")
    assert step["key"] == result["key"] == port["key"]
    assert (
        step["design"]["board"] == port["board"]
        and step["design"]["routes"] == port["routes"]
    )
    assert step["artifact"]["status"] == "review_export"
    from fpga_parts_043 import report, proposed, AuditError
    from copy import deepcopy
    api = read("library/fpga/parts.json")["interfaces"]["fpga"]
    assert shape["spec"]["ports"][-1]["bank"] is None
    proposed(shape["spec"], port, api)
    wrong_bank = deepcopy(shape["spec"])
    wrong_bank["ports"][0]["bank"] = "0"
    try:
        proposed(wrong_bank, port, api)
    except AuditError as err:
        assert err.code == "PORT_BANK"
    else:
        raise AssertionError("explicit bank mismatch ignored")
    save(folder / "compiled.json", shape["spec"])

    raw = folder / "wide/bridge"
    save(folder / "wide-review.json", step["review"])
    audit = report(
        Path("library/fpga/parts.json"),
        request=folder / "compiled.json",
        assembly_path=raw / "design.json",
        cam=folder / "review-cam",
        access=folder / "wide-review.json",
    )
    assert audit["cam"] == "PASS" and audit["acceptance"] == "UNKNOWN"
    save(folder / "wide-audit.json", audit)
    save(
        folder / "replay.json",
        dict(
            engine=sha(EXE),
            mcp=metrics,
            reply=result,
            input=sha(EXAMPLES / "fpga-wide.json"),
        ),
    )


def lanes():
    data = OUT / "matrix43"
    python(
        "ddr_lanes_045",
        "--exe",
        EXE,
        "--placements",
        data / "layout",
        "--baseline",
        data / "rescue",
        "--layer",
        "3",
        "--out",
        LANES,
    )


def current():
    sampling()
    systems()
    sheets()
    revisions()
    bridge()
    lanes()


def gate(version="0.45.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    joint = read(SYSTEM / "summary.json")
    svg = read(BOOK / "summary.json")
    lands = read(PKG / "audit.json")
    load = read(PKG / "loads.json")
    group = read(LANES / "summary.json")
    assert (
        v["engine"]
        == joint["engine"]
        == svg["engine"]
        == load["engine_sha256"]
        == group["binary_sha256"]
        == sha(EXE)
    )
    assert group["reference_sha256"] == sha(OUT / "matrix43/rescue/summary.json")
    assert len(group["cases"]) == 73 and len(group["guards"]) == 11
    assert group["counts"]["full"] == 0
    good = [r for r in group["cases"] if r["planes_pairs_timing"]]
    assert len(good) >= 3 and max(r["connected"] for r in good) >= 94
    assert all(len(r["counterexamples"]) == 3 for r in group["cases"])
    assert lands["review"] == "MATCH" and lands["engineering"] == "UNKNOWN"
    assert lands["changed_cam"] == ["Mask1.gbr", "Paste1.gbr", "process.json"]
    assert load["input_sha256"] == sha(PKG / "revised.json") == lands["revised_sha256"]
    assert lands["legacy_sha256"] == sha(PKG / "legacy.json")
    assert len(load["cases"]) == 4 and lands["mutations"] and lands["physics"]
    assert len(joint["rejections"]) == 9
    assert {k: r["connected"] for k, r in joint["cases"].items()} == {
        "all": 10,
        "uart": 4,
        "spi": 6,
    }
    assert not joint["reply"]["ok"] and joint["reply"]["wiring_ok"]
    assert joint["reply"]["status"] == "electrical_hold"
    tab = svg["reviews"]
    assert len(tab) >= 17 and svg["count"] >= 27
    assert tab["sensor"]["board"] == read(old.S / "assembly.json")["key"]
    assert tab["bga"]["board"] == read(PKG / "legacy.json")["key"]
    assert tab["ddr"]["held"] and tab["opens"]["held"]
    assert all(
        not d["qualified"] and not d["measured"]
        for d in (joint, svg, lands, load, group)
    )
    extra = OUT / "bridge"
    detail = read(extra / "summary.json")
    assert detail["binary_sha256"] == read(extra / "replay.json")["engine"] == sha(EXE)
    assert detail["guards"] >= 11 and len(detail["cases"]) == 3
    for label, item in detail["cases"].items():
        row = item["bridge"]
        assert row["connected"] == row["total"] == item["same_board"]["connected"]
        assert all(n <= 550000 for n in row["work"] if n is not None)
        evidence = read(extra / label / "bridge/review.json")
        assert evidence["acceptance"] == "UNKNOWN" and not evidence["qualified"]
        assert evidence["assembly_sha256"] == sha(extra / label / "bridge/design.json")
    for root in (BOOK, SYSTEM, PKG, LANES, extra):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                v["files"][path.relative_to(ROOT).as_posix()] = sha(path)
    v["bridge"] = detail["cases"]
    v["projection"] = dict(
        pages=sum(r["pages"] for r in tab.values()),
        terminals=sum(r["terminals"] for r in tab.values()),
        rejected=svg["count"],
    )
    v["wiring"] = dict(
        source=joint["reply"]["source_sha256"], status=joint["reply"]["status"]
    )
    v["package"] = dict(
        revision=lands["key"],
        changed=lands["changed_cam"],
        rejected=len(lands["mutations"]),
        status=lands["engineering"],
    )
    v["lane_comparison"] = group["counts"]
    save(OUT / "validation.json", v)
    print(v["projection"], v["package"], v["lane_comparison"], flush=True)


configure(Path("build/s45"))
if __name__ == "__main__":
    actions = {
        f.__name__: f
        for f in (
            previous,
            sampling,
            systems,
            sheets,
            revisions,
            bridge,
            lanes,
            current,
            gate,
        )
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_045.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        previous()
        current()
        gate()
    else:
        actions[sys.argv[1]]()
