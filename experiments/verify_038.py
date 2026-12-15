"""Independent replay of the supply compiler, copper and conditional limits."""
import os
from pathlib import Path
import subprocess
import sys

from common_024 import EXE, run, read, save, sha
import hardware_037
import buck_parts_038 as parts
import verify_037 as old

INPUT=Path("examples/acceptance/buck38.json")

def configure(root):
    global ROOT, OUT, BUCK
    ROOT=root
    OUT=ROOT/"results"
    BUCK=OUT/"buck"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def layout():
    subprocess.run([sys.executable,"-B","experiments/buck_038.py","--input",INPUT,"--out",BUCK],check=True)
    for kind in ("base","local"):
        path=BUCK/kind
        save(path/"parts.json",parts.report(parts.BOOK,parts.CARDS,path/"result.json"))
        subprocess.run([sys.executable,"-B","experiments/ripple_038.py","--input",path/"request.json",
                        "--result",path/"result.json","--out",path/"waveforms.json"],check=True)


def pressure():
    x=next(x for x in read(hardware_037.PUBLIC)["projects"] if x["id"]==4)
    req=hardware_037.brief(x)
    # A tighter declared ripple limit must hold back review artwork, while
    # keeping the outcome traceable to the same physical candidate.
    q=dict(req,stage="review",text=req["text"].replace("50 mV","1 mV"))
    assert q["text"]!=req["text"]
    r=run(q,BUCK/"denied")
    assert not r["ok"] and not (BUCK/"denied").exists()
    assert r["holds"]==["conditional_power_screen"] and r["artifact"]["status"]=="blocked"
    assert r["metrics"]["worst_pp_v"]>.001
    assert r["revision"]==read(BUCK/"local/result.json")["revision"]
    bad={}
    for label,field,value in [
        ("count","text",req["text"].replace("两路","三路")),
        ("units","text",req["text"].replace("1 A","1")),
        ("duty","text",req["text"].replace("10% 至 100%","25% 至 5%")),
        ("topology","layers",8),
        ("unknown","text",req["text"]+"必须隔离。"),
    ]:
        reply=run({**req,"stage":"compile",field:value},strict=False)
        assert "error" in reply,(label,reply)
        bad[label]=reply["error"]
    save(BUCK/"pressure.json",dict(engine=sha(EXE),request=q,blocked=r,mutations=bad))


def suite():
    layout()
    pressure()


def gate(version="0.38.0"):
    old.gate(version)
    v=read(OUT/"validation.json")
    b=read(BUCK/"summary.json")
    assert sha(EXE)==b["binary_sha256"]==v["engine"] and b["request_sha256"]==sha(INPUT)
    assert len(b["layouts"])==6 and len(b["rejected"])==10 and not b["qualified"]
    brief=read(OUT/"briefs/4/record.json")
    assert brief["revision"]==b["layouts"]["local"]["revision"] and brief["status"]=="UNKNOWN"
    files=[BUCK/"summary.json",BUCK/"pressure.json"]
    for k in ("local","base"):
        p=BUCK/k
        result=read(p/"result.json")
        assert result["screening_ok"] and result["geometry_ok"] and not result["qualified"]
        assert not result["release"] and result["status"]=="conditional_only"
        a=read(p/"parts.json")
        assert not a["qualified"] and a["response_sha256"]==sha(p/"result.json")
        assert a["book_sha256"]==sha(parts.BOOK) and "assembly_missing_contact" in a["rejected"]
        assert len(a["rejected"])==33+int(bool(a["assembly"]["voids"]["overlapping_zones"]))
        assert ("assembly_omit_pour_voids" in a["rejected"])==(k=="local")
        w=read(p/"waveforms.json")
        assert w["waveforms"]==192 and len(w["rejected"])==5 and not w["release"]
        assert w["max_grid_diff_v"]<2e-6
        files.extend(p/name for name in ("result.json","request.json","design.board","CAM/manifest.json","parts.json","waveforms.json"))
    limits=read(BUCK/"pressure.json")
    assert not limits["blocked"]["ok"] and limits["engine"]==sha(EXE)
    assert len(limits["mutations"])==5
    for p in files:
        v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    v.update(buck={k:b["layouts"][k] for k in ("base","local")})
    save(OUT/"validation.json",v)
    print(v["public_briefs"],v["buck"]["local"]["audit"])


configure(Path("build/s38"))
if __name__=="__main__":
    actions=dict(previous=previous,current=suite,layout=layout,pressure=pressure,gate=gate)
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_038.py all|previous|current|layout|pressure|gate")
    if sys.argv[1]=="all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
