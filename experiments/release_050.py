"""Exercise production requests, independently reconstruct boards and regrade every frozen predecessor."""
from pathlib import Path
import sys

import verify_049 as previous
from common_024 import EXE, read, save, sha
from pipeline_047 import run as pipeline
from verify_041 import python
from matrix_047 import run_set


def configure(root):
    global ROOT, OUT, MIX, RAIL
    ROOT=root
    OUT=root/"results"
    MIX=OUT/"mixed50"
    RAIL=OUT/"buffer50"
    previous.configure(root)


def mixed():
    python("mixed_050","--exe",EXE,"--out",MIX)
    python("mixed_parts_050","--design",MIX/"full.json","--request","examples/acceptance/mixed-brief.json",
           "--receipt",MIX/"package/receipt.json","--review",MIX/"package/review.json","--cam",MIX/"package/cam","--mutate","--out",MIX/"independent.json")


def buffer():
    python("buffer_power_050","--exe",EXE,"--out",RAIL,"--cam")


def augment():
    run_set(OUT,False,domains=True,remap=True,augment=True)


def matrices():
    previous.matrices()
    augment()


def delivery():
    previous.delivery()
    python("ddr_augment_050","--exe",EXE,"--baseline",OUT/"coupon49","--out",OUT/"coupon50","--coupons")


def features():
    previous.features()
    mixed()


def precision():
    previous.precision()
    buffer()


def gate(version="0.50.0"):
    previous.gate(version)
    v=read(OUT/"validation.json")
    assert sha(EXE)==v["engine"]
    m=read(MIX/"summary.json")
    assert m["binary"]==v["engine"] and m["connections"]==m["net_count"]==29
    assert m["replay"] and m["assembly"]["pins"]==171 and m["assembly"]["parts"]==46
    assert len(m["heat"])==4 and all(c["combined"]["ok"] for c in m["heat"])
    assert len(m["faults"])>=22 and m["cam"]["status"]=="consistent"
    assert not m["mode"]["verified"] and not m["qualified"] and not m["measured"]
    assert len(read(MIX/"independent.json")["rejections"])>=12
    assert len(read(MIX/"geometry.json")["faults_rejected"])>=13
    v["mixed_capture"]=m
    b=read(RAIL/"summary.json")
    assert b["conductors"]==10 and not b["measured"] and not b["qualified"]
    assert b["original_k"]>30
    rows=b["boards"]
    assert set(rows)=={"main","field","sample"}
    assert all(r["cam"]["status"]=="consistent" for r in rows.values())
    assert [sum(r[k] for r in rows.values()) for k in ["parts","terminals","nets"]]==[110,493,85]
    study=rows["field"]["joined"]
    assert len(study)==6 and max(r["max_rise_k"] for r in study[:-1])<30<study[-1]["max_rise_k"]
    assert len(rows["field"]["mutations_rejected"])>=7
    v["power_recovery"]=b
    for name,ref,count in [("augment","remap",73),("coupon50","coupon49",16)]:
        path=OUT/name
        result=read(path/"summary.json")
        assert result["exe"]==v["engine"] and result["baseline"]==sha(OUT/ref/"summary.json")
        assert len(result["cases"])==count and len(result["guards"])>=13 and result["complete_matrix"]
        assert not result["measured"] and not result["qualified"] and result["counts"]["worse"]==0
        if name=="augment":
            assert sum(s["count"] for s in result["shards"])==count
            for group in result["shards"]:
                assert group["digest"]==sha(path/"_shards"/str(group["index"])/"summary.json")
            joint=[r for r in result["cases"] if r["after"]["joint"]]
            best=max(joint,key=lambda r:r["connected"])
            assert best["connected"]>=v["remap"]["connected"]
            v["augment_best"]=dict(name=best["case"],nets=best["connected"],open=best["open"])
        for row in result["cases"]:
            label=row["case" if name=="augment" else "name"]
            assert row["old_sha256"]==sha(OUT/ref/label/"solution.json")
            assert row["delta"]>=0 and not row["lost"]
            for k in ["request","solution"]:
                assert sha(path/label/(k+".json"))==row[k+"_sha256"]
        v[name]=result["counts"]
    for folder in (MIX,RAIL,OUT/"augment",OUT/"coupon50"):
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    save(OUT/"validation.json",v)


configure(Path("build/s50"))
if __name__=="__main__":
    legacy=previous.previous
    actions={f.__name__:f for f in (legacy.old.history,features,delivery,
        matrices,precision,legacy.old.ports,legacy.field,mixed,buffer,augment,gate)}
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/release_050.py all|"+"|".join(actions))
    if sys.argv[1]=="all":
        # Historical integrations require the distinct v0.5 CAM reader.
        from verify_050 import check
        from verify_080 import decode
        assert callable(check) and callable(decode)
        pipeline(ROOT,"0.50.0","release_050.py",gate)
    else:
        actions[sys.argv[1]]()
