"""Single-engine cold replay for the 8-layer BGA portfolio and historic regressions."""
import os
from pathlib import Path
import subprocess
import sys

from common_024 import EXE, run, read, save, sha, enc, deepcopy
from cam_022 import verify
from bga_parts_036 import report
from envelope_036 import review
from perimeter_035 import variants
import verify_035 as old

BOOK=Path("library/bga/parts.json")
ORACLE=Path("knowledge/data22/oracle-STM32F413ZHJ6.json")
REQUEST=Path("examples/acceptance/bga.json")


def configure(root):
    global ROOT,OUT,BGA,COUPON
    ROOT=root
    OUT=ROOT/"results"
    BGA=OUT/"controller"
    COUPON=OUT/"arrays"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def check_portfolio(p, policy):
    trials=p["trials"]
    assert sum(row["spent"] for row in trials)==p["spent"]==policy["total_limit"]-p["remaining"]
    assert len(trials)==p["attempts"] and len(trials)+p["skipped"]==len(policy["strategies"])
    for row in trials:
        assert row["spent"]<=row["limit"]<=policy["trial_limit"]
        assert set(row["lost"])==set(row["open"])-set(trials[0]["open"])
        assert set(row["gained"])==set(trials[0]["open"])-set(row["open"])
    def score(row):
        risk=row["risk"]
        cost=[row["vias"],row["length_um"]]
        return [len(row["critical_open"]),len(row["open"]),len(row["missing"])]+(
            risk+cost if policy.get("prefer_return") else cost+risk)
    ranks=[score(row) for row in trials]
    frontier=[i for i,a in enumerate(ranks) if not any(
        a!=b and all(j<=k for j,k in zip(b,a,strict=True)) for b in ranks)]
    assert frontier==p["pareto"] and p["selected"]==ranks.index(min(ranks))


def compare():
    base=read(BGA/"result.json")
    policy=dict(strategies=["current","channel","inner_channel"],total_limit=4500000,trial_limit=1500000,prefer_return=True)
    spec=read(REQUEST)
    z=run(dict(spec,portfolio=policy,detail=True))
    save(BGA/"selected.json",z)
    costs=z["portfolio"]
    check_portfolio(costs,policy)
    assert z["ok"] and z["acceptance"]=="unknown" and z["geometry_ok"] and not z["qualified"]
    for key in ("schematic","request","mux","power_domains","recommended_conditions"):
        assert z[key]==base[key]
    for case in (base,z):
        assert case["solution"]["board"]["rules"]==base["placement"]["board"]["rules"]
        assert case["solution"]["board"]["parts"]==base["solution"]["board"]["parts"]
    before=costs["trials"][0]
    chosen=costs["trials"][costs["selected"]]
    assert before["length_um"]==base["length_um"] and before["risk"]==base["solution"]["return_risk"]
    assert chosen["length_um"]==z["length_um"] and chosen["risk"]==z["solution"]["return_risk"]
    assert chosen["length_um"]<before["length_um"] and chosen["risk"][0]<before["risk"][0]
    solution=z["solution"]
    cold=dict(board=solution["board"],routes=solution["routes"])
    assert run(dict(cold,op="check"))["ok"]
    art=BGA/"selected-cam"
    result=run(dict(cold,op="power_access"),art)
    assert result["ok"] and not result["added"] and result["key"]==z["key"]
    lib=read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    cam=verify(art,solution["board"],solution["routes"],lib)
    save(BGA/"selected-audit.json",report(BOOK,ORACLE,BGA/"selected.json"))
    # Independently call the portfolio on the original placed board.
    q=dict(op="route_portfolio",board=base["placement"]["board"],policy=dict(policy,access=True))
    full=run(dict(q,detail=True))
    brief=run(q)
    assert full["routes"]==cold["routes"] and full["board"]==cold["board"]
    assert brief["revision"]==full["revision"]==chosen["digest"] and brief["expanded"]==costs["spent"]
    assert "routes" not in brief and len(enc(brief))<2048
    blocked={}
    for key,value in [("critical",["absent"]),("strategies",["legacy","legacy"]),("total_limit",0),("trial_limit",0),("bad",True)]:
        fail=run(dict(q,policy={**policy,key:value}),strict=False)
        assert "error" in fail
        blocked[key]=fail["error"]
    tiny=dict(policy,total_limit=20,trial_limit=20)
    cut=run(dict(q,policy=tiny,detail=True))
    assert not cut["ok"] and cut["expanded"]<=20
    check_portfolio(cut["portfolio"],tiny)
    priority=deepcopy(q)
    priority["board"]["rules"]["priority"]={"GND":1}
    reject=run(priority,strict=False)
    assert "explicit priorities" in reject["error"]
    blocked["priority"]=reject["error"]
    # Real regression from the 0.35 independent permutation set.
    test=next(obj for tag,obj in variants() if tag=="permutation-9-229")
    trace=dict(strategies=["current","legacy"],critical=["IO11"],total_limit=3400000,trial_limit=1700000)
    retry=run(dict(op="route_portfolio",board=test["board"],policy=trace,detail=True))
    check_portfolio(retry["portfolio"],trace)
    assert "IO11" in retry["portfolio"]["trials"][0]["open"] and "IO11" not in retry["open"]
    assert not retry["ok"] and retry["portfolio"]["strategy"]=="legacy"
    save(BGA/"comparison.json",dict(engine=sha(EXE),request=sha(REQUEST),source=sha(BGA/"result.json"),
        selected=sha(BGA/"selected.json"),policy=policy,score=costs,cam=cam,denied=blocked,cut=cut["portfolio"],
        critical=retry["portfolio"],brief_bytes=len(enc(brief)),trial_input_bytes=len(enc(q)),qualified=False))


def route():
    env=dict(os.environ,AIEDA_EXE=str(EXE),ROUTE36_OUT=str(COUPON),ROUTE36_REQUESTS="")
    subprocess.run([sys.executable,"-B","experiments/bga_036.py","--exe",EXE,"--out",BGA],check=True,env=env)
    for name in ("result","back"):
        save(BGA/(name+"-audit.json"),report(BOOK,ORACLE,BGA/(name+".json")))
    compare()
    subprocess.run([sys.executable,"-B","experiments/coupon_036.py"],env=env,check=True)


def electrical():
    review(BGA/"result.json",BGA/"dc.json")
    review(BGA/"selected.json",BGA/"selected-dc.json",False)
    d=read(BGA/"selected.json")
    # Re-evaluate after all probe and copper edits using the original conditions.
    r=run(dict(op="fabrication_review",design=d))
    dc=read(BGA/"selected-dc.json")["normal"]["reply"]
    assert r["power"]["status"]==dc["status"] and abs(r["power"]["max_rise_k"]-dc["max_rise_k"])<1e-6
    assert r["ok"]==dc["ok"] and not r["production"]
    save(BGA/"fabrication.json",r)
    del d["recommended_conditions"]
    assert "missing power conditions" in run(dict(op="fabrication_review",design=d),strict=False)["error"]


def suite():
    route()
    electrical()


def gate(version="0.36.0"):
    old.gate(version)
    early=Path("experiments/fixtures/bga-early-036.json")
    probe=read(early)
    assert not probe.get("routes")
    policy=dict(strategies=["current","channel","inner_channel"],total_limit=4500000,trial_limit=1500000)
    candidates=run(dict(op="route_portfolio",board=probe["board"],policy=policy,detail=True))
    check_portfolio(candidates["portfolio"],policy)
    first=candidates["portfolio"]["trials"][0]
    direct=run(probe)
    assert direct["open"]==first["open"]==["V33"] and first["spent"]==direct["expanded"]
    assert candidates["ok"] and run(dict(op="check",board=candidates["board"],routes=candidates["routes"]))["ok"]
    save(BGA/"early.json",dict(source=sha(early),engine=sha(EXE),policy=policy,portfolio=candidates["portfolio"],
        scope="Rejected development layout for route regression only. No electrical approval."))
    v=read(OUT/"validation.json")
    c=read(BGA/"comparison.json")
    e=read(BGA/"evidence.json")
    a=read(COUPON/"summary.json")
    assert v["engine"]==c["engine"]==a["engine"]==sha(EXE)
    assert a["mcu"]==sha(BOOK) and c["request"]==sha(REQUEST)
    assert c["source"]==sha(BGA/"result.json") and c["selected"]==sha(BGA/"selected.json")
    assert len(c["denied"])>=6 and e["negative_checks"]>=14
    assert e["status"]=="geometry_review_only" and e["bottom"]["connected"]<e["connections"]
    assert len(a["coupon"])==10 and len(a["guards"]["interrupted"])==3
    assert len([x for x in a["coupon"][:5] if x.get("readback")])==5
    arrays={}
    for i,name in enumerate(["nominal","stress"]):
        group=a["coupon"][i*5:i*5+5]
        chosen=[x["policies"][x["selected"]] for x in group]
        arrays[name]=dict(connected=sum(x["connected"] for x in chosen),nets=sum(x["nets"] for x in chosen),
            boards=sum(not x["open"] for x in chosen),expanded=sum(x["total_expanded"] for x in group),
            gained=sum(len(x["newly_closed"]) for x in chosen),lost=sum(len(x["newly_open"]) for x in chosen))
    for name in ("back","result","selected"):
        p=BGA/(name+".json")
        audit=read(BGA/(name+"-audit.json"))
        assert audit["assembly_sha256"]==sha(p) and audit["balls"]==144
        if name!="back":
            assert len(audit["rejected"])>=35 and not audit["qualified"]
    for name in ("dc","selected-dc"):
        d=read(BGA/(name+".json"))
        assert d["source"]==c["source" if name=="dc" else "selected"] and d["engine"]==sha(EXE)
        assert d["normal"]["reply"]["converged"] and not d["qualified"]
        if name=="dc":
            assert len(d["faults"])==9 and len(d["cases"])==6
            assert sum("direct" in x for x in d["cases"])==2
            assert d["sensitivity"]["reply"]["converged"] and not d["tight_limit"]["ok"]
    v.update(bga=dict(connected=e["connections"],cam=c["cam"],strategy=c["score"]["strategy"],arrays=arrays))
    for p in [COUPON/"summary.json",*[BGA/(n+".json") for n in (
        "result","back","result-audit","back-audit","evidence","selected","selected-audit","comparison","dc",
        "selected-dc","fabrication","early","cam/manifest","selected-cam/manifest")]]:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    save(OUT/"validation.json",v)
    print(v["bga"])


configure(Path("build/s36"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,route=route,electrical=electrical,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python experiments/verify_036.py all|previous|current|route|electrical|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
