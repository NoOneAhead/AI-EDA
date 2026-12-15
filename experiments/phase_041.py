"""Offline phase bridge. Reconstruct the threshold box and continuous-time RC
delay independently from the selected component values. Never touch hardware.
"""
import argparse
from decimal import Decimal as D, getcontext
from itertools import product
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
getcontext().prec = 42


def check(ok, name):
    if not ok:
        raise AssertionError(name)


def run(exe, q, invalid=False):
    p = subprocess.run([str(exe), "hdi", "-"], input=json.dumps(q).encode(), capture_output=True)
    x = json.loads(p.stdout)
    if invalid:
        check(p.returncode and x.get("status") == "error", "accepted invalid input")
    else:
        check(p.returncode == 0 and x.get("ok"), x.get("error", x.get("status")))
        check(not x["release"] and not x["qualified"] and x["selected"]["status"] == "BLOCKED", "release")
    return x, len(p.stdout)


def close(actual, expected):
    check(abs(D(str(actual)) - expected) < D("1e-11"), (actual, expected))


def verify(d, q):
    # SBOSA24D pp.8–9,27. Independent source constants at the published 0..75 C envelope.
    # Exercise both signs of assembly tolerance and TCR separately.
    total = 0
    dv = D("1.65")*(D(".0015")+50*D(".000020")) + D(".000150")*D(".198")
    drift = D(".000025")*55
    pct = D(".001")
    low = (1-pct)*(1-drift)
    high = (1+pct)*(1+drift)
    for opt in d["review"]["alternatives"]:
        a, b = map(lambda x: D(str(x)), opt["divider_ohm"])
        drop = D(".2")*(D("1.65")+dv)/(a*low+1/(1/(b*low)+1/D(120000)))
        vals = []
        for tx, ty, ux, uy, shunt, sign, oc in product([-1,1],repeat=7):
            top = a*(1+pct*tx)*(1+drift*ux)
            bot = b*(1+pct*ty)*(1+drift*uy)
            g = 1/bot + (1/D(120000) if shunt > 0 else 0)
            v = (D("1.65") + sign*(dv+drop))/(1+top*g)
            vals.append(v*(1+D(".10")*oc)*D("2.5")/D(".15"))
        close(opt["threshold_a"][0], min(vals))
        close(opt["threshold_a"][1], max(vals))
        total += len(vals)
    sel = d["selected"]
    error = (6*(D(".004")+50*D(".000050")+D(".005"))
             + (D(".003")+50*D(".000040")+D(".0033"))/D(".15")
             + D(".045")*D(".198") + D(".016"))
    close(sel["error_screen_a"], error)
    sense = D(str(sel["trip_a"][1]))
    step = D(str(q["trip_a"]))
    front_ns = -(1-sense/step).ln()
    rsink = D(".2")/D(".003")
    rpull = 24900*high
    ratio = rsink/(rsink+rpull)
    tau_ns = 50/(1/rsink+1/rpull)*D(".001")
    clear_ns = tau_ns*((1-ratio)/(D(".30")-ratio)).ln()
    gate_ns = D("4.23")*(33*D("1.005")*(1+drift)+D("1.6")+1)*D(8).ln()
    delay = D("4.1") if sel["enable_and_pwm_inhibit"] else D(1500)
    continuous = front_ns+250+clear_ns+42+delay+30+gate_ns
    ns_error = abs(1000*D(str(sel["gate_off_screen_us"]))-continuous)
    check(ns_error < 6, ("discrete RC error ns", ns_error))
    signals = d["schematic"]["nets"]
    rows = d["review"]["dynamic"]["rows"]
    for x in "UVW":
        check(set(["AI"+x+".7","FF.1","UMLOG.1","UMDRV.1","UMBUS.1"]) <= set(signals["CLEAR_N"]), x)
        check("UD"+x+".6" in signals["ARMED"], x)
        modes = {r["mode"]:r for r in rows if r["channel"]==x}
        for mode in ("clear_open","latch_stuck","oe_stuck","stuck_mid"):
            check(modes[mode]["conditional"] == "FAIL", mode)
        for mode in ("pull_open","open"):
            check(modes[mode]["conditional"] == "UNKNOWN", mode)
    for k in ("U","V","W"):
        for role in ("positive","negative"):
            row = next(r for r in rows if r["id"]==k+"."+role)
            check(row["latched"] and row["enabled"] is False, row["id"])
    return {"threshold_corners":total, "closed_form_ns":float(continuous), "abs_error_ns":float(ns_error),
            "fault_counts":sel["faults"],"revision":d["revision"],"parts":d["parts"],"nets":d["nets"]}


def save(p, d):
    p.write_text(json.dumps(d,ensure_ascii=False,sort_keys=True)+"\n",encoding="utf8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe",type=Path,default=os.environ.get("AIEDA_EXE", ROOT/"target/release/aieda.exe"))
    ap.add_argument("--out",type=Path,default=ROOT/"build/phase041")
    a = ap.parse_args()
    a.out.mkdir(parents=True,exist_ok=True)
    q = json.loads((ROOT/"examples/acceptance/phase.json").read_text(encoding="utf8"))
    summary = {"variants":{}, "rejected":{}, "qualified":False}
    for key,over in (("initial",{"policy":"initial"}),("search",{}),("slow_release",{"delay_logic":True})):
        req = dict(q,stage="place",**over)
        d,_ = run(a.exe,req)
        check(d["placed"] and not d["routed"], "placement")
        save(a.out/(key+".json"), d)
        save(a.out/(key+"-arrange.json"), d["request"])
        summary["variants"][key] = verify(d,req)
        check(d["selected"]["functional_step_screen"] == (key!="initial"), "step proxy")
        check(d["review"]["nominal_window_a"]["strict_overlap"] is False, "impossible window")
        if key == "slow_release":
            check(set(d["schematic"]["nets"]["CTLOG"])=={"UMLOG.4","RTRIP.1"}, "CT resistor")
        if key=="search":
            compact,n = run(a.exe,dict(q, detail=False))
            check(n<2048 and "request" not in compact and d["revision"]==compact["revision"], "compact")
            summary["compact_bytes"] = n
    other,_=run(a.exe,dict(q,trip_a=10))
    check(other["selected"]["divider_ohm"]!=compact["selected"]["divider_ohm"],"threshold search")
    tight,_=run(a.exe,dict(q,shutdown_us=.1,error_a=.05,external_dead_ns=10))
    check(not tight["selected"]["functional_step_screen"] and tight["selected"]["error_margin_a"]<0
          and tight["selected"]["dead_margin_ns"]<0, "false closure")
    summary["tight"] = tight["selected"]
    summary["higher_trip"] = other["selected"]
    for k,v in dict(phase_rms_a=-1,vin_v=[20,40],pwm_inputs=3,pwm_v=5,policy="bypass",layers=2,
                    duty_max=1,range_a=9,stage="power_on",write=True).items():
        d,_=run(a.exe,dict(q,**{k:v}),invalid=True)
        summary["rejected"][k]=d["error"]
    save(a.out/"report.json",summary)
    print(json.dumps(summary,ensure_ascii=False))


if __name__=="__main__":
    main()
