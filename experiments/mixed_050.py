"""Compile, export and independently reread a shared-controller acquisition board."""
from pathlib import Path
import argparse
import json
import math
import subprocess
import sys

import cam_022
from common_024 import read, run, save, sha, deepcopy, enc
from hardware_037 import mcp, tokenizer
from verify_048 import drawing


def negative(exe, brief, d):
    faults = {}
    for key, q in {
        "supply": dict(brief,text=brief["text"].replace("5 V ±5% 供电","6 V ±5% 供电")),
        "analog": dict(brief,text=brief["text"].split("模拟域")[0]),
        "nested": dict(brief,text=brief["text"]+"同板采集"),
        "unknown": dict(brief,hardcoded=True),
        "policy": dict(brief,link_optimize=True),
        "stack": dict(brief,layers=2),
        "placement": dict(brief,at=[1,2]),
    }.items():
        v=run(dict(q,stage="compile"),strict=False,exe=exe)
        assert v.get("error") and not v.get("ok"), (key,v)
        faults[key]=v["error"]
    def load(a):
        return a["mixed_cases"]["cases"][0]["conditions"]["loads"]
    def flip(a):
        s=a["schematic"]["nets"]
        s["CS1"],s["CS2"]=s["CS2"],s["CS1"]
    for key,fn in {
        "handoff":lambda a:a["port"]["roles"]["SDATA"].update(pin="PB14"),
        "pad":lambda a:a["port"]["roles"]["SCLK"].update(terminal="U2.26"),
        "choice":lambda a:a.update(adc="AD7476A"),
        "edge":lambda a:a["analog"]["spi"].update(capture_edge="falling"),
        "divider":lambda a:a["port"].update(divider=8),
        "stale_margin":lambda a:a["spi_screen"].update(min_setup_before_pcb_ns=1000),
        "supply_sense":lambda a:load(a)[-1].update(source=["AUR.5","AUR.2"]),
        "return_pin":lambda a:load(a)[-1].update(sink=["AU1.1","AU1.2"]),
        "missing_pull":lambda a:load(a).pop(-2),
        "cases":lambda a:a.pop("mixed_cases"),
        "channels":lambda a:a["mixed_cases"]["cases"].reverse(),
        "bypass":lambda a:a["bypass"].pop(),
        "swapped_select":flip,
        "qualified":lambda a:a.update(qualified=True),
        "measured":lambda a:a.update(measured=True),
    }.items():
        fake=deepcopy(d)
        fn(fake)
        x=run(dict(op="fabrication_review",design=fake),strict=False,exe=exe)
        assert "error" in x and not x.get("ok") and not x.get("artifact"), (key,str(x)[:260])
        faults[key]=x["error"]
    return faults


def check(d, review, channels=2):
    power=review["power"]
    cases=d["mixed_cases"]["cases"]
    if "buses" in d["port"]:
        import module_buses
        module_buses.operating_points(d, channels)
    else:
        assert channels in (2, 4)
    assert len(cases)==len(power["cases"])==2*channels and power["ok"]
    assert d["electrical"]["nominal_screen"] and d["spi_screen"]["ok"]
    assert not d["spi_screen"]["verified"] and d["spi_screen"]["status"]=="conditional"
    assert d["source"]["analog"]["channels"]==channels and not d["open"]
    assert all(d["adc"]==d["schematic"]["bom"][f"AU{i+1}"] for i in range(channels))
    assert len(d["port"]["search"])==8 and len(d["port"]["sensitivity"])==2
    assert all("at" not in part for part in d["request"]["board"]["parts"])
    assert [r["channel"] for r in cases]==list(range(1,channels+1))*2
    rows=[]
    for i,(c,r) in enumerate(zip(cases,power["cases"],strict=True)):
        raw=r["solved"]
        assert raw["ok"] and raw["board"]==review["board"] and r["index"]==i
        lim=d["mixed_cases"]["limits"]
        n=lim["host_load_count"]
        request=c["conditions"]["loads"]
        sinks=raw["terminals"]
        assert len(sinks)==len(request)==n+3+channels+channels//2
        for port,term in zip(request,sinks,strict=True):
            assert port["source"]==term["source"] and port["sink"]==term["sink"]
        assert sinks[n]["sink"]==["AUR.4","AUR.1"]
        assert all(t["source"]==["AUR.6","AUR.1"] for t in sinks[n+1:])
        assert sinks[-1]["sink"]==[f"AU{c['channel']}.1",c["return"]]
        worse=max(abs(t["feed_mv"])+abs(t["return_mv"]) for t in sinks[n+1:])
        assert math.isclose(worse,r["combined"]["worst_pair_mv"],abs_tol=1e-10)
        assert r["combined"]["ok"] and r["combined"]["host"]["ok"]
        assert math.isclose(r["combined"]["conditional_remaining_mv"],
                            1e3*(lim["limit_v"]-lim["conditional_v"])-worse,abs_tol=1e-9)
        rows.append(dict(channel=c["channel"],vin=request[0]["voltage_v"],rise_k=r["rise_k"],
                         copper_w=raw["copper_w"],combined=r["combined"]))
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    a=parser.parse_args()
    exe=a.exe.resolve()
    out=a.out
    if not __debug__:
        raise RuntimeError("requires enabled assertions")
    out.mkdir(parents=True,exist_ok=False)
    src=Path("examples/acceptance/mixed-brief.json")
    brief=read(src)
    compiled=run(dict(brief,stage="compile"),exe=exe)
    assert compiled["engine"]=="mixed_capture"
    save(out/"compile.json",compiled)
    req=dict(op="review_package",brief=brief)
    p=out/"package"
    x=run(req,p,strict=False,exe=exe)
    save(out/"answer.json",x)
    assert x["ok"] and x["written"] and x["engine"]=="mixed_capture",str(x)[:550]
    d,r,live,t=[read(p/(key+".json")) for key in ("source","review","design","receipt")]
    assert all(sha(p/f)==h for f,h in t["entries"].items())
    assert sha(p/"receipt.json")==x["receipt_sha256"]
    assert t["spi_screen"]==d["spi_screen"]==live["spi_screen"]
    assert t["design_spec"]==compiled["spec"] and dict(compiled["spec"],detail=True)==d["source"]
    assert t["source_key"]==d["key"] and t["board"]==live["key"]==r["board"]
    assert not x["qualified"] and not x["measured"] and not x["production"]
    assert r["candidate"]["routes"]==live["routes"] and live["schematic"]==d["schematic"]
    assert t["evidence_gaps"] and d["links"]
    diagram=drawing(p)
    lib=Path("library/hdi")
    cam=cam_022.verify(p/"cam",live["board"],live["routes"],
                      read(lib/"index.json")["entries"] | read(lib/"parts23.json"))
    cases=check(d,r)
    save(out/"full.json",dict(design=d,review=r))
    geom=json.loads(subprocess.check_output([sys.executable,"-B","experiments/compose_review_050.py",
                                             str(out/"full.json"),"--exe",str(exe),"--faults"]))
    assert len(geom["faults_rejected"])>=13 and geom["cold_access"]
    save(out/"geometry.json",geom)
    report=dict(binary=sha(exe),input_sha256=sha(src),qualified=False,measured=False,production=False,
                ports=d["port"]["roles"],mode=d["spi_screen"],assembly=diagram,cam=cam,heat=cases,
                connections=d["connected"],net_count=d["nets"],key=t["board"],adc=d["adc"],elapsed_us=x["elapsed_us"])
    report["faults"]=negative(exe,brief,d)
    v,cost=mcp(exe,req,tokenizer())
    assert v["revision"]==x["revision"] and not v["written"] and v["board"]==x["board"]
    save(out/"mcp.json",dict(result=v,cost=cost))
    report["cold_mcp"]=cost
    report["bytes"]=len(enc(x))
    live_result=run(dict(op="fabrication_review",design=live,detail=True),exe=exe)
    assert live_result["board"]==live["key"] and live_result["ok"]
    again=check(d,live_result)
    for a,b in zip(cases,again,strict=True):
        assert math.isclose(a["rise_k"],b["rise_k"],abs_tol=1e-9)
    report["replay"]=True
    save(out/"summary.json",report)
    print(diagram,cam,cost)


if __name__=="__main__":
    main()
