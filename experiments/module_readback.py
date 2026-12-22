"""Independent expansion of versioned module trees against actual pads and CAM."""

from collections import defaultdict
from copy import deepcopy
from math import dist, isclose
from pathlib import Path
import re

import compose_review_050 as paths
from common_024 import read, sha
from carrier_physical_061 import canonical
import readback_034 as rb
import module_tree


def converter(brief, live, pad):
    """Reconstruct the requested part, package and sampled bit window from source books."""
    sensors = [r for r in brief["instances"] if r.get("module") == "sar_pair"]
    (requested,) = {r.get("params", {}).get("adc_choice", "auto") for r in sensors}
    assert live["source"]["analog"]["adc_choice"] == requested
    chosen = live["adc"]
    if requested != "auto":
        assert requested == chosen
    assert live["adc_mpn"] == chosen
    candidates = live["selection"]["candidates"]
    assert requested == "auto" or len(candidates) == 1
    matching = [r for r in candidates if r["mpn"] == chosen]
    assert len(matching) == 1
    winner = matching[0]
    assert winner["ok"] is True and winner["status"] == "netlist"
    registry = rb.reference("library/analog/converters.json")["alternatives"]
    books = {item["mpn"]: item["book"] for item in registry}
    book = books.get(chosen, "analog")
    assert book.isidentifier()
    data = rb.reference(Path("library") / book / "parts.json")
    adc = data["interfaces"]["adc"]
    assert adc["mpn"] == chosen and adc["pin_map"] == live["pin_map"]
    assert adc["bits"] == live["analog"]["bits"] >= live["source"]["analog"]["min_bits"]
    assert adc["iq_test_ma"] == winner["stress_ma_per_adc"] == live["analog"]["adc_ma"]
    record = data["parts"][chosen]
    board = {row["id"]: row for row in live["board"]["parts"]}
    bom = live["schematic"]["bom"]
    for index in range(1, 2 * len(sensors) + 1):
        ref, cap = f"AU{index}", f"ACD{index}"
        device = board[ref]
        assert device["mpn"] == bom[ref] == chosen
        assert board[cap]["mpn"] == bom[cap] == adc["bypass_mpn"]
        assert pad[cap + ".1"] == "VREF" and pad[cap + ".2"] == "GND"
        assert any(pair[:2] == [cap + ".1", f"{ref}.{adc['pin_map']['vdd']}"] for pair in live["bypass"])
        package = device["package"]
        assert package["kind"] == record["package"]
        assert len(package["sites"]) == len(record["pads_um"]) == len(package["lands"])
        inactive = {f"{ref}.{k}" for k in adc["pin_map"]["mandatory_nc"]}
        assert inactive == {x for x in live["schematic"]["nc"] if x.startswith(ref + ".")}
        assert inactive.isdisjoint(pad)
        assert set(device["bind"]) == {str(v) for k, v in adc["pin_map"].items() if k != "mandatory_nc"}
        for idx, (site, dims) in enumerate(zip(package["sites"], record["pads_um"], strict=True)):
            pin = str(idx + 1)
            assert site[0] == pin and site[1] == record["functions"][idx]
            assert site[3] == dims[:2] and package["lands"][pin]["size"] == dims[2:]
            if f"{ref}.{pin}" not in inactive:
                assert pad[f"{ref}.{pin}"] == device["bind"][pin]
    converter_timing(data, live)
    return adc


def converter_timing(data, live):
    """Check the two edge conventions independently before any PCB delay."""
    interfaces = rb.reference("library/mixed_spi/parts.json")["interfaces"]
    adc = data["interfaces"]["adc"]
    part = data["parts"][adc["mpn"]]
    ctrl = interfaces["controller"]
    (profile,) = [r for r in [interfaces["receiver"], *interfaces.get("additional_receivers", [])]
                  if r["mpn"] == adc["mpn"]]
    assert profile["source_sha256"] == part["source_sha256"]
    assert profile["source"] == part["source"]
    link = live["port"]
    serial = live["analog"]["spi"]
    value = live["spi_screen"]
    hse = live["electrical"]["hse"]["frequency_fraction"]
    hz = live["electrical"]["i2c"]["hclk_hz" if link["unit"] == "SPI1" else "pclk1_hz"] / link["divider"]
    assert link["divider"] in ctrl["spi_dividers"] and hz == link["hz"] == serial["sclk_hz"]
    lo, hi = hz * (1 - hse), hz * (1 + hse)
    assert all(isclose(a, b) for a, b in zip((lo, hi), value["sclk_hz"], strict=True))
    assert adc["min_sclk_hz"] <= lo < hi <= min(ctrl["spi_hz_max"], adc["max_sclk_hz"])
    assert adc["frame_clocks"] == serial["bits_per_frame"] == 16
    assert serial["clock_idle"] == profile["clock_idle"] == "high" and profile["cpol"] == 1
    t = 1e9 / hi
    if "conversion_min_ns" in adc:
        assert profile["cpha"] == 1 and serial["capture_edge"] == "rising"
        assert serial["valid_rising_edges"] == profile["valid_rising_edges"] == [4, 15]
        assert serial["ignore_rising_edges"] == profile["ignored_rising_edges"] == [1, 2, 3, 16]
        setup = t * 0.4 - adc["access_max_ns"] - ctrl["setup_ns"]
        hold = t * 0.4 + min(adc[k] for k in ("hold_min_ns", "hold_eoc_min_ns")) - ctrl["hold_ns"]
    else:
        # AD7476A Rev G Table 4 and Figure 24, 3.0..3.6 V domain.
        assert profile["cpha"] == 0 and serial["capture_edge"] == "falling"
        assert profile["valid_falling_edges"] == [5, 16] and profile["ignored_falling_edges"] == [1, 2, 3, 4]
        assert value["receiver"] == profile and profile["first_fall_fraction"] == 0.5
        assert 3 <= min(live["analog"]["reference_v"]) <= max(live["analog"]["reference_v"]) <= 3.6
        assert (adc["hold_min_ns"], adc["access_max_ns"], adc["enable_max_ns"]) == (9.5, 40, 22)
        setup = min(t / 2 - 10, t / 2 - 22 - ctrl["setup_ns"], t - 40 - ctrl["setup_ns"])
        hold = 9.5 - ctrl["hold_ns"]
    assert isclose(value["min_setup_before_pcb_ns"], setup) and setup >= 0
    assert isclose(value["min_hold_before_pcb_ns"], hold) and hold >= 0
    assert value["status"] == "conditional" and value["verified"] is False
    test_ns = adc.get("edge_ns_test", profile.get("edge_ns_test"))
    assert value["receiver_test_edge_ns"] == test_ns and value["host_edge_ns_at_test_load"] == ctrl["edge_ns_max"]
    assert value["edge_covered_by_test"] == (ctrl["edge_ns_max"] <= test_ns)
    digital = live["source"]["digital"]
    rail_min, rail_max = [digital["rail_v"] * (1 + sign * digital["output_tolerance"]) for sign in (-1, 1)]
    vref_min, vref_max = live["analog"]["reference_v"]
    bounds = part["limits"]
    floor, ceiling = ctrl["vi_ttl_fraction"]
    high = ctrl["ft_ceiling_v"] if ctrl["banks"][link["unit"]]["ft"] else (
        rail_min + ctrl["standard_ceiling_above_vdd_v"]
    )
    limit = bounds.get("v_digital_max_v", profile.get("logic_screen_ceiling_v"))
    margins = dict(
        out_high=rail_min - ctrl["vo_drop_v"] - bounds["vih_min_v_at_3v"],
        out_low=bounds["vil_max_v_at_3v"] - ctrl["vo_drop_v"],
        adc_ceiling=limit - max(rail_max, vref_max),
        in_high=vref_min - bounds["voh_below_vdd_at_200ua"] - ceiling * rail_max,
        in_low=floor * rail_min - bounds["vol_max_v_at_200ua"],
        host_ceiling=high - vref_max,
    )
    assert margins.keys() == value["logic_margin_v"].keys() and min(margins.values()) >= 0
    assert all(isclose(value["logic_margin_v"][key], v, abs_tol=1e-12) for key, v in margins.items())
    settings = live["source"]["analog"]
    gap = (1e9 / (settings["channels"] * settings["rate_hz"] * (1 + hse)) -
           adc["frame_clocks"] * 1e9 / lo - adc["release_max_ns"] - adc["quiet_min_ns"])
    assert gap >= 0 and isclose(value["inter_frame_spare_ns"], gap)


def device(name, placed=None):
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}", name)
    for group in (
        "",
        "power/devices",
        "system/devices",
        "options/devices",
        "knowledge/devices",
    ):
        path = Path("library") / group / (name + ".json")
        if path.is_file():
            card = rb.reference(path)
            assert card["mpn"] == name
            if placed is not None:
                assert "component" not in placed["package"]["source"]
            return card, sha(path)
    from module_orders import projection
    return projection(name, "devices", placed)


def mux_pins(item, part, ir):
    name = part["mpn"]
    root = Path("library")
    table_path = root / "mux" / (name + ".json")
    cap_path = root / "mux_caps" / (name + ".json")
    table, caps = rb.reference(table_path), rb.reference(cap_path)
    record = ir["mux"]
    assert record["mpn"] == name == caps["id"] == table["id"]
    assert record["sha256"] == sha(table_path) and record["capabilities"] == sha(
        cap_path
    )
    selected, units, nets, allocated = [], set(), set(), {}
    for group in item["mux"]:
        kind, unit = group["kind"], group["unit"]
        assert unit not in units
        units.add(unit)
        if kind == "boot":
            assert unit in caps["boot"]
            pins, config = [unit], "input strap"
        else:
            (entry,) = [
                e
                for e in table["groups"][kind]
                if e["unit"] == unit
                and ("config" not in group or group["config"] == e["config"])
            ]
            pins, config = entry["pins"], entry["config"]
        modes = {
            "uart": [("TX", "output"), ("RX", "input")],
            "gpio": [("IO", group.get("role", "io"))],
            "boot": [("IO", "input")],
            "debug": [("SWDIO", "io"), ("SWCLK", "input")],
        }[kind]
        assert set(group["bind"]) == {a for a, _ in modes}
        for pin, (key, role) in zip(pins, modes, strict=True):
            net = group["bind"][key]
            assert (
                pin not in allocated
                and net not in nets
                and role in ("input", "output", "io")
            )
            nets.add(net)
            allocated[pin] = (net, role)
        selected.append(
            dict(kind=kind, unit=unit, pins=pins, config=config, bind=group["bind"])
        )
    assert selected == record["groups"]
    return allocated


def _catalog_part(item):
    """Decode aliases from the sealed pin table, never the generated BOM."""
    assert item.keys() <= {"id", "mpn", "bind", "roles", "mux", "bypass"}
    card, _ = device(item["mpn"])
    pins = card["pins"]
    leaf = dict(ref=item["id"], mpn=item["mpn"], pins=[])
    bindings, roles = dict(item["bind"]), dict(item.get("roles", {}))
    for p in pins:
        index = str(p["number"])
        aliases = {p["name"], index}
        (key,) = aliases.intersection(bindings)
        net = bindings.pop(key)
        assert net == "-" or re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,31}", net)
        leaf["pins"].append(net)
        if aliases.intersection(roles):
            (key,) = aliases.intersection(roles)
            role = roles.pop(key)
            assert p["role"] == "passive" and card["parameters"]["type"] == "connector"
            assert net != "-" and (
                role in ("ground", "output")
                or re.fullmatch(r"source\(\d+(?:\.\d{1,3})?V\)", role)
            )
            leaf.setdefault("roles", {})[index] = role
    assert not bindings and not roles and bool(leaf.get("roles")) == ("roles" in item)
    if "mux" in item:
        assert any(p["role"] == "gpio" for p in pins)
        leaf["mux"] = True
    if "bypass" in item:
        leaf["bypass"] = item["bypass"]
    return leaf


def check_debug_modules(ir, actual):
    """Verify each debug connector against its target rails and mux signals."""
    scopes = ir["hierarchy"]["instances"]
    for scope, item in scopes.items():
        policy = (item.get("constraints") or {}).get("swd")
        if not policy or item["constraints"].get("provider"):
            continue
        mux = ir["mux"]
        group, = [x for x in mux["groups"] if x["kind"] == "debug"]
        cpu, = [ref for ref, p in ir["bom"].items() if p["mpn"] == mux["mpn"]]
        owner = scopes[ir["owner"][cpu]]["nets"]
        header, = [actual[ref] for ref, path in ir["owner"].items() if path == scope]
        assert group["unit"] == "SWD"
        signals = ["VCC", "GND", "SWDIO", "SWCLK"]
        nets = [owner["VCC"], owner["GND"], group["bind"]["SWDIO"], group["bind"]["SWCLK"]]
        assert [item["nets"][k] for k in signals] == nets and len(set(nets)) == 4
        assert policy["reference"] == "sense_only" and policy["mpn"] == header["mpn"]
        assert policy["pins"] == ["VTREF", "GND", "SWDIO", "SWCLK"]
        assert header["bind"] == dict(zip("1234", nets, strict=True))
        sites = header["package"]["sites"]
        assert [s[0] for s in sites] == list("1234")
        assert all(y[3][0] - x[3][0] == policy["pitch_um"] and x[3][1] == y[3][1]
                   for x, y in zip(sites, sites[1:]))


def declarations(brief, live, *, attached=False):
    """Reconstruct each pad from local module data, without using the router's netlist."""
    spec, board = live["source"], live["board"]
    assert spec["op"] == ("mixed_capture" if attached else "module_assembly")
    from outline_readback import limits
    limits(brief,board["size"])
    assert spec["size_um"] == board["size"]
    assert len(board["copper"]) == spec["layers"] == brief["layers"]
    ir = spec["composition"]["ir"]
    assert spec["composition"]["instances"] == brief["instances"]
    nets = defaultdict(list)
    tests, nc, roles, anchors = set(), [], [], []
    cards, bom, positions, kinds = {}, {}, {}, {}
    from connector_readback import replacements
    orders = replacements(brief, live)
    actual = {p["id"]: p for p in board["parts"]}
    assert len(actual) == len(board["parts"])
    check_debug_modules(ir, actual)
    owners = {}
    for item, prefix, scope, owner, wires, params, leaf in module_tree.leaves(
        brief, ir, attached, tests, _catalog_part
    ):
        ref = prefix + leaf["ref"]
        assert ref not in bom
        owners[ref] = owner
        assert ir["identity"][ref] == scope + "/" + leaf.get("id", leaf["ref"])
        mpn = leaf["mpn"]
        if mpn.startswith("$"):
            mpn = params[mpn[1:]]
        placed = actual[ref]
        part, digest = device(mpn, placed)
        if ref in orders:
            assert part["package"].startswith("TSW") and all(k["role"] == "passive" for k in part["pins"])
        cards[ref], bom[ref] = part, orders.get(ref, mpn)
        assert placed["mpn"] == bom[ref] and not placed["bottom"]
        geometry = placed["package"]["sites"]
        row = ir["bom"][ref]
        assert row["zone"] == leaf.get("zone", "local")
        assert row["mpn"] == mpn and row["sha256"] == digest
        mux = mux_pins(item, part, ir) if leaf.get("mux") else {}
        assigned = []
        binding, logical = {}, {}
        for i, (wire, pin, site) in enumerate(
            zip(leaf["pins"], part["pins"], geometry, strict=True), 1
        ):
            key = f"{ref}.{i}"
            assert pin["number"] == i and site[:2] == [str(i), pin["name"]]
            net = "-" if wire == "-" else wires[wire]
            role = pin["role"]
            if pin["name"] in mux:
                assert wire == "-" and role == "gpio"
                net, role = mux.pop(pin["name"])
                assigned.append([ref + "." + pin["name"], role, net])
            logical[pin["name"]] = dict(net=net, pad=i)
            positions[key] = rb.pose((*placed["at"], 1, placed["rot"]), *site[3])[0]
            if str(i) in leaf.get("roles", {}):
                role = leaf["roles"][str(i)]
                if role.startswith("$"):
                    role = params[role[1:]]
                roles.append([key, role])
            kinds[key] = role
            if net == "-":
                nc.append(key)
                assert role in ("nc", "passive", "gpio", "io")
                assert site[2] == ("nc" if role == "nc" else "unused")
            else:
                assert role != "nc"
                binding[str(i)] = net
                nets[net].append(key)
                expected = {
                    "ground": "source",
                    "power_in": "power",
                    "ground_in": "ground",
                    "io": "signal",
                }.get(role, role)
                assert site[2] == (
                    "source" if role.startswith("source(") else expected
                )
        assert not mux
        roles.extend([a, b] for a, b, _ in sorted(assigned, key=lambda v: v[2]))
        assert logical == row["pins"] and binding == placed["bind"]
        for pair in part.get("constraints", {}).get("tie", []):
            assert logical[pair[0]]["net"] == logical[pair[1]]["net"] != "-"
        if "bypass" in leaf:
            anchors.append([ref + ".1", prefix + leaf["bypass"]])
    assert bom.keys() == ir["bom"].keys() == ir["identity"].keys() and ir["owner"] == owners
    assert bom.keys() <= actual.keys() if attached else bom.keys() == actual.keys()

    def to_pad(pin):
        ref, label = pin.rsplit(".", 1)
        if not label.isdecimal():
            label = str(ir["bom"][ref]["pins"][label]["pad"])
        return ref + "." + label

    assert {k: sorted(map(to_pad, v)) for k, v in ir["nets"].items()} == {
        k: sorted(v) for k, v in nets.items()
    }
    assert sorted(map(to_pad, ir["nc"])) == sorted(nc)
    assert roles == ir["roles"] and anchors == ir["bypass"]
    assert tests == set(ir["test"])
    if "access" in brief or "access" in live.get("source", {}):
        assert not attached and brief["access"] == live["source"]["access"]
        new = brief["access"].get("nets", [])
        assert len(new) == len(set(new)) and all(len(nets[k]) >= 2 for k in new)
        tests.update(new)
    assert tests == set(live.get("required_access", []))
    schematic = dict(
        bom=bom, nets={k: sorted(v) for k, v in nets.items()}, nc=sorted(nc)
    )
    if attached:
        board = live["schematic"]
        assert all(board["bom"][ref] == mpn for ref, mpn in bom.items())
        assert sorted(t for t in board["nc"] if t.split(".")[0] in bom) == sorted(nc)
        assert {
            k: sorted(t for t in v if t.split(".")[0] in bom)
            for k, v in board["nets"].items()
            if any(t.split(".")[0] in bom for t in v)
        } == schematic["nets"]
    else:
        assert live["schematic"] == schematic
    return cards, positions, kinds, anchors, schematic


def explicit_trees(board, routes, nets, library, channels):
    """Check endpoint continuity directly, without requiring CAM or accepting same-XY layer jumps."""
    from collections import defaultdict
    from compose_review_050 import poses

    points, assignment, _ = poses(board, library, channels)
    assert len(board["copper"]) == 2 and not board["planes"]
    assert {pin: n for n, pins in nets.items() for pin in pins} == assignment
    through = set()
    for part in board["parts"]:
        pkg = part.get("package") or library[part["mpn"]]
        for pin, _, _, _, land in pkg["sites"]:
            if pkg["lands"][land].get("pth_um"):
                through.add(part["id"] + "." + pin)
    assert len(routes) == len(nets) and {r["net"] for r in routes} == set(nets)
    failed = []
    for r in routes:
        graph = defaultdict(set)

        def connect(a, b):
            graph[a].add(b)
            graph[b].add(a)

        for pin in nets[r["net"]]:
            node = (*points[pin], 1)
            graph.setdefault(node, set())
            if pin in through:
                connect(node, (*points[pin], 2))
        for via in r["vias"]:
            assert via["first"] == 1 and via["last"] == 2 and via["drill"] == "through"
            connect((*via["at"], 1), (*via["at"], 2))
        for a, b, layer in r["lines"]:
            assert layer in (1, 2) and a != b
            connect((*a, layer), (*b, layer))
        if r.get("probe"):
            point, layer = r["probe"]
            graph.setdefault((*point, layer), set())
        # DFT branches and probes can meet the exact interior of a segment.
        # Collinearity on the opposite layer is never sufficient.
        for (a, b), (c, d), face in r["lines"]:
            for x, y, layer in graph:
                if face == layer and (x - a) * (d - b) == (y - b) * (c - a):
                    if min(a, c) <= x <= max(a, c) and min(b, d) <= y <= max(b, d):
                        connect((x, y, layer), (a, b, layer))
        todo, seen = [next(iter(graph))], set()
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                todo.extend(graph[node] - seen)
        if len(seen) != len(graph):
            failed.append(r["net"])
    return sorted(failed)


def controller_loads(live, power):
    """Separate the input current at each regulator from its own delivered loads."""
    mixed = live["mixed_cases"]
    n = mixed["limits"]["host_load_count"]
    loads = power["loads"][:n]
    inputs = [load for load in loads if load["source"] == loads[0]["source"]]
    nets = live["schematic"]["nets"]
    iq = mixed["limits"]["limits"]["idle_ground_max_ua"] * 1e-6
    split = live["port"].get("external_output")
    assert len(inputs) == (2 if split else 1)
    assert len({load["sink"][1] for load in inputs}) == len(inputs)
    groups = {}
    for x in inputs:
        vin, ret = x["sink"]
        assert vin in nets["VIN"] and ret in nets["GND"]
        assert x["voltage_v"] == inputs[0]["voltage_v"]
        local = [load for load in loads if load["source"][1] == ret]
        assert len({tuple(load["source"]) for load in local}) == 1
        out = local[0]["source"][0]
        (name,) = [k for k in ("VCC", "VEXT") if out in nets.get(k, [])]
        chip = vin.split(".")[0]
        assert ret == chip + ".2" and out == chip + ".5" and vin == chip + ".1"
        assert name not in groups
        groups[name] = local
        amps = sum(load["amps"] for load in local)
        assert isclose(x["amps"], amps + iq, abs_tol=1e-10)
        assert all(
            load["voltage_v"] == local[0]["voltage_v"] and load["sink"][0] in nets[name]
            for load in local
        )
        heat = (x["voltage_v"] - local[0]["voltage_v"]) * amps + iq * x["voltage_v"]
        assert all(
            isclose(power["watts"][p], heat / 3, abs_tol=1e-10) for p in (vin, ret, out)
        )
    assert sum(len(g) for g in groups.values()) + len(inputs) == n
    return groups


def check_external(host, live, groups, case, ext):
    split = live["port"].get("external_output")
    params = host.get("params", {})
    independent = params.get("external_rail", "shared") == "independent"
    assert independent == bool(split)
    if not independent:
        assert ext in groups["VCC"]
        return
    assert live["source"]["composition"]["external_rail"] == "independent"
    data = read("library/mcu_supply/parts.json")
    cfg = data["interfaces"]
    bom = live["schematic"]["bom"]
    nets = live["schematic"]["nets"]
    aux = split["reg"]
    r = split["preload"]
    ci, co = split["cin"], split["cout"]
    assert len({split["local"], aux, ci, co, r}) == 5
    assert bom[aux] == bom[split["local"]] == cfg["base"]
    assert bom[ci] == bom[co] == cfg["bulk"] and bom[r] == cfg["preload"]
    assert split["net"] == "VEXT" and split["port"] == ext["sink"]
    assert set(nets["VEXT"]) == {ext["sink"][0], aux + ".5", co + ".1", r + ".1"}
    assert {aux + ".1", aux + ".3", ci + ".1"} <= set(nets["VIN"])
    assert {ext["sink"][1], aux + ".2", ci + ".2", co + ".2", r + ".2"} <= set(
        nets["GND"]
    )
    assert not set(nets["VCC"]) & set(nets["VEXT"])
    assert groups["VCC"][0]["source"][0] == split["local"] + ".5"
    assert ext in groups["VEXT"] and len(groups["VEXT"]) == 2
    (bias,) = [x for x in groups["VEXT"] if x["sink"] == [r + ".1", r + ".2"]]
    spec = live["source"]["digital"]
    lo, hi = spec["ambient_c"]
    resistor = data["parts"][bom[r]]["parameters"]
    drift = (
        max(abs(lo - 20), abs(hi + spec["max_rise_c"] - 20))
        * resistor["tcr_ppm_per_k"]
        * 1e-6
    )
    voltage = spec["rail_v"] * (1 + spec["output_tolerance"])
    current = voltage / (
        resistor["r_ohm"] * (1 - resistor["tolerance_pct"] / 100) * (1 - drift)
    )
    assert isclose(bias["amps"], current)
    assert isclose(case["watts"][r + ".1"], current * voltage)
    assert aux + ".4" in live["schematic"]["nc"]


def finer_pitches(board, base, *, finest=False):
    """Nearest even common divisors within the solver's cell cap, tie to finer grid."""
    w, h = board["size"]
    layers = len(board["copper"])
    choices = {
        d
        for d in range(100, base, 2)
        if not (w % d or h % d) and (w // d) * (h // d) * layers <= 300_000
    }
    out = []
    for fraction in [60, 70, 40] if layers == 2 else [60, 70]:
        if choices:
            pitch = min(choices, key=lambda d: (abs(d * 100 - base * fraction), d))
            choices.remove(pitch)
            out.append(pitch)
    if finest and layers == 4 and choices and min(choices) < min(out):
        out.append(min(choices))
    return out


def probe_order(probe, count):
    """Reconstruct scheduled order before moving the limiting case to the front."""
    peak = probe["nominal_case"]
    assert probe["declared_cases"] == count and peak in range(count)
    order = [peak] + [i for i in range(count) if i != peak]
    records = [probe, *probe["other_cases"]]
    assert 1 <= len(records) <= count and probe["case"] in order[: len(records)]
    records.insert(order.index(probe["case"]), records.pop(0))
    assert [p["case"] for p in records] == order[: len(records)]
    assert all(p["status"] != "FAIL" for p in records[:-1])
    assert len(records) == count or records[-1]["status"] == "FAIL"
    assert all(
        not {"other_cases", "nominal_case", "declared_cases"} & set(p)
        for p in probe["other_cases"]
    )

    def rank(pair):
        i, p = pair
        score = {"screened": 0, "UNKNOWN": 1, "FAIL": 2}[p["status"]]
        rise = max(
            (r["max_rise_k"] for r in p["rows"] if "max_rise_k" in r),
            default=-float("inf"),
        )
        return score, rise, i

    assert max(enumerate(records), key=rank)[1] is probe
    return records


def sensitivity(live, src, rows, limit, review):
    probe = src["thermal_sensitivity"]
    worst = max(
        range(len(rows)), key=lambda i: (review["power"]["cases"][i]["rise_k"], i)
    )
    if {"declared_cases", "other_cases", "nominal_case"} & probe.keys():
        assert len(live["board"]["copper"]) == 2 and probe["nominal_case"] == worst
        for sample in probe_order(probe, len(rows)):
            idx = sample["case"]
            check_probe(
                live, review, sample, idx, rows[idx]["rise_k"], limit, full=True
            )
        return probe
    # Older releases and four-layer projects sample the nominal peak only.
    assert len(probe["rows"]) <= 2 or (
        len(live["board"]["copper"]) == 4
        and probe.get("grid_policy") == "reference_plus_finest"
    )
    return check_probe(live, review, probe, worst, rows[worst]["rise_k"], limit)


def check_probe(live, review, probe, idx, nominal, limit, *, full=False):
    assert probe["case"] == idx and isclose(probe["nominal_k"], nominal, abs_tol=1e-10)
    assert (
        probe["after_access"]
        == canonical(live["routes"])
        == canonical(review["candidate"]["routes"])
    )
    check_grid(live, probe, limit, full=full)
    return probe


def check_grid(live, probe, limit, *, full):
    assert probe["limit_k"] == limit and probe["mesh_qualified"] is False
    c = live["mixed_cases"]["cases"][probe["case"]]["conditions"]
    # A layout declaration requires the finer check when possible.
    # Earlier designs without a layout or policy keep the original pair.
    four = len(live["board"]["copper"]) == 4
    extended = four and ("layout" in live.get("source", {}) or "grid_policy" in probe)
    expected = finer_pitches(live["board"], c["pitch_um"], finest=extended)
    if not full and not extended:
        expected = expected[:2]
    if extended and len(expected) == 3:
        assert probe.get("grid_policy") == "reference_plus_finest"
    else:
        assert "grid_policy" not in probe
    assert [r["pitch_um"] for r in probe["rows"]] == expected
    rises = []
    for r in probe["rows"]:
        assert r["plane_refinement"] == 2
        if "error" in r:
            assert "max_rise_k" not in r
            continue
        rise = r["hotspot"][2] - c["ambient_c"]
        assert (
            isclose(rise, r["max_rise_k"])
            and r["converged"]
            and abs(r["balance_w"]) < 1e-7
        )
        rises.append(r["max_rise_k"])
    state = "UNKNOWN"
    if any(v > limit for v in rises):
        state = "FAIL"
    elif 2 <= len(rises) == len(expected) and all(r["ok"] for r in probe["rows"]):
        state = "screened"
    assert probe["status"] == state


def contact_peak(q, trial, live, base):
    """Reconstruct the prefix in grid/case order. A pass requires the whole list."""
    grids = q.get("contact_grids_um", [])
    if not grids:
        assert "contacts" not in trial and "contact_peak_k" not in trial
        return base, None
    cases = live["mixed_cases"]["cases"]
    limit = q["package"]["common"]["max_temperature_rise_c"]
    reserve = q.get("min_rise_margin_k", 0)
    assert (
        limit - base >= reserve
        and 1 <= len(grids) == len({tuple(g) for g in grids}) <= 4
    )
    rows = trial["contacts"]
    assert 0 < len(rows) <= len(cases) * len(grids)
    peak = 0
    reason = None
    for n, s in enumerate(rows):
        i, j = divmod(n, len(cases))
        h, ch = grids[i]
        assert (
            type(h) is type(ch) is int
            and 100 <= h <= 1500
            and h % 2 == 0
            and 8 <= ch < h
            and h % ch == 0
        )
        assert (
            s["case"] == j
            and s["pitch_um"] == h
            and s["child_pitch_um"] == ch
            and s["plane_refinement"] == 2
        )
        assert s["converged"] and abs(s["balance_w"]) < 1e-7 and s["copper_w"] >= 0
        layers = len(live["board"]["copper"])
        assert 0 < s["cells"] <= 300000 and s["cells"] % layers == 0
        a, b, u, v = s["hotspot_region_um"]
        w, d = live["board"]["size"]
        assert 0 <= a < u <= w and 0 <= b < v <= d and min(u - a, v - b) >= 8
        pt, layer, t = s["hotspot"]
        assert 1 <= layer <= layers and pt == [(a + u) // 2, (b + v) // 2]
        rise = s["max_rise_k"]
        assert rise >= 0 and isclose(rise, t - cases[j]["conditions"]["ambient_c"])
        margin = s["min_drop_margin_mv"]
        assert s["ok"] == (rise <= limit and margin >= 0)
        peak = max(peak, rise)
        if peak > limit:
            reason = "contact_rise_limit"
        elif margin < 0:
            reason = "contact_dc_drop"
        elif limit - peak < reserve:
            reason = "contact_rise_margin"
        if reason:
            assert (
                n + 1 == len(rows)
                and trial["status"] == "FAIL"
                and trial["reason"] == reason
            )
    assert peak == trial["contact_peak_k"]
    assert reason or len(rows) == len(cases) * len(grids)
    return max(peak, base), reason


def stress_peak(q, row, live, nominal):
    """Check explicit stress records before re-ranking, including early exits."""
    scenarios = q.get("stress_cases", [])
    nominal, stop = contact_peak(q, row, live, nominal)
    if not scenarios or stop:
        assert stop or row["status"] == "screened"
        assert "stresses" not in row and "nominal_peak_k" not in row
        return nominal
    limit = q["package"]["common"]["max_temperature_rise_c"]
    reserve = q.get("min_rise_margin_k", 0)
    assert row["nominal_peak_k"] == nominal and limit - nominal >= reserve
    cases = live["mixed_cases"]["cases"]
    c = cases[0]["conditions"]
    grids = [(v["pitch_um"], v["plane_refinement"]) for v in row["samples"][0]["rows"]]
    grids.append((c["pitch_um"], c["plane_refinement"]))
    assert len(grids) == len(set(grids)) == 3
    trials = row["stresses"]
    assert 1 <= len(trials) <= len(scenarios) <= 4
    peak = nominal
    seen = set()
    for i, t in enumerate(trials):
        spec = scenarios[i]
        assert set(spec) <= {
            "basis",
            "h_w_m2k",
            "copper_delta_um",
            "dielectric_delta_um",
        }
        assert (
            t["index"] == i
            and spec["basis"].strip()
            and len(spec["basis"].encode()) <= 512
        )
        assert t["h_w_m2k"] == spec["h_w_m2k"] and 0.1 <= t["h_w_m2k"] <= 500
        for field in ("copper", "dielectric"):
            base = row[field + "_um"]
            delta = spec.get(field + "_delta_um", [0] * len(base))
            assert len(base) == len(delta) and all(
                type(d) is int and -32768 <= d <= 32767 for d in delta
            )
            assert t[field + "_um"] == [a + b for a, b in zip(base, delta, strict=True)]
            assert min(t[field + "_um"]) > 0
        key = (t["h_w_m2k"], tuple(t["copper_um"]), tuple(t["dielectric_um"]))
        assert key not in seen
        seen.add(key)
        same = all(t[k] == row[k] for k in ("copper_um", "dielectric_um"))
        assert (t["board"] == row["key"]) == same and len(t["board"]) == 64
        results = t["samples"]
        assert 0 < len(results) <= 3 * len(cases) and len(results) % len(cases) == 0
        reason = None
        for k, v in enumerate(results):
            level, j = divmod(k, len(cases))
            assert (v["pitch_um"], v["plane_refinement"]) == grids[level]
            assert v["case"] == j and v["converged"] and abs(v["balance_w"]) < 1e-7
            rise = v["max_rise_k"]
            assert isclose(rise, v["hotspot"][2] - cases[j]["conditions"]["ambient_c"])
            assert v["ok"] == (rise <= limit and v["min_drop_margin_mv"] >= 0)
            if j + 1 == len(cases):
                current = results[: k + 1]
                high = max(x["max_rise_k"] for x in current)
                if high > limit:
                    reason = "stress_rise_limit"
                elif min(x["min_drop_margin_mv"] for x in current) < 0:
                    reason = "stress_dc_drop"
                elif limit - high < reserve:
                    reason = "stress_rise_margin"
                if reason:
                    assert k + 1 == len(results)
        if not reason:
            assert len(results) == 3 * len(cases)
            high, reason = contact_peak(q, t, live, high)
        else:
            assert "contacts" not in t and "contact_peak_k" not in t
        assert high == t["peak_k"]
        peak = max(peak, high)
        if reason:
            assert i + 1 == len(trials)
            assert (
                t["status"] == row["status"] == "FAIL"
                and t["reason"] == row["reason"] == reason
            )
            return peak
        assert (
            t["status"] == "screened"
            and "reason" not in t
            and len(results) == 3 * len(cases)
        )
    assert len(trials) == len(scenarios) and row["status"] == "screened"
    return peak


def rail_provider(instances):
    """Locate the unique versioned module advertising an external supply choice."""
    (host,) = [
        v
        for v in instances
        if "module" in v and module_tree.library(v["module"], v["requires"])
        .get("params", {})
        .get("external_rail", {})
        .get("choices")
    ]
    return host


def stack_selection(history, index, live, src, review):
    """Reconstruct the winning intent, reserves, ranking and sampled corners from delivery."""
    q = history["request"]
    assert history["schema"] == "ModuleStackSearch/1" and q["op"] == "stack_search"
    assert all(
        history[k] is False
        for k in (
            "measured",
            "qualified",
            "production",
            "mesh_qualified",
            "time_budget_exceeded",
        )
    )
    base = deepcopy(q["package"])
    assert base["op"] == "hardware_project"
    priority = q.get("priority", "fewer_parts")
    assert priority == history["priority"] and priority in ("lower_rise", "fewer_parts")
    limit = base["common"]["max_temperature_rise_c"]
    drill_floor = q.get("min_drill_margin_um", 0)
    heat_floor = q.get("min_rise_margin_k", 0)
    assert min(drill_floor, heat_floor) >= 0
    count = len(live["mixed_cases"]["cases"])
    assert 1 <= len(q["choices"]) <= 8
    ranks, seen = {}, set()
    for i, (p, row) in enumerate(zip(q["choices"], history["trials"], strict=True)):
        assert i == row["choice"] and p["external_rail"] == row["external_rail"]
        cu = p["copper_um"]
        assert cu == row["copper_um"] and sum(cu) == row["copper_sum_um"]
        assert row["status"] in ("FAIL", "UNKNOWN", "screened")
        if "entry" not in row:
            assert (
                row["status"] == "UNKNOWN" and row["reason"] == "material_unavailable"
            )
            continue
        path = Path("library/laminate") / (
            "choices.json" if cu == [35] * 4 else "four_heavy.json"
        )
        assert row["material_sha256"] == sha(path)
        matches = [s for s in read(path)["choices"] if s["copper_um"] == cu]
        entry = p.get(
            "laminate_entry",
            min(matches, key=lambda s: (s["dielectric_um"][0], s["entry"]))["entry"],
        )
        assert entry == row["entry"] and (entry, p["external_rail"]) not in seen
        seen.add((entry, p["external_rail"]))
        (stock,) = [s for s in matches if s["entry"] == entry]
        assert row["dielectric_um"] == stock["dielectric_um"]
        if row["drill_margin_um"] < drill_floor:
            assert row["status"] == "FAIL" and row["reason"] == "drill_margin"
            assert "key" not in row and "samples" not in row
            continue
        if row["status"] == "UNKNOWN":
            assert "reason" in row
            continue
        if row["status"] == "FAIL" and "stresses" not in row and "contacts" not in row:
            peaks = [s["nominal_k"] for s in row["samples"]]
            peaks.extend(
                r["max_rise_k"]
                for s in row["samples"]
                for r in s["rows"]
                if "max_rise_k" in r
            )
            maximum = max(peaks)
            assert maximum == row["peak_k"] and limit - maximum < heat_floor
            assert row["reason"] == ("rise_limit" if maximum > limit else "rise_margin")
            continue
        assert row["case_count"] == count
        assert row["surface"]["openings"] == {}
        a, b = row["surface"]["balance"]["fill"]
        assert (
            row["surface"]["balance"]["all_within_15"]
            and 0 < min(a, b) <= max(a, b) <= 1
        )
        assert abs(a - b) <= min(a, b) * 0.15
        samples = row["samples"]
        assert sorted(s["case"] for s in samples) == list(range(count))
        peaks = []
        for s in samples:
            assert (
                s["limit_k"] == limit
                and s["status"] == "screened"
                and not s["mesh_qualified"]
            )
            assert len(s["rows"]) == len({r["pitch_um"] for r in s["rows"]}) == 2
            peaks.append(s["nominal_k"])
            for r in s["rows"]:
                assert r["ok"] and r["converged"] and abs(r["balance_w"]) < 1e-7
                peaks.append(r["max_rise_k"])
        maximum = stress_peak(q, row, live, max(peaks))
        assert maximum == row["peak_k"] and isclose(
            limit - maximum, row["rise_margin_k"]
        )
        if row["status"] == "FAIL":
            assert "stresses" in row or "contacts" in row
            continue
        assert "reason" not in row
        assert limit - maximum >= heat_floor and row["drill_margin_um"] >= drill_floor
        parts = row["parts"]
        score = (
            (parts, sum(cu), maximum)
            if priority == "fewer_parts"
            else (maximum, parts, sum(cu))
        )
        ranks[i] = (*score, -row["drill_margin_um"], row["revision"])

    chosen = min(ranks, key=ranks.get)
    assert chosen == history["selected"] == index["stack_index"]
    row = history["trials"][chosen]
    assert row["key"] == live["key"] == index["stack_origin"]
    assert row["revision"] == index["revision"] and row["parts"] == len(
        live["board"]["parts"]
    )
    assert live["board"]["dielectric"] == row["dielectric_um"]
    assert live["laminate"]["entry"] == row["entry"]
    tool, bore, land = live["board"]["through_um"]
    # Same radial stress as the independent artwork audit, recomputed from delivered diameters.
    margin = (land - max(tool + 75, bore + 76)) / 2 - 50 * 2**0.5 - 50 - 15
    assert isclose(margin, row["drill_margin_um"]) and margin >= drill_floor
    choice = q["choices"][chosen]
    brief = base["brief"]
    host = rail_provider(brief["instances"])
    host.setdefault("params", {})["external_rail"] = choice["external_rail"]
    brief["copper_um"] = choice["copper_um"]
    brief.pop("laminate_entry", None)
    if "laminate_entry" in choice:
        brief["laminate_entry"] = choice["laminate_entry"]
    base.setdefault("books", [])
    base.pop("detail", None)
    assert base.pop("diagnostic", None) is None
    assert base == index["execution"] and canonical(base) == index["execution_digest"]
    assert live["source"]["composition"]["external_rail"] == choice["external_rail"]
    assert row["samples"][0] == src["thermal_sensitivity"]
    for probe in row["samples"]:
        j = probe["case"]
        check_probe(
            live, review, probe, j, review["power"]["cases"][j]["rise_k"], limit
        )
        assert [r["pitch_um"] for r in probe["rows"]] == [
            r["pitch_um"] for r in src["thermal_sensitivity"]["rows"]
        ]
    return dict(
        selected=chosen,
        eligible=sorted(ranks),
        priority=priority,
        cases=count,
        samples=2 * count,
        stress_samples=sum(len(t["samples"]) for t in row.get("stresses", [])),
        **(
            {
                "contact_samples": sum(
                    len(t["contacts"]) for t in [row, *row.get("stresses", [])]
                )
            }
            if "contacts" in row
            else {}
        ),
        peak_k=row["peak_k"],
        drill_margin_um=margin,
        scope="Delivered option checked against declared alternatives. Ranking replay uses recorded metrics for other options. No independent temperature solution.",
    )


def undo_profiles(source, event):
    """Reverse a width-only retry and prove the pre-fixture centre lines and widths."""
    trial = event["trials"][-1]
    edits = trial["profiles"]
    assert trial["ok"] and not trial["widths"] and 1 <= len(edits) <= 48
    assert not {"tap", "secondary"} & trial.keys()
    board = source["board"]
    layers = len(board["copper"])
    assert layers in (2,4)
    maximum = board["rules"]["power"]["spread_max_um"]
    assert maximum <= 1600 and "mesh" in trial
    routes = deepcopy(source["routes"])
    seen = set()
    for step in reversed(edits):
        key, idx, layer = step["net"], step["edge"], step["layer"]
        assert (key, idx) not in seen and (layer == 1 or (layers == 2 and layer == 2))
        assert key in board["rules"]["width_um"]
        seen.add((key, idx))
        (run,) = [r for r in routes if r["net"] == key]
        lines, widths = run["lines"], run["width_um"]
        first, parts = step["append"], step["parts"]
        assert 0 <= idx < first and len(lines) == first + len(parts) - 1
        assert 1 <= len(parts) <= 64
        before = step["from"]
        u, v, w = before["a"], before["z"], before["width"]
        assert step["overridden"] in (True, False)
        d = [z - a for a, z in zip(u, v, strict=True)]
        assert len(d) == 2 and d != [0, 0] and (not all(d) or abs(d[0]) == abs(d[1]))
        total = d[0] ** 2 + d[1] ** 2
        at, distance = u, 0
        assert any(p["width"] > w for p in parts)
        for i, piece in enumerate(parts):
            j = first + i - 1 if i else idx
            assert lines[j] == [at, piece["z"], layer] and piece["a"] == at
            size = piece["width"]
            assert widths[str(j)] == size and size % 2 == 0 and w <= size <= maximum
            at = piece["z"]
            x, y = at[0] - u[0], at[1] - u[1]
            pos = x * d[0] + y * d[1]
            assert x * d[1] == y * d[0] and distance < pos <= total
            distance = pos
            del widths[str(j)]
        assert at == v
        del lines[first:]
        lines[idx] = [u, v, layer]
        if step["overridden"]:
            widths[str(idx)] = w
        else:
            assert w == board["rules"]["width_um"][key]
        if not widths:
            del run["width_um"]
    count = {r["net"]: len(r["lines"]) for r in routes}
    assert all(i < count[net] for net, i in seen)
    assert canonical(routes) == event["original"] != trial["proposed"]
    return routes


def previous_spread(event, routes):
    first = event["previous"]
    assert first["adopted"] and not {"initial_mesh", "previous"} & first.keys()
    (valid,) = [t for t in first["trials"] if t["ok"]]
    assert valid == first["trials"][-1] and not valid["holds"]
    assert valid["proposed"] == event["original"] != first["original"]
    start = event["initial_mesh"]
    assert valid["after_access"] == start["after_access"]
    assert (
        first["limit_k"] == event["limit_k"]
        and first["initial_max_rise_k"] > first["limit_k"]
    )
    nominal = (
        probe_order(start, start["declared_cases"])[0]
        if "other_cases" in start
        else start
    )
    assert isclose(valid["max_rise_k"], nominal["nominal_k"])
    if routes is not None:
        taps = ([valid] if "tap" in valid else [])
        if valid.get("secondary",{}).get("used"):
            taps.append(valid["secondary"])
        assert valid["widths"] or taps
        for row in taps:
            (via,)=[v for run in routes for v in run["vias"] if v["at"]==row["tap"]["at_um"]]
            assert via["drill"]=="through" and via["first"]==1 and via["last"] in (2,4)
        checked = set()
        for step in valid["widths"]:
            point = step["net"], step["edge"]
            assert point not in checked
            checked.add(point)
            (run,) = [r for r in routes if r["net"] == point[0]]
            assert run["width_um"][str(point[1])] == step["to_um"] > step["from_um"]


def check_changes(brief, live, src, review, rows, limit, ma):
    source = src["solution"]
    event = src["thermal_search"]
    assert (
        event["adopted"] is True
        and event["initial_max_rise_k"] > limit == event["limit_k"]
    )
    (accepted,) = [x for x in event["trials"] if x["ok"]]
    assert event["trials"][-1] == accepted and not accepted["holds"]
    assert canonical(source["routes"]) == accepted["proposed"] != event["original"]
    assert (
        canonical(live["routes"])
        == accepted["after_access"]
        == canonical(review["candidate"]["routes"])
    )
    widths = {}
    for edge in accepted["widths"]:
        key = (edge["net"], edge["edge"])
        assert key not in widths
        widths[key] = edge["to_um"]
        (route,) = [x for x in source["routes"] if x["net"] == key[0]]
        assert route["width_um"][str(key[1])] == widths[key] > edge["from_um"]
        assert widths[key] <= source["board"]["rules"]["power"]["spread_max_um"]
    prior_routes = None
    if "profiles" in accepted:
        prior_routes = undo_profiles(source, event)
    if "previous" in event:
        previous_spread(event, prior_routes)
    taps = [accepted] if "tap" in accepted else []
    if accepted.get("secondary", {}).get("used"):
        second = accepted["secondary"]
        assert second["contact"] == accepted["next_contact"]
        assert second["rise_k"] < accepted["after_tap_pre_dft_k"]
        taps.append(second)
    for record in taps:
        point = record["tap"]["at_um"]
        (net,) = [
            n for n, p in live["schematic"]["nets"].items() if record["contact"] in p
        ]
        for item in (source, live):
            (via,) = [
                v
                for r in item["routes"]
                if r["net"] == net
                for v in r["vias"]
                if v["at"] == point
            ]
            assert (
                via["drill"] == "through"
                and via["first"] == 1
                and via["last"] == brief["layers"]
            )
    if "initial_mesh" in event or "mesh" in accepted or "profiles" in accepted:
        worst = sensitivity(live, src, rows, limit, review)
        assert accepted["mesh"] == worst and worst["status"] == "screened"
    if "initial_mesh" in event:
        # Keep the triggering failure even if the hotspot moves to another corner.
        trigger = event["initial_mesh"]
        idx = event["case"]
        assert 0 <= idx < len(rows) and trigger["case"] == idx
        assert trigger["status"] == "FAIL"
        assert trigger["after_access"] != accepted["after_access"]
        full = "other_cases" in worst
        samples = probe_order(trigger, len(rows)) if full else [trigger]
        for record in samples:
            assert (
                record["after_access"] == trigger["after_access"]
                and record["nominal_k"] <= limit
            )
            check_grid(live, record, limit, full=full)
        if worst["case"] == idx:
            assert "prior_corner" not in accepted
            replay = worst
        else:
            replay = check_probe(
                live,
                review,
                accepted["prior_corner"],
                idx,
                rows[idx]["rise_k"],
                limit,
                full=full,
            )
            if full:
                assert replay in worst["other_cases"]
            assert replay["status"] == "screened"
        assert [r["pitch_um"] for r in trigger["rows"]] == [
            r["pitch_um"] for r in replay["rows"]
        ]
        peaks = [r["max_rise_k"] for r in trigger["rows"] if "max_rise_k" in r]
        assert peaks and isclose(max(peaks), event["initial_max_rise_k"])
    assert isclose(max(x["rise_k"] for x in rows), accepted["max_rise_k"])
    return dict(
        before_k=event["initial_max_rise_k"],
        limit_k=limit,
        external_ma=ma,
        cases=rows,
        width_changes=len(widths) + len(accepted.get("profiles", [])),
        new_taps=len(taps),
        mesh_qualified=False,
        measured=False,
    )


def thermal_readback(brief, live, src, review):
    """Check immutable load corners, fixture copper and every recovered rail case."""
    spec = live["source"]
    intent = spec["digital"]
    (host,) = [i for i in brief["instances"] if i.get("module") == "spi_host"]
    version = host["requires"].removeprefix("=")
    params = read(Path("library/modules/spi_host") / (version + ".json"))["params"]

    def value(k):
        v = host.get("params", {}).get(k, params[k]["default"])
        if isinstance(v, dict):
            assert v["unit"] == params[k]["unit"]
            v = v["value"]
        assert isclose(intent[k], v)
        return v

    volts, tol, ma = map(value, ("supply_v", "input_tolerance", "external_ma"))
    limit = spec["common"]["max_temperature_rise_c"]
    assert limit == intent["max_rise_c"]
    assert (
        spec["analog"]["supply_v"] == volts and spec["analog"]["input_tolerance"] == tol
    )
    cases = live["mixed_cases"]["cases"]
    assert (
        cases == src["mixed_cases"]["cases"]
        and len(cases) == 2 * spec["analog"]["channels"]
    )
    inputs = sorted((volts * (1 - tol), volts * (1 + tol)))
    rows = []
    for i, (case, result) in enumerate(
        zip(cases, review["power"]["cases"], strict=True)
    ):
        c = case["conditions"]
        first = c["loads"][0]
        corner, channel = divmod(i, spec["analog"]["channels"])
        assert case["corner"] == corner and case["channel"] == channel + 1
        assert isclose(first["voltage_v"], inputs[corner])
        inlet = first["source"][0].split(".")[0]
        (ext,) = [x for x in c["loads"] if x["sink"][0].split(".")[0] == inlet]
        assert isclose(ext["amps"] * 1000, ma)
        check_external(host, live, controller_loads(live, c), c, ext)
        assert (
            c["max_rise_c"] == limit
            and c["ambient_c"] == spec["common"]["ambient_c"][corner]
        )
        assert c["max_drop_fraction"] == spec["common"]["dc_path_drop_fraction_max"]
        y = result["solved"]
        assert (
            y["ok"]
            and y["converged"]
            and abs(y["balance_w"]) < 1e-7
            and not y["measured"]
        )
        assert y["board"] == live["key"] and y["basis"] == c["basis"]
        assert (
            c["heat_model"] == y["heat_model"] == "slices"
            and c["pitch_um"] == y["pitch_um"]
        )
        assert c["plane_refinement"] == y["plane_refinement"]
        rise = y["hotspot"][2] - c["ambient_c"]
        assert (
            isclose(result["rise_k"], rise)
            and isclose(y["max_rise_k"], rise)
            and rise <= limit
        )
        rows.append(
            dict(input_v=first["voltage_v"], channel=case["channel"], rise_k=rise)
        )
    if "thermal_search" in src:
        result = check_changes(brief, live, src, review, rows, limit, ma)
    else:
        result = dict(
            limit_k=limit,
            external_ma=ma,
            cases=rows,
            measured=False,
            mesh_qualified=False,
        )
    if "thermal_sensitivity" in src:
        result["sensitivity"] = sensitivity(live, src, rows, limit, review)
    return result


def passive_network(brief, live, source, *, expansion=None):
    """Trace each passive from device ordinals on the assembled schematic.

    Never infer that a shared parent implies any particular electrical model.
    """
    import module_transfer as tx

    if expansion is None:
        cards, _, _, anchors, extra = declarations(brief, live, attached=True)
    else:
        cards, anchors, extra = expansion
    for section in ("mixed_cases", "port", "source"):
        assert live[section] == source[section]
    graph = live["source"]["composition"]
    intent = live["source"]["digital"]
    (host,) = [i for i in brief["instances"] if i.get("module") == "spi_host"]
    version = host["requires"].removeprefix("=")
    assert version and all(n.isdecimal() for n in version.split("."))
    params = read(Path("library/modules/spi_host") / (version + ".json"))["params"]
    for name in ("rail_v", "output_tolerance"):
        spec = params[name]
        value = host.get("params", {}).get(name, spec["default"])
        assert spec["min"] <= value <= spec["max"] and intent[name] == value
        assert live["mixed_cases"]["limits"][name] == value
    carrier = live["port"]
    port = carrier.get("attachment", {})
    names = {t: net for net, terms in extra["nets"].items() for t in terms}
    models = rb.reference(Path("library/system/peripheral_loads.json"))
    bypass = {pad.split(".")[0] for pad, _ in anchors}

    def wires(ref):
        return {p["name"]: names[f"{ref}.{p['number']}"] for p in cards[ref]["pins"]}

    buses = set()
    for ref in port.get("devices", {}):
        model = models["devices"][cards[ref]["mpn"]]
        pins = wires(ref)
        pair = frozenset(pins[k] for k in model["bus"])
        assert len(pair) == 2 and all(pair.isdisjoint(old) for old in buses)
        buses.add(pair)
    headers = set(buses)
    for c in brief["instances"]:
        if c.get("module") == "can_phy":
            headers.add(frozenset(c["bind"][k] for k in ("H", "L")))
    direction, termination = set(), set()
    expected, pullups = {}, {}
    for ref, card in cards.items():
        if ref in port.get("devices", {}) or ref in bypass:
            continue
        assert all(p["role"] == "passive" for p in card["pins"])
        pair = frozenset(wires(ref).values())
        if card["parameters"].get("type") == "connector":
            assert any(pair == line | {"GND"} for line in headers)
            continue
        assert len(pair) == len(card["pins"]) == 2
        mpn = card["mpn"]
        if "VCC" in pair:
            assert card["package"].startswith("R")
            (line,) = [t for t in extra["nets"]["VCC"] if t.startswith(ref + ".")]
            (tail,) = [ref + "." + str(p["number"]) for p in card["pins"]
                       if ref + "." + str(p["number"]) != line]
            ret, signal = tail, None
            if "GND" not in pair:
                # Follow the installed signal wire to the unique output.
                # Derive its ground lead from that part's independent model.
                net = names[tail]
                assert net not in direction and carrier["roles"][net]["role"] == "input"
                direction.add(net)
                (out,) = [
                    t for t in extra["nets"][net]
                    for pad in cards[t.split(".")[0]]["pins"]
                    if pad["role"] == "output" and t.endswith("." + str(pad["number"]))
                ]
                driver = out.split(".")[0]
                model = models["devices"][cards[driver]["mpn"]]
                (ret,) = [driver + "." + str(p["number"]) for p in cards[driver]["pins"]
                          if p["name"] == model["return"]]
                assert names[ret] == "GND"
                signal = dict(net=net, path=[tail, out], test_ma=model["io_ma"])
            # Obtain values and rating from the independent component reader.
            model, digest = tx._device(mpn)
            book = Path("library/system/passive_ratings.json")
            standard = tx._standard(
                rb.reference(book), sha(book), mpn, card, model, digest
            )
            assert standard is not None
            params = model["parameters"]
            kind, r, limit = tx._passive(card, params, {}, ref, [])
            tol = params["tolerance"]
            assert kind == "R" and 0 < tol < 1
            high = intent["rail_v"] * (1 + intent["output_tolerance"])
            amps = high / (r - r * tol)
            watts = high * amps
            assert 0 < watts <= standard["standard_w"] and high <= limit["rated_v"]
            record = dict(
                sink=[line, ret],
                mpn=mpn,
                ohm=r,
                tolerance=tol,
                rail_max_v=high,
                power_w=watts,
                amps=amps,
                model_sha256=digest,
                p70=standard,
                qualified=False,
            )
            if signal is not None:
                assert 0 < amps * 1000 <= signal["test_ma"]
                pullups[ref] = dict(record, signal=signal)
            else:
                expected[ref] = record
            for row in live["mixed_cases"]["cases"]:
                case = row["conditions"]
                branches = [
                    v for v in controller_loads(live, case)["VCC"] if line in v["sink"]
                ]
                assert len(branches) == 1, ("rail load count", line, len(branches))
                branch = branches[0]
                assert branch["sink"] == [line, ret] and isclose(
                    branch["amps"], amps, abs_tol=1e-12
                )
                assert all(
                    isclose(case["watts"][t], watts / 2, abs_tol=1e-12)
                    for t in (line, tail)
                )
            continue
        # Check the role of a termination or local bias against its declared
        # library reference, not a substring of its MPN or of the net name.
        rule = models["passives"][mpn]
        (part,) = [
            p for p in read(rule["source"])["parts"] if p["ref"] == rule["reference"]
        ]
        assert part["mpn"] == mpn
        if pair in buses:
            assert pair not in termination and rule["role"] == "termination"
            termination.add(pair)
        else:
            (signal,) = pair - {"GND"}
            assert (
                "GND" in pair and signal not in direction and rule["role"] == "pulldown"
            )
            assert (
                port["signals"][signal] == rule["signal"]
                and carrier["roles"][signal]["role"] == "output"
            )
            direction.add(signal)
    assert graph.get("rail_shunts", {}) == carrier.get("rail_shunts", {})
    assert graph.get("rail_shunts", {}).keys() == expected.keys()
    assert port.get("pullups", {}).keys() == pullups.keys()
    for ref, values in (expected | pullups).items():
        actual = (graph["rail_shunts"] if ref in expected else port["pullups"])[ref]
        assert set(actual) == values.keys() | {"scope"} and actual["scope"]
        for key, v in values.items():
            if key == "signal":
                assert actual[key]["scope"] and {k: w for k, w in actual[key].items() if k != "scope"} == v
            elif type(v) == float:
                assert isclose(actual[key], v, abs_tol=1e-12)
            else:
                assert actual[key] == v and (type(v) != bool or actual[key] is v)
    return expected


def attachment(brief, live, source):
    """Reconstruct spare pins, driver directions, power loads and heat from library data."""
    cards, _, kinds, anchors, extra = declarations(brief, live, attached=True)
    spec = live["source"]
    (host,) = [p for p in brief["instances"] if "mux" in p]
    assert (
        host["module"] == "spi_host"
        and spec["composition"]["ir"]["attachment_mux"] == host["mux"]
    )
    port = live["port"]
    info = port["attachment"]
    board = live["schematic"]
    nets = board["nets"]
    (chip,) = [
        ref
        for ref, mpn in board["bom"].items()
        if Path("library/mux", mpn + ".json").is_file()
    ]
    cpu, _ = device(board["bom"][chip])
    selected = mux_pins(host, cpu, {"mux": info})
    signals = {
        net: g["kind"] + "." + k for g in host["mux"] for k, net in g["bind"].items()
    }
    assert signals == info["signals"] and len(signals) == len(selected)
    pins = {p["name"]: str(p["number"]) for p in cpu["pins"]}
    assert live["source"] == source["source"] and source["mux"]["controller"] == chip
    reserved = {g["unit"] for g in source["mux"]["selected"]}
    assert not reserved.intersection(g["unit"] for g in host["mux"])
    roles = port["roles"]
    for pin, (net, mode) in selected.items():
        pad = chip + "." + pins[pin]
        assert roles[net] == dict(pin=pin, role=mode, terminal=pad, net=net)
        assert sorted(nets[net]) == sorted([pad] + extra["nets"][net])
        assert mode in ("input", "output")
        other = [kinds[t] for t in extra["nets"][net] if kinds[t] != "passive"]
        assert other and (
            other == ["output"] if mode == "input" else set(other) == {"input"}
        )
    data = rb.reference(Path("library/system/peripheral_loads.json"))
    assert data["format"] == "peripheral-loads/1"
    ctrl = rb.reference(Path("library/mixed_spi/parts.json"))["interfaces"][
        "controller"
    ]
    assert ctrl["mpn"] == cpu["mpn"]
    rail = spec["digital"]["rail_v"]
    tol = spec["digital"]["output_tolerance"]
    lo, hi = rail * (1 - tol), rail * (1 + tol)
    low, high = ctrl["vi_ttl_fraction"]
    dv = ctrl["vo_drop_v"]
    loads = []
    devices = set()
    used = set()
    for ref, card in sorted(cards.items()):
        if all(p["role"] == "passive" for p in card["pins"]):
            continue
        devices.add(ref)
        m = data["devices"][card["mpn"]]
        p = info["devices"][ref]
        assert p["mpn"] == card["mpn"] and p["model"] == m and p["verified"] is False
        assert m["loaded_max_ma"] is None and m["scenario_ma"] > 0
        assert card["supply_mv"][0] <= 1000 * lo < 1000 * hi <= card["supply_mv"][1]
        assert all(isclose(x, y) for x, y in zip(p["supply_v"], (lo, hi), strict=True))
        levels = [
            lo - dv - card["parameters"]["vih_min_v"],
            card["parameters"]["vil_max_v"] - dv,
            lo - m["voh_drop_v"] - high * hi,
            low * lo - m["vol_max_v"],
        ]
        assert min(levels) > 0 and all(
            isclose(x, y) for x, y in zip(levels, p["level_margins_v"], strict=True)
        )
        pad = {v["name"]: f"{ref}.{v['number']}" for v in card["pins"]}
        names = {t: k for k, terms in nets.items() for t in terms}
        for pin, kind in m["logic"].items():
            net = names[pad[pin]]
            assert signals[net] == kind
            used.add(net)
        bus = [names[pad[pin]] for pin in m["bus"]]
        assert len(set(bus)) == len(bus) and set(bus).isdisjoint(
            {"VCC", "GND", *signals}
        )
        for n in bus:
            assert sorted(nets[n]) == sorted(extra["nets"][n])
        sink = [pad[m["supply"]], pad[m["return"]]]
        assert [names[t] for t in sink] == ["VCC", "GND"]
        for pair in card["constraints"]["bypass"]:
            (cap,) = [a for a, t in anchors if t == ref + "." + pair["pin"]]
            assert cards[cap.split(".")[0]]["parameters"]["value"] == pair["value"]
            assert names[cap] == "VCC" and names[cap.split(".")[0] + ".2"] == "GND"
            assert [cap, pad[pair["pin"]], pair["center_um"], pair["trace_um"]] in live[
                "bypass"
            ]
        amps = m["scenario_ma"] * 0.001
        loads.append(dict(sink=sink, amps=amps))
        conditions = live["mixed_cases"]
        for row in conditions["cases"]:
            power = row["conditions"]
            current = controller_loads(live, power)["VCC"]
            (ic,) = [x for x in current if x["sink"] == sink]
            assert isclose(ic["amps"], amps)
            heat = {k: v for k, v in power["watts"].items() if k.startswith(ref + ".")}
            assert set(heat) == set(pad.values())
            assert all(isclose(w, hi * amps / len(pad)) for w in heat.values())
    assert (
        devices == info["devices"].keys()
        and devices
        and loads == info["loads"]
        and used == signals.keys()
    )
    resistors = passive_network(brief, live, source, expansion=(cards, anchors, extra))
    return dict(
        **({"rail_shunts": resistors} if resistors else {}),
        **({"pullups": info["pullups"]} if info.get("pullups") else {}),
        bom=extra["bom"],
        pins=selected,
        loads=loads,
        loaded_limit="UNKNOWN",
        verified=False,
    )


def _supply_graph(cards, assignments, roles):
    """Trace each powered pad back to an explicitly supplied connector."""
    supplies, upstream, driven = {}, {}, set()
    required = set()
    for pin, role in roles.items():
        net = assignments[pin]
        owner, number = pin.rsplit(".", 1)
        card = cards[owner]
        original = card["pins"][int(number) - 1]["role"]
        if role in ("ground", "ground_in"):
            assert net == "GND"
        if role == "output":
            assert net not in driven and net != "GND"
            driven.add(net)
        if role == "power_in":
            required.add(pin)
        v = re.fullmatch(r"source\((\d+(?:\.\d+)?)V\)", role)
        if not v:
            continue
        assert net not in supplies and net != "GND"
        supplies[net] = round(float(v[1]) * 1000)
        if role == original:
            assert card["parameters"]["vout_mv"] == supplies[net]
            inputs = [
                assignments[owner + "." + str(p["number"])]
                for p in card["pins"]
                if p["role"] == "power_in"
            ]
            assert inputs
            upstream[net] = inputs
            required.add(pin)
        else:
            assert original == "passive" and card["parameters"]["type"] == "connector"
    assert driven.isdisjoint(supplies)
    if required:
        assert "ground" in roles.values()
    traced = set()

    def trace(net, seen):
        assert net in supplies and net not in seen
        if net not in traced:
            for other in upstream.get(net, []):
                trace(other, seen | {net})
            traced.add(net)

    for pin in required:
        net = assignments[pin]
        trace(net, set())
        if roles[pin] == "power_in":
            lo, hi = cards[pin.split(".")[0]]["supply_mv"]
            assert lo <= supplies[net] <= hi
    return supplies, required


def inspect_planes(source, board, assignments, links, runs):
    from collections import Counter

    policy = source.get("plane_policy")
    rules = board["rules"]
    if policy is None:
        # Original four-layer materialisations reserved only the return
        # layer and only on boards having multiple bypass links.
        expected = {"2": "GND"} if source["layers"] == 4 and len(links) > 1 else {}
        assert board["planes"] == expected
        assert "power" not in rules and not rules.get("width_um")
        return None
    assert policy == "bypass" and source["layers"] == 4
    assert rules["mask_dam_um"] == 100
    loads = Counter(assignments[lead] for _, lead, *_ in links)
    fanout = Counter(assignments.values())
    chosen = min(loads, key=lambda k: (-loads[k], -fanout[k], k), default="GND")
    assert board["planes"] == {"2": "GND", "3": chosen}
    if "copper_um" in source:
        assert source["copper_um"] == board["copper"]
    if max(board["copper"]) > 35:
        line, gap = read("library/laminate/heavy.json")["screen"]["line_gap_um"]
        assert "copper_um" in source
    else:
        line = gap = 150
    assert board["ground"] == "GND" and board["line"] == line and board["gap"] == gap
    wider = {}
    for run in runs:
        for index, width in run.get("width_um", {}).items():
            assert run["net"] == "GND" and line <= width <= 1600 and width % 2 == 0
            assert 0 <= int(index) < len(run["lines"])
            wider[index] = width
    if wider:
        assert rules["width_um"] == {"GND": line}
        terminals = sorted(k for k, net in assignments.items() if net == "GND")
        bound = rules["power"]["paths"][0]["terminals"]
        assert sorted(bound) == terminals
        assert rules["power"] == dict(
            neck_max_um=0,
            spread_max_um=1600,
            paths=[dict(net="GND", terminals=bound, vias=1)],
        )
    else:
        assert not rules.get("width_um") and "power" not in rules
    return dict(bypass_per_net=dict(loads), supply_plane=chosen, ground_spread_um=wider)


def inspect(brief, live, receipt):
    cards, positions, roles, anchors, logical = declarations(brief, live)
    assignments = rb.assign(logical)
    supplies, required = _supply_graph(cards, assignments, roles)
    need = {
        (ref, row["pin"], row["value"])
        for ref, card in cards.items()
        for row in card.get("constraints", {}).get("bypass", [])
    }
    links, paths_um = [], {}
    for cap, named in anchors:
        owner, signal = named.split(".")
        device = cards[owner]
        pads = {t["name"]: str(t["number"]) for t in device["pins"]}
        if signal.isdecimal():
            (signal,) = [k for k, v in pads.items() if v == signal]
        pin = owner + "." + pads[signal]
        required.discard(pin)
        ref = cap.split(".")[0]
        value = cards[ref]["parameters"]["value"]
        need.remove((owner, signal, value))
        (rule,) = [
            v
            for v in device["constraints"]["bypass"]
            if v["pin"] == signal and v["value"] == value
        ]
        assert cards[ref]["parameters"]["value"] == rule["value"]
        assert (
            assignments[ref + ".2"]
            == assignments[owner + "." + pads[rule["return"]]]
            == "GND"
        )
        net = assignments[pin]
        assert net == assignments[cap] and net in supplies
        assert roles[pin] == "power_in" or roles[pin].startswith("source(")
        (run,) = [r for r in live["routes"] if r["net"] == net]
        upper = paths.top(run, positions[cap], positions[pin])
        span = dist(positions[cap], positions[pin])
        assert upper <= rule["trace_um"] and span <= rule["center_um"]
        links.append([cap, pin, rule["center_um"], rule["trace_um"]])
        (report,) = [row for row in receipt["links"] if row["from"] == cap]
        assert (
            report["to"] == pin
            and isclose(report["center_um"], span)
            and report["upper_um"] == upper
        )
        paths_um[cap] = upper
    assert not required and not need and links == live.get("bypass", [])
    from connector_readback import proximity
    extra = proximity(brief, live) if brief.get("layout") else []
    assert [row[:3] for row in links] + extra == live["board"]["rules"].get("near", [])
    source = live["source"]
    assert ("electrical" in brief) == ("electrical" in source) == ("transfer" in source)
    evidence = dict(
        bom=logical["bom"],
        nets=len(logical["nets"]),
        pins=len(assignments),
        nc=logical["nc"],
        supplies_mv=supplies,
        bypass_upper_um=paths_um,
        probes=sorted(v["net"] for v in live["contacts"]),
    )
    planes = inspect_planes(source, live["board"], assignments, links, live["routes"])
    if planes:
        evidence["planes"] = planes
    if "electrical" in brief:
        from module_transfer import verify

        evidence["transfer"] = verify(
            brief["electrical"], source, cards, assignments, roles, supplies
        )
    return evidence
