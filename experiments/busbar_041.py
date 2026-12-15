"""Controlled conductor sensitivity. DC injected at package contacts, no PWM or ampacity claim."""
from pathlib import Path
from common_024 import read,run,EXE,sha,save,deepcopy
from envelope_036 import direct
from cam_022 import verify


def perturb(q):
    cases={}
    for tag in ["orphan","detach","bridge","overhang","corrupt_index","bypass","widen","remove_pth"]:
        m=deepcopy(q)
        b=m["board"]
        rect=next(land for p in b["parts"] for land in p.get("package",{}).get("lands",{}).values()
                  if land.get("extra_copper_um"))
        windows=rect["paste_windows_um"]
        extra=rect["extra_copper_um"]
        if tag=="orphan":extra[0][:2]=[5000,5000]
        if tag=="detach":extra[0][0]+= 1 if extra[0][0]>0 else -1
        if tag=="bridge":windows[1]=windows[0]
        if tag=="overhang":windows[0][0]+=6000
        r=next(x for x in m["routes"] if x["lines"] and x["net"] in b["rules"]["width_um"])
        if tag=="corrupt_index":r.setdefault("width_um",{})[str(len(r["lines"]))]=b["line"]
        if tag=="bypass":del b["rules"]["power"]
        if tag=="widen":r.setdefault("width_um",{})["0"]=b["rules"]["width_um"][r["net"]]+100
        if tag=="remove_pth":
            h=next(land for p in b["parts"] for land in p.get("package",{}).get("lands",{}).values()
                if land.get("pth_um"))
            del h["pth_um"]
        z=run(m,strict=False)
        assert z.get("error") or not z["ok"],tag
        cases[tag]=z.get("error") or z["open"]
    assert run(q)["ok"]
    return cases


def pi(q,h,refine):
    domain=dict(name="ConductorProbe",net="BUS",nominal_v=24.,current_a=3.,source=["JPWR.1","JPWR.2"],
        feed=["QH"+k+".5" for k in "UVW"],returns=["QL"+k+"."+i for k in "UVW" for i in "123"],
        basis="Independent 3A DC injection across bus and ground; no simultaneous switching assertion",
        per_feed_max_a=None,per_return_max_a=None)
    p=dict(q,op="rail_envelope",domains=[domain],copper_c=75,pitch_um=h,plane_refinement=refine,
            max_drop_fraction=.03,matrices=True,detail=True)
    result=run(p,strict=False)
    if "error" in result:
        assert result["error"] in ["E_HDI unresolved refined plane contact","E_HDI rail matrix export budget"]
        return dict(pitch=h,refine=refine,blocked=result["error"])
    if h==1000 and refine==4:
        retry=run(dict(p,plane_refinement=2,contact_refine_max=4))
        attempts=retry.pop("contact_retries")
        assert retry==result
        assert all(x["from"]==2 and x["to"]==4 for x in attempts)
        result["contact_retries"]=attempts
    review=direct(p,result)
    assert 0<review["rows"][0]["peak_mv"] and review["residual_a"]<1e-7
    return dict(pitch=h,refine=refine,review=review,retries=result.get('contact_retries'))


def analyze(folder,out):
    results={}
    for kind in ["nominal","back","wide","rot180"]:
        path=folder/kind
        if not (path/"result.json").is_file():continue
        v=read(path/"result.json")
        if not v["ok"]: continue
        request=read(path/"input.json")
        good=out/kind
        good.mkdir(parents=True,exist_ok=True)
        cam=run(request,good/"CAM")
        assert cam["routes"]==v["routes"] and cam["board"]==v["board"]
        report=verify(good/"CAM",v["board"],v["routes"])
        print(kind,report,flush=True)
        assert report["status"]=="consistent"
        q=dict(op="check",board=v["board"],routes=v["routes"])
        row=dict(readback=report,source=sha(path/"input.json"),manifest=sha(good/"CAM/manifest.json"))
        results[kind]=row
        if kind=="nominal":
            row["reject"]=perturb(q)
            row["probe"]=[]
            for h,r in [(1000,1),(1000,2),(1000,4),(1000,5),(1000,8),(500,2),(500,4)]:
                x=pi(q,h,r)
                row["probe"].append(x)
                print(h,r,x["review"]["rows"][0]["peak_mv"] if "review" in x else x["blocked"],flush=True)
            assert len([x for x in row["probe"] if "review" in x])>=4
    assert "nominal" in results
    save(out/"summary.json",dict(engine=sha(EXE),results=results,qualified=False,measured=False))


if __name__=="__main__":
    import sys
    assert __debug__
    analyze(Path(sys.argv[1]),Path(sys.argv[2]))
