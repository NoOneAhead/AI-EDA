"""Independent centreline path and multi-plane resistor checks on generated coupons."""
from collections import defaultdict
from math import dist, sqrt
from pathlib import Path
import heapq
import sys
from cam_022 import trans
from common_024 import EXE, deepcopy, read, run, save, sha
from envelope_036 import direct

def shortest(b,r):
    # Independent explicit segment endpoints. Intentionally reject fixtures
    # requiring planar crossings or mid-segment contacts in this oracle.
    net=r["net"]
    pads=[]
    for p in b["parts"]:
        for name,_,_,offset,_ in p["package"]["sites"]:
            if p["bind"].get(name)==net:
                pads.append((trans(p,*offset), len(b["copper"]) if p.get("bottom") else 1))
    assert len(pads)==2
    graph=defaultdict(list)
    def edge(x,y,w):
        graph[x].append((y,w))
        graph[y].append((x,w))
    for x,y,l in r["lines"]:
        edge((tuple(x),l),(tuple(y),l),dist(x,y))
    total=0.
    for hole in r["vias"]:
        xy=tuple(hole["at"])
        for l in range(hole["first"],hole["last"]):
            dz=b["dielectric"][l-1]+sum(b["copper"][l-1:l+1])/2
            edge((xy,l),(xy,l+1),dz)
            total+=dz
    source,target=pads
    queue=[(0.,source)]
    seen=set()
    parents={}
    best={source:0.}
    while queue:
        w,x=heapq.heappop(queue)
        if x in seen:
            continue
        seen.add(x)
        for y,d in graph[x]:
            if w+d<best.get(y,float("inf")):
                best[y]=w+d
                parents[y]=(x,d)
                heapq.heappush(queue,(w+d,y))
    assert set(graph)==seen
    assert sum(map(len,graph.values()))==2*(len(graph)-1)
    lengths=defaultdict(float)
    hops=[]
    while target!=source:
        prev,d=parents[target]
        if prev[1]!=target[1]:
            hops.append((min(prev[1],target[1])-1,d))
        else:
            lengths[target[1]]+=d
        target=prev
    return lengths,hops,total-sum(d for _,d in hops)

def audit(q,v):
    fields={(f["index"],f["layer"]):f["result"] for f in v["field"]}
    b=q["board"]
    rows={}
    for item in v["members"]:
        r=next(r for r in q["routes"] if r["net"]==item["net"])
        lengths,hops,stub=shortest(b,r)
        assert set(lengths)==set(map(int,item["layer_um"]))
        for l,d in lengths.items():
            assert abs(d-item["layer_um"][str(l)])<1e-7
        wall=sum(d for _,d in hops)
        assert abs(wall-item["travelled_via_um"])<1e-7 and abs(stub-item["stub_um"])<1e-7
        assert abs(sum(lengths.values())+wall-item["length_um"])<1e-7
        errors=[]
        for i,c in enumerate(q["link"]["corners"]):
            time=0.
            for l,d in lengths.items():
                f=fields[i,l]
                assert abs(sqrt(f["l_h_m"]/f["c_f_m"])-f["z_ohm"])<1e-6
                time+=sqrt(f["l_h_m"]*f["c_f_m"])*d*1e6
            for j,d in hops:
                time+=(d+(c["dielectric_scale"]-1)*b["dielectric"][j])*sqrt(c["er"])*1e6/299792458
            errors.append(abs(time-item["corners"][i]["data_ps"]))
        assert max(errors)<1e-6
        rows[item["net"]]=dict(wall_um=wall,stub_um=stub,error_ps=max(errors))
    return rows

def make(d):
    corners=[dict(er=e,dielectric_scale=s,etch_um=a) for e,s,a in [(4.1,1,0),(4.25,.96,-1),(3.95,1.04,1)]]
    return dict(op="bus_audit",board=d["board"],routes=d["routes"],
        link=dict(basis="Uncalibrated screening. Three correlated corners only.",corners=corners,
        min_ohm=90,max_ohm=110,max_delay_ps=300,max_skew_ps=25,full_trunk=True),detail=True,
        single_ohm=[45,55],lanes=[dict(data=[f"DQ{i}" for i in range(4)],strobe="DQS0",max_delta_ps=25)])

def planes(d):
    q=dict(op="rail_envelope",board=d["board"],routes=d["routes"],detail=True,matrices=True,
           copper_c=60,pitch_um=1000,plane_refinement=4,max_drop_fraction=.03,
           domains=[dict(name="Memory",net="VDDR",nominal_v=1.35,current_a=.1,source=["JPWR.1","JPWR.2"],
                         feed=["U2.A1"],returns=["U2.A9"],basis="100mA sensitivity only",
                         per_return_max_a=None,per_feed_max_a=None)])
    results={}
    for label,remove in [("all",None),("top","7"),("bottom","2")]:
        x=deepcopy(q)
        if remove:
            assert x["board"]["planes"].pop(remove)=="GND"
        if remove=="2":
            x["board"]["coupled"][0]["reference"]=7
        v=run(x)
        results[label]=direct(x,v)
    peak=lambda label:results[label]["rows"][0]["peak_mv"]
    assert peak("all")<=min(peak("top"),peak("bottom"))+1e-6
    return results

def suite(coupons,out):
    results={}
    for stack in ("initial","dual_ground","symmetric"):
        route=read(coupons/f"lane-{stack}.json")
        d=run(route)
        assert d["ok"] and d["connected"]==d["nets"]
        q=make(d)
        v=run(q)
        assert v["status"] in ("screen_failed","conditional_only") and not v["qualified"]
        result={k:v[k] for k in ("status","board","routes_sha256","max_delta_ps","single_ohm","differential","risks")}
        result["independent"]=audit(q,v)
        save(out/stack/"request.json",q)
        save(out/stack/"evidence.json",v)
        if stack=="dual_ground":
            result["pi"]=planes(d)
        if stack=="symmetric":
            rejected={}
            for k in ("data","strobe","open","units","precision","unknown","limits"):
                x=deepcopy(q)
                if k=="data":x["lanes"][0]["data"].append("DQ2")
                if k=="strobe":x["lanes"][0]["strobe"]="DQ0"
                if k=="open":x["routes"]=[r for r in x["routes"] if r["net"]!="DQ0"]
                if k=="units":x["single_ohm"]=[55,45]
                if k=="precision":x["link"]["full_trunk"]=False
                if k=="unknown":x["fake"]=True
                if k=="limits":x["lanes"][0]["max_delta_ps"]=0.
                ans=run(x,strict=False)
                assert "error" in ans or ans["ok"] is False,(k,ans)
                rejected[k]=ans.get("error") or ans["status"]
            result["negative"]=rejected
        results[stack]=result
        print(stack,result["status"],result["single_ohm"],result["max_delta_ps"],flush=True)
    save(out/"summary.json",dict(engine=sha(EXE),stacks=results,qualified=False,measured=False))

if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:
        raise SystemExit("python -B experiments/flight_039.py <ddr coupon dir> <output>")
    suite(*map(Path,sys.argv[1:]))
