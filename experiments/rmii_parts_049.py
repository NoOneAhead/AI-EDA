"""Offline RMII carrier audit. Reconstruct fixed peripheral and bus assignments from vendor records."""

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from delivery_042 import (
    AuditError,
    absolute,
    match,
    partition,
    require,
    unique,
    verified,
    read,
    save,
    digest,
)
from ether_parts_040 import load_records
from harness_parts_044 import near, keymap
from probe_revision_043 import trace_extra

PHY = "LAN8742AI-CZ-TR"
MAG = "HFJ11-E2450HRL"
OSC = "SiT8008BI-21-33E-50.000000D"
BEAD = "MPZ1608S601ATA00"
H2 = "TSM-102-01-L-SV"
H5 = "TSM-105-01-L-SV"
HASHES = {
    PHY: "6bba9e47b1297f53069e8a9336cf8a719f3ed0a2a1f6a00eba83fcb006e07554",
    MAG: "ff8fe0c8eaf641c0b827fa6b402aff80a63cd57e475b7339de26af637442deb1",
    OSC: "fcdbddbb6ff5c9c44edcd70ca2d8271387afa87538ba97f6e42122180c7a8bab",
    "checklist": "15c6af4e0861902cfe50d52a2a2fac5acf129672da3fc454d69b9e2f62085484",
}
RESISTORS = {
    "TNPW040249R9BEED": 49.9,
    "TNPW040212K1BEED": 12100,
    "TNPW040210K0BEED": 10000,
    "TNPW04021K50BEED": 1500,
    "TNPW040233R0DEED": 33,
}
CAPS = {
    "C2012X7R1E105K125AB": 1e-6,
    "C2012X7R1C225K125AB": 2.2e-6,
    "C1005X7R1H104K050BB": 1e-7,
    "C1005X7R1H103K050BB": 1e-8,
    "CGA4J1X5R1C106K125AC": 1e-5,
    "C1005X7R1H223K050BB": 22e-9,
    "C1005C0G1H471G050BA": 470e-12,
}
MDI = ("TX_P", "TX_N", "RX_P", "RX_N")
QFN = "VDD2A LED2/nINT/nPME/nINTSEL LED1/nINT/nPME/REGOFF XTAL2 XTAL1/CLKIN VDDCR RXD1/MODE1 RXD0/MODE0 VDDIO RXER/PHYAD0 CRS_DV/MODE2 MDIO MDC nINT/REFCLKO nRST TXEN TXD0 TXD1 VDD1A TXN TXP RXN RXP RBIAS VSS".split()


def libraries(base):
    book = verified(base / "ether" / "parts.json")
    match((book["schema"], book["units"]), ("EtherParts/1", "um"), "BOOK", "ether")
    for key, mpn in (("phy", PHY), ("jack", MAG)):
        match(book["interfaces"][key]["mpn"], mpn, "TARGET", key)
    match(book["interfaces"]["clocks"]["rmii"], OSC, "TARGET", "clock")
    return load_records(base, book), verified(base / "hdi" / "parts23.json")


def cards(records):
    for mpn in {PHY, MAG, OSC, BEAD, H2, H5} | set(RESISTORS) | set(CAPS):
        item = records[mpn]
        require(
            item.get("source", "").startswith("https://") and item.get("locator"),
            "REFERENCE",
            mpn,
        )
        if mpn in HASHES:
            match(item["source_sha256"], HASHES[mpn], "VENDOR", mpn)
        for k in ("functions", "roles", "pads_um"):
            match(len(item[k]), len(item["pins"]), "COUNT", mpn + " " + k)
        match(
            item["pins"],
            [str(i + 1) for i in range(len(item["functions"]))],
            "ORDER",
            mpn,
        )
    phy = records[PHY]
    match(phy["functions"], QFN, "PHY_PIN", PHY)
    match(
        phy["parameters"],
        dict(
            mode="rmii_refclk_in", clock_hz=50000000, phy_address=0, internal_ldo=True
        ),
        "MODE",
        PHY,
    )
    match(
        phy["limits"],
        dict(
            analog_v=[3, 3.6],
            temp_c=[-40, 85],
            traffic_100_typ_ma=92,
            traffic_10_typ_ma=129,
            max_ma=None,
        ),
        "CURRENT",
        PHY,
    )
    require(
        phy["body_um"] == [4000, 4000] and phy["height_um"] == 1000, "PHY_BODY", PHY
    )
    # C04-2143A QFN. Counterclockwise rotation of the left-side row.
    row = [[-1950, y, 840, 300] for y in range(1250, -1251, -500)]
    pads = []
    for _ in range(4):
        pads.extend(row)
        row = [[-y, x, h, w] for x, y, w, h in row]
    match(phy["pads_um"], pads + [[0, 0, 2600, 2600]], "QFN", PHY)
    ep = phy["ep"]
    match(ep["pin"], 25, "EP", PHY)
    match(
        sorted(ep["vip_um"]),
        [[x, y, 340, 300, 500] for x in (-1000, 0, 1000) for y in (-1000, 0, 1000)],
        "VIA_ARRAY",
        PHY,
    )
    match(
        (
            ep["paste_array"],
            ep["paste_square_um"],
            ep["paste_pitch_um"],
            ep["mask_clearance_min_um"],
        ),
        ([2, 2], 1000, 1200, 35),
        "STENCIL",
        PHY,
    )
    jack = records[MAG]
    match(
        jack["functions"],
        "TD+ TD- RD+ TXCT RXCT RD- NC SHIELD SHIELD_L SHIELD_R".split(),
        "JACK_PIN",
        MAG,
    )
    match(
        (jack["origin"], jack["overhang_um"], jack["body_um"]),
        ("pcb_edge_center", 2500, [20000, 21590]),
        "JACK_BODY",
        MAG,
    )
    post = 10900 - jack["overhang_um"]
    lands = [
        [1270 * i - 4445, post + 6350 + (i % 2) * 2540, 1390, 1390] for i in range(8)
    ]
    lands.extend([[x, post + 3050, 2100, 2100] for x in (-7745, 7745)])
    match(jack["pads_um"], lands, "STAGGER", MAG)
    match(
        sorted(jack["npth_um"]), [[x, post, 3250] for x in (-5715, 5715)], "POST", MAG
    )
    match(jack["pth_um"], [[930, 890, 20]] * 8 + [[1640, 1600, 20]] * 2, "PTH", MAG)
    p = jack["parameters"]
    match(
        [p["cable_termination_ohm"], p["cable_shunt_pf"], p["cable_shunt_rating_v"]],
        [75, 1000, 2000],
        "INTERNAL",
        MAG,
    )
    osc = records[OSC]
    match(osc["functions"], ["OE", "GND", "OUT", "VDD"], "PIN", OSC)
    match(
        osc["pads_um"],
        [
            [x, y, 1400, 1200]
            for x, y in [(-1100, -950), (1100, -950), (1100, 950), (-1100, 950)]
        ],
        "OSCILLATOR",
        OSC,
    )
    match(
        osc["parameters"],
        dict(frequency_hz=50000000, supply_v=3.3, stability_ppm=20, cl_pf=15),
        "CLOCK",
        OSC,
    )
    for k, v in dict(
        input_v=[2.97, 3.63],
        startup_max_ms=5,
        duty_cycle=[0.45, 0.55],
        jitter_pp_50mhz_ps=None,
        loaded_max_ma=None,
        bypass_min_nf=100,
        voh_min_fraction=0.9,
        vol_max_fraction=0.1,
        iomax_test_ma=4,
    ).items():
        match(osc["limits"][k], v, "OSC", k)
    match(
        (records[BEAD]["limits"]["dcr_max_ohm"], records[BEAD]["limits"]["rated_a"]),
        (0.15, 1),
        "BEAD",
        BEAD,
    )
    for mpn, r in RESISTORS.items():
        p = records[mpn]["parameters"]
        match(
            (p["r_ohm"], p["tolerance_pct"], p["tcr_ppm_per_k"]),
            (r, 0.5 if r == 33 else 0.1, 25),
            "RESISTOR",
            mpn,
        )
    for mpn, c in CAPS.items():
        p = records[mpn]
        match(p["parameters"]["c_f"], c, "CAP_VALUE", mpn)
        require(p["limits"]["rated_v"] >= 3.6, "CAP_RATING", mpn)
    return dict(
        checked_mpns=len(RESISTORS) + len(CAPS) + 6,
        ep_paste_fraction=4 * (1000 / 2600) ** 2,
        recommended_finish_assumption_um=300,
        clock_guaranteed_jitter_ps=None,
        phy_peak_ma=None,
    )


def template(bom, local):
    """Construct an independent pad truth table. Values come from physical part codes."""
    fixed = {
        "UPHY": (
            PHY,
            "E33 - - - REF50_PHY CORE12 RXD1 RXD0 V33 - CRS_DV MDIO MDC PHY_INT PHY_RST TXEN TXD0 TXD1 E33 TX_N TX_P RX_N RX_P RBIAS GND",
        ),
        "JETH": (MAG, "TX_P TX_N RX_P E33 E33 RX_N - SHIELD SHIELD SHIELD"),
        "FE": (BEAD, "V33 E33"),
        "JPWR": (H2, "V33 GND"),
        "JTX": (H5, "GND TXD0 TXD1 TXEN GND"),
        "JRX": (H5, "GND RXD0 RXD1 CRS_DV " + ("REF50" if local else "REF50_PHY")),
        "JCTL": (H5, "GND PHY_RST PHY_INT MDC MDIO"),
    }
    if local:
        fixed["XR"] = (OSC, "V33 GND REF50_DRV V33")
    table = {}
    for ref, (mpn, names) in fixed.items():
        match(bom.get(ref), mpn, "IDENTITY", ref)
        for i, net in enumerate(names.split(), 1):
            table[f"{ref}.{i}"] = None if net == "-" else net
    passive = []
    for net in MDI:
        passive.append(("R", 49.9, net, "E33"))
    for net in ("RXD0", "RXD1", "CRS_DV", "PHY_INT"):
        passive.append(("R", 1e4, net, "V33"))
    passive.extend(
        [
            ("R", 1500, "MDIO", "V33"),
            ("R", 1e4, "PHY_RST", "GND"),
            ("R", 12100, "RBIAS", "GND"),
        ]
    )
    for rail, nf in [
        ("E33", 10),
        ("E33", 10),
        ("V33", 10),
        ("V33", 10000),
        ("E33", 10000),
        ("E33", 22),
        ("E33", 22),
        ("CORE12", 0.47),
    ]:
        passive.append(("C", nf, rail, "GND"))
    if local:
        passive.extend(
            [
                ("C", 100, "V33", "GND"),
                ("R", 33, "REF50_DRV", "REF50"),
                ("R", 33, "REF50_DRV", "REF50_PHY"),
            ]
        )
    return table, passive


def circuit(s, local):
    bom = s["bom"]
    all_terms = partition(s["nets"], s["nc"])
    fixed, expected = template(bom, local)
    for pin, net in fixed.items():
        match(all_terms[pin], net, "NET", pin)
    active = {p.split(".")[0] for p in fixed}
    keys = set(fixed)
    observed = []
    names = defaultdict(list)
    for ref, mpn in bom.items():
        if ref in active:
            continue
        a, b = (ref + ".1", ref + ".2")
        keys.update([a, b])
        if mpn in RESISTORS:
            v = ("R", RESISTORS[mpn], all_terms[a], all_terms[b])
        else:
            require(mpn in CAPS, "PART", mpn)
            v = ("C", round(CAPS[mpn] * 1e9, 9), all_terms[a], all_terms[b])
        names[v].append(ref)
        observed.append(v)
    match(set(all_terms), keys, "TERMINALS", "physical census")
    valid = {("C", 1000, "CORE12", "GND"), ("C", 2200, "CORE12", "GND")}
    found = list(valid.intersection(observed))
    require(len(found) == 1, "BULK", "VDDCR")
    expected.append(found[0])
    match(
        Counter(observed),
        Counter(expected),
        "PERIPHERALS",
        "strap, clocks or decoupling",
    )
    match(set(s["nets"]), set(all_terms.values()) - {None}, "NETWORK", "unassigned net")
    return all_terms, names, found[0][1]


def electrical(q, d, bypass):
    speed = q["speed_mbps"]
    require(
        speed in (10, 100) and q["clock"] in ("on_board", "external"),
        "CONFIG",
        "speed/clock",
    )
    ma = 129 if speed == 10 else 92
    device = 24 if speed == 10 else 50
    lower, upper = q["supply_v"]
    require(0 < lower <= upper <= 5.5, "POWER_INPUT", "limits")
    valid = lower >= 3 and upper <= 3.6
    row = d["electrical"]
    match(
        (
            row["ok"],
            row["limits_v"],
            row["typical_phy_and_magnetics_ma"],
            row["max_ma"],
        ),
        (valid, [3, 3.6], ma, None),
        "POWER",
        "LAN8742Ai",
    )
    near(row["headroom_v"][0], lower - 3, "analog minimum")
    near(row["headroom_v"][1], 3.6 - upper, "analog maximum")
    local = q["clock"] == "on_board"
    clock = row["clock"]
    match(
        (
            clock["source"],
            clock["required_hz"],
            clock["local_ppm"],
            clock["direction_at_JRX_5"],
        ),
        (
            q["clock"],
            50000000,
            20 if local else None,
            "to_host" if local else "from_host",
        ),
        "CLOCK_SELECT",
        "JRX.5",
    )
    if not valid:
        match(
            (d["ok"], d["status"]),
            (False, "supply_range"),
            "POWER_TARGET",
            "supply rejected",
        )
    # Worksheet envelope. Nominal split across VDDIO / VDD1A/2A unknown.
    scenarios = {}
    for rate, typical, chip in ((10, 129, 24), (100, 92, 50)):
        drop = 0.15 * typical / 1000
        scenarios[rate] = dict(
            phy_plus_magnetics_typ_ma=typical,
            device_only_typ_ma=chip,
            bead_assume_full_typ_drop_v=drop,
            analog_remaining_v=lower - drop - 3,
            analog_below_min_in_sensitivity=lower - drop < 3,
            bead_loss_mw=0.15 * typical**2 / 1000,
        )

    def upper_r(r, tol=0.001):
        return r * (1 + tol) * (1 + 65 * 25e-6)

    def lower_r(r, tol=0.001):
        return r * (1 - tol) * (1 - 65 * 25e-6)

    pull_current = upper / lower_r(1500)
    # For VIS inputs the vendor gives thresholds, not a load-independent high/low guarantee.
    v_rst = 60e-6 * upper_r(10000)
    high_strap_v = lower - 10e-6 * upper_r(10000)
    v_clk = 0.35 - upper * 0.1
    oscillator = None
    if local:
        oscillator = dict(
            clk_ppm_reserve=30,
            load_test_pf=15,
            peak_to_peak_jitter_ps=None,
            startup_max_ms=5,
            frequency_hz=[50e6 * (1 + sign * 20e-6) for sign in (-1, 1)],
            duty_fraction=[0.45, 0.55],
            high_v_over_phy_threshold=0.9 * lower - (1.26 - 0.35),
            low_margin_before_series_v=v_clk,
            low_voltage_series_budget_ua=1e6 * v_clk / upper_r(33, 0.005),
            valid_dc_sensitivity=v_clk >= 0 and lower >= 2.97 and upper <= 3.63,
        )
    return dict(
        speed_scenario_mbps=speed,
        source_clock=q["clock"],
        selected_typical_phy_ma=device,
        input_window_ok=valid,
        startup_to_upper_relative_if_swung=upper / lower - 1,
        full_supply_swing_would_exceed_10pct=upper / lower > 1.1,
        powered_off_drive_permitted=False,
        absolute_peak_ma=None,
        traffic_sensitivity=scenarios,
        power_turn_on_max_ms=50,
        power_turn_off_max_ms=500,
        reset_assert_min_us=100,
        release_after_power_min_ms=25,
        split_power_release_min_ms=50,
        setup_strap_ns=200,
        hold_strap_ns=1,
        reset_low_sensitivity_v=v_rst,
        reset_low_sensitivity_margin_v=0.64 - v_rst,
        strap_high_sensitivity_margin_v=high_strap_v - 1.90,
        management_clock_max_hz=2.5e6,
        mdio_estimated_pull_ma=pull_current * 1e3,
        mdio_drive_test_ma=8,
        management_write_setup_hold_ns=[10, 10],
        management_read_earliest_latest_ns=[0, 300],
        rbias_corner_ohm=[lower_r(12100), upper_r(12100)],
        termination_corner_ohm=[lower_r(49.9), upper_r(49.9)],
        oscillator=oscillator,
        required_clock_ppm=50,
        required_clock_duty=[0.40, 0.60],
        max_jitter_ps_pp=150,
        rmii_input_setup_hold_ns=[4, 1.5],
        rmii_output_earliest_latest_ns=[3, 15],
        rmii_timing_load_pf=[10, 25],
        vddcr_nominal_nf=bypass,
        vddcr_minus_10pct_nf=0.90 * bypass,
        vddcr_nominal_tolerance_shortfall=0.90 * bypass < 1000,
        vddcr_effective_nf=None,
        vddcr_esr_max_ohm=None,
        reset_guaranteed=False,
        clock_qualified=False,
        power_qualified=False,
    )


def pads(board, bom, wires, inv, lib, placed):
    pcbs = keymap(board["parts"])
    match({ref: p["mpn"] for ref, p in pcbs.items()}, bom, "BOARD_BOM", "placement")
    result = {}
    for ref, p in pcbs.items():
        rec = inv[p["mpn"]]
        pkg = p.get("package") or lib[p["mpn"]]
        match(
            (pkg["body"], pkg["height"]),
            (rec["body_um"], rec["height_um"]),
            "ENVELOPE",
            ref,
        )
        names = unique((site[0], site) for site in pkg["sites"])
        match(set(names), set(rec["pins"]), "PADSET", ref)
        bind = {
            n: wires[ref + "." + n] for n in names if wires[ref + "." + n] is not None
        }
        match(p["bind"], bind, "BIND", ref)
        for index, num in enumerate(rec["pins"]):
            pin = ref + "." + num
            _, function, role, xy, ident = names[num]
            land = pkg["lands"][ident]
            match(function, rec["functions"][index], "FUNCTION", pin)
            role_in = rec["roles"][index]
            required = {"power_in": "power", "ground_in": "ground", "io": "signal"}.get(
                role_in, role_in
            )
            if required.startswith("source("):
                required = "source"
            if num not in bind:
                required = "nc" if role_in == "nc" else "unused"
            if p["mpn"] == H2:
                required = "source"
            if pin == "FE.2":
                required = "source"
            if p["mpn"] == H5:
                required = "ground" if bind[num] == "GND" else "signal"
            match(role, required, "ROLE", pin)
            match([*xy, *land["size"]], rec["pads_um"][index], "LAND", pin)
            m = rec.get("mask_clearance_min_um", 30)
            match(land["mask"], [v + 2 * m for v in land["size"]], "MASK", pin)
            require(
                not land.get("extra_copper_um") and not land.get("paste_windows_um"),
                "WINDOW",
                pin,
            )
            if p["mpn"] == MAG:
                match(
                    (land["rect"], land["paste"], land["pth_um"]),
                    (False, [0, 0], rec["pth_um"][index]),
                    "JACK_PLATING",
                    pin,
                )
                require(not land.get("paste_offsets"), "PLATED_PASTE", pin)
            else:
                require(land["rect"] and not land.get("pth_um"), "SMD", pin)
                if pin == "UPHY.25":
                    match(
                        sorted(land["vip_um"]),
                        sorted(rec["ep"]["vip_um"]),
                        "EP_PLATING",
                        pin,
                    )
                    match(
                        (land["paste"], sorted(land["paste_offsets"])),
                        (
                            [1000, 1000],
                            [[a, b] for a in (-600, 600) for b in (-600, 600)],
                        ),
                        "STENCIL",
                        pin,
                    )
                else:
                    match(land["paste"], land["size"], "STENCIL", pin)
                    require(
                        not land.get("paste_offsets") and not land.get("vip_um"),
                        "PLATING",
                        pin,
                    )
            if placed:
                at, size = absolute(
                    dict(
                        at_um=p["at"], angle=p["rot"], face="B" if p["bottom"] else "T"
                    ),
                    xy,
                    land["size"],
                )
                result[pin] = dict(
                    at=at,
                    layer=len(board["copper"]) if p["bottom"] else 1,
                    net=bind.get(num),
                    size=size,
                )
    jack = pcbs["JETH"]
    k = jack["package"]
    match((k["overhang_um"], k["body_offset"]), (2500, [0, 8295]), "OVERHANG", "JETH")
    if placed:
        match(
            (jack["at"][1], jack["rot"], jack["bottom"]), (0, 0, False), "EDGE", "JETH"
        )
        match(
            sorted(board["mounts"]),
            sorted([["JETH", u[:2], u[2]] for u in inv[MAG]["npth_um"]]),
            "NPTH",
            "JETH",
        )
    return result


def deck(q, b):
    count = q["layers"]
    match(
        (b["size"], len(b["copper"]), len(b["dielectric"]), b["ground"]),
        ([round(x * 1000) for x in q["size_mm"]], count, count - 1, "GND"),
        "STACK",
        "board",
    )
    expected = [
        (["TX_P", "TX_N"], [["UPHY.21", "UPHY.20"], ["JETH.1", "JETH.2"]]),
        (["RX_P", "RX_N"], [["UPHY.23", "UPHY.22"], ["JETH.3", "JETH.6"]]),
    ]
    match(
        sorted((item["nets"], item["pins"]) for item in b["coupled"]),
        sorted(expected),
        "POLARITY",
        "pairs",
    )
    for item in b["coupled"]:
        match(
            b["planes"].get(str(item["reference"])), "GND", "REFERENCE", item["nets"][0]
        )
    require(min(b["copper"] + b["dielectric"]) > 0, "STACK", "thickness")


def distinct_length(lines):
    """Union collinear centre lines by layer and direction. Not an area or resistance model."""
    spans = defaultdict(list)
    for (x, y), (a, b), layer in lines:
        dx, dy = a - x, b - y
        g = math.gcd(dx, dy)
        require(g > 0, "LINE", "zero-length")
        u, v = dx // g, dy // g
        if u < 0 or (u == 0 and v < 0):
            u, v = -u, -v
        spans[layer, u, v, x * v - y * u].append(sorted([x * u + y * v, a * u + b * v]))
    length = 0.0
    for (_, u, v, _), pieces in spans.items():
        end = None
        scale = math.hypot(u, v)
        for a, b in sorted(pieces):
            start = a if end is None else max(end, a)
            length += max(0, b - start) / scale
            end = max(start, b)
    return length


def path_centres(board, runs, sites):
    """Connectivity necessary condition, including through posts, chip vias, pad centre and branch joins."""
    n = len(board["copper"])
    groups = defaultdict(list)
    for pin, t in sites.items():
        if t["net"]:
            groups[t["net"]].append((pin, (*t["at"], t["layer"])))
    routes = keymap(runs, "net")
    require(set(routes) <= set(groups), "NET_OWNER", "route")
    disconnected = []
    lines = {}
    for net, pads_on_net in groups.items():
        tr = routes.get(net, {"lines": [], "vias": []})
        planes = {int(j) for j, k in board["planes"].items() if k == net}
        parent = {}

        def root(p):
            parent.setdefault(p, p)
            while p != parent[p]:
                parent[p] = parent[parent[p]]
                p = parent[p]
            return p

        def link(a, b):
            parent[root(a)] = root(b)

        def through(x, y):
            for k in range(1, n + 1):
                link((x, y, 1), (x, y, k))
                if k in planes:
                    link((x, y, k), ("plane", k))

        for pin, (x, y, side) in pads_on_net:
            root((x, y, side))
            if pin.startswith("JETH."):
                through(x, y)
        if tr.get("probe"):
            xy, side = tr["probe"]
            root((*xy, side))
        if net == "GND":
            phy = next(x for x in board["parts"] if x["id"] == "UPHY")
            centre = (*sites["UPHY.25"]["at"], sites["UPHY.25"]["layer"])
            for x in (-1000, 0, 1000):
                for y in (-1000, 0, 1000):
                    a, b = phy["at"]
                    through(a + x, b + y)
                    link(centre, (a + x, b + y, centre[2]))
        for v in tr["vias"]:
            require(
                v["first"] == 1
                and v["last"] == n
                and v["drill"] == "through"
                and not v["nfp"],
                "SPAN",
                net,
            )
            match(v["tool"], v["finished"] + 2 * v["plate"], "WALL", net)
            through(*v["at"])
        for a, b, z in tr["lines"]:
            require(a != b and 0 < z <= n, "LINE", net)
            link((*a, z), (*b, z))
        for p in tuple(parent):
            if p[0] == "plane":
                continue
            x, y, k = p
            for (a, b), (c, d), layer in tr["lines"]:
                if (
                    k == layer
                    and (x - a) * (d - b) == (y - b) * (c - a)
                    and min(a, c) <= x <= max(a, c)
                    and min(b, d) <= y <= max(b, d)
                ):
                    link((a, b, k), p)
        count = len({root(p) for p in parent})
        if count != 1:
            disconnected.append(net)
        lines[net] = dict(
            branches=len(tr["lines"]),
            vias=len(tr["vias"]),
            components=count,
            sum_length_um=sum(math.dist(a, b) for a, b, _ in tr["lines"]),
            distinct_centerline_um=distinct_length(tr["lines"]),
        )
    return sorted(disconnected), lines


def touches_barrel(a, b, route, width):
    """Check the top trace's swept radius against same-net through-hole lands, including endpoints."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    for via in route["vias"]:
        x, y = via["at"]
        t = min(1, max(0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
        if (
            math.hypot(x - a[0] - dx * t, y - a[1] - dy * t)
            <= (via["land"] + width) / 2
        ):
            return True
    return False


def path(board, tr, sites, first, last, top_only=False, avoid_barrels=False):
    """Shortest geometric path in nominal pad-centre graph, in micrometres."""
    import heapq

    route = tr.get(sites[first]["net"])
    if route is None:
        return None
    nodes = set()
    segments = []
    via_edges = []
    src = (*sites[first]["at"], sites[first]["layer"])
    target = (*sites[last]["at"], sites[last]["layer"])
    if top_only and (src[2] != 1 or target[2] != 1):
        return None
    nodes.update([src, target])
    for a, b, k in route["lines"]:
        if top_only and k != 1:
            continue
        segments.append((a, b, k))
        nodes.update([(*a, k), (*b, k)])
    if not top_only:
        for via in route["vias"]:
            xy = via["at"]
            for k in range(via["first"], via["last"]):
                d = board["dielectric"][k - 1] + sum(board["copper"][k - 1 : k + 1]) / 2
                a = (*xy, k)
                b = (*xy, k + 1)
                via_edges.append((a, b, d))
                nodes.update([a, b])
    graph = defaultdict(list)
    for (x, y), (a, b), k in segments:
        pts = sorted(
            (u, v, j)
            for u, v, j in nodes
            if j == k
            and min(x, a) <= u <= max(x, a)
            and min(y, b) <= v <= max(y, b)
            and (u - x) * (b - y) == (v - y) * (a - x)
        )
        for left, right in zip(pts, pts[1:]):
            if avoid_barrels and touches_barrel(left, right, route, board["line"]):
                continue
            length = math.dist(left, right)
            graph[left].append((right, length))
            graph[right].append((left, length))
    for left, right, length in via_edges:
        graph[left].append((right, length))
        graph[right].append((left, length))
    todo = [(0, src)]
    visited = set()
    while todo:
        value, point = heapq.heappop(todo)
        if point in visited:
            continue
        if point == target or (last.startswith("JETH.") and point[:2] == target[:2]):
            return value
        visited.add(point)
        for other, step in graph[point]:
            if other not in visited:
                heapq.heappush(todo, (value + step, other))
    return None


def routing(board, runs, sites, names):
    tr = keymap(runs, "net")
    missing, lines = path_centres(board, runs, sites)
    core = names[("C", 0.47, "CORE12", "GND")][0] + ".1"
    bulk = next(
        refs[0] + ".1"
        for (kind, value, a, b), refs in names.items()
        if (kind, a, b) == ("C", "CORE12", "GND") and value in (1000, 2200)
    )
    direct = path(board, tr, sites, "UPHY.6", core, True)
    clear = path(board, tr, sites, "UPHY.6", core, True, True)

    def return_stub(in_pin):
        """Record only one explicit landing-to-hole stroke. Ground spreading remains unknown."""
        ground = tr.get("GND", {})
        ground_pin = sites[in_pin[:-1] + "2"]
        require(ground_pin["net"] == "GND", "RETURN", "core capacitor pin 2")
        start = ground_pin["at"]
        planes = {int(layer) for layer, net in board["planes"].items() if net == "GND"}
        reached = []
        for v in ground.get("vias", []):
            end = v["at"]
            if not any(v["first"] <= z <= v["last"] for z in planes):
                continue
            if any(
                k == ground_pin["layer"]
                and ((a == start and b == end) or (b == start and a == end))
                for a, b, k in ground.get("lines", [])
            ):
                reached.append((math.dist(start, end), end))
        if not reached:
            return None
        length, via = min(reached)
        return dict(
            to_first_barrel_um=length,
            via_at_um=via,
            via_to_ep_centre_projection_um=math.dist(via, sites["UPHY.25"]["at"]),
        )

    def clocks():
        if "XR.3" not in sites:
            return {"external_to_phy_um": path(board, tr, sites, "JRX.5", "UPHY.5")}
        branches = {}
        for net, target in (("REF50", "JRX.5"), ("REF50_PHY", "UPHY.5")):
            ref = names[("R", 33, "REF50_DRV", net)][0]
            legs = [
                path(board, tr, sites, "XR.3", ref + ".1"),
                path(board, tr, sites, ref + ".2", target),
            ]
            branches[net] = dict(
                xr_to_series_um=legs[0],
                series_to_sink_um=legs[1],
                copper_excluding_resistor_um=None if None in legs else sum(legs),
            )
        return branches

    result = dict(
        centerline_missing=missing,
        drawn_centerline_um=sum(i["sum_length_um"] for i in lines.values()),
        distinct_centerline_um=sum(i["distinct_centerline_um"] for i in lines.values()),
        collinear_overlap_um={
            net: i["sum_length_um"] - i["distinct_centerline_um"]
            for net, i in lines.items()
            if i["sum_length_um"] - i["distinct_centerline_um"] > 1e-6
        },
        via_count=sum(i["vias"] for i in lines.values()),
        vddcr_to_470pf_direct_um=direct,
        vddcr_to_470pf_um=path(board, tr, sites, "UPHY.6", core),
        top_only=direct is not None,
        direct_no_via=clear is not None,
        vddcr_to_470pf_clear_um=clear,
        vddcr_to_bulk_um=path(board, tr, sites, "UPHY.6", bulk),
        ground_to_plane_entry={"470pF": return_stub(core), "bulk": return_stub(bulk)},
        clock_copper=clocks(),
        vddcr_to_bulk_straight_um=math.dist(sites["UPHY.6"]["at"], sites[bulk]["at"]),
        vddcr_to_470pf_straight_um=math.dist(sites["UPHY.6"]["at"], sites[core]["at"]),
        path_by_net={},
    )
    for net, a, b in zip(MDI, [21, 20, 23, 22], [1, 2, 3, 6], strict=True):
        near_end = "UPHY." + str(a)
        term = names[("R", 49.9, net, "E33")][0] + ".1"
        result["path_by_net"][net] = dict(
            to_pth_um=path(board, tr, sites, near_end, "JETH." + str(b)),
            to_pull_um=path(board, tr, sites, near_end, term),
            **lines[net],
        )
    for k in ("TX", "RX"):
        lengths = [
            result["path_by_net"][k + suffix]["to_pth_um"] for suffix in ("_P", "_N")
        ]
        result[k + "_absolute_delta_um"] = (
            None if None in lengths else abs(lengths[0] - lengths[1])
        )
    return result


def json_hash(value):
    data = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        ensure_ascii=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def axis_coverage(p, q, lines):
    """Coverage of the requested span, with arbitrary splits or overlaps on its axis."""
    i = 0 if p[1] == q[1] else 1
    j = 1 - i
    lo, hi = sorted((p[i], q[i]))
    end = lo
    drawn = 0
    for a, b in sorted(
        sorted((x[i], y[i]))
        for x, y, k in lines
        if k == 1 and x[j] == y[j] == p[j] == q[j]
    ):
        a, b = max(a, lo), min(hi, b)
        if a >= b:
            continue
        if a > end:
            return None
        end = max(end, b)
        drawn += b - a
    return drawn - (hi - lo) if lo < hi and end == hi else None


def check_bypass(d, sites, names, routing):
    """The straight, clear top-side segment is an engineering condition only."""
    bypass = d["bypass"]
    driver = "UPHY.6"
    capacitor = names[("C", 0.47, "CORE12", "GND")][0] + ".1"
    match(bypass["ends"], [driver, capacitor], "DECOUPLER", "terminals")
    p, q = sites[driver]["at"], sites[capacitor]["at"]
    distance = sum(abs(x - y) for x, y in zip(p, q, strict=True))
    match(bypass["manhattan_um"], distance, "DECOUPLER", "manhattan")
    tr = keymap(d["routes"], "net")["CORE12"]
    match(bypass["vias_after"], len(tr["vias"]), "DECOUPLER", "via count")
    match(bypass["direct"], bypass["state"] == "direct_top", "DECOUPLER", "label")
    overlap = axis_coverage(p, q, tr["lines"])
    if bypass["direct"]:
        require(
            (p[0] == q[0] or p[1] == q[1])
            and 0 < distance <= 3000
            and overlap is not None
            and not touches_barrel(p, q, tr, d["board"]["line"])
            and routing["vddcr_to_470pf_clear_um"] == distance,
            "DECOUPLER",
            "straight copper",
        )
    return dict(
        reported_direct=bypass["direct"],
        state=bypass["state"],
        overlapped_axis_um=overlap,
        definitive_effective_capacitance_nf=None,
    )


def check_link(q, d):
    ctrl = d["link"]
    match(
        ctrl["pair_ohm"],
        {"TX_P": q["diff_ohm"], "RX_P": q["diff_ohm"]},
        "RANGE",
        "pair limits",
    )
    match(
        (ctrl["min_ohm"], ctrl["max_ohm"], ctrl["max_skew_ps"], ctrl["full_trunk"]),
        (*q["diff_ohm"], q["skew_ps"], True),
        "IMPEDANCE",
        "bounds",
    )
    require(d["selected"] in d["stacks"], "STACK_SELECT", "history")
    match(
        (d["board"]["dielectric"][0], d["board"]["dielectric"][-1]),
        (d["selected"]["outer_um"],) * 2,
        "SPACING",
        "dielectric",
    )
    match(d["link_report"]["board_key"], d["key"], "KEY", "link")
    match(d["ok"], d["selected"]["ok"], "LINK_STATUS", "selected")
    link = d["link_report"]
    match(link["routes_sha256"], json_hash(d["routes"]), "LINK_COPPER", "routes")
    require(
        not any(link[k] for k in ("qualified", "measured", "protocol")), "CLAIM", "link"
    )
    match(
        sorted((r["nets"], r["range_ohm"]) for r in link["pairs"]),
        [(["RX_P", "RX_N"], q["diff_ohm"]), (["TX_P", "TX_N"], q["diff_ohm"])],
        "RANGE",
        "report",
    )
    if d["ok"]:
        require(
            link["ok"] is True and d["status"] == "conditional",
            "LINK_STATUS",
            "conditional",
        )
        for metric in (link["metrics"], link["metrics"]["full_trunk"]):
            lo, hi = metric["diff_range_ohm"]
            require(
                q["diff_ohm"][0] <= lo <= hi <= q["diff_ohm"][1]
                and metric["failed_pair_corners"] == 0
                and 0 <= metric["max_skew_ps"] <= q["skew_ps"]
                and 0 <= metric["max_delay_ps"] <= ctrl["max_delay_ps"],
                "RANGE",
                "reported metrics",
            )
    return dict(
        logical_review=d["status"],
        native_link_ok=d["selected"]["ok"],
        selected=d["selected"],
    )


def contact_screen(base, candidate):
    """ML contact and revision evidence. This does not measure assembled fixture access."""
    from itertools import combinations

    retention = trace_extra(base, candidate)
    board = candidate["board"]
    match(board["process"], "ML", "CONTACT", "process")
    f = candidate["fixture"]
    require(
        f["tip_um"] >= 250
        and f["position_um"] >= 60
        and f["edge_um"] >= 1500
        and f["min_pitch_um"] >= 1500
        and f["keepout_radius_um"] >= 750,
        "CONTACT",
        "fixture envelope",
    )
    margin = min(500 / 2 - 1, 560 / 2 - 20) - f["tip_um"] / 2 - f["position_um"]
    require(margin >= 0, "CONTACT", "tip")
    terminals = keymap(candidate["contacts"], "net")
    require({"CORE12", "V33", "E33", "GND"} <= set(terminals), "CONTACT", "all rails")
    for net, t in terminals.items():
        at, z = t["at"], t["layer"]
        require(
            f["face"] in ("both", "top" if z == 1 else "bottom")
            and z in (1, len(board["copper"])),
            "CONTACT",
            "face",
        )
        match(
            (t["contact"], t["copper_um"], t["opening_um"], t["margin_um"]),
            ("probe", 500, 560, margin),
            "CONTACT",
            net,
        )
        require(
            min(min(x, w - x) for x, w in zip(at, board["size"], strict=True))
            >= f["edge_um"],
            "CONTACT",
            "edge",
        )
        for run in candidate["routes"]:
            for via in run["vias"]:
                distance = math.dist(at, via["at"])
                require(
                    distance >= f["keepout_radius_um"] + via["tool"] / 2 + 20
                    and distance > via["land"] / 2 + f["tip_um"] / 2 + f["position_um"],
                    "CONTACT",
                    "via",
                )
    for a, b in combinations(terminals.values(), 2):
        require(
            math.dist(a["at"], b["at"])
            >= (f["min_pitch_um"] if a["layer"] == b["layer"] else 900),
            "CONTACT",
            "pitch",
        )
    return dict(
        previous_copper_retained=retention,
        rails=sorted(terminals),
        tip_margin_um=margin,
        fixture_verified=False,
    )


def audit(q, d, inv, lib, rv=None, cam=None):
    match(q, d["source"], "REQUEST", "request/response")
    require(
        q["op"] == "rmii_port"
        and q["stage"] in ("netlist", "place", "review")
        and q["detail"] is True,
        "INPUT",
        "detail",
    )
    require(
        all(d[k] is False for k in ["qualified", "production", "measured"]),
        "CLAIM",
        "board",
    )
    sch = d["schematic"]
    match(
        (len(sch["bom"]), len(sch["nets"]), len(sch["nc"])),
        (d["parts"], d["nets"], d["nc"]),
        "COUNT",
        "summary",
    )
    terms, names, nominal = circuit(sch, q["clock"] == "on_board")
    out = dict(
        source_stage=q["stage"],
        status=d["status"],
        native_ok=d["ok"],
        parts=len(sch["bom"]),
        nets=len(sch["nets"]),
        pins=len(terms),
        nc=len(sch["nc"]),
        electrical=electrical(q, d, nominal),
        qualified=False,
        measured=False,
        production=False,
    )
    req = d["request"]
    deck(q, req["board"])
    pads(req["board"], sch["bom"], terms, inv, lib, False)
    out["bom_counts"] = dict(sorted(Counter(sch["bom"].values()).items()))
    out["critical_contacts"] = {
        key: dict(net=net, function=inv[sch["bom"][ref]]["functions"][int(slot) - 1])
        for key, net in sorted(terms.items())
        for ref, slot in [key.split(".")]
        if ref in ("UPHY", "XR", "JETH", "FE", "JRX", "JTX", "JCTL", "JPWR")
    }
    match(
        sorted(req["placement"]["npth"]),
        sorted([["JETH", pt[:2], pt[2]] for pt in inv[MAG]["npth_um"]]),
        "POST",
        MAG,
    )
    if "board" in d:
        board = d["board"]
        deck(q, board)
        sites = pads(board, sch["bom"], terms, inv, lib, True)
        for key, row in out["critical_contacts"].items():
            row.update(at_um=sites[key]["at"], layer=sites[key]["layer"])
        out["edge_overhang_um"] = 2500
        if "routes" in d:
            route = routing(board, d["routes"], sites, names)
            out["routing"] = route
            match(sorted(d["open"]), route["centerline_missing"], "OPEN", "route graph")
            match(d["connected"], len(sch["nets"]) - len(d["open"]), "ROUTED", "count")
            if d["open"]:
                require(not d["ok"], "PARTIAL", "status")
            if "link" in d:
                out["native_link"] = check_link(q, d)
            if "bypass" in d:
                out["bypass"] = check_bypass(d, sites, names, route)
    else:
        require(
            q["stage"] == "netlist"
            or d["status"] in ("supply_range", "placement_failed"),
            "BOARD",
            "missing",
        )
    if rv is not None and rv.get("status") == "error":
        require(
            not cam
            and not rv.get("ok")
            and not any(rv.get(k) for k in ("qualified", "production", "measured"))
            and rv.get("candidate") is None
            and isinstance(rv.get("code"), str)
            and isinstance(rv.get("error"), str),
            "REVIEW_ERROR",
            "inconsistent failed review",
        )
        out["access"] = dict(
            ok=False, status="error", code=rv["code"], error=rv["error"]
        )
    elif rv is not None:
        require(
            rv["qualified"] is False
            and rv["measured"] is False
            and rv["production"] is False,
            "CLAIM",
            "review",
        )
        state = rv.get("candidate")
        if state:
            match(state["base_key"], d["key"], "REVIEW", "input board")
            match(state["board"]["parts"], d["board"]["parts"], "REVIEW", "parts")
            require(
                not state["qualified"] and not state["measured"], "CLAIM", "candidate"
            )
            match(
                {k: v for k, v in state["board"].items() if k != "probes"},
                {k: v for k, v in d["board"].items() if k != "probes"},
                "REVIEW",
                "stack and rules",
            )
            if "assembly" in rv:
                assembly = rv["assembly"]
                match(
                    (
                        assembly["binding"],
                        assembly["parts"],
                        assembly["nets"],
                        assembly["nc"],
                        assembly["terminals"],
                    ),
                    (
                        "exact",
                        len(sch["bom"]),
                        len(sch["nets"]),
                        len(sch["nc"]),
                        len(terms),
                    ),
                    "ASSEMBLY",
                    "counts",
                )
                match(
                    assembly["schematic_sha256"],
                    json_hash([sch[k] for k in ("bom", "nets", "nc")]),
                    "ASSEMBLY",
                    "schematic",
                )
                match(rv["board"], state["key"], "REVIEW", "access board")
            if state["ok"]:
                contacts = keymap(state["contacts"], "net")
                out["probe_screen"] = contact_screen(d, state)
                match(
                    set(contacts), set(state["board"]["probes"]), "CONTACT", "inventory"
                )
                for net, t in contacts.items():
                    if t["contact"] == "probe":
                        match(
                            keymap(state["routes"], "net")[net]["probe"],
                            [t["at"], t["layer"]],
                            "CONTACT",
                            net,
                        )
            deck(q, state["board"])
            readings = routing(state["board"], state["routes"], sites, names)
            if state["ok"]:
                require(not readings["centerline_missing"], "PROBE", "nominal")
            out["access"] = dict(
                status=state["status"],
                ok=state["ok"],
                evidence=readings,
                geometric_result_only=True,
                review_ok=rv["ok"],
                holds=rv.get("holds", []),
                power_status=rv.get("power", {}).get("status"),
            )
        elif cam:
            require(False, "PROBE", "missing")
        else:
            require(not rv.get("ok"), "PROBE", "missing candidate")
            out["access"] = dict(status=rv.get("status"), ok=False)
    if cam:
        from cam_022 import verify

        selected = state if rv is not None else d
        out["cam"] = verify(cam, selected["board"], selected["routes"], lib)
        match(out["cam"]["status"], "consistent", "CAM", "independent readback")
        if rv is not None and "artifact" in rv:
            match(
                rv["artifact"]["manifest_sha256"],
                digest(cam / "manifest.json"),
                "MANIFEST",
                "file binding",
            )
    conditions = out["electrical"]
    holds = [
        "external_host_load_and_timing",
        "reset_and_boot_straps",
        "input_current_and_temperature",
        "core_esr_and_bias",
        "isolation_and_emc",
        "no_hardware_evidence",
    ]
    if not conditions["input_window_ok"]:
        holds.append("power_input_outside_range")
    if conditions["vddcr_nominal_tolerance_shortfall"]:
        holds.append("core_bulk_minus_tolerance")
    if (
        conditions["oscillator"]
        and not conditions["oscillator"]["valid_dc_sensitivity"]
    ):
        holds.append("clock_input_voltage")
    if any(
        row["analog_below_min_in_sensitivity"]
        for row in conditions["traffic_sensitivity"].values()
    ):
        holds.append("analog_after_bead_sensitivity")
    if not out.get("routing", {}).get("direct_no_via"):
        holds.append("vddcr_to_470pf_direct_path_unproven")
    if not out.get("bypass", {}).get("reported_direct"):
        holds.append("direct_bypass_not_reported")
    if out.get("bypass", {}).get("overlapped_axis_um"):
        holds.append("repeated_bypass_stroke")
    if out.get("routing", {}).get("centerline_missing"):
        holds.append("open_copper")
    if out.get("native_link", {}).get("native_link_ok") is not True:
        holds.append("link_unconfirmed")
    if not out.get("access", {}).get("ok"):
        holds.append("access_unconfirmed")
    elif not out["access"]["evidence"]["direct_no_via"]:
        holds.append("access_470pf_clear_path_unproven")
    if not out.get("access", {}).get("review_ok"):
        holds.append("assembly_review_unconfirmed")
    if "cam" not in out:
        holds.append("cam_not_checked")
    out["holds"] = holds
    return out


def injections(q, d, inv, lib, rv=None):
    """Check single-point, model-specific faults. Never overwrite archived source or CAM evidence."""
    tests = {}

    def invoke(label, src, fn, edits):
        for tag, path, value, expected in edits:
            payload = deepcopy(src)
            item = payload
            for p in path[:-1]:
                item = item[p]
            require(item[path[-1]] != value, "NO_MUTATION", tag)
            item[path[-1]] = value
            try:
                fn(payload)
            except AuditError as e:
                match(e.code, expected, "DIAG", tag)
                tests[label + "." + tag] = expected
            else:
                raise AuditError("FALSE_NEGATIVE", tag)

    invoke(
        "library",
        inv,
        cards,
        [
            ("copper_mirror", [PHY, "pads_um", 0, 1], -1250, "QFN"),
            ("pin_polarity", [PHY, "functions", 20], "TXN", "PHY_PIN"),
            ("thermal_hole", [PHY, "ep", "vip_um", 0, 3], 340, "VIA_ARRAY"),
            ("stencil", [PHY, "ep", "paste_pitch_um"], 600, "STENCIL"),
            ("fake_limit", [PHY, "limits", "max_ma"], 129, "CURRENT"),
            ("source", [PHY, "source_sha256"], "0" * 64, "VENDOR"),
            ("core_source", [PHY, "parameters", "internal_ldo"], False, "MODE"),
            ("phy_address", [PHY, "parameters", "phy_address"], 1, "MODE"),
            ("tx_ct", [MAG, "functions", 3], "TD+", "JACK_PIN"),
            ("retention", [MAG, "npth_um", 0, 2], 2400, "POST"),
            ("drill", [MAG, "pth_um", 1, 0], 890, "PTH"),
            ("row", [MAG, "pads_um", 2, 0], 1270, "STAGGER"),
            ("overhang", [MAG, "overhang_um"], 5000, "JACK_BODY"),
            ("hidden_shunt", [MAG, "parameters", "cable_shunt_pf"], 100, "INTERNAL"),
            ("jitter", [OSC, "limits", "jitter_pp_50mhz_ps"], 30, "OSC"),
            ("voltage", [OSC, "limits", "input_v", 0], 2.5, "OSC"),
            ("bias", ["TNPW040212K1BEED", "parameters", "r_ohm"], 1210, "RESISTOR"),
            (
                "tolerance",
                ["TNPW040249R9BEED", "parameters", "tolerance_pct"],
                1,
                "RESISTOR",
            ),
            ("bead", [BEAD, "limits", "dcr_max_ohm"], 0, "BEAD"),
            (
                "bypass",
                ["C1005C0G1H471G050BA", "parameters", "c_f"],
                470e-9,
                "CAP_VALUE",
            ),
        ],
    )
    if d is None:
        return tests
    local = q["clock"] == "on_board"
    parts = d["request"]["board"]["parts"]
    ids = {t["id"]: j for j, t in enumerate(parts)}

    def land(ref, pin):
        (found,) = [
            p[-1] for p in parts[ids[ref]]["package"]["sites"] if p[0] == str(pin)
        ]
        return ["request", "board", "parts", ids[ref], "package", "lands", found]

    edits = [
        ("promote", ["qualified"], True, "CLAIM"),
        ("measured", ["measured"], True, "CLAIM"),
        (
            "variant",
            ["source", "speed_mbps"],
            10 if q["speed_mbps"] == 100 else 100,
            "REQUEST",
        ),
        ("power", ["electrical", "max_ma"], 129, "POWER"),
        ("power_input", ["electrical", "headroom_v", 0], -10, "NUMBER"),
        (
            "clock_direction",
            ["electrical", "clock", "direction_at_JRX_5"],
            "from_host" if local else "to_host",
            "CLOCK_SELECT",
        ),
        ("phy_ref", ["schematic", "bom", "UPHY"], "LAN8720A", "IDENTITY"),
        ("reset_pull", ["schematic", "bom", "RPR"], "TNPW04021K50BEED", "PERIPHERALS"),
        ("mdio_pull", ["schematic", "bom", "RP4"], "TNPW040210K0BEED", "PERIPHERALS"),
        ("terminal", ["schematic", "bom", "RT0"], "TNPW040210K0BEED", "PERIPHERALS"),
        (
            "board_polarity",
            ["request", "board", "parts", ids["JETH"], "bind", "1"],
            "TX_N",
            "BIND",
        ),
        ("lead", land("JETH", 10) + ["pth_um", 1], 1400, "JACK_PLATING"),
        ("land_via", land("UPHY", 25) + ["vip_um", 0, 2], 320, "EP_PLATING"),
        ("mask", land("UPHY", 6) + ["mask", 0], 700, "MASK"),
        ("stencil", land("UPHY", 25) + ["paste_offsets", 0, 0], 1000, "STENCIL"),
        (
            "orientation",
            ["request", "board", "parts", ids["UPHY"], "package", "sites", 0, 3, 1],
            -1250,
            "LAND",
        ),
        ("reference", ["request", "board", "coupled", 0, "reference"], 1, "REFERENCE"),
        (
            "paired",
            ["request", "board", "coupled", 0, "pins", 1, 0],
            "JETH.5",
            "POLARITY",
        ),
    ]
    if local:
        edits.append(
            (
                "clock_resistor",
                ["schematic", "bom", "RPH"],
                "TNPW040210K0BEED",
                "PERIPHERALS",
            )
        )
    if "board" in d:
        jack = next(i for i, p in enumerate(d["board"]["parts"]) if p["id"] == "JETH")
        edits.extend(
            [
                ("position", ["board", "parts", jack, "at", 1], 2500, "EDGE"),
                ("slot", ["board", "mounts", 0, 2], 2500, "NPTH"),
            ]
        )
    if "routes" in d and not d["open"]:
        index = next(j for j, t in enumerate(d["routes"]) if t["net"] == "PHY_RST")
        edits.append(("open", ["routes", index, "lines"], [], "OPEN"))
        strokes = d["routes"][index]["lines"]
        near(
            distinct_length([*strokes, *strokes]),
            distinct_length(strokes),
            "same copper",
        )
        if "link" in d:
            edits.append(
                (
                    "repeated_stroke",
                    ["routes", index, "lines"],
                    [*strokes, *strokes],
                    "LINK_COPPER",
                )
            )
    if "link" in d:
        edits.append(("skew", ["link", "max_skew_ps"], 1001, "IMPEDANCE"))
        edits.append(
            (
                "link_substitution",
                ["link_report", "routes_sha256"],
                "0" * 64,
                "LINK_COPPER",
            )
        )
        edits.append(("protocol_claim", ["link_report", "protocol"], True, "CLAIM"))
    if "bypass" in d:
        edits.append(("bypass_target", ["bypass", "ends", 1], "CE4.1", "DECOUPLER"))
        edits.append(
            (
                "bypass_claim",
                ["bypass", "direct"],
                not d["bypass"]["direct"],
                "DECOUPLER",
            )
        )
    invoke("result", d, lambda result: audit(q, result, inv, lib), edits)
    if rv and rv.get("candidate"):
        access_edits = [
            ("claim", ["candidate", "qualified"], True, "CLAIM"),
            ("base", ["candidate", "base_key"], "0" * 64, "REVIEW"),
            ("foil", ["candidate", "board", "copper", 0], 1001, "REVIEW"),
        ]
        if rv.get("assembly"):
            access_edits.extend(
                [
                    (
                        "assignments",
                        ["assembly", "schematic_sha256"],
                        "0" * 64,
                        "ASSEMBLY",
                    ),
                    ("terminals", ["assembly", "terminals"], 0, "ASSEMBLY"),
                ]
            )
        if rv["candidate"]["ok"]:
            access_edits.append(
                ("tip", ["candidate", "fixture", "tip_um"], 500, "CONTACT")
            )
            index = next(
                k
                for k, t in enumerate(rv["candidate"]["routes"])
                if t["net"] == "CORE12"
            )
            access_edits.append(
                (
                    "access_copper",
                    ["candidate", "routes", index, "lines"],
                    [],
                    "TRACE_EDIT",
                )
            )
            for j, contact in enumerate(rv["candidate"]["contacts"]):
                if contact["contact"] == "probe":
                    access_edits.append(
                        (
                            "contact",
                            ["candidate", "contacts", j, "at", 0],
                            -1,
                            "CONTACT",
                        )
                    )
                    break
        invoke(
            "assembly",
            rv,
            lambda response: audit(q, d, inv, lib, response),
            access_edits,
        )
    for j, (a, b) in enumerate(
        [
            ("JETH.1", "JETH.2"),
            ("JETH.4", "JETH.8"),
            ("JETH.7", "JETH.10"),
            ("UPHY.14", "UPHY.15"),
            ("UPHY.5", "UPHY.4"),
            ("UPHY.10", "UPHY.11"),
            ("UPHY.25", "UPHY.6"),
            ("JRX.5", "JTX.2"),
            ("JCTL.4", "JCTL.5"),
            ("JPWR.1", "JPWR.2"),
        ]
    ):
        result = deepcopy(d)
        sc = result["schematic"]
        groups = [*sc["nets"].values(), sc["nc"]]
        for values in groups:
            values[:] = [b if v == a else a if v == b else v for v in values]
        try:
            audit(q, result, inv, lib)
        except AuditError as e:
            match(e.code, "NET", "DIAG", a)
            tests["swap." + a + "." + b] = e.code
        else:
            raise AuditError("FALSE_NEGATIVE", j)
    return tests


def trace_trial(q, schematic, state, inv, lib):
    """Compare a bare router trial with a separate, audited schematic of the same topology."""
    board = state["board"]
    deck(q, board)
    terms, names, _ = circuit(schematic, q["clock"] == "on_board")
    sites = pads(board, schematic["bom"], terms, inv, lib, True)
    result = routing(board, state["routes"], sites, names)
    match(result["centerline_missing"], sorted(state["open"]), "OPEN", "trial")
    match(
        state["connected"],
        len(schematic["nets"]) - len(state["open"]),
        "ROUTED",
        "trial",
    )
    require(not state["qualified"] and not state["measured"], "CLAIM", "trial")
    require(not state["open"] or not state["ok"], "PARTIAL", "trial")
    return dict(
        key=state["key"],
        router_ok=state["ok"],
        connected=state["connected"],
        routing=result,
    )


def replay_case(request, design, review, cam, records, hdi, mutate):
    q = read(request)
    d = read(design)
    rv = read(review) if review else None
    out = dict(
        inputs={
            k: digest(p)
            for k, p in (("request", request), ("design", design), ("review", review))
            if p
        },
        board=audit(q, d, records, hdi, rv, cam),
    )
    if mutate:
        out["rejections"] = injections(q, d, records, hdi, rv)
    return out


def replay_matrix(folder, records, hdi, mutate):
    """Do not drop failed electrical, open or rejected access cases from the four-cell denominator."""
    reports = {}
    for layers in (4, 6):
        for clock in ("on_board", "external"):
            key = str(layers) + "-" + clock
            root = folder / key
            req, design, review, cam = [
                root / name
                for name in ("request.json", "design.json", "review.json", "cam")
            ]
            q = read(req)
            match(
                (q["layers"], q["clock"], q["stage"]),
                (layers, clock, "review"),
                "MATRIX",
                key,
            )
            reports[key] = replay_case(
                req,
                design,
                review if review.exists() else None,
                cam if cam.exists() else None,
                records,
                hdi,
                mutate,
            )
    return reports


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--library", default=Path("library"), type=Path)
    cli.add_argument("--request", type=Path)
    cli.add_argument("--design", type=Path)
    cli.add_argument("--review", type=Path)
    cli.add_argument("--cam", type=Path)
    cli.add_argument("--matrix", type=Path)
    cli.add_argument("--trial", type=Path, nargs="+")
    cli.add_argument(
        "--vendor", nargs=4, type=Path, metavar=("PHY", "MAG", "OSC", "CHECKLIST")
    )
    cli.add_argument("--mutate", action="store_true")
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if (
        bool(args.request) != bool(args.design)
        or (args.cam or args.review or args.trial)
        and not args.design
        or args.matrix
        and args.design
    ):
        cli.error("--request and --design required as a pair")
    records, hdi = libraries(args.library)
    process = verified(args.library / "hdi" / "index.json")["entries"]["ML"]
    match((process["etch"], process["registration"]), (1, 20), "CONTACT", "ML process")
    out = dict(
        review="MATCH",
        scope="component and PCB evidence only",
        qualified=False,
        measured=False,
        production=False,
        components=cards(records),
        vendor_files_verified=False,
        book_sha256=digest(args.library / "ether" / "parts.json"),
        exclusions=[
            "Physical, radiated, isolation, field and manufacturing qualification unavailable.",
            "Carrier speed selects a nominal current scenario. MODE111 allows negotiation, not a forced speed.",
            "PHY strapping requires MAC high impedance and active reset control. Internal pull, leakage and bead assumptions are not guarantees.",
            "Clock loading and jitter at 50 MHz unresolved. Do not reuse 75 MHz jitter or 20 MHz no-load current.",
            "Capacitor tolerance only. Core bulk after bias, aging and ESR, ground spreading and decoupling loop unknown.",
            "Path sums use nominal centre lines, ideal plane joins and nearest RJ45 barrel contact. They cannot certify differential impedance or actual end-to-end delay.",
            "Native link calculations are evidence under their own model. Independent CAM comparison requires --cam.",
        ],
    )
    if args.vendor:
        for path, mpn in zip(args.vendor, (PHY, MAG, OSC, "checklist"), strict=True):
            match(digest(path), HASHES[mpn], "SOURCE", mpn)
        out["vendor_files_verified"] = True
    if args.matrix:
        out["matrix"] = replay_matrix(args.matrix, records, hdi, args.mutate)
    elif args.design:
        out.update(
            replay_case(
                args.request,
                args.design,
                args.review,
                args.cam,
                records,
                hdi,
                args.mutate,
            )
        )
    elif args.mutate:
        out["rejections"] = injections(None, None, records, hdi)
    if args.trial:
        q = read(args.request)
        d = read(args.design)
        out["trials"] = [
            dict(
                name=t.name,
                sha256=digest(t),
                **trace_trial(q, d["schematic"], read(t), records, hdi),
            )
            for t in args.trial
        ]
    if args.out:
        save(args.out, out)
    print(
        "MATCH",
        out.get("board", {}).get(
            "status", "four cases" if args.matrix else "catalogue"
        ),
        len(out.get("rejections", {}))
        + sum(len(v.get("rejections", {})) for v in out.get("matrix", {}).values()),
        "negative tests. Engineering holds retained.",
    )


if __name__ == "__main__":
    main()
