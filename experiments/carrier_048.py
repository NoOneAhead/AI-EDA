"""Rebuild a carrier from the public brief, compare independent cold checks.

The current sweep changes the declared MCU current only in sensitivity cases,
keeping the original design, all physical terminals, and external load intact.
"""
import argparse
import copy
import json
import math
import subprocess
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--spec", type=Path, default=Path("examples/acceptance/mcu.json"))
    parser.add_argument("--reuse", type=Path, help="Reuse a previous detailed carrier response")
    parser.add_argument("--sweep", action="store_true", help="Extra static load and mesh cases")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("requires Python checks enabled")
    args.out.mkdir(parents=True, exist_ok=False)

    def save(name, data):
        (args.out / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def call(name, q, cam=False):
        save(name + ".source", q)
        cmd = [str(args.exe.resolve()), "hdi", "-"]
        if cam:
            cmd += ["--out", str(args.out / "cam")]
        p = subprocess.run(cmd, capture_output=True, input=json.dumps(q).encode(), timeout=600)
        if not p.stdout:
            raise RuntimeError(p.stderr.decode(errors="replace")[:1000])
        result = json.loads(p.stdout)
        save(name, result)
        return result

    spec = load(args.spec)
    brief = dict(op="hardware_brief", text=spec["text"], layers=spec["board"]["layers"],
                 size_mm=[float(v.removesuffix("mm")) for v in spec["board"]["size"]],
                 stage="review", detail=True, core_ma=spec["core_ma"])
    if args.reuse:
        repair = load(args.reuse)
        if "recovery" in repair:
            repair = repair["recovery"]
        assert {k: repair["source"][k] for k in spec} == spec
        save("carrier", repair)
    else:
        historical = call("historical", brief)
        recovered = call("feedback", dict(brief, recover=True))
        assert historical["design"]["sha256"] == recovered["design"]["sha256"]
        assert historical["access"] == recovered["access"] and "recovery" not in historical
        repair = recovered["recovery"]
        independent = call("carrier", repair["replay"])
        assert independent["key"] == repair["key"] and independent["dft_key"] == repair["dft_key"]
        assert independent["design"]["solution"]["routes"] == repair["design"]["solution"]["routes"]
    assert repair["ok"] and not repair["accepted"] and repair["status"] == "conditional"
    d = repair["design"]
    s = d["solution"]
    assert not s["open"] and s["connected"] == len(d["schematic"]["nets"])
    assert len(s["bypass"]) == len(d["bypass"]) > 0
    assert all(v["ok"] and v["trace_um"] <= v["trace_limit_um"] for v in s["bypass"])
    assert all(v["top"] and v["ok"] for v in s["clock"])
    assert all(v["expanded"] <= 350000 for v in s["history"] if "expanded" in v)
    cold = call("fabrication", dict(op="fabrication_review", design=d, repair=True, detail=True), True)
    assert cold["ok"] and cold["candidate"]["key"] == repair["dft_key"]
    assert cold["candidate"]["routes"] == repair["review"]["candidate"]["routes"]
    art = cold["artifact"]
    files = {p.name: p.read_bytes().decode("utf-8") for p in (args.out / "cam").iterdir()}
    assert len(files) == art["files"]
    exact = call("exact", dict(op="fabrication_review", design=d, repair=True, files=files))
    assert exact["ok"] and exact["artifact"]["status"] == "exact"
    files["manifest.json"] += " "
    damaged = call("file-edit", dict(op="fabrication_review", design=d, repair=True, files=files))
    assert not damaged.get("ok")
    bad = copy.deepcopy(d)
    bad["schematic"]["nets"]["VIN"].pop()
    assert not call("missing-pin", dict(op="fabrication_review", design=bad, repair=True)).get("ok")
    cold_board = cold["candidate"]
    assert cold_board["board"]["rules"]["edge_um"] == 400
    for offset in (299, 5001, 5000):
        mod = copy.deepcopy(cold_board["board"])
        mod["rules"]["edge_um"] = offset
        changed = call(f"invalid-edge-{offset}", dict(op="check", board=mod, routes=cold_board["routes"]))
        assert not changed.get("ok")
    for name in ("OSCIN", "VCC"):
        routes = copy.deepcopy(cold_board["routes"])
        next(r for r in routes if r["net"] == name)["lines"] = []
        cut = call("cut-" + name, dict(op="check", board=cold_board["board"], routes=routes))
        assert not cut.get("ok")
    conflict = call("schema", dict(repair["replay"], board=cold_board["board"]))
    assert not conflict.get("ok")
    summary = dict(accepted=False, design=d["key"], dft=repair["dft_key"],
                   connected=s["connected"], history=s["history"], static=d["electrical"],
                   extra=[], baseline=[], production=False)
    for k, case in enumerate(d["power_cases"]):
        report = case["result"]
        assert report["board"] == cold_board["key"] and report["ok"] and case["ok"]
        assert math.isclose(sum(row["amps"] for row in case["conditions"]["loads"][1:]),
                            case["load_a"], abs_tol=1e-9)
        summary["baseline"].append(dict(rise_k=report["max_rise_k"], load_a=case["load_a"],
                                        external_v=next(row["actual_v"] for row in report["terminals"]
                                                        if row["sink"][0] == d["headers"]["supply"]["id"] + ".3")))
    if args.sweep:
        controller = d["mux"]["controller"]
        nominal = d["recommended_conditions"]
        initial = spec["core_ma"]
        bad_grid = dict(nominal, pitch_um=250, plane_refinement=4)
        invalid = call("fractional-cell", dict(op="rail_audit", board=cold_board["board"],
                                              routes=cold_board["routes"], conditions=bad_grid))
        assert not invalid.get("ok") and "plane refinement" in str(invalid.get("error"))
        tests = [(initial, 500, 1, "slices"), (initial, 250, 2, "slices"), (initial, 500, 4, "point")]
        tests.extend((ma, 500, 4, "slices") for ma in (36.1, 50.))
        for k, (ma, pitch, refine, model) in enumerate(tests):
            c = copy.deepcopy(nominal)
            c.update(plane_refinement=refine, pitch_um=pitch, heat_model=model,
                     basis=f"Sensitivity only. Static MCU {ma} mA, original external and pull loads retained.")
            c["loads"][0]["amps"] += (ma-initial) / 1000
            reg = c["loads"][0]["sink"][0].split(".")[0]
            delta = c["loads"][0]["voltage_v"] - c["loads"][1]["voltage_v"]
            for key in c["watts"]:
                if key.startswith(controller + "."):
                    c["watts"][key] *= ma / initial
                elif key.startswith(reg + "."):
                    c["watts"][key] += delta * (ma-initial) / 3000
            for row in c["loads"][1:]:
                if row["sink"][0].startswith(controller + "."):
                    row["amps"] *= ma / initial
            v = call("stress-" + str(k), dict(op="rail_audit", board=cold_board["board"],
                                              routes=cold_board["routes"], conditions=c))
            assert v["board"] == repair["dft_key"] and v["converged"]
            summary["extra"].append(dict(ma=ma, pitch=pitch, refine=refine, heat=model,
                                         ok=v["ok"], rise_k=v["max_rise_k"]))
    save("summary", summary)
    print({k: summary[k] for k in ("dft", "baseline", "extra")})


if __name__ == "__main__":
    main()
