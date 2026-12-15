"""Cross-check one Windows binary, public text ingress and all previous gates."""
import os
from pathlib import Path
import subprocess
import sys

from common_024 import EXE, read, save, sha
import hardware_037
import precision_parts_037 as parts
import verify_036 as old


def configure(root):
    global ROOT, OUT, FRAME, PRECISION, BRIEFS
    ROOT=root
    OUT=root/"results"
    FRAME=OUT/"frame"
    PRECISION=OUT/"precision"
    BRIEFS=OUT/"briefs"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def route():
    # Freeze the two earlier layouts. Only the un-routed board enters the solver.
    board=read("output/v0.36.0/controller/result.json")["placement"]["board"]
    save(FRAME/"current.json",dict(op="solve",board=board,board_limit=1500000))
    requests=os.pathsep.join(["experiments/fixtures/bga-early-036.json",str(FRAME/"current.json")])
    env=dict(os.environ,AIEDA_EXE=str(EXE),FRAME37_OUT=str(FRAME),FRAME37_REQUESTS=requests)
    subprocess.run([sys.executable,"-B","experiments/frame_037.py"],check=True,env=env)


def precision():
    subprocess.run([sys.executable,"-B","experiments/precision_037.py","--exe",EXE,"--out",PRECISION],check=True)
    save(PRECISION/"audit.json",parts.report(parts.BOOK,PRECISION/"result.json"))


def briefs():
    hardware_037.pipeline(BRIEFS)


def suite():
    route()
    precision()
    briefs()


def gate(version="0.37.0"):
    old.gate(version)
    v=read(OUT/"validation.json")
    f=read(FRAME/"summary.json")
    e=read(PRECISION/"evidence.json")
    audit=read(PRECISION/"audit.json")
    m=read(BRIEFS/"matrix.json")
    assert sha(EXE)==v["engine"]==f["engine"]==m["engine"]
    assert m["public"]==sha(hardware_037.PUBLIC)
    assert audit["assembly_sha256"]==sha(PRECISION/"result.json")
    assert audit["local_sha256"]==sha(parts.BOOK) and not audit["qualified"]
    assert len(audit["rejected"])>=48 and e["rejected"]>=14 and not e["guaranteed"]
    assert e["cam"]["status"]=="consistent" and e["cam"]["nets"]==22
    assert all(not d["qualified"] and d["converged"] for d in e["dc"].values())
    assert any(not t.get("ok") and t.get("open") for t in e["trial_history"])
    assert e["trial_history"][-1]["ok"]
    assert len(f["guards"])>=5
    totals={}
    for k,size in (("fixed",11),("variants",19),("stress",5),("coupon",5),("application",2)):
        rows=f[k]
        assert len(rows)==size
        for r in rows:
            assert r["frame"]["nets"]==r["endpoints"]["nets"]
            if r["frame"]["ok"]:
                assert r["readback"]["status"]=="consistent"
        totals[k]=dict(nets=sum(r["frame"]["nets"] for r in rows),
                       lost=sum(len(r["new_open"]) for r in rows),gained=sum(len(r["new_closed"]) for r in rows))
        for tag in ("endpoints","frame"):
            totals[k][tag]={j:sum(r[tag][j] for r in rows) for j in ("ok","connected","expanded","via","length_um")}
    assert totals["fixed"]["frame"]["ok"]==11 and totals["stress"]["frame"]["ok"]>=3
    statuses={}
    assert len(m["results"])==10 and len(m["variants"])>=5 and m["blind"] is None
    checked=[FRAME/"summary.json",BRIEFS/"matrix.json",*[PRECISION/f"{p}.json" for p in
        ("result","audit","evidence","dc1","dc4","cam/manifest")]]
    for k,row in m["results"].items():
        statuses[k]=row["status"]
        if int(k) not in hardware_037.CASES:
            assert row["status"]=="UNSUPPORTED"
            continue
        p=BRIEFS/k
        assert row["engine"]==sha(EXE) and not row["qualified"]
        assert sha(p/"review.json")==row["result"] and sha(p/"summary.json")==row["brief"]
        assert len(row["denied"])==5
        d=read(p/"review.json")
        expected=read(f"examples/acceptance/{hardware_037.CASES[int(k)]}.json")
        expected.pop("detail",None)
        assert d["spec"]==expected
        assert d["acceptance"]=="unknown" and read(p/"summary.json")["ok"]==d["ok"]
        if k=="2":
            assert row["source"]==sha(OUT/"mcu/fab/source.board")
        if k=="3":
            assert d["design"]["key"]==e["key"]
            assert sha(p/"review/manifest.json")==sha(PRECISION/"cam/manifest.json")
        if k=="9":
            assert d["design"]["key"]==read(OUT/"controller/result.json")["key"]
        checked.extend([p/"compile.json",p/"summary.json",p/"review.json"])
        if row["exported"]:
            checked.append(p/"review/manifest.json")
    for p in checked:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    v.update(frame=totals,precision=dict(adc=e["cam"],geometry=e["status"],dc=e["dc"],faults=len(audit["rejected"])),
             public_briefs=statuses)
    save(OUT/"validation.json",v)
    print(totals,statuses,flush=True)


configure(Path("build/s37"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,route=route,precision=precision,briefs=briefs,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_037.py all|previous|current|route|precision|briefs|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
