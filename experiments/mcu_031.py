"""Reproduce the public MCU engineering probe, never the acceptance harness."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def dump(path, x):
    path.write_text(json.dumps(x, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(row, common, core_ma):
    # The public sentence has a narrow grammar. Reject any unknown clause.
    match = re.fullmatch(
        r"([\d.]+) V ±([\d.]+)% 输入，([\d.]+) V ±([\d.]+)% 输出并可外供 (\d+) mA。"
        r"(\d+) 位 MCU，至少 (\d+) KiB Flash、(\d+) KiB SRAM，外置 (\d+) MHz 晶体，"
        r"SWD、复位、启动选择、状态灯、([一两三])路 UART 和一条 I²C 总线同时可用，"
        r"(\d+) kHz 下总负载 (\d+) pF，上升时间 ≤(\d+) ns。", row["requirement"])
    check(match, "unsupported grammar")
    vin, tol, rail, err, load, bits, flash, ram, clk, num, freq, pf, rise = match.groups()
    width, gap = common["minimum_trace_gap_mm"]
    drill = max(common["min_finished_via_mm"], 0.30)
    board = dict(size=[f"{v}mm" for v in row["size_mm"]], layers=row["layers"],
                 grid="0.125mm", width=f"{width}mm", gap=f"{gap}mm", drill=f"{drill}mm")
    return dict(op="mcu_design", mcu="STM32F103C8T6", board=board, bits=int(bits),
                flash_kib=int(flash), sram_kib=int(ram), uart="一两三".index(num)+1,
                clock_hz=int(clk)*10**6, bus_hz=int(freq)*1000, bus_pf=int(pf),
                rise_ns=int(rise), supply_v=float(vin), rail_v=float(rail),
                input_tolerance=float(tol)/100, output_tolerance=float(err)/100,
                external_ma=float(load), core_ma=core_ma, ambient_c=common["ambient_c"],
                max_rise_c=common["max_temperature_rise_c"],
                max_drop_fraction=common["dc_path_drop_fraction_max"], detail=True)


def check_pins(q, board, erc, lib):
    pins = {x["pin"]: x for x in erc["pins"]}
    ctrl = board["trace"]["mux"]["controller"]
    names = {x["name"]: x for x in pins.values() if x["pin"].split(".")[0] == ctrl}
    hdr = board["trace"]["headers"]
    check(set(hdr) == {"supply", "i2c1", "debug"} | {
        f"uart{i+1}" for i in range(q["uart"])}, "header omission")
    for name, h in hdr.items():
        part = lib / (erc["devices"][h["id"]] + ".json")
        check("2.54mm" in json.loads(part.read_text("utf-8"))["geometry"], "pitch")
        for n, net in enumerate(h["pins"], 1):
            check(pins[f"{h['id']}.{n}"]["net"] == net, f"broken header {name} {n}")
        check(h["pins"][1] == "GND", f"reference {name}")
    power = hdr["supply"]["id"]
    check([pins[f"{power}.{i}"]["role"] for i in range(1, 5)]
          == ["source", "ground", "power_in", "ground_in"], "supply roles")
    check(hdr["supply"]["pins"] == ["VIN", "GND", "VCC", "GND"], "supply polarity")
    units = set()
    for slot in board["trace"]["mux"]["selected"]:
        check(slot["unit"] not in units, "duplicate peripheral")
        units.add(slot["unit"])
        for p in slot["assignments"].values():
            actual = names[p["pin"]]
            check(actual["net"] == p["net"] and actual["role"] == p["role"]
                  and actual["pin"] == f"{ctrl}.{p['pad']}", "assigned physical pin")
    expected = {"PD0": "OSCIN", "PD1": "OSCOUT", "BOOT0": "BOOT0", "PB2": "BOOT1",
                "NRST": "NRST", board["trace"]["extras"]["gpio"]: "STATUS_N"}
    for name, net in expected.items():
        check(names[name]["net"] == net, name)
    for net in ("I2C1_SCL", "I2C1_SDA"):
        check(len(erc["pullups"][net]) == 1, "pulls")
        uid = erc["pullups"][net][0]
        check(erc["devices"][uid] == board["pull_mpn"], "pull mismatch")
        check(pins[uid + ".1"]["net"] == "VCC" and pins[uid + ".2"]["net"] == net, net)
    return sorted(units)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--core-ma", type=float, default=10)
    args = ap.parse_args()
    root, out, exe = args.root.resolve(), args.out.resolve(), args.exe.resolve()
    lib = root / "library"
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    data = json.loads((root / "examples/acceptance/public.json").read_text("utf-8"))
    public = next(row for row in data["projects"] if row["id"] == 2)
    common = data["common"]
    q = inputs(public, common, args.core_ma)
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "input.json", dict(row=public, common=common))
    dump(out / "request.json", q)
    costs = {}
    start = time.monotonic()

    def invoke(name, cmd, text="", require=True):
        before = time.monotonic()
        result = subprocess.run([exe, *cmd], cwd=root, input=text.encode("utf-8"),
                                env=env, capture_output=True,
                                timeout=max(1, common["budget"]["time_s"] - (before-start)))
        costs[name] = dict(elapsed_ms=round((time.monotonic()-before)*1000, 3),
                           exit_code=result.returncode, bytes=len(result.stdout))
        (out / f"{name}.json").write_bytes(result.stdout)
        dump(out / "cost.json", costs)
        payload = json.loads(result.stdout)
        if require:
            check(result.returncode == 0, (name, payload.get("error", payload.get("status"))))
        return payload

    old = dict(version=1, function="mcu", mcu=q["mcu"], board=q["board"],
               supply=q["supply_v"], rail=q["rail_v"],
               interfaces=dict(uart=q["uart"], i2c=1, clock="8MHz", led=1, boot="flash", debug="SWD"))
    dump(out / "legacy.intent", old)
    opts = dict(level="B", detail=True, budget=dict(beam=2))
    base = invoke("legacy", ["design", out / "legacy.intent", json.dumps(opts)])
    text = base["candidates"][0]["source"]
    profile = invoke("legacy-layout", ["profile", "-"], text, require=False)
    cond = dict(bus_f=q["bus_pf"]*1e-12, rise_max_s=q["rise_ns"]*1e-9, reset_fraction=0.7,
                loads=dict(VCC=(q["external_ma"]+args.core_ma)/1000))
    sim = json.dumps(dict(op="review", detail=True, conditions=cond))
    review = invoke("legacy-review", ["sim", "-", sim], text, require=False)
    for name, arg, code in [("bad-ram", dict(sram_kib=512), "E_CONFLICT"),
                            ("bad-rise", dict(rise_ns=1), "E_CONFLICT"),
                            ("bad-arg", dict(unknown=True), "E_QUERY")]:
        e = invoke(name, ["hdi", "-"], json.dumps(q | arg), require=False)
        check(e.get("code") == code and costs[name]["exit_code"] != 0, name)

    run = invoke("carrier", ["hdi", "-", "--out", out / "fab"], json.dumps(q))
    if run.get("status") == "no_candidate":
        check(not run["ok"] and not run["qualified"] and not (out / "fab").exists(),
              "declined design was exported")
        dump(out / "summary.json", dict(status=run["status"], qualified=False, measured=False,
                                        assumed_core_ma=args.core_ma, trials=run["trials"],
                                        mux=run["mux"], total_s=round(time.monotonic()-start, 3)))
        raise SystemExit("No viable carrier. See carrier.json and summary.json for all failures.")
    check(run["ok"] and run["qualified"] is False and run["measured"] is False, "no carrier")
    check(run["caps"] == digest(lib / "mux_caps" / (q["mcu"]+".json")), "capabilities hash")
    pcb = run["design"]
    code = pcb["text"]
    (out / "carrier.board").write_bytes(code.encode())
    check(digest(out / "carrier.board") == run["sha256"], "source hash")
    cam = invoke("cam", ["verify", out / "fab"])
    check(cam["status"] == "pass" and cam["scope"] == "cam_subset" and not cam["release"],
          "CAM audit")
    route = invoke("route", ["profile", "-"], code)
    erc = invoke("erc", ["erc", "-"], code)
    check(erc["status"] == route["status"] == "pass", "board replay")
    check(route["result"]["constraints"]["hard"] == "pass"
          and route["result"]["layers"] == q["board"]["layers"]
          and route["result"]["vias"] == run["selected"]["vias"]
          and route["result"]["length_um"] == run["selected"]["length_um"],
          "geometry replay")
    f = run["pull"]
    units = check_pins(q, pcb | {"pull_mpn": f["mpn"]}, erc, lib)
    rise = math.log(7/3)*f["ohm"]*(1+f["tolerance"])*q["bus_pf"]/1000
    check(math.isclose(f["rise_ns_at_max_r"], rise) and rise <= q["rise_ns"], "rise")
    corners = []
    check(len(run["power"]["endpoints"]) == 2, "missing endpoint")
    for k, x in enumerate(run["power"]["endpoints"]):
        expected_vin = q["supply_v"] * (1 + (2*k-1)*q["input_tolerance"])
        check(x["ambient_c"] == q["ambient_c"][k] and math.isclose(x["vin_v"], expected_vin)
              and math.isclose(x["external_a"]*1000, q["external_ma"])
              and x["vcc_lower_v"] >= q["rail_v"]*(1-q["output_tolerance"])
              and x["drop_v"] <= q["max_drop_fraction"]*q["rail_v"], "power endpoints")
        z = invoke(f"coupled-{k}", ["physics", "-", json.dumps(x["request"])], code)
        check(z["feedback"]["coupled"] and z["metrics"]["rise_k"] <= q["max_rise_c"]
              and math.isclose(z["metrics"]["rise_k"], x["rise_k"], abs_tol=1e-6)
              and math.isclose(z["metrics"]["max_drop_v"], x["drop_v"], abs_tol=1e-8),
              "coupled replay")
        corners.append({key: x[key] for key in ("ambient_c", "vin_v", "drop_v", "rise_k", "vcc_lower_v")})
    test = dict(face="bottom", crown=True, diameter=1200, nets=["VIN", "VCC", "GND"])
    request = dict(op="testplan", detail=True, profile="economy", finish=common["finish"],
                   plating_um=20, test=test)
    dump(out / "process-request.json", request)
    fab = invoke("process", ["manufacture", "-", json.dumps(request)], code, require=False)
    summary = dict(scope="public MCU engineering probe", qualified=False, measured=False,
                   input_sha256=digest(out / "input.json"), exe_sha256=digest(exe),
                   legacy_layout=profile.get("error", profile["status"]),
                   legacy_failed={v["metric"]: v["actual"] for v in review["failures"]},
                   units=units, pull_ohm=f["ohm"], worst_rise_ns=rise,
                   board_sha256=run["sha256"], selected=run["selected"], trials=run["trials"],
                   erc=erc["status"], routed=route["status"], cam=cam["status"],
                   process={k: fab.get(k) for k in ["status", "dft", "dfm", "dfa", "error"]},
                   electrical=run["review"], unknown=pcb["electrical"]["uncovered"],
                   assumed_core_ma=args.core_ma, corners=corners, missing=run["missing"],
                   total_s=round(time.monotonic()-start, 3))
    dump(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    check(fab.get("status") in ("review_required", "pass") and
          {p["net"] for p in fab["plan"]["points"]} == set(test["nets"]),
          "unresolved process failure or power probe coverage")


if __name__ == "__main__":
    main()
