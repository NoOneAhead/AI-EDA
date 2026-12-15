"""Full offline package, USB routing and independent sensitivity checks."""

from pathlib import Path
import sys
from common_024 import EXE, read, save, sha
from hardware_037 import mcp, tokenizer
from verify_041 import python
import verify_045 as old


def configure(root):
    global ROOT, OUT, PACK, USB
    ROOT = root
    OUT = root / "results"
    PACK = OUT / "package46"
    USB = OUT / "usb46"
    old.configure(root)


def previous():
    old.previous()
    old.current()


def packages():
    python("package_046", "--exe", EXE, "--out", PACK)
    q = read(PACK / "sar-auto/request.json")
    replay, cost = mcp(EXE, q, tokenizer())
    assert not replay["written"] and not replay["qualified"] and replay["ok"]
    assert replay["revision"] == read(PACK / "sar-auto/response.json")["revision"]
    save(PACK / "mcp.json", dict(response=replay, mcp=cost, engine=sha(EXE)))


def usb():
    python("usb_repair_046", "--exe", EXE, "--out", USB, "--wider")
    q = read("examples/acceptance/usb-repair.json")
    result, cost = mcp(EXE, q, tokenizer())
    typed = read(USB / "result.json")
    for field in (
        "status",
        "selected",
        "ok",
        "link_ok",
        "trials",
        "source_sha256",
        "proposals",
    ):
        assert result[field] == typed[field]
    assert "candidate" not in result and result["brief_sha256"]
    save(USB / "mcp.json", dict(response=result, mcp=cost, engine=sha(EXE)))


def contacts():
    base = Path("output/v0.42.0/link-candidates/usb_historical")
    for name, folder, source, args in [
        (
            "prior",
            base,
            base / "access.json",
            ["--ledger", Path("output/v0.42.0/delivery/ledger-002.json")],
        ),
        ("selected", USB, USB / "design.json", ["--access", USB / "access.json"]),
    ]:
        python(
            "usb_review_046",
            "--design",
            source,
            *args,
            "--cam",
            folder / "CAM",
            "--exe",
            EXE,
            "--faults",
            "--out",
            USB / (name + ".audit.json"),
        )
        d = read(USB / (name + ".audit.json"))
        assert d["status"] == "HOLD" and not d["hardware"] and not d["qualified"]
        assert d["power"]["executable"] == sha(EXE)
        assert d["cam"]["manifest_sha256"] == sha(folder / "CAM/manifest.json")
        assert d["sha256"]["design"] == sha(source)
        assert d["rejected"]["total"] >= 42
        assert d["columns"]["thermal_sensitivity_point"] == "FAIL"
        assert d["columns"]["fold_interior_only"] == "PASS"
        assert d["columns"]["current_guarantee"] == "UNKNOWN"
        if name == "selected":
            assert d["power"]["board"] == read(USB / "access.json")["key"]


def sections():
    python(
        "sections_046", "--source", USB / "result.json", "--out", USB / "sections.json"
    )


def mesh():
    python(
        "ddr_mesh_046",
        "--exe",
        EXE,
        "--placements",
        OUT / "matrix43/layout",
        "--baseline",
        OUT / "lanes",
        "--out",
        OUT / "mesh",
    )


def current():
    packages()
    usb()
    contacts()
    sections()
    mesh()


def gate(version="0.46.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    r = read(PACK / "summary.json")
    assert (
        v["engine"]
        == r["engine"]
        == read(PACK / "mcp.json")["engine"]
        == read(USB / "mcp.json")["engine"]
        == sha(EXE)
    )
    assert r["blocked"]["status"] == "blocked" and not r["blocked"]["written"]
    assert set(r["cases"]) == {"sensor-brief", "fpga-wide", "sar-auto"}
    for name, row in r["cases"].items():
        assert (
            len(row["rejected"]) >= 6
            and row["acceptance"] == "UNKNOWN"
            and row["cam"] == "PASS"
        )
        d = PACK / name / "package"
        assert row["receipt"] == sha(d / "receipt.json")
        for f, h in read(d / "receipt.json")["entries"].items():
            assert sha(d / f) == h
    scan = read(USB / "summary.json")
    selected = read(USB / "selected.audit.json")
    direct = read(USB / "sections.json")
    assert (
        direct["source"] == sha(USB / "result.json")
        and direct["minimum_margin_ohm"] >= 0
    )
    assert len(direct["runs"]) == 2 and direct["unique"] == len(direct["sections"])
    assert (
        len(scan["rejected"]) >= 16
        and scan["status"] == scan["wider"]["status"] == "stress_failed"
    )
    assert (
        selected["status"] == "HOLD"
        and read(USB / "prior.audit.json")["status"] == "HOLD"
    )
    v["usb_recovery"] = dict(
        status=scan["status"],
        selected=scan["selected"],
        thermal=scan["thermal"],
        columns=selected["columns"],
        minimum_margin_ohm=direct["minimum_margin_ohm"],
    )
    v["packages"] = r["cases"]
    data = read(OUT / "mesh/summary.json")
    assert data["binary_sha256"] == sha(EXE) and data["reference_sha256"] == sha(
        OUT / "lanes/summary.json"
    )
    assert (
        len(data["cases"]) == 73 and not data["qualified"] and len(data["guards"]) >= 10
    )
    peak = max(c["connected"] for c in data["cases"] if c["planes_pairs_timing"])
    assert peak >= 97
    v["mesh"] = dict(counts=data["counts"], best_joint=peak)
    for root in (PACK, USB, OUT / "mesh"):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                v["files"][path.relative_to(ROOT).as_posix()] = sha(path)
    save(OUT / "validation.json", v)
    print(v["usb_recovery"], flush=True)


configure(Path("build/s46"))
if __name__ == "__main__":
    actions = {
        f.__name__: f
        for f in (previous, packages, usb, contacts, sections, mesh, current, gate)
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_046.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        previous()
        current()
        gate()
    else:
        actions[sys.argv[1]]()
