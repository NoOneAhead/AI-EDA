"""Public eight-layer BGA case. Offline demand, mux, branches and CAM review."""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time


def check(test, label):
    if not test:
        raise ValueError(label)


def load(path):
    return json.loads(path.read_text("utf8"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf8")


def supplies(result, sensitivity):
    case = result["sensitivity_conditions" if sensitivity else "recommended_conditions"]
    groups = result["sensitivity_domains" if sensitivity else "power_domains"]
    domains = {item["name"]: item for item in groups}
    check(set(domains) == {"VIN", "NSS", "VDD", "VDDA", "VBAT", "VREF+", "VDDUSB"},
          "supply declarations")
    pins = {p: name for name, values in result["schematic"]["nets"].items() for p in values}
    seen = set()
    for domain in groups:
        amps = domain["current_a"]
        name = domain["name"]
        source = domain["source"]
        check(pins[source[0]] == domain["net"] and pins[source[1]] == "GND", "source")
        members = [i for i, load in enumerate(case["loads"])
                   if load["sink"][0] in domain["feed"]]
        for i in members:
            branch = case["loads"][i]
            check(i not in seen and branch["source"] == source and branch["amps"] > 0 and
                  branch["voltage_v"] == domain["nominal_v"] and
                  branch["sink"][1] in domain["returns"], "load " + name)
            seen.add(i)
        for side, key in enumerate(["feed", "returns"]):
            group = domain[key]
            check(len(group) == len(set(group)) > 0, "group " + name)
            for pin in group:
                check(pins[pin] == ("GND" if side else domain["net"]), "sink " + name)
                demand = math.fsum(case["loads"][i]["amps"] for i in members
                                   if case["loads"][i]["sink"][side] == pin)
                check(math.isclose(demand, amps/len(group), abs_tol=1e-13),
                      "equal margins " + name)
    check(len(seen) == len(case["loads"]), "unattributed load")
    check((domains["VDDUSB"]["current_a"] > 0) == sensitivity, "USB absolute limit scenario")
    watts = math.fsum(case["watts"].values())
    vin = domains["VIN"]["current_a"]
    check(math.isclose(watts, vin * result["selected"]["input_v"][1], abs_tol=1e-12),
          "heat budget")
    return dict(branches=len(seen), vin_a=vin, heat_w=watts, basis=case["basis"])


def mux(result, mcu):
    part = next(p for p in result["solution"]["board"]["parts"] if p["id"] == "U1")
    sites = {key: role for key, _, role, _, _ in part["package"]["sites"]}
    check(len(sites) == len(part["package"]["sites"]) == mcu["ball_count"], "site count")
    used = dict(mcu["required"])
    for net, func in result["mux"].items():
        pin = func["ball"]
        p = mcu["balls"][pin]
        check(pin not in used and p["gpio"] and p["name"] == func["pin"] and
              p["name"] not in {"PB3", "PB4", "PA15", "PC13"}, "pin conflict")
        if func["function"]:
            check(p["af"][func["function"]] == func["af"], "alternate")
        check(sites[pin] == func["role"], "pin direction")
        used[pin] = net
    check(used == part["bind"], "schematic bindings")
    check(all(sites[p] == "unused" for p in sites if p not in used), "unselected copper")
    return dict(total=len(sites), assigned=len(used), unbound=len(sites)-len(used))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--library", type=Path)
    ap.add_argument("--oracle-dir", type=Path)
    ap.add_argument("--input", type=Path)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    root, exe, out = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    lib = (args.library or root/"library").resolve()
    sys.path.insert(0, str(root/"experiments"))
    import library_022
    from cam_022 import verify
    library_022.DATA = (args.oracle_dir or root/"knowledge/data22").resolve()
    hd = load(lib/"hdi/index.json")["entries"] | load(lib/"hdi/parts23.json")
    mcu = load(lib/"bga/parts.json")["interfaces"]["mcu"]
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    out.mkdir(parents=True, exist_ok=False)
    elapsed = {}

    def run(tag, q, export=None, reject=None):
        cmd = [exe, "hdi", "-"] + (["--out", export] if export else [])
        save(out/(tag+"-request.json"), q)
        start = time.monotonic()
        p = subprocess.run(cmd, cwd=root, env=env, input=json.dumps(q).encode(),
                           capture_output=True, timeout=300)
        elapsed[tag] = dict(ms=round(1000*(time.monotonic()-start), 3),
                            bytes=len(p.stdout), code=p.returncode)
        (out/(tag+".json")).write_bytes(p.stdout)
        z = json.loads(p.stdout)
        if reject:
            check(p.returncode != 0 and reject in z.get("error", ""),
                  (tag, z.get("error"), reject))
        else:
            check(p.returncode == 0, (tag, z.get("error")))
        return z

    public = load(root/"examples/acceptance/public.json")
    row = next(item for item in public["projects"] if item["id"] == 9)
    save(out/"requirements.json", dict(common=public["common"], task=row))
    request = load(args.input or root/"examples/acceptance/bga.json")
    check([1000*v for v in row["size_mm"]] == request["size_um"]
          and row["layers"] == request["layers"], "public board envelope")
    request.update(detail=True, stage="route")
    alternate = run("back", request | {"bottom_bypass": True})
    z = run("result", request)
    check(z["geometry_ok"] and z["status"] == "geometry_review_only" and
          not z["measured"] and not z["qualified"] and not z["missing"] and
          z["power_status"] == "external_audit_required" and z["acceptance"] == "unknown",
          "scope or DFT")
    check(not any("at" in p for p in z["request"]["board"]["parts"]), "fixed positions")
    summary = run("compact", request | {"detail": False})
    check(summary["key"] == z["key"] and summary["spi_risk"] == z["spi_risk"] and
          "solution" not in summary and summary["geometry_ok"], "replay")
    result = z["solution"]
    board, routes = result["board"], result["routes"]
    floors = row["process"]
    check(all(board[k] >= round(1000*mm) for k, mm in
              zip(["line", "gap"], floors["minimum_trace_gap_mm"], strict=True)) and
          board["min_finished_um"] >= round(1000*floors["min_finished_via_mm"]),
          "manufacturing minima")
    cold = dict(op="check", board=board, routes=routes, detail=True)
    check(run("cold", cold)["ok"], "cold route")
    export = run("export", cold | {"op": "power_access", "repair": False}, out/"cam")
    check(export["ok"] and export["key"] == z["key"] and export["routes"] == routes and
          export["board"] == board and not export["missing"], "unchanged geometry")
    report = verify(out/"cam", board, routes, hd)
    check(report["nets"] == z["connected"] and report["holes"] == z["vias"], "CAM")
    check(len(z["spi_geometry"]["reports"]) == 8 and not z["spi_geometry"]["qualified"] and
          z["spi_geometry"]["edge_ns"] is None, "SPI scope")
    normal, limit = supplies(z, False), supplies(z, True)
    assignment = mux(z, mcu)

    faults = {
        "min_balls": (145, "BGA selection"), "max_pitch_um": (700, "BGA selection"),
        "min_flash_kib": (2048, "BGA selection"), "spi_hz": (25_000_000, "SPI clock"),
        "uart": (3, "controller interfaces"), "gpio": (17, "controller interfaces"),
        "supply_v": (3.3, "power input"), "swd": (False, "controller interfaces"),
        "max_drop_fraction": (.03, "controller interfaces"), "layers": (6, "controller interfaces"),
        "unknown": (True, "unknown field"),
    }
    for field, (value, reason) in faults.items():
        run("bad-"+field, request | {field: value}, reject=reason)
    run("bad-export", request, out/"invalid", reject="direct export")
    check(not (out/"invalid").exists(), "unexpected CAM")
    broken = copy.deepcopy(cold)
    branch = next(r for r in broken["routes"] if r["net"] == "SPI2_MISO")
    branch["lines"].clear()
    check(not run("missing-copper", broken)["ok"], "missing signal copper")
    negative = copy.deepcopy(z)
    negative["sensitivity_conditions"]["loads"][0]["amps"] *= 2
    try:
        supplies(negative, True)
    except ValueError as exc:
        check("equal margins" in str(exc), "domain checker")
    else:
        raise ValueError("current mutation escaped")
    evidence = dict(status="geometry_review_only", measured=False, qualified=False,
                    acceptance="unknown", key=z["key"], parts=z["parts"], mux=assignment,
                    connections=z["connected"], vias=z["vias"], length_um=z["length_um"],
                    cam=report, normal=normal, sensitivity=limit, risk=z["spi_risk"],
                    negative_checks=len(faults)+3, bottom={k: alternate[k] for k in
                    ("status", "connected", "open", "ok", "key")}, costs=elapsed)
    save(out/"evidence.json", evidence)
    print(json.dumps(evidence, ensure_ascii=False))


if __name__ == "__main__":
    main()
