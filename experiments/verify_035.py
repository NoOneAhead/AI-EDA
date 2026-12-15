"""Reproduce fixed endpoints, analogue capture, heat meshes, and historic gates."""
from pathlib import Path
import os
import sys
import subprocess

from common_024 import EXE, enc, run, read, save, sha
import verify_034 as old
import analog_parts_035 as parts
from readback_034 import audit
from sheets_035 import sweep


def configure(root):
    global ROOT, OUT, ANALOG, LANES
    ROOT = root
    OUT = ROOT / "results"
    ANALOG = OUT / "analog"
    LANES = OUT / "perimeter"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def assembly():
    source = ANALOG / "result.json"
    d = read(source)
    assert d["status"] == "geometry_only_screen_failed" and not d["ok"]
    assert d["geometry_ok"] and not d["measured"] and not d["qualified"]
    assert not (ANALOG / "cam").exists()
    q = read("examples/acceptance/analog.json")
    brief = run(q)
    assert brief["physical"]["single_pin_rise_k"] == d["physical"]["single_pin_rise_k"]
    fab = read(ANALOG / "fab.json")
    assert not fab["ok"] and "power_or_thermal" in fab["holds"]
    assert len(fab["power"]["cases"]) == 4
    for a,b in zip(fab["power"]["cases"], d["physical"]["cases"], strict=True):
        assert a["status"]==b["status"] and abs(a["rise_k"]-b["max_rise_k"])<1e-6
    for tag in ("result","guided"):
        save(ANALOG / f"{tag}-audit.json", parts.report(ANALOG / f"{tag}.json"))
    art = audit(ANALOG / "geometry-review-only", source, True, None, ANALOG)
    save(ANALOG / "independent.json", art)
    save(ANALOG / "record.json", dict(engine=sha(EXE), brief=brief, request=sha("examples/acceptance/analog.json"),
                                      response_bytes=len(enc(brief)), request_bytes=len(enc(q)), detail_bytes=len(enc(d)),
                                      library=sha("library/analog/parts.json"), design=sha(source)))


def suite():
    env = dict(os.environ, AIEDA_EXE=str(EXE), PERIMETER_OUT=str(LANES), PERIMETER_BASE=os.environ["AIEDA_034"])
    def script(name,*args):
        subprocess.run([sys.executable,"-B", f"experiments/{name}_035.py",*args],env=env,check=True)
    script("analog","--exe", EXE, "--out", ANALOG)
    assembly()
    script("perimeter")
    sweep(ANALOG)


def gate(version="0.35.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    f = LANES / "perimeter.json"
    perimeter = read(f)
    a = read(ANALOG / "record.json")
    s = read(ANALOG / "summary.json")
    z = read(ANALOG / "result-audit.json")
    fab = read(ANALOG / "independent.json")
    h = read(ANALOG / "sweep.json")
    assert perimeter["engine"] == a["engine"] == h["engine"] == v["engine"] == sha(EXE)
    assert a["design"] == z["assembly_sha256"] == h["source"] == fab["design_sha256"] == sha(ANALOG/"result.json")
    assert a["library"] == sha("library/analog/parts.json") and a["request"] == sha("examples/acceptance/analog.json")
    assert not z["reported_ok"] and len(z["rejected"]) >= 34
    assert s["geometry"] and s["baseline"] == "partial" and len(s["power"]) == 12
    assert fab["circuits"]["net_count"] == 13 and len(fab["access"]["dedicated"]) == 3
    assert len(fab["negative"]) == 31 and len(fab["comparison"]["accepted_mutations"]) == 15
    assert perimeter["baseline"] == sha(os.environ["AIEDA_034"])
    fixed, other = perimeter["fixed"], perimeter["transfer"]
    assert len(fixed["cases"])==11 and fixed["new"]["ok"]==11 and fixed["new"]["connected"]==345
    assert len(other["cases"]) == 19 and other["new"]["ok"] >= other["old"]["ok"]
    assert other["new"]["connected"] >= other["old"]["connected"]
    assert all(x["legacy_reproduced"] for x in fixed["cases"]+other["cases"])
    for case, prior in zip(fixed["cases"], read(OUT / "endpoints.json")["cases"],strict=True):
        assert case["sha256"]==prior["sha256"] and case["id"]==prior["id"]
        for key in ("expanded","length_um","via","open","connected"):
            assert case["new"][key]==prior["endpoints"][key]
        if case["old"]["ok"]:
            assert case["same_routes"]
        else:
            assert case["readback"]["misplaced_rejected"] and case["caps"]
    cases = h["cases"]
    assert {(x["case"],x["model"],x["pitch_um"]) for x in cases}=={
        (i,m,p) for i in range(4) for m in ("land","slices") for p in (125,250,500,1000)}
    assert len(cases)==32 and sum("scipy" in x for x in cases)==4
    assert sum("cam_edges" in x for x in cases)==2
    v["thermal_edges"]=[x["cam_edges"] for x in cases if "cam_edges" in x]
    assert all(x["different"]==0 and x["count"]>0 for x in v["thermal_edges"])
    v["analog"]=dict(status=s["status"], coverage=fab["access"]["dedicated"], injections=len(fab["negative"]),
                     components=fab["components"], bytes=a["response_bytes"], terminals=fab["terminals"])
    v["perimeter"]={k:{j:perimeter[k][j] for j in ("old","new")} for k in ("fixed","transfer")}
    paths = [f]+[ANALOG / name for name in ("summary.json","record.json","result.json","guided.json",
             "result-audit.json","guided-audit.json","fab.json","independent.json","geometry-review-only/manifest.json","sweep.json")]
    for p in paths:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    save(OUT / "validation.json",v)
    print(v["perimeter"],v["analog"],v["thermal_edges"])


configure(Path("build/s35"))
if __name__ == "__main__":
    actions = dict(previous=previous,current=suite,assembly=assembly,gate=gate)
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python experiments/verify_035.py all|previous|current|assembly|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
