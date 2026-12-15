"""Supplemental DC and thermal load sweeps for VDDUSB-powered GPIO outputs.
The internal driver loss is bounded for the 8 mA data-sheet point. The wire
drop between GPIO and external load is outside this rail model.
"""

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
from common_024 import run, sha, EXE
from delivery_042 import read, save, match, require, partition


def actual_paths(design):
    s = design["schematic"]
    api = design["mux"]
    owners = partition(s["nets"], s["nc"])

    def one(items, label):
        require(len(items) == 1, "AMBIGUOUS", label)
        return items[0]

    mcu = one([k for k, v in s["bom"].items() if v == "STM32F413ZHJ6"], "MCU")
    rail = mcu + ".C11"
    match(owners[rail], "V33", "VDDUSB", "supply")
    ground = design["solution"]["board"]["ground"]
    table = []
    for pin, ball in (("PA11", "C12"), ("PA12", "B12")):
        line = owners[mcu + "." + ball]
        require(
            line
            and line.startswith("GPIO")
            and api[line]["af"] is None
            and api[line]["pin"] == pin
            and api[line]["ball"] == ball
            and api[line]["role"] == "signal",
            "USB_GPIO",
            pin,
        )
        slot = one([t for t in s["nets"][line] if t.split(".")[0] != mcu], pin)
        jack = slot.split(".")[0]
        match(s["bom"][jack], "TSM-109-01-L-SV", "GPIO_PORT", jack)
        ret = one([g for g in s["nets"][ground] if g.startswith(jack + ".")], jack)
        table.append(
            dict(
                port=pin,
                ball=mcu + "." + ball,
                vdd=rail,
                signal=line,
                pin=slot,
                return_pin=ret,
            )
        )
    return table


def scenario(design, ma):
    require(ma in (0, 4, 8), "LOAD", "current per pin")
    table = actual_paths(design)
    domains = deepcopy(design["power_domains"])
    bank = {d["name"]: d for d in domains}
    case = deepcopy(design["recommended_conditions"])
    regulator = bank["VIN"]["feed"][0].split(".")[0]
    voltage = design["selected"]["input_v"][1]
    match(
        (voltage, case["max_drop_fraction"], case["ambient_c"], case["max_rise_c"]),
        (5.25, 0.02, 45, 30),
        "BASE",
        "limits",
    )
    nominal = bank["VIN"]["current_a"]
    path = bank["VDDUSB"]
    match((path["feed"], path["current_a"]), ([table[0]["vdd"]], 0.0), "BASE", "VDDUSB")
    if not ma:
        return case, domains, 0.0
    # These two physical endpoints share the return on their own header.
    ret = table[0]["return_pin"]
    match(ret, table[1]["return_pin"], "GROUND", "common header")
    current = ma * len(table) * 0.001
    path.update(
        current_a=current,
        returns=[ret],
        per_return_max_a=None,
        basis="Two high-side PA11/12 GPIO currents return through the dedicated external logic header ground. Omitted quiescent, input and switching currents unknown.",
    )
    require(current < path["per_feed_max_a"], "ABSOLUTE_LIMIT", "VDDUSB")
    bank["VIN"]["current_a"] += current
    vin = [
        i
        for i in case["loads"]
        if i["sink"] == [bank["VIN"]["feed"][0], bank["VIN"]["returns"][0]]
    ]
    require(
        len(vin) == 1 and math.isclose(vin[0]["amps"], nominal), "CURRENT", "supply"
    )
    vin[0]["amps"] += current
    case["loads"].append(
        dict(
            source=path["source"],
            sink=[path["feed"][0], ret],
            voltage_v=3.3,
            amps=current,
        )
    )
    case["basis"] += (
        f" Two sourcing GPIOs PA11/12 at {ma} mA each. External loads. High-side driver loss at 0.4 V assumed. Additional Iq unknown."
    )
    vr = 3.3 * (1 - 0.015)
    for k in ("1", "2", "3", "5"):
        case["watts"][regulator + "." + k] += current * (voltage - vr) / 4
    for p in table:
        case["watts"][p["ball"]] = 0.4 * ma * 0.001
    external = current * (vr - 0.4)
    require(
        abs(
            math.fsum(case["watts"].values()) + external - (nominal + current) * voltage
        )
        < 1e-12,
        "ENERGY",
        "scenario before copper",
    )
    return case, domains, external


def audit(design, exe, full=True):
    result = dict(
        engine_sha256=sha(exe),
        board=design["key"],
        measured=False,
        qualified=False,
        pins=actual_paths(design),
        cases=[],
        limits=[
            "These are declared subsystem loads, not an operating guarantee. External board rails and high-side output states are independent assumptions.",
            "The two physical GPIO traces and off-board contacts are excluded from the source-drop model and external heat is accounted outside the board.",
            "Capacitor bias, quiescent VDDUSB, loaded regulator ground current, other GPIO loads, SPI dynamics, regulator regulation, and startup remain unknown.",
            "The inherited zero-current row excludes VDDUSB and the 25 mA row uses the absolute limit only. They cannot establish an allowed continuous load.",
            "Thermal feedback reports a PCB cell estimate. Junction temperature is not inferred.",
        ],
    )
    sol = design["solution"]
    for ma in (0, 4, 8, None):
        if ma is None:
            case = design["sensitivity_conditions"]
            dom = design["sensitivity_domains"]
            ext = 0
        else:
            case, dom, ext = scenario(design, ma)
        op = dict(board=sol["board"], routes=sol["routes"], detail=True)
        analysis = run(dict(op, op="rail_audit", conditions=case), exe=exe)
        match(analysis["board"], design["key"], "THERMAL_KEY", ma)
        require(
            analysis["converged"]
            and abs(analysis["balance_w"]) < 1e-6
            and not analysis["measured"]
            and not analysis["qualified"],
            "THERMAL_BALANCE",
            ma,
        )
        for p in analysis["terminals"]:
            x, g = p["source"]
            y, r = p["sink"]
            volts = analysis["port_volts"]
            require(
                abs((volts[x] - volts[y]) * 1000 - p["feed_mv"]) < 1e-7
                and abs((volts[r] - volts[g]) * 1000 - p["return_mv"]) < 1e-7,
                "VOLTAGE",
                p["sink"],
            )
        data = dict(
            per_gpio_ma=ma,
            external_load_w=ext,
            thermal=analysis,
            conditions=case,
            peak_margin_k=case["max_rise_c"] - analysis["max_rise_k"],
            envelopes=[],
        )
        for factor in [4, 5] if full and ma == 8 else [4]:
            e = run(
                dict(
                    op,
                    op="rail_envelope",
                    domains=dom,
                    pitch_um=500,
                    plane_refinement=factor,
                    copper_c=75.0,
                    max_drop_fraction=0.02,
                ),
                exe=exe,
            )
            require(
                e["board"] == design["key"]
                and all(m["residual_a"] < 1e-7 for m in e["conductors"].values()),
                "RESIDUAL",
                ma,
            )
            data["envelopes"].append(dict(factor=factor, dc=e))
        result["cases"].append(data)
        print(
            json.dumps(
                dict(
                    ma=ma,
                    rise_k=analysis["max_rise_k"],
                    status=analysis["status"],
                    dc_margin_mv=[v["dc"]["min_margin_mv"] for v in data["envelopes"]],
                )
            ),
            flush=True,
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assembly", type=Path, required=True)
    cli.add_argument("--exe", type=Path, default=EXE)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    report = audit(read(args.assembly), args.exe)
    report.update(input_sha256=sha(args.assembly))
    save(args.out, report)
