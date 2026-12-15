"""Public dual acquisition board. Geometry, AC, rail and injected-fault evidence only."""

import argparse
import cmath
import copy
import itertools
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def load(path):
    return json.loads(path.read_text("utf8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf8")


def filter_corners(book, q, z):
    # Complex-divider calculation from the selected BOM. Independent sign
    # enumeration includes both tolerance and thermal coefficient extremes.
    parts = book["parts"]
    bom = z["schematic"]["bom"]
    amp = parts[bom["UB"]]["parameters"]["gbw_typ_hz"]
    values = []
    for channel in (1, 2):
        rp = parts[bom[f"R{channel}"]]["parameters"]
        cp = parts[bom[f"C{channel}"]]["parameters"]

        def vary(p, key, t, d, temp):
            return p[key] * (1+t*p["tolerance_pct"]/100) * (1+d*p["tcr_ppm_per_k"]*(temp-25)*1e-6)

        passband, stopband = [], []
        for temp in [q["ambient_c"][0], q["ambient_c"][1]+30]:
            for s, d, u, w in itertools.product((-1, 1), repeat=4):
                resistance = q["source_ohm"] + vary(rp, "r_ohm", s, d, temp)
                c = vary(cp, "c_f", u, w, temp)

                def divider(hz):
                    zc = 1 / (2j*cmath.pi*hz*c)
                    return zc / (zc + resistance)

                passband.append(abs(divider(q["pass_hz"]) / (1+1j*q["pass_hz"]/amp)))
                stopband.append(abs(divider(q["stop_hz"])))
        loss = -20*math.log10(min(passband))
        reject = -20*math.log10(max(stopband))
        check(loss <= q["max_loss_db"] and reject >= q["min_stop_db"], "filter tolerance")
        check(abs(loss-z["filter"]["pass_loss_db"]) < 1e-9
              and abs(reject-z["filter"]["stop_loss_db"]) < 1e-9, "matrix / tolerance mismatch")
        values.append(dict(channel=channel, corners=len(passband), loss_db=loss, stop_db=reject))
    return values


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--input", type=Path, help="optional public-equivalent request")
    args = ap.parse_args()
    root, exe, out = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    sys.path.insert(0, str(root / "experiments"))
    from cam_022 import verify

    lib = root / "library"
    book = load(lib / "analog/parts.json")
    hd = load(lib / "hdi/index.json")["entries"] | load(lib / "hdi/parts23.json")
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    out.mkdir(parents=True, exist_ok=False)
    times = {}

    def run(tag, q, export=None, reject=None):
        cmd = [exe, "hdi", "-"] + (["--out", export] if export else [])
        save(out / (tag+"-request.json"), q)
        start = time.monotonic()
        p = subprocess.run(cmd, cwd=root, input=json.dumps(q).encode(), env=env,
                           capture_output=True, timeout=300)
        (out / (tag + ".json")).write_bytes(p.stdout)
        times[tag] = dict(elapsed_ms=round((time.monotonic()-start)*1000, 3),
                          bytes=len(p.stdout), code=p.returncode)
        z = json.loads(p.stdout)
        if reject:
            check(p.returncode != 0 and reject in z.get("error", ""), (tag, reject, z.get("error")))
        else:
            check(p.returncode == 0, (tag, z.get("error")))
        return z

    public = load(root / "examples/acceptance/public.json")
    row = next(r for r in public["projects"] if r["id"] == 1)
    save(out / "requirements.json", dict(common=public["common"], task=row))
    q = load(args.input or root / "examples/acceptance/analog.json")
    check([v*1000 for v in row["size_mm"]] == q["size_um"] and row["layers"] == q["layers"],
          "board boundary")
    q.update(detail=True)
    base = run("guided", q | {"solver": "guided"})
    z = run("result", q, out / "cam")
    check(z["geometry_ok"] and not z["measured"] and not z["qualified"] and not z["dc"]["guaranteed"]
          and z["acceptance"] == "unknown" and not z["dft_missing"], "scope or probes")
    check(all("at" not in p for p in z["request"]["board"]["parts"]), "fixed positions")
    solution = z["solution"]
    board, routes = solution["board"], solution["routes"]
    check(len(board["copper"]) == 2 and not board["planes"] and not z["open"], "stack / opens")
    check(all(v["first"] == 1 and v["last"] == 2 and v["finished"] >= 250
              and v["drill"] == "through" for r in routes for v in r["vias"]), "mechanical via")
    cold = dict(op="check", board=board, routes=routes)
    fab = run("fab", {"op": "fabrication_review", "design": z})
    check(fab["ok"] == z["ok"], "fabrication hold")
    cam_path = out / "cam"
    if not z["ok"]:
        check(not cam_path.exists() and z.get("cam") == "blocked"
              and "upstream" in fab["holds"], "failed design export")
    check(run("cold", cold)["ok"] and run("access", cold | {"op": "power_access"},
          out / "geometry-review-only")["ok"], "replay")
    cam = verify(out / "geometry-review-only", board, routes, hd)
    check(cam["nets"] == z["nets"] and cam["holes"] == z["vias"], "CAM")
    corners = filter_corners(book, q, z)
    cases = z["physical"]["cases"]
    checks = []
    for case in cases:
        key = ("spread" if case["spread_over_connected_pads"] else "point") + str(case["active"])
        # Retain every reported thermal case, even a limit failure.
        for pitch in (1000, 500, 250):
            conditions = case["conditions"] | {"pitch_um": pitch}
            report = run(f"{key}-{pitch}", cold | {"op": "rail_audit", "conditions": conditions})
            check(report["converged"] and abs(report["balance_w"]) < 1e-6, "power residual")
            if pitch == case["conditions"]["pitch_um"]:
                check(report["ok"] == case["result"]["ok"]
                      and abs(report["max_rise_k"] - case["max_rise_k"]) < 1e-6, "rail replay")
            checks.append(dict(case=key, pitch=pitch, ok=report["ok"], rise_k=report["max_rise_k"],
                               balance_w=report["balance_w"], max_abs_drop_mv=max(
                                   abs(v["feed_mv"])+abs(v["return_mv"]) for v in report["terminals"])))
    check(not z["ok"] or all(c["result"]["ok"] for c in cases), "masked thermal failure")
    for field, value, error in [
            ("source_ohm", -1, "analog input"), ("logic_v", 5, "logic"),
            ("supply_v", 3.3, "headroom"), ("sclk_hz", 1e5, "SPI release"),
            ("rate_hz", 1e5, "SPI release"), ("min_bits", 14, "ADC bits"),
            ("min_stop_db", 45, "no tolerance"), ("max_dc_fraction", 0.001, "conditional DC"),
            ("layers", 4, "layers")]:
        run("bad-"+field, q | {field: value}, reject=error)
    alt = run("other-source", q | {"source_ohm": 12000, "stage": "netlist"})
    check(alt["filter"]["resistor"] != z["filter"]["resistor"], "value feedback")
    altered = copy.deepcopy(cold)
    altered["board"]["planes"]["2"] = "GND"
    run("fake-plane", altered, reject="stack")
    altered = copy.deepcopy(cold)
    via = next(v for r in altered["routes"] for v in r["vias"])
    via["last"] = 3
    run("invalid-span", altered, reject="span")
    altered = copy.deepcopy(cold)
    next(r for r in altered["routes"] if r["net"] == "GND")["lines"].append([[12000, 12000], [12100, 12003], 1])
    run("odd-angle", altered, reject="line")
    broken = run("missing-ground", cold | {"routes": [r for r in routes if r["net"] != "GND"]})
    check(not broken["ok"] and "GND" in broken["open"], "ground missing")
    summary = dict(status=z["status"], geometry=z["geometry_ok"], baseline=base["status"],
                   trial_log=z["trials"], guided_trials=base["trials"], filter=corners,
                   power=checks, cam=cam, open=z["open"], probes=z["solution"]["dft"]["contacts"],
                   qualified=False, acceptance="unknown", measured=False, calls=times)
    save(out / "summary.json", summary)
    print(json.dumps({k: summary[k] for k in ("status", "geometry", "baseline", "cam")}))


if __name__ == "__main__":
    main()
