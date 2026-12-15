"""Controller composition, independent geometry, terminal, SI and negative checks."""
from pathlib import Path
import subprocess
import sys
import json

from common_024 import EXE, read, run, save, sha, deepcopy
import verify_039 as old
from cam_022 import verify


def configure(root):
    global ROOT, OUT, ETHER, MIX
    ROOT=root
    OUT=root/"results"
    ETHER=OUT/"ether"
    MIX=OUT/"mixed"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def devices():
    old.python("component_holes_040",OUT/"barrel")
    old.python("ether_040","--out",ETHER)
    files=[ETHER/(n+".json") for n in read(ETHER/"report.json")["placements"]]
    v=json.loads(subprocess.check_output([sys.executable,"-B","experiments/ether_parts_040.py","--assembly",*files]))
    assert [sha(f) for f in files]==[a["input_sha256"] for a in v["assemblies"]]
    save(ETHER/"audit.json",v)


def routes():
    old.python("groups_040","--out",OUT/"groups")
    old.python("mixed_040","--out",MIX)


def library():
    return read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")


def readback():
    results={}
    for name,row in read(MIX/"summary.json")["cases"].items():
        case=MIX/name
        placed=read(ETHER/(name+".json"))["placement"]["board"]
        assert read(case/"placement.json")["board"]==placed
        for kind,props in row["policies"].items():
            path=case/kind
            v=read(path/"result.json")
            assert "error" not in v
            if props["ok"]:
                report=verify(path/"CAM",v["board"],v["routes"],library())
                assert report["nets"]==v["nets"] and report["balls"]==216
                results[name+"/"+kind]=dict(report,manifest=sha(path/"CAM/manifest.json"))
            else:
                assert not (path/"CAM").exists()
    save(MIX/"readback.json",dict(engine=sha(EXE),results=results,qualified=False))


def screening():
    public=read(OUT/"briefs/15/review.json")
    d=public["design"]
    assert d["routed"] and not d["ok"] and not d["qualified"]
    first=d["solution"]
    assert d["route_request"]["board"]==d["placement"]["board"]==first["board"]
    checks=[]
    base=d["candidate"]
    assert first["routes"]==base["routes"]
    assert run(base)==d["audit"]
    assert public["copper"]==d["selected"]
    assert d["selected"]==min(d["stacks"],key=lambda x:(not x["ok"],x["max_violation_fraction"]))|dict(
        connected=first["connected"],expanded=first["expanded"])
    limits={"DP":90,"TX_P":100,"RX_P":100}
    for pair in d["audit"]["link"]["pairs"]:
        z=limits[pair["nets"][0]]
        assert len(pair["corners"])==3
        for corner in pair["corners"]:
            trunk=corner["full_trunk"]
            sections=trunk["sections"]
            lo,hi=min(x["diff_ohm"] for x in sections),max(x["diff_ohm"] for x in sections)
            assert trunk["diff_range_ohm"]==[lo,hi]
            assert (lo>=.9*z and hi<=1.1*z)==("trunk_ohm" not in trunk["failures"])
            checks.append(dict(net=pair["nets"][0],corner=corner["index"],bounds=[lo,hi],
                max_residual=max(x["field_residual_inf"] for x in sections),count=len(sections)))
    rejections={}
    for key in ["missing","negative_rail","relaxed","empty","no_endpoint"]:
        v=deepcopy(base)
        ranges=v["link"]["pair_ohm"]
        if key=="missing":del ranges["DP"]
        if key=="negative_rail":ranges["DM"]=ranges.pop("DP")
        if key=="relaxed":ranges["TX_P"][1]=150.
        if key=="empty":v["link"]["corners"]=[]
        if key=="no_endpoint":v["routes"]=v["routes"][1:]
        bad=run(v,strict=False)
        assert bad.get("error") or not bad["ok"],key
        rejections[key]=bad.get("error") or bad.get("open")
    assert run(base)==d["audit"]
    save(ETHER/"screen.json",dict(engine=sha(EXE),source=sha(OUT/"briefs/15/review.json"),
        independent_extrema=checks,negative=rejections,stacks=d["stacks"],selected=d["selected"],
        holds=d["holds"],measured=False,qualified=False))


def suite():
    devices()
    routes()
    readback()


def gate(version="0.40.0"):
    old.gate(version)
    screening()
    v=read(OUT/"validation.json")
    assert v["public_briefs"]["15"]=="FAIL" and not read(OUT/"briefs/15/record.json")["exported"]
    barrels=read(OUT/"barrel/summary.json")
    groups=read(OUT/"groups/summary.json")
    results=read(MIX/"summary.json")
    audit=read(ETHER/"audit.json")
    replay=read(MIX/"readback.json")
    assert sha(EXE)==barrels["engine"]==replay["engine"]==results["exe_sha256"]==v["engine"]
    assert len(groups["samples"])==4 and len(groups["failures"])==8
    assert len(audit["assemblies"])==6 and len(audit["rejected"])>=11
    assert all(len(x["rejected"])>=9 for x in audit["assemblies"])
    assert len(barrels["rejected"])>=17 and barrels["readback"]["holes"]==12
    assert results["union"]==6 and sum(results["counts"].values())==len(replay["results"])
    files=[ETHER/"audit.json",ETHER/"report.json",ETHER/"screen.json",MIX/"summary.json",MIX/"readback.json",
           OUT/"barrel/summary.json",OUT/"barrel/CAM/manifest.json",OUT/"groups/summary.json"]
    for name in results["cases"]:
        files.append(ETHER/(name+".json"))
        for policy in results["cases"][name]["policies"]:
            files.append(MIX/name/policy/"result.json")
            if name+"/"+policy in replay["results"]:
                files.append(MIX/name/policy/"CAM/manifest.json")
    for p in files:v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    v.update(ether=dict(routing=results["counts"],union=results["union"],cam=len(replay["results"]),
                 barrel_rejections=len(barrels["rejected"]),selected=read(ETHER/"screen.json")["selected"]))
    save(OUT/"validation.json",v)
    print(v["ether"],flush=True)


configure(Path("build/s40"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,devices=devices,routes=routes,readback=readback,screen=screening,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_040.py all|previous|current|devices|routes|readback|screen|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
