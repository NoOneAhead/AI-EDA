"""Geometry, drill, PDN and transaction checks for component-owned barrels."""
from pathlib import Path
import sys
from common_024 import deepcopy, read, run, save, sha, EXE
from envelope_036 import direct


def fixture():
    hole=dict(rect=False,mask=[1490]*2,size=[1390]*2,paste=[0,0],
              paste_offsets=[],pth_um=[930,890,20])
    pad=dict(rect=True,mask=[2700]*2,size=[2600]*2,paste=[1000]*2,
             paste_offsets=[[x,y] for x in (-600,600) for y in (-600,600)],
             vip_um=[[x,y,340,300,500] for x in (-1000,0,1000) for y in (-1000,0,1000)])
    def package(id,at,earth,rot,bottom):
        return dict(id=id,at=at,rot=rot,bottom=bottom,mpn="SYNTHETIC",
            bind={"1":"V","2":"G"},package=dict(
                kind="fixture",source={"synthetic":True},body=[9500,4000],height=1200,
                tolerance=50,court=200,
                sites=[["1","P","source" if id=="J" else "power",[-2600,0],"power"],["2","N","source" if id=="J" else "ground",[2600,0],"return"]],
                lands=dict(power=deepcopy(hole),**{"return":deepcopy(earth)})))
    board=dict(size=[34000,24000],process="ML",line=110,gap=104,grid=100,
               copper=[18]*4,dielectric=[180,1100,180],
               ground="G",planes={"2":"G","3":"V"},budget=30000,
               through_um=[254,214,460],min_finished_um=200,
               parts=[package("J",[8200,12000],hole,0,False),package("U",[25000,12000],pad,90,True)])
    return dict(op="check",board=board,routes=[dict(net=k) for k in ("V","G")])


def test(out):
    original=fixture()
    cold=run(original)
    assert cold["ok"] and not cold["qualified"]
    domain=dict(name="Port",net="V",nominal_v=3.3,current_a=.1,source=["J.1","J.2"],feed=["U.1"],
        returns=["U.2"],basis="Geometry sensitivity probe",per_feed_max_a=None,per_return_max_a=None)
    q=dict(original,op="rail_envelope",domains=[domain],copper_c=40,pitch_um=500,plane_refinement=4,
           max_drop_fraction=.03,matrices=True,detail=True)
    v=run(q)
    solve=direct(q,v)
    assert solve["rows"][0]["peak_mv"]>0
    one=deepcopy(q)
    one["board"]["parts"][1]["package"]["lands"]["return"]["vip_um"]=[[0,0,340,300,500]]
    reduced=direct(one,run(one))
    assert reduced["rows"][0]["peak_mv"]>solve["rows"][0]["peak_mv"]
    reasons={}
    for case in ["lost","plating","tool","ring","nonround","paste","vip_clearance","vip_collision",
                 "thermal_pad","extra_drill","wrong_face","cut","missing","lost_mask"]:
        m=deepcopy(original)
        b=m["board"]
        u=b["parts"][1]["package"]
        lead=u["lands"]["power"]
        ep=u["lands"]["return"]
        if case=="lost":
            del lead["pth_um"]
            lead["paste"]=[600,600]
        if case=="plating":lead["pth_um"][2]+=1
        if case=="tool":lead["pth_um"][0]=20000
        if case=="ring":lead["pth_um"]=[1370,1330,20]
        if case=="nonround":lead["rect"]=True
        if case=="paste":lead.update(paste=[600,600],paste_offsets=[[0,0]])
        if case=="vip_clearance":ep["vip_um"][0][0]=-1100
        if case=="vip_collision":ep["vip_um"][0][1]=0
        if case=="thermal_pad":ep["vip_um"]=[]
        if case=="extra_drill":b["npth"]=[[[8200-2600,12000],500]]
        if case=="wrong_face":u["route_exclusion_um"]=[[-3000,-600,-2200,600]]
        if case=="cut":b["parts"][0]["at"]=[1200,12000]
        if case=="missing":m["routes"]=m["routes"][:1]
        if case=="lost_mask":lead["mask"]=[1200,1200]
        z=run(m,strict=False)
        assert "error" in z or not z["ok"],(case,z)
        reasons[case]=z.get("error") or z["open"]
    assert cold==run(original)
    from cam_022 import verify
    out.mkdir(parents=True,exist_ok=True)
    folder=out/"CAM"
    v=run(dict(op="solve",board=original["board"],detail=True),folder)
    assert v["ok"] and not any(x["vias"] for x in v["routes"])
    accepted=verify(folder,v["board"],v["routes"])
    assert accepted["status"]=="consistent" and accepted["holes"]==12
    for name in ["lost_drill","finish","identity"]:
        manifest=folder/"manifest.json"
        orig=manifest.read_bytes()
        file=next(folder.glob("PTH*.drl")) if name=="lost_drill" else folder/"process.json"
        before=file.read_bytes()
        try:
            if name=="lost_drill":
                rows=before.splitlines(keepends=True)
                rows.remove(next(x for x in rows if x.startswith(b"X")))
                file.write_bytes(b"".join(rows))
            else:
                info=read(file)
                barrel=info["drill_table"][0]
                if name=="finish":barrel["assembly"]="open"
                else:barrel["component_terminal"]="Z.0"
                save(file,info)
            save(manifest,dict(read(manifest),**{file.name:sha(file)}))
            try:
                verify(folder,v["board"],v["routes"])
            except ValueError as exc:
                assert str(exc) in ("drill/span mismatch","hole finish","component drill declaration")
                reasons[name]=str(exc)
            else:
                raise AssertionError(name)
        finally:
            file.write_bytes(before)
            manifest.write_bytes(orig)
    assert accepted==verify(folder,v["board"],v["routes"])
    report=dict(readback=accepted,engine=sha(EXE),rejected=reasons,via_array=solve,single=reduced,measured=False,qualified=False)
    save(out/"check.json",original)
    save(out/"summary.json",report)
    print(report)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=2:
        raise SystemExit("python -B experiments/component_holes_040.py <out>")
    test(Path(sys.argv[1]))
