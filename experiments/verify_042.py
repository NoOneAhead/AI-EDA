"""One shipping executable. Preserve historical failures and isolate thermal alternatives."""
from pathlib import Path
import sys

from common_024 import EXE, read, run, save, sha
from hardware_037 import PUBLIC, brief, tokenizer, mcp, call
import verify_041 as old


def configure(root):
    global ROOT, OUT, SAR, SWITCH, GROW, CHOICES
    ROOT=root
    OUT=root/"results"
    SAR=OUT/"sar"
    SWITCH=OUT/"conversion"
    GROW=OUT/"spread"
    CHOICES=OUT/"choices"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def parts():
    old.python("sar_042","--exe",EXE,"--out",SAR)
    old.python("switch_042",SWITCH,SAR/"selected.json")


def copper():
    old.python("spread_042","--out",GROW,"--mesh","--cam")


def branch(k,policy,folder,bpe):
    text=next(x for x in read(PUBLIC)["projects"] if x["id"]==k)
    q=dict(brief(text),portfolio=policy,stage="review")
    original=run(dict(brief(text),stage="compile"))
    source=run(dict(q,stage="compile"))
    assert source["interpretation"]==original["interpretation"]
    for key,value in original["spec"].items():
        assert source["spec"][key]==value
    save(folder/"input.json",q)
    cam=folder/"review"
    v,stats=call(EXE,dict(q,detail=True),cam)
    save(folder/"result.json",v)
    short,sizes=mcp(EXE,q,bpe)
    save(folder/"summary.json",short)
    assert "design" not in short and not short["qualified"] and short["acceptance"]=="unknown"
    for key in ["spec_sha256","ok","access","holds","adc_mpn","thermal_k","conditional_screen"]:
        assert short.get(key)==v.get(key),(key,short.get(key),v.get(key))
    assert source["spec"]==v["spec"] and source["spec_sha256"]==v["spec_sha256"]
    if "spread" in policy:
        x=v["exploration"]
        assert x["ok"] and x["changed"] and not x["adopted"],str(x)[:420]
        for key,value in short["exploration"].items():
            assert x[key]==value
        assert not short["ok"] and v["holds"] and not cam.exists()
        best=x["design"]
        assert run(dict(op="check",board=best["board"],routes=best["routes"]))["ok"]
        check=run(dict(op="power_access",board=best["board"],routes=best["routes"]))
        assert check==x["access_review"] and check["ok"]
        trial=best["trials"][best["selected_index"]]
        assert all(row["ok"] and row["valid"] for row in trial["cases"])
        for i,c in enumerate(x["conditions"]):
            out=run(dict(op="rail_audit",board=best["board"],routes=best["routes"],conditions=c))
            assert out["converged"] and abs(out["max_rise_k"]-trial["cases"][i]["max_rise_k"])<1e-7
    elif k==1:
        selected=read(SAR/"selected.json")
        assert v["ok"] and selected["solution"]["routes"]==v["design"]["solution"]["routes"]
        assert selected["adc_mpn"]==v["adc_mpn"] and (cam/"manifest.json").exists()
    else:
        assert not v["ok"] and v["local_pickup"] and v["conditional_screen"] and not cam.exists()
        assert read(SWITCH/"90-star-500/result.json")["solution"]["routes"]==v["design"]["solution"]["routes"]
    return dict(source=sha(folder/"input.json"),response=sha(folder/"result.json"),cli=stats,mcp=sizes,
                summary=short,exported=cam.exists())


def choices():
    bpe=tokenizer()
    rows={}
    g=dict(radius_um=900,budget=5000,via_limit=24,refine_um=250)
    options=[(1,"adc",dict(adc_choice="auto")),(6,"sense",dict(buck_efficiency=.9)),
             (1,"copper",dict(spread=g)),(6,"laminate",dict(spread=dict(g,radius_um=1800,outer_um=70)))]
    for k,name,p in options:
        rows[name]=branch(k,p,CHOICES/name,bpe)
        print(name,rows[name]["mcp"],flush=True)
    denied={}
    for k,policy in [(1,dict(buck_efficiency=.9)),(6,dict(adc_choice="auto")),
                     (1,dict(spread=dict(g,outer_um=70))),(6,dict(spread=g,buck_efficiency=.9)),
                     (6,dict(spread=dict(g,budget=0))),(6,dict(spread=dict(g,disable_rail=True)))]:
        q=dict(brief(next(x for x in read(PUBLIC)["projects"] if x["id"]==k)),stage="compile",portfolio=policy)
        r=run(q,strict=False)
        assert "error" in r
        denied[str(len(denied))]=dict(request=q,error=r["error"])
    save(CHOICES/"summary.json",dict(engine=sha(EXE),choices=rows,denied=denied,qualified=False))


def links():
    old.python("link_optimize_042","--exe",EXE,"--out",OUT/"link-candidates","--extra")
    report=read(OUT/"link-candidates/summary.json")
    assert report["engine"]==report["origin"]==sha(EXE)
    bpe=tokenizer()
    replies={}
    for k,case in [(5,"usb_historical"),(15,"micro_b")]:
        q=dict(brief(next(x for x in read(PUBLIC)["projects"] if x["id"]==k)),
               stage="review",link_optimize=True)
        full=run(dict(q,detail=True),strict=False)
        save(OUT/f"link-candidates/{k}-review.json",full)
        short,cost=mcp(EXE,q,bpe)
        assert full["branch"]==short["branch"] and not short["ok"] and not short["branch"]["adopted"]
        assert short["branch"]["ok"] and not short["branch"]["source_ok"] and short["holds"]
        win=read(OUT/f"link-candidates/{case}/result.json")
        assert full["design"]["optimization"]==win and short["branch"]["plan"]==win["selected"]["plan"]
        assert short["artifact"]["status"]=="blocked" and not short["qualified"]
        replies[str(k)]=dict(request=q,reply=short,mcp=cost)
    save(OUT/"link-candidates/briefs.json",replies)


def review():
    root=OUT/"briefs"
    cases=[root/str(k) for k in [2,5,9]]
    manifest=read(root/"matrix.json")
    assert manifest["engine"]==sha(EXE)
    for p in cases:
        assert sha(p/"review.json")==manifest["results"][p.name]["result"]
    old.python("eco_042","--out",OUT/"eco","--briefs",root,"--cam")
    old.python("delivery_042",*[arg for p in cases for arg in ("--case",p)],"--public",PUBLIC,"--out",OUT/"delivery")
    old.python("test_delivery_042","--briefs",root,"--public",PUBLIC,"--out",OUT/"delivery/injected")


def standalone():
    old.python("test_standalone_042","--dual",SAR/"selected.json","--dual-cam",SAR/"selected-cam",
        "--ldo",OUT/"briefs/6/review.json","--buck",SWITCH/"90-star-500/result.json",
        "--precision",OUT/"precision/result.json","--precision-cam",OUT/"precision/cam",
        "--out",OUT/"standalone")


def check_review(v,files):
    extra=read(OUT/"standalone/faults.json")
    assert set(extra)=={"ldo","precision","dual","buck"}
    assert sum(len(x["rejected"]) for x in extra.values())>=48
    files.extend([OUT/"standalone"/(k+".json") for k in [*extra,"faults"]])
    v["standalone"]={k:dict(result=x["original"]["status"],rejections=len(x["rejected"])) for k,x in extra.items()}
    signal=OUT/"link-candidates"
    j=read(signal/"summary.json")
    assert j["engine"]==sha(EXE)
    rows=j["cases"]
    assert set(rows)=={"usb_historical","usb_original","micro_b","micro_ab"}
    assert len(rows["micro_b"]["rejected"])>=16
    for k,x in rows.items():
        assert x["selected"]["ok"] and x["selected"]["mesh"]["margin_after_delta_ohm"]>=0
        assert x["access"]["ok"]==(k!="micro_ab")
        if not x["access"]["ok"]:assert "VCAP2" in x["access"]["missing"]
        files.extend([signal/k/"source.json",signal/k/"result.json"])
    eco=read(OUT/"eco/summary.json")
    assert eco["engine"]==sha(EXE) and len(eco["negative"])>=15
    assert set(eco["cases"])=={"1","5","9"}
    for k,c in eco["cases"].items():
        assert c["change"]["retained"]>0
        if k=="1":
            assert c["status"]=="held" and "power_or_thermal" in c["holds"]
        else:
            assert c["status"]=="candidate" and c["undo"]=="restored"
        files.append(OUT/"eco"/k/"preview.json")
    delivery=OUT/"delivery"
    ledgers=read(delivery/"audit.json")["reports"]
    failures=read(delivery/"injected/faults.json")
    assert len(ledgers)==len(failures)==3 and sum(len(row["rejected"]) for row in failures)>=64
    for row in failures:
        assert row["missing_input"]["status"]=="UNKNOWN" and row["unsupported"]["status"]=="UNSUPPORTED"
        assert all(x["status"]=="FAIL" for x in row["rejected"])
    for row in ledgers:
        p=delivery/row["ledger"]
        assert sha(p)==row["sha256"] and row["binding"]==row["cam"]=="PASS" and row["status"]=="UNKNOWN"
        files.append(p)
    files.extend([delivery/"audit.json",delivery/"injected/faults.json",OUT/"eco/summary.json",
                  signal/"summary.json",signal/"briefs.json"])
    v["link_candidates"]={k:dict(plan=x["selected"]["plan"],access=x["access"]) for k,x in rows.items()}
    v["eco"]={k:dict(status=x["status"],retained=x["change"]["retained"]) for k,x in eco["cases"].items()}
    v["delivery"]={x["engine"]:dict(binding=x["binding"],cam=x["cam"],status=x["status"]) for x in ledgers}


def suite():
    parts()
    copper()
    choices()
    links()
    review()
    standalone()


def gate(version="0.42.0"):
    old.gate(version)
    v=read(OUT/"validation.json")
    a=read(SAR/"summary.json")
    b=read(SWITCH/"summary.json")
    c=read(GROW/"summary.json")
    d=read(CHOICES/"summary.json")
    assert v["engine"]==b["engine"]==c["executable"]==d["engine"]==sha(EXE)
    assert len(a["sweep"])>=6 and a["cam"]["status"]=="consistent"
    assert len(b["cases"])==8 and len(b["rejected"])==5 and not b["qualified"]
    assert len(c["negatives"])>=10 and c["cases"]["can485"]["outer80_refined_k"]>30
    for case in c["cases"].values():
        for step in ["before","after"]:
            r=case["fabrication_"+step]
            assert r["contacts"]==3 and len(r["faults"])==8
        assert all(row["converged"] and abs(row["balance_w"])<1e-6 for row in case["meshes_after"])
    assert len(d["choices"])==4 and len(d["denied"])>=6
    assert v["public_briefs"]["1"]==v["public_briefs"]["6"]=="FAIL"
    files=[p/"summary.json" for p in (SAR,SWITCH,GROW,CHOICES)]+[SWITCH/"audit.json",SAR/"selected.json"]
    for r in b["cases"]:
        f=SWITCH/r["name"]/"result.json"
        assert sha(f)==r["digest"]
        files.append(f)
    for name,row in d["choices"].items():
        f=CHOICES/name/"result.json"
        assert sha(f)==row["response"]
        files.extend([f,f.with_name("input.json"),f.with_name("summary.json")])
    check_review(v,files)
    for p in files:v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    v["thermal_choices"]={k:dict(status=t["summary"]["status"],exported=t["exported"],
        reply_bytes=t["mcp"]["reply_bytes"]) for k,t in d["choices"].items()}
    save(OUT/"validation.json",v)
    print(v["thermal_choices"],flush=True)


configure(Path("build/s42"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,parts=parts,copper=copper,choices=choices,links=links,review=review,standalone=standalone,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_042.py all|previous|current|parts|copper|choices|links|review|standalone|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
