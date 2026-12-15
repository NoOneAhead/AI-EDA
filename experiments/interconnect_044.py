"""Rebuild independent routed boards and challenge one-to-one cable allocation."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import time


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args.add_argument("--library", type=Path)
    args.add_argument("--input", type=Path)
    args.add_argument("--exe", required=True, type=Path)
    args.add_argument("--out", required=True, type=Path)
    a = args.parse_args()
    root, out, exe = a.root.resolve(), a.out.resolve(), a.exe.resolve()
    out.mkdir(parents=True, exist_ok=False)
    lib = (a.library or root / "library").resolve()
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    costs = {}

    def run(label, q, rejected=None):
        data = json.dumps(q, ensure_ascii=False, separators=(",", ":")).encode()
        (out / (label + ".source.json")).write_bytes(data)
        start = time.monotonic()
        p = subprocess.run([exe, "hdi", "-"], cwd=root, env=env, input=data,
                           capture_output=True, timeout=300)
        (out / (label + ".json")).write_bytes(p.stdout)
        costs[label] = {"ms": round(1000*(time.monotonic()-start), 2),
                        "input_bytes": len(data), "output_bytes": len(p.stdout), "exit": p.returncode}
        value = json.loads(p.stdout)
        if rejected is not None:
            require(rejected in value.get("error", ""), (label, value.get("error")))
        else:
            require(not p.returncode and "error" not in value, (label, value.get("error")))
        return value

    q = json.loads((a.input or root / "examples/acceptance/interconnect.json").read_bytes())
    q["detail"] = True
    nested = run("nested", q)
    require(nested["wiring_ok"] and not nested["ok"] and not nested["qualified"]
            and nested["status"] == "electrical_hold", "nested status")
    active = deepcopy(q)
    for item in active["boards"]:
        board = run("board-" + item["id"], item["design"] | {"detail": True})
        item["design"] = board
        require(board["solution"]["ok"], "board open")
        require(nested["generation"][item["id"]]["board_key"] == board["key"], "regeneration drift")
    cold = run("active", active)
    require(cold["key"] == nested["key"] and cold["cables"] == nested["cables"], "cable drift")
    require(sum(i.get("issue") == "upstream_unreplayed" for i in cold["holds"]) == 3,
            "trusted external evidence")
    brief = run("brief", active | {"detail": False})
    require(brief["key"] == nested["key"] and "cables" not in brief, "compact evidence")
    all_housings, pins = set(), set()
    margins = []
    for cable in nested["cables"]:
        for h in cable["housings"]:
            key = (h["board"], h["jack"])
            require(key not in all_housings and not set(h["empty"]).intersection(h["used"]),
                    "shared housing or cavity ambiguity")
            all_housings.add(key)
        for wire in cable["wires"]:
            for end in ("a", "b"):
                v = wire[end]
                key = (v["board"], v["pin"])
                require(key not in pins and int(v["pin"].split(".")[-1]) == v["contact"],
                        "repeated physical terminal")
                pins.add(key)
            if wire["signal"] == "GND":
                require(wire["a"]["role"] == wire["b"]["role"] == "ground", "return")
            else:
                require({wire[x]["role"] for x in ("a", "b")} == {"input", "output"}, "contention")
                margins.append(wire["dc"])
    require(len(pins) == 20 and len(all_housings) == 6 and len(margins) == 8, "assignment size")
    require(all(x["input_domain_margin_v"] < 0 < min(x["high_margin_v"], x["low_margin_v"],
                x["drive_margin_ma"]) for x in margins), "confusing thresholds and operating envelope")
    for keep in (0, 1):
        z = deepcopy(active)
        z["boards"] = [z["boards"][0], z["boards"][1+keep]]
        z["links"] = [z["links"][keep]]
        require(run("two-" + str(keep), z)["wiring_ok"], "independent two-board matching")
        link = z["links"][0]
        link["a"], link["b"] = link["b"], link["a"]
        require(run("reversed-" + str(keep), z)["wiring_ok"], "reversed board ordering")
    z = deepcopy(active)
    z["links"][1]["fixed"] = [["JS2.2", "JSPI.2"], ["JG1.1", "JSPI.6"]]
    chosen = run("pinned", z)
    require(chosen["wiring_ok"] and chosen["selected"][1]["a"] == "s2", "forced selection")
    need = {tuple(row) for row in z["links"][1]["fixed"]}
    wires = chosen["cables"][1]["wires"]
    require(need.issubset({(x["a"]["pin"], x["b"]["pin"]) for x in wires}), "literal pin lock")
    failed = []

    def fault(tag, edit, reason=None, status="conflict", sample=active):
        v = deepcopy(sample)
        edit(v)
        result = run("reject-" + tag, v, reason)
        if reason is None:
            require(not result["wiring_ok"] and not result["ok"] and result["status"] == status,
                    (tag, result.get("status")))
        failed.append(tag)

    def assign(*path):
        def edit(v):
            for field in path[:-2]:
                v = v[field]
            v[path[-2]] = path[-1]
        return edit

    def lock_io(v):
        for port in v["boards"][0]["ports"]:
            aux = "DIR" if port["protocol"] == "uart" else "DRDY"
            port["signals"][aux] = ["JG1.1"]

    def pin_collision(v):
        v["links"][0]["fixed"] = [["JG1.1", "JLR.4"]]
        v["links"][1]["fixed"] = [["JG1.2", "JSPI.6"]]
        for port in v["boards"][0]["ports"]:
            if port["protocol"] == "spi":
                port["signals"]["DRDY"] = ["JG1.2"]

    fault("same-pin", lock_io)
    fault("split-housing", pin_collision)
    fault("wrong-direction", assign("boards", 1, "ports", 0, "role", "controller"))
    fault("serial-rate", assign("links", 0, "rate_hz", 1000001))
    fault("original-clock", assign("links", 1, "rate_hz", 20000000))
    fault("clock-plan", assign("links", 1, "rate_hz", 1000000))
    fault("power-at-logic", assign("boards", 1, "ports", 0, "signals", "TX", ["JTEST.1"]))
    fault("crossover", assign("links", 1, "fixed", [["JS1.3", "JSPI.4"]]))
    fault("wrong-gnd", assign("boards", 1, "ports", 0, "signals", "GND", ["JLR.3"]))
    fault("missing-return", lambda v: v["boards"][1]["ports"][0]["signals"].pop("GND"))
    fault("missing-control", lambda v: v["boards"][1]["ports"][0]["signals"].pop("DIR"))
    fault("polarity", assign("boards", 1, "supply", "pins", ["JPWR.2", "JPWR.1"]), "polarity")
    fault("narrow", assign("boards", 0, "logic", "range_v", [3.3, 3.3]), "regulator corners")
    fault("overvoltage", assign("boards", 0, "supply", "source_v", [4.8, 5.5]), "voltage range")
    fault("pseudo-source", assign("boards", 1, "logic", "pin", "JTEST.1"), "independent logic")
    fault("power-transfer", assign("links", 0, "transfer_power", True), "unknown field")
    fault("wrong-schematic", lambda v: v["boards"][2]["design"]["schematic"]["nets"]["DIN"].pop(),
          "schematic mismatch")
    fault("open", assign("boards", 1, "design", "solution", "routes", []), "cold DRC")
    fault("wrong-key", assign("boards", 1, "design", "key", "changed"), "board key")
    fault("budget", assign("budget", 1), status="search_budget")
    fault("nested-budget", assign("generation_budget", 12), "aggregate nested", sample=q)
    fault("recursive", assign("boards", 0, "design", "op", "interconnect"), "nested generator", sample=q)
    fault("bad-board", assign("boards", 0, "design", "max_pitch_um", 700), status="generation_failed", sample=q)
    # Re-verify the historical switched-supply board as an upstream failure.
    variant = deepcopy(active)
    other = variant["boards"][1]
    other["design"] = run("converter", q["boards"][1]["design"] |
                          dict(buck_efficiency=0.90, local_pickup=True, detail=True))
    other["logic"] = dict(pin="LP.2", range_v=[3.0855, 3.432])
    switched = run("switched", variant)
    require(switched["wiring_ok"] and not switched["ok"]
            and any(item.get("issue") == "upstream" for item in switched["holds"]),
            "converter must retain its hold")
    summary = dict(key=nested["key"], holds=nested["holds"], contacts=len(pins),
                   housings=len(all_housings), generation=nested["generation"],
                   minimums={name: min(v[name] for v in margins)
                             for name in ("high_margin_v", "low_margin_v",
                                          "input_domain_margin_v", "drive_margin_ma")},
                   tests=failed, costs=costs, qualified=False, measured=False)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n", "utf8")
    print(json.dumps(dict(contacts=len(pins), housings=len(all_housings),
                          holds=nested["holds"], rejected=len(failed))))


if __name__ == "__main__":
    main()
