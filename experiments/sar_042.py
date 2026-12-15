"""Public SAR replacement replay. Keep the legacy failure and the candidate
history. Re-read the emitted copper and re-evaluate identical thermal budgets.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
from analog_035 import check, filter_corners, load, save
from cam_022 import verify


ROOT = Path(__file__).resolve().parents[1]


def run(exe, out, key, q, emit=False):
    cmd = [str(exe), "hdi", "-"]
    if emit:
        cmd.extend(["--out", str(out/(key+"-cam"))])
    p = subprocess.run(cmd, cwd=ROOT, input=json.dumps(q).encode(), capture_output=True, timeout=600,
                       env=dict(os.environ, AIEDA_LIBRARY=str(ROOT/"library")))
    ans = json.loads(p.stdout)
    check(p.returncode==0, (key, ans.get("error")))
    (out/(key+".json")).write_bytes(p.stdout)
    return ans


def check_adc(q, result, old):
    adc = "AD7476ABRMZ" if old else "ADS7866IDBVR"
    bypass = "C2012X7R1E105K125AB" if old else "C0805C104K5RACTU"
    schematic = result["schematic"]
    pins = schematic["nets"]
    e = result["electrical"]
    s = e["spi"]
    f = s["sclk_hz"]
    t = 1e9/f
    slot = 1e9/(2*q["rate_hz"])
    check(len(schematic["nc"]) == (4 if old else 0), "NC count")
    pinout = [1,7,8,6,2,3] if old else [1,2,3,4,5,6]
    for n in (1,2):
        c = "U"+str(n)
        check(schematic["bom"][c]==adc and schematic["bom"]["CD"+str(n)]==bypass, "ADC and bypass")
        for net, pin in zip(["VREF","GND","ADC"+str(n),"SCLK","SDATA","CS"+str(n)],pinout):
            check(c+"."+str(pin) in pins[net],"pin "+net)
    if old:
        check(s["capture_edge"]=="falling" and s["quiet_margin_ns"]==slot-15.5*t-36-50, "legacy SPI")
    else:
        check(s["capture_edge"]=="rising" and s["valid_rising_edges"]==[4,15], "frame")
        # Collect ideal transitions separately from the engine. The last rising edge
        # is floating. Payload changes on falls 4 through 15 inclusive.
        fall = [(k-.5)*t for k in range(1,17)]
        rises = [k*t for k in range(1,17)]
        check(s["first_margin_ns"]==fall[0]-55 and s["acquisition_margin_ns"]==fall[2]-643, "acquisition")
        check(s["conversion_margin_ns"]==fall[-1]-fall[2]-3824, "conversion")
        check(s["quiet_margin_ns"]==slot-fall[-1]-60-10, "release")
        check(s["next_bit_setup_available_ns"]==min(rises[k]-fall[k]-140 for k in range(3,15)), "payload setup")
        check(s["hold_available_ns"]==min(fall[k+1]+(7 if k==14 else 10)-rises[k] for k in range(3,15)), "payload hold")
    current = (1.7 if old else .5)
    buf = 2*(85+(.5 if old else 1.))/1000
    pull = 1000*e["reference_v"][1]/(4700*.99*(1-100e-6*50))
    check(abs(e["load_ma"]-(2*current+buf+pull+.2))<1e-10,"load budget")
    check(abs(e["dc"]["adc_tue_v"]-(2 if old else 3.5)*3.3/4096)<1e-12,"TUE")
    for row in result["physical"]["cases"]:
        c = row["conditions"]
        for n in (1,2):
            load = c["loads"][n]
            check(load["sink"]==[f"U{n}.1",f"U{n}.{pinout[1]}"] and abs(load["amps"]*1000-current)<1e-12,
                  "wrong return or load")
        check(abs(sum(c["watts"].values())-c["loads"][0]["amps"]*5.25)<1e-11,"allocated power")
    return {"adc":adc,"volts_in":e["supply_v"],"input_mw":e["input_ma"]*5.25,"rail_load_ma":e["load_ma"],
            "board_dc_v":result["physical"]["dc_with_pair_drop_v"],"spread_k":result["physical"]["spread_rise_k"],
            "single_k":result["physical"]["single_pin_rise_k"]}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--exe",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    args=ap.parse_args()
    exe, out=args.exe.resolve(), args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    legacy=load(ROOT/"examples/acceptance/analog.json") | {"detail":True}
    q=load(ROOT/"examples/acceptance/sar.json")
    check(q==legacy | {"adc_choice":"auto"},"changed public conditions")
    old=run(exe,out,"legacy",legacy,True)
    new=run(exe,out,"selected",q,True)
    check(old["geometry_ok"] and not old["ok"] and old["cam"]=="blocked" and not (out/"legacy-cam").exists(),"baseline loss")
    check(new["ok"] and new["geometry_ok"] and not new["qualified"] and not new["measured"],"selection")
    opts=new["selection"]["candidates"]
    check(len(opts)==2 and opts[0]["key"]==old["key"] and opts[1]["key"]==new["key"], "same board replay")
    check(all(len(row["trials"])==row["attempts"] for row in opts),"missing attempt history")
    check(all(t.get("expanded",0)<=350000 for row in opts for t in row["trials"]),"routing budget")
    power={"legacy":check_adc(q,old,True),"selected":check_adc(q,new,False)}
    filters=filter_corners(load(ROOT/"library/analog/parts.json"),q,new)
    pcb=new["solution"]["board"]
    routes=new["solution"]["routes"]
    check(not new["open"] and not new["dft_missing"] and len(pcb["copper"])==2 and not pcb["planes"], "geometry")
    check(all("at" not in p for p in new["request"]["board"]["parts"]),"preset locations")
    cold={"op":"check","board":pcb,"routes":routes}
    check(run(exe,out,"cold",cold)["ok"],"route replay")
    fab=run(exe,out,"review",dict(op="fabrication_review",design=new))
    check(fab["ok"], fab.get("holds"))
    hd=load(ROOT/"library/hdi/index.json")["entries"] | load(ROOT/"library/hdi/parts23.json")
    cam=verify(out/"selected-cam",pcb,routes,hd)
    check(cam["nets"]==new["nets"] and cam["holes"]==new["vias"],"independent artwork")
    sweep=[]
    for i,row in enumerate(new["physical"]["cases"]):
        for pitch in (1000,500,250):
            cond=row["conditions"] | {"pitch_um":pitch}
            a=run(exe,out,f"grid-{i}-{pitch}",cold | {"op":"rail_audit","conditions":cond})
            check(a["converged"] and abs(a["balance_w"])<1e-6,"residual")
            if pitch==row["conditions"]["pitch_um"]:
                check(abs(a["max_rise_k"]-row["max_rise_k"])<1e-6 and a["ok"]==row["result"]["ok"], "rail replay")
            sweep.append(dict(case=i,pitch_um=pitch,ok=a["ok"],rise_k=a["max_rise_k"],balance_w=a["balance_w"]))
    wrong=run(exe,out,"fallback",q | {"sclk_hz":5000000,"stage":"netlist"})
    check(wrong["adc_mpn"]==power["legacy"]["adc"] and wrong["selection"]["candidates"][1]["status"]=="rejected","rate")
    tight=run(exe,out,"tight",q | {"max_dc_fraction":.001,"stage":"netlist"})
    check(not tight["ok"] and tight["status"]=="no_eligible_converter","tight DC")
    summary=dict(power=power,candidates=opts,cam=cam,filters=filters,sweep=sweep,qualified=False,measured=False)
    save(out/"summary.json",summary)
    print(json.dumps(power))


if __name__=="__main__":
    main()
