"""Offline, source-bounded USB-serial evidence. Run from the repository root (Python 3.11+)."""

import argparse
from collections import defaultdict
from copy import deepcopy
from heapq import heappop, heappush
import json
from math import dist, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import delivery_042 as dt
import usb_parts_032 as usb

BOOK = Path("library/usb_parts/parts.json")
PROCESS = Path("library/hdi/parts23.json")
PUBLIC = Path("examples/acceptance/public.json")
BASE = Path("examples/acceptance/usb-return.json")
SOURCES = dict(
    bridge="Silicon Labs CP2102N Rev 1.5, Fig 2.5, Tables 3.1/2/6/7/8/10, 5.1, 6.2 and notes",
    data_tvs="TI TPD2E2U06 Table 6.5. TLP 10 ns rise and 100 ns width. C at 2.5 V / 1 MHz.",
    vbus_tvs="TI TPD1E10B06 electrical characteristics, +1 A 8/20 us. Leakage tested at 5 V only.",
    resistor="Vishay D/CRCW e3 Doc 20035 pp.2-3. F +/-1%, K +/-100 ppm/K.",
    connector="BBJconn 0482-1 A0, PCB layout and 0.8 mm stack, paired contacts",
    cc="ST AN5225 p.10, independent Rd, power sink without PD",
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def topology(doc, ledger=None):
    """Use a separate complete terminal list, never infer intended nets from copper."""
    if ledger is not None:
        parts = ledger["parts"]
        bom = {r: p["mpn"] for r, p in parts.items()}
        nets, nc = defaultdict(list), []
        for ref, part in parts.items():
            for pin, data in part["pins"].items():
                dest = data["net"]
                (nc if dest is None else nets[dest]).append(f"{ref}.{pin}")
        return dict(nets=dict(nets), nc=nc, bom=bom)
    return {key: doc[key] for key in ("bom", "nets", "nc")}


def project(doc, ledger=None):
    pcb = doc.get("candidate", doc)
    return dict(
        **topology(doc, ledger),
        board=pcb["board"],
        routes=pcb.get("result", pcb).get("routes"),
        link=pcb["link"],
    )


def pin_xy(board):
    n = len(board["copper"])
    positions = {}
    for part in board["parts"]:
        f = dict(
            at_um=part["at"], angle=part["rot"], face="B" if part["bottom"] else "T"
        )
        for label, _, _, loc, key in part["package"]["sites"]:
            p, _ = dt.absolute(f, loc, part["package"]["lands"][key]["size"])
            positions[f"{part['id']}.{label}"] = (*p, n if part["bottom"] else 1)
    return positions


def profile(q, b, c):
    profile = c["interfaces"][b["interface"]]
    bus_io = profile.get("topology") == "bus_ldo_io"
    check(b["interface"] == "usb_uart_28" or bus_io, "unsupported bridge electrical profile")
    jack = q["bom"][b["connector"]]
    panel = c["interfaces"].get("panel")
    if panel:
        check(jack == panel["mpn"] and bus_io, "connector or interface")
    elif jack == "USB4216-03-A":
        check(c["interfaces"]["usbc_sink"].get("project_window") == "top-smt/1"
              and jack in c["interfaces"]["usbc_sink"]["alternatives"], "unsupported receptacle")
    else:
        check(jack == "126-221-160018-H8G", "unsupported receptacle")
    app = c["interfaces"]
    ports = {
        name: q["bom"][b[name]]
        for name in ("connector", "bridge", "data_esd", "vbus_esd", "uart")
    }
    if "data_esd_dm" in b:
        check(bus_io and q["bom"][b["data_esd_dm"]] == ports["data_esd"] == ports["vbus_esd"],
              "split TVS component identity")
        ports["data_esd_dm"] = q["bom"][b["data_esd_dm"]]
    names = c["parts"][ports["connector"]]["pins"]
    check(
        (names == ["1", "2", "3", "4", "5", "6", "MP1", "MP2"]) if panel else
        len(names) == 16
        and names[:12]
        == [
            "A1+B12",
            "A4+B9",
            "B8",
            "A5",
            "B7",
            "A6",
            "A7",
            "B6",
            "A8",
            "B5",
            "B4+A9",
            "B1+A12",
        ],
        "physical A/B contact map",
    )
    sources = {k: c["parts"][v]["source"] for k, v in ports.items()}
    sources["cc"] = (panel or app["usbc_sink"])["source"]
    if bus_io:
        check(ports["bridge"] == profile["mpn"], "bridge identity")
        usb.bus_io(profile, c["parts"][ports["bridge"]])
        sources["errata"] = c["parts"][ports["bridge"]]["errata_source"]
    else:
        sources["divider"] = profile["divider_source"]
    inputs = {}
    for ref, mpn in q["bom"].items():
        item = c["parts"][mpn]
        if "r_ohm" in item["parameters"]:
            check(
                mpn.startswith("CRCW0805") and mpn.endswith("FKEA"),
                "unknown resistor TCR",
            )
            sources["resistor"] = item["source"]
            inputs[item["parameters"]["r_ohm"]] = item
    result = dict(inputs=inputs, ports=ports, sources=sources)
    if bus_io:
        result["interface"] = b["interface"]
        if "data_esd_dm" in b:
            result["data_protection"] = profile["data_protection"]
    return result


def electrical(book, components, request, common):
    """Load-line sign at VIH. Leakage above VIO cannot be applied below it."""
    chips = book["parts"]
    classes = components["ports"]
    cp = chips[classes["bridge"]]
    limits = cp["limits"]
    check(
        cp["parameters"]["active_max_a"] is None,
        "new maximum requires a sourced review",
    )
    lo, hi = request["vbus_v"]
    vmin, vmax = limits["vdd_regulated_v"]
    rise = common["max_temperature_rise_c"]
    ta, tb = common["ambient_c"]
    tmax = tb + rise
    dt_max = max(abs(ta - 25), abs(tmax - 20))  # reference bracket 20..25 C
    check(
        ta >= limits["ambient_c"][0] and tb <= limits["ambient_c"][1],
        "operating ambient",
    )
    derate = max(0, min(1, (155 - tmax) / (155 - 70)))
    passives = {}

    def span(value):
        record = components["inputs"][value]
        tol = record["parameters"]["tolerance_pct"] / 100
        tcr = 100e-6
        a, b = (
            value * (1 - tol) * (1 - tcr * dt_max),
            value * (1 + tol) * (1 + tcr * dt_max),
        )
        p = hi**2 / a
        max_power = record["limits"]["rated_w_70c"] * derate
        check(
            a > 0 and p <= max_power and hi <= record["limits"]["rated_v"],
            "resistor loading",
        )
        passives[str(value)] = dict(
            low_ohm=a, high_ohm=b, max_at_vbus_w=p, derated_w=max_power
        )
        return a, b

    if "interface" in components:
        app = book["interfaces"][components["interface"]]
        usb.bus_io(app, cp)
        params, mode = cp["parameters"], app["engineering"]
        check(app["mpn"] == classes["bridge"] and params["regulated_typ_v"] == request["logic_v"]
              and mode["nominal_baud"] == request["baud"]
              and limits["baud"][0] <= request["baud"] <= limits["baud"][1]
              and mode["vbus_screen_v"][0] <= lo <= hi <= mode["vbus_screen_v"][1], "bus IO mode")
        panel = book["interfaces"].get("panel")
        if panel:
            check(panel["rd_ohm"] == [5100, 5100], "built-in Rd values")
        else:
            sink = book["interfaces"]["usbc_sink"]
            rd = span(sink["cc_rd_ohm"])
            check(max(abs(x / 5100 - 1) for x in rd) <= sink["cc_tolerance_pct"] / 100, "Rd tolerance")
        bias = [span(x["r_ohm"])[0] for x in app["bias"]]
        drop = common["dc_path_drop_fraction_max"]
        rail = limits["vregin_v"]
        vio = limits["vio_v"]
        extra = {}
        if panel:
            extra["panel"] = dict(rd_ohm=panel["rd_ohm"], tolerance_verified=False,
                                  header_condition=chips[classes["connector"]]["limits"]["condition"],
                                  full_link_verified=False, cable_voltage_range_verified=False)
        if "data_protection" in components or "data_protection" in app:
            esd = usb.shunt_profile(chips, book["interfaces"], app)
            check(esd["profile"] == components.get("data_protection")
                  and classes.get("data_esd_dm") == classes["data_esd"] == classes["vbus_esd"]
                  == book["interfaces"][esd["profile"]]["mpn"], "split TVS electrical model")
            extra["esd"] = esd
        # Bound each crossing independently. A drop budget is not a measured drop.
        return dict(
            scope="Factory modes, unfiltered VBUS and conditional DC drop only. No joint load/thermal, start-up, EMC or USB compliance proof.",
            ambient_c=[ta, tb], body_screen_c=[ta, tmax], resistor_reference_bracket_c=[20, 25],
            max_delta_k=dt_max, tcr_ppm_per_k=100, resistors=passives,
            rails=dict(source_v=[lo, hi], vdd_v=[vmin, vmax], assumed_dc_fraction=drop,
                       regulator_headroom_v=[lo*(1-drop)-rail[0], rail[1]-hi],
                       vio_headroom_v=[vmin*(1-drop)-vio[0], vio[1]-vmax]),
            current=dict(budget_ma=request["max_ma"], descriptor_ma=params["descriptor_bus_ma"],
                         normal_typ_ma=1000*params["normal_typ_a"], active_max_ma=None,
                         suspended_ic_ma=[1000*x for x in limits["usb_suspend_a"]],
                         forced_bias_ma=1000*sum(vmax/a for a in bias),
                         whole_board_max_ma=None, status="UNKNOWN"),
            uart=dict(standard_io=limits["standard_io"], peer_verified=False),
            sources=components["sources"], required_silicon=mode["required_silicon"],
            production_lot_verified=False,
            **extra,
        )
    p = book["interfaces"]["usb_uart_28"]
    r_hi_min, r_hi_max = span(p["divider_upper_ohm"])
    r_lo_min, r_lo_max = span(p["divider_lower_ohm"])
    reset, _ = span(p["reset_pullup_ohm"])
    bias, _ = span(p["engineering"]["optional_input_bias_ohm"])
    sink = book["interfaces"]["usbc_sink"]
    rd = span(sink["cc_rd_ohm"])
    check(
        max(abs(x / 5100 - 1) for x in rd) <= sink["cc_tolerance_pct"] / 100,
        "Rd tolerance",
    )
    # The max over the whole source range is a deliberate overbound on the drop.
    supply_drop = hi * common["dc_path_drop_fraction_max"]
    vreg_min = lo - supply_drop
    check(
        vreg_min >= limits["vregin_regulated_min_v"] and hi <= limits["vregin_v"][1],
        "outside regulated supply",
    )
    threshold = vmax - limits["vih_below_vio_v"]
    leakage = limits["leak_below_vio_max_a"]
    i_at_high = (vreg_min - threshold) / r_hi_max - threshold / r_lo_min - leakage
    slope = 1 / r_hi_max + 1 / r_lo_min
    min_detect = threshold + r_hi_max * (threshold / r_lo_min + leakage)
    upper = hi * r_lo_max / (r_hi_min + r_lo_max)
    check(i_at_high > 0, "sense high lost")
    safety = min(vmin + limits["vbus_abs_above_vio_v"], 5.8)
    # An unloaded positive node above VIO cannot rise further by sink-only leakage.
    check(upper < safety and upper < vmin + 2, "leakage model domain")
    guard = min(i_at_high / slope, vmin - threshold)
    cp_pull = 1000 * limits["usb_pullup_max_a"]
    clamped = 1000 * hi / r_hi_min
    forced_low = 1000 * vmax * (1 / reset + len(p["active_low_inputs"]) / bias)
    tx_trial = 1000 * limits["voh_low_drive_test_a"]
    aux = cp_pull + clamped + forced_low + tx_trial
    target = request["max_ma"]
    typ = 1000 * (
        cp["parameters"]["baud_typ_a"][str(request["baud"])]
        + cp["parameters"]["usb_pullup_typ_a"]
    )
    check(target >= typ, "even nominal budget exhausted")
    tv = chips[classes["vbus_esd"]]["limits"]
    sig = chips[classes["data_esd"]]["limits"]
    check(tv["input_v"][1] >= hi and sig["input_v"][1] >= vmax, "TVS stand-off")
    return dict(
        scope="steady-state load-line and conditional current allocation only. Temp coefficient excludes aging, film self-heating and surge.",
        ambient_c=[ta, tb],
        body_screen_c=[ta, tmax],
        resistor_reference_bracket_c=[20, 25],
        max_delta_k=dt_max,
        tcr_ppm_per_k=100,
        resistors=passives,
        rails=dict(
            source_v=[lo, hi],
            drop_budget_v=supply_drop,
            vregin_guarded_v=[vreg_min, hi],
            regulator_headroom_v=[
                vreg_min - limits["vregin_regulated_min_v"],
                limits["vregin_v"][1] - hi,
            ],
            vdd_v=[vmin, vmax],
            total_regulator_test_ma=[x * 1000 for x in limits["regulated_test_a"]],
        ),
        sense=dict(
            vih_max_v=threshold,
            min_bus_detect_v=min_detect,
            excess_at_vih_ua=i_at_high * 1e6,
            below_vio_margin_v=guard,
            unloaded_max_v=upper,
            powered_abs_min_v=safety,
            off_unloaded_excess_v=upper - limits["vbus_abs_above_vio_v"],
            upper_arm_short_ua=clamped * 1000,
            off_note="Fig 2.5 acknowledges unloaded VIO+2.5 excess at startup with divider current limiting. No transient clamp guarantee.",
        ),
        current=dict(
            budget_ma=target,
            active_typ_with_usb_pullup_ma=typ,
            baud=request["baud"],
            suspended_typ_with_usb_pullup_ma=1000
            * (
                cp["parameters"]["suspend_typ_a"] + cp["parameters"]["usb_pullup_typ_a"]
            ),
            suspended_regulation_unverified=True,
            bound_ma=None,
            passes=None,
            conditional=dict(
                usb_pullup_max_ma=cp_pull,
                divider_upper_arm_ma=clamped,
                forced_external_pullups_ma=forced_low,
                uart_source_trial_ma=tx_trial,
                remainder_for_chip_and_unbounded_loads_ma=target - aux,
                vbus_input_power_ceiling_if_compliant_w=hi * target / 1000,
                note="Stress allocation. Forced pull-ups and driven TX are not a simultaneous operating point. Rd sinks host CC current, not VBUS.",
            ),
            unknown=[
                "chip maximum",
                "TVS leakage at VBUS maximum",
                "capacitor leakage and inrush",
                "UART peer and GPIO state",
            ],
        ),
        uart=dict(
            vio_v=[vmin, vmax],
            rx_vih_max_v=threshold,
            rx_vil_max_v=limits["vil_max_v"],
            tx_voh_min_v=vmin - limits["voh_below_vio_v"],
            tx_vol_max_v=limits["vol_max_v"],
            tx_test_source_ma=tx_trial,
            tx_test_sink_ma=1000 * limits["vol_low_drive_test_a"],
            peer=None,
            unpowered_rx_abs_v=limits["vbus_abs_above_vio_v"],
            live_peer_3v3_while_off_excess_v=request["logic_v"]
            - limits["vbus_abs_above_vio_v"],
            scope="3.3 V label alone cannot guarantee external peer thresholds, common ground, startup or hot-plug.",
        ),
        esd=dict(
            data_headroom_v=sig["input_v"][1] - vmax,
            vbus_headroom_v=tv["input_v"][1] - hi,
            leak_vbus_5v_max_na=100,
            leak_vbus_5v25_max_na=None,
            data_pf_at_2v5_1mhz_max=sig["line_max_pf"],
            vbus_clamp_1a_8_20us_max_v=tv["clamp_max_v_at_1a_8_20us"],
            vregin_abs_v=5.8,
            data_clamp_1a_tlp_v=9.7,
            data_abs_range_v=[vmin + 0.3, vmax + 0.3],
            direct_tvs=["DP", "DM", "VBUS"],
            without_discrete_tvs=["CC1", "CC2", "TXD", "RXD"],
            system_immunity=None,
            note="Device clamps under different waveforms do not bound the stress at IC pins. Absolute DC maxima are not transient damage limits.",
        ),
    )


def plane_projection(board, routes, route):
    """Measure trace centre projection outside or over antipads on the adjacent ground layer."""
    n = len(board["copper"])
    cuts = defaultdict(list)
    for r in routes:
        if r["net"] == board["ground"]:
            continue
        for via in r["vias"]:
            for layer in range(via["first"], via["last"] + 1):
                cuts[layer].append((*via["at"], via["anti"] / 2))
    holes = list(board["npth"])
    if board.get("mounts"):
        owners = {p["id"]: p for p in board["parts"]}
        for ref, local, dia in board["mounts"]:
            p = owners[ref]
            pose = dict(at_um=p["at"], angle=p["rot"], face="B" if p["bottom"] else "T")
            holes.append((dt.absolute(pose, local, (dia, dia))[0], dia))
    gap = board.get("rules", {}).get("npth_clearance_um", 250)
    check(type(gap) is int and 250 <= gap <= 5000, "NPTH copper clearance")
    for layer in range(1, n + 1):
        cuts[layer].extend((*at, d / 2 + gap) for at, d in holes)
    unreferenced = antipad = outside = total = 0
    w, h = board["size"]
    for a, z, layer in route["lines"]:
        check(layer in (1, n), "inner trace needs explicit reference policy")
        length = dist(a, z)
        check(length > 0, "empty trace")
        total += length
        j = 2 if layer == 1 else n - 1
        if board["planes"].get(str(j)) != board["ground"]:
            unreferenced += length
            continue
        if any(not (300 <= x <= w - 300 and 300 <= y <= h - 300) for x, y in (a, z)):
            outside += length
            continue
        ux, uy = (z[0] - a[0]) / length, (z[1] - a[1]) / length
        intervals = []
        for x, y, r in cuts[j]:
            proj = (x - a[0]) * ux + (y - a[1]) * uy
            normal = (y - a[1]) * ux - (x - a[0]) * uy
            if abs(normal) < r:
                delta = sqrt(r * r - normal * normal)
                intervals.append((max(0, proj - delta), min(length, proj + delta)))
        end = 0
        for lo, hi in sorted(intervals):
            if hi > max(end, lo):
                antipad += hi - max(end, lo)
                end = hi
    return dict(
        total_segment_um=total,
        no_adjacent_ground_um=unreferenced,
        antipad_um=antipad,
        segments_at_edge_um=outside,
    )


class Paths:
    """Straight centre segments split at terminals, taps and via centres. No plane shortcuts."""

    def __init__(self, board, r, terminals):
        self.edges = defaultdict(dict)
        self.terminals = terminals
        self.returns = []
        self.levels = {}
        y = 0
        for i, t in enumerate(board["copper"], 1):
            self.levels[i] = y + t / 2
            y += t
            if i < len(board["copper"]):
                y += board["dielectric"][i - 1]

        def add(u, v, d):
            self.edges[u][v] = d
            self.edges[v][u] = d

        nodes = set(terminals.values())
        for via in r["vias"]:
            for layer in range(via["first"], via["last"] + 1):
                pos = (*via["at"], layer)
                nodes.add(pos)
                if board["planes"].get(str(layer)) == r["net"]:
                    self.returns.append(pos)
                if layer > via["first"]:
                    add(
                        pos,
                        (*via["at"], layer - 1),
                        self.levels[layer] - self.levels[layer - 1],
                    )
        for a, z, layer in r["lines"]:
            nodes.update([(*a, layer), (*z, layer)])
        for a, z, layer in r["lines"]:
            dx, dy = z[0] - a[0], z[1] - a[1]
            line = []
            for x, y, j in nodes:
                if j != layer or dx * (y - a[1]) != dy * (x - a[0]):
                    continue
                dot = (x - a[0]) * dx + (y - a[1]) * dy
                if 0 <= dot <= dx * dx + dy * dy:
                    line.append((dot, (x, y, j)))
            line.sort()
            for (_, u), (_, v) in zip(line, line[1:]):
                add(u, v, dist(u, v))

    def shortest(self, name):
        first = self.terminals[name]
        visited = {}
        queue = [(0, 0, first)]
        while queue:
            cost, vias, node = heappop(queue)
            if node in visited:
                continue
            visited[node] = (cost, vias)
            for other, d in self.edges[node].items():
                if other not in visited:
                    heappush(queue, (cost + d, vias + abs(other[2] - node[2]), other))
        return visited

    def path(self, a, b, e):
        m = self.shortest(a)
        check(
            self.terminals[b] in m and self.terminals[e] in m,
            f"no centreline from {a} to {b} / {e}",
        )
        total, layers = m[self.terminals[b]]
        te, ve = m[self.terminals[e]]
        eb = self.shortest(e)[self.terminals[b]][0]
        return dict(
            source=a,
            destination=b,
            tvs=e,
            total_um=total,
            vertical_spans=layers,
            to_tvs_um=te,
            spans_to_tvs=ve,
            tvs_to_destination_um=eb,
            via_tvs_excess_um=max(0, te + eb - total),
            tvs_on_shortest=abs(te + eb - total) < 1e-6,
        )

    def exit(self, name):
        m = self.shortest(name)
        return min((m[node][0] for node in self.returns if node in m), default=None)


def copper(q, book, deck):
    b, rows = q["board"], q["routes"]
    wires = usb.connected(q, book)
    geom = pin_xy(b)
    paths = {}
    return_projection = {}
    check(
        len(rows) == len(q["nets"]) and {r["net"] for r in rows} == q["nets"].keys(),
        "route coverage",
    )
    names = deck["contract"]
    for r in rows:
        net = r["net"]
        if net in [names[x] for x in ("vbus", "ground", "dm", "dp")]:
            paths[net] = Paths(b, r, {t: geom[t] for t, n in wires.items() if n == net})
        if net in (names["dp"], names["dm"]):
            return_projection[net] = plane_projection(b, rows, r)
    j = names["connector"] + "."
    u = names["bridge"] + "."
    shunts, returns = usb.tvs_pins(names)
    v = names["vbus_esd"] + "."
    app = book["interfaces"][names["interface"]]
    ground = paths[names["ground"]]
    ret = {k: ground.exit(k) for k in returns}
    supply = paths[names["vbus"]]
    panel = book["interfaces"].get("panel")
    vb = [supply.path(j + str(k), u + str(app["vbus_pin"]), v + "1")
          for k in ([6] if panel else [2, 11])]
    views = []
    faces = (("A", 2, 3, 5), ("B", 2, 3, 4)) if panel else (("A", 6, 7, 4), ("B", 8, 5, 10))
    for face, pin_p, pin_m, cc in faces:
        pair = {}
        for name, pin, e, other in (
            ("dp", pin_p, 1, 14 - pin_p),
            ("dm", pin_m, 2, 12 - pin_m),
        ):
            topo = paths[names[name]]
            dest = u + str(app[name + "_pin"])
            main = topo.path(j + str(pin), dest, shunts[e-1])
            # Distance from unused contact to the chosen path in a tree.
            spare = None if panel else j + str(other)
            branch = 0 if panel else topo.path(j + str(pin), dest, spare)["via_tvs_excess_um"] / 2
            main.update(inactive=spare, inactive_branch_tree_um=branch)
            pair[name] = main
        a, d = [pair[k]["total_um"] for k in ("dp", "dm")]
        er = max(c["er"] for c in q["link"]["corners"])
        factor = sqrt(er) / 299.792458
        # Independent propagation interval [c/sqrt(er), c] per rail.
        views.append(
            dict(
                orientation=face,
                rd_pin=j + str(cc),
                pair=pair,
                same_er_skew_ps=abs(a - d) * factor,
                independent_er_skew_ps=max(a, d) * factor - min(a, d) / 299.792458,
                longest_delay_ps=max(a, d) * factor,
            )
        )
    return dict(
        orientations=views,
        data_plane_projection=return_projection,
        vbus_tvs_paths=vb,
        ground_to_first_plane_um=ret,
        method="Level 0 centreline, split at land, line and via centres. Vertical length uses copper midplanes. Inactive stub tree metric assumes a tree.",
        limits="Level 1 delay sensitivity, independent effective er in [1,max bulk er]. No pad, via, TVS, package, mode conversion, stub load or true return delay. No mesh impedance or protocol proof.",
    )


def production(q, book, deck, common, process):
    board = q["board"]
    try:
        check(
            len(board["copper"]) == len(board["dielectric"]) + 1
            and all(
                type(x) is int and x > 0 for x in board["copper"] + board["dielectric"]
            ),
            "stack dimension",
        )
        check(
            board["line"] >= common["minimum_trace_gap_mm"][0] * 1000
            and board["gap"] >= common["minimum_trace_gap_mm"][1] * 1000,
            "public line/space",
        )
        check(
            board["min_finished_um"] >= common["min_finished_via_mm"] * 1000,
            "public via",
        )
        for r in q["routes"]:
            check(
                all(h["finished"] >= board["min_finished_um"] for h in r["vias"]),
                "finished via",
            )
            check(
                all(
                    w >= common["minimum_trace_gap_mm"][0] * 1000
                    for w in r.get("width_um", {}).values()
                ),
                "segment width",
            )
    except TypeError:
        raise ValueError("invalid board stack")
    owners = {part["id"]: part for part in board["parts"]}
    cp = owners[deck["contract"]["bridge"]]
    geom = book["parts"][cp["mpn"]]["ep"]
    all_pads = cp["package"]["lands"]
    ep = all_pads[str(geom["pin"])]
    mask_clear = min(
        (m - d) / 2
        for land in all_pads.values()
        for m, d in zip(land["mask"], land["size"], strict=True)
    )
    registration = process["registration"]
    etch = process["etch"]
    copper_min = geom["mask_clearance_min_um"]
    conservative = mask_clear - registration - etch
    web_min = deck["mask_web_min_um"]
    offset = geom["chamfer_um"]
    sx, sy = ep["size"]
    aperture = ep["paste"]
    cut_clearance = min(
        (sx + sy - sum(aperture)) / 2 + x - y - offset for x, y in ep["paste_offsets"]
    )
    check(cut_clearance >= 0, "aperture intersects true EP chamfer")
    pinned = book["parts"][cp["mpn"]]["pads_um"]
    c_gap = min(
        usb.contact_gap(a, z) for idx, a in enumerate(pinned) for z in pinned[:idx]
    )
    protection = {}
    for part in owners.values():
        card = book["parts"][part["mpn"]]
        pkg = part["package"]
        check(pkg["source"]["ref"] == card["source"], "changed component provenance")
        check(set(pkg["lands"]) == {k for *_, k in pkg["sites"]}, "unbound land")
        if "mask_clearance_max_um" in card:
            maxima = card["mask_clearance_max_um"]
            margins = [
                (m - a) / 2
                for land in pkg["lands"].values()
                for m, a in zip(land["mask"], land["size"], strict=True)
            ]
            check(
                min(margins) > 0 and max(margins) <= maxima, "manufacturer nominal NSMD"
            )
            example = {"DCK0003A": 125, "DYA0002A": 100}[card["package"]]
            protection[part["id"]] = dict(
                package=card["package"],
                mask_max_um=maxima,
                nominal_um=[min(margins), max(margins)],
                as_built_sensitivity_um=[
                    min(margins) - registration - etch,
                    max(margins) + registration + etch,
                ],
                nominal_range_strict_positive_after_shift_um=[
                    registration + etch + 1,
                    maxima - registration - etch,
                ],
                example_stencil_um=example,
                ideal_volume_ratio_if_uniform_125um=geom["stencil_thickness_um"]
                / example,
                r50_exact=False,
            )
        for land in pkg["lands"].values():
            check(
                not any(
                    land.get(k)
                    for k in ["extra_copper_um", "vip_um", "paste_windows_um", "pth_um"]
                ),
                "unreviewed land structure",
            )
            check(
                not land["smd"]
                and all(
                    a <= b for a, b in zip(land["size"], land["mask"], strict=True)
                ),
                "not NSMD",
            )
            if part is not cp:
                check(
                    land["paste"] == land["size"] and not land["paste_offsets"],
                    "peripheral stencil change",
                )
    return dict(
        process=board["process"],
        stack_um=deck["board_um"],
        nominal_web_um=web_min,
        nominal_web_margin_um=web_min - process["mask_bridge"],
        mask_registration_um=registration,
        etch_um=etch,
        mask_nominal_clearance_um=mask_clear,
        mask_min_after_shift_um=conservative,
        nominal_margin_um=mask_clear - copper_min,
        conservative_min_margin_um=conservative - copper_min,
        conservative_remaining_web_um=c_gap - 2 * (copper_min + registration + etch),
        conservative_web_margin_um=c_gap
        - 2 * (copper_min + registration + etch)
        - process["mask_bridge"],
        chamfer_um=offset,
        omitted_triangle_um2=offset**2 / 2,
        chamfer_exact=False,
        stencil_corner_nominal_clearance_um=cut_clearance / sqrt(2),
        aperture_fraction_rect=4 * aperture[0] * aperture[1] / (sx * sy),
        aperture_fraction_chamfer=4
        * aperture[0]
        * aperture[1]
        / (sx * sy - offset**2 / 2),
        stencil_required_um=geom["stencil_thickness_um"],
        stencil_actual_um=None,
        tvs_examples=protection,
        scope="Nominal CAD checked separately from conservative as-built NSMD sensitivity. A common registration shift does not reduce web width. Factory tolerances, finish and paste transfer unknown.",
    )


def local_ground(q, d, policy):
    """Reconstruct contiguous ground strips in the layer immediately under a fold.
    This checks the conductor independently of the Rust cross-section estimates.
    """
    b = q["board"]
    n = len(b["copper"])
    layer = n - 1
    by_net = {r["net"]: r for r in q["routes"]}
    profile = d["contract"]
    (pair,) = [
        p for p in b["coupled"] if set(p["nets"]) == {profile["dp"], profile["dm"]}
    ]
    g = by_net[b["ground"]]
    planes = b["planes"]
    if planes.get(str(layer)) == b["ground"]:
        return dict(kind="plane", verified_interior=None)
    if not any(k == layer for _, _, k in g["lines"]):
        return dict(kind="no_local_copper", verified_interior=False)
    from shapely import Point, LineString, box, union_all

    nets = [by_net[name] for name in pair["nets"]]
    sides = [[v for v in r["vias"] if v["last"] == n] for r in nets]
    if any(len(a) != 2 for a in sides):
        return dict(kind="unsupported_transition_count", verified_interior=None)
    # Select the axis from the two signal transitions on one rail.
    a, z = [v["at"] for v in sides[0]]
    axis = 1 if a[0] == z[0] else 0
    other = 1 - axis
    if a[other] != z[other]:
        return dict(kind="unsupported_axis", verified_interior=None)
    ends = [sorted(side, key=lambda v: v["at"][axis]) for side in sides]
    start, end = sorted([a[axis], z[axis]])
    if any(
        [p["at"][axis] for p in side] != [start, end]
        or side[0]["at"][other] != side[1]["at"][other]
        for side in ends
    ):
        return dict(kind="unsupported_offsets", verified_interior=None)
    lo, hi = sorted(side[0]["at"][other] for side in ends)
    etch = policy["etch"]
    reserve = pair.get("fold_reserve_um", 0)
    check(type(reserve) is int and reserve >= 0, "invalid launch reserve")
    setback = (
        max(
            max((v["land"] + b["line"]) / 2 + b["gap"], (v["anti"] + b["line"]) / 2)
            for side in sides
            for v in side
        )
        + 2 * etch
        + reserve
    )
    check(end - start > 2 * setback, "no interior underlay span")
    traces = [
        LineString((a, z)).buffer(
            g.get("width_um", {}).get(str(i), b["line"]) / 2 - etch, quad_segs=32
        )
        for i, (a, z, k) in enumerate(g["lines"])
        if k == layer
    ]
    body = union_all(traces)
    height = b["dielectric"][layer - 1]

    def span(scale):
        h = 8 * height * scale
        xy = (lo - h, start + setback, hi + h, end - setback)
        return box(*xy) if axis == 1 else box(xy[1], xy[0], xy[3], xy[2])

    interior = span(1)
    worst = span(max(x["dielectric_scale"] for x in q["link"]["corners"]))
    targets = [[], []]
    center = interior.centroid
    groups = [body] if body.geom_type == "Polygon" else list(body.geoms)
    for group in groups:
        if not group.covers(center):
            continue
        for v in g["vias"]:
            pos = v["at"]
            if not (
                v["first"] <= pair["reference"] <= v["last"]
                and v["first"] <= layer <= v["last"]
                and not {layer, pair["reference"]}.intersection(v["nfp"])
            ):
                continue
            which = 0 if pos[axis] < start else 1 if pos[axis] > end else None
            if (
                which is not None
                and group.covers(Point(pos))
                and max(dist(pos, p[which]["at"]) for p in ends) <= pair["stitch"]
            ):
                targets[which].append(pos)
    gaps = {
        r["net"]: sum(
            LineString((x, y)).difference(body).length
            for x, y, k in r["lines"]
            if k == n
        )
        for r in nets
    }
    return dict(
        kind="local_ground",
        layer=layer,
        verified_interior=body.covers(interior) and all(targets),
        through_stitches_um=targets,
        width_margin_um=8 * height,
        verified_length_candidate_um=end - start - 2 * setback,
        excluded_each_end_um=setback,
        uncovered_interior_um2=interior.difference(body).area,
        uncovered_max_height_um2=worst.difference(body).area,
        uncovered_centerline_um=gaps,
        scope="Union of etched ground traces only. Excludes via lands. Interior between launch exclusions only. No impedance or EMC bound.",
    )


def screened(q, request, common, book, process):
    d = usb.deck_check(q, book)
    check(not d["issues"], f"CAD violations {d['issues']}")
    check(q["board"]["size"] == request["size_um"], "outline")
    check(q["link"] == request["link"], "changed link contract")
    check(len(q["board"]["copper"]) == 4, "layer count")
    check(
        request["vbus_v"] == [4.75, 5.25]
        and request["max_ma"] == 90
        and request["logic_v"] == 3.3,
        "electrical brief",
    )
    cp = profile(q, d["contract"], book)
    e = electrical(book, cp, request, common)
    m = production(q, book, d, common, process)
    physical = copper(q, book, d)
    physical["fold_reference"] = local_ground(q, d, process)
    return dict(
        schema="USBScreen/1",
        hardware=False,
        qualified=False,
        scope="Offline, single full-speed bus-powered bridge, no PD",
        deck=d,
        sources=cp["sources"],
        evidence=(SOURCES | dict(connector=book["parts"][cp["ports"]["connector"]]["locator"])
                  if cp["ports"]["connector"] == "USB4216-03-A" else SOURCES),
        electrical=e,
        assembly=m,
        copper=physical,
    )


def draw(q, book, common, review, kind):
    """Freeze physical supply pins and any divider leakage point from the actual assembly."""
    d = review["deck"]["contract"]
    cp = book["interfaces"][d["interface"]]
    app = book["interfaces"]["usbc_sink"]
    j = d["connector"] + "."
    u = d["bridge"] + "."
    source = [j + str(app["vbus_pins"][0]), j + str(app["ground_pins"][0])]
    power = u + str(cp["vbus_pin"])
    pins = usb.connected(q, book)
    ep = u + str(book["parts"][cp["mpn"]]["ep"]["pin"])
    current = review["electrical"]["current"]
    voltage = 5.0 if kind == "active" else review["electrical"]["rails"]["source_v"][1]
    loads = []
    watts = {}

    def load(pin, ret, amps):
        loads.append(dict(source=source, sink=[pin, ret], voltage_v=voltage, amps=amps))

    amps = current["budget_ma"] / 1000
    if kind == "active":
        amps = current["active_typ_with_usb_pullup_ma"] / 1000

        def resistor(value, net):
            found = [
                s
                for s, t in pins.items()
                if t == net
                and book["parts"][q["bom"][s.split(".")[0]]]["parameters"].get("r_ohm")
                == value
            ]
            check(len(found) == 1, "ambiguous divider")
            return found[0]

        top, bottom = cp["divider_upper_ohm"], cp["divider_lower_ohm"]
        i = voltage / (top + bottom)
        feed = resistor(top, d["vbus"])
        sense = pins[u + str(cp["sense_pin"])]
        other = resistor(bottom, sense).split(".")[0]
        (ret,) = [k for k in q["nets"][d["ground"]] if k.split(".")[0] == other]
        load(feed, ret, i)
        watts.update({feed: i * i * top, ret: i * i * bottom})
        tv = d["vbus_esd"] + "."
        leak = review["electrical"]["esd"]["leak_vbus_5v_max_na"] * 1e-9
        load(tv + "1", tv + "2", leak)
        watts[tv + "1"] = voltage * leak
    load(power, ep, amps)
    watts[ep] = voltage * amps
    return dict(
        ambient_c=common["ambient_c"][1],
        h_w_m2k=10,
        pitch_um=500,
        plane_refinement=4,
        loads=loads,
        watts=watts,
        basis="Conditional terminal loads. Device heat corrected for copper loss, no useful export. No package, contact or maximum guarantee.",
        max_rise_c=common["max_temperature_rise_c"],
        max_drop_fraction=common["dc_path_drop_fraction_max"],
        heat_model="point" if kind == "point" else "slices",
    )


def corners(answer, review, request):
    """Solve both contact choices on the exported converged conductances.
    The secondary contact is passive in the design. This changes only the RHS in the comparison solver."""
    import numpy as np
    from rails_033 import direct
    from itertools import product

    ports = review["deck"]["contract"]
    u, j = ports["bridge"] + ".", ports["connector"] + "."
    i = request["max_ma"] * 1e-3
    cases = {}
    for code, pins in (
        ("vbus", [(j + s, u + "7") for s in ("2", "11")]),
        ("ground", [(u + s, j + r) for s, r in product(("3", "29"), ("1", "12"))]),
    ):
        (row,) = [r for r in answer["conductors"] if r["net"] == ports[code]]
        for source, sink in pins:
            src = row["nodes"][source]
            end = row["nodes"][sink]
            rhs = np.zeros(len(row["injection_a"]))
            rhs[src] = i
            rhs[end] = -i
            potentials, res = direct(row["conductance_s"], rhs)
            drop = float(potentials[src] - potentials[end])
            check(
                drop >= 0 and abs(drop * i - res["gradient_energy"]) < 1e-8,
                "DC corner energy",
            )
            cases[source, sink] = (drop * 1000, res["residual_inf"])
    result = []
    for vbus, ground, pad in product(("2", "11"), ("1", "12"), ("3", "29")):
        feed, r1 = cases[j + vbus, u + "7"]
        ret, r2 = cases[u + pad, j + ground]
        total = feed + ret
        result.append(
            dict(
                source=[j + vbus, j + ground],
                load=[u + "7", u + pad],
                feed_mv=feed,
                return_mv=ret,
                max_residual_a=max(r1, r2),
                drop_mv=total,
                min_vregin_v=request["vbus_v"][0] - total / 1000,
            )
        )
    return result


def sweep(q, book, request, common, review, exe):
    from common_024 import run
    from rails_033 import review as independent

    check(__debug__, "do not run the independent checks with -O")
    operations = []
    key = None
    for kind in ("active", "point", "slices"):
        case = draw(q, book, common, review, kind)
        packet = dict(
            op="rail_audit", conditions=case, board=q["board"], routes=q["routes"]
        )
        source_w = sum(x["voltage_v"] * x["amps"] for x in case["loads"])
        check(
            abs(sum(case["watts"].values()) - source_w) < 1e-12, "initial power split"
        )
        # Charge I^2 R to copper exactly once. The IC and its EP are represented
        # by a fixed-power heat source, so an outer fixed point is needed.
        gross = case["watts"].copy()
        history = []
        for _ in range(6):
            trial = run(packet, exe=exe)
            balance = sum(case["watts"].values()) + trial["copper_w"] - source_w
            history.append(
                dict(
                    error_w=balance, status=trial["status"], rise_k=trial["max_rise_k"]
                )
            )
            if not trial["converged"] or abs(balance) < 1e-9:
                break
            for load, terminal in zip(case["loads"], trial["terminals"], strict=True):
                check(load["sink"] == terminal["sink"], "power sink order")
                for pad in set(load["sink"]).intersection(gross):
                    case["watts"][pad] = (
                        gross[pad] * terminal["actual_v"] / load["voltage_v"]
                    )
        result = run(
            dict(packet, detail=True, matrices=True),
            exe=exe,
        )
        check(not result["qualified"] and not result["measured"], "non-offline report")
        check(result["board"] == (key or result["board"]), "changed board")
        key = result["board"]
        entry = dict(
            kind=kind,
            source_power_w=source_w,
            heat_allocation=history,
            residual_w=sum(case["watts"].values()) + result["copper_w"] - source_w,
            conditions=case,
            result={
                k: result[k]
                for k in (
                    "status",
                    "ok",
                    "converged",
                    "terminals",
                    "max_rise_k",
                    "hotspot",
                    "thermal_margin_k",
                    "copper_w",
                    "balance_w",
                    "iterations",
                )
            },
        )
        operations.append(entry)
        if not result["converged"]:
            continue
        check(abs(entry["residual_w"]) < 1e-8, "power allocation convergence")
        entry["comparison"] = independent(result, case)
        if kind == "slices":
            rows = corners(result, review, request)
            v = request["vbus_v"][0]
            entry["contact_sensitivity"] = dict(
                rows=rows,
                worst=max(rows, key=lambda x: x["drop_mv"]),
                drop_limit_mv=1000 * v * common["dc_path_drop_fraction_max"],
                basis="Single supply and single ground contact extremes. Eight independent injections, fixed conductance at final temperature, no pin role changes. No external lead or package. No thermal re-iteration per contact.",
            )
        del result
    return dict(
        board=key,
        executable=dt.digest(exe),
        variants=operations,
        scope="Active typ 5V + divider nominal fixed current + rated leakage of VBUS TVS at 5 V. Two 90 mA stress loads at 5.25 V. EP centre point and spread EP on sliced sheet. All input power assigned to heat. Other currents, contacts, ramp, inrush, junction and enclosure omitted.",
    )


def readback(q, folder, policy):
    import cam_022
    from link_optimize_042 import geometry

    check(
        not any(r.get("width_um") for r in q["routes"]),
        "per-segment overrides require a specific distance evaluator",
    )
    check(not q["board"]["rules"].get("width_um"), "net width override not reviewed")
    report = cam_022.verify(folder, q["board"], q["routes"])
    check(report["status"] == "consistent" and not report["qualified"], "CAM result")
    edges = geometry(q["board"], q["routes"], policy)
    return dict(
        replay=report,
        nominal_geometry=edges,
        manifest_sha256=dt.digest(folder / "manifest.json"),
    )


def controls(q, base, common, book, policy):
    prior = usb.wiring_negatives(q, book)
    args = [q, base, common, book, policy]
    d = usb.wiring(q, book)

    def device(z, k):
        return next(p for p in z["board"]["parts"] if p["id"] == d[k])

    def lands(z, k):
        return device(z, k)["package"]["lands"]

    def profile_pin(c):
        return c["parts"][c["interfaces"][d["interface"]]["mpn"]]

    def disconnect(z):
        target = pin_xy(z["board"])[d["connector"] + ".8"]
        (r,) = [r for r in z["routes"] if r["net"] == d["dp"]]
        r["lines"] = [
            (a, b, j) for a, b, j in r["lines"] if target not in ((*a, j), (*b, j))
        ]
        r["vias"] = [v for v in r["vias"] if tuple(v["at"]) != target[:2]]

    faults = {}
    for label, idx, change in [
        ("B_contact_missing", 0, disconnect),
        (
            "ESD_input_detached",
            0,
            lambda x: device(x, "vbus_esd")["bind"].update({"1": d["vdd"]}),
        ),
        (
            "unverified_part_source",
            0,
            lambda x: device(x, "data_esd")["package"]["source"].update(ref=""),
        ),
        ("EP_width", 0, lambda x: lands(x, "bridge")["29"].update(size=[3150, 3350])),
        ("EP_mask", 0, lambda x: lands(x, "bridge")["29"].update(mask=[3450, 3470])),
        (
            "EP_vip",
            0,
            lambda x: lands(x, "bridge")["29"].update(vip_um=[[0, 0, 300, 260, 600]]),
        ),
        (
            "perimeter_web",
            0,
            lambda x: lands(x, "bridge")["1"].update(mask=[1070, 440]),
        ),
        (
            "connector_stencil",
            0,
            lambda x: lands(x, "connector")["5"].update(paste=[0, 0]),
        ),
        ("thin_stack", 0, lambda x: x["board"]["dielectric"].__setitem__(1, 200)),
        ("width_rule_reduced", 0, lambda x: x["board"].update(line=149)),
        (
            "finished_via_reduced",
            0,
            lambda x: next(v for r in x["routes"] for v in r["vias"]).update(
                finished=200
            ),
        ),
        ("limit_relaxed", 0, lambda x: x["link"].update(max_ohm=100)),
        ("skew_relaxed", 0, lambda x: x["link"].update(max_skew_ps=100)),
        ("removed_corner", 0, lambda x: x["link"]["corners"].pop()),
        ("current_limit_relaxed", 1, lambda x: x.update(max_ma=100)),
        ("divider_below_VIH", 2, lambda x: x.update(dc_path_drop_fraction_max=0.08)),
        (
            "substituted_typ_for_max",
            3,
            lambda x: profile_pin(x)["parameters"].update(active_max_a=0.0095),
        ),
        (
            "out_of_regulation",
            3,
            lambda x: profile_pin(x)["limits"].update(vregin_regulated_min_v=4.75),
        ),
        (
            "reverse_standoff",
            3,
            lambda x: x["parts"][x["interfaces"]["vbus_esd"]["mpn"]]["limits"].update(
                input_v=[-5, 5]
            ),
        ),
        (
            "insufficient_Rd",
            3,
            lambda x: x["interfaces"]["usbc_sink"].update(cc_tolerance_pct=1),
        ),
        (
            "sense_leak",
            3,
            lambda x: profile_pin(x)["limits"].update(leak_below_vio_max_a=9e-6),
        ),
    ]:
        trial = deepcopy(args)
        change(trial[idx])
        faults[label] = usb.rejects(lambda: screened(*trial))
    alternate = deepcopy(q)

    def patch_contact(z):
        contact = z["parts"][q["bom"][d["connector"]]]["pins"]
        contact[4], contact[7] = contact[7], contact[4]

    bad = deepcopy(book)
    patch_contact(bad)
    faults["physical_B_pair_swapped"] = usb.rejects(
        lambda: screened(alternate, base, common, bad, policy)
    )
    deck = usb.deck_check(q, book)
    original = local_ground(q, deck, policy)
    if original["kind"] == "local_ground" and original["verified_interior"]:
        for test in ("ground_interior", "ground_stitches"):
            trial = deepcopy(q)
            (ret,) = [r for r in trial["routes"] if r["net"] == d["ground"]]
            removed = original["through_stitches_um"][0]
            if test == "ground_interior":
                ret["lines"] = [
                    line for line in ret["lines"] if line[-1] != original["layer"]
                ]
            else:
                ret["vias"] = [v for v in ret["vias"] if v["at"] not in removed]
            after = local_ground(trial, deck, policy)
            check(after["verified_interior"] is False, "reference loss undetected")
            faults[test] = "FAIL: local return lost"
    return dict(total=len(prior) + len(faults), terminal_and_book=prior, extra=faults)


def dispositions(r, request):
    sense = r["electrical"]["sense"]
    m = r["assembly"]
    lines = r["copper"]
    cases = r.get("power", {}).get("variants", [])
    checks = {
        "terminal_roles_and_passives": "PASS",
        "nominal_artwork": "PASS" if r.get("cam") else "UNKNOWN",
        "conditional_sense_at_VIH": "PASS"
        if sense["below_vio_margin_v"] > 0
        else "FAIL",
        "exact_EP_chamfer": "PASS" if m["chamfer_exact"] else "UNSUPPORTED",
        "mask_nominal": "PASS"
        if min(m["nominal_web_margin_um"], m["nominal_margin_um"]) >= 0
        else "FAIL",
        "mask_as_built_sensitivity": "PASS"
        if m["conservative_min_margin_um"] >= 0
        else "FAIL",
        "adjacent_whole_plane_on_both_faces": "FAIL"
        if any(
            v["no_adjacent_ground_um"] > 0
            for v in lines["data_plane_projection"].values()
        )
        else "PASS",
        "fold_interior_only": {True: "PASS", False: "FAIL", None: "UNKNOWN"}[
            lines["fold_reference"]["verified_interior"]
        ],
        "tvs_on_shortest_usb_data": "PASS"
        if all(
            a["tvs_on_shortest"]
            for item in lines["orientations"]
            for a in item["pair"].values()
        )
        else "FAIL",
        "tvs_on_shortest_vbus": "PASS"
        if all(a["tvs_on_shortest"] for a in lines["vbus_tvs_paths"])
        else "FAIL",
        "current_guarantee": "UNKNOWN",
        "external_uart_compatibility": "UNKNOWN",
        "actual_load_temperature": "UNKNOWN",
        "ESD_system": "UNKNOWN",
        "USB_FS_compliance": "UNKNOWN",
        "unpowered_peer": "UNKNOWN",
        "independent_skew_sensitivity": "PASS"
        if max(a["independent_er_skew_ps"] for a in lines["orientations"])
        <= request["link"]["max_skew_ps"]
        else "FAIL",
        "pad_via_branch_impedance": "UNKNOWN",
        "stencil_and_process_signoff": "UNKNOWN",
    }
    for row in cases:
        checks["thermal_sensitivity_" + row["kind"]] = (
            "PASS" if row["result"]["ok"] else "FAIL"
        )
        if "contact_sensitivity" in row:
            c = row["contact_sensitivity"]
            checks["dc_contact_sensitivity"] = (
                "PASS" if c["worst"]["drop_mv"] <= c["drop_limit_mv"] else "FAIL"
            )
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument(
        "--ledger",
        type=Path,
        help="provide the earlier intended BOM and nets for route-only results",
    )
    parser.add_argument(
        "--access", type=Path, help="separate power_access design with probes"
    )
    parser.add_argument("--cam", type=Path)
    parser.add_argument(
        "--exe",
        type=Path,
        help="add native thermal sensitivity and independent sparse comparison",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--faults", action="store_true")
    args = parser.parse_args()
    check(__debug__, "do not run with -O")
    b = dt.verified(BOOK)
    process = dt.verified(PROCESS)
    common = dt.read(PUBLIC)["common"]
    p = dt.read(BASE)
    design = dt.read(args.design)
    q = project(design, dt.read(args.ledger) if args.ledger else None)
    key_claim = design.get("result", design).get("key")
    if args.access:
        a = dt.read(args.access)
        z = a.get("candidate", a)
        if key_claim and z.get("base_key"):
            check(z["base_key"] == key_claim, "power access parent key")
        key_claim = z.get("key")
        for first in q["routes"]:
            if first["net"] not in z["board"]["probes"]:
                check(first in z["routes"], "unrelated route changed in power access")
        for key in ("board", "routes", "link"):
            if key == "board":
                before, after = deepcopy(q[key]), deepcopy(z[key])
                before.pop("probes", None)
                after.pop("probes", None)
                check(before == after, "power access changed base board")
            q[key] = z.get(key, q[key]) if key == "link" else z[key]
    result = screened(q, p, common, b, process["ML23"])
    result["sha256"] = {
        name: dt.digest(path)
        for name, path in dict(
            book=BOOK,
            process=PROCESS,
            public=PUBLIC,
            base=BASE,
            design=args.design,
            ledger=args.ledger,
            access=args.access,
        ).items()
        if path
    }
    if args.cam:
        result["cam"] = readback(q, args.cam, process)
    if args.exe:
        result["power"] = sweep(q, b, p, common, result, args.exe.resolve())
        check(
            not key_claim or result["power"]["board"] == key_claim,
            "copper re-evaluation key mismatch",
        )
    if args.faults:
        result["rejected"] = controls(q, p, common, b, process["ML23"])
    result["columns"] = dispositions(result, p)
    result["status"] = "HOLD"
    result["limits"] = [
        "PASS and FAIL refer to the indicated check only. Sensitivity failures are retained independently of measured behaviour.",
        "No inference of full impedance, actual load temperature, electrical safety, USB compliance, ESD immunity, or manufacturing approval.",
    ]
    dt.save(args.out, result)
    print(
        json.dumps(
            dict(
                status=result["status"],
                columns=result["columns"],
                faults=result.get("rejected", {}).get("total", 0),
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
