"""Offline geometry, circuit and conductor gates. No external hardware."""
from pathlib import Path
import subprocess
import sys
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
import busbar_041
from power_041 import review
from common_024 import EXE, read, run, save, sha
from cam_022 import verify
import verify_040 as old


def configure(root):
    global ROOT, OUT, PHASE, LAYOUT, HEAVY
    ROOT=root
    OUT=root/"results"
    PHASE=OUT/"phase"
    LAYOUT=OUT/"drive"
    HEAVY=OUT/"heavy"
    old.configure(root)


def python(script,*args):
    subprocess.run([sys.executable,"-B","experiments/"+script+".py",*args],check=True)


def previous():
    # Earlier bidirectional links are checked by gate() only after a barrier.
    # Keep dependent suites together, and keep each suite's original ordering.
    count=int(os.environ.get("AIEDA_REPLAY_WORKERS", "3"))
    if not 1 <= count <= 4:
        raise ValueError("AIEDA_REPLAY_WORKERS must be 1..4")
    jobs=[(31,), (37,), (36,), (32,33,34,35), (39,), (40,), (38,)]
    tasks={i:import_module(f"verify_{i:03}") for i in range(31,41)}
    assert sorted(i for part in jobs for i in part)==list(tasks)
    assert all(m.OUT==OUT for m in tasks.values())
    OUT.mkdir(exist_ok=True,parents=True)
    def group(keys):
        rows=[]
        for k in keys:
            start=time.perf_counter()
            print("start suite",k,flush=True)
            tasks[k].suite()
            rows.append(dict(suite=k,seconds=time.perf_counter()-start))
            print("done suite",k,rows[-1]["seconds"],flush=True)
        return rows
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=count) as workers:
        results=[row for batch in workers.map(group,jobs) for row in batch]
    save(OUT/"schedule.json",dict(engine=sha(EXE),workers=count,results=results,seconds=time.perf_counter()-start))


def parts():
    python("phase_041","--exe",EXE,"--out",PHASE)
    files=[PHASE/(k+".json") for k in ("initial","search","slow_release")]
    data=json.loads(subprocess.check_output([sys.executable,"-B","experiments/phase_parts_041.py","--assembly",*files]))
    assert [x["input_sha256"] for x in data["assemblies"]]==[sha(f) for f in files]
    save(PHASE/"audit.json",data)


def tracks():
    python("power_041","examples/validation/phase_power_fixture.json",HEAVY)
    python("busbar_041",HEAVY,OUT/"strips")


def route():
    python("power_041","examples/acceptance/phase.json",LAYOUT,"--phase")


def results():
    summary={}
    for version in ("base","delay"):
        folder=LAYOUT/version
        v=read(folder/"matrix.json")
        assert v["exe_sha256"]==sha(EXE)
        assert [r["bin_um"] for r in v["cases"]]==[None,1000,5000,10000,15000,20000,25000,30000,40000,50000]
        design=read(folder/"design.json")
        key="search" if version=="base" else "slow_release"
        assert design["placement"]["board"]==read(PHASE/(key+".json"))["placement"]["board"]
        paths=[]
        for row in v["cases"]:
            dst=folder/str(row["bin_um"] or "base")
            req=read(dst/"input.json")
            vr=read(dst/"result.json")
            assert req["board"]==design["placement"]["board"]==vr["board"]
            assert set(vr["open"])==set(row["open"])
            if row["ok"]:
                assert json.loads(json.dumps(review(vr)))==row["audit"]
                results=read(dst/"check.json")
                assert results["power_paths"]["ok"] and results["geometry_drc"] and not results["open"]
            paths.append(dict(bin_um=row["bin_um"],connected=row["connected"],work=row["expanded"],
                status="routed" if row["ok"] else "failed",open=row["open"],digest=sha(dst/"result.json")))
        request=read(folder/"base/input.json")
        routed=run(request,folder/"CAM")
        assert routed["routes"]==read(folder/"base/result.json")["routes"]
        report=verify(folder/"CAM",routed["board"],routed["routes"],old.library())
        q=dict(board=routed["board"],routes=routed["routes"])
        check=run(dict(q,op="check"))
        assert check["ok"] and report["status"]=="consistent"
        # Injection between declared bus and ground contacts; no motor current model.
        probe=[busbar_041.pi(q,1000,n) for n in (4,5)]
        assert any("review" in x for x in probe)
        row=dict(parts=design["parts"],selected=design["selected"],readback=report,copper=check["power_paths"],
            injection=probe,cases=paths,success=sum(x["ok"] for x in v["cases"]),
            via=routed["via"],nets=routed["nets"],length_um=routed["length_um"])
        summary[version]=row
        print(version,row["success"],report,probe,flush=True)
    save(LAYOUT/"summary.json",dict(engine=sha(EXE),qualified=False,measured=False,designs=summary))


def suite():
    parts()
    tracks()
    route()
    results()


def independent_usb():
    # Inspect the actual routed trunk, including the isolated escape proxy.
    from section_reference import reference
    src=OUT/"briefs/5/review.json"
    design=read(src)["design"]
    geometry=design["result"]["link"]
    low,high=(design["link"][k] for k in ("min_ohm","max_ohm"))
    seen={}
    for pair in geometry["pairs"]:
        for c in pair["corners"]:
            for s in c["full_trunk"]["sections"]:
                section=s["section"]
                key=json.dumps(section,sort_keys=True)
                if key in seen:
                    assert abs(seen[key]["native"]-s["diff_ohm"])<1e-8
                    continue
                assert s["estimate"] in ("parallel","twice_isolated")
                assert (s["estimate"]=="parallel")==("gap_um" in section)
                levels=[float(reference(section,h)) for h in (2.,1.,.75)]
                seen[key]=dict(section=section,native=s["diff_ohm"],native_mesh=s["mesh_um"],
                    direct=levels,smallest_margin_ohm=min(min(levels)-low,high-max(levels)))
    assert seen
    worst=min(seen.values(),key=lambda a:a["smallest_margin_ohm"])
    state="FAIL" if worst["smallest_margin_ohm"]<0 else "UNKNOWN"
    report=dict(engine=sha(EXE),source=sha(src),routes=geometry["routes_sha256"],ohm=[low,high],
        native=geometry["status"],status=state,qualified=False,measured=False,
        scope="Independent graded grid and sparse factorization. Same finite boundaries and isolated escape proxy. No process qualification or absolute error bound.",
        step_um=[2,1,.75],sections=list(seen.values()),worst=worst)
    save(OUT/"briefs/5/crosscheck.json",report)
    return report


def gate(version="0.41.0"):
    old.gate(version)
    v=read(OUT/"validation.json")
    d=read(OUT/"briefs/12/review.json")["design"]
    a=read(PHASE/"audit.json")
    x=read(PHASE/"report.json")
    h=read(HEAVY/"summary.json")
    s=read(OUT/"strips/summary.json")
    r=read(LAYOUT/"summary.json")
    assert v["engine"]==s["engine"]==r["engine"]==sha(EXE)==h["exe_sha256"]
    assert len(a["rejected"])>=9 and len(a["assemblies"])==3 and all(len(j["rejected"])>=5 for j in a["assemblies"])
    assert len(x["rejected"])>=10 and len(x["variants"])==3
    assert len(h["negative"])>=3 and h["cases"]["nominal"]["ok"] and not h["cases"]["no-neck"]["ok"]
    assert len(s["results"])>=4 and len(s["results"]["nominal"]["reject"])==8
    assert v["public_briefs"]["12"]=="FAIL" and d["placed"] and d["routed"] and not d["ok"]
    assert d["solution"]["routes"]==read(LAYOUT/"base/base/result.json")["routes"]
    assert d["selected"]["faults"]["FAIL"] and not read(OUT/"briefs/12/record.json")["exported"]
    files=[PHASE/"report.json",PHASE/"audit.json",HEAVY/"summary.json",OUT/"strips/summary.json",LAYOUT/"summary.json"]
    for name in ["initial","slow_release","search"]:files.append(PHASE/(name+".json"))
    for name in ("base","delay"):
        case=LAYOUT/name
        files.extend([case/"design.json",case/"matrix.json",case/"base/input.json",case/"base/result.json",case/"CAM/manifest.json"])
        for row in r["designs"][name]["cases"]:
            file=case/str(row["bin_um"] or "base")/"result.json"
            assert sha(file)==row["digest"]
            files.append(file)
    for p in files:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    usb=independent_usb()
    v["files"]["results/briefs/5/crosscheck.json"]=sha(OUT/"briefs/5/crosscheck.json")
    v["independent_usb"]=dict(status=usb["status"],worst=usb["worst"])
    v["engineering"]=dict(v["public_briefs"])
    if usb["status"]=="FAIL":v["engineering"]["5"]="FAIL"
    schedule=read(OUT/"schedule.json")
    assert schedule["engine"]==sha(EXE)
    assert sorted(row["suite"] for row in schedule["results"])==list(range(31,41))
    v["files"]["results/schedule.json"]=sha(OUT/"schedule.json")
    v["phase"]={k:dict(success=row["success"],nets=row["nets"],faults=row["selected"]["faults"])
                for k,row in r["designs"].items()}
    save(OUT/"validation.json",v)
    print(v["phase"],flush=True)


configure(Path("build/s41"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,parts=parts,tracks=tracks,route=route,results=results,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_041.py all|previous|current|parts|tracks|route|results|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
