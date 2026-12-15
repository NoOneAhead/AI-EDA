"""Integration around one shipping executable. No hidden input is accessed."""
from pathlib import Path
import subprocess
import sys
from common_024 import read,run,save,sha,EXE
import verify_038 as old
import flight_039 as flight
from cam_022 import verify


def configure(root):
    global ROOT, OUT, DDR
    ROOT=root
    OUT=root/"results"
    DDR=OUT/"memory"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def python(script,*args):
    subprocess.run([sys.executable,"-B","experiments/"+script+".py",*args],check=True)


def components():
    python("ddr_039","--exe",EXE,"--out",DDR,"--variants")
    for kind in ("direct","buffered"):
        for suffix in ("base","precision"):
            k=kind+"-"+suffix
            python("ddr_parts_039","--stencil","--assembly",DDR/(k+".json"),"--out",DDR/(k+"-audit.json"))


def routes():
    python("bus_039","--out",OUT/"sync")
    flight.suite(DDR,OUT/"flight")


def search():
    base=read("examples/acceptance/ddr.json")
    q=dict(op="ddr_explore",design=dict(base,coupon="bus",stack="dual_ground"),
           link=flight.make({"board":{},"routes":[]})["link"],board_limit=1500000,attempts=32,detail=True)
    search={}
    for label,options in [
        ("lane",dict(design=dict(base,coupon="lane",stack="dual_ground"),attempts=2)),
        ("bus",{}),("diverse",dict(diverse=True,attempts=48)),
        ("power",dict(design=dict(base,coupon="power",stack="dual_ground"),attempts=12))]:
        request=dict(q,**options)
        path=OUT/"search"/label
        save(path/"request.json",request)
        result=run(request)
        save(path/"result.json",result)
        log=result["history"]
        assert sum(x.get("expanded",0) for x in log)==result["expanded"]
        assert 0<len(log)==result["tried"]<=request["attempts"] and not result["qualified"]
        assert all(x.get("expanded",0)<=request["board_limit"] for x in log)
        best=result["best"]
        assert best["summary"] in log and best["summary"]["ok"]==result["ok"]
        design=run(best["source"])
        route=best["request"]
        assert route["board"]==design["request"]["board"]
        sol=best["solution"]
        check=run(dict(op="check",board=route["board"],routes=sol["routes"]))
        assert check["ok"]==sol["ok"] and set(check["open"])==set(sol["open"])
        row={k:result[k] for k in ["status","tried","expanded","ok"]}
        row.update(selected=best["summary"],max_connected=max(x.get("connected",0) for x in log))
        if sol["ok"]:
            a=best["audit"]
            row.update(independent=flight.audit(dict(route,link=request["link"],routes=sol["routes"]),a),
                       differential=a["differential"],single_ohm=a["single_ohm"])
            if result["ok"]:
                assert a["ok"] and not a["failed_signals"]
                cam=run(route,path/"CAM")
                assert cam["routes"]==sol["routes"]
                row["readback"]=verify(path/"CAM",cam["board"],cam["routes"])
                assert row["readback"]["status"]=="consistent"
        print(label,row["status"],row["tried"],row["max_connected"],flush=True)
        search[label]=row
    failures={}
    for key,value in dict(attempts=0,board_limit=0,link=dict(q["link"],min_ohm=80),
            design=dict(base,coupon="bus_geometry"),extra=True).items():
        answer=run({**q,key:value},strict=False)
        assert "error" in answer
        failures[key]=answer["error"]
    save(OUT/"search/summary.json",dict(engine=sha(EXE),qualified=False,cases=search,negative=failures))


def suite():
    components()
    routes()
    search()


def gate(version="0.39.0"):
    old.gate(version)
    v=read(OUT/"validation.json")
    summary=read(DDR/"summary.json")
    f=read(OUT/"flight/summary.json")
    s=read(OUT/"search/summary.json")
    t=read(OUT/"sync/summary.json")
    assert v["engine"]==sha(EXE)==s["engine"]==t["exe_sha256"]==f["engine"]
    assert len(summary["cases"])==4 and len(summary["coupons"])==12 and len(summary["rejections"])>=14
    assert len(summary["variants"])==8
    assert v["public_briefs"]["11"]=="FAIL" and not read(OUT/"briefs/11/record.json")["exported"]
    assert len(t["cases"])==9 and len(t["rejections"])==12
    assert len(f["stacks"])==3 and len(f["stacks"]["symmetric"]["negative"])==7
    assert f["stacks"]["initial"]["status"]=="screen_failed"
    assert s["cases"]["lane"]["ok"] and len(s["negative"])==5
    files=[DDR/"summary.json",OUT/"flight/summary.json",OUT/"sync/summary.json",OUT/"search/summary.json",
           DDR/"route-result.json",DDR/"route-check.json"]
    for name in summary["cases"]:
        p=DDR/(name+"-audit.json")
        a=read(p)
        assert len(a["rejects"])>=24 and a["balls"]==420 and not a["qualified"]
        files.extend([DDR/(name+".json"),p])
    for key,row in s["cases"].items():
        path=OUT/"search"/key
        files.extend([path/"request.json",path/"result.json"])
        if row["ok"]:
            assert row["readback"]["status"]=="consistent"
            files.append(path/"CAM/manifest.json")
    for p in files:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    v.update(memory=dict(variants=[r["connected"] for r in summary["variants"]],synthetic=t["totals"],
                         search={k:(r["status"],r["tried"],r["max_connected"]) for k,r in s["cases"].items()}))
    save(OUT/"validation.json",v)
    print(v["memory"],flush=True)


configure(Path("build/s39"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,components=components,routes=routes,search=search,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_039.py all|previous|current|components|routes|search|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
