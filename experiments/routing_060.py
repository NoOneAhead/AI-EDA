"""Independent CAM for every passing six-layer candidate, preserving all failures."""
import argparse
from pathlib import Path
import hashlib
import json
import subprocess
import tempfile
from verify_050 import check
from bench_040 import ROOT, Probe

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("exe",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--baseline",type=Path)
    a=parser.parse_args()
    exe=a.exe.resolve()
    data={}
    source=ROOT/"examples/f405.board"
    data["input"]=hashlib.sha256(source.read_bytes()).hexdigest()
    def explore(binary):
        return json.loads(subprocess.check_output([binary,"explore",source,"8"]))
    if a.baseline:
        data["baseline_exe"]=hashlib.sha256(a.baseline.read_bytes()).hexdigest()
        data["baseline"]=explore(a.baseline)
    current=data["current"]=explore(exe)
    assert len(current["candidates"])+len(current["failures"])==8
    seen=set()
    audit=data["CAM"]={}
    for candidate in current["candidates"]:
        variant=str(candidate["variant"])
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)/"candidate"
            subprocess.check_output([exe,"export",source,"--variant",variant,"--out",folder,"--views"])
            assert json.loads(subprocess.check_output([exe,"verify",folder]))["status"]=="pass"
            audit[variant]=check(folder,"f405")
            audit[variant]["tracks_hash"]=digest=hashlib.sha256((folder/"routes.json").read_bytes()).hexdigest()
            assert digest not in seen
            seen.add(digest)
            print("distinct verified variant",variant,flush=True)
    lab=Probe(exe)
    try:
        r,_=lab.call("eval",code=(ROOT/"examples/conditioner.board").read_text(encoding="utf8"))
        assert r["rev"]==1
        result,_=lab.call("inspect",topic="space",query={"op":"alternatives","part":"R1","at_um":[14500,17500],"trials":12})
        assert result["failures"] and result["candidates"] and result["rev"]==1
        data["alternatives"]=result
    finally:
        lab.close()
    a.out.write_text(json.dumps(data,indent=2)+"\n",encoding="utf8",newline="\n")
if __name__=="__main__":main()
