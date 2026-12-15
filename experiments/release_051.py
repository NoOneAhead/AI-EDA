"""Compile and grade independent copper, laminate, thermal and hole treatments."""
from pathlib import Path
import sys

import release_050 as prev
from common_024 import EXE, read, save, run, sha
from pipeline_047 import run as pipeline
from verify_041 import python
from verify_048 import drawing


def configure(root):
    global ROOT, OUT, STACK, USB
    ROOT=root
    OUT=root/"results"
    STACK=OUT/"stack51"
    USB=OUT/"usb51"
    prev.configure(root)


def cooling():
    python("usb_thermal_051","--exe",EXE,"--out",USB)
    python("usb_vip_051","--design",USB/"design.json","--access",USB/"access.json","--cam",USB/"CAM",
           "--mutate","--out",USB/"independent.json")


def stack():
    path=Path("examples/acceptance/stack-search.json")
    raw=read(path)
    q=dict(raw,detail=True)
    out=STACK/"package"
    STACK.mkdir(parents=True,exist_ok=False)
    save(STACK/"request.json",q)
    r=run(q,out,strict=False)
    save(STACK/"result.json",r)
    assert r["ok"] and r["written"] and r["status"]=="conditional_repair"
    assert not r["measured"] and not r["production"] and not r["qualified"]
    assert r["board"]!=r["original"] and r["revision"]==read(out/"receipt.json")["revision"]
    assert read(out/"request.json")==raw and read(out/"stack.json")==r["evidence"]
    assert r["selected"] in r["frontier"]
    assert max(r["final_rise_k"])<30<r["baseline_peak_k"]
    drawing_info=drawing(out)
    assert drawing_info["pins"]==119
    for f,h in read(out/"receipt.json")["entries"].items():
        assert sha(out/f)==h
    python("stack_parts_051","--request",STACK/"request.json","--result",STACK/"result.json",
           "--package",out,"--mutate","--out",STACK/"independent.json")
    bad={}
    c=q["choices"][0]
    for name,kw in {
        "empty":dict(choices=[]),
        "duplicate":dict(choices=[c,c]),
        "impossible":dict(choices=[dict(c,outer_um=300)]),
        "override":dict(choices=[dict(c,routes=[])]),
        "typo":dict(stack=True),
        "unbounded":dict(stress_core_ma=[1200]),
        "duplicate_load":dict(stress_core_ma=[45,45]),
        "model_conflict":dict(point_stress=True),
        "unsupported":dict(package=dict(op="review_package",brief=read("examples/acceptance/rmii-brief.json"))),
    }.items():
        v=run(q|kw,strict=False)
        assert v.get("error") and not v.get("ok"),(name,v.get("status"))
        bad[name]=v["error"]
    # The user may require all heat-source models at every current.
    strict=dict(q,point_stress=True)
    del strict["nominal_point"]
    save(STACK/"all-models.request.json",strict)
    rejected=run(strict,STACK/"refused",strict=False)
    assert not rejected["ok"] and not rejected["written"] and not (STACK/"refused").exists()
    assert rejected["status"]=="no_validated_stack" and rejected["selected"] is None
    assert len(rejected["evidence"]["trials"])==len(q["choices"])+1
    for row in rejected["evidence"]["trials"]:
        assert len(row["checks"])==4 and not row["coarse_ok"]
        assert any(m["margin_k"]<0 for m in row["checks"])
    save(STACK/"all-models.json",rejected)
    python("stack_parts_051","--request",STACK/"all-models.request.json","--result",STACK/"all-models.json",
           "--mutate","--out",STACK/"all-independent.json")
    save(STACK/"summary.json",dict(engine=sha(EXE),key=r["board"],input=sha(path),drawing=drawing_info,
         rejected=bad,all_models=rejected["status"],qualified=False,measured=False))


def finishes():
    from finish_051 import check
    report={}
    roots={k:OUT/"rmii49"/k for k in ("4-on_board","4-external","6-on_board","6-external")}
    roots.update(mixed=OUT/"mixed50/package",mcu=OUT/"carrier48/package",laminate=STACK/"package")
    for label,p in roots.items():
        a=read(p/"review.json")["candidate"]
        r=check(p/"cam",a["board"],a["routes"],True)
        assert r["key"]==a["key"] and r["rejections"]
        report[label]=r
    save(OUT/"finish51.json",report)


def delivery():
    prev.delivery()
    stack()


def features():
    prev.features()
    cooling()


def gate(version="0.51.0"):
    prev.gate(version)
    finishes()
    v=read(OUT/"validation.json")
    assert v["engine"]==sha(EXE)
    v["stack_repair"]=read(STACK/"summary.json")
    assert v["stack_repair"]["engine"]==v["engine"]
    assert read(STACK/"independent.json")["rejections"]
    assert read(STACK/"all-independent.json")["rejections"]
    a=read(USB/"summary.json")
    proof=read(USB/"independent.json")
    assert len(proof["rejections"])>=18 and len(proof["census"]["rejections"])>=7
    assert a["status"]=="conditional_screen" and len(a["rejected"])>=28
    assert proof["finish"]["global_finish"]=="consistent"
    v["thermal_usb"]=a
    for folder in [STACK,USB]:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                v["files"][f.relative_to(ROOT).as_posix()]=sha(f)
    v["files"]["results/finish51.json"]=sha(OUT/"finish51.json")
    save(OUT/"validation.json",v)


configure(Path("build/s51"))
if __name__=="__main__":
    legacy=prev.previous.previous
    actions={f.__name__:f for f in (legacy.old.history,features,delivery,prev.matrices,prev.precision,
                                     legacy.old.ports,legacy.field,cooling,stack,gate)}
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/release_051.py all|"+"|".join(actions))
    if sys.argv[1]=="all":
        from verify_050 import check
        from verify_080 import decode
        assert callable(check) and callable(decode)
        pipeline(ROOT,"0.51.0","release_051.py",gate)
    else:
        actions[sys.argv[1]]()
