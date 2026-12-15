"""Independent cold requests and package checks for the RMII design variants."""
import argparse
from pathlib import Path

import cam_022
from common_024 import read, run, save, sha
from hardware_037 import mcp, tokenizer
from verify_048 import drawing


def check_design(d, q, exe, dst):
    assert d["qualified"] is False and d["production"] is False and d["measured"] is False
    assert d["source"]==q and d["parts"]==len(d["schematic"]["bom"])
    assert d["nets"]==len(d["schematic"]["nets"])
    assert d["request"]["board"]["parts"] and all("at" not in p for p in d["request"]["board"]["parts"])
    assert d["unknown"] and "max_ma" in d["electrical"]
    row=dict(status=d["status"],parts=d["parts"],nets=d["nets"],connected=d["connected"],
             open=d.get("open"),qualified=False,review=None)
    if d.get("board"):
        b=d["board"]
        assert len(b["copper"])==q["layers"] and b["size"]==[round(1000*u) for u in q["size_mm"]]
        assert b["line"]==b["gap"]==150 and b["min_finished_um"]==250
        assert b["planes"]["2"]==b["planes"][str(q["layers"]-1)]=="GND"
        cold=run(dict(op="check",board=b,routes=d["routes"]),strict=False,exe=exe)
        assert cold["geometry_drc"] and sorted(cold["open"])==sorted(d["open"])
        save(dst/"cold.json",cold)
        # Reconstruct the saturated last-net trial from the placement seed.
        # No selected copper, candidate identities or board positions are supplied.
        retries=[]
        for prev,step in zip(d["history"],d["history"][1:]):
            if step.get("budget")!=60000 or step["placement"]!=prev.get("placement"):
                continue
            if not d["ok"] or step["open"]:
                continue
            original=run(d["placement_seed"],exe=exe)["board"]
            original["planes"]=d["request"]["board"]["planes"]
            assert original["budget"]==30000 and len(prev["open"])==1
            job=dict(op="solve",solver="mixed",board=original,detail=True,
                     bus_access="reserve",bus_prune=True)
            before=run(job,exe=exe,strict=False)
            assert before["open"]==prev["open"] and before["expanded"]==prev["expanded"]
            work=before["diagnostic"]["work"][prev["open"][0]]
            assert 27000<=work<=30000
            save(dst/"saturated.json",before)
            retries.append(dict(open=prev["open"],work=work,before=prev["budget"],
                                after=step["budget"],expanded=step["expanded"]))
        row["retries"]=retries
    if not d["ok"]:
        return row
    assert d["connected"]==d["nets"] and d["open"]==[]
    assert len(d["link_report"]["pairs"])==2 and d["link_report"]["ok"]
    assert len(d["paired_routes"])==2
    for pair in d["paired_routes"]:
        assert pair["uncoupled_max_um"] <= 10_000
        assert pair["pitch_um"]>=300 and pair["skew_um"]<=500
        assert pair["reference"]==2 and pair["paired_transitions"]==2
        assert len(pair["stub_um"])==2 and max(pair["stub_um"])<=4000
    assert d["link_report"]["board_key"]==d["key"]
    for trace in d["link_report"]["pairs"]:
        assert len(trace["corners"])==3
        for corner in trace["corners"]:
            lo,hi=corner["full_trunk"]["diff_range_ohm"]
            assert q["diff_ohm"][0]<=lo<=hi<=q["diff_ohm"][1]
    target=dst/"cam"
    r=run(dict(op="fabrication_review",design=d,repair=True,detail=True),target,exe=exe,strict=False)
    save(dst/"review.json",r)
    row["review"]=r["ok"]
    row["selected"]=d["selected"]
    if r["ok"]:
        assert r["artifact"]["status"]=="review_export" and r["artifact"]["mismatch_count"]==0
        candidate=r["candidate"]
        row["cam"]=cam_022.verify(target,candidate["board"],candidate["routes"])
        row["revision"]=candidate["key"]
    else:
        assert not target.exists()
    return row


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--exe",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    opt=parser.parse_args()
    root=opt.out
    exe=opt.exe.resolve()
    if not __debug__ or root.exists():
        raise SystemExit("require assertions and new directory")
    src=read("examples/acceptance/rmii-port.json")
    brief=read("examples/acceptance/rmii-brief.json")
    compiled=run(dict(brief,stage="compile"),exe=exe)
    expected=dict(src)
    del expected["detail"]
    assert compiled["engine"]=="rmii_port"
    for k,v in expected.items():
        if isinstance(v,list):
            assert max(abs(x-y) for x,y in zip(v,compiled["spec"][k],strict=True))<1e-8
        else:
            assert v==compiled["spec"][k]
    report=dict(engine=sha(exe),cases={},rejected={},qualified=False)
    save(root/"compiled.json",compiled)
    for layers in (4,6):
        for clock in ("on_board","external"):
            k=f"{layers}-{clock}"
            q=dict(src,layers=layers,clock=clock)
            d=run(q,exe=exe,strict=False)
            dst=root/k
            save(dst/"request.json",q)
            save(dst/"design.json",d)
            row=check_design(d,q,exe,dst)
            report["cases"][k]=row
            print(k,row,flush=True)
    for name,bad in [("rate",dict(src,speed_mbps=1000)),("unknown",dict(src,assume=True)),
                     ("injected",dict(src,routes=[])),("shape",dict(src,layers=2)),
                     ("clock",dict(src,clock="free")),("submicron",dict(src,size_mm=[42.0003,50])),
                     ("extra_feature",dict(brief,text=brief["text"]+"加 USB。")),
                     ("changed_clock",dict(brief,text=brief["text"].replace("50 MHz","25 MHz")))]:
        result=run(bad,exe=exe,strict=False)
        assert result.get("error"),(name,result.get("status"))
        report["rejected"][name]=result["error"]
    bad=run(dict(src,supply_v=[2.9,3.4]),exe=exe,strict=False)
    assert bad["status"]=="supply_range" and not bad["ok"] and "routes" not in bad
    report["undervoltage"]=bad["electrical"]
    q=dict(op="review_package",brief=brief)
    package=run(q,root/"package",exe=exe,strict=False)
    save(root/"receipt-result.json",package)
    if package["ok"]:
        report["drawing"]=drawing(root/"package")
        expected=report["cases"]["4-on_board"]
        assert package["board"]==expected["revision"]
        reply,cost=mcp(exe,q,tokenizer())
        assert reply["revision"]==package["revision"] and not reply["written"]
        save(root/"mcp.json",dict(response=reply,cost=cost))
    else:
        assert not (root/"package").exists()
    report["package"]=package["ok"]
    save(root/"summary.json",report)


if __name__=="__main__":
    main()
