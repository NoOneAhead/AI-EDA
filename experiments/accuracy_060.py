"""Analytic and high precision checks independent of Rust implementation."""
import json, math, subprocess, sys
from pathlib import Path
import mpmath as mp

mp.mp.dps=60
rows=[]
def test(label,parts,query,metric,ref,limit,unit):
    source=dict(parts=parts,analysis=query)
    data=json.loads(subprocess.check_output([sys.argv[1],"sim","-"],input=json.dumps(source).encode()))
    actual=data["metrics"][metric]
    err=float(abs(mp.mpf(actual)-ref))
    rows.append(dict(case=label,metric=metric,unit=unit,actual=actual,reference=str(ref),
                     abs_error=err,relative_error=float(err/abs(ref)) if ref!=0 else None,
                     limit=limit,passed=err<=limit,status=data["status"],numeric=data["numeric"],source=source))
    print(label,err)

v=["v","V","p","0",5]
test("parallel series",[v,["a","R","p","x",1000],["b","R","x","0",2000],["c","R","x","0",2000]],{},"v:x",2.5,1e-12,"V")
test("ladder",[v,["a","R","p","x",1000],["b","R","x","y",1500],["c","R","y","0",2500]],{},"v:x",4.,1e-12,"V")
test("bridge",[v,["a","R","p","x",100],["b","R","x","0",200],["c","R","p","y",50],["d","R","y","0",100],["e","R","x","y",500]],{},"i:e",0.,1e-14,"A")
test("controlled",[v,["E","vcvs","a","0",3,dict(cp="p",cn="0")],["G","vccs","0","b",.01,dict(cp="a",cn="0")],["r","R","b","0",200]],{},"v:b",30.,1e-12,"V")
test("opamp follower",[v,["U","amp","o","0",100000,dict(cp="p",cn="o")]],{},"v:o",mp.mpf(500000)/100001,1e-12,"V")
root=mp.findroot(lambda x: (5-x)/330-mp.mpf('1e-14')*mp.expm1(x/(mp.mpf('8.617333262145e-5')*mp.mpf('298.15'))),(.68,.73))
test("Shockley",[v,["R","R","p","o",330],["D","D","o","0",1e-14,dict(n_factor=1)]],{},"v:o",root,1e-11,"V")
u=["v","V","p","0",0,dict(wave={"type":"step","high":1},ac=1)]
q=dict(op="tran",out="o",method="trap",stop=1e-3,step=1e-6)
r=["r","R","p","o",1000]
c=["c","C","o","0",1e-6]
test("RC charge",[u,r,c],q,"end_v",1-mp.exp(-1),2e-7,"V")
test("RC discharge",[["r","R","o","0",1000],[*c,dict(ic=1)]],q,"end_v",mp.exp(-1),2e-7,"V")
test("RL",[u,["l","L","p","o",.1],["r","R","o","0",100]],q,"end_v",1-mp.exp(-1),2e-7,"V")
w=mp.sqrt(1e9-25e6)
test("RLC",[u,["r","R","p","a",10],["l","L","a","o",.001],c],dict(q,stop=.0001,step=1e-7),"end_v",
     1-mp.exp(-.5)*(mp.cos(w/10000)+5000/w*mp.sin(w/10000)),1e-5,"V")
for high in [False,True]:
    parts=[u,r,c] if not high else [u,["c","C","p","o",1e-6],["r","R","o","0",1000]]
    test("high pass" if high else "low pass",parts,{"op":"ac","out":"o","in":"p","start":.001,"stop":1e7,"points":2001},
         "low_3db_hz" if high else "high_3db_hz",500/mp.pi,.01,"Hz")
Path(sys.argv[2]).write_text(json.dumps(rows,indent=2)+"\n",encoding="utf8",newline="\n")
assert len(rows)==12 and all(r["passed"] and r["status"]=="pass" for r in rows)
