"""Replay a mixed passive acquisition board, compare rail meshes and cold CAM."""
import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import subprocess
import time

from precision_037 import check, read, save, verify_power


def energy(z, library):
    case = z["recommended_conditions"]
    leads = {f"J{n}.1" for n in range(1, z["channels"] + 1)}
    base = [x for x in case["loads"] if x["source"][0] not in leads]
    pin_w = {p: w for p, w in case["watts"].items() if not p.startswith(("XS", "XT", "XB"))}
    result = verify_power(case | dict(loads=base, watts=pin_w), z,
                          read(library / "precision/parts.json"))
    external_w = []
    for n, row in enumerate(z["frontend"], 1):
        sel = row["selected"]
        cur = sel["kind"] == "loop_4_20ma"
        parts = [("XS", "shunt_max_w")] if cur else [("XT", "top_max_w"), ("XB", "bottom_max_w")]
        source = [f"J{n}.1", f"J{n}.2"]
        sink = [f"{parts[0][0]}{n}.1", f"{parts[-1][0]}{n}.2"]
        stim = [x for x in case["loads"] if x["source"] == source]
        check(len(stim) == 1 and stim[0]["sink"] == sink
              and stim[0]["amps"] == sel["stimulus_a"], "external load")
        for name, power in parts:
            watts = math.fsum(case["watts"][f"{name}{n}.{pin}"] for pin in (1, 2))
            check(watts == sel[power], "split resistor heat")
            external_w.append(watts)
    total = math.fsum(case["watts"].values())
    check(math.isclose(math.fsum(pin_w.values()) + math.fsum(external_w), total, abs_tol=1e-12),
          "external excitation counted twice")
    return result | dict(external_resistor_w=math.fsum(external_w), total_component_w=total)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--library", type=Path)
    p.add_argument("--audit-exe", type=Path, help="separate cold HDI checker")
    p.add_argument("--source", type=Path)
    p.add_argument("--quick", action="store_true", help="skip additional layout variants")
    args = p.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    out.mkdir(exist_ok=False, parents=True)
    library = (args.library or root / "library").resolve()
    exe, audit = args.exe.resolve(), (args.audit_exe or args.exe).resolve()
    env = dict(os.environ, AIEDA_LIBRARY=str(library), RAYON_NUM_THREADS="2")
    costs = {}

    def run(tag, req, cam=False, reject=None):
        save(out / (tag + ".source.json"), req)
        app = exe if req["op"] in ("sensor_interface", "analog_capture") else audit
        cmd = [app, "hdi", "-"] + (["--out", out / "cam"] if cam else [])
        start = time.monotonic()
        proc = subprocess.run(cmd, input=json.dumps(req).encode(), cwd=root,
                              capture_output=True, env=env, timeout=300)
        costs[tag] = dict(ms=round((time.monotonic()-start)*1000, 3),
                          bytes=len(proc.stdout), code=proc.returncode)
        (out / (tag + ".json")).write_bytes(proc.stdout)
        z = json.loads(proc.stdout)
        if reject:
            check(reject in z.get("error", ""), (tag, z.get("error")))
        else:
            check(not proc.returncode and "error" not in z, (tag, z.get("error")))
        return z

    q = read(args.source or root / "examples/acceptance/sensor.json")
    z = run("assembly", q)
    check(z["ok"] and z["geometry_ok"] and not z["dft_missing"] and not z["open"], "routing")
    check(not z["qualified"] and not z["guaranteed"] and not z["measured"]
          and not z["reference"]["ripple_verified"], "overclaim")
    check(not any("at" in part for part in z["request"]["board"]["parts"]), "preplacement")
    e = energy(z, library)
    board, routes = z["solution"]["board"], z["solution"]["routes"]
    brief = run("brief", q | dict(detail=False))
    check(brief["key"] == z["key"] and "solution" not in brief
          and "port_volts" not in brief["board_screen"], "summary drift")
    packet = dict(board=board, routes=routes, detail=True)
    check(run("cold", packet | dict(op="check"))["ok"], "cold geometry")
    fab = dict(op="fabrication_review", detail=True, repair=False, design=z)
    f = run("export", fab, True)
    check(f["ok"] and f["board"] == z["key"] and not f["production"]
          and f["candidate"]["routes"] == routes and f["candidate"]["board"] == board,
          "changed copper needs a new sensor calculation")
    files = {item.name: item.read_bytes().decode("utf8") for item in (out / "cam").iterdir()}
    exact = run("compare", fab | dict(files=files, detail=False))
    check(exact["ok"] and exact["artifact"]["status"] == "exact", "CAM bytes")
    altered = files | {next(iter(sorted(files))): "modified"}
    mismatch = run("changed", fab | dict(files=altered, detail=False))
    check("artifact_mismatch" in mismatch["holds"], "tampered CAM")
    meshes = {}
    for k in (1, 4):
        cond = z["recommended_conditions"] | dict(plane_refinement=k)
        dc = run(f"dc{k}", packet | dict(op="rail_audit", conditions=cond))
        check(dc["converged"] and dc["board"] == z["key"], "power cold replay")
        delta = max(abs(dc["port_volts"][p] - v) for p, v in z["board_screen"]["port_volts"].items())
        if k == 1:
            check(delta < 1e-10 and math.isclose(dc["max_rise_k"], z["board_screen"]["max_rise_k"],
                                                abs_tol=1e-8), "warm/cold power")
        meshes[k] = dict(rise_k=dc["max_rise_k"], iterations=dc["iterations"],
                         max_change_from_initial_mesh_v=delta, mesh_qualified=False)
    baseline = read(root / "examples/acceptance/precision.json") | dict(stage="netlist", detail=True)
    check(run("precision", baseline)["mode"]["pga_hex"] == "60"
          and z["mode"]["pga_hex"] == "A0", "mode leaked")
    net = q | dict(stage="netlist")
    for field, value, reason in [("rate_hz", 27, "multiplexed rate"), ("layers", 2, "precision stage"),
                                 ("isolation", True, "unknown field"), ("min_bits", 25, "precision limits")]:
        run("reject-" + field, net | {field: value}, reject=reason)
    for idx, field, value in [(0, "compliance_v", 2), (1, "min_input_ohm", 200000)]:
        spec = deepcopy(net)
        spec["inputs"][idx][field] = value
        failed = run("reject-" + field, spec)
        check(failed["status"] == "sensor_constraints" and not failed["ok"], "unsatisfied input")
    delta = z["board_screen"]["worst_fraction"] - z["input_error"]["worst_fraction"]
    check(delta > 0, "no board effect")
    err_case = q | dict(max_error_fraction=z["input_error"]["worst_fraction"] + 0.5 * delta)
    load_case = deepcopy(q)
    row = z["frontend"][0]["selected"]
    load_case["inputs"][0]["compliance_v"] -= row["burden_margin_v_before_copper"] - 1e-6
    for label, req in [("accuracy", err_case), ("burden", load_case)]:
        fail = run("post-" + label, req)
        check(not fail["ok"] and fail["geometry_ok"] and fail["key"] == z["key"]
              and fail["status"] == "sensor_board_blocked" and fail["board_screen"]["rail_ok"],
              "post-route false pass")
        r = run("hold-" + label, fab | dict(design=fail, detail=False))
        check("upstream" in r["holds"] and not r["ok"], "export of blocked inputs")
    variants = []
    if not args.quick:
        for typ in ("I", "V", "IV", "IVV", "IIII", "VVVV"):
            inputs = [q["inputs"][c == "V"] for c in typ]
            candidate = run("variant-" + typ, q | dict(inputs=inputs))
            variants.append(dict(sequence=typ, **{k: candidate.get(k) for k in
                            ("ok", "nets", "connected", "status", "open", "attempts", "trials")}))
    report = dict(key=z["key"], parts=z["parts"], nets=z["nets"], vias=z["vias"],
                  length_um=z["length_um"], adc=z["input_error"], energy=e,
                  physical={k: v for k, v in z["board_screen"].items()
                            if k not in ("port_volts", "terminals")}, mesh=meshes,
                  assembly=f["assembly"], cam=f["artifact"], variants=variants,
                  channels=z["channels"], costs=costs, qualified=False, measured=False)
    save(out / "evidence.json", report)
    print(json.dumps(dict(key=z["key"], meshes=meshes,
                          variants=[(v["sequence"], v["connected"], v["nets"]) for v in variants])))


if __name__ == "__main__":
    main()
