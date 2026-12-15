"""Public simultaneous MCU, ADC and network synthesis with independent corners.

Keep coarse and more constrained layouts. Successful placement says nothing
about the switch loops, impedance, ADC accuracy, routing or a fabricated board.
"""
import argparse
from decimal import Decimal as D
import itertools
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def execute(exe, req, error=False):
    result = subprocess.run([str(exe), "hdi", "-"], input=json.dumps(req).encode(),
                            capture_output=True, check=False)
    data = json.loads(result.stdout)
    if error:
        require(result.returncode and data.get("status") == "error", "invalid request accepted")
    else:
        require(result.returncode == 0, data)
    return data, len(result.stdout)


def corners(req, result):
    """Independent enumeration at FS. The product bound may be slightly wider."""
    src = D(str(req.get("source_max_ohm", 100)))
    fs = D(str(req["input_v"][1]))
    dt = max(abs(D(req["ambient_c"][0])-20), abs(D(req["ambient_c"][1])+D(req["max_rise_k"])-20))
    tcr = dt * D("0.000025")
    multiplier = [(1 + sign * D(".001")) * (1 + sign*tcr) for sign in (-1, 1)]
    ref = D("0.0005") + D("0.000006") * 165 + D(".000015") * D("8.5") + D("0.00003") * 10
    ratio = D(49900)/50900
    worst = D(0)
    headroom = D(3)
    count = 0
    for ra, rb, source, ref_sign, leak, code in itertools.product(
            multiplier, multiplier, [D(0), src], [-1, 1], [D("-1e-6"), D("1e-6")], [-4, 4]):
        a = 1000*ra + source
        b = 49900*rb
        pin = (fs/a + leak) / (1/a + 1/b)
        reference = 3*(1+ref_sign*ref)
        ideal = 4096*pin/reference
        reported = (ideal+code) * 3/4096/ratio
        headroom = min(headroom, reference-pin)
        worst = max(worst, abs(reported/fs-1))
        count += 1
    a = result["adc"]
    require(D(str(a["scaled_error_fraction"])) + D("1e-12") >= worst, "missed ADC corner")
    require(D(str(a["headroom_v"])) <= headroom + D("1e-12"), "missed saturation")
    require(abs(D(str(a["raw_nominal_error_fraction"])) - (1-ratio)) < D("1e-12"), "raw gain")
    require(a["raw_nominal_ok"] is False, "raw divider hidden")
    if worst > D(str(req["adc_error"])) or headroom <= 0:
        require(not a["conditional_ok"], "unjustified ADC pass")
    return dict(cases=count, max_static_fraction=float(worst), headroom_v=float(headroom),
                rust_bound=a["scaled_error_fraction"], conditional_ok=a["conditional_ok"])


def inspect(req, result):
    for k in ("qualified", "routed", "measured", "release"):
        require(result[k] is False, k)
    sch = result["schematic"]
    board = result["request"]["board"]
    require(not any("at" in p for p in board["parts"]), "preassigned placement")
    by_id = {p["id"]: p for p in board["parts"]}
    expected = {pin: n for n, pins in sch["nets"].items() for pin in pins}
    bound = {p["id"] + "." + k: v for p in board["parts"] for k, v in p["bind"].items()}
    require(expected == bound and not set(bound).intersection(sch["nc"]), "terminal binding")
    require(len(expected) == sum(map(len, sch["nets"].values())), "duplicate terminal")
    require(len(by_id["U1"]["package"]["sites"]) >= req["min_balls"], "array size")
    mux = sch["mux"]["assigned"]
    require(len(set(x["ball"] for x in mux.values())) == len(mux), "shared ball")
    require(not mux["VBUS_S"]["otg_hardware_vbus_enabled"], "PA9 mode")
    require(all(bound["U1." + v["ball"]] == k for k, v in mux.items()), "AF binding")
    require(len({mux["ADC" + str(i)]["channel"] for i in range(1, req["channels"]+1)}) == req["channels"], "ADC mux")
    require(len(by_id["UPHY"]["package"]["lands"]["25"]["vip_um"]) == 9, "EP holes")
    require(sum("pth_um" in v for v in by_id["JETH"]["package"]["lands"].values()) == 10, "jack drill")
    require([bound[k] for k in ("JPWR.1","JPWR.2","LA.2","LB.2","FE.2","UREF.6")] ==
            ["VIN","GND","V5","V33","E33","VREF"], "power domains")
    require(all(len(sch["nets"][n]) == 3 for n in ("TX_P","TX_N","RX_P","RX_N","DP","DM")), "termination taps")
    require([by_id[k]["mpn"] for k in ("RH", "RMC", "RPH")] == ["TNPW040233R0DEED"] * 3,
            "unsupported 0.1 percent option")
    if result["usb_port"] == "micro_b":
        usb = by_id["JUSB"]["package"]
        require(len(usb["sites"]) == 11 and usb["route_exclusion_um"], "Micro-B exclusion")
        require({"JUSB.4","JUSB.8","JUSB.9"}.issubset(sch["nc"]), "mechanical NC")
    if req["stage"] == "place":
        require(result["placed"] and result["placement"]["ok"], result.get("error", "placement"))
        physical = {p["id"]+"."+k: v for p in result["placement"]["board"]["parts"]
                    for k,v in p["bind"].items()}
        require(expected == physical, "physical terminal")
    return len(bound)+len(sch["nc"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=os.getenv("AIEDA_EXE", "aieda"))
    ap.add_argument("--out", type=Path, default=ROOT/"build/ether-040")
    ap.add_argument("--netlist-only", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    req = json.loads((ROOT/"examples/acceptance/ether.json").read_text(encoding="utf-8"))
    report = {"placements":{}, "sensitivity":{}, "rejections":{}, "qualified":False}
    for policy, connector in itertools.product(("initial", "distributed", "edge"), ("micro_b", "micro_ab")):
        key = connector+"-"+policy
        r = dict(req, placement_policy=policy, usb_port=connector, stage="netlist" if args.netlist_only else "place")
        start = time.perf_counter()
        data, size = execute(args.exe, r)
        elapsed = round(1000*(time.perf_counter()-start), 2)
        save(args.out/(key+".json"), data)
        terminals = inspect(r, data)
        report["placements"][key] = dict(components=data["parts"], nets=data["nets"], terminals=terminals,
                                         status=data["status"], tried=data.get("placement", {}).get("tried"),
                                         revision=data["revision"], ms=elapsed, bytes=size)
    for key, override in {"ordinary":{}, "stiff":{"source_max_ohm":0},
                          "high_source":{"source_max_ohm":1000}, "undersampling":{"sps":5000},
                          "subset":{"can_bps":500000,"channels":4}}.items():
        r = dict(req, **override)
        d, _ = execute(args.exe, r)
        inspect(r, d)
        report["sensitivity"][key] = corners(r,d)
        require(d["adc"]["conditional_ok"] == (key not in ("high_source","undersampling")), key)
    for k,v in {"can_bps":1100000,"channels":9,"adc_bits":16,"min_balls":217,"sps":0,
                "usb_port":"host","layers":6,"swd":False,"ethernet_mbps":1000}.items():
        d, _ = execute(args.exe, dict(req, **{k:v}), True)
        report["rejections"][k] = d["error"]
    data, n = execute(args.exe, dict(req, detail=False))
    require(n < 2048 and "request" not in data and "schematic" not in data, "summary cost")
    report["compact_bytes"] = n
    save(args.out/"report.json", report)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
