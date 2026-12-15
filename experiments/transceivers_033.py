"""Independent pin, package and electrical screening for the dual transceiver carrier."""

import argparse
import hashlib
import heapq
import itertools
import json
import math
import subprocess
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from common_024 import enc, save, sha
from usb_parts_032 import (
    connected,
    contact_gap,
    finite_number,
    preview,
    rejects,
    require,
    rotate,
    unique_map,
)

BOOK = Path("library/can485/parts.json")
HDI = Path("library/hdi/parts23.json")
CAN, RS, LDO = "TCAN332DR", "SN65HVD75DR", "TLV75533PDBVR"
TWO, THREE, FOUR = [f"TSM-10{i}-01-L-SV" for i in range(2, 5)]
SHUNT = "SNT-100-BK-G"
BIAS, TERM = "CRCW08054K70FKEA", "TNPW1206120RBEEA"
SMALL, BULK = "C0805C104K5RACTU", "C2012X7R1E475K125AB"


def parse(data):
    return json.loads(data, object_pairs_hook=unique_map, parse_constant=finite_number)


def checked(path):
    require(path.with_suffix(".sha256").read_text().strip() == sha(path), str(path))
    return parse(path.read_bytes())


def verify_parts(book, native=False):
    parts, apps = book["parts"], book["interfaces"]
    require(
        book["schema"] == "Can485Parts/1"
        and book["units"] == "um"
        and book["axes"] == "top_view_x_right_y_up",
        "schema or orientation",
    )
    for pn, p in parts.items():
        require(
            p["origin"] == "center"
            and not p["npth_um"]
            and p["source"].startswith("https://")
            and p["locator"]
            and p["scope"],
            pn,
        )
        n = len(p["pads_um"])
        require(
            len(p["functions"]) == len(p["roles"]) == n
            and p["pins"] == [str(i) for i in range(1, n + 1)],
            "terminal count",
        )
        if native:
            preview(p)
        require(
            min(contact_gap(a, b) for a, b in itertools.combinations(p["pads_um"], 2))
            >= 150,
            "copper gap",
        )
    for name, number in [(TWO, 2), (THREE, 3), (FOUR, 4)]:
        h = parts[name]
        xs = range((number - 1) * 1270, -number * 1270, -2540)
        require(
            h["pads_um"]
            == [[x, (1 if i % 2 else -1) * 1460, 1270, 3430] for i, x in enumerate(xs)],
            "SV alternation or pitch",
        )
        require(
            h["roles"] == ["passive"] * number and h["parameters"]["pitch_um"] == 2540,
            "header",
        )
    cap = book["accessories"][SHUNT]
    require(
        cap["mates"] == TWO
        and cap["pitch_um"] == 2540
        and cap["post_square_um"] == 640
        and cap["min_insertion_um"] <= parts[TWO]["parameters"]["post_height_um"],
        "shunt mating dimensions",
    )
    require(
        cap["contact_resistance_max_ohm"] is None
        and cap["qualified_current_a"] is None,
        "unsupported contact claim",
    )
    soic = [[-2700, 1905 - i * 1270, 1550, 600] for i in range(4)]
    soic += [[2700, -1905 + i * 1270, 1550, 600] for i in range(4)]
    dbv = [
        [-1300, 950, 1100, 600],
        [-1300, 0, 1100, 600],
        [-1300, -950, 1100, 600],
        [1300, -950, 1100, 600],
        [1300, 950, 1100, 600],
    ]
    for pn, pins, pads in [
        (CAN, "TXD GND VCC RXD NC CANL CANH NC", soic),
        (RS, "R RE_N DE D GND A B VCC", soic),
        (LDO, "IN GND EN NC OUT", dbv),
    ]:
        p = parts[pn]
        require(
            p["functions"] == pins.split() and p["pads_um"] == pads, pn + " pin/land"
        )
        require(0 < p["mask_clearance_um"] <= p["mask_clearance_max_um"] == 70, "NSMD")
    for k, pn, functions in [
        ("can", CAN, "txd gnd vcc rxd nc negative positive nc"),
        ("rs485", RS, "rxd re_n de txd gnd positive negative vcc"),
        ("power", LDO, "input ground enable nc output"),
    ]:
        assignment = {
            key: i for i, key in enumerate(functions.split(), 1) if key != "nc"
        }
        nc = [i for i, key in enumerate(functions.split(), 1) if key == "nc"]
        if nc:
            assignment["mandatory_nc"] = nc
        require(apps[k]["pin_map"] == assignment, pn + " terminal contract")
    for k, pn, speed, icc in [("can", CAN, 1000000, 60), ("rs485", RS, 20000000, None)]:
        q = apps[k]
        require(
            q["mpn"] == pn
            and q["bypass_mpn"] == SMALL
            and q["bias_mpn"] == BIAS
            and q["bias_ohm"] == 4700
            and q["bypass_nf"] == 100,
            "transceiver or bias selection",
        )
        for field, value in [
            ("voltage_v", [3, 3.6]),
            ("max_bps", speed),
            ("v_ih_min_v", 2),
            ("v_il_max_v", 0.8),
            ("i_cc_max_ma", icc),
        ]:
            require(parts[pn]["limits"][field] == q[field] == value, pn + " " + field)
    require(
        apps["rs485"]["input_leakage_abs_ua"]
        == parts[RS]["limits"]["input_leakage_abs_ua"]
        == 2
        and apps["rs485"]["enable_bias_ohm"] is None,
        "direction current",
    )
    power = apps["power"]
    require(
        power["ldo"] == LDO
        and power["bypass_mpn"] == BULK
        and power["bypass_uf"] == 4.7
        and power["output_v"] == parts[LDO]["parameters"]["output_v"] == 3.3,
        "regulator selection",
    )
    for field, value in [
        ("input_v", [1.45, 5.5]),
        ("output_tolerance", 0.015),
        ("dropout_max_v", 0.238),
        ("rated_ma", 500),
    ]:
        require(
            power[field] == parts[LDO]["limits"][field] == value, "regulator " + field
        )
    for pn, value, tol, rating, gap, w, h in [
        (BIAS, 4700, 1, 150, 1000, 950, 1450),
        (TERM, 120, 0.1, 200, 1750, 1150, 1800),
        (SMALL, 1e-7, 10, 50, 900, 1150, 1450),
        (BULK, 4.7e-6, 10, 25, 1100, 900, 1200),
    ]:
        part = parts[pn]
        param = part["parameters"]
        require(
            param["c_f" if value < 1 else "r_ohm"] == value
            and param["tolerance_pct"] == tol
            and part["limits"]["rated_v"] == rating,
            pn + " rating",
        )
        require(
            part["pads_um"] == [[x * (gap + w) // 2, 0, w, h] for x in [-1, 1]],
            pn + " pads",
        )
    require(
        parts[BIAS]["parameters"]["tcr_ppm_per_k"] == 100
        and parts[BIAS]["limits"]["rated_w_70c"] == 0.125,
        "pull rating",
    )
    term = apps["termination"]
    require(
        (term["resistor"], term["jumper"], term["accessory"]) == (TERM, TWO, SHUNT),
        "terminal hardware",
    )
    require(
        term["tcr_ppm_per_k"] == parts[TERM]["parameters"]["tcr_ppm_per_k"] == 25
        and term["rated_w_70c"] == parts[TERM]["limits"]["rated_w_70c"] == 0.52,
        "termination rating",
    )
    require(
        all(
            term[f] == parts[TERM]["parameters"][f] for f in ["r_ohm", "tolerance_pct"]
        ),
        "termination value",
    )


def range_ohm(part, delta):
    p = part["parameters"]
    return [
        p["r_ohm"]
        * (1 + s * p["tolerance_pct"] / 100)
        * (1 + s * p["tcr_ppm_per_k"] * 1e-6 * delta)
        for s in (-1, 1)
    ]


def electrical(
    book,
    vin=(4.75, 5.25),
    target=1_000_000,
    dir_external_ua=0,
    series=(None, None),
    assumed_retention=0.5,
):
    p = book["parts"]
    can, rs, ldo = [p[name]["limits"] for name in (CAN, RS, LDO)]
    require(0 < target <= min(can["max_bps"], rs["max_bps"]), "line rate")
    require(
        0 <= dir_external_ua < math.inf and 0 < assumed_retention <= 1,
        "external assumptions",
    )
    rail = p[LDO]["parameters"]["output_v"]
    # Nominal DC port loss budget reserved separately on each supply.
    vlo = rail * (1 - ldo["output_tolerance"]) - rail * 0.03
    vhi = rail * (1 + ldo["output_tolerance"])
    vin_min = vin[0] - 5 * 0.03
    require(
        ldo["input_v"][0] <= vin_min <= vin[0] <= vin[1] <= ldo["input_v"][1],
        "input range",
    )
    margin = vin_min - vhi - ldo["dropout_max_v"]
    require(margin > 0, "dropout")
    for device in (can, rs):
        require(
            device["voltage_v"][0] <= vlo <= vhi <= device["voltage_v"][1], "logic rail"
        )
    c = p[BULK]["parameters"]
    nominal = c["c_f"] * 1e6
    c_est = nominal * (1 - c["tolerance_pct"] / 100) * assumed_retention
    require(
        c_est >= max(ldo["c_in_min_uf"], ldo["c_out_uf"][0])
        and nominal * (1 + c["tolerance_pct"] / 100) <= ldo["c_out_uf"][1],
        "assumed capacitance",
    )
    # 0..75 C screen, intentionally bound any temperature difference in this interval.
    rlo, rhi = range_ohm(p[BIAS], 75)
    require(
        1000 <= rlo <= rhi <= 10000 and 3.6**2 / rlo < p[BIAS]["limits"]["rated_w_70c"],
        "bias range",
    )
    leakage = 2 * rs["input_leakage_abs_ua"]
    direction = (leakage + dir_external_ua) * 1e-6 * rhi
    require(direction < rs["v_il_max_v"], "receiver not selected")
    lo, hi = range_ohm(p[TERM], 75)
    allowed = 120 * 1.01 - hi
    require(lo >= 120 * 0.99 and allowed >= 0, "termination resistor")
    require(
        len(series) == 2 and all(v is None or 0 <= v <= allowed for v in series),
        "contact and trace budget",
    )
    power = 3.6**2 / lo
    require(
        power <= p[TERM]["limits"]["rated_w_70c"], "termination power at local voltage"
    )
    states = []
    for a, b in itertools.product((False, True), repeat=2):
        states.append(
            dict(
                can_shunt=a,
                rs485_shunt=b,
                accessories=int(a) + int(b),
                local_resistor_ohm=[[lo, hi] if on else None for on in (a, b)],
                local_path_upper_ohm=[
                    hi + r if on and r is not None else None
                    for on, r in zip([a, b], series)
                ],
            )
        )
    return dict(
        requested_bps=target,
        rejected_legacy=dict(
            mpn="SN65HVD72DR",
            max_bps=250000,
            source=p[RS]["source"] + "#page=5",
            below_requested=target > 250000,
        ),
        input_v=vin,
        logic_supply_screen_v=[vlo, vhi],
        ldo_headroom_v=margin,
        capacitor_retention=assumed_retention,
        estimated_bulk_min_uf=c_est,
        receiver_default=dict(
            dir_pull_ohm=[rlo, rhi],
            external_positive_leakage_ua=dir_external_ua,
            dir_high_bound_v=direction,
            dir_external_limit_ua=rs["v_il_max_v"] / rhi * 1e6 - leakage,
            dir_vil_max_v=rs["v_il_max_v"],
            dir_high_drive_ma_at_3v6=3600 / rlo + leakage * 0.001,
        ),
        logic=dict(
            can_rx_voh_min_v=can["voh_min_vcc_fraction"] * vlo,
            can_test_ma=can["output_test_ma"],
            rs_rx_voh_min_v=rs["voh_min_v"],
            rs_test_ma=rs["output_test_ma"],
            rx_vol_max_v=max(rs["vol_max_v"], can["vol_max_v"]),
            controller_must_source_v_at_least=max(rs["v_ih_min_v"], can["v_ih_min_v"]),
            controller_must_sink_v_at_most=min(rs["v_il_max_v"], can["v_il_max_v"]),
        ),
        temperature_delta_screen_k=75,
        resistor_w_at_3v6=power,
        series_budget_ohm=allowed,
        declared_series_ohm=series,
        states=states,
        guaranteed_current_max_ma=None,
        qualified=False,
        scope="Conditional DC screen. Valid rail, controller high impedance at reset, common ground. Unknown loaded current, active peer drive, actual MLCC retention, shunt/trace resistance, timings, faults and thermal conditions.",
    )


def topology(q, book):
    pin = connected(q, book)
    bom = q["bom"]

    def wire(ref, n):
        return pin[f"{ref}.{n}"]

    def row(ref):
        return tuple(
            wire(ref, i + 1) for i in range(len(book["parts"][bom[ref]]["pins"]))
        )

    def one(pn, sequence=None):
        ids = [
            r
            for r, x in bom.items()
            if x == pn and (sequence is None or row(r) == sequence)
        ]
        require(len(ids) == 1, f"nonunique or incorrect {pn} {sequence}")
        return ids[0]

    u, v, p = map(one, (CAN, RS, LDO))
    tx, g, logic, rx, n1, low, high, n2 = row(u)
    receive, direction, enable, send, gnd, a, b, supply = row(v)
    vin, ground, on, n3, out = row(p)
    require(n1 is n2 is n3 is None, "connected NC")
    require(
        g == gnd == ground and logic == supply == out and vin == on, "power or enable"
    )
    require(direction == enable, "split DIR")
    base = [tx, g, logic, rx, low, high, receive, direction, send, a, b, vin]
    require(None not in base and len(set(base)) == len(base), "shorted or absent net")
    j_in = one(TWO, (vin, g))
    j_test = one(TWO, (logic, g))
    j_c, j_r = one(THREE, (high, low, g)), one(THREE, (a, b, g))
    c_port, r_port = one(THREE, (g, tx, rx)), one(FOUR, (g, send, receive, direction))
    roles = {
        j_in: ["source", "source"],
        c_port: ["passive", "output", "input"],
        r_port: ["passive", "output", "input", "output"],
    }
    used = {u, v, p, j_in, j_test, j_c, j_r, c_port, r_port}
    branches = []
    for name, positive, negative, header in [
        ("can", high, low, j_c),
        ("rs485", a, b, j_r),
    ]:
        candidates = [
            r for r, mpn in bom.items() if mpn == TERM and wire(r, 1) == positive
        ]
        require(len(candidates) == 1, name + " resistor")
        res = candidates[0]
        mid = wire(res, 2)
        require(
            mid and mid not in base and len(q["nets"][mid]) == 2,
            name + " intermediate terminal",
        )
        jumper = one(TWO, (mid, negative))
        used.update([res, jumper])
        branches.append(
            dict(
                bus=name,
                header=header,
                resistor=res,
                jumper=jumper,
                nets=[positive, mid, negative],
            )
        )
    require(len({x["nets"][1] for x in branches}) == 2, "shared termination")

    def edge(pn, x, y):
        return pn, tuple(sorted((x, y)))

    actual = Counter()
    for ref, pn in bom.items():
        if ref in used:
            continue
        require(
            pn in [SMALL, BULK, BIAS] and None not in row(ref), "unreviewed extra part"
        )
        actual[edge(pn, *row(ref))] += 1
    expected = Counter(
        edge(*e)
        for e in [(SMALL, logic, g)] * 2
        + [
            (BULK, vin, g),
            (BULK, logic, g),
            (BIAS, logic, tx),
            (BIAS, logic, send),
            (BIAS, direction, g),
        ]
    )
    require(actual == expected, "bias or decoupling mismatch")
    require(q["accessory"] == SHUNT and q["accessory_count"] == 2, "removable shunts")
    return dict(
        controller=[u, v, p],
        roles=roles,
        ground=g,
        rail=logic,
        dir=direction,
        branches=branches,
    )


def audit_deck(q, book, legacy):
    c = topology(q, book)
    board = q["board"]
    require(
        board["size"] == [66000, 40000] and len(board["copper"]) == 4,
        "outline or stack",
    )
    require(
        board["line"] >= 150
        and board["gap"] >= 150
        and board["min_finished_um"] >= 250
        and board["process"] == "ML23",
        "process",
    )
    require(
        board["ground"] == c["ground"]
        and board["planes"] == {"2": c["ground"], "3": c["rail"]},
        "power planes",
    )
    pin = connected(q, book)
    bindings = {p["id"]: p for p in board["parts"]}
    require(
        len(bindings) == len(board["parts"])
        and {k: p["mpn"] for k, p in bindings.items()} == q["bom"],
        "parts differ",
    )
    alias = {(CAN, 3): "V33", (LDO, 1): "VIN", (LDO, 5): "V33"}
    role = {
        "ground_in": "ground",
        "power_in": "power",
        "io": "signal",
        "source(3.3V)": "source",
    }
    notes = []
    for ref, item in bindings.items():
        name = item["mpn"]
        record = book["parts"][name]
        old = item.get("package") is None
        if old:
            require(name in (CAN, LDO), "unknown legacy component")
        pkg = legacy[name] if old else item["package"]
        body = record["body_um"]
        height = record["height_um"]
        if pkg["height"] < height or any(
            v < w for v, w in zip(pkg["body"], body, strict=True)
        ):
            require(
                old
                and all(
                    v + 2 * pkg["court"] >= w
                    for v, w in zip(pkg["body"], body, strict=True)
                ),
                "undersized envelope",
            )
            notes.append(
                dict(
                    ref=ref,
                    legacy_um=pkg["body"] + [pkg["height"]],
                    review_um=body + [height],
                    court_um=pkg["court"],
                    z_verified=False,
                )
            )
        sites = pkg["sites"]
        require(
            len(sites) == len(record["pins"])
            and sorted(int(s[0]) for s in sites) == list(range(1, len(sites) + 1)),
            "site ordinal",
        )
        expected_bind = {}
        masks = []
        for label, func, site_role, pos, group in sites:
            n = int(label)
            require(str(n) == label, "pin label")
            f = record["functions"][n - 1]
            expected = alias.get((name, n), f) if old else f
            require(func == expected, ref + " function " + label)
            raw = record["roles"][n - 1]
            expected = role.get(raw, raw)
            if ref in c["roles"]:
                expected = c["roles"][ref][n - 1]
            if old and (name, n) in [(CAN, 1), (LDO, 3)]:
                expected = "signal"
            require(site_role == expected, ref + " electrical role " + label)
            net = pin[ref + "." + label]
            if net is not None:
                expected_bind[label] = net
            land = pkg["lands"][group]
            require(
                land["rect"]
                and not land.get("smd")
                and pos + land["size"] == record["pads_um"][n - 1],
                ref + " copper " + label,
            )
            ex = [(b - a) / 2 for a, b in zip(land["size"], land["mask"], strict=True)]
            require(
                min(ex) > 0
                and max(ex) <= record.get("mask_clearance_max_um", math.inf),
                ref + " NSMD",
            )
            require(
                all(
                    0 < a <= b for a, b in zip(land["paste"], land["size"], strict=True)
                ),
                ref + " paste",
            )
            masks.append(pos + land["mask"])
        require(
            min(contact_gap(a, b) for a, b in itertools.combinations(masks, 2)) >= 80,
            ref + " mask web",
        )
        require(expected_bind == item["bind"], ref + " net mismatch")
    return dict(
        parts=len(q["bom"]),
        pins=len(pin),
        nets=len(q["nets"]),
        nc=len(q["nc"]),
        legacy_envelope_review=notes,
        branches=c["branches"],
        pair_constraints=len(board.get("pairs", [])) + len(board.get("coupled", [])),
        qualified=False,
    )


def physical_pins(board, book):
    result = defaultdict(dict)
    for item in board["parts"]:
        bottom = item.get("bottom", False)
        for label, net in item["bind"].items():
            x, y, *_ = book["parts"][item["mpn"]]["pads_um"][int(label) - 1]
            u, v = rotate(-x if bottom else x, y, item.get("rot", 0))
            result[net][item["id"] + "." + label] = (
                item["at"][0] + u,
                item["at"][1] + v,
                4 if bottom else 1,
            )
    return result


def network_cost(route, board, terminals, start, end, rho, thickness):
    """Orthogonal center lines split at taps and crossings. No pad spreading."""
    edges = defaultdict(dict)
    pts = set(terminals.values())
    lines = []
    for a, b, layer in route["lines"]:
        require(
            1 <= layer <= 4 and (a[0] == b[0]) != (a[1] == b[1]), "non-orthogonal route"
        )
        pts.update([(*a, layer), (*b, layer)])
        lines.append((*min(a, b), *max(a, b), layer))
    for x, y, x2, y2, z in lines:
        if x != x2:
            continue
        for a, b, c, d, layer in lines:
            if layer == z and b == d and a <= x <= c and y <= b <= y2:
                pts.add((x, b, z))
    for via in route["vias"]:
        require(
            via["drill"] == "through"
            and via["plate"] > 0
            and via["first"] == 1
            and via["last"] == 4
            and via["finished"] >= 250,
            "barrel model",
        )
        resistance = (
            rho
            * 1e6
            * thickness
            / (math.pi * via["plate"] * (via["finished"] + via["plate"]))
        )
        a, b = [(*via["at"], z) for z in (1, 4)]
        pts.update([a, b])
        edges[a][b] = edges[b][a] = resistance
    unique = {}
    for x, y, x2, y2, z in lines:
        require(z in (1, 4), "unsupported inner layer")
        cuts = sorted(
            (u, v, lvl)
            for u, v, lvl in pts
            if lvl == z and x <= u <= x2 and y <= v <= y2
        )
        for a, b in itertools.pairwise(cuts):
            unique[a, b] = length = math.dist(a, b)
            edges[a][b] = edges[b][a] = (
                rho * 1e6 * length / (board["line"] * board["copper"][z - 1])
            )
    queue = [(0, terminals[start])]
    cost = {}
    while queue:
        r, node = heapq.heappop(queue)
        if node in cost:
            continue
        cost[node] = r
        for nxt, value in edges[node].items():
            if nxt not in cost:
                heapq.heappush(queue, (r + value, nxt))
    require(pts <= cost.keys(), "open centerline " + route["net"])
    return (
        cost[terminals[end]],
        sum(unique.values()),
        sum(len(edges[(*v["at"], 4)]) == 1 for v in route["vias"]),
    )


def estimates(solution, audit, budget, book):
    """Compare all emitted segments against one path per termination net."""
    board = solution["board"]
    material = checked(Path("library/materials/standard.json"))["materials"]["copper"]
    rho = material["rho"] * (1 + material["alpha"] * (75 - 20))
    routes = {r["net"]: r for r in solution["routes"]}
    require(len(routes) == len(solution["routes"]), "duplicate route")
    pins = physical_pins(board, book)
    thickness = sum(board["copper"]) + sum(board["dielectric"])
    result = []
    for branch in audit["branches"]:
        names = branch["nets"]
        require(all(name in routes for name in names), "missing route")
        length, trace, holes, count = 0, 0, 0, 0
        j, r, s = branch["header"], branch["resistor"], branch["jumper"]
        ends = [(j + ".1", r + ".1"), (r + ".2", s + ".1"), (s + ".2", j + ".2")]
        path, unique, unused = 0, 0, 0
        for net, (start, end) in zip(names, ends, strict=True):
            cost, run, stubs = network_cost(
                routes[net], board, pins[net], start, end, rho, thickness
            )
            path += cost
            unique += run
            unused += stubs
            for a, b, layer in routes[net]["lines"]:
                n = math.dist(a, b)
                length += n
                trace += rho * 1e6 * n / (board["line"] * board["copper"][layer - 1])
            for v in routes[net]["vias"]:
                require(
                    v["drill"] == "through" and v["plate"] > 0 and v["finished"] >= 250,
                    "barrel model",
                )
                holes += (
                    rho
                    * 1e6
                    * thickness
                    / (math.pi * v["plate"] * (v["finished"] + v["plate"]))
                )
                count += 1
        result.append(
            dict(
                bus=branch["bus"],
                total_trace_um=length,
                barrels=count,
                trace_ohm=trace,
                barrel_ohm=holes,
                residual_budget_ohm=budget - trace - holes,
                path_ohm=path,
                remaining_on_path_ohm=budget - path,
                unique_trace_um=unique,
                overlap_um=length - unique,
                unused_bottom_barrels=unused,
            )
        )
    return dict(
        t_c=75,
        rho_ohm_m=rho,
        branches=result,
        scope="Sum of all segments and through barrels on each three-net branch, nominal cross sections. Excludes spreading, joints, shunt, header and tolerances. No proof of continuity or assembled resistance.",
    )


def negative_parts(book):
    faults = {}
    for name, args in [
        ("over_input", dict(vin=(4.75, 5.51))),
        ("dropout", dict(vin=(3.5, 5.25))),
        ("can_too_fast", dict(target=1_000_001)),
        ("direction_backdrive", dict(dir_external_ua=200)),
        ("contact_loss", dict(series=(None, 1))),
        ("bias_derating", dict(assumed_retention=0.1)),
    ]:
        faults[name] = rejects(lambda: electrical(book, **args))
    for key, pn, field, value in [
        ("unsupported_icc", RS, "limits", dict(i_cc_max_ma=0.8)),
        ("wrong_header", FOUR, "parameters", dict(pitch_um=2000)),
        ("bad_nsmd", CAN, "mask_clearance_um", 71),
        ("cross_variant", RS, "functions", "R RE_N DE D GND B A VCC".split()),
        ("tolerance", TERM, "parameters", dict(tolerance_pct=1)),
        ("wrong_power", TERM, "limits", dict(rated_w_70c=0.125)),
    ]:
        v = deepcopy(book)
        d = v["parts"][pn]
        if isinstance(value, dict):
            d[field].update(value)
        else:
            d[field] = value
        faults[key] = rejects(lambda: verify_parts(v))
    v = deepcopy(book)
    v["interfaces"]["rs485"]["mpn"] = "SN65HVD72DR"
    faults["legacy_substitution"] = rejects(lambda: verify_parts(v))
    return faults


def negative_deck(q, book, legacy):
    c = topology(q, book)
    u, r, p = c["controller"]
    a, b = c["branches"]
    failures = {}
    for name, x, y in [
        ("can_polarity", u + ".6", u + ".7"),
        ("485_polarity", r + ".6", r + ".7"),
        ("485_direction", r + ".2", r + ".4"),
        ("cross_tx", u + ".1", r + ".4"),
        ("nc_tied", u + ".5", u + ".2"),
        ("wrong_input", p + ".1", p + ".5"),
        ("supply_ground", r + ".5", r + ".8"),
        ("shared_termination", a["resistor"] + ".2", b["resistor"] + ".2"),
    ]:
        v = deepcopy(q)
        for group in [*v["nets"].values(), v["nc"]]:
            group[:] = [y if k == x else x if k == y else k for k in group]
        failures[name] = rejects(lambda: topology(v, book))
    v = deepcopy(q)
    v["nets"][connected(q, book)[p + ".3"]].remove(p + ".3")
    v["nets"][c["ground"]].append(p + ".3")
    failures["ldo_disabled"] = rejects(lambda: topology(v, book))
    v = deepcopy(q)
    v["nets"][a["nets"][2]].extend(v["nets"].pop(a["nets"][1]))
    failures["jumper_bypass"] = rejects(lambda: topology(v, book))
    for name, mpn, new in [
        ("wrong_bias", BIAS, TERM),
        ("small_output_cap", BULK, SMALL),
    ]:
        v = deepcopy(q)
        z = next(
            k
            for k, pn in v["bom"].items()
            if pn == mpn
            and c["rail"]
            in [
                net
                for net, ids in v["nets"].items()
                if k + ".1" in ids or k + ".2" in ids
            ]
        )
        v["bom"][z] = new
        failures[name] = rejects(lambda: topology(v, book))
    v = deepcopy(q)
    v["accessory_count"] = 1
    failures["shunt_count"] = rejects(lambda: topology(v, book))
    v = deepcopy(q)
    v["nc"].pop()
    failures["missing_terminal"] = rejects(lambda: topology(v, book))
    for name in ["binding", "land", "mask", "role", "missing_pin"]:
        v = deepcopy(q)
        part = next(k for k in v["board"]["parts"] if k["id"] == r)
        pkg = part["package"]
        first = pkg["sites"][0]
        if name == "binding":
            part["bind"]["1"] = c["ground"]
        if name == "land":
            first[3][0] += 1
        if name == "mask":
            pkg["lands"][first[-1]]["mask"][0] += 200
        if name == "role":
            first[2] = "input"
        if name == "missing_pin":
            pkg["sites"].pop()
        failures[name] = rejects(lambda: audit_deck(v, book, legacy))
    return failures


def verify_review(ratings, book):
    def same(a, b):
        return all(math.isclose(x, y, abs_tol=1e-10) for x, y in zip(a, b, strict=True))

    require(
        same(ratings["vin_v"], [4.75, 5.25])
        and same(ratings["logic_supply_v"], [3.2505, 3.3495]),
        "declared operating range",
    )
    require(
        ratings["rate_bps"] == dict(can=1_000_000, rs485=1_000_000), "requested speeds"
    )
    expected = range_ohm(book["parts"][TERM], 0)
    initial = ratings["termination"]
    require(same(initial["resistor_ohm"], expected), "reported tolerance")
    states = initial["states"]
    require(
        len(states) == 4
        and {(s["can_shunt"], s["rs485_shunt"]) for s in states}
        == set(itertools.product((False, True), repeat=2)),
        "independent shunt states",
    )
    for row in states:
        for bus in ("can", "rs485"):
            on = row[bus + "_shunt"]
            val = row[bus + "_local_ohm"]
            require(
                type(on) is bool
                and (
                    (on and val is not None and same(val, expected))
                    or (not on and val is None)
                ),
                "incorrect shunt result",
            )
    limit = range_ohm(book["parts"][BIAS], 0)[1] * 4e-6
    require(
        math.isclose(ratings["default"]["dir_leakage_bound_v"], limit),
        "reported DIR bias",
    )


def report(assembly=None):
    book = checked(BOOK)
    verify_parts(book, True)
    dc = electrical(book)
    result = dict(
        sha256=sha(BOOK),
        screened=len(book["parts"]),
        dc=dc,
        rejected=negative_parts(book),
        qualified=False,
    )
    if assembly:
        data = assembly.read_bytes()
        request = parse(data)
        solution = request.get("solution")
        if "schematic" in request:
            q = dict(request["schematic"], board=solution["board"])
            verify_review(q["ratings"], book)
            test = deepcopy(q["ratings"])
            test["termination"]["states"].pop()
            result["rejected"]["incomplete_states"] = rejects(
                lambda: verify_review(test, book)
            )
        else:
            q = request
        legacy = checked(HDI)
        result["assembly"] = audit_deck(q, book, legacy)
        result["assembly"]["sha256"] = hashlib.sha256(data).hexdigest()
        if solution and solution.get("routes"):
            result["resistance_screen"] = estimates(
                solution, result["assembly"], dc["series_budget_ohm"], book
            )
            v = deepcopy(solution)
            v["routes"] = [
                r
                for r in v["routes"]
                if r["net"] != result["assembly"]["branches"][0]["nets"][1]
            ]
            result["rejected"]["missing_branch"] = rejects(
                lambda: estimates(v, result["assembly"], dc["series_budget_ohm"], book)
            )
            result["solution_key"] = solution.get("key")
        result["rejected"].update(negative_deck(q, book, legacy))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--assembly", type=Path)
    parser.add_argument(
        "--out", type=Path, default=Path("build/s33/catalog/audit.json")
    )
    args = parser.parse_args()
    if args.assembly and args.assembly.resolve() == args.out.resolve():
        parser.error("output must not replace the assembly")
    try:
        result = report(args.assembly)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        failure = dict(error=type(exc).__name__, message=str(exc), qualified=False)
        save(args.out, failure)
        print(enc(failure).decode())
        raise SystemExit(2)
    save(args.out, result)
    print(
        enc(
            dict(
                parts=result["screened"],
                rejected=len(result["rejected"]),
                assembly=result.get("assembly"),
                qualified=False,
            )
        ).decode()
    )
