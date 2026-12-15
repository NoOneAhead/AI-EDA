"""Public controller synthesis, independent screens and optional cold route.

An expected blocked board is a valid regression result, never release proof.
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


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def compare(actual, expected):
    require(abs(D(str(actual)) - expected) <= max(abs(expected), D(1)) * D("1e-12"), (actual, expected))


def replay(exe, req, rejected=False):
    result = subprocess.run([str(exe), "hdi", "-"], input=json.dumps(req).encode(),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    parsed = json.loads(result.stdout)
    if rejected:
        require(result.returncode and parsed.get("status") == "error", "invalid request accepted")
    else:
        require(result.returncode == 0, parsed.get("error", result.stderr[:400]))
    return parsed, len(result.stdout)


def audit(board, parts, precise, buffered):
    # Recompute from the schematic (not the engine's board or capacitor list).
    model, scheme = board["screen"], board["schematic"]
    pins = {s: k for k, v in scheme["nets"].items() for s in v}
    require(len(pins) == sum(map(len, scheme["nets"].values())), "multiply assigned pin")
    require(not set(pins).intersection(scheme["nc"]), "NC assigned")
    rails = {}
    for item, mpn in scheme["bom"].items():
        value = parts.get(mpn, {}).get("parameters", {})
        if "c_f" not in value:
            continue
        a, b = (pins[f"{item}.{i}"] for i in (1, 2))
        if "GND" not in (a, b):
            continue
        rail = b if a == "GND" else a
        c = D(str(value["c_f"])) * D(1_000_000)
        spread = c * D(str(value["tolerance_pct"])) / 100
        acc = rails.setdefault(rail, [D(0)] * 3)
        for i, v in enumerate((c - spread, c, c + spread)):
            acc[i] += v
    require(rails.keys() == model["rail_uf_min_typ_max"].keys(), "missing rail")
    for net, values in rails.items():
        for x, ref in zip(model["rail_uf_min_typ_max"][net], values, strict=True):
            compare(x, ref)
    expected = {"MPU_FMAX_CORNER", "DDR_CL6_CWL5_CORNER"}
    if not precise:
        expected.add("ZQ_TEMPERATURE_BUDGET")
    for number, node in ((3, "UP.40"), (4, "UP.43")):
        minimum, _, maximum = rails[pins[node]]
        if minimum < 8 or maximum > 12:
            expected.add(f"COUT_LDO{number}")
    if buffered:
        for regulator, key in (("UA", "A18"), ("UD", "V33")):
            require(pins[f"{regulator}.1"] == "SYS" and pins[f"{regulator}.5"] == key, "linear supply")
            require(pins[f"{regulator}.3"] == f"EN_{key}", "sequenced enable")
            require(1 <= rails[key][0] <= rails[key][2] <= 200, "COUT auxiliary")
    require(set(board["hard_failures"]) == expected, (expected, board["hard_failures"]))
    fast = D(400_000_000) * D("1.000020")
    compare(model["clock"]["fast_hz"], fast)
    compare(model["clock"]["tck_ns"][0], D(10**9) / fast)
    compare(model["zq"]["temperature_corner_pct"],
            (D("1.0005" if precise else "1.001") *
             (1 + D(55) * D(5 if precise else 25) / D(1_000_000)) - 1) * 100)
    require(len(board["bypass"]) == 95, "unplanned change to local bypass")
    require(board["hs_center_screen"]["count"] == 32, "HS bypass count")
    require(len(board["request"]["board"]["pairs"]) == 90, "flight length rules")
    unbound = {11, 12, 15, 16, 17, *range(33, 39)}
    require({p for p in pins if p.startswith("UP.")} ==
            {f"UP.{i}" for i in range(1, 50) if i not in unbound}, "PMIC partially bound")
    return {"pins": len(pins) + len(scheme["nc"]),
            "caps_uf": {k: [float(v) for v in arr] for k, arr in rails.items()},
            "blocked": sorted(expected)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", default=os.getenv("AIEDA_EXE", "aieda"))
    parser.add_argument("--out", type=Path, default=ROOT / "build/ddr-039")
    parser.add_argument("--route", action="store_true", help="also submit the full buffered + precision candidate")
    parser.add_argument("--variants", action="store_true", help="also retry with three relative shifts and two clock exits")
    opts = parser.parse_args()
    opts.out.mkdir(parents=True, exist_ok=True)
    folder = Path(os.getenv("AIEDA_LIBRARY", ROOT / "library"))
    library = load(folder / "bga/parts.json")["parts"] | load(folder / "ddr/parts.json")["parts"]
    req = load(ROOT / "examples/acceptance/ddr.json")
    evidence = {"scope": "offline_controller_synthesis", "measured": False, "qualified": False,
                "cases": {}, "rejections": {}, "coupons": {}}
    base = None
    for buffered, precise in itertools.product([False, True], repeat=2):
        name = ("buffered" if buffered else "direct") + ("-precision" if precise else "-base")
        source = req | {"power_tree": "buffered" if buffered else "direct", "zq": "precision" if precise else "base"}
        t = time.perf_counter_ns()
        result, size = replay(opts.exe, source)
        elapsed = (time.perf_counter_ns() - t) / 1e6
        save(opts.out / f"{name}.source.json", source)
        save(opts.out / f"{name}.json", result)
        require(result["generated"] and not result["ok"] and result["acceptance"] == "blocked", name)
        independent = audit(result, library, precise, buffered)
        if base is None:
            base = result["bypass"]
        require(result["bypass"] == base, "decoupling altered between options")
        plain, _ = replay(opts.exe, source | {"stage": "netlist"})
        require(plain["schematic"] == result["schematic"], "netlist changed during placement")
        short, length = replay(opts.exe, source | {"detail": False})
        require(short["hard_failures"] == result["hard_failures"], "compressed output lost blockers")
        unplaced, _ = replay(opts.exe, {"op": "check", "board": result["request"]["board"], "routes": []})
        require(unplaced["geometry_drc"] and not unplaced["ok"] and
                set(unplaced["open"]) == set(result["schematic"]["nets"]), "unrouted CAM accepted")
        evidence["cases"][name] = independent | {"parts": result["parts"], "nets": result["nets"],
            "summary_bytes": length, "detail_bytes": size, "elapsed_with_process_ms": elapsed,
            "open_before_route": unplaced["open"]}
        if (opts.route or opts.variants) and buffered and precise:
            routes, _ = replay(opts.exe, result["request"])
            save(opts.out / "route-result.json", routes)
            checked, _ = replay(opts.exe, {"op": "check", "board": result["request"]["board"],
                                              "routes": routes["routes"]})
            save(opts.out / "route-check.json", checked)
            evidence["route"] = {"number_of_runs": len(routes["routes"]), "check_ok": checked["ok"],
                                 "geometry_drc": checked["geometry_drc"], "open": checked["open"]}
            if opts.variants:
                # Preserve the original orientation sweep and its three selected
                # relative shifts on the complete board. No frozen coordinates.
                choices = [0] + [i for i, row in enumerate(result["placement"]["options"])
                                 if row["angle"] == [270, 270] and row["delta"][1] in (6400, 7200, 8000)]
                require(len(choices) == 4, "shift sweep")
                trials = []
                for pick, aligned in itertools.product(choices, [False, True]):
                    branch = source | {"candidate": pick, "aligned_termination": aligned}
                    if pick == 0 and not aligned:
                        item, verdict = routes, checked
                    else:
                        placed, _ = replay(opts.exe, branch)
                        require(placed["schematic"] == result["schematic"], "bus graph changed")
                        item, _ = replay(opts.exe, placed["request"])
                        verdict, _ = replay(opts.exe, {"op": "check", "board": placed["request"]["board"],
                                                       "routes": item["routes"]})
                    key = f"placement-{pick}-{int(aligned)}"
                    save(opts.out / (key + ".json"), {"source": branch, "result": item})
                    trials.append({"ordinal": pick, "aligned": aligned, "nets": item["nets"],
                                   "connected": item["connected"], "open": verdict["open"],
                                   "geometry_drc": verdict["geometry_drc"], "first_failure": item["failure"]})
                evidence["variants"] = trials
    for coupon, stack in itertools.product(("lane", "bus", "power", "terminated"),
                                           ("initial", "dual_ground", "symmetric")):
        key = f"{coupon}-{stack}"
        resp, _ = replay(opts.exe, req | {"coupon": coupon, "stack": stack})
        require(not resp["qualified"] and not resp["routed"] and resp["scope"] == coupon, "coupon scope")
        save(opts.out / f"{key}.json", resp["request"])
        evidence["coupons"][key] = {"parts": resp["parts"], "nets": resp["nets"],
                                     "attempted_route": False, "placement": resp["layout"]}
    for key, value in [("supply_v", 4.0), ("input_tolerance", .06), ("size_um", [20000, 10000]),
                       ("candidate", 144), ("mtps", 801), ("minimum_mib", 300), ("se_ohm", 70),
                       ("power_tree", "ideal"), ("boot", "none"), ("zq", "ideal"), ("layers", 6),
                       ("bus_bits", 32), ("max_byte_skew_ps", 26), ("stage", "release")]:
        err, _ = replay(opts.exe, req | {key: value}, True)
        evidence["rejections"][key] = err["error"]
    save(opts.out / "summary.json", evidence)
    print(json.dumps({"cases": len(evidence["cases"]), "coupons": len(evidence["coupons"]),
                      "rejected": len(evidence["rejections"]), "summary": str(opts.out / "summary.json"),
                      "qualified": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
