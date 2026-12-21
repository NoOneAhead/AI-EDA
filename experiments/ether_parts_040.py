"""Offline, independent #15 card/role/circuit audit. No Rust or network required."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from math import dist, isclose
from pathlib import Path

MCU = "STM32F469NIH6"
PHY = "LAN8742AI-CZ-TR"
MAG = "HFJ11-E2450HRL"
B = "ZX62-B-5PA(33)"
AB = "USB3085-30-A"
TVS = "ESD2CAN24DBZRQ1"
ADC_REF = "REF3430IDBVR"


def check(state, message):
    if not state:
        raise ValueError(message)


def read(path, verify=False):
    raw = path.read_bytes()
    if verify:
        check(
            sha256(raw).hexdigest() == path.with_suffix(".sha256").read_text().strip(),
            str(path) + " integrity",
        )
    return json.loads(raw)


def expect_rejected(call, code):
    try:
        call()
    except ValueError as exc:
        check(code in str(exc), "wrong rejection: " + str(exc))
        return
    raise ValueError("missed " + code)


def audit_book(book, oracle):
    """Reconstruct physical constraints from vendor drawings, in micrometres."""
    check(book["schema"] == "EtherParts/1" and book["units"] == "um", "book format")
    m = book["interfaces"]["mcu"]
    pkg = m["package"]
    actual = {b: [*xy, name] for b, name, _, xy, _ in pkg["sites"]}
    check(oracle == actual and len(actual) == len(pkg["sites"]) == 216, "BGA identity")
    check(
        m["mpn"] == MCU and m["ball_count"] == 216 and m["pitch_um"] == 800,
        "BGA identity",
    )
    check(
        all(pin["name"] == oracle[b][2] for b, pin in m["balls"].items())
        and set(m["balls"]) == set(oracle),
        "BGA pin function",
    )
    ball = pkg["lands"]["ball"]
    check(
        ball["size"] == ball["paste"] == [400] * 2
        and ball["mask"] == [470] * 2
        and not ball["rect"],
        "ST Table 124",
    )
    check(pkg["body"] == [13150] * 2 and pkg["height"] == 1200, "BGA body")
    parts = book["parts"]
    for key, part in parts.items():
        check(
            part["source"].startswith("https://") and part["locator"] and part["scope"],
            key + " provenance",
        )
        check(
            part["pins"] == [str(i + 1) for i in range(len(part["roles"]))]
            and len(part["pins"]) == len(part["functions"]) == len(part["pads_um"]),
            key + " cardinality",
        )
        if key.startswith("TNPW0402"):
            value = float(key[8:12].replace("K", ".").replace("R", ".")) * (
                1000 if "K" in key else 1
            )
            tol = {"B": 0.1, "D": 0.5, "F": 1}[key[12]]
            check(
                (47 if tol == 0.1 else 10) <= value <= 100000 and key.endswith("EED"),
                "TNPW range",
            )
            check(
                tol == part["parameters"]["tolerance_pct"]
                and value == part["parameters"]["r_ohm"],
                "TNPW coding",
            )
    p = parts[PHY]
    check(
        p["body_um"] == [4000] * 2
        and p["functions"][0:1] == ["VDD2A"]
        and p["functions"][18:] == "VDD1A TXN TXP RXN RXP RBIAS VSS".split(),
        "PHY polarity",
    )
    check(
        p["functions"][4:9] == "XTAL1/CLKIN VDDCR RXD1/MODE1 RXD0/MODE0 VDDIO".split(),
        "PHY straps",
    )
    for i, (x, y, w, h) in enumerate(p["pads_um"][:24]):
        edge = i // 6
        normal = [-x, -y, x, y][edge]
        tangent = [y, -x, -y, x][edge]
        length, width = (h, w) if edge % 2 else (w, h)
        check(
            normal == 1950
            and tangent == 1250 - i % 6 * 500
            and width <= 300
            and 0 < length <= 850
            and normal - length / 2 - 1300 >= 230,
            "PHY land",
        )
    check(p["pads_um"][24] == [0, 0, 2600, 2600] and p["ep"]["pin"] == 25, "PHY EP")
    vias = p["ep"]["vip_um"]
    check(
        len(vias) == 9
        and {(x, y) for x, y, *_ in vias}
        == {(x, y) for x in (-1000, 0, 1000) for y in (-1000, 0, 1000)},
        "EP VIP",
    )
    for x, y, tool, finished, pad in vias:
        check(
            finished == 300
            and tool - finished == 40
            and 2 * max(abs(x), abs(y)) + pad <= 2600
            and pad >= tool + 160,
            "EP diameter",
        )
    j = parts[MAG]
    check(
        j["origin"] == "pcb_edge_center" and 0 < j["overhang_um"] <= 3200,
        "magnetics edge",
    )
    y0 = 10900 - j["overhang_um"]
    check(j["npth_um"] == [[-5715, y0, 3250], [5715, y0, 3250]], "jack posts")
    matrix = []
    for row in range(2):
        for col in range(4):
            index = 2 * col + row
            x, y, w, h = j["pads_um"][index]
            check(
                2 * x == 2540 * (index - 3.5) and y - y0 == 6350 + 2540 * row,
                "jack stagger",
            )
            matrix.append((x, y))
    check(
        [row[:2] for row in j["pads_um"][8:]]
        == [[-7745, y0 + 3050], [7745, y0 + 3050]],
        "jack shield",
    )
    for i, (tool, finished, wall) in enumerate(j["pth_um"]):
        w, h = j["pads_um"][i][2:]
        check(
            finished == (890 if i < 8 else 1600)
            and wall == 20
            and tool == finished + 2 * wall
            and w == h
            and w - tool >= 400,
            "jack PTH",
        )
    check(
        j["functions"][:8] == "TD+ TD- RD+ TXCT RXCT RD- NC SHIELD".split(),
        "jack transformer",
    )
    for key in (AB, B):
        u = parts[key]
        check(
            u["functions"][:5] == "VBUS D- D+ ID GND".split() and u["roles"][3] == "nc",
            "USB polarity",
        )
        check(
            u["origin"] == "pcb_edge_center"
            and [row[0] for row in u["pads_um"][:5]] == [-1300, -650, 0, 650, 1300],
            "USB origin",
        )
        check(
            all(
                row[1:] == ([3675, 400, 1350] if key == B else [4000, 400, 1400])
                for row in u["pads_um"][:5]
            ),
            "USB data",
        )
    check(
        parts[B]["route_exclusion_um"] == [[-3750, 0, 3750, 2750]]
        and parts[B]["roles"][7:9] == ["nc", "nc"],
        "USB window",
    )
    check(
        parts[B]["pads_um"][5:]
        == [
            [-3100, 3550, 2100, 1600],
            [-4000, 1450, 1800, 1900],
            [-1200, 1450, 1900, 1900],
            [1200, 1450, 1900, 1900],
            [4000, 1450, 1800, 1900],
            [3100, 3550, 2100, 1600],
        ],
        "USB shell",
    )
    check(
        parts[TVS]["functions"] == ["IO", "IO", "GND"]
        and parts[TVS]["limits"]["working_peak_v"] == 24,
        "ESD",
    )
    check(
        parts[ADC_REF]["functions"] == "GND_F GND_S EN IN OUT_S OUT_F".split()
        and parts[ADC_REF]["parameters"]["output_v"] == 3,
        "reference",
    )
    return {
        "mcu_balls": len(oracle),
        "ep_vias": len(vias),
        "jack_pth": len(j["pth_um"]),
        "minimum_signal_pitch_um": min(
            dist(a, b) for a in matrix for b in matrix if a != b
        ),
        "new_records": len(parts),
    }


def load_records(root, book):
    inventory = dict(book["parts"])
    for library, mpns in book["interfaces"]["imports"].items():
        check(
            library in {"analog", "bga", "can485", "usb_parts", "ddr"},
            "unknown library",
        )
        index = read(root / library / "parts.json", True)["parts"]
        for mpn in mpns:
            check(mpn not in inventory and mpn in index, "import " + mpn)
            inventory[mpn] = index[mpn]
    return inventory


def load_power(root, inventory, result):
    for key in set(result["schematic"]["bom"].values()) - {MCU} - set(inventory):
        check(key.isalnum(), "unknown mpn")
        path = root / "power" / "devices" / (key + ".json")
        check(path.is_file(), "unknown mpn " + key)
        part = read(path, True)
        check(part["mpn"] == key, "power identity")
        inventory[key] = part


# STM32F469NIH6, DS11189 Rev 8 Table 10 pp.57-59, verified against the ST
# open pin data at 45c04599e2e0a788c5ed9b6218dc5a28a36041f7. Indexed by ADC3 channel.
ADC3_ROLES = (
    ("N3", "PA0/WKUP"),
    ("N2", "PA1"),
    ("P2", "PA2"),
    ("R2", "PA3"),
    ("K2", "PF6"),
    ("K1", "PF7"),
    ("L3", "PF8"),
    ("L2", "PF9"),
    ("L1", "PF10"),
    ("H2", "PF3"),
    ("M2", "PC0"),
    ("M3", "PC1"),
    ("M4", "PC2"),
    ("L4", "PC3"),
    ("J2", "PF4"),
    ("K3", "PF5"),
)


def identical(left, right):
    # JSON bool, int and float are distinct here, including costs and status fields.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def adc_roles(signals, oracle):
    expected = {p: ch for ch, (p, _) in enumerate(ADC3_ROLES)}
    for p, row in signals.items():
        fs = [f for f in row["functions"] if f.startswith("ADC3_IN")]
        if p not in expected:
            check(not fs, "undeclared ADC3 alias")
            continue
        ch = expected[p]
        check(
            oracle[p][2] == row["name"] == ADC3_ROLES[ch][1]
            and row["gpio"] is True
            and row["role"] == "signal"
            and fs == [f"ADC3_IN{ch}"]
            and fs[0] not in row["af"],
            "ADC3 role",
        )
    check(set(expected) <= signals.keys() == oracle.keys() and len(expected) == 16, "ADC3 profile")
    return expected


def initial_mux(fixed, signals, pool, xy, outer=False):
    """Independent enumeration of the digital AF matching and original cost only."""
    from itertools import combinations, product

    domains = dict(fixed, VBUS_S=("USB_OTG_FS_VBUS", None, {"PA9"}))
    groups = [
        ("REF50", "MDIO", "MDC", "CRS_DV", "RXD0", "RXD1", "TXEN", "TXD0", "TXD1"),
        ("CT", "CR"),
        ("DP", "DM"),
        ("SWDIO", "SWCLK"),
    ]
    names = groups[0] + groups[2] + ("VBUS_S",) + groups[1] + groups[3] + ("HSE",)
    options = {}
    for net in names:
        f, af, pads = domains[net]
        pins = sorted(p for p in pool if f in signals[p]["functions"])
        check(
            {signals[p]["name"].split("/")[0] for p in pins} == pads
            and len(pins) == len(pads)
            and all(identical(signals[p]["af"].get(f), af) for p in pins),
            "digital domain " + net,
        )
        options[net] = pins
    order = sorted(names, key=lambda n: len(options[n]))
    nodes = 1
    for i in range(1, len(order) + 1):
        nodes += sum(len(set(row)) == i for row in product(*(options[k] for k in order[:i])))
    check(nodes <= 8192, "digital budget")

    def d2(p, q):
        return sum((a - b) ** 2 for a, b in zip(xy[p], xy[q]))

    limits = [(min(col),max(col)) for col in zip(*xy.values())]
    depth = {pin:min(min(x-a,b-x) for (a,b),x in zip(limits,pos,strict=True)) for pin,pos in xy.items()}
    def candidates():
        for pins in product(*(options[k] for k in order)):
            if len(set(pins)) == len(pins):
                pick = dict(zip(order, pins))
                cost = sum(d2(pick[a], pick[b]) for g in groups for a, b in combinations(g, 2))
                layer_cost = sum(depth[pick[n]] for n in groups[0]) if outer else 0
                yield layer_cost, cost, pins

    bus_depth, cost, pins = min(candidates())
    mapping = {
        k: dict(ball=p, pad=signals[p]["name"], af=domains[k][1], function=domains[k][0])
        for k, p in zip(order, pins)
    }
    mapping["VBUS_S"].update(operating_mode="GPIO_input_no_pull", otg_hardware_vbus_enabled=False)
    return mapping, cost, nodes, bus_depth


def ring_masks(xy, board, bit):
    """Count only complete single-lane boundaries enclosing all absent ball positions."""
    from itertools import combinations, product

    axes = [sorted({p[i] for p in xy.values()}) for i in (0, 1)]
    (pitch,) = {b - a for axis in axes for a, b in zip(axis, axis[1:])}
    line, gap = board["line"], board["gap"]
    (pkg,) = [p["package"] for p in board["parts"] if p["mpn"] == MCU]
    check(
        type(line) is int
        and type(gap) is int
        and line > 0
        and gap > 0
        and pkg["kind"] == "BGA"
        and all(3 <= len(a) <= 16 for a in axes)
        and len(xy) == len(set(xy.values())) == len(pkg["sites"])
        and xy == {k: tuple(pt) for k, _, _, pt, _ in pkg["sites"]}
        and all(k == "ball" for _, _, _, _, k in pkg["sites"]),
        "cut lattice",
    )
    land = pkg["lands"]["ball"]
    diameter = land["size"][0]
    check(
        land["rect"] is False
        and type(diameter) is int
        and identical(land["size"], [diameter, diameter])
        and 0 < diameter < pitch
        and line + 2 * gap <= pitch - diameter < 2 * line + 3 * gap,
        "cut one lane",
    )
    empty = set(product(*axes)) - set(xy.values())
    check(empty, "no missing balls")
    rows = []
    for (xl, xh), (yl, yh) in product(*(combinations(a, 2) for a in axes)):
        if all(xl < x < xh and yl < y < yh for x, y in empty):
            mask = sum(bit[p] for p, (x, y) in xy.items() if xl < x < xh and yl < y < yh)
            rows.append((mask, 2 * ((xh - xl) + (yh - yl)) // pitch))
    check(0 < len(rows) <= 4096, "cut region count")
    return rows


def check_cut(mux, card, oracle, fixed, rails, boards, *, outer=False):
    """Recompute the entire trace from the original inputs, without trusting the reported moves."""
    fields={"assigned", "search_nodes", "spatial_cost_um2", "cut"}
    if outer:
        fields.add("bus_depth_um")
    check(set(mux) == fields, "cut fields")
    signals = card["balls"]
    adc = adc_roles(signals, oracle)
    xy = {p: tuple(row[:2]) for p, row in oracle.items()}
    pinned = {p for p, row in oracle.items() if row[2] in rails}
    check(
        card["required"]
        == {p: rails[oracle[p][2]] for p in pinned if rails[oracle[p][2]] != "BOOT1"},
        "mandatory MCU pins",
    )
    pool = {
        p
        for p, c in signals.items()
        if c["gpio"] is True
        and p not in pinned
        and c["name"].split("/")[0].split("-")[0]
        not in {"PB3", "PB4", "PA15", "PC13", "PC14", "PC15"}
    }
    current, cost, nodes, depth = initial_mux(fixed, signals, pool, xy, outer)
    if outer:
        check(identical(mux["bus_depth_um"],depth), "digital escape depth")
    check(
        identical(cost, mux["spatial_cost_um2"]) and identical(nodes, mux["search_nodes"]),
        "digital search",
    )
    pins = {row["ball"] for row in current.values()}
    adc = {p: ch for p, ch in adc.items() if p in pool - pins}

    def d2(p, q):
        return sum((a - b) ** 2 for a, b in zip(xy[p], xy[q]))

    ranked = sorted(
        adc,
        key=lambda p: (
            not signals[p]["name"].startswith("PF"),
            d2(p, current["MDC"]["ball"]),
            adc[p],
            p,
        ),
    )
    check(len(ranked) >= 8, "available ADC3 channels")
    for i, p in enumerate(ranked[:8], 1):
        current[f"ADC{i}"] = dict(
            ball=p, pad=signals[p]["name"], function=f"ADC3_IN{adc[p]}", channel=adc[p]
        )
    reset = {
        p
        for p in pool - pins - set(ranked[:8])
        if signals[p]["name"].startswith("P")
        and not {"/", "-"} & set(signals[p]["name"])
        and not any(f.startswith(("RCC_", "SYS_", "ADC")) for f in signals[p]["functions"])
    }
    rst = min(reset, key=lambda p: (d2(p, current["MDIO"]["ball"]), p))
    current["PHY_RST"] = dict(
        ball=rst,
        pad=signals[rst]["name"],
        function="GPIO_push_pull",
        startup="hold low then release after supply and REF50 valid",
    )
    board = boards[0]
    check(
        all(
            all(
                type(board.get(k)) is int and identical(b.get(k), board[k]) for k in ("line", "gap")
            )
            for b in boards
        ),
        "cut board rules",
    )
    bit = {p: 1 << i for i, p in enumerate(sorted(xy))}
    rings = ring_masks(xy, board, bit)

    def pressure(mask):
        values = [(mask & inside).bit_count() - cap for inside, cap in rings]
        return [max(0, max(values)), sum(x for x in values if x > 0)]

    moves, scores = [], []
    initial = pinned | {v["ball"] for v in current.values()}
    while True:
        occupied = pinned | {v["ball"] for v in current.values()}
        check(len(occupied) == len(pinned) + len(current), "cut collision")
        active = sum(bit[p] for p in occupied)
        before = pressure(active)
        scores.append(before)
        if not before[0] or len(moves) >= len(initial):
            break
        offers = []
        for name, row in current.items():
            p = row["ball"]
            if p not in initial or ("channel" not in row and name != "PHY_RST"):
                continue
            for q in (reset if name == "PHY_RST" else set(adc)) - occupied:
                after = pressure(active ^ bit[p] ^ bit[q])
                if after[0] < before[0]:
                    offers.append((after, d2(p, q), p, q, name))
        if not offers:
            break
        _, shift, p, q, name = min(offers)
        previous = current[name]
        updated = dict(previous, ball=q, pad=signals[q]["name"])
        if "channel" in previous:
            updated.update(function=f"ADC3_IN{adc[q]}", channel=adc[q])
        current[name] = updated
        moves.append(dict(net=name, previous=previous, next=updated, shift_um2=shift))
    expected = dict(
        pressure=scores,
        rectangles=len(rings),
        moves=moves,
        width_um=board["line"],
        clearance_um=board["gap"],
        assumption="independent_exits",
        route_checked=False,
        qualified=False,
    )
    check(identical(mux["cut"], expected), "cut replay")
    check(identical(mux["assigned"], current), "cut selection")
    # An AF name alone must not convert an input into an output in the placed package.
    outputs = {"MDC", "TXEN", "TXD0", "TXD1", "CT", "PHY_RST"}
    duplex = {"DM", "DP", "SWDIO", "MDIO"}
    roles = {
        p: ("unused" if role == "signal" else role) for p, _, role, _, _ in card["package"]["sites"]
    }
    for p in pinned:
        roles[p] = "input" if rails[oracle[p][2]] == "BOOT1" else signals[p]["role"]
    for net, row in current.items():
        roles[row["ball"]] = "output" if net in outputs else "signal" if net in duplex else "input"
    for b in boards:
        (pkg,) = [p["package"] for p in b["parts"] if p["mpn"] == MCU]
        check(
            pkg["kind"] == "BGA"
            and {p: role for p, _, role, _, _ in pkg["sites"]} == roles
            and all(k == "ball" for _, _, _, _, k in pkg["sites"]),
            "cut pin direction",
        )
        check(
            identical(pkg["lands"]["ball"]["size"], [400, 400])
            and all(identical(point, xy[p]) for p, _, _, point, _ in pkg["sites"]),
            "cut ball units",
        )
    return dict(
        rectangles=len(rings),
        pressure=scores,
        moves=moves,
        adc3_roles=len(ADC3_ROLES),
        free_after_digital=len(adc),
        scope="Independent exits only. No routing or production claim.",
    )


def digital_groups():
    fixed = {
        "CR": ("CAN1_RX", 9, {"PA11", "PB8", "PD0", "PI9"}),
        "CT": ("CAN1_TX", 9, {"PA12", "PB9", "PD1", "PH13"}),
        "SWDIO": ("SYS_JTMS-SWDIO", 0, {"PA13"}),
        "SWCLK": ("SYS_JTCK-SWCLK", 0, {"PA14"}),
        "HSE": ("RCC_OSC_IN", None, {"PH0"}),
        "DM": ("USB_OTG_FS_DM", 10, {"PA11"}),
        "DP": ("USB_OTG_FS_DP", 10, {"PA12"}),
    }
    for net, eth, gpio in (
        ("REF50", "REF_CLK", "PA1"),
        ("MDIO", "MDIO", "PA2"),
        ("MDC", "MDC", "PC1"),
        ("TXD0", "TXD0", "PB12 PG13"),
        ("TXD1", "TXD1", "PB13 PG14"),
        ("TXEN", "TX_EN", "PB11 PG11"),
        ("CRS_DV", "CRS_DV", "PA7"),
        ("RXD0", "RXD0", "PC4"),
        ("RXD1", "RXD1", "PC5"),
    ):
        fixed[net] = ("ETH_" + eth, 11, set(gpio.split()))
    return fixed


def mux_audit(mux, signals, oracle, wires):
    """Archived, untraced inputs retain the original PF-only review."""
    return _mux_audit(mux, signals, oracle, wires, extended=False)


def _mux_audit(mux, signals, oracle, wires, *, extended):
    fixed = digital_groups()
    adc = {
        "PF3": 9,
        "PF4": 14,
        "PF5": 15,
        "PF6": 4,
        "PF7": 5,
        "PF8": 6,
        "PF9": 7,
        "PF10": 8,
    }
    if extended:
        adc = {name.split("/")[0]: ch for ch, (_, name) in enumerate(ADC3_ROLES)}
        used = [v.get("channel") for k, v in mux.items() if k.startswith("ADC")]
        check(
            all(type(ch) is int for ch in used) and len(set(used)) == len(used),
            "ADC3 channel conflict",
        )
    uses = {x["ball"] for x in mux.values()}
    check(
        len(uses) == len(mux)
        and set(mux)
        == set(fixed) | {"VBUS_S", "PHY_RST"} | {"ADC" + str(n) for n in range(1, 9)},
        "mux uniqueness",
    )
    for net, item in mux.items():
        b = item["ball"]
        pin = oracle[b][2]
        pad = pin.split("/")[0]
        check(item["pad"] == pin and wires.get("U1." + b) == net, "mux pin " + net)
        f = item["function"]
        if net == "PHY_RST":
            check(f == "GPIO_push_pull" and signals[b]["gpio"], "reset")
        elif net == "VBUS_S":
            check(pad == "PA9" and item.get("af") is None, "VBUS input")
            check(
                item.get("operating_mode") == "GPIO_input_no_pull"
                and item.get("otg_hardware_vbus_enabled") is False,
                "VBUS mode",
            )
        else:
            check(
                f in signals[b]["functions"]
                and signals[b]["af"].get(f) == item.get("af"),
                "mux AF " + net,
            )
            if net in fixed:
                fn, af, options = fixed[net]
                check(
                    f == fn and item.get("af") == af and pad in options,
                    "mux function " + net,
                )
            else:
                check(
                    pad in adc
                    and adc[pad] == item["channel"]
                    and f == "ADC3_IN" + str(adc[pad]),
                    "ADC channel",
                )
    return {name: mux[name]["ball"] for name in sorted(mux)}


def layout_audit(board, inventory, bom, wires, oracle, hdi):
    by_ref = {p["id"]: p for p in board["parts"]}
    check(len(by_ref) == len(board["parts"]) and set(by_ref) == set(bom), "BOM board")
    for ref, inst in by_ref.items():
        mpn = bom[ref]
        check(inst["mpn"] == mpn, "MPN " + ref)
        expected = {
            pin.split(".")[1]: v
            for pin, v in wires.items()
            if pin.startswith(ref + ".") and v is not None
        }
        check(inst.get("bind", {}) == expected, "bind " + ref)
        pkg = inst.get("package") or hdi.get(mpn)
        check(pkg, "missing package " + ref)
        if mpn == MCU:
            check(
                len(pkg["sites"]) == 216
                and {k: [*xy, name] for k, name, _, xy, _ in pkg["sites"]} == oracle,
                "layout BGA",
            )
            ball = pkg["lands"]["ball"]
            check(
                ball["mask"] == [470, 470]
                and ball["size"] == ball["paste"] == [400, 400]
                and not ball["rect"],
                "layout BGA land",
            )
            continue
        rec = inventory[mpn]
        if "pads_um" not in rec:
            continue  # Separate buck audit, no inference from the geometry string here.
        check(len(pkg["sites"]) == len(rec["pads_um"]), "pad count " + ref)
        check(
            pkg.get("route_exclusion_um", []) == rec.get("route_exclusion_um", [])
            and pkg.get("overhang_um", 0) == rec.get("overhang_um", 0),
            "board exclusion " + ref,
        )
        for i, (pin, _, _, xy, land_id) in enumerate(
            sorted(pkg["sites"], key=lambda z: int(z[0]))
        ):
            check(pin == str(i + 1), "land number")
            land = pkg["lands"][land_id]
            check(
                [*xy, *land["size"]] == rec["pads_um"][i],
                "physical pin " + ref + "." + str(i + 1),
            )
            if mpn == MAG:
                check(
                    not land["rect"]
                    and land["paste"] == [0, 0]
                    and not land.get("paste_offsets")
                    and land["pth_um"] == rec["pth_um"][i],
                    "layout PTH",
                )
            if mpn == PHY and i == 24:
                check(
                    land["vip_um"] == rec["ep"]["vip_um"]
                    and land["paste"] == [1000] * 2
                    and sorted(land["paste_offsets"])
                    == [[x, y] for x in (-600, 600) for y in (-600, 600)],
                    "layout VIP",
                )
    import ether_line
    if ether_line.selected(bom):
        ether_line.board(board,by_ref)
    if "at" not in by_ref["UPHY"]:
        return {"placed": False}
    if not ether_line.selected(bom):
        mounts = sorted([[*xy, diam] for ref, xy, diam in board["mounts"] if ref == "JETH"])
        check(mounts == sorted(inventory[MAG]["npth_um"]), "post mounting hole")
    else:
        mounts = []

    def xy(ref, pin):
        inst = by_ref[ref]
        x, y = next(z[3] for z in inst["package"]["sites"] if z[0] == str(pin))
        if inst.get("bottom"):
            x = -x
        for _ in range(inst["rot"] // 90):
            x, y = -y, x
        dx, dy = inst["at"]
        return x + dx, y + dy

    return {
        "placed": True,
        "vddcr_to_470pf_center_um": dist(xy("UPHY", 6), xy("CE5", 1)),
        "vddcr_to_bulk_center_um": dist(xy("UPHY", 6), xy("CE4", 1)),
        "npth_checked": len(mounts),
    }


def circuit(result, book, inventory, oracle, hdi):
    s = result["schematic"]
    bom = s["bom"]
    expected = set()
    for ref, mpn in bom.items():
        check(mpn == MCU or mpn in inventory, "unknown mpn " + mpn)
        for pin in oracle if mpn == MCU else inventory[mpn]["pins"]:
            p = pin if isinstance(pin, str) else str(pin["number"])
            expected.add(ref + "." + p)
    wires = {}
    for net, pins in [*s["nets"].items(), (None, s["nc"])]:
        for pin in pins:
            check(pin not in wires, "duplicate " + pin)
            wires[pin] = net
    check(set(wires) == expected, "pin census")
    import ether_line
    discrete=ether_line.selected(bom)
    for ref, mpn in {
        "U1": MCU,
        "UPHY": PHY,
        "JETH": ether_line.JACK if discrete else MAG,
        "UC": "TCAN332DR",
        "DC": TVS,
        "DU": "TPD2E2U06DCKR",
        "DV": "TPD1E10B06DYAR",
        "FE": "MPZ1608S601ATA00",
        "UREF": ADC_REF,
        "UA": "LMR51420XFDDCR",
        "UB": "LMR51420XFDDCR",
    }.items():
        check(bom.get(ref) == mpn, "identity " + ref)

    def order(ref, pin_list):
        nets = pin_list.split()
        count = sum(p.startswith(ref + ".") for p in wires)
        check(count == len(nets), "pin count " + ref)
        for idx, net in enumerate(nets, 1):
            label = ref + "." + str(idx)
            check(
                label in wires and wires[label] == (None if net == "-" else net),
                "endpoint " + label,
            )

    def params(ref):
        return inventory[bom[ref]]["parameters"]

    def passive(ref, a, b, value, kind="r_ohm"):
        order(ref, a + " " + b)
        p = params(ref)
        actual = p.get(kind)
        if actual is None and kind == "c_f":
            actual = p.get("cap_f")
        check(
            actual is not None and isclose(actual, value, rel_tol=1e-8), "value " + ref
        )

    def cap(ref, a, nf):
        passive(ref, a, "GND", nf * 1e-9, "c_f")

    extended = "cut" in s["mux"]
    assign = _mux_audit(
        s["mux"]["assigned"], book["interfaces"]["mcu"]["balls"], oracle, wires, extended=extended
    )
    fixed = {
        "VSS": "GND",
        "VSSA": "GND",
        "VSSDSI": "GND",
        "VREF-": "GND",
        "BYPASS_REG": "GND",
        "VDD": "V33",
        "VDDDSI": "V33",
        "VDDUSB": "V33",
        "PDR_ON": "V33",
        "VBAT": "V33",
        "VDDA": "V33",
        "VREF+": "VREF",
        "VDD12DSI": "DSI12",
        "VCAPDSI": "DSI12",
        "BOOT0": "BOOT0",
        "PB2/BOOT1": "BOOT1",
        "NRST": "NRST",
        "VCAP1": "VCAP1",
        "VCAP2": "VCAP2",
    }
    for ball, (_, _, name) in oracle.items():
        selected = next((net for net, b in assign.items() if b == ball), None)
        check(wires["U1." + ball] == fixed.get(name, selected), "rail " + ball)
    order(
        "UPHY",
        "E33 - - - REF50_PHY CORE12 RXD1 RXD0 V33 - CRS_DV MDIO MDC PHY_INT PHY_RST TXEN TXD0 TXD1 E33 TX_N TX_P RX_N RX_P RBIAS GND",
    )
    if discrete:
        ether_line.circuit(s,order)
    else:
        order("JETH", "TX_P TX_N RX_P E33 E33 RX_N - SHIELD SHIELD SHIELD")
        check(
            set(s["nets"]["SHIELD"]) == {"JETH.8", "JETH.9", "JETH.10"}, "chassis isolation"
        )
    check(set(s["nets"]["CORE12"]) == {"UPHY.6", "CE4.1", "CE5.1"}, "core output load")
    check(set(s["nets"]["DSI12"]) == {"U1.K12", "U1.G13"}, "unused DSI")
    order("FE", "V33 E33")
    for i, net in enumerate(("TX_P", "TX_N", "RX_P", "RX_N")):
        passive("RT" + str(i), net, "E33", 49.9)
    for i, net in enumerate(("RXD0", "RXD1", "CRS_DV", "PHY_INT", "MDIO")):
        passive("RP" + str(i), net, "V33", 1500 if i == 4 else 10000)
    passive("RPR", "PHY_RST", "GND", 10000)
    passive("RBIAS", "RBIAS", "GND", 12100)
    for i, net in enumerate(("E33", "E33", "V33"), 1):
        cap("CE" + str(i), net, 10)
    order("CE4", "CORE12 GND")
    bulk = params("CE4")
    check(bulk["c_f"] in (1e-6, 2.2e-6), "core bulk")
    cap("CE5", "CORE12", 0.47)
    for idx, net in enumerate(("V33", "E33"), 1):
        cap("CEF" + str(idx), net, 10000)
        cap("CCT" + str(idx), "E33", 22)
    for ref, net, freq in (("XH", "HSE_DRV", 24000000), ("XR", "REF50_DRV", 50000000)):
        order(ref, "V33 GND " + net + " V33")
        osc = params(ref)
        check(
            osc["frequency_hz"] == freq
            and osc["supply_v"] == 3.3
            and osc["stability_ppm"] <= 20,
            "clock " + ref,
        )
        cap("C" + ref, "V33", 100)
    passive("RH", "HSE_DRV", "HSE", 33)
    passive("RMC", "REF50_DRV", "REF50", 33)
    passive("RPH", "REF50_DRV", "REF50_PHY", 33)
    for i in (0, 1):
        passive("RB" + str(i), "BOOT" + str(i), "GND", 4700)
    order("JSWD", "GND SWDIO SWCLK NRST V33")
    order("JADC", "GND IN1 IN2 IN3 IN4 IN5 IN6 IN7 IN8")
    for k in range(1, 9):
        chan = str(k)
        passive("RI" + chan, "IN" + chan, "ADC" + chan, 1000)
        passive("RD" + chan, "ADC" + chan, "GND", 49900)
        cap("CI" + chan, "ADC" + chan, 10)
        check(params("CI" + chan)["dielectric"] == "C0G", "ADC dielectric")
    order("UREF", "GND GND V5 V5 VREF VREF")
    cap("CRI", "V5", 1000)
    cap("CRH", "V5", 100)
    cap("CRO", "VREF", 4700)
    cap("CRD", "VREF", 100)
    for pin, net, values in (
        ("P1", "VREF", [1000, 100, 10]),
        ("R1", "V33", [1000, 100, 10]),
        ("E11", "VCAP2", [2200]),
        ("L11", "VCAP1", [2200]),
        ("C1", "V33", [100]),
        ("G11", "V33", [100]),
        ("H11", "V33", [100]),
        ("J1", "NRST", [100]),
    ):
        for i, nf in enumerate(values):
            cap("CU" + pin + "_" + str(i), net, nf)
    cap("CD0", "V33", 4700)
    for i in range(1, 21):
        cap("CD" + str(i), "V33", 100)
    order("UC", "CT GND V33 CR - CANL CANH -")
    order("DC", "CANH CANL GND")
    order("JCAN", "CANH CANL GND")
    order("JTERM", "TERM CANL")
    passive("RT", "CANH", "TERM", 120)
    passive("RC", "CT", "V33", 4700)
    cap("CC", "V33", 100)
    check(bom["JUSB"] in (B, AB), "USB variant")
    order(
        "JUSB",
        "VBUS DM DP - GND GND GND "
        + ("- - GND GND" if bom["JUSB"] == B else "GND GND"),
    )
    order("DU", "DP DM GND")
    order("DV", "VBUS GND")
    passive("RV1", "VBUS", "VBUS_S", 4700)
    passive("RV2", "VBUS_S", "GND", 10000)
    cap("CV", "VBUS", 1000)
    order("JPWR", "VIN GND")
    feedback = {}
    for suffix, net, voltage in (("A", "V5", 5), ("B", "V33", 3.3)):
        sw, boot, fb = "SW" + suffix, "BOOT" + suffix, "FB" + suffix
        order("U" + suffix, f"GND {sw} VIN {fb} VIN {boot}")
        order("L" + suffix, sw + " " + net)
        order("T" + suffix, net + " " + fb)
        order("R" + suffix, fb + " GND")
        passive("B" + suffix, boot, sw, 100e-9, "c_f")
        cap("C" + suffix, "VIN", 100)
        for index in ("0", "1"):
            cap("I" + index + suffix, "VIN", 4700)
            cap("O" + index + suffix, net, 22000)
        feedback[net] = params("U" + suffix)["vfb_v"] * (
            1 + params("T" + suffix)["r_ohm"] / params("R" + suffix)["r_ohm"]
        )
        check(abs(feedback[net] / voltage - 1) < 0.01, "buck nominal target")
    boards = [result["request"]["board"]]
    for key in ("placement", "solution"):
        if result.get(key) and "board" in result[key]:
            boards.append(result[key]["board"])
    physical = [
        layout_audit(board, inventory, bom, wires, oracle, hdi) for board in boards
    ]
    extra = {}
    if extended:
        extra["cut"] = check_cut(s["mux"], book["interfaces"]["mcu"], oracle, digital_groups(), fixed, boards, outer=discrete)
    return {
        **extra,
        "pins": len(wires),
        "populated": len(bom),
        "mux": len(assign),
        "nc": len(s["nc"]),
        "nets": len(s["nets"]),
        "assignment": assign,
        "usb": bom["JUSB"],
        "layouts": physical,
        "nominal_v": feedback,
        "vddcr_low_tolerance_only_uf": bulk["c_f"]
        * 1e6
        * (1 - bulk["tolerance_pct"] / 100),
    }


def screens(result):
    from itertools import product

    review = result["review"]
    t = 20 / (1 + 20e-6)
    timing = review["clocks"]["rmii"]["zero_skew_screen"]
    for key, setup, hold, maximum, minimum in (
        ("rxd", 2.5, 2, 15, 3),
        ("synchronous_crs_dv", 0.5, 1.5, 15, 3),
        ("txd", 4, 1.5, 11, 6),
        ("txen", 4, 1.5, 11, 5.5),
    ):
        check(
            isclose(timing[key]["setup_ns"], t - maximum - setup)
            and isclose(timing[key]["hold_ns"], minimum - hold),
            "RMII timing",
        )
    check(isclose(review["clocks"]["can"]["nominal_bps"], 36e6 / 2 / 18), "CAN clock")

    def corners(value):
        return (
            value * (1 - 0.001) * (1 - 55 * 25e-6),
            value * (1 + 0.001) * (1 + 55 * 25e-6),
        )

    def vdiv(vi, r, r2, i):
        return (vi - i * r) * r2 / (r + r2)

    vbus = [
        vdiv(*args)
        for args in product((4.4, 5.5), corners(4700), corners(10000), (-3e-6, 3e-6))
    ]
    check(min(vbus) > 0.7 * 3.6 and max(vbus) < 4, "VBUS sensitivity")
    ref_err = (500 + 6 * 165 + 15 * 8.5 + 30 * 10) / 1e6
    a = review["adc"]
    check(
        isclose(a["assumptions"]["reference_fraction"], ref_err), "reference envelope"
    )
    raw = 1 - 49900 / 50900
    check(isclose(raw, result["adc"]["raw_nominal_error_fraction"]), "uncorrected")
    src = a["assumptions"]["max_source_ohm"]
    errors = []
    for upper, lower, rsrc, leak, ref, tue in product(
        corners(1000),
        corners(49900),
        (0, src),
        (-1e-6, 1e-6),
        (1 - ref_err, 1 + ref_err),
        (-4 / 4096, 4 / 4096),
    ):
        fraction = vdiv(3, upper + rsrc, lower, leak) / (3 * ref)
        errors.append(abs((fraction + tue) / (1 - raw) - 1))
    return {
        "model": "DC at 3 V, independent signed corner enumeration, +/-55 K, 18 MHz TUE characterization only",
        "raw_nominal_fraction": raw,
        "scaled_fraction": max(errors),
        "corners": len(errors),
        "raw_target_met": raw <= 0.01,
        "scaled_conditional_only": max(errors) <= 0.01,
        "gpio_3ua_sensitivity_v": [min(vbus), max(vbus)],
        "rmii_no_skew_rx_hold_ns": 3 - 2,
    }


def book_tests(book, oracle):
    rejected = []
    for code, mpn, mutate in (
        ("EP VIP", PHY, lambda p: p["ep"]["vip_um"].pop()),
        ("EP diameter", PHY, lambda p: p["ep"]["vip_um"][0].__setitem__(2, 300)),
        ("jack PTH", MAG, lambda p: p["pth_um"][0].__setitem__(0, 890)),
        ("jack stagger", MAG, lambda p: p["pads_um"][1].__setitem__(1, 14750)),
        ("jack posts", MAG, lambda p: p["npth_um"].pop()),
        ("USB window", B, lambda p: p.update(route_exclusion_um=[])),
        ("USB polarity", B, lambda p: p["functions"].__setitem__(2, "D-")),
        ("PHY polarity", PHY, lambda p: p["functions"].__setitem__(20, "TXN")),
        ("reference", ADC_REF, lambda p: p["parameters"].update(output_v=3.3)),
    ):
        bad = deepcopy(book)
        mutate(bad["parts"][mpn])
        expect_rejected(lambda: audit_book(bad, oracle), code)
        rejected.append(code)
    bad = deepcopy(book)
    bad["parts"]["TNPW040233R0BEED"] = deepcopy(book["parts"]["TNPW040233R0DEED"])
    bad["parts"]["TNPW040233R0BEED"]["parameters"]["tolerance_pct"] = 0.1
    expect_rejected(lambda: audit_book(bad, oracle), "TNPW range")
    rejected.append("TNPW range")
    bad = deepcopy(book)
    bad["interfaces"]["mcu"]["package"]["sites"][0][3][0] *= -1
    expect_rejected(lambda: audit_book(bad, oracle), "BGA identity")
    return rejected + ["BGA identity"]


def net_tests(result, run):
    import ether_line
    discrete = ether_line.selected(result["schematic"]["bom"])
    chassis = "CHASSIS" if discrete else "SHIELD"
    p,n = ("MT_P","MT_N") if discrete else ("TX_P","TX_N")
    rejected = []
    for code, mutation in (
        ("duplicate", lambda s: s["nets"][chassis].append("U1.F2")),
        ("mux AF", lambda s: s["mux"]["assigned"]["MDC"].update(af=10)),
        (
            "VBUS mode",
            lambda s: s["mux"]["assigned"]["VBUS_S"].update(
                otg_hardware_vbus_enabled=True
            ),
        ),
        ("pin census", lambda s: s["nc"].remove("UPHY.10")),
        ("value RBIAS", lambda s: s["bom"].update(RBIAS=s["bom"]["RP0"])),
        ("clock XH", lambda s: s["bom"].update(XH=s["bom"]["XR"])),
        (
            "endpoint JETH.1",
            lambda s: s["nets"][n].append(
                s["nets"][p].pop(s["nets"][p].index("JETH.1"))
            ),
        ),
        (
            "rail G11",
            lambda s: s["nets"]["GND"].append(
                s["nets"]["V33"].pop(s["nets"]["V33"].index("U1.G11"))
            ),
        ),
        (
            "endpoint JUSB.4",
            lambda s: s["nets"]["GND"].append(s["nc"].pop(s["nc"].index("JUSB.4"))),
        ),
    ):
        bad = deepcopy(result)
        mutation(bad["schematic"])
        expect_rejected(lambda: run(bad), code)
        rejected.append(code)
    if "cut" in result["schematic"]["mux"]:
        for key, value in (
            ("pressure", []),
            ("clearance_um", -1),
            ("rectangles", True),
            ("route_checked", True),
            ("qualified", 0),
            ("moves", [{}]),
        ):
            bad = deepcopy(result)
            bad["schematic"]["mux"]["cut"][key] = value
            expect_rejected(lambda: run(bad), "cut replay")
            rejected.append("cut " + key)
    return rejected


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--book", type=Path, default=Path("library/ether/parts.json"))
    cli.add_argument(
        "--oracle",
        type=Path,
        default=Path("knowledge/data22/oracle-STM32F469NIH6.json"),
    )
    cli.add_argument("--library", type=Path, default=Path("library"))
    cli.add_argument("--assembly", type=Path, nargs="+", default=[])
    args = cli.parse_args()
    book = read(args.book, True)
    check(
        sha256(args.oracle.read_bytes()).hexdigest()
        == "431586ceb4a1b40ea1b5e594ff442a2c8c86193d4039ef0b1747803c600cf370",
        "ball oracle",
    )
    oracle = read(args.oracle)
    inventory = load_records(args.library, book)
    hdi = read(args.library / "hdi" / "parts23.json", True)
    out = {
        "catalog": audit_book(book, oracle),
        "rejected": book_tests(book, oracle),
        "book_sha256": sha256(args.book.read_bytes()).hexdigest(),
        "assemblies": [],
        "qualified": False,
        "hardware": False,
        "unverified": [
            "effective VDDCR bulk/ESR and 470pF via-free route",
            "VREF ramp vs VDDA",
            "RMII aggregate load/skew",
            "USB attach, unpowered leakage and protocol",
            "shield fit/connector durability",
            "return path, routed copper, CAM, assembly and hardware",
        ],
    }
    for path in args.assembly:
        obj = read(path)
        load_power(args.library, inventory, obj)

        def run(instance):
            return circuit(instance, book, inventory, oracle, hdi)

        out["assemblies"].append(
            {
                "input_sha256": sha256(path.read_bytes()).hexdigest(),
                **run(obj),
                "screens": screens(obj),
                "rejected": net_tests(obj, run),
            }
        )
    print(json.dumps(out, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
