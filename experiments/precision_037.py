"""Public precision ADC replay, fault tests and paired supply return checks."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False)+"\n", "utf8")


def verify_power(case, result, book):
    loads = case["loads"]
    inj = {}
    pin_net = {p: k for k, terms in result["schematic"]["nets"].items() for p in terms}
    for load in loads:
        for i in (0, 1):
            a, z = load["source"][i], load["sink"][i]
            check(a != z and pin_net[a] == pin_net[z] and (pin_net[a] == "GND") == bool(i),
                  "invalid supply terminals")
            amps = load["amps"] * (1 if i else -1)
            inj[a] = inj.get(a, 0) - amps
            inj[z] = inj.get(z, 0) + amps
    eq = lambda a, b: math.isclose(a, b, abs_tol=1e-12)
    ref = book["interfaces"]["reference"]
    iq = ref["iq_max_ma"]/1000 + ref["enable_ua_max"]/1e6
    check(all(eq(inj[f"UR.{n}"], iq/4) for n in (3, 4, 5, 8)), "ground split")
    check(eq(-inj["UR.6"], .004), "sense secondary current")
    check(eq(inj["UR.7"]+inj["UR.6"], -inj["U1.30"]), "reference load")
    check(eq(-inj["UR.2"]-inj["UR.1"], iq-inj["U1.30"]), "internal current double count")
    check(eq(math.fsum(inj.values()), 0), "net balance")
    check(eq(inj["JPWR.1"], -inj["JPWR.2"]), "source balance")
    check(eq(inj["JPWR.1"]*result["electrical"]["supply_v"][1],
             math.fsum(case["watts"].values())), "heat balance")
    return dict(current_a=inj["JPWR.1"], reference_ground_each_a=iq/4, branches=len(loads))


def offsets(result, rail, q):
    v = rail["port_volts"]
    b = result["budget"]
    e = result["electrical"]
    # Port potentials from different nets have independent zero points.
    # Only form a difference within one net before combining terms.
    ground = math.fsum(v[f"UR.{n}"] for n in (3, 4, 5, 8))/4
    ref_v = (v["U1.30"]-v["UR.6"])-(v["U1.29"]-ground)
    com = [v[f"J{i+1}.2"]-v["U1.1"] for i in range(q["channels"])]
    rf = e["reference"]
    delta = rf["static_ppm"]*1e-6 + rf["required_mv_pp"]*.001/rf["v"]
    g = e["converter"]["gain_fraction"]
    extra = abs(ref_v)/rf["v"]
    worst_uv = 1e6 * max(map(abs, com))
    # Start with the analytic bound B = N / (1-d). Increase numerator
    # and denominator independently by the observed supply and return terms.
    charged = (b["conditional_mv"]*(1-delta)+1000*q["input_v"][1]*extra
               + worst_uv*.001*(1+g))/(1-delta-extra)
    return dict(ref_uv=ref_v*1e6, input_return_uv=[p*1e6 for p in com],
                force_sense_uv=(v["UR.7"]-v["UR.6"])*1e6, charged_mv=charged,
                conditional_remaining_mv=q["max_input_error_mv"]-charged,
                rise_k=rail["max_rise_k"], converged=rail["converged"],
                mesh_qualified=rail.get("mesh_qualified"), qualified=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--library", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--rail-exe", type=Path, help="optional independent rail-audit build")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root, out, exe = args.root.resolve(), args.out.resolve(), args.exe.resolve()
    lib = (args.library or root/"library").resolve()
    rail_exe = (args.rail_exe or exe).resolve()
    out.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(root/"experiments"))
    from cam_022 import verify
    book = read(lib/"precision/parts.json")
    hd = read(lib/"hdi/index.json")["entries"] | read(lib/"hdi/parts23.json")
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    costs = {}

    def run(tag, q, export=None, reject=None):
        binary = rail_exe if q["op"] == "rail_audit" else exe
        cmd = [binary, "hdi", "-"] + (["--out", export] if export else [])
        save(out/(tag+"-request.json"), q)
        start = time.monotonic()
        p = subprocess.run(cmd, cwd=root, input=json.dumps(q).encode(), env=env,
                           capture_output=True, timeout=300)
        costs[tag] = dict(ms=round(1000*(time.monotonic()-start), 3),
                          bytes=len(p.stdout), code=p.returncode)
        (out/(tag+".json")).write_bytes(p.stdout)
        z = json.loads(p.stdout)
        if reject:
            check(p.returncode != 0 and reject in z.get("error", ""), (tag, z.get("error")))
        else:
            check(p.returncode == 0, (tag, z.get("error")))
        return z

    public = read(root/"examples/acceptance/public.json")
    row = next(x for x in public["projects"] if x["id"] == 3)
    save(out/"requirements.json", dict(common=public["common"], task=row))
    q = read(args.input or root/"examples/acceptance/precision.json")
    check([1000*x for x in row["size_mm"]] == q["size_um"] and q["layers"] == row["layers"],
          "board area")
    q.update(stage="route", detail=True)
    z = run("result", q)
    check(z["geometry_ok"] and not z["open"] and not z["dft_missing"], "geometry")
    check(not z["qualified"] and not z["measured"] and not z["guaranteed"] and
          not z["reference"]["ripple_verified"] and z["reference"]["board_ripple_mv_pp"] is None
          and z["acceptance"] == "unknown", "overclaim")
    check(not any("at" in part for part in z["request"]["board"]["parts"]), "seeded")
    s = z["solution"]
    check(z["connected"] == z["nets"] and s["board"]["planes"]["2"] == "GND", "connectivity")
    netlist = q | {"stage": "netlist"}
    check(run("bits17", netlist | {"min_bits": 17})["bits"] > 16, "resolution")
    check(run("two", netlist | {"channels": 2})["parts"] == z["parts"]-6, "bank scaling")
    check(run("dual-legacy", read(root/"examples/acceptance/analog.json") |
              {"stage": "netlist"})["ok"], "legacy acquisition")
    packet = dict(board=s["board"], routes=s["routes"], detail=True)
    check(run("cold", packet | {"op": "check"})["ok"], "cold opens")
    cold = run("export", packet | {"op": "power_access", "repair": False}, out/"cam")
    check(cold["ok"] and cold["key"] == z["key"] and cold["board"] == s["board"] and
          cold["routes"] == s["routes"], "replay mutation")
    cam = verify(out/"cam", s["board"], s["routes"], hd)
    case = z["recommended_conditions"]
    power = verify_power(case, z, book)
    dc = {}
    for refinement in (1, 4):
        op = packet | dict(op="rail_audit", conditions=case | dict(plane_refinement=refinement))
        rail = run("dc"+str(refinement), op)
        check(rail["converged"] and rail["board"] == z["key"], "power replay")
        dc[str(refinement)] = offsets(z, rail, q)
    faults = {
        "min_bits": (25, "precision limits"), "channels": (5, "precision limits"),
        "rate_hz": (200, "multiplexed rate"), "logic_v": (5, "precision limits"),
        "supply_v": (5.1, "precision supply"), "ambient_c": ([0, 56], "precision limits"),
        "sclk_hz": (11e6, "SPI timing"), "input_v": ([0, 4.25], "precision limits"),
        "layers": (2, "precision stage"), "source_ohm": (-1, "precision limits"),
        "pass_hz": (100, "unknown field")
    }
    for field, (v, reason) in faults.items():
        run("bad-"+field, netlist | {field: v}, reject=reason)
    run("bad-direct", q, out/"reject", "direct export")
    for field, v in {"max_input_error_mv": .4, "source_ohm": 40000}.items():
        check(run("fail-"+field, netlist | {field: v})["status"] == "conditional_budget_exceeded",
              "unsafe margin")
    ev = dict(status=z["status"], guaranteed=False, acceptance="unknown", key=z["key"],
              trial_history=z["trials"], vias=z["vias"], length_um=z["length_um"],
              budget=z["budget"], power=power, dc=dc, cam=cam, rejected=len(faults)+3, costs=costs)
    save(out/"evidence.json", ev)
    print(json.dumps(ev, ensure_ascii=False))


if __name__ == "__main__":
    main()
