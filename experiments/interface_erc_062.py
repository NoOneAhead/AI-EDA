"""Independent ERC for the two-port CAN and half-duplex RS-485 compiler.
The electrical source is the verified catalog and selected schematic.
Only explicit through holes connect the two faces. A thermal stress case
cannot grant or erase a guaranteed rating.
"""

import argparse
from copy import deepcopy
from itertools import permutations
import json
import math
from pathlib import Path

import can_evidence_047 as bus
import carrier_physical_061 as carrier
from can_evidence_047 import need, dt, prior
from mcu_evidence_048 import top_graph, shortest


def catalog(root=Path(".")):
    """Resolve all three books, including parts imported by the regulator."""
    library = Path(root) / "library"
    books, evidence = {}, {}
    for name, schema in (
        ("can485", "Can485Parts/1"),
        ("thermal_parts", "ThermalParts/1"),
        ("ddr", "DdrParts/1"),
    ):
        path = library / name / "parts.json"
        parts = dt.verified(path)
        need(parts["schema"] == schema and parts["units"] == "um", "book " + name)
        books[name], evidence[name] = parts, dt.digest(path)
    rev = library / "hdi/revisions.json"
    legacy = dt.verified(library / "hdi/parts23.json")
    b, heat = books["can485"], books["thermal_parts"]
    buck = heat["interfaces"]["buck"]
    incoming = heat["interfaces"]["imports"]["ddr"]
    need(
        len(incoming) == 3
        and set(incoming)
        == {buck[k] for k in ("input_bypass_mpn", "output_bypass_mpn", "inductor")}
        and buck["mpn"] == bus.BUCK
        and not set(b["parts"]).intersection(incoming + [bus.BUCK]),
        "converter import mismatch",
    )
    b["parts"].update({m: books["ddr"]["parts"][m] for m in incoming})
    b["parts"][bus.BUCK] = heat["parts"][bus.BUCK]
    b["interfaces"]["buck"] = buck
    b.update(
        revision=dt.verified(rev)["entries"][bus.CAN][bus.REVISION],
        canonical=legacy[bus.CAN],
        policy=legacy["ML23"],
        library_evidence=evidence,
        hdi_revisions_sha256=dt.digest(rev),
    )
    for m in (bus.CAN, bus.RS, bus.BUCK):
        need(b["parts"][m]["source_sha256"] == prior.HASH[m][1], "source " + m)
    # The shared resistance extractor uses the canonical material from the
    # project root. A relocated import cannot silently substitute another one.
    mat = Path("materials/standard.json")
    need(
        dt.verified(library / mat) == dt.verified(Path("library") / mat), "copper model"
    )
    bus.validate_book(b)
    return b


def circuit(d, b, request):
    s = d["schematic"]
    parts = {a["id"]: a for a in d["board"]["parts"]}
    need(
        len(parts) == len(d["board"]["parts"]) and set(parts) == set(s["bom"]),
        "device set",
    )
    pins = dt.partition(s["nets"], s["nc"])
    roles = {}
    # Port direction is from the perspective of a device attached at the
    # connector. The jumper bars are removable accessories outside the PCB.
    headers = {
        "JPWR": ["source", "source"],
        "JTEST": ["passive"] * 2,
        "JLC": ["passive", "output", "input"],
        "JLR": ["passive", "output", "input", "output"],
        "JBC": ["passive"] * 3,
        "JBR": ["passive"] * 3,
        "JTC": ["passive"] * 2,
        "JTR": ["passive"] * 2,
    }
    mapping = {"ground_in": "ground", "power_in": "power", "io": "signal"}
    for ref, p in parts.items():
        card = b["parts"][s["bom"][ref]]
        pkg = p["package"]
        need(
            p["mpn"] == s["bom"][ref]
            and not p.get("bottom")
            and p["rot"] in (0, 90, 180, 270),
            "placement " + ref,
        )
        need(
            pkg["body"] == card["body_um"]
            and pkg["height"] == card["height_um"]
            and pkg["source"]["ref"] == card["source"],
            "mechanical or provenance " + ref,
        )
        need(
            len(card["functions"])
            == len(pkg["sites"])
            == len(pkg["lands"])
            == len(card["roles"]),
            "site count " + ref,
        )
        types = [mapping.get(k, k) for k in card["roles"]]
        if ref in headers:
            types = headers[ref]
        if ref == "LP":
            types = ["passive", "source"]
        if ref == "UP" and card["parameters"]["pg_open_drain"]:
            types[b["interfaces"]["buck"]["pin_map"]["pg"] - 1] = "unused"
        for index, (site, fn, kind) in enumerate(
            zip(pkg["sites"], card["functions"], types, strict=True), 1
        ):
            key = ref + "." + str(index)
            need(
                site[:3] == [str(index), fn, kind] and site[4] == str(index),
                "pin identity or direction " + key,
            )
            need(
                (kind in ("nc", "unused")) == (pins[key] is None),
                "unlicensed NC " + key,
            )
            roles[key] = kind
        need(
            p["bind"]
            == {n: k for n in card["pins"] if (k := pins[ref + "." + n]) is not None},
            "binding " + ref,
        )
    need(set(roles) == set(pins), "terminal coverage")
    drivers = {}
    for net, group in s["nets"].items():
        drivers[net] = [p for p in group if roles[p] in ("source", "output")]
        required = any(roles[p] in ("power", "ground", "input") for p in group)
        need(
            len(group) >= 2
            and len(drivers[net])
            == int(required or any(roles[p] == "output" for p in group)),
            "source conflict " + net,
        )
    need(len(s["nc"]) == 3, "converter and transceiver NC count")
    active = b["interfaces"]
    for k in ("can", "rs485"):
        m = active[k]["mpn"]
        need(
            b["parts"][m]["parameters"]["bus"]
            == {"can": "classic_can", "rs485": "half_duplex_rs485"}[k],
            "interface type",
        )
    need(active["buck"]["output_v"] == request["logic_v"], "converter voltage")
    # The two independent connector groups, local resistor branches, switch
    # node and supply domains each have their own nets, with one common return.
    endpoints = ["JPWR.1", "JPWR.2", "JTEST.1", "UP.7", "JTC.1", "JTR.1"]
    for ref, ports in (
        ("JLC", (2, 3)),
        ("JLR", (2, 3, 4)),
        ("JBC", (1, 2)),
        ("JBR", (1, 2)),
    ):
        endpoints.extend(f"{ref}.{i}" for i in ports)
    need(
        len(endpoints) == len(s["nets"])
        and {pins[p] for p in endpoints} == set(s["nets"]),
        "independent ports and jumper poles",
    )
    return parts, pins, drivers


def connections(d, b, pins):
    """Face trace witnesses, with ideal interior planes pending independent CAM."""
    board = d["board"]
    routes = {r["net"]: r for r in d["routes"]}
    need(
        len(routes) == len(d["routes"])
        and set(routes) == set(d["schematic"]["nets"])
        and not d["open"],
        "route set",
    )
    physical = bus.bus.physical_pins(board, b)
    need(
        board["planes"] == {"2": pins["JPWR.2"], "3": pins["JTEST.1"]},
        "plane ownership",
    )
    planes = set(board["planes"].values())
    pos = {p: xyz[:2] for group in physical.values() for p, xyz in group.items()}
    need(set(pos) == {p for p in pins if pins[p]}, "physical pin set")
    need(
        set(board["probes"])
        == {n for n, r in routes.items() if r.get("probe")}
        == {pins["JPWR.1"], *planes},
        "probe nets",
    )
    graphs = {}
    summary = {}
    for net, r in routes.items():
        need(all(k in (1, 4) for _, _, k in r["lines"]), "unexpected trace layer")
        vias = set()
        for h in r["vias"]:
            need(
                [h["first"], h["last"], h["drill"]] == [1, 4, "through"]
                and [h["tool"], h["finished"], h["land"]] == board["through_um"]
                and h["finished"] >= board["min_finished_um"],
                "unbound barrel",
            )
            vias.add(tuple(h["at"]))
        need(
            len(vias) == len(r["vias"]) and (net not in planes or vias),
            "duplicate or missing barrel",
        )
        points = {1: {pos[p] for p in physical[net]} | vias, 4: set(vias)}
        if r.get("probe"):
            xy, k = r["probe"]
            points[k].add(tuple(xy))
        adj = {}

        def join(a, z):
            adj.setdefault(a, set()).add(z)
            adj.setdefault(z, set()).add(a)

        for layer in (1, 4):
            graph = top_graph(r, points[layer], surface=layer)
            if layer == 1:
                graphs[net] = graph, vias
            for q, neighbours in graph.items():
                adj.setdefault((q, layer), set())
                for u in neighbours:
                    join((q, layer), (u, layer))
        for v in vias:
            join((v, 1), (v, 4))
            if net in planes:
                join((v, 1), ("plane", net))
        todo = [(next(iter(points[1])), 1)]
        seen = set()
        while todo:
            pt = todo.pop()
            if pt not in seen:
                seen.add(pt)
                todo.extend(adj[pt] - seen)
        need(set(adj) == seen, "disconnected terminal, probe or conductor " + net)
        summary[net] = dict(
            pins=len(physical[net]),
            barrels=len(vias),
            plane=net in planes,
            probe=bool(r.get("probe")),
        )
    return pos, graphs, summary


def bypass(parts, b, pos, pins, graphs):
    interfaces = b["interfaces"]
    buck = interfaces["buck"]

    def connect(pin):
        graph, holes = graphs[pins[pin]]
        paths = [
            (length, h)
            for h in holes
            if (length := shortest(graph, pos[pin], h)) is not None
        ]
        need(paths, "missing plane barrel to " + pin)
        trace, h = min(paths)
        return dict(terminal=pin, via_um=h, top_um=trace)

    def direct(src, dst):
        need(pins[src] == pins[dst] and pins[src] is not None, "power link " + src)
        graph, _ = graphs[pins[src]]
        path = shortest(graph, pos[src], pos[dst])
        need(path is not None, "missing top pickup " + src + " " + dst)
        return dict(start=src, end=dst, top_um=path)

    # Resolve the transceiver pair by geometry, preserving multiplicity.
    needs = [
        (
            unit + "." + str(interfaces[k]["pin_map"]["vcc"]),
            unit + "." + str(interfaces[k]["pin_map"]["gnd"]),
            interfaces[k]["bypass_mpn"],
            interfaces[k]["bypass_nf"] * 1e-9,
        )
        for unit, k in (("UC", "can"), ("UR", "rs485"))
    ]
    need(
        interfaces["can"]["bypass_mpn"] == interfaces["rs485"]["bypass_mpn"],
        "split bypass cards unsupported",
    )
    caps = [ref for ref, p in parts.items() if p["mpn"] == needs[0][2]]
    need(len(caps) == len(needs), "bypass multiplicity")
    chosen = min(
        permutations(sorted(caps)),
        key=lambda order: sum(
            math.dist(pos[src], pos[c + ".1"])
            for c, (src, *_) in zip(order, needs, strict=True)
        ),
    )
    rows = []
    table = [
        *zip(chosen, needs, strict=True),
        ("CIN", ("UP.2", "UP.1", buck["input_bypass_mpn"], buck["input_uf"] * 1e-6)),
        ("COUT", ("LP.2", "UP.1", buck["output_bypass_mpn"], buck["output_uf"] * 1e-6)),
    ]
    need(
        {k for k, p in parts.items() if "c_f" in b["parts"][p["mpn"]]["parameters"]}
        == {ref for ref, _ in table},
        "orphan capacitor",
    )
    for ref, (power, ground, mpn, target) in table:
        c = ref + ".1"
        ret = ref + ".2"
        need(
            parts[ref]["mpn"] == mpn
            and math.isclose(
                b["parts"][mpn]["parameters"]["c_f"], target, rel_tol=1e-12
            )
            and pins[c] == pins[power] != pins[ret]
            and pins[ret] == pins[ground] == pins["JPWR.2"],
            "bypass pair " + ref,
        )
        path = shortest(graphs[pins[c]][0], pos[c], pos[power])
        feed = [connect(power), connect(c)] if path is None else [direct(power, c)]
        rows.append(
            dict(
                ref=ref,
                nominal_uf=target * 1e6,
                supply=power,
                ground=ground,
                feed=feed,
                returns=[connect(ret), connect(ground)],
                separation_um=math.dist(pos[c], pos[power]),
            )
        )
    direct_paths = [direct("UP.6", "COUT.1"), direct("UP.7", "LP.1")] + [
        direct(f"UP.{i}", "UP.9") for i in (1, 4, 5)
    ]
    return dict(
        status="PASS",
        missing=[],
        links=rows,
        pickup=direct_paths,
        scope="Nominal values and actual trace/barrel connectivity. Plane interiors require separate CAM readback. No loop impedance, transient or effective capacitance claim.",
    )


def same(a, z, k, eps=1e-7):
    need(
        type(a) in (int, float)
        and type(z) in (int, float)
        and math.isclose(a, z, rel_tol=1e-10, abs_tol=eps),
        k,
    )


def terminal_balance(template, c, obs):
    """Signed I·ΔV for common returns, absolute drop for the service limit."""
    actual, margins, watts = [], [], 0.0
    for ref, load, port in zip(template, c["loads"], obs["terminals"], strict=True):
        need(
            all(ref[k] == load[k] == port[k] for k in ("source", "sink")),
            "power endpoints",
        )
        same(ref["voltage_v"], load["voltage_v"], "power corner")
        drop = port["feed_mv"] + port["return_mv"]
        actual.append(ref["voltage_v"] - drop * 0.001)
        same(port["actual_v"], actual[-1], "load voltage")
        margins.append(ref["voltage_v"] * 1000 * c["max_drop_fraction"] - abs(drop))
        same(port["drop_margin_mv"], margins[-1], "terminal drop margin")
        watts += load["amps"] * drop * 0.001
    same(obs["copper_w"], watts, "DC copper energy")
    same(obs["balance_w"], 0.0, "heat conservation")
    same(obs["hotspot"][2] - c["ambient_c"], obs["max_rise_k"], "thermal hotspot")
    same(
        obs["thermal_margin_k"],
        c["max_rise_c"] - obs["max_rise_k"],
        "temperature margin",
    )
    return actual, watts, min(margins)


def pressure(doc, b, spec, common, electrical):
    """Independently stamp each demand and recompute nodal balance from terminal observations."""
    v = doc["conversion_review"]
    board = doc["solution"]["key"]
    need(v["key"] == board, "thermal board")
    eta = spec["buck_efficiency"]
    need(
        eta == 0.8 and doc["conversion"]["efficiency_assumed"] == eta,
        "changed stress basis",
    )
    cfg = spec["screening"]
    e = deepcopy(electrical)
    low, high = e["inputs"]["rail_initial_v"]
    vin = e["inputs"]["input_v"][1]
    ia, ib = [i * 0.001 for i in e["inputs"]["driver_ma"]]
    delta = max(25, e["inputs"]["board_limit_c"] - 20)
    bias = bus.bus.range_ohm(b["parts"][b["interfaces"]["can"]["bias_mpn"]], delta)
    limits = v["limits"]
    need(limits["component_delta_k"] == delta, "temperature basis")
    for x, y in zip(limits["bias_ohm"], bias, strict=True):
        same(x, y, "bias at temperature")
    e["logic"]["bias_ohm"] = bias
    same(limits["max_output_ma"], 1000 * (ia + ib + 2 * high / bias[0]), "output load")
    same(
        limits["dir_idle_v"],
        2 * b["parts"][bus.RS]["limits"]["input_leakage_abs_ua"] * 1e-6 * bias[1],
        "bias voltage",
    )
    output = []
    for rows, expected in [
        (v["sensitivity"], [(x, None, cfg["pitch_um"]) for x in (0.9, 0.85, eta)]),
        (
            v["stress"],
            [
                (eta, k, cfg["pitch_um"] // f)
                for k, f in (("point", 1), ("slices", 1), ("point", 2))
            ],
        ),
    ]:
        for row, (eff, kind, pitch) in zip(rows, expected, strict=True):
            obs = row["audit"]
            c = row["conditions"]
            need(
                obs["board"] == board
                and obs["measured"] is False
                and obs["qualified"] is False
                and obs["converged"] is True,
                "unstable or unbound thermal observation",
            )
            need(
                row["efficiency_assumed"] == eff
                and c.get("heat_model") == kind
                and c["pitch_um"] == obs["pitch_um"] == pitch,
                "pressure model",
            )
            need(
                c["ambient_c"] == common["ambient_c"][1]
                and c["h_w_m2k"] == cfg["h_w_m2k"]
                and c["max_rise_c"] == common["max_temperature_rise_c"]
                and c["max_drop_fraction"] == common["dc_path_drop_fraction_max"],
                "pressure boundary",
            )
            if kind:
                plan, reference, update = bus.thermal_case(
                    e, "all_die", eff, spec, common
                )
                template = plan["loads"]
            else:
                expected_power = high * (ia + ib)
                template = [
                    dict(
                        source=["JPWR.1", "JPWR.2"],
                        sink=["UP.2", "UP.1"],
                        voltage_v=vin,
                        amps=expected_power / eff / vin,
                    )
                ]
                for sink, current in ((["UC.3", "UC.2"], ia), (["UR.8", "UR.5"], ib)):
                    template.append(
                        dict(
                            source=["LP.2", "UP.1"],
                            sink=sink,
                            voltage_v=low,
                            amps=current,
                        )
                    )
                if eff == eta:
                    need(
                        c["loads"] == doc["recommended_conditions"]["loads"],
                        "nominal case",
                    )
            actual, residual, drop_margin = terminal_balance(template, c, obs)
            if kind:
                update(actual)
                watts = plan["watts"]
                same(
                    row["external_dir_w"],
                    reference["external_dir_heat_w"],
                    "direction heat",
                )
                for k in ("converter_input_w", "output_w"):
                    same(row[k], reference[k], k)
                same(
                    row["source_total_w"],
                    row["external_dir_w"]
                    + c["loads"][0]["amps"] * c["loads"][0]["voltage_v"],
                    "source total",
                )
                last = row["power_iterations"][-1]
                same(last["feed_v"], actual[0], "last feed")
                same(last["source_residual_w"], row["residual_w"], "iteration residual")
                for k in ("source_residual_w", "converter_error_w", "heat_change_w"):
                    same(last[k], 0.0, "nonconverged power balance")
                same(
                    c["loads"][0]["voltage_v"] * c["loads"][0]["amps"]
                    + row["external_dir_w"],
                    sum(watts.values()) + residual,
                    "total power",
                )
                same(
                    row["headroom_margin_v"],
                    actual[0] - high - b["parts"][bus.BUCK]["limits"]["pwm_headroom_v"],
                    "converter headroom",
                )
                same(
                    row["device_margin_v"],
                    min(min(actual[1:3]) - 3, 3.6 - max(actual[1:3])),
                    "powered endpoint margin",
                )
            else:
                watts = {}
                for ref, power in (
                    ("UC", high * ia),
                    ("UR", high * ib),
                    ("UP", expected_power * (1 / eff - 1)),
                ):
                    pins = b["parts"][doc["schematic"]["bom"][ref]]["pins"]
                    watts.update({ref + "." + p: power / len(pins) for p in pins})
            for ref, z in zip(template, c["loads"], strict=True):
                same(ref["amps"], z["amps"], "current")
            need(set(watts) == set(c["watts"]), "power allocation")
            for key in watts:
                same(watts[key], c["watts"][key], "thermal allocation")
                if not kind and eff == eta:
                    same(
                        c["watts"][key],
                        doc["recommended_conditions"]["watts"][key],
                        "nominal power",
                    )
            rise = obs["max_rise_k"]
            passed = (
                0 <= rise <= c["max_rise_c"]
                and drop_margin >= 0
                and (
                    not kind
                    or min(row["device_margin_v"], row["headroom_margin_v"]) >= 0
                )
            )
            need(
                obs["ok"] is passed
                and (not kind or row["ok"] is passed)
                and obs["status"] == ("screened" if passed else "limit_exceeded"),
                "reported violation concealed",
            )
            output.append(
                dict(
                    efficiency_assumed=eff,
                    heat_model=kind or "all_lands",
                    pitch_um=pitch,
                    rise_k=rise,
                    rise_margin_k=c["max_rise_c"] - rise,
                    drop_margin_mv=drop_margin,
                    copper_w=residual,
                    status="PASS" if passed else "FAIL",
                )
            )
    need(
        all(x["status"] == "PASS" for x in output),
        "conditional screen selected after failure",
    )
    return dict(
        cases=output,
        minimum_drop_margin_mv=min(x["drop_margin_mv"] for x in output),
        max_rise_k=max(x["rise_k"] for x in output),
        scope="Demand, current allocation and energy reconstructions from native nodal observations. Efficiency and RS current are scenarios. Independent PDE solution and junction temperature remain unverified.",
    )


def transfer(d, src, report, receipt, engine, archive, exe=None):
    """Replay additional terminal-power trials on the delivered post-DFT copper."""
    from common_024 import read, sha
    from itertools import product

    spec = receipt["design_spec"]
    common = receipt["execution"]["common"]
    v = src["conversion_review"]
    # pressure() independently verified these two pull-up limits at board temperature.
    e = deepcopy(report["electrical"])
    e["logic"]["bias_ohm"] = v["limits"]["bias_ohm"]
    (nominal,) = [
        row
        for row in v["stress"]
        if row["conditions"]["heat_model"] == "point"
        and row["conditions"]["pitch_um"] == spec["screening"]["pitch_um"]
    ]
    model = nominal["conditions"]
    pitch = model["pitch_um"]
    refine = model.get("plane_refinement", 1)
    efficiencies = (spec["buck_efficiency"], 0.65, 0.60)
    provenance = dict(revision=receipt["revision"], engine_sha256=engine)
    routes = bus.canonical(d["routes"])
    if exe is not None:
        need(sha(exe) == engine, "different engine")
        data = bus.thermal(
            {"solution": d},
            {"electrical": e},
            spec,
            common,
            exe,
            efficiencies,
            models=((pitch, "point", refine),),
            provenance=provenance,
        )
    else:
        data = read(archive)
    need(
        data["executable"] == engine and d["key"] == v["key"] == receipt["board"],
        "transfer identity",
    )
    for row, (eta, mode) in zip(
        data["cases"], product(efficiencies, ("all_die", "line_load")), strict=True
    ):
        case, entry, update = bus.thermal_case(e, mode, eta, spec, common)
        case.update(heat_model="point", pitch_um=pitch, plane_refinement=refine)
        obs = row["result"]
        need(
            obs["board"] == d["key"]
            and obs["converged"] is True
            and all(row[k] == v for k, v in entry.items()),
            "unbound line-load result",
        )
        q = row["conditions"]
        actual, copper, drop_margin = terminal_balance(case["loads"], q, obs)
        update(actual)
        need(
            {k: x for k, x in q.items() if k not in ("loads", "watts")}
            == {k: x for k, x in case.items() if k not in ("loads", "watts")}
            and q["watts"].keys() == case["watts"].keys(),
            "transfer conditions",
        )
        for load, applied in zip(case["loads"], q["loads"], strict=True):
            same(load["amps"], applied["amps"], "terminal current")
        for k, w in case["watts"].items():
            same(w, q["watts"][k], "thermal sources")
        supply = q["loads"][0]
        same(
            supply["voltage_v"] * supply["amps"] + entry["external_dir_heat_w"],
            sum(q["watts"].values()) + copper + entry["external_load_w"],
            "double-counted bus power",
        )
        margin = case["max_rise_c"] - obs["max_rise_k"]
        last = row["feedback"][-1]
        same(last["rise_k"], obs["max_rise_k"], "feedback temperature")
        same(last["source_error_w"], 0, "transfer feedback residual")
        same(last["converter_error_w"], 0, "converter feedback residual")
        same(last["thermal_balance_w"], obs["balance_w"], "feedback thermal balance")
        ok = min(margin, drop_margin) >= 0
        need(
            obs["ok"] is ok
            and obs["status"]
            == last["status"]
            == ("screened" if ok else "limit_exceeded"),
            "hidden thermal limit",
        )
        if mode == "all_die" and eta == efficiencies[0]:
            same(
                obs["max_rise_k"],
                nominal["audit"]["max_rise_k"],
                "inconsistent control",
                eps=1e-5,
            )
        # Board.key does not include traces. Bind the complete native replies
        # and each request to the actual post-DFT route set and revision.
        need(
            row.get("binding")
            == dict(
                provenance,
                routes_sha256=routes,
                case_sha256=bus.canonical(
                    [provenance, {k: z for k, z in row.items() if k != "binding"}]
                ),
            ),
            "transfer copper or case digest",
        )
        plan, _, advance = bus.thermal_case(e, mode, eta, spec, common)
        plan.update(heat_model="point", pitch_um=pitch, plane_refinement=refine)
        steps = row["feedback"]
        need(1 <= len(steps) <= 7, "transfer feedback count")
        for i, step in enumerate(steps):
            packet = dict(
                op="rail_audit",
                board=d["board"],
                routes=d["routes"],
                conditions=plan,
                detail=True,
            )
            need(
                bus.canonical(packet) == step["request_sha256"],
                "transfer request copper",
            )
            reply = step["response"]
            need(
                reply["board"] == d["key"]
                and reply["converged"] is True
                and reply["qualified"] is reply["measured"] is False
                and reply["status"] == step["status"]
                and reply["pitch_um"] == pitch
                and reply["max_rise_k"] == step["rise_k"]
                and reply["balance_w"] == step["thermal_balance_w"],
                "transfer feedback response",
            )
            terminal_balance(plan["loads"], plan, reply)
            # Preserve the binary64 values fed back by the program. Rebuilding
            # them from millivolts can differ by one ULP and change the digest.
            volts = [term["actual_v"] for term in reply["terminals"]]
            power = plan["loads"][0]
            delta = (
                power["voltage_v"] * power["amps"]
                + entry["external_dir_heat_w"]
                - entry["external_load_w"]
                - reply["copper_w"]
                - sum(plan["watts"].values())
            )
            error = volts[0] * power["amps"] - entry["converter_input_w"]
            same(step["source_error_w"], delta, "transfer source error", eps=1e-10)
            same(
                step["converter_error_w"], error, "transfer conversion error", eps=1e-10
            )
            final = i + 1 == len(steps)
            need(
                (max(abs(delta), abs(error)) < 1e-8) == final,
                "transfer stopping rule",
            )
            if final:
                need(
                    q == plan and all(reply[k] == v for k, v in obs.items()),
                    "transfer final observation",
                )
            else:
                advance(volts)
    return data


def record_transfer(elec, data):
    """Append only the independently replayed transfer evidence, never to the input load model."""
    from peer_061 import operating_row
    from common_024 import enc
    from hashlib import sha256

    # transfer() enforces coverage, conditions and final power on the same board.
    # Match the archive's byte digest so any stale transfer invalidates this report.
    row = elec["operating"]["M05"]
    pressure = dict(row["pressure"])
    for trial in data["cases"]:
        result = trial["result"]
        key = f"{trial['mode']}_eta_{trial['efficiency_trial']:g}_rise_k"
        need(
            result["board"] == elec["application"]["binding"]["board"]
            and key not in pressure,
            "transfer identity",
        )
        pressure[key] = trial["conditions"]["max_rise_c"] - result["max_rise_k"]
        same(pressure[key], result["thermal_margin_k"], "transfer margin")
    operating = dict(
        elec["operating"], M05=operating_row(row["requires"], pressure, row["margins"])
    )
    return dict(
        elec, operating=operating, transfer_sha256=sha256(enc(data) + b"\n").hexdigest()
    )


def ratings(parts, b, spec, common, e, terms):
    data = {}
    ambient = common["ambient_c"]
    limits = e["inputs"]
    vmax = limits["rail_initial_v"][1]
    vguard = limits["receiver_guard_v"][0]
    vin = limits["input_v"][1]
    for ref, dev in parts.items():
        mpn = dev["mpn"]
        card = b["parts"][mpn]
        info = card["limits"]
        pars = card["parameters"]
        check = {}
        pressure = {}
        # Keep declared supply, rate, temperature, startup and termination
        # limits independent of assumed currents and dissipation profiles.
        if mpn in (bus.CAN, bus.RS):
            rate = spec["can_bps" if mpn == bus.CAN else "rs485_bps"]
            check.update(
                bit_rate_bps=info["max_bps"] - rate,
                min_initial_v=vguard - info["voltage_v"][0],
                max_initial_v=info["voltage_v"][1] - vmax,
                ambient_low_c=ambient[0] - info["ambient_c"][0],
                ambient_high_c=info["ambient_c"][1] - ambient[1],
            )
            requires = "Signal drive, cable, common mode, dynamic dissipation and switching current at actual termination."
            if mpn == bus.RS:
                check["idle_after_valid_supply_v"] = (
                    info["v_il_max_v"] - e["logic"]["dir_undriven_worst_v"]
                )
                requires += " External high-impedance bias during start and turnaround."
        elif mpn == bus.BUCK:
            check.update(
                vin_low_v=limits["buck_min_guard_v"] - info["voltage_v"][0],
                vin_high_v=info["voltage_v"][1] - vin,
                startup_headroom_v=limits["pwm_start_headroom_v"],
            )
            pressure["rated_ma"] = info["rated_ma"] - limits["worst_trial_ma"]
            requires = "Minimum efficiency, loaded output error, startup and thermal impedance under actual demand."
        elif "pitch_um" in pars:
            check["pitch_um"] = -abs(pars["pitch_um"] - 2540)
            if ref in ("JTC", "JTR"):
                plug = b["accessories"][b["interfaces"]["termination"]["accessory"]]
                check["shunt_entry_um"] = (
                    pars["post_height_um"] - plug["min_insertion_um"]
                )
                requires = "Fitted shunt contact resistance and simultaneous current rating over temperature."
            else:
                requires = "Mating part, service current per contact, simultaneous load and thermal derating."
        elif "c_f" in pars:
            check["rated_v"] = info["rated_v"] - (vin if ref == "CIN" else vmax)
            requires = "Effective capacitance with temperature, DC bias, ESR and permissible ripple."
        elif "l_h" in pars:
            check["rated_v"] = info["rated_v"] - vin
            pressure["thermal_reference_a"] = (
                info["irp_40k_a"] - limits["worst_trial_ma"] / 1000
            )
            requires = "Peak ripple current, guaranteed saturation and hot DCR. 40 K reference does not qualify board temperature."
        elif mpn == b["interfaces"]["termination"]["resistor"]:
            path = terms["paths"][{"RTC": "can", "RTR": "rs"}[ref]]
            check["contact_budget_ohm"] = path["remaining_for_contacts_and_other_ohm"]
            pressure["derated_w"] = path["derated_w_at_75c"] - path["resistor_max_w"]
            requires = "Actual line voltage, pulse duty and terminal-film temperature."
        elif "r_ohm" in pars:
            check["rated_v"] = info["rated_v"] - vmax
            pressure["reference_w_at_70c"] = (
                info["rated_w_70c"] - vmax * vmax / e["logic"]["bias_ohm"][0]
            )
            requires = (
                "Worst applied port voltage, transient loading and resistor derating."
            )
        else:
            raise ValueError("unclassified rating " + ref)
        need(
            all(
                type(v) in (int, float) and math.isfinite(v)
                for m in (check, pressure)
                for v in m.values()
            ),
            "nonfinite rating",
        )
        violations = [k for k, v in check.items() if v < 0]
        data[ref] = dict(
            mpn=mpn,
            source=card["source"],
            locator=card["locator"],
            requires=requires,
            limits=info,
            margins=check,
            pressure=pressure,
            pressure_exceeded=sorted(k for k, v in pressure.items() if v < 0),
            violations=violations,
            status="FAIL" if violations else "UNKNOWN" if requires else "PASS",
        )
    failed = sorted(k for k, v in data.items() if v["status"] == "FAIL")
    missing = sorted(k for k, v in data.items() if v["status"] == "UNKNOWN")
    return dict(
        components=data,
        failed=failed,
        missing=missing,
        status="FAIL" if failed else "UNKNOWN" if missing else "PASS",
        scope="Manufacturer limits and conditional nominal stress. No unreviewed application load or accessory assumed.",
    )


def operating(app, e, terms, screen):
    """Separate supplier limits, assumptions and missing operating boundaries."""
    out = {}

    from peer_061 import operating_row

    def add(key, values, missing, *, pressure=False, scenarios=None):
        out[key] = operating_row(
            missing, values if pressure else scenarios or {}, {} if pressure else values
        )

    p = e["inputs"]
    io = e["logic"]
    add(
        "M03",
        dict(output_ma_at_scenario=p["buck_capacity_ma"] - p["worst_trial_ma"]),
        [app["components"][k]["requires"] for k in ("UC", "UR")],
        pressure=True,
    )
    add(
        "M04",
        dict(
            first_initial_v=p["remaining_initial_voltage_margin_v"][0],
            last_initial_v=p["remaining_initial_voltage_margin_v"][1],
            minimum_declared_mv=screen["minimum_drop_margin_mv"],
        ),
        ["Loaded converter voltage and real port demand at board temperature."],
        pressure=True,
    )
    add(
        "M05",
        dict(
            declared_rise_k=min(r["rise_margin_k"] for r in screen["cases"]),
            **{
                ref + "." + name: value
                for ref, part in app["components"].items()
                for name, value in part["pressure"].items()
                if name != "rated_ma"
            },
        ),
        [
            "Actual dissipation including termination resistors, convection, material tolerances and junction thermal network."
        ],
        pressure=True,
    )
    add(
        "M06",
        dict(initial_headroom_v=p["pwm_start_headroom_v"]),
        [app["components"][k]["requires"] for k in ("UP", "LP", "CIN", "COUT")],
    )
    add(
        "M07",
        {
            name + "_remaining_ohm": row["remaining_for_contacts_and_other_ohm"]
            for name, row in terms["paths"].items()
        },
        [
            "Mated header and shunt contacts, external transceiver drive, line timing and cable load."
        ],
        scenarios=dict(
            rs_3v3_host_at_lowest_vcc_v=-io["external_3v3_overdrive_at_lowest_vcc_v"]
        ),
    )
    add(
        "M08",
        dict(undriven_direction_after_valid_v=io["low_v"] - io["dir_undriven_worst_v"]),
        [
            "Before valid supply and during enable transitions. External controller must be specified."
        ],
        scenarios=dict(dir_200ua_injection_v=-io["dir_excess_at_200ua_v"]),
    )
    return out


def dft_edits(src, actual, *, layers=4, bends=False):
    expected = deepcopy(src["solution"]["routes"])
    plan = {row["net"]: row for row in expected}
    for addition in actual["added"]:
        row = plan[addition["net"]]
        need(row.get("probe") is None, "duplicate DFT probe")
        end = addition["at"]
        start = addition["from"]
        layer = addition["layer"]
        corner = addition.get("bend", start)
        axes = []
        length = 0
        for a, b in ((start, corner), (corner, end)):
            if a == b:
                continue
            delta = [x - y for x, y in zip(a, b, strict=True)]
            leg = round(math.dist(a, b))
            need(len(delta) == 2 and delta.count(0) == 1 and leg % 250 == 0, "non-grid probe leg")
            axes.append(delta.index(0))
            length += leg
            row["lines"].append([a, b, layer])
        need(
            layer in (1, layers) and addition["added_um"] == length
            and ((bends and len(set(axes)) == 2 and length <= 8000)
                 if "bend" in addition else length <= 6000),
            "DFT extension geometry",
        )
        row["probe"] = [end, layer]
    need(expected == actual["routes"], "DFT changed existing copper")


def feedback(src, pos, pins, routes):
    branches = src["local_sense"]["branches"]
    targets = {(a["source"], a["target"]) for a in branches}
    need(
        len(branches) == len(targets)
        and targets
        == {("UP.6", "COUT.1"), ("UP.1", "UP.9"), ("UP.4", "UP.9"), ("UP.5", "UP.9")},
        "local pickup coverage",
    )
    copper = {p["net"]: p["lines"] for p in routes}
    for a in branches:
        p, q = a["source"], a["target"]
        points = a["path"]
        need(
            tuple(points[0]) == pos[p]
            and tuple(points[-1]) == pos[q]
            and pins[p] == pins[q],
            "pickup endpoints",
        )
        edges = copper[pins[p]]
        length = 0.0
        for u, v in zip(points, points[1:]):
            need(
                u != v and ([u, v, 1] in edges or [v, u, 1] in edges),
                "declared pickup not in copper",
            )
            length += math.dist(u, v)
        need(abs(a["length_um"] - length) <= len(points) * 0.5, "pickup length")


def states(src, b):
    r = b["parts"][b["interfaces"]["termination"]["resistor"]]["parameters"]
    lo, hi = [r["r_ohm"] * (1 + s * r["tolerance_pct"] / 100) for s in (-1, 1)]
    term = src["schematic"]["ratings"]["termination"]
    for x, y in zip([lo, hi], term["resistor_ohm"], strict=True):
        same(x, y, "termination tolerance")
    actual = set()
    for row in term["states"]:
        pair = tuple(row[key + "_shunt"] for key in ("can", "rs485"))
        need(
            all(type(x) is bool for x in pair) and pair not in actual, "duplicate state"
        )
        actual.add(pair)
        for key, closed in zip(("can", "rs485"), pair, strict=True):
            need(
                row[key + "_local_ohm"] == (term["resistor_ohm"] if closed else None),
                "incorrect jumper state",
            )
    need(len(actual) == 4, "independent termination coverage")


def history(idx, src, d, request, stock, common, b):
    baseline, recovery = idx["earlier_attempts"]
    active = idx["design_spec"]
    order = sorted(
        (card["dielectric_um"][0], card["entry"]) for card in stock["choices"]
    )
    expected = dict(
        request,
        detail=True,
        package_revisions=active["package_revisions"],
        stock_entry=order[0][1],
    )
    need(
        baseline["stage"] == "original_supply"
        and baseline["ok"] is False
        and baseline["status"] == "screen_failed"
        and baseline["source"] == expected
        and baseline["key"] == baseline["coupled"]["board"],
        "baseline trigger",
    )
    initial = baseline["coupled"]
    limit = common["max_temperature_rise_c"]
    same(initial["thermal_margin_k"], limit - initial["max_rise_k"], "baseline margin")
    same(
        initial["hotspot"][2] - common["ambient_c"][1],
        initial["max_rise_k"],
        "baseline hotspot",
    )
    old, original = baseline["schematic"]["bom"], b["interfaces"]["power"]
    need(
        old["UP"] == original["ldo"]
        and "LP" not in old
        and old["CIN"] == old["COUT"] == original["bypass_mpn"]
        and initial["converged"] is True
        and initial["ok"] is False
        and initial["status"] == "limit_exceeded"
        and initial["thermal_margin_k"] < 0
        and initial["pitch_um"] == request["screening"]["pitch_um"],
        "missing original thermal violation",
    )

    def keep(s):
        fixed = {
            ref: mpn
            for ref, mpn in s["bom"].items()
            if ref not in ("UP", "LP", "CIN", "COUT")
        }
        pins = dt.partition(s["nets"], s["nc"])
        return fixed, {
            k: v for k, v in pins.items() if k.split(".")[0] not in ("UP", "LP")
        }

    need(keep(baseline["schematic"]) == keep(src["schematic"]), "repair changed ports")
    old_rating = baseline["schematic"]["ratings"]
    new_rating = src["schematic"]["ratings"]
    need(
        all(old_rating[k] == new_rating[k] for k in ("default", "vin_v", "rate_bps"))
        and old_rating["termination"]["states"] == new_rating["termination"]["states"]
        and old_rating["ldo_rated_ma"] == original["rated_ma"]
        and all(
            baseline["schematic"][k] == src["schematic"][k]
            for k in ("accessory", "accessory_count")
        ),
        "repair changed service or termination states",
    )
    trials = recovery["result"]
    rows = trials["history"]
    need(
        recovery["stage"] == "converter"
        and trials["status"] == "candidate"
        and trials["conditional_screen"] is True
        and trials["accepted"] is False
        and trials["adopted"] is False
        and trials["acceptance"] == "unknown"
        and trials["qualified"] is False
        and trials["measured"] is False
        and len(rows) == trials["attempts"] > 0
        and all(x["conditional_screen"] is False and x["reason"] for x in rows[:-1]),
        "repair history",
    )
    variants = [
        (h, entry, s)
        for h, entry in order
        for s in ((True, False) if "balance_ground" in active else (None,))
    ]
    need(len(rows) <= len(variants), "material list exceeded")
    for row, (height, entry, spread) in zip(rows, variants[: len(rows)], strict=True):
        q = dict(
            expected,
            buck_efficiency=active["buck_efficiency"],
            local_pickup=True,
            stock_entry=entry,
        )
        if spread is not None:
            q["balance_ground"] = spread
        need(
            row["source"] == q and row["outer_um"] == height,
            "stack order or changed scenario",
        )
    last = rows[-1]
    observation = src["conversion_review"]
    need(
        last["source"] == active
        and last["key"] == d["key"] == trials["key"]
        and last["conditional_screen"] is True
        and last["screened_before_probes"] is True
        and src["conditional_screen"] is True
        and src["coupled"]["board"] == src["key"]
        and last["trials"] == src["trials"]
        and trials["holds"] == observation["holds"]
        and observation["sensitivity"][-1]["audit"] == idx["power"]
        and src["local_sense"] == src["solution"]["local_sense"]
        and last.get("surface") == src["solution"].get("surface"),
        "different selected trial",
    )
    same(
        last["point_before_probes_k"],
        src["coupled"]["max_rise_k"],
        "thermal before DFT",
    )
    same(last["field_before_probes_k"], src["rise_c"], "spread before DFT")
    same(
        last["max_stress_k"],
        max(x["audit"]["max_rise_k"] for x in observation["stress"]),
        "stress maximum",
    )
    same(last["max_stress_k"], trials["max_stress_k"], "stress selection")
    same(
        last["min_headroom_v"],
        min(x["headroom_margin_v"] for x in observation["stress"]),
        "headroom",
    )
    for entry, row in zip(last["sweep"], observation["sensitivity"], strict=True):
        need(
            entry
            == dict(
                eta=row["efficiency_assumed"],
                rise_k=row["audit"]["max_rise_k"],
                ok=row["audit"]["ok"],
            ),
            "changed efficiency sweep",
        )
    return dict(
        previous_key=baseline["key"],
        previous_ldo=old["UP"],
        previous_field_k=baseline["rise_c"],
        previous_margin_k=initial["thermal_margin_k"],
        previous_rise_k=baseline["coupled"]["max_rise_k"],
        previous_status=baseline["status"],
        selected_stock=active["stock_entry"],
        tries=len(rows),
        blocked_by=trials["holds"],
    )


def spread_check(d, src, spec):
    sol = src["solution"]
    if not spec.get("balance_ground"):
        need(
            "surface" not in sol
            and "before_surface" not in sol
            and not d["board"]["rules"].get("power"),
            "unknown surface edit",
        )
        return dict(changed=False)
    log = sol["surface"]
    if log["changed"] is False:
        # The baseline for ground bridges is *after* any pad/trace fill but
        # before DFT. A declined search has no widened board or ground edits.
        baseline = bus.canonical(sol["routes"])
        need(
            "before_surface" not in sol
            and log.get("status") == "baseline_retained"
            and sol["outer_fill"]["after_sha256"] == baseline
            and all(
                not board["rules"].get("power") and not board["rules"].get("width_um")
                for board in (sol["board"], d["board"])
            ),
            "unrecorded surface edit",
        )
        if "search" in log:
            # A completed search can keep its incumbent without a reason
            # field. Both signed inventories and the area must be unchanged.
            need(
                isinstance(log["search"], list)
                and log["search"]
                and log.get("bridges") == []
                and log.get("net") == sol["board"]["ground"]
                and log.get("layer") in (1, len(sol["board"]["copper"]))
                and log.get("before_sha256") == log.get("after_sha256") == baseline
                and log.get("added_area_mm2") == 0
                and isinstance(log.get("before"), dict)
                and log["before"].get("fill")
                and log["before"] == log.get("after"),
                "retained ground bridge changed copper",
            )
            reason = log.get("reason", "search retained the original copper")
        else:
            need(
                log.keys() <= {"changed", "status", "reason", "before"},
                "unexpected edits in declined bridge search",
            )
            reason = log.get("reason")
        need(isinstance(reason, str) and reason.strip(), "missing bridge decision")
        return dict(changed=False, reason=reason)
    before = sol["before_surface"]
    ground = sol["board"]["ground"]
    width = log["width_um"]
    need(
        log["changed"] is True
        and log["net"] == ground
        and log["board"] == sol["key"]
        and log["layer"] == 4
        and 2 <= width <= 1600
        and width % 2 == 0
        and log["before_sha256"] == bus.canonical(before["routes"])
        and log["after_sha256"] == bus.canonical(sol["routes"]),
        "ground bridge identity",
    )
    expected = deepcopy(before["board"])
    rules = expected["rules"]
    need(
        not rules.get("width_um") and not rules.get("power"), "occupied widening policy"
    )
    (path,) = sol["board"]["rules"]["power"]["paths"]
    need(
        path["net"] == ground
        and path["vias"] == 1
        and sorted(path["terminals"]) == sorted(d["schematic"]["nets"][ground]),
        "return widening terminals",
    )
    rules.update(
        width_um={ground: expected["line"]},
        power=dict(paths=[path], neck_max_um=0, spread_max_um=width),
    )
    need(
        expected == sol["board"]
        and expected["line"] <= width
        and not expected["probes"]
        and not expected["locked"],
        "unrelated layout change",
    )
    return replay_bridges(before["routes"], sol["routes"], log)


def replay_bridges(before_routes, after_routes, log):
    """Check the exact appended strokes independently of the board's width policy."""
    ground, width = log["net"], log["width_um"]
    old = deepcopy(before_routes)
    (row,) = [r for r in old if r["net"] == ground]
    used = set()
    need(log["bridges"], "empty bridge log")
    for bridge in log["bridges"]:
        endpoints = []
        for a in bridge["anchors"]:
            name, n = a.rsplit(":via", 1)
            need(
                name == ground and n.isdecimal() and n == str(int(n)) and a not in used,
                "ground bridge reused anchor",
            )
            used.add(a)
            v = row["vias"][int(n)]
            need(
                [v["first"], v["last"]] == [1, 4]
                and not v.get("nfp")
                and not v.get("vip")
                and v["land"] <= width,
                "ground anchor type",
            )
            endpoints.append(v["at"])
        pts = bridge["points"]
        need(
            [pts[0], pts[-1]] == endpoints and 2 <= len(pts) <= 4,
            "floating ground bridge",
        )
        length = 0
        for p, q in zip(pts, pts[1:]):
            need((p[0] == q[0]) ^ (p[1] == q[1]), "invalid ground bridge")
            length += abs(p[0] - q[0]) + abs(p[1] - q[1])
            row.setdefault("width_um", {})[str(len(row["lines"]))] = width
            row["lines"].append([p, q, 4])
        need(length == bridge["length_um"], "bridge length")
    need(old == after_routes, "bridge replay changed other copper")
    return dict(
        changed=True,
        count=len(log["bridges"]),
        width_um=width,
        layer=4,
        net=ground,
        before=log["before_sha256"],
        after=log["after_sha256"],
        scope="Reconstructed two-ended bridge edits on verified plated ground anchors. Coverage is determined separately from CAM.",
    )


def binding(package, root=Path("."), book=None):
    package = Path(package)
    root = Path(root)
    b = catalog(root) if book is None else book
    d, src, idx, identity = carrier.package(package)
    review = carrier.document(package / "review.json")
    actual = review["candidate"]
    spec = idx["design_spec"]
    need(
        idx["engine"] == "can485_design"
        and d["base_key"] == src["solution"]["key"]
        and d["key"] == idx["projection"]["board"]
        and d["ok"] is False
        and actual["ok"] is d["geometry_ok"] is True
        and not d["open"]
        and d["status"] == "structure_only"
        and d["holds"] == review["holds"],
        "board identity",
    )
    need(
        d["package_revisions"] == src["package_revisions"] == spec["package_revisions"]
        and d["recommended_conditions"] == src["recommended_conditions"],
        "source agreement",
    )
    need(
        src["ok"] is False
        and src["status"] == "converter_review_required"
        and src["measured"] is False
        and src["qualified"] is False
        and not src.get("production")
        and review["holds"] == idx["holds"]
        and "upstream" in idx["holds"]
        and review["power"] == idx["power"]
        and idx["power"]["board"] == d["key"],
        "review hold or screen",
    )
    # This validator covers the frozen public dual-transceiver specification.
    frozen = dt.read(root / bus.COMMON)
    request = dt.read(root / bus.BASE)
    (project,) = [
        p
        for p in frozen["projects"]
        if p["requirement"] == idx["execution"]["brief"]["text"]
    ]
    expected = dict(
        op="hardware_brief",
        text=project["requirement"],
        layers=project["layers"],
        size_mm=project["size_mm"],
        stage="review",
    )
    x = idx["execution"]
    need(
        idx["base_spec"] == request
        and x["op"] == "hardware_project"
        and x["common"] == frozen["common"]
        and carrier.document(package / "request.json") == x["brief"] == expected
        and idx["books"] == ["can485", "thermal_parts"]
        and x["books"] in ([], idx["books"]),
        "original request",
    )
    need(
        idx["execution_digest"] == bus.canonical(x)
        and idx["brief_digest"] == bus.canonical(expected),
        "intent digest",
    )
    expected_spec = dict(
        request,
        stock_entry=src["laminate"]["entry"],
        detail=True,
        package_revisions={bus.CAN: bus.REVISION},
        local_pickup=True,
        buck_efficiency=0.8,
    )
    need(type(spec.get("balance_ground")) is bool, "ground policy")
    expected_spec["balance_ground"] = spec["balance_ground"]
    need(spec == expected_spec, "alternate changed conditions")
    copper = d["board"]
    need(
        copper["size"] == request["size_um"]
        and copper["gap"] >= 150
        and copper["line"] >= 150
        and copper["min_finished_um"] >= 250
        and src["rate_bps"] == dict(can=request["can_bps"], rs485=request["rs485_bps"]),
        "physical brief",
    )
    decks = (root / "library/laminate/choices.json").read_bytes()
    stock = carrier.rb.read(decks)
    (deck,) = [
        item for item in stock["choices"] if item["entry"] == spec["stock_entry"]
    ]
    need(
        src["stock_provenance"]
        == dict(
            source=stock["source"], scope=stock["scope"], sha256=carrier.rb.sha(decks)
        )
        and deck == src["laminate"]
        and deck["copper_um"] == copper["copper"]
        and deck["dielectric_um"] == copper["dielectric"]
        and src["drill_design"]["from_um"] == deck["through_um"]
        and src["drill_design"]["through_um"] == copper["through_um"],
        "material trace",
    )
    # DFT is authorized to add probes, not to substitute a peer's pre-DFT solution.
    bus.ownership(src, actual)
    dft_edits(src, actual)
    trial = history(idx, src, d, request, stock, x["common"], b)
    return (
        d,
        src,
        spec,
        x["common"],
        dict(
            receipt=identity["receipt_sha256"],
            revision=identity["revision"],
            board=d["key"],
        ),
        trial,
    )


def fill_slot(board, pos, trace, action):
    """Witness an actual pad/trace slit, plus centreline attachment to the old route."""
    from shapely import LineString, Point
    from itertools import product

    width = board["line"]
    extra = action["added"]
    a, z, layer = extra[0]
    stroke = LineString([a, z])
    lo, hi = action["bounds"]
    old = [(u, v) for u, v, k in trace["lines"] if k == layer]
    need(
        all(x < y for x, y in zip(lo, hi))
        and all(
            stroke.distance(Point(q)) <= width / 2 - 1 for q in product(*zip(lo, hi))
        ),
        "fill coverage",
    )
    if len(extra) == 2:
        p, t, _ = extra[1]
        need(
            stroke.intersects(Point(p)) and math.dist(p, t) <= width,
            "fill anchor reach",
        )
        join = Point(t)
    else:
        join = stroke
    need(any(LineString(seg).intersects(join) for seg in old), "floating fill stroke")
    for part in board["parts"]:
        if layer != (4 if part.get("bottom") else 1):
            continue
        for pin, net in part["bind"].items():
            if net != trace["net"]:
                continue
            package = part["package"]
            groups = [site[4] for site in package.get("sites", ()) if site[0] == pin]
            need(
                len(groups) == 1 and groups[0] in package["lands"], "fill land mapping"
            )
            land = package["lands"][groups[0]]
            if not land["rect"]:
                continue
            xy = pos[part["id"] + "." + pin]
            size = land["size"][::-1] if part["rot"] % 180 else land["size"]
            for u, v in old:
                i = int(u[0] == v[0])
                j = 1 - i
                if u[j] != v[j]:
                    continue
                x0 = max(xy[i] - size[i] / 2, min(u[i], v[i]))
                x1 = min(xy[i] + size[i] / 2, max(u[i], v[i]))
                sign = 1 if u[j] > xy[j] else -1
                y0 = xy[j] + sign * size[j] / 2
                y1 = u[j] - sign * width / 2
                if 0 < sign * (y1 - y0) < board["gap"] and [
                    lo[i],
                    hi[i],
                    lo[j],
                    hi[j],
                ] == [x0, x1, min(y0, y1), max(y0, y1)]:
                    return
    raise ValueError("unwitnessed pad/trace slit")


def outer_fill(src, spec, pos, regulator=bus.BUCK):
    """Reverse bottom bridges before replaying same-net additions in original order."""
    from capture_erc_061 import surface_history

    sol = src["solution"]
    base = sol.get("before_surface", sol)
    if not spec.get("balance_ground"):
        need("outer_fill" not in sol and "before_fill" not in base, "unrequested fill")
        return None
    log = sol.get("outer_fill")
    need(log and "before_fill" in base, "missing pre-fill copper")
    board = base["board"]
    # Resolve all occurrences of the verified regulator. Compare every
    # connected pin with the schematic before trusting a protected net set.
    q = src["schematic"]
    refs = {ref for ref, mpn in q["bom"].items() if mpn == regulator}
    supplies = [part for part in board["parts"] if part.get("mpn") == regulator]
    need(
        refs and len(supplies) == len(refs) and {p["id"] for p in supplies} == refs,
        "fill regulator identity",
    )
    protected = set(board["locked"]) | set(board["planes"].values()) | {board["ground"]}
    for supply in supplies:
        ref = supply["id"]
        wired = sorted(
            (terminal, net)
            for net, pins in q["nets"].items()
            for terminal in pins
            if terminal.rpartition(".")[0] == ref
        )
        need(
            wired
            and wired == sorted((ref + "." + k, v) for k, v in supply["bind"].items()),
            "fill regulator terminals",
        )
        protected.update(net for _, net in wired)
    need(
        len(board["copper"]) == 4
        and board["process"] == "ML23"
        and not board["probes"]
        and not board["rules"].get("width_um")
        and not board["rules"].get("power")
        and log["layers"] == [1, 4]
        and log["protected"] == sorted(protected)
        and not board["pairs"]
        and not board.get("coupled")
        and not board["rules"].get("pair_width_um")
        and base["local_sense"] == sol["local_sense"] == src["local_sense"],
        "fill protected set or original feedback",
    )
    # Reuse the independent bounds, extension lengths, counter and digest
    # checks. Probes are added in a later operation on this board family.
    report = surface_history(dict(base, surface=log, dft={"added": []}))
    original = base["before_fill"]
    need(bus.canonical(original) == report["before"], "pre-fill routes")
    replay = deepcopy(original)
    by_net = {r["net"]: r for r in replay}
    need(
        len(by_net) == len(replay)
        and all(not r.get("width_um") and not r.get("probe") for r in replay)
        and all(
            not h.get(k)
            for r in replay
            for h in r["vias"]
            for k in ("backdrill", "vip", "filled", "capped", "nfp")
        ),
        "fill requires plain traces",
    )
    counts = {}
    for action in log["actions"]:
        name, extra = action["net"], action["added"]
        layer = extra[0][2]
        need(
            name in by_net
            and name not in protected
            and layer in log["layers"]
            and all(a != z and face == layer for a, z, face in extra),
            "protected or inner fill",
        )
        key = (name, layer)
        need(counts.get(key, action["before"]) == action["before"], "fill progress")
        counts[key] = action["after"]
        trace = by_net[name]
        fill_slot(board, pos, trace, action)
        trace["lines"].extend(extra)
    need(replay == base["routes"], "fill changed existing copper")
    return dict(report, protected=sorted(protected), layers=log["layers"])


def evaluate(d, src, b, spec, common):
    need(
        all(src.get(k) == b[k] for k in ("library_evidence", "hdi_revisions_sha256")),
        "library evidence",
    )
    need(
        all(d["schematic"][k] == src["schematic"][k] for k in ("nets", "bom", "nc")),
        "schematic drift",
    )
    parts, pins, drivers = circuit(d, b, spec)
    doc = dict(src, solution=d)
    order = bus.check_order(doc, b)
    for ref, item in order["devices"].items():
        card = b["parts"][item["mpn"]]
        item.update(locator=card["locator"], source_sha256=card.get("source_sha256"))
    fitted = prior.assembly(doc, b)
    pos, graphs, summary = connections(d, b, pins)
    fill = outer_fill(src, spec, pos, b["interfaces"]["buck"]["mpn"])
    sol = src["solution"]
    original = sol.get("before_surface", sol)
    feedback(src, pos, pins, original.get("before_fill", original["routes"]))
    feedback(src, pos, pins, d["routes"])
    states(src, b)
    electrical = bus.electrical(b, spec, common)
    rating = src["schematic"]["ratings"]
    converter = rating["conversion"]
    need(
        rating["rate_bps"] == src["rate_bps"]
        and rating["vin_v"] == electrical["inputs"]["input_v"]
        and rating["logic_supply_v"]
        == converter["initial_v"]
        == electrical["inputs"]["rail_initial_v"]
        and rating["default"]["dir_low"] == "receive"
        and rating["default"]["dir_high"] == "transmit"
        and converter["conditions"] == b["interfaces"]["buck"]
        and converter["limits"] == b["parts"][bus.BUCK]["limits"]
        and converter["loaded_accuracy"] is src["conversion"]["loaded_accuracy"] is None
        and src["conversion"]["evidence"] == "sensitivity_only",
        "unsupported electrical claim",
    )
    # Use the certified original traces for path resistance. The optional
    # added strokes can be diagonal and are never credited as lower loss.
    witness = dict(d, routes=original.get("before_fill", original["routes"]))
    terms = bus.termination(dict(doc, solution=witness), b, electrical, spec, common)
    terms["route_scope"] = (
        "Pre-fill orthogonal centres retained in final copper. No credit for added parallel metal."
    )
    app = ratings(parts, b, spec, common, electrical, terms)
    m14 = bypass(parts, b, pos, pins, graphs)
    screen = pressure(doc, b, spec, common, electrical)
    spread = spread_check(d, src, spec)
    return dict(
        key=d["key"],
        outer_fill=fill,
        surface=spread,
        status="FAIL" if app["failed"] else "PASS",
        erc=True,
        m14=m14,
        application=app,
        components=fitted,
        drivers=drivers,
        connectivity=summary,
        unresolved=[
            dict(reference=k, mpn=v["mpn"], requires=v["requires"])
            for k, v in app["components"].items()
            if v["requires"]
        ],
        source=order,
        library_evidence=b["library_evidence"],
        hdi_revisions_sha256=b["hdi_revisions_sha256"],
        termination=terms,
        electrical=electrical,
        stress=screen,
        operating=operating(app, electrical, terms, screen),
        measured=False,
        qualified=False,
        production=False,
    )


def controls(d, src, b, spec, common):
    rejected = {}

    def part(x, ref):
        return next(p for p in x["board"]["parts"] if p["id"] == ref)

    def trial(name, fn):
        x, y, z = deepcopy(d), deepcopy(src), deepcopy(b)
        fn(x, y, z)
        need((x, y, z) != (d, src, b), "inactive mutation " + name)
        try:
            out = evaluate(x, y, z, spec, common)
        except (RuntimeError, ValueError, dt.AuditError, AssertionError) as exc:
            rejected[name] = str(exc)[:128]
            return
        need(
            out["status"] == "FAIL" or out["m14"]["status"] == "FAIL",
            "false acceptance " + name,
        )
        rejected[name] = out["application"]["failed"]

    def move(x, y, ref, num, dst):
        term = ref + "." + num
        src = part(x, ref)["bind"][num]
        for obj in (x, y):
            nets = obj["schematic"]["nets"]
            nets[src].remove(term)
            nets[dst].append(term)
        part(x, ref)["bind"][num] = dst

    def cut(x):
        route = next(r for r in x["routes"] if r["net"] == part(x, "CC")["bind"]["1"])
        pos = bus.bus.physical_pins(x["board"], b)[route["net"]]["CC.1"]
        route["lines"] = [
            line for line in route["lines"] if list(pos[:2]) not in line[:2]
        ]

    trial(
        "can_tx_role",
        lambda x, y, z: part(x, "JLC")["package"]["sites"][1].__setitem__(2, "input"),
    )
    trial(
        "termination_bridge",
        lambda x, y, z: move(x, y, "JTR", "1", part(x, "JTC")["bind"]["1"]),
    )
    trial("rs_enable_floating", lambda x, y, z: part(x, "UR")["bind"].pop("3"))
    trial(
        "rs_power_up_tx",
        lambda x, y, z: move(x, y, "RDIR", "2", part(x, "UR")["bind"]["8"]),
    )
    trial(
        "wrong_can_supply",
        lambda x, y, z: move(x, y, "UC", "3", part(x, "JPWR")["bind"]["1"]),
    )
    trial("can_nc_used", lambda x, y, z: part(x, "UC")["bind"].update({"8": "GND"}))
    trial(
        "shorted_bypass",
        lambda x, y, z: move(x, y, "CR", "2", part(x, "CR")["bind"]["1"]),
    )
    trial("disconnected_bypass", lambda x, y, z: cut(x))
    trial(
        "missing_via",
        lambda x, y, z: next(r for r in x["routes"] if r["net"] == "GND").update(
            vias=[]
        ),
    )
    trial("missing_run", lambda x, y, z: x["routes"].pop())
    trial(
        "wrong_capacitance",
        lambda x, y, z: z["parts"][part(x, "CC")["mpn"]]["parameters"].update(
            c_f=1e-12
        ),
    )
    trial(
        "underrated_input",
        lambda x, y, z: z["parts"][part(x, "CIN")["mpn"]]["limits"].update(rated_v=3),
    )
    trial(
        "unsupported_bitrate",
        lambda x, y, z: z["parts"][bus.CAN]["limits"].update(
            max_bps=spec["can_bps"] - 1
        ),
    )
    trial(
        "wrong_termination_state",
        lambda x, y, z: y["schematic"]["ratings"]["termination"]["states"][0].update(
            can_shunt=True
        ),
    )
    trial("missing_pickup", lambda x, y, z: y["local_sense"]["branches"].pop())
    trial("single_shunt", lambda x, y, z: y["schematic"].update(accessory_count=1))
    trial("rated_load_claim", lambda x, y, z: y["conversion"].update(loaded_accuracy=0))
    trial("wrong_import", lambda x, y, z: y["library_evidence"].update(ddr="0" * 64))
    trial("wrong_revision", lambda x, y, z: y.update(hdi_revisions_sha256="0" * 64))
    trial(
        "stale_stress",
        lambda x, y, z: y["conversion_review"]["stress"][0]["audit"].update(
            board="foreign"
        ),
    )
    trial(
        "temperature_margin",
        lambda x, y, z: y["conversion_review"]["stress"][0]["audit"].update(
            thermal_margin_k=300
        ),
    )
    trial(
        "stale_converter_balance",
        lambda x, y, z: y["conversion_review"]["stress"][0]["power_iterations"][
            -1
        ].update(converter_error_w=0.001),
    )
    trial(
        "fictitious_load",
        lambda x, y, z: y["conversion_review"]["sensitivity"][1]["conditions"]["loads"][
            2
        ].update(amps=0.0),
    )
    if "outer_fill" in src["solution"]:

        def original(y):
            s = y["solution"]
            return s.get("before_surface", s)["before_fill"]

        trial("missing_fill", lambda x, y, z: y["solution"].pop("outer_fill"))
        trial(
            "protected_net",
            lambda x, y, z: y["solution"]["outer_fill"]["protected"].pop(),
        )
        trial("pre_fill_route", lambda x, y, z: original(y).pop())
        if src["solution"]["outer_fill"]["actions"]:
            trial(
                "fill_changed_bounds",
                lambda x, y, z: y["solution"]["outer_fill"]["actions"][0]["bounds"][
                    0
                ].__setitem__(0, -1),
            )
    if src["solution"].get("surface", {}).get("changed"):
        trial(
            "floating_bridge",
            lambda x, y, z: y["solution"]["surface"]["bridges"][0]["points"][
                0
            ].__setitem__(0, -1),
        )
        trial(
            "mislabelled_bridge",
            lambda x, y, z: y["solution"]["surface"].update(net="VIN"),
        )
    return rejected


def check_pressure(pkg, electrical, root=Path(".")):
    """Over-stress a scenario, then lower a documented absolute rating."""
    b = catalog(root)
    d, _, spec, common, _, _ = binding(pkg, root, b)
    parts, _, _ = circuit(d, b, spec)
    e = deepcopy(electrical["electrical"])
    terms = deepcopy(electrical["termination"])

    def classify():
        return ratings(parts, b, spec, common, e, terms)

    before = classify()
    need(
        before["components"] == electrical["application"]["components"],
        "rating baseline",
    )
    e["inputs"]["worst_trial_ma"] = 1 + max(
        e["inputs"]["buck_capacity_ma"],
        1000 * b["parts"][parts["LP"]["mpn"]]["limits"]["irp_40k_a"],
    )
    path = terms["paths"]["can"]
    path["resistor_max_w"] = path["derated_w_at_75c"] + 0.001
    sampled = classify()
    op = operating(sampled, e, terms, electrical["stress"])
    need(
        sampled["failed"] == before["failed"]
        and op["M03"]["status"] == "UNKNOWN"
        and op["M03"]["pressure_exceeded"]
        and all(
            name in sampled["components"][ref]["pressure_exceeded"]
            for ref, name in (
                ("UP", "rated_ma"),
                ("LP", "thermal_reference_a"),
                ("RTC", "derated_w"),
            )
        ),
        "hypothetical power misgraded",
    )
    b["parts"][parts["CIN"]["mpn"]]["limits"]["rated_v"] = (
        e["inputs"]["input_v"][1] - 0.01
    )
    need("CIN" in classify()["failed"], "input rating concealed by pressure")


def audit(package, mutate=True, root=Path(".")):
    b = catalog(root)
    d, src, spec, common, binding_info, trial = binding(package, root, b)
    out = evaluate(d, src, b, spec, common)
    out.update(binding_info, history=trial)
    out["application"]["binding"] = binding_info
    if mutate:
        out["rejected"] = controls(d, src, b, spec, common)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=Path("."))
    args = ap.parse_args()
    result = audit(args.package, root=args.root)
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False, allow_nan=False)
    print(
        result["revision"],
        result["status"],
        result["m14"]["status"],
        result["application"]["status"],
        len(result["rejected"]),
    )
