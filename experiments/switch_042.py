"""Exercise converter loss sensitivity and check routed branches independently."""
from pathlib import Path
import subprocess
import sys
import json
import math
from common_024 import EXE, read, run, save, sha



def compare(a,b):
    # Numerical reproducibility of two independent solver runs, including
    # serialize/parse. Iteration history may vary; decisions must match exactly.
    for key in ["ok","converged","pitch_um","status","board","level","potential_reference"]:
        assert a[key]==b[key],key
    assert a["hotspot"][:2]==b["hotspot"][:2]
    assert a["port_volts"].keys()==b["port_volts"].keys()
    delta=dict(k=max(abs(a["hotspot"][2]-b["hotspot"][2]),abs(a["max_rise_k"]-b["max_rise_k"])),
               w=abs(a["copper_w"]-b["copper_w"]),
               v=max(abs(x-b["port_volts"][k]) for k,x in a["port_volts"].items()),
               mv=0.,iterations=[a["iterations"],b["iterations"]])
    for left,right in zip(a["terminals"],b["terminals"],strict=True):
        assert left.keys()==right.keys()
        for k,x in left.items():
            y=right[k]
            if k.endswith("_mv"):
                assert (x>=0)==(y>=0)
                delta["mv"]=max(delta["mv"],abs(x-y))
            elif k=="actual_v":
                delta["v"]=max(delta["v"],abs(x-y))
            else:
                assert x==y,k
    assert max(abs(x["balance_w"]) for x in (a,b))<1e-7
    assert delta["k"]<1e-6 and delta["w"]<1e-9 and delta["mv"]<1e-6 and delta["v"]<1e-9,delta
    return delta


def sensitivity(folder, selected):
    base=read("examples/acceptance/can485.json")
    base["detail"]=True
    rows=[]
    files=[]
    original=None
    revised=None
    specs=[(.70,False,500),(.80,False,500),(.85,False,500),(.90,False,500),(.95,False,500),
           (.90,True,500),(.90,True,1000),(.90,True,250)]
    for eta,local,pitch in specs:
        label=f"{round(eta*100)}-{'star' if local else 'direct'}-{pitch}"
        root=folder/label
        q=dict(base,buck_efficiency=eta,local_pickup=local,screening=dict(base["screening"],pitch_um=pitch))
        save(root/"request.json",q)
        d=run(q,root/"blocked",strict=False)
        save(root/"result.json",d)
        files.append(root/"result.json")
        assert d["status"]=="converter_review_required" and not d["qualified"] and not d["ok"]
        assert not (root/"blocked").exists()
        s=d["solution"]
        assert s["ok"] and not s["open"] and s["connected"]==d["nets"]==15
        assert d["conversion"]["loaded_accuracy"] is None
        assert d["conversion"]["efficiency_assumed"]==eta and d["conversion"]["evidence"]=="sensitivity_only"
        assert all("at" not in x for x in d["request"]["board"]["parts"])
        if local:assert len(d["local_sense"]["branches"])==4
        if original is None:original=s
        if local and revised is None:revised=s
        ref=revised if local else original
        assert s["board"]==original["board"] and s["routes"]==ref["routes"]
        v=run(dict(op="check",board=s["board"],routes=s["routes"]))
        assert v["ok"] and not v["open"]
        port=d["recommended_conditions"]
        assert d["coupled"]["pitch_um"]==pitch and d["coupled"]["converged"]
        recalc=run(dict(op="rail_audit",board=s["board"],routes=s["routes"],conditions=port,detail=True),strict=False)
        delta=compare(d["coupled"],recalc)
        assert abs(recalc["balance_w"]) < 1e-7
        watts=sum(port["watts"].values())
        expected=sum(x["amps"] for x in port["loads"][1:])*max(d["supply"])/eta
        assert math.isclose(watts,expected,rel_tol=1e-9)
        assert d["conditional_screen"] == (d["field"]["within_limits"] and recalc["ok"])
        row=dict(replay_delta=delta,name=label,board=d["key"],via=s["via"],um=s["length_um"],watts=watts,
            field_k=d["rise_c"],coupled_k=recalc["max_rise_k"],conditional=d["conditional_screen"],
            balance_w=recalc["balance_w"],iterations=recalc["iterations"],digest=sha(files[-1]))
        print(row,flush=True)
        rows.append(row)
    assert rows[2]["field_k"]<30<rows[2]["coupled_k"] and not rows[2]["conditional"]
    assert rows[3]["conditional"] and rows[5]["conditional"]
    assert original["via"]-revised["via"]==4
    edited={a["net"] for a,b in zip(original["routes"],revised["routes"],strict=True) if a!=b}
    assert edited=={"V33","GND"}
    checks={}
    for name,q in [("no_converter",dict(base,local_pickup=True)),("low",dict(base,buck_efficiency=.49)),
                   ("uncoupled",dict(base,buck_efficiency=.9,screening=dict(base["screening"],coupled=False))),("unity",dict(base,buck_efficiency=1.)),("no_load_model",dict(base,buck_efficiency=.90,screening=None))]:
        error=run(q,strict=False)
        assert "error" in error or not error.get("conditional_screen",False)
        checks[name]=error.get("error",error.get("status"))
    command=[sys.executable,"-B","experiments/thermal_parts_042.py","--parts","library/thermal_parts/parts.json","--copper"]
    for file in [*files,selected]: command.extend(["--assembly",file])
    x=json.loads(subprocess.check_output(command))
    save(folder/"audit.json",x)
    assert len(x["injections_rejected"])>=19
    assert len(x["assemblies"])==len(specs)+1
    for (_,local,_),a in zip(specs,x["assemblies"][:-1],strict=True):
        assert a["top_copper"]["vos_local"]==local
        assert a["top_copper"]["ep_star_single_escape"]==local
        if local:assert len(a["copper_faults_detected"])>=3
    result=dict(engine=sha(EXE),cases=rows,rejected=checks,edited=sorted(edited),
        measured=False,qualified=False,assumptions="Prescribed conversion efficiency, aggregate heat and independent DC loads")
    save(folder/"summary.json",result)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:raise SystemExit("switch_042.py OUT ADC_SELECTED")
    sensitivity(Path(sys.argv[1]),Path(sys.argv[2]))
