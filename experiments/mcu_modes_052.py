"""F103 current evidence matrix on the actual carrier. No firmware assumptions are certified."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess

from supply_review_052 import check, require, same

DS5319 = "https://www.st.com/resource/en/datasheet/stm32f103c8.pdf"
REV = "1e54ce18e6c34c5b4a78986f26e245e143748c721009fc9af5953795c30686bc"
# Rev 20 pp.40–41, tables 13 and 14. All-peripheral rows, TA=85 C.
FLASH = {8: 8.6, 16: 14.7, 24: 19.9, 36: 28.6, 48: 36.1, 72: 50}
RAM = {8: 7.5, 16: 12.5, 24: 17.5, 36: 24, 48: 31.5, 72: 48}
# Per-peripheral clocking estimates in uA/MHz from table 19 pp.49–50.
COEFF = {
    "AHB": {"BusMatrix": 8.33},
    "APB1": {
        "APB1-Bridge": 10.28,
        "USART2": 12.22,
        "USART3": 12.22,
        "I2C1": 10.0,
        "I2C2": 10.0,
    },
    "APB2": {
        "APB2-Bridge": 3.75,
        "GPIOA": 6.67,
        "GPIOB": 6.53,
        "GPIOD": 6.53,
        "USART1": 11.94,
    },
}


def derive(d):
    require(
        d["key"] == d["timing"]["conditions"]["design_key"], "clock and copper revision"
    )
    check(d)
    data = d["supply_audit"]
    ctrl = data["source"]["controller"]
    require(
        ctrl["source_sha256"] == REV and ctrl["mpn"] == d["mux"]["mpn"], "MPU source"
    )
    require(
        dict(zip(ctrl["flash_hclk_mhz"], ctrl["flash_ma"], strict=True)) == FLASH,
        "current table",
    )
    require(data["split"]["net"] == "VEXT", "separate supply")
    clock = d["timing"]["contract"]
    selected = clock["clock_tree"]["selected"]
    record = d["timing"]["conditions"]["i2c"]["profile"]
    for k, k0 in (
        ("pre", "pre"),
        ("multiplier", "pll_x"),
        ("ahb", "hpre"),
        ("apb1", "ppre1"),
        ("ccr", "ccr"),
    ):
        require(selected[k] == record[k0], "clock mismatch " + k)
    require(selected["use_pll"] and clock["limits"]["hse_hz"] == 8000000, "HSE")
    hclk = 8 * selected["multiplier"] / selected["pre"] / selected["ahb"]
    same(hclk * 1e6, selected["hclk_hz"], "clock")
    p1 = hclk / selected["apb1"]
    same(p1 * 1e6, selected["pclk_hz"], "APB1")
    # APB2=AHB is a declared highest unprescaled exposure.
    clocks = {"AHB": hclk, "APB1": p1, "APB2": hclk}
    simultaneous = []
    units = set()
    used = {"BusMatrix", "APB1-Bridge", "APB2-Bridge"}
    outputs = []
    nets = {t: k for k, pins in d["schematic"]["nets"].items() for t in pins}
    for item in d["mux"]["selected"]:
        ic = item["unit"]
        require(ic not in units, "peripheral collision")
        units.add(ic)
        if ic != "SWD":
            used.add(ic)
        for function, s in item["assignments"].items():
            pin = "U2." + str(s["pad"])
            jack = item["header"] + "." + str(s["header_pin"])
            require(
                d["terminal_map"]["U2." + s["pin"]] == pin
                and d["roles"][pin] == s["role"]
                and nets[pin] == nets[jack] == s["net"],
                "mux assignment",
            )
            used.add("GPIO" + s["pin"][1])
            simultaneous.append(pin)
            if function in ("TX", "SWDIO"):
                outputs.append(
                    dict(unit=ic, pin=pin, header=jack, ground=item["header"] + ".2")
                )
    require(
        len(simultaneous) == 8
        and len(set(simultaneous)) == 8
        and len(outputs) == 3
        and "SWD" in units
        and len(units) == 4
        and sum(t.startswith("USART") for t in units) == 2
        and sum(t.startswith("I2C") for t in units) == 1,
        "concurrent interfaces",
    )
    rates = {
        ic: coeff * clocks[bus]
        for bus, items in COEFF.items()
        for ic, coeff in items.items()
        if ic in used
    }
    require(rates.keys() == used, "unmodeled active unit")
    rows = []
    for f in FLASH:
        bench = dict(AHB=f, APB1=f / 2, APB2=f)
        rows.append(
            dict(
                mhz=bench,
                flash_ma=FLASH[f],
                ram_ma=RAM[f],
                exact=bench == clocks,
                dominates_clocks=all(bench[b] >= x for b, x in clocks.items()),
            )
        )
    above = next((k for k in rows if k["dominates_clocks"]), None)
    require(above is not None, "no stress point for clock vector")
    cap = 50.0  # table 38 reference load, including the copper and receiving input
    rel = 1 + clock["positive_ppm"] * 1e-6
    require(1 <= rel < 1.01, "invalid crystal tolerance")
    same(selected["nominal_hz"] * rel, selected["fast_hz"], "I2C positive corner")
    same(d["timing"]["conditions"]["bus_pf"], 120.0, "I2C input load")
    for p in outputs:
        # UART 16x oversampling, alternating bits. SWD edge exposure is
        # hypothetical, not a proposed operating rate or debug clock bound.
        bus = p1 if p["unit"] in ("USART2", "USART3") else hclk
        bit_rate = bus * rel / (1 if p["unit"] == "SWD" else 16)
        p.update(
            total_pf=cap,
            bit_rate_mhz=bit_rate,
            rising_mhz=bit_rate / 2,
            mean_ma=cap * 3.399 * bit_rate / 2000.0,
        )
        require(nets[p["ground"]] == "GND", "external return")
    return dict(
        clock_mhz=clocks,
        clock_scope="APB2 /1 is an explicit high exposure. No programmed clock verification.",
        units=sorted(units),
        evidence=rows,
        first_covering_frequency_point=above,
        applicable_static_workload=any(r["exact"] for r in rows),
        clocked_peripheral_ua=rates,
        increment_ma=sum(rates.values()) / 1e3,
        incremental_scope="DS5319 table 19 with otherwise disabled peripherals. No upper-bound or additivity guarantee. Do not add a second time to all-peripheral examples.",
        outputs=outputs,
        board_upper_current_ma=None,
        temperature_c=85,
        test_conditions="Flash or RAM Dhrystone-equivalent, static unloaded input GPIOs, external clock and rated clock prescalers. These conditions differ from a crystal with concurrent data and debug ports.",
    )


def pressure(d, m, mode):
    """A mixed high-dissipation/low terminal-voltage stress envelope."""
    audit = d["supply_audit"]
    bench = m["first_covering_frequency_point"]
    case = next(r for r in audit["cases"] if r["core_ma"] == bench["flash_ma"])
    c = deepcopy(case["conditions"])
    c["basis"] = (
        "Conditional full-peripheral flash stress; 1mA oscillator stress and SWD + 2 UART outputs. I2C charge included in existing maximum resistor currents. External 80mA unchanged. No dynamic guarantee."
    )
    rail = c["loads"][2]["voltage_v"]
    source = c["loads"][0]["voltage_v"]
    require(
        c["loads"][0]["sink"] == ["U1.1", "U1.2"]
        and c["loads"][2]["source"] == ["U1.5", "U1.2"],
        "upstream supply",
    )
    # HSE drive test point (DS5319 table 22) is not an IC supply limit.
    # Use a separate 1 mA, specified at 3.3 V, as incremental exposure.
    additional = [("U2.48", "U2.47", 1.0)]
    for p in m["outputs"]:
        ma = p["mean_ma"] if mode == "capacitive" else 8.0
        additional.append(("U2.24", p["ground"], ma))
    extra = sum(r[2] for r in additional) * 1e-3
    io_drop_v = 0.4 if mode == "source_cmos_split" else 3.399
    remote_w = 0.0
    for i, (pin, ground, ma) in enumerate(additional):
        c["loads"].append(
            dict(
                source=["U1.5", "U1.2"],
                sink=[pin, ground],
                amps=ma / 1e3,
                voltage_v=rail,
            )
        )
        # DS5319 table 37 VDD-VOH for a sourced 8 mA, CMOS, 2.7<VDD<3.6.
        # A counterfactual all-on-chip allocation is retained separately.
        internal_v = io_drop_v if i else 3.399
        c["watts"][pin] += internal_v * ma / 1e3
        remote_w += (3.399 - internal_v) * ma / 1e3
    c["basis"] += (
        " Mode "
        + mode
        + " with remote output allocation "
        + str(remote_w)
        + " W. Single supply-pin and static CMOS assumptions, no verification of receiver or rate."
    )
    for p in ("U1.1", "U1.2", "U1.5"):
        c["watts"][p] += (source - rail) * extra / 3
    c["loads"][0]["amps"] += extra
    total = case["core_ma"] + extra * 1e3
    absolute = audit["source"]["controller"]["ivdd_absolute_ma"]
    require(absolute == 150 and total < absolute, "absolute VDD")
    # For a separate sink exposure the two I2C lines and the indicator can be
    # sinking while the UARTs and debug channel output low.
    sink = total + audit["current"]["indicator_pulls_ma"]
    return dict(
        mode=mode,
        absolute_ma=absolute,
        source_headroom_ma=absolute - total,
        separate_sink_headroom_ma=absolute - sink,
        conditions=c,
        output_dissipation_v=io_drop_v,
        remote_allocation_w=remote_w,
        mcu_stress_ma=case["core_ma"] + extra * 1e3,
        local_ma=case["local_ma"] + extra * 1e3,
        external_ma=case["external_with_preload_ma"],
        on_board_heat_w=sum(c["watts"].values()),
    )


def cases(d):
    m = derive(d)
    return dict(
        board=d["key"],
        status="UNKNOWN",
        measured=False,
        qualified=False,
        mpn=d["mux"]["mpn"],
        source=DS5319,
        rev20_sha256=REV,
        activity=m,
        evidence_gaps=[
            "No rated concurrent application current for this clock vector and code mix.",
            "No supplied UART/SWD receiver current, capacitance or activity.",
            "Table 22 oscillator drive test is not a supply limit. Table 37 data current is a port test.",
            "No transient, package-current, switching-loss, PLL-jitter or junction qualification.",
        ],
        scenarios=[
            pressure(d, m, k)
            for k in ("capacitive", "source_cmos_split", "source_test_current")
        ],
    )


def mutate(d):
    import copy

    flags = []

    def corrupt(x):
        x["timing"]["contract"]["clock_tree"]["selected"]["pclk_hz"] = 1

    def rail(x):
        x["supply_audit"]["cases"][3]["conditions"]["loads"][-2]["amps"] = 0

    def lost(x):
        x["mux"]["selected"].pop()

    def wrong(x):
        x["mux"]["selected"][0]["assignments"]["SWDIO"]["pad"] = 7

    def max_value(x):
        x["supply_audit"]["source"]["controller"]["flash_ma"][-1] = 5

    def stale(x):
        x["timing"]["conditions"]["design_key"] = "stale"

    def cap(x):
        x["timing"]["conditions"]["bus_pf"] = 60

    def fast(x):
        x["timing"]["contract"]["positive_ppm"] = 0

    for action in [corrupt, rail, lost, wrong, max_value, stale, cap, fast]:
        x = copy.deepcopy(d)
        action(x)
        try:
            cases(x)
        except (KeyError, ValueError, TypeError):
            flags.append(action.__name__)
        else:
            raise ValueError("mutation accepted: " + action.__name__)
    return flags


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pitch", type=int, nargs="+", default=[500, 200])
    a = p.parse_args()
    raw = a.source.read_bytes()
    d = json.loads(raw)
    report = cases(d)
    report.update(
        negative_tests=mutate(d), source_sha256=hashlib.sha256(raw).hexdigest()
    )
    for case in report["scenarios"]:
        case["runs"] = []
        grids = [(p, 4 if p >= 500 else 1, "slices") for p in a.pitch] + [
            (500, 1, "point")
        ]
        for pitch, ref, source in grids:
            c = case["conditions"] | dict(
                pitch_um=pitch, plane_refinement=ref, heat_model=source
            )
            request = dict(
                op="rail_audit", board=d["board"], routes=d["routes"], conditions=c
            )
            r = subprocess.run(
                [str(a.exe.resolve()), "hdi", "-"],
                input=json.dumps(request).encode(),
                stdout=subprocess.PIPE,
                check=False,
            )
            response = json.loads(r.stdout)
            require(
                response.get("board") == d["key"] and "max_rise_k" in response,
                "missing solved copper",
            )
            require(
                response["converged"]
                and response.get("heat_model", "point") == source
                and len(response["terminals"]) == len(c["loads"]),
                "incomplete solve",
            )
            for t, ll in zip(response["terminals"], c["loads"], strict=True):
                require(
                    t["source"] == ll["source"] and t["sink"] == ll["sink"],
                    "incorrect terminal order",
                )
            print(
                case["mode"],
                source,
                pitch,
                response["max_rise_k"],
                response["ok"],
                flush=True,
            )
            case["runs"].append(
                dict(
                    heat_model=source,
                    pitch_um=pitch,
                    plane_refinement=c["plane_refinement"],
                    solved=response,
                )
            )
    with a.out.open("x", encoding="utf8") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    main()
