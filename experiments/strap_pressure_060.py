"""Rebuild static pressure cases on a routed header candidate; no old switch pressure."""

from copy import deepcopy
from math import fsum, isfinite
from strap_dc_060 import (
    RAIL,
    LEAK,
    SUPPLY,
    need,
    one,
    wiring,
    boot,
    reset,
    paths,
    resistance,
    domains,
    digest,
)


def conditioned(src, query, access, *, feed=None):
    p = src["supply_audit"]
    need(p == query["supply_audit"], "parent audit")
    board = deepcopy(query["board"])
    board["rules"]["priority"] = access["board"]["rules"]["priority"]
    need(board == access["board"], "placement or board rule mutation")
    design = dict(query, board=access["board"])
    info = wiring(src, design)
    sch = query["schematic"]
    nets = sch["nets"]
    bom = sch["bom"]
    need(
        access["ok"] is True
        and access["status"] == "geometry_pass"
        and access["open"] == []
        and access["verification"]["ok"] is True
        and access["verification"]["open"] == []
        and sorted(row["net"] for row in access["routes"]) == sorted(nets)
        and access["board"]["parts"] == query["board"]["parts"],
        "access mismatch",
    )
    copper = paths(src, access, info)
    need(
        all(x["path_screen_positive"] for x in copper["controls"].values()),
        "assumed wire limit",
    )
    b = boot(**info["boot"])
    r = reset(**info["reset"])
    need(b["dc_margins_positive"] and r["static_positive"], "control infeasible")
    budget = domains(src, query, info, b, r)
    branches = {x["name"]: x for x in budget["stress_domains"]}
    tap = info["vtref"]
    common = info["common"]
    legs = {x["net"]: x for x in p["contacts"]["legs"]}
    nr = legs["NRST"]
    divider = p["contacts"]["boot_divider"]
    upper = divider["top"] + ".1"
    lower = divider["bottom"] + ".2"
    external = nr["rail_pin"]
    controller = src["mux"]["controller"]
    default = src["terminal_map"][controller + ".VDD_2"]
    if feed is None:
        feed = default
    need(
        feed in branches["controller"]["feed"] and feed in nets["VCC"],
        "invalid internal stress feed",
    )
    bias = one(x for x in p["cases"] if x["id"] == "declared_high")
    c = deepcopy(bias["conditions"])
    reg = p["regulator_id"]
    vin = one(x for x in c["loads"] if x["sink"] == [reg + ".1", reg + ".2"])
    idle = one(x for x in c["loads"] if x["sink"] == [upper, lower])
    need(idle["source"] == [reg + ".5", reg + ".2"], "regulator path")
    c["loads"].remove(idle)
    watts = c["watts"]
    for terminal in (upper, lower):
        watts.pop(terminal)
    table = {}
    for name, plus, minus in (
        ("strap_bias", upper, lower),
        ("strap_link", tap, lower),
        ("open_drain_bias", external, common),
        ("open_drain_internal", feed, common),
    ):
        row = branches[name]
        need(
            plus in row["feed"] and row["returns"] == [minus], "branch mismatch " + name
        )
        current = row["current_a"]
        table[name] = current
        c["loads"].append(dict(idle, sink=[plus, minus], amps=current))
    # Each output current enters the input once; no residual R10 idle branch.
    local = fsum(x["amps"] for x in c["loads"] if x["source"] == idle["source"])
    iq = bias["ground_stress_ua"] * 1e-6
    vin["amps"] = local + iq
    diss = (vin["voltage_v"] - idle["voltage_v"]) * local + vin["voltage_v"] * iq
    for terminal in (reg + ".1", reg + ".2", reg + ".5"):
        watts[terminal] = diss / 3
    heat = {}

    def resistor(pad, amps):
        need(pad not in watts and pad not in heat and amps > 0, "duplicate resistor")
        heat[pad] = amps**2 * resistance(bom[pad.split(".")[0]])[1]

    resistor(upper, table["strap_bias"])
    resistor(lower, table["strap_bias"] + table["strap_link"] + max(LEAK))
    resistor(legs["BOOT0"]["series"] + ".1", table["strap_link"])
    resistor(external, table["open_drain_bias"])
    if info["limited"]:
        resistor(
            nr["series"] + ".1", table["open_drain_bias"] + table["open_drain_internal"]
        )
    # Internal pull and sensitivity charge allocated to this pad once. The full supply swing
    # is not counted a second time as MCU heat after accounting for the series resistor.
    delta = max(RAIL) - r["asserted_v"][0]
    internal = r["asserted_internal_ma"][1] * 1e-3
    need(
        abs(table["open_drain_internal"] - internal - max(LEAK)) < 1e-12,
        "internal split",
    )
    heat[feed] = internal * delta + max(LEAK) * max(SUPPLY)
    for pad, w in heat.items():
        watts[pad] = watts.get(pad, 0.0) + w
    c["basis"] = (
        "Simultaneous independent DC branch maxima, jumper from reference and open-drain to common. "
        "Unloaded VTref pressure; NRST internal feed sample "
        + feed
        + ". Per-resistor upper heat products, no wire/probe dissipation, dynamic, leakage or operational guarantee."
    )
    cases = []
    pins = {pad: net for net, terms in nets.items() for pad in terms}
    for raw in p["cases"]:
        held = raw["id"] == "held_pressure"
        cond = c if held else deepcopy(raw["conditions"])
        pairs = set()
        for row in cond["loads"]:
            u, v = row["source"]
            x, y = row["sink"]
            need(
                pins[u] == pins[x]
                and pins[v] == pins[y] == "GND"
                and (x, y) not in pairs
                and row["amps"] >= 0
                and isfinite(row["amps"]),
                "pressure terminals",
            )
            pairs.add((x, y))
        need(
            all(
                pin in pins and isfinite(value) and value >= 0
                for pin, value in cond["watts"].items()
            ),
            "power terminals",
        )
        cases.append(dict(id=raw["id"], conditions=cond))
    need(sum(i["id"] == "held_pressure" for i in cases) == 1, "missing pressure")
    evidence = dict(
        board=digest(access["board"]),
        routes=digest(access["routes"]),
        id="held_pressure",
        conditions=digest(c),
        stress_domains=budget["stress_domains"],
        control_amps=table,
        control_w=heat,
        sample=feed,
        controller_source_proven=False,
        local_ma=1000 * local,
        ldo_local_w=diss,
        total_heat_w=fsum(watts.values()),
        contact_load_upper_ma=None,
        mcu_operating_upper_ma=None,
        vtref_operating_upper_ma=None,
        initial_reset_ma=r["capacitor_initial_ma"],
        unmodelled=[
            "simultaneous_probe_and_cable",
            "release_reverse_current",
            "regulator_dynamic_and_IGND",
            "control_transient",
            "operating_leakage",
            "local_heat_and_pulse_limits",
        ],
        qualified=False,
        adopted=False,
    )
    return cases, evidence


def cases(src, query, access, *, feed=None):
    """List of {id,conditions}; pass each conditions to rail_audit along with this exact access."""
    return conditioned(src, query, access, feed=feed)[0]
