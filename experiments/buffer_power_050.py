"""Replay the public three-board receiver and converter composition.

DC validation derives load currents from the wire assignment and component
ratings. Converter terminal models and efficiency points are independent of
the upstream solver. This check never issues a manufacturing release.
"""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess

import logic_ports_049 as lp


def read(path):
    return json.loads(path.read_bytes())


def close(x, y, tol=1e-10):
    assert math.isclose(x, y, rel_tol=1e-10, abs_tol=tol), (x, y)


def cables(data):
    rows = [
        (c["id"], w["signal"], w["a"]["board"], w["a"]["pin"], w["b"]["board"], w["b"]["pin"])
        for c in data["cables"] for w in c["wires"]
    ]
    pins = [(x[i], x[i+1]) for x in rows for i in (2, 4)]
    assert len(set(pins)) == len(pins)
    return sorted(rows)


def joined(case, gate, driver, extra, key):
    eta, pitch, model, stress = extra
    assert case["outside_design_set"] is stress
    close(case["efficiency_assumed"], eta)
    c, audit = case["conditions"], case["audit"]
    assert audit["board"] == key and c["pitch_um"] == pitch and c["heat_model"] == model
    assert c["max_rise_c"] == 30 and c["ambient_c"] == 45
    top = 3.432
    vin = 4.75
    bias = top / (4700 * .99 * (1 - 55e-4))
    currents = [.060, .050 + driver, bias, bias, 26e-6]
    sources = [["JPWR.1", "JPWR.2"]] + [["LP.2", "UP.1"]] * 5
    sinks = [["UP.2", "UP.1"], ["UC.3", "UC.2"], ["UR.8", "UR.5"],
             ["RPC.1", "JLC.1"], ["RPR.1", "JLR.1"], [gate+".14", gate+".7"]]
    assert [z["source"] for z in c["loads"]] == sources
    assert [z["sink"] for z in c["loads"]] == sinks
    assert [z["sink"] for z in audit["terminals"]] == sinks
    assert [z["voltage_v"] for z in c["loads"]] == [vin] + [top] * 5
    for z, a in zip(c["loads"][1:], currents, strict=True):
        close(z["amps"], a)
    pout = top * sum(currents)
    pin = pout / eta
    close(case["output_w"], pout)
    close(case["converter_input_w"], pin)
    close(case["external_dir_w"], top * bias)
    amp = c["loads"][0]["amps"]
    terminals = audit["terminals"]
    close(terminals[0]["actual_v"] * amp, pin, 1e-7)
    heat = defaultdict(float)
    for pad, w in c["watts"].items():
        assert pad not in {"UC.5", "UC.8", "UP.8"}
        assert not pad.startswith("UP.") or pad == "UP.9"
        heat[pad.split(".")[0]] += w
    close(heat.pop("UP"), pin - pout)
    close(heat.pop("RDIR"), top * bias)
    for name, terminal, current in zip(["UC", "UR", "RPC", "RPR", gate], terminals[1:], currents, strict=True):
        close(heat.pop(name), terminal["actual_v"] * current, 1e-7)
    assert not heat
    delta = vin * amp + top * bias - audit["copper_w"] - sum(c["watts"].values())
    close(delta, 0, 1e-7)
    close(case["residual_w"], delta)
    close(case["source_total_w"], vin * amp + top * bias)
    assert (audit["max_rise_k"] <= 30) == case["ok"]
    assert case["ok"] != stress
    return dict(eta=eta, pitch_um=pitch, model=model, max_rise_k=audit["max_rise_k"],
                source_residual_w=delta, converter_input_w=pin, additional_sensitivity=stress)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--library", type=Path, default=Path("library"))
    p.add_argument("--reuse", type=Path)
    p.add_argument("--cam", action="store_true")
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("assertions required")
    args.out.mkdir(parents=True, exist_ok=False)

    def save(name, value):
        (args.out / (name + ".json")).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def run(name, q, folder=None, reuse=None):
        save(name + ".source", q)
        if reuse:
            out = read(reuse)
        else:
            command = [str(args.exe.resolve()), "hdi", "-"]
            if folder:
                command.extend(["--out", str(folder)])
            r = subprocess.run(command, input=json.dumps(q).encode(), capture_output=True, timeout=900)
            if not r.stdout:
                raise RuntimeError(r.stderr[:800])
            out = json.loads(r.stdout)
        save(name, out)
        return out

    q = dict(read(Path("examples/acceptance/system-brief.json")), detail=True, recover=True, power_repair=True)
    d = run("system", q, reuse=args.reuse)
    a = d["power_recovery"]
    assert d["wiring_ok"] and not d["ok"] and not d["recovery"]["local_power_screen"]
    assert a["conditional_screen"] and a["geometry_ok"] and a["conditional_dc"]
    assert not any(a[k] for k in ("qualified", "accepted", "production", "measured", "ok"))
    assert a["fixed_conductors"] == 10 and a["pull_only_slew_risk_count"] == 8
    old = lp.keymap(d["recovery"]["boards"])[a["id"]]
    assert old["review"]["power"]["max_rise_k"] > 30
    assert [h["outer_um"] for h in a["conversion"]["history"]] == [180, 70]
    historical = a["conversion"]["history"][0]
    assert not historical["conditional_screen"] and any(
        x["audit"]["max_rise_k"] > 30 for x in historical["failed_sensitivity"])
    replay = a["materialized"]
    ref = a["interconnect"]
    assert ref["wiring_ok"] and not ref["ok"] and cables(d) == cables(ref)
    origins = lp.keymap(replay["boards"])
    rows = lp.keymap(ref["recovery"]["boards"])
    assert set(origins) == set(rows) and len(rows) == 3
    books = lp.library(args.library, args.library / "logic_ports/parts.json")
    cards = lp.inspect(books)
    wires = lp.channel_data(ref)
    logic = books["ports"]["interfaces"]["logic"] | books["harness"]["interfaces"]["logic"]
    gates = lp.unique(((g["link"], g["signal"]), g) for row in rows.values() for g in row["gates"])
    dc, _ = lp.evaluate(wires, gates, origins, logic, 55)
    assert all(c["conditional_dc"] for c in dc.values())
    report = {"original_k": old["review"]["power"]["max_rise_k"], "boards": {},
              "conductors": len(cables(ref)), "qualified": False, "measured": False}


    for name, row in rows.items():
        rec = report["boards"][name] = {}
        local = {(g["link"], g["signal"]): g for g in row["gates"]}
        rec["levels"] = lp.check_dc(row, local, dc, origins)
        _, pins = lp.topology(row, origins[name], wires, books, cards)
        sol = row["design"]["solution"]
        _, opens = lp.copper(sol["board"], sol["routes"], pins)
        assert not opens and row["geometry_ok"]
        board = row["review"]["candidate"]
        assert board["ok"] and row["review"]["access"]["status"] == "geometry_pass"
        rec.update(parts=len(sol["board"]["parts"]), terminals=len(pins),
                   nets=len(sol["routes"]), probe_key=board["key"])
        folder = args.out / (name + "-cam") if args.cam else None
        probe = run(name + "-access", dict(op="power_access", board=sol["board"], routes=sol["routes"],
                                           detail=True, repair=True), folder)
        assert probe["ok"] and probe["key"] == board["key"] and probe["routes"] == board["routes"]
        if folder:
            from cam_022 import verify
            lib = read(args.library / "hdi/index.json")["entries"] | read(args.library / "hdi/parts23.json")
            rec["cam"] = verify(folder, probe["board"], probe["routes"], lib)
        drivers = defaultdict(float)
        for k, y in dc.items():
            tx = wires[k]["tx"]
            if tx["board"] == name:
                packages = {pin.split(".")[0] for pin in tx["active"]}
                assert len(packages) == 1
                drivers[packages.pop()] += y["front"]["load_ua"] * 1e-6
        assert set(drivers) == set(row["electrical"]["local_driver_stress_a"])
        for device, amp in drivers.items():
            close(row["electrical"]["local_driver_stress_a"][device], amp)
        if name != a["id"]:
            lp.power_case(row, origins[name], rec["levels"]["receiver_stress_ma"] * 1e-3, drivers, pins)
            revisit = run(name + "-thermal", dict(op="rail_audit", board=probe["board"], routes=probe["routes"],
                                                  conditions=row["design"]["recommended_conditions"]))
            assert revisit["ok"] and revisit["board"] == probe["key"]
            close(revisit["max_rise_k"], row["review"]["power"]["max_rise_k"], 1e-5)
            rec["rise_k"] = revisit["max_rise_k"]
            continue

        status = a["post_edit"]
        assert status["conditional_screen"] and status["probe_key"] == probe["key"]
        assert status["retained_pickups"] == 4
        assert origins[name]["logic"]["pin"] == "LP.2"
        for bound, expected in zip(origins[name]["logic"]["range_v"], [3.0855, 3.432], strict=True):
            close(bound, expected)
        before = origins[name]["design"]
        assert before["key"] != row["design"]["key"] != probe["key"]
        for branch in before["local_sense"]["branches"]:
            path = branch["path"]
            assert len(path) > 1 and any(
                all([x, y, 1] in r["lines"] for x, y in zip(path, path[1:]))
                for r in probe["routes"]
            )
        close(status["receiver_a"], 26e-6)
        close(status["driver_allowance_a"], drivers["UR"])
        close(status["current_ma"], 110 + 2e3 * 3.432 / (4700 * .99 * .9945)
              + 1000 * drivers["UR"] + .026)
        close(status["current_ma"] + status["rated_margin_ma"], 500)
        models = [(.90, 500, "point", False), (.85, 500, "point", False),
                  (.80, 500, "point", False), (.80, 500, "slices", False),
                  (.80, 250, "point", False), (.65, 250, "point", True)]
        rec["joined"] = []
        for i, (case, extra) in enumerate(zip(status["studies"], models, strict=True)):
            single = joined(case, status["gate"], drivers["UR"], extra, probe["key"])
            check = run(f"power-{i}", dict(op="rail_audit", board=probe["board"], routes=probe["routes"],
                                           conditions=case["conditions"]))
            assert check["board"] == probe["key"] and check["ok"] == case["ok"]
            close(check["max_rise_k"], single["max_rise_k"], 1e-5)
            close(check["copper_w"], case["audit"]["copper_w"])
            rec["joined"].append(single)
        close(max(z["max_rise_k"] for z in rec["joined"][:-1]), a["worst_conversion_k"])
        assert not a["adverse_sensitivity"]["ok"]
        close(a["adverse_sensitivity"]["efficiency_assumed"], .65)
        close(a["adverse_sensitivity"]["max_rise_k"], rec["joined"][-1]["max_rise_k"])
        original = status["studies"][2]
        changes = {
            "stale_key": lambda x: x["audit"].update(board="pre_edit"),
            "shifted_return": lambda x: x["conditions"]["loads"][5].update(sink=["UBUF1.14", "UP.1"]),
            "double_tx": lambda x: x["conditions"]["loads"][3].update(amps=2e-3),
            "false_efficiency": lambda x: x.update(efficiency_assumed=1),
            "lost_gate": lambda x: x["conditions"]["loads"].pop(),
            "nc_heat": lambda x: x["conditions"]["watts"].update({"UC.8": 1e-3}),
            "missing_dir": lambda x: x.update(external_dir_w=0.),
        }
        for fault, apply in changes.items():
            alternate = deepcopy(original)
            apply(alternate)
            try:
                joined(alternate, status["gate"], drivers["UR"], models[2], probe["key"])
            except AssertionError:
                continue
            raise AssertionError(fault)
        rec["mutations_rejected"] = list(changes)

    cold = run("materialized", replay)
    assert cold["key"] == ref["key"] and "power_recovery" not in cold
    assert cables(cold) == cables(d)
    for r in cold["recovery"]["boards"]:
        assert r["review"]["candidate"]["key"] == rows[r["id"]]["review"]["candidate"]["key"]
    bad = run("rejected", dict(q, recover=False))
    assert bad.get("error") and not bad.get("ok")
    save("summary", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
