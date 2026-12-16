"""Read-only F072 boot-strap and open-drain reset screen. No hardware operation."""

from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from math import isfinite, log, log1p, fsum
from pathlib import Path

from clock_feedback_053 import wire
import mcu_demand_054 as demand
import mcu_supply_f0 as old
import mcu_leakage_056 as leakage
from rail_budget_059 import initial

IO = "ca7d6706a5e7f51036db8524338029e94b47518f907051c20a634fbdc0dddea3"
PRECISION = "2f065601e855ea50581e546e108c460e91adcd9d48ed6e689f00063aa808dcbd"
QUALIFIED = "74a47fa75c45cd732a9d38b3111eb16c6b4b1720a3eefd7ef0fca5b484167da9"
RAIL = (3.201, 3.399)
RETURN = (-0.050, 0.050)
SUPPLY = (3.151, 3.449)
LEAK = (-1e-6, 1e-6)
LEAD = 1.0
OD = 0.4
FAMILY = "https://www.vishay.com/docs/20035/dcrcwe3.pdf"


def need(value, msg):
    if not value:
        raise ValueError("E_STRAP " + msg)


def one(seq):
    x = list(seq)
    need(len(x) == 1, "ambiguous pin")
    return x[0]


def unique(x):
    m = dict(x)
    need(len(m) == len(x), "duplicate key")
    return m


def load(path, expected=None):
    raw = Path(path).read_bytes()
    digest = sha256(raw).hexdigest()
    need(expected is None or digest == expected, "authority digest")
    return json.loads(raw, object_pairs_hook=unique), digest


def resistance(mpn):
    return tuple(map(float, initial(mpn)))


def span(seq):
    return [min(seq), max(seq)]


def read_project(d):
    old.check(d)
    controls = leakage.assess(d)
    base = Path(old.__file__).resolve().parent
    io, _ = load(base / "io_evidence_058.json", IO)
    s = io["sources"]
    a = d["supply_audit"]
    c = a["contacts"]
    spec = c["conditions"]
    need(
        s["f0"]["sha256"] == old.ST
        and d["mux"]["mpn"] == old.F0
        and a["source"]["controller"]["io_source_test_ma"] == 8
        and c["reference_allowance_mv"] == 50
        and c["signal_allowance_ohm"] == 1
        and spec["nrst_ohm"] == [25000, 55000]
        and spec["nrst_high"] == [0.445, 0.398]
        and spec["nrst_low"] == [0.3, 0.07]
        and spec["boot_vil"] == [0.3, -0.3]
        and spec["boot_vih"] == [0.2, 0.95]
        and spec["boot_leak_ua"] == 1
        and spec["divider_option"]["boot_input_v"] == [0, 5.5]
        and c["extra_assumed_leak_ua"] == 1
        and controls["reset"]["part"]["nominal_uf"] == 0.1
        and [round(t, 6) for t in a["output_spec_v"]] == list(RAIL),
        "F072 model",
    )
    return controls, {k: s[k] for k in ("f0", "rmf0")}


def wiring(src, d):
    """Verify exactly the control-network removals and the newly connected spare."""
    controls, sources = read_project(src)
    p = src["supply_audit"]
    hi = one(x for x in src["mux"]["selected"] if x["unit"] == "SWD")
    debug = hi["header"]
    hdr = src["headers"][hi["interface"]]
    need(hdr["id"] == debug and len(hdr["pins"]) == 5, "debug")
    before = src["schematic"]
    after = d["schematic"]
    need(set(after) == {"bom", "nc", "nets"}, "schematic type")
    old_parts = {v["id"]: v for v in src["board"]["parts"]}
    parts = {v["id"]: v for v in d["board"]["parts"]}
    need(
        len(parts) == len(d["board"]["parts"])
        and {i: x["mpn"] for i, x in parts.items()} == after["bom"],
        "BOM/board disagreement",
    )
    exposed = one(
        x for x in before["nc"] if x.startswith(debug + ".") and x not in after["nc"]
    )
    reset = debug + "." + str(hdr["pins"].index("NRST") + 1)
    rail = controls["swd"]["pad"]
    gnd = debug + "." + str(hdr["pins"].index(src["board"]["ground"]) + 1)
    limited = d["limited"]
    need(
        type(limited) is bool
        and exposed == d["exposed"]
        and reset == d["reset"]
        and sorted(after["nc"] + [exposed]) == sorted(before["nc"]),
        "reset/strap alias or spare",
    )
    c = p["contacts"]
    legs = {a["net"]: a for a in c["legs"]}
    n, b = legs["NRST"], legs["BOOT0"]
    remove = {b["switch"], n["switch"]}
    if not limited:
        remove.add(n["series"])
    need(
        sorted(remove) == sorted(d["drop"])
        and parts.keys() == old_parts.keys() - remove,
        "control deletion",
    )
    bypin = {
        pin: key
        for key, pins in before["nets"].items()
        for pin in pins
        if pin.split(".")[0] not in remove
    }
    bypin[reset] = n["leg"] if limited else n["net"]
    bypin[exposed] = b["leg"]
    pins = {pin: k for k, v in after["nets"].items() for pin in v}
    need(
        all(after["nets"].values())
        and len(pins) == sum(map(len, after["nets"].values()))
        and pins
        == bypin
        == {k + "." + p: v for k, x in parts.items() for p, v in x["bind"].items()},
        "changed net or orphan",
    )
    need(
        pins[src["terminal_map"][src["mux"]["controller"] + ".BOOT0"]] == "BOOT0"
        and pins[src["terminal_map"][src["mux"]["controller"] + ".NRST"]] == "NRST"
        and pins[rail] == "VCC"
        and pins[gnd] == "GND",
        "strap orientation",
    )
    for k, x in parts.items():
        package = deepcopy(old_parts[k]["package"])
        if k == debug:
            site = one(a for a in package["sites"] if debug + "." + a[0] == exposed)
            need(site[2] == "unused", "already in use")
            site[2] = "passive"
        need(
            x["mpn"] == old_parts[k]["mpn"] and x["package"] == package,
            "replacement needs review",
        )
    divider = c["boot_divider"]
    bom = after["bom"]
    return dict(
        limited=d["limited"],
        sources=sources,
        boot=dict(
            bottom=bom[divider["bottom"]],
            top=bom[divider["top"]],
            series=bom[b["series"]],
        ),
        reset=dict(
            pull=bom[n["bias"]],
            series=bom[n["series"]] if limited else None,
            nominal_nf=100.0,
        ),
        vtref=rail,
        tie=exposed,
        reset_port=reset,
        common=gnd,
        debug={
            key: debug + "." + str(v["header_pin"])
            for key, v in hi["assignments"].items()
        },
        old_load=b["common"],
        new_load=rail,
        old_ground=n["common"],
        new_ground=gnd,
    )


def lead(mpn, extra):
    a, b = resistance(mpn)
    return a, b + extra


def boot(bottom, top, series, wire=LEAD):
    need(type(wire) in (int, float) and isfinite(wire) and wire >= 0, "strap impedance")
    bias = []
    idle = []
    held = []
    path = []
    total = []
    ij = []
    ik = []
    room = []
    settle = []
    drop = []
    for rd, rp, rs, vdd, gnd, upper, supply, err in product(
        lead(bottom, LEAD),
        lead(top, LEAD),
        lead(series, wire),
        RAIL,
        RETURN,
        SUPPLY,
        SUPPLY,
        LEAK,
    ):
        G = 1 / rd + 1 / rp
        a = upper / rp + gnd / rd
        v0 = (a + err) / G
        v1 = (a + err + supply / rs) / (G + 1 / rs)
        m = 0.3 * vdd - 0.3
        threshold = 0.2 * vdd + 0.95
        i = (supply - v1) / rs
        need(abs(i + (upper - v1) / rp + (gnd - v1) / rd + err) < 1e-14, "BOOT0 KCL")
        idle.append(v0)
        held.append(v1)
        bias.append(1e3 * (upper - v1) / rp)
        path.append(i * 1000)
        total.append((i + (upper - v1) / rp) * 1000)
        ij.append(a * 1e6)
        ik.append((m * G - a) * 1e6)
        room.append(
            (supply - threshold) / (threshold * G - a - err) - resistance(series)[1]
        )
        settle.append((1 / G, 1 / (G + 1 / rs)))
        drop.append((upper - v0) / rp * 1e3)
    low = 0.3 * min(RAIL) - 0.3
    high = 0.2 * max(RAIL) + 0.95
    margin = min(min(idle), low - max(idle), min(held) - high, 5.5 - max(held))
    # Conditional one-pole timing per pF. C includes cable and pin.
    rise = fall = None
    if margin > 0:
        rise = (
            max(x[1] for x in settle)
            * 1e-3
            * log((min(held) - min(idle)) / (min(held) - high))
        )
        fall = (
            max(x[0] for x in settle)
            * 1e-3
            * log((max(held) - max(idle)) / (low - max(idle)))
        )
    return dict(
        idle_v=span(idle),
        strapped_v=span(held),
        margin_mv=1000 * margin,
        external_wire_for_high_max_ohm=min(room),
        wire_assumed_max_ohm=wire,
        idle_combined_sink_max_ua=min(ij),
        idle_combined_source_max_ua=min(ik),
        idle_bias_ma=span(drop),
        closed_bias_ma=span(bias),
        closed_wire_ma=span(path),
        closed_total_ma=span(total),
        conditional_resistor_bound_ma=1000 * max(SUPPLY) / resistance(series)[0],
        open_to_closed_ns_per_pf=rise,
        closed_to_open_ns_per_pf=fall,
        dc_margins_positive=margin > 0,
    )


def reset(pull, series, nominal_nf, wire=LEAD, vol=OD):
    need(
        all(
            type(x) in (int, float) and isfinite(x) and x >= 0
            for x in (nominal_nf, wire, vol)
        )
        and nominal_nf > 0
        and vol < min(SUPPLY),
        "reset pressure",
    )
    series_bounds = resistance(series) if series else (0.0, 0.0)
    path = (series_bounds[0], series_bounds[1] + wire)
    delta = []
    ext = []
    intr = []
    opened = []
    low = []
    high = []
    idc = []
    m = []
    room = []
    drive = []
    tz = []
    for rp, ri, rs, vdd, upper, lower, err in product(
        lead(pull, LEAD),
        (25000.0, 55000.0),
        path,
        RAIL,
        SUPPLY,
        (min(RETURN), max(RETURN) + vol),
        LEAK,
    ):
        G = 1 / rp + 1 / ri
        a = upper / rp + vdd / ri + err
        free = a / G
        charged = (rs * a + lower) / (1 + G * rs)
        i = a - G * charged
        need(abs(charged - rs * i - lower) < 1e-13, "reset KCL")
        vil = 0.3 * vdd + 0.07
        vih = 0.445 * vdd + 0.398
        delta.append(vil - charged)
        opened.append(1000 * (vdd - free) / ri)
        ext.append(1000 * (upper - charged) / rp)
        intr.append(1000 * (vdd - charged) / ri)
        low.append(charged)
        high.append(free)
        idc.append(1e3 * i)
        m.append(min(vil - charged, free - vih, charged + 0.3, vdd + 0.3 - free))
        room.append((vil - max(RETURN) - vol) / (a - vil * G) - series_bounds[1])
        drive.append(vil - max(RETURN) - path[1] * (a - vil * G))
        tz.append((rs / (1 + rs * G), 1 / G))
    # Pessimistic initial voltage for a high input with bounded net leakage.
    max_r = lead(pull, LEAD)[1]
    vmax = max(SUPPLY) + max(LEAK) * max_r
    vil = 0.3 * min(RAIL) + 0.07
    vih = 0.445 * max(RAIL) + 0.398
    held = release = None
    if min(delta) > 0 and min(high) > vih:
        held = (
            max(x[0] for x in tz) * nominal_nf * 1e-3 * log1p((vmax - vil) / min(delta))
        )
        release = (
            max_r
            * nominal_nf
            * 1e-3
            * log((min(high) - min(RETURN)) / (min(high) - vih))
        )

    def peak(u):
        return (u - min(RETURN)) * 1000 / path[0] if path[0] > 0 else None

    return dict(
        idle_v=span(high),
        asserted_v=span(low),
        static_sink_ma=span(idc),
        asserted_external_ma=span(ext),
        asserted_internal_ma=span(intr),
        released_internal_ma=span(opened),
        worst_pin_margin_mv=min(m) * 1000,
        asserted_logic_margin_mv=1000 * min(delta),
        allowable_vol_v=min(drive),
        wire_for_low_max_ohm=min(room),
        release_combined_sink_max_ua=1e6 * (min(SUPPLY) - vih) / max_r,
        release_combined_source_max_ua=1e6 * (min(RAIL) + 0.3 - max(SUPPLY)) / max_r,
        initial_bound_v=vmax,
        capacitor_initial_ma=peak(vmax),
        prior_3449mv_capacitor_ma=peak(max(SUPPLY)),
        nominal_nf=nominal_nf,
        fall_to_low_us=held,
        low_to_high_us=release,
        assertion_us=held + 0.3 if held is not None else None,
        static_positive=min(m) > 0,
    )


def digest(obj):
    return sha256(
        json.dumps(
            obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def paths(src, a, c):
    """R at 75 C for traced segments and vias. No certified pad/spreading model."""
    controls = src["supply_audit"]["contacts"]["legs"]
    debug = one(x for x in src["mux"]["selected"] if x["unit"] == "SWD")["assignments"]
    flat = {
        p["id"] + "." + k: v for p in a["board"]["parts"] for k, v in p["bind"].items()
    }
    rows = {}

    def copper(name):
        route = one(x for x in a["routes"] if x["net"] == name)
        need(
            route["lines"]
            and all(
                type(layer) is int and 0 < layer <= len(a["board"]["copper"]) and x != y
                for x, y, layer in route["lines"]
            ),
            "malformed line",
        )
        v = wire(a, name, 75)
        need(isfinite(v) and v > 0, "wire resistance")
        return v

    for leg in controls:
        terms = [leg["net"]]
        if leg["net"] == "BOOT0" or c["limited"]:
            terms.append(leg["leg"])
        resistances = {t: copper(t) for t in terms}
        remainder = LEAD - fsum(resistances.values())
        rows[leg["net"]] = dict(
            segment_via_ohm=resistances,
            remainder_ohm_for_contacts_pads_and_wire=remainder,
            path_screen_positive=remainder > 0,
        )
    logic = {}
    for label, expected in (
        ("SWDIO", (34, "PA13", "io")),
        ("SWCLK", (37, "PA14", "input")),
    ):
        dp = debug[label]
        need(
            (dp["pad"], dp["pin"], dp["role"]) == expected
            and {p for p, v in flat.items() if v == dp["net"]}
            == {c["debug"][label], src["mux"]["controller"] + "." + str(dp["pad"])},
            "SWD pin",
        )
        r = copper(dp["net"])
        lo, hi = RAIL
        v0 = 0.3 * lo - 0.4 - max(RETURN)
        v1 = lo - 0.4 - max(RETURN) - 0.7 * hi
        logic[label] = dict(
            port=c["debug"][label],
            signal=dp["pin"],
            direction=dp["role"],
            supply="VDDIO2",
            segment_via_ohm=r,
            remaining_series_ohm=min(v0, v1) / 0.008 - r,
            low_margin_v=v0 - 0.008 * r,
            high_margin_v=v1 - 0.008 * r,
            opposing_reset_pull_at_test_ma=1e3 * max(SUPPLY) / 25000,
        )
    return dict(
        controls=rows,
        debug=logic,
        temperature_c=75,
        scope="Reciprocal CMOS +/-8 mA and VOL/VOH offset 0.4 V, only a DC screen. No probe/cable turn-around or edge guarantee.",
    )


def domains(src, q, c, b, r):
    """Separated steady pressures with both external controls asserted and zero VTref sense."""
    p = src["supply_audit"]
    d = deepcopy(p["domains"])
    rows = {v["name"]: v for v in d}
    vcc = rows["buttons"]
    tap = rows["reference"]
    need(
        vcc["net"] == tap["net"] == "VCC"
        and tap["current_a"] == 0
        and tap["feed"] == [c["vtref"]]
        and c["old_load"] in vcc["feed"]
        and c["old_ground"] in vcc["returns"],
        "stale domains",
    )
    contact = p["contacts"]
    boot_return = contact["boot_divider"]["bottom"] + ".2"
    boot_feed = contact["boot_divider"]["top"] + ".1"
    reset_feed = one(leg["rail_pin"] for leg in contact["legs"] if leg["net"] == "NRST")

    def split(label, current, pins, ground):
        return dict(
            name=label,
            net=vcc["net"],
            nominal_v=vcc["nominal_v"],
            source=vcc["source"],
            basis="Independent simultaneous upper pressure, not an operating guarantee. No transient or powered probe.",
            feed=pins,
            returns=[ground],
            current_a=current / 1000,
        )

    # The two maxima per network can occur at different resistor and rail corners.
    branch = [
        split("strap_bias", b["closed_bias_ma"][1], [boot_feed], boot_return),
        split("strap_link", b["closed_wire_ma"][1], [c["vtref"]], boot_return),
        split(
            "open_drain_bias", r["asserted_external_ma"][1], [reset_feed], c["common"]
        ),
        split(
            "open_drain_internal",
            r["asserted_internal_ma"][1] + 0.001,
            rows["controller"]["feed"],
            c["common"],
        ),
    ]
    rows["input"]["current_a"] += (
        fsum(x["current_a"] for x in branch) - vcc["current_a"]
    )
    tap["basis"] = (
        "Sense unloaded for stress only. External boot wire budgeted separately at the same supply pad."
    )
    i = d.index(vcc)
    d[i : i + 1] = branch
    nets = q["schematic"]["nets"]
    for row in d:
        plus, minus = row["source"]
        need(
            plus in nets[row["net"]]
            and minus in nets["GND"]
            and set(row["feed"]) <= set(nets[row["net"]])
            and set(row["returns"]) <= set(nets["GND"]),
            "unmapped current",
        )
    currents = {
        net: 1000 * fsum(x["current_a"] for x in d if x["net"] == net)
        for net in ("VIN", "VCC", "VEXT")
    }
    need(
        abs(
            currents["VIN"]
            - currents["VCC"]
            - currents["VEXT"]
            - 2 * demand.PRESSURE_IGND_EN
        )
        < 1e-10,
        "input transfer",
    )
    return dict(
        stress_domains=d,
        stress_ma=currents,
        adjusted_controls_ma=1000 * fsum(t["current_a"] for t in branch),
        baseline_controls_ma=1000 * vcc["current_a"],
        scope="Static path pressure only. Internal and controller stress may overlap. No second VTref charge counted for jumper.",
        released_pull_may_sink=r["released_internal_ma"][0] < 0,
        operating_upper_ma=None,
    )
