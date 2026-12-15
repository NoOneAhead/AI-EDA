"""Public CAN and RS-485 engineering sample. Does not report acceptance."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import re
import subprocess
import sys
import time


def check(value, msg):
    if not value:
        raise ValueError(msg)


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_public(row):
    m = re.fullmatch(
        r"([\d.]+) V ±([\d.]+)% 输入，([\d.]+) V 逻辑两路独立。"
        r"经典 CAN ([\d.]+) Mbit/s、半双工 RS-485 ([\d.]+) Mbit/s，"
        r"分别引出端子并允许独立接入或移除 ([\d.]+) Ω ±([\d.]+)% 终端，"
        r"提供方向控制及上电默认接收状态。", row["requirement"])
    check(m, "unsupported public sentence")
    vin, tol, logic, can, rs, term, delta = map(float, m.groups())
    return dict(op="can485_design", size_um=[round(n*1000) for n in row["size_mm"]],
                layers=row["layers"], supply_v=vin, input_tolerance=tol/100,
                logic_v=logic, can_bps=round(can*1e6), rs485_bps=round(rs*1e6),
                termination_ohm=term, termination_tolerance=delta/100, detail=True)


def topology(data):
    board = data["solution"]["board"]
    nets = data["schematic"]["nets"]
    actual = {}
    for device in board["parts"]:
        for pad, net in device["bind"].items():
            actual.setdefault(net, set()).add(device["id"] + "." + pad)
    check({n: set(pads) for n, pads in nets.items()} == actual, "logical and physical pin sets")
    for net, expected in {
        "VIN": {"JPWR.1", "UP.1", "UP.3", "CIN.1"},
        "CAN_TX": {"JLC.2", "UC.1", "RPC.2"}, "CAN_RX": {"JLC.3", "UC.4"},
        "RS_TX": {"JLR.2", "UR.4", "RPR.2"}, "RS_RX": {"JLR.3", "UR.1"},
        "RS_DIR": {"JLR.4", "UR.2", "UR.3", "RDIR.1"},
        "CAN_H": {"JBC.1", "UC.7", "RTC.1"}, "CAN_L": {"JBC.2", "UC.6", "JTC.2"},
        "CTERM": {"RTC.2", "JTC.1"}, "RS_A": {"JBR.1", "UR.6", "RTR.1"},
        "RS_B": {"JBR.2", "UR.7", "JTR.2"}, "RTERM": {"RTR.2", "JTR.1"},
    }.items():
        check(actual[net] == expected, net)
    check({"UC.2", "UR.5", "UP.2", "RDIR.2", "JPWR.2", "JTEST.2", "JLC.1", "JLR.1",
           "JBC.3", "JBR.3", "CIN.2", "COUT.2", "CC.2", "CR.2"} == actual["GND"], "ground")
    check({"UC.3", "UR.8", "UP.5", "JTEST.1", "COUT.1", "CC.1", "CR.1", "RPC.1",
           "RPR.1"} == actual["V33"], "logic rail")
    check(set(data["schematic"]["nc"]) == {"UC.5", "UC.8", "UP.4"}, "mandatory NC")
    states = data["schematic"]["ratings"]["termination"]["states"]
    check(len(states) == 4 and {(v["can_shunt"], v["rs485_shunt"]) for v in states} ==
          {(x, y) for x in (False, True) for y in (False, True)}, "independent shunts")
    for v in states:
        for channel in ["can", "rs485"]:
            resistance = v[channel+"_local_ohm"]
            enabled = v[channel+"_shunt"]
            check(enabled == (resistance is not None), "shunt open / closed")
            if enabled:
                check(118.8 <= resistance[0] <= resistance[1] <= 121.2, "terminator")
    check(all("at" not in p for p in data["request"]["board"]["parts"]), "input coordinates")
    check(data["default"]["dir_leakage_bound_v"] < data["default"]["vil_max_v"], "direction")
    check(all(v["finished"] >= 250 for r in data["solution"]["routes"] for v in r["vias"]),
          "finished via lower bound")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    root, exe, out = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    sys.path.insert(0, str(root/"experiments"))
    from cam_022 import verify
    lib = root/"library"
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    out.mkdir(parents=True, exist_ok=False)
    data = json.loads((root/"examples/acceptance/public.json").read_text("utf-8"))
    row = next(p for p in data["projects"] if p["id"] == 6)
    original = parse_public(row)
    write(out/"requirement.json", dict(row=row, common=data["common"]))
    times = {}

    def run(tag, q, export=None, error=None):
        write(out/(tag+"-request.json"), q)
        cmd = [exe, "hdi", "-"] + (["--out", export] if export else [])
        before = time.monotonic()
        p = subprocess.run(cmd, input=json.dumps(q).encode(), cwd=root, env=env,
                           capture_output=True, timeout=120)
        (out/(tag+".json")).write_bytes(p.stdout)
        times[tag] = dict(ms=round((time.monotonic()-before)*1000, 3),
                          bytes=len(p.stdout), code=p.returncode)
        value = json.loads(p.stdout)
        if error:
            check(p.returncode != 0 and error in value.get("error", ""), (tag, value.get("error")))
        else:
            check(p.returncode == 0 or value.get("status") == "screen_failed",
                  (tag, value.get("error")))
        return value

    fab = out/"geometry-cam"
    z = run("carrier", original, fab)
    check(z["ok"] and not z["qualified"] and not z["measured"], z["status"])
    topology(z)
    s = z["solution"]
    cold = run("cold", dict(op="check", board=s["board"], routes=s["routes"]))
    check(cold["ok"] and cold["geometry_drc"], "cold route replay")
    hd = json.loads((lib/"hdi/index.json").read_text("utf-8"))["entries"]
    hd.update(json.loads((lib/"hdi/parts23.json").read_text("utf-8")))
    cam = verify(fab, s["board"], s["routes"], hd)
    check(cam["nets"] == z["nets"] and cam["holes"] == s["via"], "CAM replay")
    before = run("raw-routes", dict(op="solve", board=s["board"], solver="guided",
                                    detail=True, board_limit=350000))
    check(before["ok"] and s["via"] <= before["via"] and s["length_um"] <= before["length_um"],
          "cleanup regression")
    tiny = run("summary-query", original | dict(detail=False))
    check(tiny["key"] == z["key"] and "solution" not in tiny, "summary mismatch")
    for name, patch, err in [
            ("overspeed", {"can_bps": 2000000}, "can rating"),
            ("wrong-logic", {"logic_v": 1.8}, "LDO rated input"),
            ("too-tight", {"termination_tolerance": 0.0005}, "terminator tolerance"),
            ("overload", {"screening": dict(can_ma=280, rs485_ma=280,
                                           ambient_c=45, h_w_m2k=10, ldo_iq_ma=0.025)}, "current"),
    ]:
        run(name, original | patch, error=err)

    cases = []
    for pitch, spread in ((1000, False), (1000, True), (500, True)):
        case = dict(can_ma=60, rs485_ma=50, ambient_c=45, h_w_m2k=10, ldo_iq_ma=0.025,
                    pitch_um=pitch, spread_over_leads=spread)
        tag = f"screen-{pitch}-"+("leads" if spread else "point")
        candidate = out/(tag+"-cam")
        report = run(tag, original | dict(screening=case), candidate)
        check(report["solution"]["ok"] and report["key"] == z["key"], "screen geometry")
        expected = report["rise_c"] <= 30 and report["worst_plane_loop_mv"] <= 3.3*30
        check(report["ok"] == expected and candidate.exists() == expected, "screen gate")
        check(len(report["recommended_conditions"]["loads"]) == 3, "physical ports")
        result = report["field"]["result"]
        cases.append(dict(name=tag, status=report["status"], temperature_rise_c=report["rise_c"],
                          plane_loop_mv=report["worst_plane_loop_mv"], hotspot=result["hotspot"],
                          residual=result["thermal"]["residual_inf"], balance_w=result["heat_balance_w"]))
    variant = run("variant", original | dict(size_um=[72000, 46000], can_bps=500000,
                                             rs485_bps=250000))
    check(variant.get("ok") and variant["key"] != z["key"], "second shape")
    topology(variant)
    summary = dict(scope="dual-bus structured engineering sample", qualified=False,
                   measured=False, board=z["key"], attempts=z["trials"], nets=z["nets"],
                   parts=z["parts"], summary_bytes=times["summary-query"]["bytes"],
                   cleanup=z["cleanup"], before_vias=before["via"], after_vias=s["via"],
                   before_um=before["length_um"], after_um=s["length_um"],
                   cold=cold["ok"], cam=cam, screening=cases, times=times, variant=variant["key"],
                   assumptions=z["assumptions"],
                   catalog_sha256=hashlib.sha256((lib/"can485/parts.json").read_bytes()).hexdigest(),
                   executable_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
    write(out/"summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
