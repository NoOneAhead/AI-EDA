"""Measure the resident protocol including parameter parsing, validation and packing."""
import argparse
import math
import statistics
import json
import platform
import hashlib
import subprocess
from pathlib import Path
from bench_040 import Probe, ROOT, metrics, percentile

def stats(v):
    return dict(p50=statistics.median(v),p95=sorted(v)[math.ceil(.95*len(v))-1],worst=max(v))

def chain(n):
    return dict(parts=[["V","V","1","0",1],*[[f"R{i}","R",str(i),str((i+1)%(n+1)),1000] for i in range(1,n+1)]])

def main():
    a=argparse.ArgumentParser()
    a.add_argument("exe",type=Path)
    a.add_argument("dest",type=Path)
    a.add_argument("--baseline",type=Path)
    a.add_argument("--count",type=int,default=31)
    a.add_argument("--physical",type=int,default=5)
    args=a.parse_args()
    exe=args.exe.resolve()
    report=dict(version=subprocess.check_output([exe,"-V"],text=True).strip(),bytes=exe.stat().st_size,
                cpu=platform.processor(),platform=platform.platform(),samples={},pcb={},meaning="server includes native request work, wire time includes Python and pipe. Cold means no prior electrical state. No exclusions.")
    report["sha256"]=hashlib.sha256(exe.read_bytes()).hexdigest()
    if args.baseline:
        report["baseline_sha256"]=hashlib.sha256(args.baseline.read_bytes()).hexdigest()
    report["pcb_order"]="v060 then v050 on even zero-based trials, reverse on odd trials"
    rc=json.loads((ROOT/"examples/rc.circuit").read_text())
    for n,label in [(100,"dc100"),(1000,"dc1000"),(100,"preflight"),(0,"tran1000"),(0,"ac1000")]:
        records=[]
        lab=Probe(exe)
        def call(**q):
            return lab.call("inspect",topic="electrical",query=q)
        try:
            if label=="preflight":
                assert call(circuit=chain(n),base=0,commit=True,select=["v:100"])[0]["lab_rev"]==1
            for i in range(args.count):
                if n and label!="preflight":
                    # New process, identical request. Server timing excludes process startup.
                    if i:
                        lab.close()
                        lab=Probe(exe)
                    q=dict(op="dc",circuit=chain(n),select=[f"v:{n}"])
                    key=f"v:{n}"
                    exact=1/n
                elif n:
                    x=1001+i
                    q=dict(op="dc",base=1,set={"R50":x},select=["v:100"],checks=[dict(metric="v:100",min=0,max=.02)])
                    key="v:100"
                    exact=1000/(99000+x)
                else:
                    # Change input stimulus between runs to avoid answering from a cached waveform.
                    gain=1+i/1000
                    rc["parts"][0][5].update(ac=gain,wave=dict(type="step",high=gain))
                    if label.startswith("tran"):
                        q=dict(op="tran",circuit=rc,out="out",method="trap",step=1e-6,stop=.000999)
                        key="end_v"
                        exact=gain*(1-math.exp(-.999))
                    else:
                        q=dict(op="ac",circuit=rc,out="out",start=1,stop=1e6,points=1000)
                        key="peak"
                        exact=gain/math.hypot(1,2*math.pi*.001)
                r,meta=call(**q)
                data=dict(status=r["status"],native_ms=meta["server_us"]/1000,wire_ms=meta["ms"],rx=meta["in_bytes"],
                          tx=meta["out_bytes"],rss_high_water=lab.rss,metrics=r.get("numeric"),reuse=r.get("reuse"),cold_check=r.get("cold_verified",False))
                if r["status"]=="pass":
                    data["abs_error"]=abs(exact-r["metrics"][key])
                else:
                    data["failure"]=r
                records.append(data)
        finally:
            lab.close()
        row={k:stats([v[k] for v in records]) for k in ["native_ms","wire_ms","rx","tx","rss_high_water"]}
        row.update(raw=records,failed=sum(v["status"]!="pass" for v in records))
        report["samples"][label]=row
        print(label,row["native_ms"],row["tx"]["p50"],row["failed"])
    for name in ["mcu","stm32","stm32-4","f405","conditioner"]:
        board=ROOT/"examples"/(name+".board")
        programs=[("v060",exe)]
        if name!="conditioner" and args.baseline:
            programs.append(("v050",args.baseline.resolve()))
        boards=report["pcb"][name]={key:dict(raw_ms=[]) for key,_ in programs}
        for i in range(args.physical):
            for tag,binfile in (programs if i%2==0 else programs[::-1]):
                boards[tag]["raw_ms"].extend(metrics(binfile,board,1)["raw_ms"])
        for tag,data in boards.items():
            rows=data["raw_ms"]
            data["stats_ms"]={k:percentile(rows,k) for k in rows[0]}
            data["total_ms"]=stats([r["total_ms"] for r in rows])
            print(name,tag,data["total_ms"])
    args.dest.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8",newline="\n")
    assert not any(s["failed"] for s in report["samples"].values())
if __name__=="__main__":
    main()
