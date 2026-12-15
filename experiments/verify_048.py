"""Run the cold acceptance jobs and the edit and independent carrier checks."""
from pathlib import Path
import sys
import os

from common_024 import EXE, read, run, sha, save
from verify_041 import python
from pipeline_047 import run as pipeline
import verify_047 as old


def configure(root):
    global ROOT, OUT, BOARD, BRANCH
    ROOT = root
    OUT = root / "results"
    BOARD = OUT / "carrier48"
    BRANCH = OUT / "branch48"
    old.configure(root)


def drawing(folder):
    from schematic_045 import physical, check_pages
    d=read(folder / "design.json")
    index=read(folder / "receipt.json")
    lib=Path("library/hdi")
    pins,bom=physical(d,read(lib/"index.json")["entries"] | read(lib/"parts23.json"))
    pages={p.name:p.read_bytes() for p in folder.glob("*.svg") if p.name!="assembly.svg"}
    if (folder/"assembly.svg").exists():
        assert sha(folder/"assembly.svg")==index["entries"]["assembly.svg"]
        assert sha(folder/"assembly.json")==index["entries"]["assembly.json"]
        assert read(folder/"assembly.json")["board"]==d["key"]
    sheet=read(folder / "schematic.json")
    check_pages(pages,sheet,pins,bom,set(pins))
    assert sha(folder/"schematic.json")==index["projection"]["mapping_sha256"]
    assert len(pages)==index["projection"]["pages"] and len(pins)==index["projection"]["terminals"]
    assert all(index["entries"][p]==sha(folder / p) for p in pages)
    assert index["board"]==d["key"]
    return dict(pages=len(pages),pins=len(pins),parts=len(bom))


def carrier():
    python("carrier_048", "--exe", EXE, "--out", BOARD, "--sweep")
    python("mcu_evidence_048", "--legacy-review", BOARD / "historical.json",
           "--cam", BOARD / "cam", "--logic", BOARD / "carrier.json",
           "--stress-dir", BOARD, "--mutate", "--out", BOARD / "independent.json")
    q = read("examples/acceptance/mcu-package.json")
    package = BOARD / "package"
    result = run(q, package)
    save(BOARD / "package.json", result)
    assert result["ok"] and result["written"] and not result["qualified"]
    receipt = read(package / "receipt.json")
    assert result["receipt_sha256"] == sha(package / "receipt.json")
    logic = read(BOARD / "carrier.json")
    assert result["board"] == logic["dft_key"]
    assert read(package / "design.json")["board"] == logic["review"]["candidate"]["board"]
    assert read(package / "design.json")["routes"] == logic["review"]["candidate"]["routes"]
    assert receipt["design_spec"] == logic["replay"]
    assert receipt["execution"] == dict(q["brief"],detail=True)
    assert read(package / "request.json") == q["brief"]
    assert read(package / "source.json")["schematic"] == logic["design"]["schematic"]
    compile_q = dict(q["brief"],stage="compile")
    del compile_q["recover"]
    assert run(compile_q)["spec"] == receipt["base_spec"]
    assert drawing(package)["pins"] == 119
    live = read(package / "design.json")
    audit = run(dict(op="fabrication_review", design=live, repair=False, fixture=live["fixture"],
                     files={p.name:p.read_bytes().decode() for p in (package / "cam").iterdir()}))
    assert audit["ok"] and audit["artifact"]["status"] == "exact"
    assert len(audit["power"]["cases"]) == len(live["physical"]["cases"]) == 3
    save(BOARD / "reimport.json", audit)
    for f, digest in receipt["entries"].items():
        assert sha(package / f) == digest
        if f.startswith("cam/"):
            assert digest == sha(BOARD / f)
    for k in ("links", "projection"):
        assert receipt[k]
    assert receipt["projection"]["open_count"] == receipt["projection"]["conflict_count"] == 0
    assert not receipt["production"] and not receipt["qualified"]


def branches():
    python("branch_048", "--exe", EXE, "--out", BRANCH)


def transfer():
    python("ddr_domain_transfer_048", "--assembly", Path(os.environ["AIEDA_039"]),
           "--baseline", Path(os.environ["AIEDA_047"]), "--exe", EXE,
           "--out", OUT / "coupon48")


def matrices():
    old.matrices()
    old.run_set(OUT, False, domains=True)
    d = OUT / "domains"
    first = read(d / "summary.json")["cases"][0]["case"]
    python("ddr_domain_guards_048", "--exe", EXE, "--request", d / first / "request.json",
           "--out", d / "declarations.json")


def gate(version="0.48.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    assert sha(EXE) == v["engine"]
    m = read(BOARD / "summary.json")
    independent = read(BOARD / "independent.json")
    key = read(BOARD / "carrier.json")["dft_key"]
    assert m["dft"] == key
    assert len(m["baseline"]) == 3 and len(m["extra"]) == 5
    assert any(not c["ok"] for c in m["extra"])
    assert independent["cam"]["status"] == "consistent"
    assert len(independent["faults"]) >= 73 and independent["unknown"]
    assert independent["inputs"]["logic"] == sha(BOARD / "carrier.json")
    assert read(BOARD / "package.json")["board"] == key
    v["mcu_carrier"] = dict(key=key, baseline=m["baseline"], stress=m["extra"],
                        faults=len(independent["faults"]), status="UNKNOWN")
    v["edits"] = {}
    for name in ("sar", "sensor", "fpga", "mcu"):
        d = BRANCH / name
        b = read(d / "summary.json")
        cold = d / "cold"
        index = read(cold / "receipt.json")
        assert b["engine"] == v["engine"] and not b["qualified"]
        assert b["cam"]["status"] == "consistent" and b["unaffected"] > 0
        assert b["updated"]["revision"] == index["revision"] == b["preview"]["revision"]
        assert b["opened"]["revision"] == index["parent"]
        assert index["schema"] == "ReviewBranch/1" and not index["qualified"]
        for f,h in index["entries"].items():
            assert sha(cold / f) == h
        drawing(cold)
        if name == "mcu":
            assert read(d / "before.json")["key"] == key
            assert len(index["power"]["cases"]) == 3
        v["edits"][name] = dict(unaffected=b["unaffected"], changed=b["changed"],
                                update_us=b["updated"]["elapsed_us"], local_us=b["updated"]["local_us"],
                                cold_s=b["cold_s"], delta=b["updated"]["delta"])
    domain = OUT / "domains"
    data = read(domain / "summary.json")
    assert data["exe"] == v["engine"] and data["baseline"] == sha(OUT / "mesh/summary.json")
    assert len(data["cases"]) == sum(r["count"] for r in data["shards"]) == 73
    for shard in data["shards"]:
        assert shard["digest"] == sha(domain/"_shards"/str(shard["index"])/"summary.json")
    joint = [r for r in data["cases"] if r["after"]["joint"]]
    assert len(joint) == data["counts"]["after_joint"]
    peak = max(joint, key=lambda x: x["connected"])
    assert peak["connected"] >= 95 and len(peak["counterexamples"]) == 3
    v["domains"] = dict(counts=data["counts"], best=peak["case"], connected=peak["connected"])
    declarations = read(domain / "declarations.json")
    assert len(declarations["errors"]) == 13 and declarations["exe_sha"] == v["engine"]
    study = read(OUT / "coupon48/summary.json")
    assert study["binary_sha"] == v["engine"] and len(study["cases"]) == 16
    assert study["baseline_sha"] == sha(Path(os.environ["AIEDA_047"]))
    assert study["assembly_sha"] == sha(Path(os.environ["AIEDA_039"]))
    v["domains"]["transfer"] = study["counts"]
    for folder in (BOARD, BRANCH, domain, OUT / "coupon48"):
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                v["files"][p.relative_to(ROOT).as_posix()] = sha(p)
    save(OUT / "validation.json", v)
    print(v["mcu_carrier"], v["edits"])


def delivery():
    old.delivery()
    branches()
    transfer()


def field():
    old.field()
    carrier()


configure(Path("build/s48"))
if __name__ == "__main__":
    actions = {f.__name__: f for f in (old.history, old.features, delivery, matrices,
                                         old.precision, old.ports, field, branches, carrier, transfer, gate)}
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_048.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        pipeline(ROOT, "0.48.0", "verify_048.py", gate)
    else:
        actions[sys.argv[1]]()
