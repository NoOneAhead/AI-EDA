"""Independent checks of runtime outputs and board artwork for v0.31."""
from collections import Counter
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path
import os
from decimal import Decimal
import math
import re
import shutil
import subprocess
import tempfile

from common_024 import read, run, save, sha, enc, EXE
from verify_080 import decode
from verify_050 import check
from verify_stm32 import um

OUT = Path(os.environ.get("CHECK31", "build/s31/results"))
PUBLIC = Path("examples/acceptance/public.json")
SAMPLE = Path("examples/acceptance/mcu.json")


def expect_bad(f):
    try:
        f()
    except AssertionError:
        return
    raise AssertionError("accepted injected corruption")


def gerber(out, spec):
    board = out / "fab"
    bom, nets, pads = decode(board)
    assert len({b["Ref"] for b in bom}) == len(bom)
    expected = {r["pin"]: r["net"] for r in read(board / "erc.json")["pins"]}
    assert len(nets) == len(pads) == len(expected)
    for (ref, pad), net in nets.items():
        k = f"{ref}.{pad}"
        assert k in expected
        assert expected[k] == net or (net.startswith("~") and expected[k] is None), (k, net, expected[k])
    common = read(PUBLIC)["common"]
    rules = tuple(um(v) for v in common["minimum_trace_gap_mm"])
    # Supply widths are an explicit design choice. Signal widths and gaps are from the contract.
    assert um(float(spec["board"]["width"][:-2])) == rules[0]
    assert um(float(spec["board"]["gap"][:-2])) == rules[1]
    assert 300 >= um(common["min_finished_via_mm"])
    cfg = dict(size=tuple(float(x[:-2]) for x in spec["board"]["size"]),
               layers=spec["board"]["layers"], pads=pads,
               rail_nets={"VIN","GND","VCC"}, power_width_um=250, signal_and_gap_um=rules)
    audit = check(board, supplied=cfg)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        copy = Path(temp) / "bad"
        shutil.copytree(board, copy)
        drill = copy / "PTH.drl"
        drill.write_bytes(re.sub(rb"(?m)^X[^\n]*\n", b"", drill.read_bytes(), count=1))
        expect_bad(lambda:check(copy, supplied=cfg))
    for k in (0, 1):
        strict = deepcopy(cfg)
        strict["signal_and_gap_um"] = tuple(v + int(i==k) for i,v in enumerate(rules))
        expect_bad(lambda:check(board, supplied=strict))
    return dict(audit, bom=len(bom), nc=sum(n.startswith("~") for n in nets.values()),
                contract_um=rules, stricter_rejected=True, missing_hole_rejected=True,
                gerbonara=version("gerbonara"), shapely=version("shapely"))


def carrier(path):
    demo = read(SAMPLE)
    public = read(PUBLIC)
    row = next(x for x in public["projects"] if x["id"]==2)
    assert row["requirement"] == demo["text"]
    assert row["layers"] == demo["board"]["layers"]
    assert row["size_mm"] == [float(x[:-2]) for x in demo["board"]["size"]]
    assert all(demo[k]==public["common"][src] for k,src in (
        ("ambient_c","ambient_c"),("max_rise_c","max_temperature_rise_c"),
        ("max_drop_fraction","dc_path_drop_fraction_max")))
    direct = read(path / "carrier.json")
    assert read(path / "summary.json")["exe_sha256"] == sha(EXE)
    expected = read(path / "request.json")
    brief = run(dict(demo,detail=True))
    assert brief["intent"].keys()==expected.keys()
    for k,v in expected.items():
        actual = brief["intent"][k]
        if k=="board":
            assert actual.keys()==v.keys()
            for item in v:
                if isinstance(v[item], str) and v[item].endswith("mm"):
                    assert actual[item].endswith("mm") and Decimal(actual[item][:-2])==Decimal(v[item][:-2])
                else:
                    assert actual[item]==v[item]
        else:
            assert math.isclose(actual, v, rel_tol=0, abs_tol=2*math.ulp(v)) if isinstance(actual,float) else actual==v, (k,v,actual)
    assert brief["sha256"]==direct["sha256"]==sha(path/"carrier.board")
    summary = run(demo)
    assert summary["sha256"] == direct["sha256"] and summary["qualified"] is False
    assert len(enc(summary))<=2048 and "design" not in summary
    rejects = {}
    for key,wrong in (("16 KiB","90 KiB"),("复位","复位、隔离"),("300 ns","300 V"),("两路","三十路")):
        bad=run(dict(demo,text=demo["text"].replace(key,wrong)),strict=False)
        assert bad.get("error") or bad["ok"] is False
        rejects[wrong] = bad.get("error") or bad["rejected"]
    with tempfile.TemporaryDirectory(dir=path) as temp:
        dest=Path(temp)/"refused"
        hot=run(dict(demo,core_ma=50,detail=True),dest)
        assert not hot["ok"] and not dest.exists()
        trials=hot["rejected"][0]["reason"]["trials"]
        assert trials and all("rise_k" in item["error"] for item in trials)
    return dict(request=sha(SAMPLE), summary=summary, compact_bytes=len(enc(summary)),
                rejected=rejects, hot_core_ma=50, hot_trials=trials, cam=gerber(path,demo))


def extended(path):
    # Compare legacy overlay implementation, independent measurements and Rust.
    data=read(path/"candidate.json")
    review=run(dict(data, op="qualify_parts", coverage=True, detail=True))
    assert not review["ok"] and not review["summary"]["qualified"]
    assert review["summary"]["coverage"]["sha256"]==sha("library/coverage/lands.json")
    rows={(r["board"],r["ref"]):r for r in review["rows"]}
    old={(r["board"],r["ref"]):r for r in read(path/"after.json")["rows"]}
    assert rows.keys()==old.keys()
    evidence={(r["board"],r["ref"]):r for r in read(path/"after-independent.json")}
    expanded=[]
    for k,row in rows.items():
        assert row["identity"]==old[k]["identity"]
        assert row["ratings"]=="UNKNOWN"
        if row["geometry"]!=old[k]["geometry"]:
            assert row["geometry"]=="PASS" and old[k]["geometry"]=="UNKNOWN"
            assert evidence[k]["land_fits"] and evidence[k]["mpn"]==row["mpn"]
            expanded.append(k)
    assert len(expanded)==1
    return dict(candidate=sha(path/"candidate.json"), expanded=expanded, geometry=Counter(r["geometry"] for r in rows.values()),
                identity=Counter(r["identity"] for r in rows.values()), readback=sha(path/"readback.json"))


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    summary = dict(engine=sha(EXE), request=sha(PUBLIC))
    summary["carrier"]=carrier(OUT/"mcu")
    for label in ("original","alternative"):
        summary[label]=extended(OUT/"evidence"/label)
    copper = read(OUT/"rc.json")
    assert copper["executable_sha256"]==sha(EXE)
    brief=run(dict(read("examples/acceptance/brief.json"),feedback=dict(temp_c=30,plating_um=20)))
    assert brief["selected"]["feedback"]["ok"] and len(enc(brief))<=2048
    assert brief["selected"]["gain"] != brief["selected"]["ideal_gain"]
    summary["brief"]=dict(response_bytes=len(enc(brief)),selected=brief["selected"])
    summary["copper"]=dict(solves=sum(r["solves"] for r in copper["results"].values()),
                           counterexamples=copper["counterexamples"])
    save(OUT/"integration.json",summary)
    print(summary["carrier"]["cam"],summary["original"]["geometry"],summary["alternative"]["geometry"])


if __name__=="__main__":
    main()
