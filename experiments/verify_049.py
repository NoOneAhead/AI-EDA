"""Exercise published entry points. Hold incomplete engineering cases independently of DRC."""
from pathlib import Path
import sys
import verify_048 as previous
from common_024 import EXE, read, save, sha, run
from pipeline_047 import run as pipeline
from verify_041 import python


def configure(root):
    global ROOT, OUT, LEVEL, PHY
    ROOT = root
    OUT = root / "results"
    LEVEL = OUT / "levels49"
    PHY = OUT / "rmii49"
    previous.configure(root)


def levels():
    python("logic_recovery_049", "--exe", EXE, "--out", LEVEL, "--cam", "--extended")
    python("logic_ports_049", "--input", LEVEL / "system.source.json", "--response", LEVEL / "system.json",
           "--carrier", LEVEL / "claims.json", "--mutate", "--out", LEVEL / "port-evidence.json")
    python("legacy_ports_049", "--input", LEVEL / "claims.source.json", "--response", LEVEL / "claims.json",
           "--mutate", "--out", LEVEL / "claim-evidence.json")


def phy():
    python("rmii_049", "--exe", EXE, "--out", PHY)
    python("rmii_parts_049","--matrix",PHY,"--mutate","--out",PHY/"independent.json")


def matrices():
    previous.matrices()
    previous.old.run_set(OUT,False,domains=True,remap=True)


def delivery():
    previous.delivery()
    python("ddr_remap_transfer_049","--baseline",OUT / "coupon48","--exe",EXE,"--out",OUT / "coupon49")


def gate(version="0.49.0"):
    previous.gate(version)
    v=read(OUT/"validation.json")
    assert sha(EXE)==v["engine"]
    level=read(LEVEL/"summary.json")
    assert not level["qualified"] and not level["measured"]
    assert level["input_domains_preserved"]==level["release_slew_risk"]==8
    assert len(level["mcu_rejected"])==9 and len(level["pair_geometry"])==2
    assert sum(r["parts"] for r in level["boards"])==109
    assert sum(r["nets"] for r in level["boards"])==84
    assert all(r["cam"]["status"]=="consistent" for r in level["boards"])
    assert any(r["electrical_hold"] and r["rise_k"]>30 for r in level["boards"])
    for topic,n in [("port",50),("claim",42)]:
        report=read(LEVEL / (topic+"-evidence.json"))
        assert report["review"]=="MATCH" and len(report["rejections"])>=n
        assert not report["qualified"] and not report["measured"]
    assert not read(LEVEL / "system.json")["recovery"]["ok"]
    v["link_levels"]=level
    results=read(PHY/"summary.json")
    assert results["engine"]==v["engine"] and not results["qualified"]
    independent=read(PHY/"independent.json")
    assert independent["review"]=="MATCH" and not independent["qualified"]
    assert results["package"] and results["drawing"]==dict(parts=31,pins=104,pages=2)
    assert len(results["rejected"])==8 and not results["undervoltage"]["ok"]
    assert set(results["cases"])==set(independent["matrix"])=={
        f"{layers}-{clock}" for layers in (4,6) for clock in ("on_board","external")}
    for key,row in results["cases"].items():
        raw=read(PHY/key/"design.json")
        witness=independent["matrix"][key]
        case=witness["board"]
        assert len(witness["rejections"])>=48 and not case["qualified"]
        assert case["holds"] and case["routing"]["centerline_missing"]==sorted(raw["open"])
        assert row["parts"]==case["parts"] and row["nets"]==case["nets"]
        assert raw["connected"]==row["connected"] and not raw["qualified"]
        for j,step in enumerate(raw["history"]):
            if "budget" in step and step["budget"]!=30000:
                assert step["budget"]==60000 and j>0
                last=raw["history"][j-1]
                assert last["budget"]==30000 and last["placement"]==step["placement"]
                assert len(last["open"])==1
        if raw["ok"]:
            assert row["review"] and case["native_link"]["native_link_ok"]
            assert row["connected"]==row["nets"] and row["cam"]==case["cam"]
            assert case["bypass"]["overlapped_axis_um"]==0
            assert not raw["open"] and not case["routing"]["centerline_missing"]
        else:
            assert raw["open"] or raw["status"]=="link_failed"
    assert results["cases"]["4-on_board"]["review"]
    v["rmii"]=results
    path = OUT/"remap"
    remap = read(path/"summary.json")
    assert remap["exe"]==v["engine"] and remap["baseline"]==sha(OUT/"domains/summary.json")
    assert len(remap["cases"])==sum(s["count"] for s in remap["shards"])==73
    for group in remap["shards"]:
        assert group["digest"]==sha(path/"_shards"/str(group["index"])/"summary.json")
    transfer = read(OUT/"coupon49/summary.json")
    assert transfer["exe"]==v["engine"] and transfer["baseline"]==sha(OUT/"coupon48/summary.json")
    assert len(transfer["cases"])==16
    assert len(remap["guards"])>=13 and len({r["case"] for r in remap["cases"]})==73
    joint=[r for r in remap["cases"] if r["after"]["joint"]]
    best=max(joint,key=lambda r:r["connected"])
    assert best["connected"]>=95 and all(len(r["counterexamples"])==3 for r in remap["cases"])
    v["remap"]=dict(counts=remap["counts"],best=best["case"],connected=best["connected"],transfer=transfer["counts"])
    for folder in (LEVEL, PHY, path, OUT/"coupon49"):
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                v["files"][p.relative_to(ROOT).as_posix()]=sha(p)
    save(OUT/"validation.json",v)


def features():
    previous.old.features()
    levels()


def precision():
    previous.old.precision()
    phy()


configure(Path("build/s49"))
if __name__=="__main__":
    actions={f.__name__:f for f in (previous.old.history,features,delivery,
        matrices,precision,previous.old.ports,previous.field,levels,phy,gate)}
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in (*actions,"all"):
        raise SystemExit("python -B experiments/verify_049.py all|"+"|".join(actions))
    if sys.argv[1]=="all":
        pipeline(ROOT,"0.49.0","verify_049.py",gate)
    else:
        actions[sys.argv[1]]()
