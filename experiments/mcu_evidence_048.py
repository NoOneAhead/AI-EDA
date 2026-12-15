"""Offline manufacturer's evidence and circuit checks for the public F103 carrier family.

No firmware execution. No hardware, supplier, timing or thermal sign-off.
"""

import argparse
from copy import deepcopy
import csv
import heapq
import itertools
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delivery_042 as dt
from delivery_042 import match, require

# Distinct physical pin oracle. DS5319 Fig. 8 / Table 5, and vendor pin drawings.
F103 = "STM32F103C8T6"
LDO = "TLV75533PDBVR"
TSW = "TSW-102-07-G-D"
TSW6 = "TSW-103-07-G-D"
X0 = "ABM7-8.000MHZ-18"
X1 = X0 + "-D"
K0 = "C0805C270K5GACTU"
K1 = "C0805C160J5GACTU"
T0 = "C2012X7R1C225K085AB"
T1 = "C2012X7R1E475K125AB"
A0 = "C2012X7R1C105K125AA"
A1 = "C2012X7R1E105K125AB"
BULK = "C2012X5R1A106K085AB"
HF = "C2012X7R2A104K125AA"
BUTTON = "B3U-1000P"
LED = "APT2012SRCPRV"
TEN, PULL, SERIES = ["CRCW0805" + x + "FKEA" for x in ("10K0", "2K20", "1K80")]
CHANGE = {X0: X1, K0: K1, A0: A1, T0: T1}
PINS = {
    F103: "VBAT PC13 PC14 PC15 PD0 PD1 NRST VSSA VDDA PA0 PA1 PA2 PA3 PA4 PA5 PA6 PA7 PB0 PB1 PB2 PB10 PB11 VSS_1 VDD_1 PB12 PB13 PB14 PB15 PA8 PA9 PA10 PA11 PA12 PA13 VSS_2 VDD_2 PA14 PA15 PB3 PB4 PB5 PB6 PB7 BOOT0 PB8 PB9 VSS_3 VDD_3",
    LDO: "IN GND EN NC OUT",
    TSW: "P1 P2 P3 P4",
    TSW6: "P1 P2 P3 P4 P5 P6",
    BUTTON: "A B",
    LED: "K A",
}
OLD = {
    ref: mpn
    for mpn, refs in [
        (F103, "U2"),
        (LDO, "U1"),
        (TSW, "J1 J3 J4 J5"),
        (TSW6, "J2"),
        (BUTTON, "S1 S2"),
        (LED, "D1"),
        (TEN, "R1 R2 R3"),
        (PULL, "R4 R5"),
        (SERIES, "R6"),
        (T0, "C1 C2"),
        (HF, "C3 C4 C5 C6 C7 C10"),
        (A0, "C8"),
        (BULK, "C9"),
        (K0, "C11 C12"),
        (X0, "Y1"),
    ]
    for ref in refs.split()
}
NEW = {ref: CHANGE.get(mpn, mpn) for ref, mpn in OLD.items()}
BASE = Path("examples/acceptance/mcu.json")
ROOT = Path("library")
# NC indexed by physical position (including the unpopulated debug contact).
STATIC = {
    "U1": "VIN GND VIN - VCC",
    "U2": "VBAT PC13 PC14 PC15 OSCIN OSCOUT NRST GND VCC STATUS_N PA1 PA2 PA3 PA4 PA5 PA6 PA7 PB0 PB1 BOOT1 PB10 PB11 GND VCC PB12 PB13 PB14 PB15 PA8 PA9 PA10 PA11 PA12 DEBUG_SWDIO GND VCC DEBUG_SWCLK PA15 PB3 PB4 PB5 PB6 PB7 BOOT0 PB8 PB9 GND VCC",
    "J1": "VIN GND VCC GND",
    "J2": "VCC GND DEBUG_SWDIO DEBUG_SWCLK NRST -",
    "J3": "VCC GND I2C1_SCL I2C1_SDA",
    "J4": "VCC GND UART1_TX UART1_RX",
    "J5": "VCC GND UART2_TX UART2_RX",
    "C1": "VIN GND",
    "C10": "NRST GND",
    "C11": "OSCIN GND",
    "C12": "OSCOUT GND",
    **{f"C{i}": "VCC GND" for i in range(2, 10)},
    "R1": "BOOT0 GND",
    "R2": "BOOT1 GND",
    "R3": "VCC NRST",
    "R4": "VCC I2C1_SCL",
    "R5": "VCC I2C1_SDA",
    "R6": "VCC LIGHT",
    "S1": "NRST GND",
    "S2": "VCC BOOT0",
    "D1": "STATUS_N LIGHT",
    "Y1": "OSCIN OSCOUT",
}
UART = {
    ("PA9", "PA10"): "USART1",
    ("PB6", "PB7"): "USART1",
    ("PA2", "PA3"): "USART2",
    ("PB10", "PB11"): "USART3",
}
I2C = {("PB6", "PB7"): "I2C1", ("PB8", "PB9"): "I2C1", ("PB10", "PB11"): "I2C2"}
EXTENT = {
    F103: [9000, 9000, 1600],
    LDO: [3000, 3050, 1450],
    TSW: [6600, 5400, 9000],
    TSW6: [9100, 5400, 9000],
    BUTTON: [4200, 2700, 1750],
    LED: [2100, 1350, 850],
    X1: [6200, 3700, 1400],
    K1: [2200, 1450, 880],
    **{mpn: [2200, 1450, 1450] for mpn in (T1, A1, BULK, HF)},
    **{mpn: [2200, 1400, 600] for mpn in (TEN, PULL, SERIES)},
}


def footprint(mpn):
    if mpn == F103:
        # Top view, x right and y up. Figure 56.
        return [
            [
                *dt.turn(-4250, 2750 - i * 500, side * 90),
                *([1200, 300] if side % 2 == 0 else [300, 1200]),
            ]
            for side in range(4)
            for i in range(12)
        ]
    if mpn in (TSW, TSW6):
        n = 2 if mpn == TSW else 3
        return [[(2 * j + 1 - n) * 1270, y, 1800, 1800] for j in range(n) for y in (1270, -1270)]
    if mpn == LDO:
        return [
            [x, y, 1100, 600]
            for x, y in [
                (-1300, 950),
                (-1300, 0),
                (-1300, -950),
                (1300, -950),
                (1300, 950),
            ]
        ]
    x, w, h = {
        BUTTON: (1700, 800, 1700),
        LED: (-1175, 1250, 1100),
        K1: (-900, 1150, 1450),
        X0: (-2150, 1900, 2600),
        X1: (-2150, 1900, 2600),
        **{m: (-975, 950, 1450) for m in (TEN, PULL, SERIES)},
    }.get(mpn, (-1000, 900, 1200))
    return [[x, 0, w, h], [-x, 0, w, h]]


def validate_book(card):
    match(card["schema"], "MCUCarrierParts/1", "BOOK", "schema")
    match((card["axes"], card["units"]), ("top_view_x_right_y_up", "um"), "FRAME", "book")
    interface = card["interfaces"]
    match(interface["alternatives"], CHANGE, "ALTERNATIVES", "imports")
    match(interface["imports"], {"can485": [T1, LDO], "analog": [A1]}, "IMPORTS", "book")
    match(interface["package_revisions"], {LDO: "DBV0005A-01"}, "REVISION", LDO)
    revision = dt.verified(ROOT / "hdi/revisions.json")["entries"][LDO]["DBV0005A-01"]
    match(
        revision["package_sha256"],
        "cd924270e5af8bb9b57e6bfe7e83cd7db2f2f0e524377e71ad714de4bd75d0f5",
        "PACKAGE_DIGEST",
        LDO,
    )
    match(
        [revision[k] for k in ("pad_corner_nominal_um", "rendered_corner_um", "stencil_example_um")],
        [50, 0, 125],
        "RADIUS",
        LDO,
    )
    match(interface["pth_um"], [1060, 1020, 20], "PTH", "TSW")
    combined = deepcopy(card["parts"])
    match(set(combined), {K1, X1}, "CARD_SET", "book")
    for k, names in interface["imports"].items():
        data = dt.verified(ROOT / k / "parts.json")
        for m in names:
            combined[m] = data["parts"][m]
    for m in set(NEW.values()):
        if m in combined:
            c = combined[m]
            match(c["pads_um"], footprint(m), "LAND", m)
            match(c["pins"], [str(i + 1) for i in range(len(c["pads_um"]))], "PINS", m)
            match(c["body_um"] + [c["height_um"]], EXTENT[m], "BODY", m)
            require(
                c["source"].startswith("https://") and c["locator"] and c["scope"],
                "DOCUMENT",
                m,
            )
        else:
            match(interface["envelope_um"][m], EXTENT[m], "BODY", m)
    for m, c, t, v in [(K1, 16e-12, 5, 50), (T1, 4.7e-6, 10, 25), (A1, 1e-6, 10, 25)]:
        obj = combined[m]
        match(
            [obj["parameters"][k] for k in ["c_f", "tolerance_pct"]] + [obj["limits"]["rated_v"]],
            [c, t, v],
            "MLCC",
            m,
        )
    match(
        combined[K1]["source_sha256"],
        "62d103a5aad2c7f52f341a096091f6a3cc9f4eb73d42c90bbaac070e8fa2222c",
        "SOURCE",
        K1,
    )
    match(
        combined[X1]["source_sha256"],
        "315f0b06ceae950f16f99ab592bcb3e478438db5ed367571fbcb0be836f4fcd3",
        "SOURCE",
        X1,
    )
    match(
        combined[X1]["parameters"],
        dict(
            frequency_hz=8000000,
            load_pf=18,
            tolerance_ppm=50,
            stability_ppm=50,
            aging_first_year_ppm=5,
        ),
        "HSE",
        X1,
    )
    match(
        combined[X1]["limits"],
        dict(
            ta_c=[-40, 85],
            esr_max_ohm=100,
            c0_max_pf=7,
            drive_max_uw=100,
            drive_typ_uw=10,
        ),
        "HSE_LIMITS",
        X1,
    )
    match(combined[K1]["parameters"]["tcr_ppm_per_k"], 30, "TCC", K1)
    m = interface["mcu"]
    match(m["characterized_mhz"], [8, 16, 24, 36, 48, 72], "IDD_AXIS", F103)
    match(m["flash_run_max_ma_85"], [8.6, 14.7, 19.9, 28.6, 36.1, 50], "IDD_FLASH", F103)
    match(m["ram_run_max_ma_85"], [7.5, 12.5, 17.5, 24, 31.5, 50], "IDD_RAM", F103)
    match(
        [m["idd_max_40mhz_ma"], m["gm_min_ma_v"], m["cl_stray_est_pf"]],
        [None, 25, 10],
        "MODEL",
        F103,
    )
    return combined


def pin_contract(actual):
    # Infer the two USART blocks independently. A header ordinal is not a peripheral index.
    ports = {}
    mux = {"DEBUG": {"pads": ["PA13", "PA14"], "peripheral": "SWD"}}
    for key in ("UART1_TX", "UART1_RX", "UART2_TX", "UART2_RX", "I2C1_SCL", "I2C1_SDA"):
        physical = [pin for pin, v in actual.items() if v == key and pin.startswith("U2.")]
        require(len(physical) == 1, "AF_PORT", key)
        i = int(physical[0].split(".")[1])
        require(1 <= i <= 48, "AF_PIN", physical)
        ports[key] = PINS[F103].split()[i - 1]
    for key, table in (("UART1", UART), ("UART2", UART), ("I2C1", I2C)):
        pair = tuple(
            ports[key + "_" + sig] for sig in (("TX", "RX") if table is UART else ("SCL", "SDA"))
        )
        require(pair in table, "AF_PAIR", pair)
        mux[key] = dict(pads=list(pair), peripheral=table[pair])
    require(
        len(set(ports.values())) == 6 and mux["UART1"]["peripheral"] != mux["UART2"]["peripheral"],
        "MUX_OVERLAP",
        "serial",
    )
    expected = {}
    for ref, words in STATIC.items():
        for i, label in enumerate(words.split(), 1):
            if ref == "U2":
                if label == "VBAT":
                    label = "VCC"
                elif label.startswith("P"):
                    label = next((k for k, p in ports.items() if p == label), "-")
            expected[f"{ref}.{i}"] = None if label == "-" else label
    match(actual, expected, "SCHEMATIC", "terminal")
    return mux


BYPASS = [
    [
        f"C{i}.1",
        pin,
        *([3000, 4000] if i < 8 else [5500, 7000] if i == 8 else [6500, 8500]),
    ]
    for i, pin in enumerate(
        ["U1.1", "U1.5", "U2.24", "U2.36", "U2.48", "U2.9", "U2.1", "U2.9", "U2.24"], 1
    )
]


def ordinal_names(m):
    return PINS.get(m, "X1 X2" if m in (X0, X1) else "A B").split()


def baseline(dir):
    manifest = dt.read(dir / "manifest.json")
    for name in ["source.board", "placement.csv", "bom.csv", "routes.json"]:
        match(dt.digest(dir / name), manifest["sha256"][name], "BASELINE_DIGEST", name)
    source = (dir / "source.board").read_text(encoding="utf8")
    bom = dt.unique(re.findall(r'^(\w+) = device\("([^"]+)"\)', source, re.M))
    match(bom, OLD, "BASELINE_BOM", "source.board")

    def csv_table(name):
        with (dir / name).open(encoding="utf-8-sig", newline="") as f:
            return dt.unique((row["Ref"], row) for row in csv.DictReader(f, strict=True))

    printed = csv_table("bom.csv")
    match({k: v["MPN"] for k, v in printed.items()}, bom, "PRINTED_BOM", "bom.csv")
    models = {}
    for m in set(bom.values()):
        path = ROOT / (m + ".json")
        match(dt.digest(path), manifest["models"][m]["sha256"], "MODEL_DIGEST", m)
        record = dt.verified(path)
        match(record["mpn"], m, "IDENTITY", m)
        match([p["name"] for p in record["pins"]], ordinal_names(m), "MODEL_PIN", m)
        lands = dt.footprint(record["geometry"])
        match([list(t[:4]) for t in lands], footprint(m), "MODEL_LANDS", m)
        models[m] = record
    alias = {}
    for ref, m in bom.items():
        record = models[m]
        match(
            [printed[ref][k] for k in ["Qty", "Footprint", "Value"]],
            ["1", record["package"], record["parameters"].get("value", m)],
            "LABEL",
            ref,
        )
        for i, pin in enumerate(record["pins"], 1):
            match(pin["number"], i, "ORDINAL", ref)
            term = f"{ref}.{i}"
            alias[term] = alias[f"{ref}.{pin['name']}"] = term
    nets = dt.unique(
        (name, pins.split(",")) for name, pins in re.findall(r"^net (\w+) = \[([^\]]+)\]$", source, re.M)
    )
    nc = re.findall(r"^nc = \[([^\]]+)\]$", source, re.M)
    match(len(nc), 1, "BASELINE_NC", "nc")
    pins = dt.partition(nets, nc[0].split(","), alias)
    mux = pin_contract(pins)
    bypass = re.findall(r"^bypass (\S+) = (\S+)$", source, re.M)
    match(
        sorted([a, alias[b]] for a, b in bypass),
        sorted(b[:2] for b in BYPASS),
        "BYPASS_MAP",
        "DSL",
    )
    place = csv_table("placement.csv")
    match(set(place), set(bom), "PLACEMENT", "baseline")
    pos = {}
    for ref, m in bom.items():
        row = place[ref]
        match(row["Side"], "Top", "SIDE", ref)
        match(row["Mount"], "THT" if m in (TSW, TSW6) else "SMT", "MOUNT", ref)
        pos.update(
            pad_positions(ref, m, [dt.mm(row["X_mm"]), dt.mm(row["Y_mm"])], int(row["Angle_ccw"]))
        )
    routes = {
        net: dict(
            net=net,
            lines=[[seg[:2], seg[2:4], seg[4]] for seg in r["segments"]],
            vias=r["vias"],
        )
        for net, r in dt.read(dir / "routes.json")["routes"].items()
    }
    return dict(
        source_sha256=manifest["sha256"]["source.board"],
        mux=mux,
        **pcb_distances(pos, routes, pins),
        **summary(bom, pins),
        **electrical(legacy=True),
    )


def pad_positions(ref, m, at, deg):
    out = {}
    for i, (x, y, w, h) in enumerate(footprint(m), 1):
        u, v = dt.turn(x, y, deg)
        out[f"{ref}.{i}"] = (u + at[0], v + at[1])
    return out


def top_graph(route, points, surface=1):
    # Orthogonal and 45-degree trace centre lines, exact on 0.5 um grid.
    edges = [
        (tuple(a), tuple(b)) for a, b, layer in route.get("lines", []) if layer == surface and a != b
    ]
    nodes = {p for line in edges for p in line}
    for (x, y), (u, v) in edges:
        require(x == u or y == v or abs(x - u) == abs(y - v), "ANGLE", route["net"])
    nodes.update(points)

    def cross(line, p):
        (x, y), (u, v) = line
        return (u - x) * (p[1] - y) - (v - y) * (p[0] - x)

    def inside(line, p):
        a, b = line
        return cross(line, p) == 0 and all(min(a[i], b[i]) <= p[i] <= max(a[i], b[i]) for i in (0, 1))

    for l1, l2 in itertools.combinations(edges, 2):
        a, b = l1
        c, d = cross(l2, a), cross(l2, b)
        if c * d >= 0:
            continue
        p = tuple((d * x - c * y) / (d - c) for x, y in zip(a, b))
        if inside(l2, p):
            nodes.add(p)
    graph = {p: {} for p in nodes}

    def join(a, b):
        graph[a][b] = graph[b][a] = math.dist(a, b)

    for edge in edges:
        for a, b in itertools.pairwise(sorted(p for p in nodes if inside(edge, p))):
            join(a, b)
    for p in points:
        # 100 um is inside every reviewed land. No inferred contact across air.
        for q in nodes:
            if p != q and math.dist(p, q) <= 100:
                join(p, q)
    return graph


def shortest(graph, start, stop):
    queue = [(0.0, start)]
    seen = set()
    while queue:
        dist, node = heapq.heappop(queue)
        if node in seen:
            continue
        if node == stop:
            return dist
        seen.add(node)
        for adj, w in graph[node].items():
            if adj not in seen:
                heapq.heappush(queue, (dist + w, adj))
    return None


def via_graph(pos, routes, pins):
    """Join face traces through explicit drill centres. Plane interiors are ideal."""
    out = {}
    for net in sorted(set(pins.values()) - {None}):
        route = routes.get(net)
        if route is None:
            out[net] = {"missing": True}
            continue
        require(all(layer in (1, 4) for _, _, layer in route["lines"]), "TRACE_LAYER", net)
        terms = {pin: pos[pin] for pin, n in pins.items() if n == net}
        holes = {p for pin, p in terms.items() if pin.startswith("J")}
        for hole in route["vias"]:
            if isinstance(hole, dict):
                match(
                    [
                        hole[k]
                        for k in (
                            "first",
                            "last",
                            "drill",
                            "tool",
                            "finished",
                            "plate",
                            "land",
                        )
                    ],
                    [1, 4, "through", 340, 300, 20, 600],
                    "VIA",
                    net,
                )
                holes.add(tuple(hole["at"]))
            else:
                holes.add(tuple(hole))
        faces = {1: set(terms.values()) | holes, 4: set(holes)}
        if route.get("probe"):
            pt, s = route["probe"]
            faces[s].add(tuple(pt))
        graph = {}
        for side, dots in faces.items():
            graph.update(
                {
                    (pt, side): {(b, side) for b in edges}
                    for pt, edges in top_graph(route, dots, side).items()
                }
            )
        plane = net in ("GND", "VCC")
        if plane:
            graph["plane"] = set()
        for pt in holes:
            graph[pt, 1].add((pt, 4))
            graph[pt, 4].add((pt, 1))
            if plane:
                graph["plane"].add((pt, 1))
                graph[pt, 1].add("plane")
        queue = ["plane" if plane else (next(iter(terms.values())), 1)]
        reached = set()
        while queue:
            node = queue.pop()
            if node not in reached:
                queue.extend(graph[node] - reached)
                reached.add(node)
        missing = [term for term, pt in terms.items() if (pt, 1) not in reached]
        if route.get("probe") and (tuple(route["probe"][0]), route["probe"][1]) not in reached:
            missing.append("probe")
        out[net] = dict(
            terminals=len(terms),
            disconnected=missing,
            ideal_plane=plane,
            trace_um=sum(math.dist(a, b) for a, b, _ in route["lines"]),
            vias=len(route["vias"]),
        )
    return out


def pcb_distances(pos, routes, pins):
    # Centre separations and total routed copper, not a proof of the entire bypass loop.
    distances = []
    graphs_by_net = via_graph(pos, routes, pins)
    graphs = {
        n: top_graph(routes.get(n, {}), [pos[k] for k, v in pins.items() if v == n])
        for n in ["VIN", "VCC", "OSCIN", "OSCOUT"]
    }
    for a, b, d, t in BYPASS:
        sep = math.dist(pos[a], pos[b])
        path = shortest(graphs[pins[a]], pos[a], pos[b])
        distances.append(
            dict(
                top_path_um=path,
                path_within=path is not None and path <= t,
                cap=a,
                pin=b,
                separation_um=sep,
                limit_um=d,
                within=sep <= d,
                path_limit_um=t,
            )
        )
    clock = {}
    for n in ["OSCIN", "OSCOUT"]:
        r = routes.get(n)
        if not r or not r["lines"]:
            clock[n] = dict(present=False)
            continue
        length = sum(math.dist(a, b) for a, b, _ in r["lines"])
        top = not r["vias"] and all(layer == 1 for a, b, layer in r["lines"])
        terms = [p for p, v in pins.items() if v == n]
        offsets = {
            p: min(min(math.dist(pos[p], xy) for xy in (a, b)) for a, b, _ in r["lines"]) for p in terms
        }
        connected = all(shortest(graphs[n], pos[terms[0]], pos[p]) is not None for p in terms[1:])
        clock[n] = dict(
            top_connected=connected,
            present=True,
            top=top,
            length_sum_um=length,
            end_offset_um=offsets,
            within=length <= 16000 and top and connected,
        )
    return dict(
        clock_copper=clock,
        centreline_networks=graphs_by_net,
        all_centreline_paths=all(
            not v.get("missing") and not v.get("disconnected") for v in graphs_by_net.values()
        ),
        bypass=distances,
        all_centres=all(i["within"] for i in distances),
        all_top_bypass=all(i["path_within"] for i in distances),
        all_hse_traces=all(i.get("within") for i in clock.values()),
        geometry_scope="Centrelines, interior crossings, through barrels, ideal power planes. Copper outlines, return-plane continuity and process corners require independent CAM checks.",
    )


def board_parts(board, sch, roles):
    match(board["size"], [54000, 40000], "SIZE", "board")
    match(board["planes"], {"2": "GND", "3": "VCC"}, "PLANES", "board")
    match(board["rules"].get("edge_um"), 400, "EDGE", "original 0.4 mm")
    match(roles["U2.20"], "input", "STRAP", "BOOT1")
    require(
        board["ground"] == "GND" and len(board["copper"]) == 4 and len(board["dielectric"]) == 3,
        "STACK",
        "board",
    )
    require(
        board["gap"] >= 150 and board["line"] >= 150 and board["through_um"][1] == 300,
        "FAB",
        "line gap via",
    )
    parts = dt.unique((p["id"], p) for p in board["parts"])
    match({ref: p["mpn"] for ref, p in parts.items()}, sch["bom"], "BOARD_BOM", "board")
    net = dt.partition(sch["nets"], sch["nc"])
    require(set(net) == set(roles), "ROLES", "pins")
    pos = {}
    for ref, p in parts.items():
        m = p["mpn"]
        pkg = p["package"]
        through = m in (TSW, TSW6)
        require(not p.get("bottom", False), "BOTTOM", ref)
        if p.get("at") is not None:
            pos.update(pad_positions(ref, m, p["at"], p.get("rot", 0)))
        match(pkg["body"] + [pkg["height"]], EXTENT[m], "ENVELOPE", ref)
        sites = dt.unique((s[0], s[1:]) for s in pkg["sites"])
        lands = pkg["lands"]
        nums = {str(i + 1) for i in range(len(ordinal_names(m)))}
        match(set(sites), nums, "SITE", ref)
        match(set(lands), nums, "LAND_SET", ref)
        match(
            p["bind"],
            {i: net[ref + "." + i] for i in nums if net[ref + "." + i] is not None},
            "BIND",
            ref,
        )
        for i, (name, (x, y, w, h)) in enumerate(zip(ordinal_names(m), footprint(m), strict=True), 1):
            sn = str(i)
            pin = ref + "." + sn
            fn, role, offset, key = sites[sn]
            match([fn, offset, key], [name, [x, y], sn], "PAD_LOCATION", pin)
            land = lands[key]
            match(land["size"], [w, h], "COPPER", pin)
            ext = 60 if m in (K1, X1, T1, A1) else 100
            match(land["mask"], [w + ext, h + ext], "MASK", pin)
            match(land["rect"], not through, "SHAPE", pin)
            match(land["paste"], [0, 0] if through else [w, h], "STENCIL", pin)
            require(
                not any(
                    land.get(k)
                    for k in [
                        "paste_offsets",
                        "extra_copper_um",
                        "paste_windows_um",
                        "vip_um",
                        "smd",
                    ]
                ),
                "COMPOSITE",
                pin,
            )
            match(
                land.get("pth_um") or [0, 0, 0],
                [1060, 1020, 20] if through else [0, 0, 0],
                "DRILL",
                pin,
            )
            n = net[pin]
            if n is None:
                match(role, "nc" if pin == "U1.4" else "unused", "ISOLATED", pin)
            elif m == F103:
                want = {
                    "VCC": "power",
                    "GND": "ground",
                    "DEBUG_SWCLK": "input",
                    "STATUS_N": "output",
                    "BOOT0": "input",
                    "BOOT1": "input",
                }.get(
                    n,
                    "input" if n.endswith("_RX") else "output" if n.endswith("_TX") else "signal",
                )
                match(role, want, "ROLE", pin)
                if n.startswith("I2C"):
                    match(roles[pin], "open_drain", "OPEN_DRAIN", pin)
            elif m == LDO:
                match(
                    role,
                    ["power", "ground", "input", "nc", "source"][i - 1],
                    "LDO_PIN",
                    pin,
                )
            elif m in (TSW, TSW6):
                want = {
                    "J1.1": "source",
                    "J1.2": "source",
                    "J1.3": "power",
                    "J1.4": "ground",
                    "J2.4": "output",
                    "J4.3": "input",
                    "J4.4": "output",
                    "J5.3": "input",
                    "J5.4": "output",
                }.get(pin, "passive")
                match(role, want, "HEADER_PIN", pin)
            else:
                match(role, "passive", "PASSIVE", pin)
    return pos


def validate_mux(selected, mux):
    by_name = dt.unique((item["interface"].upper(), item) for item in selected)
    match(set(by_name), set(mux), "MUX_SET", "all")
    for iface, conf in mux.items():
        item = by_name[iface]
        match(item["unit"], conf["peripheral"], "MUX_UNIT", iface)
        sigs = (
            ["SWDIO", "SWCLK"]
            if iface == "DEBUG"
            else ["SCL", "SDA"]
            if iface.startswith("I2C")
            else ["TX", "RX"]
        )
        remapped = tuple(conf["pads"]) in (("PB8", "PB9"), ("PB6", "PB7")) and (
            conf["peripheral"],
            conf["pads"][0],
        ) in [("I2C1", "PB8"), ("USART1", "PB6")]
        match(
            item["firmware"],
            "preserve reset defaults"
            if iface == "DEBUG"
            else "AFIO " + item["unit"] + "_REMAP=1"
            if remapped
            else "default",
            "AFIO",
            iface,
        )
        for index, sig in enumerate(sigs):
            p = item["assignments"][sig]
            fn = conf["pads"][index]
            match(
                [p[k] for k in ("pin", "pad", "net", "header_pin")],
                [fn, PINS[F103].split().index(fn) + 1, iface + "_" + sig, 3 + index],
                "MUX_PIN",
                iface,
            )


def summary(bom, pins):
    return dict(
        parts=len(bom),
        distinct_mpns=len(set(bom.values())),
        nets=len(set(pins.values()) - {None}),
        terminals=len(pins),
        nc=sum(n is None for n in pins.values()),
        changed_refs=sorted(k for k, v in bom.items() if v != OLD[k]),
        st_mcu=dict(bits=32, flash_kib=64, sram_kib=20),
        qualification=False,
        prototype=False,
    )


def bus_check(ohm, pf, rail_hi=3.399):
    # 20 C data reference, [0, 45+30] C resistor body screen.
    lower = ohm * 0.99 * (1 - 0.0055)
    upper = ohm * 1.01 * (1 + 0.0055)
    k = math.log(7 / 3)
    tr = k * upper * pf * 0.001
    sink = 1000 * (rail_hi - 0.4) / lower
    return dict(
        r_ohm=[lower, upper],
        c_total_pf=pf,
        max_pf=300e3 / (upper * k),
        rise_ns=tr,
        sink_at_0v4_ma=sink,
        passed=pf <= 400 and tr <= 300 and sink <= 3,
        sink_margin_ma=3 - sink,
        rise_margin_ns=300 - tr,
        scope="30..70% linear lumped RC, declared total C, no other pull, leakage, rise accelerator, ground shift or driver fall-time limit",
    )


def oscillator(old, stray_pf):
    # AN2867 small-signal gain screen. Discrete no-drive estimates, not a startup test.
    c = 27 if old else 16
    tol = 0.1 if old else 0.05
    drift = 30e-6 * 50
    load = [stray_pf + 0.5 * c * (1 + k * tol) * (1 + k * drift) for k in (-1, 1)]
    nominal = stray_pf + 0.5 * c
    ppm = (50 + 50 + 5) * 1e-6
    f = 8e6

    def crit(hz, pf):
        return 1e3 * 4 * 100 * (2 * math.pi * hz * (pf + 7) * 1e-12) ** 2

    gm = crit(f * (1 + ppm), max(18, load[1]))
    return dict(
        crystal=X0 if old else X1,
        c_pf=c,
        cl_target_pf=18,
        stray_pf_hypothesis=stray_pf,
        cl_nominal_pf=nominal,
        cl_range_pf=load,
        stray_required_pf=[18 - (v - stray_pf) for v in reversed(load)],
        capacitors_in_recommended_range=5 <= c <= 25,
        cl_nominal_match=math.isclose(nominal, 18),
        gmcrit_at_rated_cl_ma_v=crit(f, 18),
        gmcrit_sensitivity_ma_v=gm,
        gain_ratio=25 / gm,
        above_5=25 / gm > 5,
        max_external_drive_uw=100,
        actual_drive_uw=None,
        startup_ms=None,
        electrical_upper_temp_c=60 if old else 85,
        upper_temp_margin_at_75_c=(-15 if old else 10),
        f_hz_characterization_stress=[f * (1 - ppm), f * (1 + ppm)],
        mounted_frequency_hz=None,
        scope="Estimated stray only. +/-105 ppm sensitivity adds tolerance, stability and one year aging. Pulling, gm variation, series losses, startup and drive unverified.",
    )


def electrical(legacy):
    bus = bus_check(2200, 120)
    clock = oscillator(legacy, 4.5 if legacy else 10)
    require(
        bus["passed"] and clock["cl_nominal_match"] and clock["above_5"],
        "NOMINAL",
        "electrical",
    )
    # AFIO I2C1_REMAP, external 8 MHz x5, PCLK1 HCLK/2, duty 16:9.
    divisors = [
        (n, high, low, ccr)
        for n in range(2, 10)
        for high, low in ((1, 2), (9, 16))
        for ccr in range(1, 257)
        if (4_000_000 * n) % 10_000_000 == 0
        and 4_000_000 * n <= 36_000_000
        and 4_000_000 * n == 400_000 * (high + low) * ccr
        and high * ccr / (4 * n) >= 0.6
        and low * ccr / (4 * n) >= 1.3
    ]
    require(bool(divisors), "CLOCK_TREE", "I2C")
    ratio, high, low, ccr = divisors[0]
    div = (high + low) * ccr
    rates = [f * ratio / (2 * div) for f in clock["f_hz_characterization_stress"]]
    tree = dict(
        pll_multiplier=ratio,
        hclk_mhz=8 * ratio,
        pclk1_mhz=4 * ratio,
        duty_low_high=[low, high],
        ccr=ccr,
        high_us=high * ccr / (4 * ratio),
        low_us=low * ccr / (4 * ratio),
        scl_nominal_hz=4e6 * ratio / div,
        stressed_scl_hz=rates,
        margin_to_400khz_at_positive_drift=400000 - max(rates),
        scope="Ideal timing arithmetic. Crystal stress alone can cross rated maximum. No firmware or waveform evidence.",
    )
    v_min, v_max = 3.3 * 0.97, 3.3 * 1.03
    lo, hi = 3.3 * 0.985, 3.3 * 1.015
    factor = 0.99 * (1 - 0.0055)
    i_led = v_max / (1.8 * factor)
    both_low = 2 * v_max / (2.2 * factor)
    boot_current = v_max / (10 * factor)
    reset_current = boot_current + v_max / 30
    cases = []
    for why, main in [
        ("declared", 10),
        ("36MHz characterization sensitivity", 28.6),
        ("48MHz characterization sensitivity", 36.1),
        ("72MHz characterization sensitivity", 50),
    ]:
        total = 80 + main + i_led + both_low
        cases.append(
            dict(
                core_ma=main,
                case=why,
                external_ma=80,
                total_ma=total,
                simultaneous_button_ma=total + boot_current + reset_current,
                ldo_rating_headroom_ma=500 - total,
                ldo_mw_at_5v25_ignoring_ignd=(5.25 - lo) * total,
                theta_k_w_for_30k_if_sole_source=30000 / ((5.25 - lo) * total),
            )
        )
    nominal_c = 2.2 if legacy else 4.7
    power = dict(
        input_v=[4.75, 5.25],
        target_v=[v_min, v_max],
        ldo_nominal_tolerance_screen_v=[lo, hi],
        remaining_negative_budget_mv=1e3 * (lo - v_min),
        remaining_positive_budget_mv=1e3 * (v_max - hi),
        static_dropout_screen_v=4.75 - hi - 0.238,
        external_pin_pair=["J1.3", "J1.4"],
        source_pair=["J1.1", "J1.2"],
        required_effective_uf=1,
        local_input_output_nominal_uf=nominal_c,
        min_retention_after_tolerance_and_temp=1 / (nominal_c * 0.9 * 0.85),
        bias_retention_actual=None,
        rated_output_ma=500,
        actual_40mhz_run_max_ma=None,
        cases=cases,
        both_i2c_low_ma=both_low,
        led_series_upper_ma=i_led,
        scope="Upper current sensitivity at 3.399 V, VF=0, VOL=0. TLV755 nominal accuracy at 1 mA only. No guarantee of operating point, loaded ground current, derated capacitors or board temperature.",
    )
    # Static upper bounds, limit of cold contact dissipation separately from capacitor surge.
    buttons = dict(
        boot0_ma=boot_current,
        nrst_ma=reset_current,
        internal_pull_ohm=[30000, 50000],
        nrst_static_low_v=reset_current * 1e-3 * 0.1,
        reset_nominal_cap_energy_uj=0.5 * 0.1 * v_max**2,
        rated_resistive_ma=[1, 50],
        within_rated_band=1 <= min(reset_current, boot_current)
        and max(reset_current, boot_current) <= 50,
        minimum_reference_ua_at_1v=10,
        ambient_max_c=70,
        scope="Low-level switching reliability, contact bounce, local heating and capacitor discharge spike unverified.",
    )
    return dict(
        i2c=bus,
        clock=clock,
        clock_comparison=oscillator(legacy, 10 if legacy else 4.5),
        clock_tree=tree,
        power=power,
        buttons=buttons,
    )


def input_contract(src):
    fixed = dt.read(BASE)
    match(
        dt.digest(BASE),
        "645ecf52430d20ef1ce556927c5d23ac1fda6a5d645794799862635f4cc8fee1",
        "PUBLIC",
        "frozen local example",
    )
    match(
        {k: v for k, v in src.items() if k not in {"detail", "stage"}},
        fixed,
        "SOURCE",
        "public limits",
    )
    return fixed


def carrier(obj, solution=None):
    input_contract(obj["source"])
    d = obj["design"]
    if "source" in d:
        match(d["source"], obj["source"], "INPUT_BINDING", "logic")
    for record in [obj, d]:
        for key in ["qualified", "production", "measured", "accepted"]:
            require(record.get(key, False) is False, "EVIDENCE", key)
    sch = d["schematic"]
    match(sch["bom"], NEW, "BOM", "carrier")
    pins = dt.partition(sch["nets"], sch["nc"])
    aliases = {
        ref + "." + key: ref + "." + str(i)
        for ref, m in sch["bom"].items()
        for i, n in enumerate(ordinal_names(m), 1)
        for key in [n, str(i)]
    }
    match(d["terminal_map"], aliases, "TERMINAL_MAP", "physical aliases")
    mux = pin_contract(pins)
    validate_mux(d["mux"]["selected"], mux)
    expected = dt.unique((r["id"], [r["old"], r["new"]]) for r in d["changes"])
    match(
        expected,
        {ref: [m, NEW[ref]] for ref, m in OLD.items() if m != NEW[ref]},
        "CHANGES",
        "BOM",
    )
    match(sorted(d["bypass"]), sorted(BYPASS), "BYPASS_MAP", "capacitors")
    match(
        {h["id"]: h["pins"] for h in d["headers"].values()},
        {k: [s for s in v.split() if s != "-"] for k, v in STATIC.items() if k.startswith("J")},
        "PORTS",
        "connectors",
    )
    board_parts(d["request"]["board"], sch, d["roles"])
    result = dict(
        mux=mux,
        changes=expected,
        board_stage="netlist",
        **summary(sch["bom"], pins),
        **electrical(False),
    )
    if solution is not None:
        pos = board_parts(solution["board"], sch, d["roles"])
        match(set(pos), set(pins), "PLACEMENT", "unplaced")
        route_map = dt.unique((v["net"], v) for v in solution["routes"])
        require(set(route_map) <= set(sch["nets"]), "ROUTES", "unrecognized network")
        missing = set(sch["nets"]) - set(route_map)
        if "open" in solution:
            match(set(solution["open"]), missing, "OPEN_REPORT", "missing route names")
        require(not (missing and solution.get("ok")), "FALSE_DONE", "omitted networks")
        result.update(
            board_stage="partial" if missing else "checked_centrelines",
            missing=sorted(missing),
            **pcb_distances(pos, route_map, pins),
        )
        if not missing:
            match(solution["board"]["grid"], 125, "GRID", "layout")
            rule = solution["board"]["rules"]
            for power_net in ("VIN", "GND", "VCC"):
                require(
                    rule.get("width_um", {}).get(power_net, solution["board"]["line"]) >= 250,
                    "POWER_WIDTH",
                    power_net,
                )
            if "power" in rule:
                match(rule["power"]["neck_max_um"], 0, "POWER_NECK", "power")
                paths = dt.unique((x["net"], x) for x in rule["power"]["paths"])
                for name in ["VIN", "GND", "VCC"]:
                    match(
                        sorted(paths[name]["terminals"]),
                        sorted(sch["nets"][name]),
                        "POWER_PINS",
                        name,
                    )
            require(
                result["all_centres"] and result["all_top_bypass"],
                "DECOUPLING",
                "top copper",
            )
            require(result["all_hse_traces"], "OSCILLATOR", "top copper")
            require(
                result["all_centreline_paths"],
                "OPEN_COPPER",
                "trace, barrel or power connection",
            )
    return result


def on_trace(a, b, p):
    x, y = p
    return (b[0] - a[0]) * (y - a[1]) == (b[1] - a[1]) * (x - a[0]) and all(
        min(a[i], b[i]) <= p[i] <= max(a[i], b[i]) for i in (0, 1)
    )


def close(a, b, code, loc):
    require(type(a) in (float, int) and math.isfinite(a) and abs(a - b) <= 1e-8, code, loc)


def power_matrix(design, board_key):
    # Rebuild operating limits from the declared loads, independent of serialized conditions.
    cases = design["power_cases"]
    match(len(cases), 3, "CORNER_COUNT", "power")
    match(
        design["recommended_conditions"],
        cases[-1]["conditions"],
        "RECOMMENDED",
        "power",
    )
    result = []
    for index, (case, vin, ambient, bound) in enumerate(
        zip(cases, [4.75, 5.25, 5.25], [0, 45, 45], [False, False, True], strict=True)
    ):
        q, z = case["conditions"], case["result"]
        match(
            [
                q[k]
                for k in [
                    "ambient_c",
                    "h_w_m2k",
                    "max_rise_c",
                    "max_drop_fraction",
                    "pitch_um",
                    "plane_refinement",
                    "heat_model",
                ]
            ],
            [ambient, 10, 30, 0.03, 500, 4, "slices"],
            "POWER_ENV",
            index,
        )
        match(z["board"], board_key, "POWER_BOARD", index)
        match(
            [z[k] for k in ["measured", "qualified", "pitch_um", "heat_model"]],
            [False, False, 500, "slices"],
            "POWER_MODEL",
            index,
        )
        close(z["hotspot"][2] - ambient, z["max_rise_k"], "POWER_HOTSPOT", index)
        close(z["thermal_margin_k"], 30 - z["max_rise_k"], "POWER_MARGIN", index)
        vmin, vmax = 3.2505, 3.3495
        # Three VDD, VBAT and VDDA equal currents are the published assumptions only.
        current = {
            ("U2." + str(a), "U2." + str(b)): 0.002
            for a, b in [(24, 23), (36, 35), (48, 47), (1, 47), (9, 8)]
        }
        current["J1.3", "J1.4"] = 0.08
        voltage = 3.399 if bound else vmax
        for pin, r in [("R4", 2200), ("R5", 2200), ("R6", 1800)]:
            current[pin + ".1", "U2.47"] = voltage / (r * 0.99 * (0.9945 if bound else 1))
        load = sum(current.values())
        close(case["load_a"], load, "LOAD_TOTAL", index)
        iq = (40 if bound else 25) * 1e-6
        heat = {
            pin: amps * (vmax if pin.startswith("U2.") else voltage)
            for (pin, _), amps in current.items()
            if not pin.startswith("J")
        }
        reg = (vin - vmin) * load + vin * iq
        heat.update({pin: reg / 3 for pin in ("U1.1", "U1.2", "U1.5")})
        match(set(q["watts"]), set(heat), "HEAT_PORTS", index)
        for pin, w in heat.items():
            close(q["watts"][pin], w, "HEAT", pin)
        upstream = ("U1.1", "U1.2")
        current[upstream] = load + iq
        demands = dt.unique((tuple(t["sink"]), t) for t in q["loads"])
        readings = dt.unique((tuple(t["sink"]), t) for t in z["terminals"])
        for values in (demands, readings):
            match(set(values), set(current), "POWER_PINS", index)
        points = {}
        margins = []
        for pair, amps in current.items():
            item, record = demands[pair], readings[pair]
            pin = pair[0]
            src = ["J1.1", "J1.2"] if pair == upstream else ["U1.5", "U1.2"]
            source_v = vin if pair == upstream else vmin
            match([item["source"], record["source"]], [src, src], "POWER_SOURCE", pin)
            close(item["amps"], amps, "LOAD_CURRENT", pin)
            close(item["voltage_v"], source_v, "SOURCE_V", pin)
            drop = record["feed_mv"] + record["return_mv"]
            actual = source_v - drop * 0.001
            close(record["actual_v"], actual, "POWER_DROP", pin)
            close(record["drop_margin_mv"], source_v * 30 - drop, "DROP_MARGIN", pin)
            points[pin] = actual
            if pair != upstream:
                margins.extend([actual - 3.201, 3.399 - (vmax - drop * 0.001)])
        headroom = points["U1.1"] - vmax - 0.238
        close(case["dropout_margin_v"], headroom, "LDO_HEADROOM", index)
        close(case["rail_margin_v"], min(margins), "RAIL_MARGIN", index)
        feasible = (
            z["converged"]
            and 0 <= z["max_rise_k"] <= 30
            and all(t["drop_margin_mv"] >= 0 for t in readings.values())
            and 1.45 <= points["U1.1"] <= 5.5
            and headroom >= 0
            and min(margins) >= 0
            and load <= 0.5
        )
        require(not case["ok"] or (z["ok"] and feasible), "POWER_STATUS", index)
        # Report the energy represented by the deliberate high-power/low-voltage superposition.
        envelope = sum(heat.values()) + 0.08 * vmin - vin * (load + iq)
        result.append(
            dict(
                case=index,
                ambient_c=ambient,
                vin_v=vin,
                load_ma=load * 1e3,
                v_external_low=points["J1.3"],
                minimum_margin_v=min(margins),
                headroom_v=headroom,
                rise_k=z["max_rise_k"],
                regulator_mw=reg * 1e3,
                conditional_budget=feasible,
                heat_input_excess_mw=1e3 * envelope,
                thermal_balance_w=z["balance_w"],
            )
        )
    return dict(
        cases=result,
        scope="Recomputed limits and terminal algebra using reported feed/return and temperatures. Simultaneous upper heat and lower DC voltage are different envelopes. No independent field solve.",
    )


def board_review(obj, extra=None):
    design = obj["design"]
    solution = design.get("solution")
    out = carrier(obj, solution if solution is not None else extra)
    if extra is not None and solution is not None:
        out["supplementary"] = carrier(obj, extra)
    report = obj.get("review", {})
    if not isinstance(report, dict) or "candidate" not in report:
        return out
    candidate = report["candidate"]
    require(solution is not None, "MISSING_ORIGINAL", "access")
    match(report["board"], candidate["key"], "ACCESS_BOARD", "candidate")
    match(design["key"], candidate["base_key"], "ACCESS_BASE", "candidate")
    require(
        not any(report.get(k) or candidate.get(k) for k in ("qualified", "measured", "production")),
        "EVIDENCE",
        "access",
    )
    match(
        {k: v for k, v in candidate["board"].items() if k != "probes"},
        {k: v for k, v in solution["board"].items() if k != "probes"},
        "ACCESS_MUTATION",
        "non-probe board data",
    )
    access = carrier(obj, candidate)
    probes = dt.unique((c["net"], c) for c in candidate["contacts"])
    match(set(probes), {"VIN", "GND", "VCC"}, "PROBES", "power terminals")
    match(set(candidate["board"]["probes"]), set(probes), "PROBES", "layout")
    for t in candidate["routes"]:
        n = t["net"]
        if n in probes:
            c = probes[n]
            match(
                [c["contact"], c["copper_um"], c["opening_um"]],
                ["probe", 500, 560],
                "PROBE_PAD",
                n,
            )
            match(t["probe"], [c["at"], c["layer"]], "PROBE_POINT", n)
            require(
                any(layer == c["layer"] and on_trace(a, b, c["at"]) for a, b, layer in t["lines"]),
                "PROBE_TAP",
                n,
            )
        else:
            require(t.get("probe") is None, "UNEXPECTED_PROBE", n)
    info = report["assembly"]
    match(
        [info[k] for k in ("parts", "terminals", "nets", "nc")],
        [out[k] for k in ("parts", "terminals", "nets", "nc")],
        "ASSEMBLY",
        "totals",
    )
    out["access"] = {
        k: access[k]
        for k in [
            "clock_copper",
            "bypass",
            "all_hse_traces",
            "all_top_bypass",
            "centreline_networks",
            "all_centreline_paths",
            "missing",
        ]
    }
    out["access"]["contacts"] = probes
    if "power_cases" in design:
        out["power_matrix"] = power_matrix(design, candidate["key"])
        check_electrical(obj, out)
    return out


def check_electrical(obj, out):
    design = obj["design"]
    labels = design["electrical"]
    h = labels["hse"]
    match(
        [
            h[k]
            for k in (
                "mpn",
                "actual_drive_uw",
                "drive_limit_uw",
                "hz",
                "ta_c",
                "stray_assumed_pf",
            )
        ],
        [X1, None, 100, 8e6, [-40, 85], 10],
        "HSE_LIMITS",
        "reported",
    )
    for actual, value in zip(h["load_pf"], out["clock"]["cl_range_pf"], strict=True):
        close(actual, value, "LOAD_PF", "HSE")
    close(h["gm_ratio_corner"], out["clock"]["gain_ratio"], "GAIN", "HSE")
    close(h["frequency_fraction"], 105e-6, "CLOCK_DRIFT", "HSE")
    bus = labels["i2c"]
    match(
        [
            bus[k]
            for k in (
                "ccr",
                "duty",
                "hclk_hz",
                "pclk1_hz",
                "hz",
                "load_pf",
                "pull_ohm",
                "frequency_upper_exceeds_nominal",
            )
        ],
        [2, [16, 9], 40e6, 20e6, 400000, 120, 2200, True],
        "I2C_LIMITS",
        "reported",
    )
    for actual, value in zip(
        bus["first_year_sensitivity_hz"],
        out["clock_tree"]["stressed_scl_hz"],
        strict=True,
    ):
        close(actual, value, "TIMING", "I2C")
    for actual in [bus["rise_ns"], obj["rise_ns"]]:
        close(actual, out["i2c"]["rise_ns"], "RISE", "I2C")
    close(bus["sink_a_at_0v4"] * 1e3, out["i2c"]["sink_at_0v4_ma"], "IO_SINK", "I2C")
    match(labels["mcu"]["idd_max_40mhz_ma"], None, "IDD_ASSUMPTION", "40 MHz")
    match(
        labels["ldo"]["limits"],
        dt.verified(ROOT / "can485/parts.json")["parts"][LDO]["limits"],
        "RATING",
        "regulator",
    )
    close(
        obj["rise_k"],
        max(c["rise_k"] for c in out["power_matrix"]["cases"]),
        "BOARD_RISE",
        "thermal",
    )
    require(
        not obj.get("ok") or all(c["conditional_budget"] for c in out["power_matrix"]["cases"]),
        "POWER_STATUS",
        "aggregate",
    )


def old_review(doc, base):
    spec = input_contract(doc["spec"])
    require(
        not doc["production"] and not doc["measured"] and not doc["qualified"],
        "EVIDENCE",
        "legacy",
    )
    d = doc["design"]
    match(d["sha256"], base["source_sha256"], "SOURCE_DIGEST", "legacy")
    demand = dict(
        bits=32,
        sram_kib=16,
        flash_kib=64,
        uart=2,
        bus_hz=400000,
        bus_pf=120,
        clock_hz=8000000,
        external_ma=80,
        supply_v=5,
        input_tolerance=0.05,
        output_tolerance=0.03,
        rail_v=3.3,
    )
    match(d["intent"]["mcu"], F103, "MCU", "legacy")
    for k in ["board", "core_ma", "ambient_c", "max_rise_c", "max_drop_fraction"]:
        demand[k] = spec[k]
    for block in (d["intent"], doc["interpretation"]["carrier"]):
        match({k: block[k] for k in demand}, demand, "INTERPRETATION", "carrier")
        require(
            math.isclose(block["rise_ns"], 300, abs_tol=1e-9, rel_tol=0),
            "RISE_LIMIT",
            "carrier",
        )
    match(d["external"], ["J1.3", "J1.4"], "LOAD", "J1")
    p = d["pull"]
    match(
        [p[k] for k in ("ohm", "mpn", "bus_pf", "bus_hz")],
        [2200, PULL, 120, 400000],
        "PULL",
        "I2C",
    )
    nominal = math.log(7 / 3) * 2200 * 1.01 * 120e-3
    require(abs(p["rise_ns_at_max_r"] - nominal) < 1e-8, "RISE", "initial tolerance")
    ldo = d["power"]
    load = 0.08 + 0.010 + 3.3495 / 0.99 * (2 / 2200 + 1 / 1800)
    require(abs(ldo["load_a"] - load) < 1e-10, "LOAD", "historical")
    corners = []
    for end in ldo["endpoints"]:
        req = end["request"]
        vin, vout = req["rails"]
        match(
            [vin["source"], vin["return"], vout["source"], vout["return"]],
            ["J1.1", "J1.2", "U1.OUT", "U1.GND"],
            "SUPPLY",
            "loops",
        )
        match(
            [vin["volts"], end["external_a"], req["ambient_c"]],
            [end["vin_v"], 0.08, end["ambient_c"]],
            "OPERATING_POINT",
            "legacy",
        )
        loads = dt.unique((v["pin"], v) for v in vout["loads"])
        match(
            [loads["J1.3"]["amps"], loads["J1.3"]["return"]],
            [0.08, "J1.4"],
            "LOAD",
            "return",
        )
        require(
            abs(sum(v["amps"] for v in loads.values()) - load) < 1e-10,
            "BALANCE",
            "currents",
        )
        require(
            abs(vout["volts"] - 3.2505) < 1e-10
            and abs(end["vcc_lower_v"] - (vout["volts"] - end["drop_v"])) < 1e-9,
            "BUDGET",
            "legacy",
        )
        require(
            abs(end["rise_k"] - (end["metrics"]["max_c"] - end["ambient_c"])) < 1e-8,
            "THERMAL",
            "reported",
        )
        corners.append(
            {
                k: end[k]
                for k in [
                    "vin_v",
                    "ambient_c",
                    "external_a",
                    "rise_k",
                    "drop_v",
                    "vcc_lower_v",
                ]
            }
        )
    match(
        sorted((v["vin_v"], v["ambient_c"]) for v in corners),
        [(4.75, 0), (5.25, 45)],
        "CORNERS",
        "legacy",
    )
    return dict(
        corners=corners,
        reported_load_ma=load * 1000,
        reported_initial_tolerance_ns=nominal,
        scope="Original two reported operating points checked for consistency only. Current distributed equally across five MCU supply pins is an assumption.",
    )


PDF = {
    "k16.pdf": "62d103a5aad2c7f52f341a096091f6a3cc9f4eb73d42c90bbaac070e8fa2222c",
    "abm7.pdf": "315f0b06ceae950f16f99ab592bcb3e478438db5ed367571fbcb0be836f4fcd3",
    "tsw.pdf": "115701bee0bd68d26296129786af5628ca4282e51f01359586e38cc97bfde3cc",
    "tsw_full.pdf": "047ecedcc921fb0aed7127f08b9ba0fc1200d92d33fb7ded1b311d0ed8f42063",
    "apt.pdf": "492bea88374496479b995665c08871af3445e1ae3fd51d09cecc0ad5853a4130",
    "b3u.pdf": "271b3d35eb58fac7449cb36bbe6a78b36439baa29281e74da83bede2b7ba8b01",
    "kemet.pdf": "02d179914aeb9585eb2229ba8e18ef9d6b01c77c056de2af295d6950a2a5cc0d",
}


def mutate(card, obj, legacy, base):
    errors = {}

    def expect(name, expected, func, subject, modify):
        item = deepcopy(subject)
        modify(item)
        try:
            func(item)
        except dt.AuditError as e:
            match(e.code, expected, "WRONG_DIAGNOSTIC", name)
            errors[name] = e.code
        else:
            raise dt.AuditError("UNDETECTED", name)

    for name, code, path, bad in [
        ("mirror", "FRAME", ["axes"], "top_view_x_right_y_down"),
        ("swap bypass", "ALTERNATIVES", ["interfaces", "alternatives", A0], T1),
        (
            "old regulator",
            "REVISION",
            ["interfaces", "package_revisions", LDO],
            "default",
        ),
        ("no plating", "PTH", ["interfaces", "pth_um", 2], 0),
        (
            "unknown IDD invented",
            "MODEL",
            ["interfaces", "mcu", "idd_max_40mhz_ma"],
            10,
        ),
        (
            "wrong clock order",
            "HSE",
            ["parts", X1, "parameters", "frequency_hz"],
            12000000,
        ),
        ("derating lost", "HSE_LIMITS", ["parts", X1, "limits", "drive_max_uw"], 1000),
        ("displaced pad", "LAND", ["parts", K1, "pads_um", 0, 0], -1025),
        ("wrong tolerance", "MLCC", ["parts", K1, "parameters", "tolerance_pct"], 1),
        ("overwritten source", "SOURCE", ["parts", X1, "source_sha256"], "f" * 64),
    ]:
        expect(name, code, validate_book, card, lambda j: replace(j, path, bad))
    if legacy is not None:
        for name, code, path, bad in [
            ("hidden current", "LOAD", ["power", "load_a"], 0.05),
            ("smaller bus", "INTERPRETATION", ["intent", "bus_pf"], 20),
            ("fake thermal margin", "THERMAL", ["power", "endpoints", 1, "rise_k"], 5),
            (
                "wrong power return",
                "LOAD",
                ["power", "endpoints", 0, "request", "rails", 1, "loads", 5, "return"],
                "J1.2",
            ),
            (
                "lost cold point",
                "CORNERS",
                ["power", "endpoints"],
                legacy["design"]["power"]["endpoints"][1:],
            ),
        ]:
            expect(
                name,
                code,
                lambda x: old_review(x, base),
                legacy,
                lambda j: replace(j["design"], path, bad),
            )
    if obj is not None:

        def part(o, ref):
            return next(t for t in o["design"]["request"]["board"]["parts"] if t["id"] == ref)

        for name, code, ref, path, bad in [
            (
                "controller reflected",
                "PAD_LOCATION",
                "U2",
                ["package", "sites", 0, 3, 1],
                -2750,
            ),
            (
                "clock package",
                "COPPER",
                "Y1",
                ["package", "lands", "2", "size", 0],
                1800,
            ),
            (
                "swapped contacts",
                "PAD_LOCATION",
                "S1",
                ["package", "sites", 0, 3, 0],
                -1700,
            ),
            ("incorrect envelope", "ENVELOPE", "S2", ["package", "height"], 1000),
            ("reversed reset", "BIND", "J2", ["bind", "5"], "VCC"),
            ("bridge ground", "BIND", "U2", ["bind", "8"], "VCC"),
            ("missing load", "HEADER_PIN", "J1", ["package", "sites", 2, 2], "passive"),
            ("regulator EN", "LDO_PIN", "U1", ["package", "sites", 2, 2], "source"),
            ("silicon NC routed", "BIND", "U1", ["bind", "4"], "GND"),
            (
                "header paste",
                "STENCIL",
                "J3",
                ["package", "lands", "1", "paste"],
                [1800, 1800],
            ),
            ("wrong drill", "DRILL", "J4", ["package", "lands", "1", "pth_um", 1], 940),
            (
                "no solder mask",
                "MASK",
                "U1",
                ["package", "lands", "1", "mask", 0],
                1100,
            ),
            ("false material", "BOARD_BOM", "C1", ["mpn"], T0),
        ]:
            expect(name, code, carrier, obj, lambda x: replace(part(x, ref), path, bad))
        for name, code, path, bad in [
            ("relabel clock", "BOM", ["design", "schematic", "bom", "Y1"], X0),
            ("ambient narrowed", "SOURCE", ["source", "ambient_c"], [25, 25]),
            ("withdrawn edge rule", "EDGE", ["design", "request", "board", "rules", "edge_um"], 300),
            ("undefined startup pin", "STRAP", ["design", "roles", "U2.20"], "gpio"),
            ("release asserted", "EVIDENCE", ["qualified"], True),
            (
                "hidden NC",
                "SCHEMATIC",
                ["design", "schematic", "nc"],
                obj["design"]["schematic"]["nc"][1:],
            ),
            ("wrong AF", "AFIO", ["design", "mux", "selected", 0, "firmware"], "wrong"),
            (
                "dropped bypass",
                "BYPASS_MAP",
                ["design", "bypass"],
                obj["design"]["bypass"][1:],
            ),
            ("relaxed clearance", "FAB", ["design", "request", "board", "gap"], 100),
            (
                "return plane",
                "PLANES",
                ["design", "request", "board", "planes", "2"],
                "VCC",
            ),
        ]:
            expect(name, code, carrier, obj, lambda x: replace(x, path, bad))
        for name, code, a, b in [
            ("LED polarity", "SCHEMATIC", "D1.1", "D1.2"),
            ("strap crossed", "SCHEMATIC", "S2.1", "S2.2"),
            ("HSE swapped", "SCHEMATIC", "U2.5", "U2.6"),
            ("SWD crossed", "SCHEMATIC", "U2.34", "U2.37"),
            ("USART direction", "SCHEMATIC", "J4.3", "J4.4"),
            ("load reversed", "SCHEMATIC", "J1.3", "J1.4"),
        ]:

            def swap(j):
                for pins in j["design"]["schematic"]["nets"].values():
                    pins[:] = [{a: b, b: a}.get(x, x) for x in pins]

            expect(name, code, carrier, obj, swap)
        for name, a, b in [
            ("USART crossed", "UART1_TX", "UART1_RX"),
            ("SCL SDA", "I2C1_SCL", "I2C1_SDA"),
        ]:

            def swap_device(j):
                nets = j["design"]["schematic"]["nets"]
                i, k = [
                    next(idx for idx, x in enumerate(nets[n]) if x.startswith("U2.")) for n in (a, b)
                ]
                nets[a][i], nets[b][k] = nets[b][k], nets[a][i]

            expect(name, "AF_PAIR", carrier, obj, swap_device)

        def force(j):
            pin = next(x for x in j["design"]["schematic"]["nets"]["I2C1_SCL"] if x.startswith("U2."))
            j["design"]["roles"][pin] = "output"

        expect("push pull", "OPEN_DRAIN", carrier, obj, force)
    if obj and "solution" in obj["design"]:

        def routed_fault(o, net):
            return next(t for t in o["design"]["solution"]["routes"] if t["net"] == net)

        expect(
            "missing SDA",
            "OPEN_COPPER",
            board_review,
            obj,
            lambda o: routed_fault(o, "I2C1_SDA").update(lines=[]),
        )
        expect(
            "missing oscillator",
            "OSCILLATOR",
            board_review,
            obj,
            lambda o: routed_fault(o, "OSCIN").update(lines=[]),
        )
        expect(
            "missing bypass",
            "DECOUPLING",
            board_review,
            obj,
            lambda o: routed_fault(o, "VCC").update(lines=[]),
        )
        expect(
            "thin VCC",
            "POWER_WIDTH",
            board_review,
            obj,
            lambda o: o["design"]["solution"]["board"]["rules"]["width_um"].update(VCC=150),
        )
        expect(
            "omitted supply",
            "POWER_PINS",
            board_review,
            obj,
            lambda o: o["design"]["solution"]["board"]["rules"]["power"]["paths"][0]["terminals"].pop(),
        )
        if "candidate" in obj.get("review", {}):
            expect(
                "access rebind",
                "ACCESS_BASE",
                board_review,
                obj,
                lambda o: o["review"]["candidate"].update(base_key="bad"),
            )
            expect(
                "access tiny copper",
                "PROBE_PAD",
                board_review,
                obj,
                lambda o: o["review"]["candidate"]["contacts"][0].update(copper_um=100),
            )
            expect(
                "probe offset",
                "PROBE_POINT",
                board_review,
                obj,
                lambda o: o["review"]["candidate"]["contacts"][0].update(at=[0, 0]),
            )
    if obj and "power_cases" in obj["design"]:
        for name, code, path, value in [
            (
                "imaginary drive",
                "HSE_LIMITS",
                ["electrical", "hse", "actual_drive_uw"],
                10,
            ),
            ("overstated gain", "GAIN", ["electrical", "hse", "gm_ratio_corner"], 55),
            (
                "unreported overclock",
                "I2C_LIMITS",
                ["electrical", "i2c", "frequency_upper_exceeds_nominal"],
                False,
            ),
            (
                "assumed run current",
                "IDD_ASSUMPTION",
                ["electrical", "mcu", "idd_max_40mhz_ma"],
                10,
            ),
            ("underestimated rise", "RISE", ["electrical", "i2c", "rise_ns"], 100),
            (
                "hot load reduced",
                "LOAD_CURRENT",
                ["power_cases", 1, "conditions", "loads", 6, "amps"],
                0.02,
            ),
            (
                "ground path deleted",
                "POWER_PINS",
                ["power_cases", 1, "conditions", "loads", 6, "sink", 1],
                "J1.2",
            ),
            (
                "cold board heat",
                "HEAT",
                ["power_cases", 0, "conditions", "watts", "U1.1"],
                0,
            ),
            (
                "false temperature",
                "POWER_HOTSPOT",
                ["power_cases", 1, "result", "max_rise_k"],
                2,
            ),
            (
                "false rail voltage",
                "POWER_DROP",
                ["power_cases", 2, "result", "terminals", 6, "actual_v"],
                3.3,
            ),
            (
                "false rail margin",
                "RAIL_MARGIN",
                ["power_cases", 2, "rail_margin_v"],
                0.08,
            ),
            (
                "stale model",
                "POWER_BOARD",
                ["power_cases", 0, "result", "board"],
                "old",
            ),
        ]:
            expect(
                name,
                code,
                board_review,
                obj,
                lambda j: replace(j["design"], path, value),
            )
    for r, c in [(470, 120), (4700, 120), (2200, 160)]:
        require(not bus_check(r, c)["passed"], "RC_FAULT", str((r, c)))
        errors[f"{r}ohm_{c}pF"] = "RC_FAULT"
    require(not oscillator(False, 4.5)["cl_nominal_match"], "CL_FAULT", "stray unchanged")
    errors["unchanged 4.5pF assumption"] = "CL_FAULT"
    return errors


def replace(obj, path, value):
    for step in path[:-1]:
        obj = obj[step]
    obj[path[-1]] = value


def stress_files(folder, obj):
    candidate = obj["review"]["candidate"]
    reference = obj["design"]["recommended_conditions"]
    cases = [
        (10, 500, 1, "slices"),
        (10, 250, 2, "slices"),
        (10, 500, 4, "point"),
        (36.1, 500, 4, "slices"),
        (50, 500, 4, "slices"),
    ]
    out = []
    for i, (ma, h, r, model) in enumerate(cases):
        path = folder / f"stress-{i}.json"
        request = dt.read(path.with_suffix(".source.json"))
        q = request["conditions"]
        for name in ("board", "routes"):
            match(request[name], candidate[name], "STRESS_BOARD", name)
        match(
            [
                q[k]
                for k in (
                    "ambient_c",
                    "pitch_um",
                    "plane_refinement",
                    "heat_model",
                    "h_w_m2k",
                    "max_rise_c",
                    "max_drop_fraction",
                )
            ],
            [45, h, r, model, 10, 30, 0.03],
            "STRESS_SETTING",
            i,
        )
        downstream = 0
        for a, b in zip(q["loads"], reference["loads"], strict=True):
            match(
                [a["source"], a["sink"], a["voltage_v"]],
                [b["source"], b["sink"], b["voltage_v"]],
                "STRESS_PORT",
                i,
            )
            port = a["sink"][0]
            if port == "U1.1":
                continue
            expected = ma / 5000 if port.startswith("U2.") else b["amps"]
            close(a["amps"], expected, "STRESS_LOAD", port)
            downstream += expected
        close(q["loads"][0]["amps"], downstream + 40e-6, "STRESS_SUPPLY", i)
        match(set(q["watts"]), set(reference["watts"]), "STRESS_HEAT", i)
        for pin, watts in q["watts"].items():
            expected = reference["watts"][pin]
            if pin.startswith("U2."):
                expected = ma * 3.3495 / 5000
            if pin.startswith("U1."):
                expected = ((5.25 - 3.2505) * downstream + 5.25 * 40e-6) / 3
            close(watts, expected, "STRESS_HEAT", pin)
        result = dt.read(path)
        match(result["board"], candidate["key"], "STRESS_BOARD", i)
        match(
            [
                # src/hdi/physics/rail.rs omits the historical point-model field.
                result.get(k, "point") if k == "heat_model" else result[k]
                for k in (
                    "pitch_um",
                    "heat_model",
                    "converged",
                    "measured",
                    "qualified",
                )
            ],
            [h, model, True, False, False],
            "STRESS_MODEL",
            i,
        )
        rise = result["hotspot"][2] - 45
        close(result["max_rise_k"], rise, "STRESS_HOTSPOT", i)
        close(result["thermal_margin_k"], 30 - rise, "STRESS_MARGIN", i)
        require(not result["ok"] or rise <= 30, "STRESS_STATUS", i)
        out.append(
            dict(
                core_ma=ma,
                pitch_um=h,
                plane_refinement=r,
                model=model,
                rise_k=rise,
                thermal_margin_k=30 - rise,
                reported_ok=result["ok"],
                sha256=dt.digest(path),
            )
        )
    return out


def readback(path, obj):
    import cam_022

    review = obj["review"]
    match(
        dt.digest(path / "manifest.json"),
        review["artifact"]["manifest_sha256"],
        "CAM_MANIFEST",
        "exact release bytes",
    )
    c = review["candidate"]
    return cam_022.verify(path, c["board"], c["routes"])


def edge_faults(path, candidate):
    """Keep the input files and their manifest intact. Lie only about the source rule."""
    import cam_022

    match(candidate["board"]["rules"]["edge_um"], 400, "EDGE", "CAM fault setup")
    rejected = {}
    for mode in ("reported 300 um", "absent edge rule"):
        board = deepcopy(candidate["board"])
        if mode == "reported 300 um":
            board["rules"]["edge_um"] = 300
        else:
            del board["rules"]["edge_um"]
        try:
            cam_022.verify(path, board, candidate["routes"])
        except ValueError as e:
            match(str(e), "artwork 2", "WRONG_DIAGNOSTIC", mode)
            rejected[mode] = str(e)
        else:
            raise dt.AuditError("UNDETECTED", mode)
    return rejected


def script():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--book", type=Path, default=ROOT / "mcu_carrier" / "parts.json")
    ap.add_argument("--baseline", type=Path, default=Path("output/v0.31.0/mcu"))
    ap.add_argument("--legacy-review", type=Path, help="mcu_brief review of original baseline")
    ap.add_argument("--logic", type=Path, help="mcu_carrier result including source/design/request")
    ap.add_argument("--solution", type=Path, help="HDI board/routes object, optional")
    ap.add_argument("--pdf", type=Path, help="Optional local manufacturer document directory")
    ap.add_argument("--mutate", action="store_true")
    ap.add_argument("--cam", type=Path, help="Independent CAM readback of the post-probe candidate")
    ap.add_argument(
        "--stress-dir",
        type=Path,
        help="Optional carrier sensitivity requests and reports",
    )
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if (args.solution or args.cam or args.stress_dir) and not args.logic:
        ap.error("board checks require --logic")
    try:
        if args.pdf:
            for name, checksum in PDF.items():
                match(dt.digest(args.pdf / name), checksum, "PDF", name)
        card = dt.verified(args.book)
        validate_book(card)
        base = baseline(args.baseline)
        legacy = dt.read(args.legacy_review) if args.legacy_review else None
        obj = dt.read(args.logic) if args.logic else None
        solution = dt.read(args.solution) if args.solution else None
        out = dict(
            schema="McuEvidence/1",
            scope="Offline F103 interface checks. No fabrication or full board release.",
            qualified=False,
            measured=False,
            prototype=False,
            acceptance="unknown",
            library_sha256=dt.digest(args.book),
            inputs={
                name: dt.digest(path)
                for name, path in [
                    ("logic", args.logic),
                    ("solution", args.solution),
                    ("legacy_review", args.legacy_review),
                ]
                if path
            },
            documents="matched" if args.pdf else "not_supplied",
            baseline=base,
            unknown=[
                "clock startup, pulling, loaded oscillation and drive",
                "capacitance at bias and after ageing",
                "TLV755 operating line and load accuracy, operating ground current",
                "local component temperatures and actual 40 MHz dynamic current",
                "NRST capacitor discharge and low-current contact reliability",
                "LED brightness at operating current",
                "firmware pin settings, clocks and interface edges",
                "connector fit and THT process",
                "R50 stencil approximation, production readiness and procurement",
            ],
        )
        if legacy:
            out["legacy_report"] = old_review(legacy, base)
        if obj:
            out["carrier"] = board_review(obj, solution)
            if "baseline_sha256" in obj:
                match(
                    obj["baseline_sha256"],
                    base["source_sha256"],
                    "SOURCE_DIGEST",
                    "carrier",
                )
            if args.cam:
                out["cam"] = readback(args.cam, obj)
            if args.stress_dir:
                out["sensitivity"] = stress_files(args.stress_dir, obj)
        if args.mutate:
            out["faults"] = mutate(card, obj, legacy, base)
            if args.cam:
                out["faults"].update(edge_faults(args.cam, obj["review"]["candidate"]))
        data = out.get("carrier", base)
        if args.out:
            dt.save(args.out, out)
        print(
            json.dumps(
                dict(
                    audit="consistent",
                    stage=data.get("board_stage", "baseline"),
                    terminals=data["terminals"],
                    changed=data["changed_refs"],
                    clock=data.get("all_hse_traces"),
                    bypass=data.get("all_top_bypass"),
                    missing=data.get("missing"),
                    bus_ns=data["i2c"]["rise_ns"],
                    probe_count=len(data.get("access", {}).get("contacts", {})),
                    power_points=len(data.get("power_matrix", {}).get("cases", [])),
                    sensitivity_failures=[
                        i for i, c in enumerate(out.get("sensitivity", [])) if not c["reported_ok"]
                    ],
                    cam=out.get("cam", {}).get("status"),
                    faults=len(out.get("faults", {})),
                    qualified=False,
                    acceptance="unknown",
                ),
                ensure_ascii=False,
            )
        )
    except (dt.AuditError, KeyError, ValueError, TypeError, OSError, IndexError) as e:
        print(
            json.dumps(
                dict(
                    audit="rejected",
                    code=getattr(e, "code", "FORMAT"),
                    error=str(e),
                    qualified=False,
                ),
                ensure_ascii=False,
            )
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(script())
