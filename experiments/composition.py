"""Replay structural hardware requests against one executable. No acceptance grading."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import subprocess
import sys
from time import perf_counter
from importlib.util import find_spec

import branch_048
import cam_022
import compose_review_050
import hardware_037
from common_024 import enc, read, run, save, sha


# Windows validation can keep the independent parser in a local test target.
if find_spec("gerbonara") is None:
    local = Path(__file__).resolve().parents[1] / "build/gerberparser"
    if (local / "gerbonara").is_dir():
        sys.path.append(str(local))


def second_bank(base):
    quad = deepcopy(base)
    parts = quad["brief"]["instances"]
    (host,) = [x for x in parts if x["module"] == "spi_host"]
    (bank,) = [x for x in parts if x["module"] == "sar_pair"]
    extra = deepcopy(bank)
    extra["id"] = "extra"
    extra["bind"].update(CS=["CS3", "CS4"], IN1="IN3", IN2="IN4")
    host["bind"]["CS"].extend(extra["bind"]["CS"])
    parts.append(extra)
    return quad


def requests(with_can=False):
    base = read("examples/composition/request.json")
    yield "dual", base
    quad = second_bank(base)
    yield "quad", quad
    tap = deepcopy(base)
    tap["brief"]["instances"].append(
        dict(
            id="tap", module="header", requires="=1.0.0", bind=dict(GND="GND", P="SCLK", Q="SDATA")
        )
    )
    yield "header", tap
    alt = deepcopy(base)
    inputs = alt["brief"]["instances"][1]
    inputs["bind"]["CS"].reverse()
    inputs["params"]["source_ohm"] = 12000
    yield "rebind", alt
    probe = deepcopy(base)
    probe["brief"]["instances"].append(
        dict(id="clk", module="probe", requires="=1.0.0", bind=dict(P="SCLK"))
    )
    yield "probe", probe
    if with_can:
        yield "can", with_bus(base)


def with_bus(base):
    bus = deepcopy(base)
    graph = bus["brief"]["instances"]
    graph[0]["bind"].update(VCC="VCC", CAN_TX="CTX", CAN_RX="CRX")
    graph.append(
        dict(
            id="line",
            module="can_phy",
            requires="=1.0.0",
            bind=dict(VCC="VCC", GND="GND", TXD="CTX", RXD="CRX", H="CAN_H", L="CAN_L"),
            params=dict(rate_bps=500000),
        )
    )
    graph.append(
        dict(
            id="bus",
            module="header",
            requires="=1.0.0",
            bind=dict(P="CAN_H", Q="CAN_L", GND="GND"),
        )
    )
    return bus


def rank_selects(detail, host=None):
    """Score only chip-select bindings. Never export placements into the request."""
    from itertools import combinations, permutations
    from math import dist

    assert not detail["written"]
    if "diagnostic" in detail:
        # Only the original declarations and the selected pads inform the retry.
        view = detail["diagnostic"]
        assert (
            view["view"] == "ports"
            and host
            and (detail.get("open") or detail["project_status"] == "blocked")
        )
        roles = view["roles"]
        xy, nets = {}, {}
        assert set(view["pads_um_layer"]) >= set(host["CS"])
        for net, pads in view["pads_um_layer"].items():
            for pin, (point, layer) in pads.items():
                assert pin not in xy and len(point) == 2 and layer > 0
                xy[pin], nets[pin] = point, net
    else:
        d = detail["design"]
        assert detail["open"]
        instances = d["source"]["composition"]["instances"]
        (declared,) = [v["bind"] for v in instances if v.get("module") == "spi_host"]
        assert host is None or host == declared
        host = declared
        roles = d["port"]["roles"]
        lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
        xy, nets, _ = compose_review_050.poses(d["solution"]["board"], lib, len(host["CS"]))
    n = len(host["CS"])
    assert 1 < n <= 6 and n == len(set(host["CS"]))
    selected = [roles[f"CS{i + 1}"] for i in range(n)]
    pins = [r["terminal"] for r in selected]
    assert [nets[p] for p in pins] == host["CS"] == [r["net"] for r in selected]

    def length(pin, net):
        pads = [xy[pin]] + [xy[p] for p, v in nets.items() if v == net and p not in pins]
        # Three terminals form a triangle. Its two shortest edges are a minimum tree.
        assert len(pads) == 3
        return sum(sorted(dist(u, v) for u, v in combinations(pads, 2))[:2])

    return sorted(
        (sum(length(p, v) for p, v in zip(pins, order, strict=True)), order)
        for order in permutations(host["CS"])
    )


def host_ports(q):
    (host,) = [v["bind"] for v in q["brief"]["instances"] if v.get("module") == "spi_host"]
    return host


def select_retry(q, failed):
    if "design" in failed:
        assert failed["design"]["source"]["composition"]["instances"] == q["brief"]["instances"]
    original = host_ports(q)["CS"]
    ranks = rank_selects(failed, host_ports(q))
    attempt = deepcopy(q)
    host_ports(attempt)["CS"] = next(list(order) for _, order in ranks if list(order) != original)
    return attempt, ranks


def trials(root, with_can):
    cases = dict(requests(with_can))
    if not with_can:
        yield from cases.items()
        return
    # Run the cases with long branch replays first.
    for name in ("dual", "quad", "can"):
        yield name, cases.pop(name)
    yield from cases.items()
    combined = with_bus(read(root / "quad/input.json"))
    yield "combined", combined
    failure = root / "combined/attempts.json"
    if failure.exists() and read(failure).get("open"):
        attempt, ranks = select_retry(combined, read(failure))
        save(
            root / "assigned/selection.json",
            dict(
                source=sha(failure),
                original=host_ports(combined)["CS"],
                ranked=ranks,
                metric="Sum of three-terminal Euclidean minimum tree lengths (um) on failed placement. First alternative only. Not a routing proof.",
            ),
        )
        yield "assigned", attempt


def crosscheck(brief, d):
    # Resolve the external terminals from the declaration and device records.
    # Never infer the intended channel mapping from the generated schedule.
    components = brief["instances"]
    (host,) = [x["bind"] for x in components if x.get("module") == "spi_host"]
    banks = [x["bind"] for x in components if x.get("module") == "sar_pair"]
    ports = [v for bank in banks for v in bank["CS"]]
    assert len(ports) == len(set(ports)) and set(ports) == set(host["CS"])
    nets, bom = (d["schematic"][k] for k in ("nets", "bom"))
    pad = {t: name for name, terms in nets.items() for t in terms}
    assert len(pad) == sum(map(len, nets.values()))
    (chip,) = [k for k, v in bom.items() if Path("library/mux", v + ".json").is_file()]
    doc = Path("library", bom[chip] + ".json")
    pins = read(doc)["pins"]
    numbers = {p["name"]: p["number"] for p in pins if p["role"] == "gpio"}
    banks_spi = read(doc.parent / "mux" / doc.name)["groups"]["spi"]
    (option,) = [x for x in banks_spi if all(x[k] == d["port"][k] for k in ("unit", "config"))]
    clk, _, data, select = option["pins"]
    roles = d["port"]["roles"]
    assert [roles[k]["pin"] for k in ("SCLK", "SDATA", "CS1")] == [clk, data, select]
    for k, net in [(k, host[k]) for k in ("SCLK", "SDATA")] + [
        (f"CS{i}", v) for i, v in enumerate(host["CS"], 1)
    ]:
        term = f"{chip}.{numbers[roles[k]['pin']]}"
        assert roles[k]["terminal"] == term and roles[k]["net"] == pad[term] == net
    from module_readback import converter

    adc = converter(brief, d, pad)
    for i, cs in enumerate(ports, 1):
        bank, j = divmod(i - 1, 2)
        x = banks[bank]
        assert all(x[k] == host[k] for k in ("SCLK", "SDATA", "VIN", "GND"))
        assert pad[f"AJ{i}.1"] == pad[f"AR{i}.1"] == x[f"IN{j + 1}"]
        follower = "AUB" + (str(bank + 1) if bank else "")
        assert pad[f"AR{i}.2"] == pad[f"{follower}.{(3, 5)[j]}"] == pad[f"AC{i}.1"]
        expected = dict(
            vdd="VREF",
            gnd="GND",
            cs_n=cs,
            sclk=host["SCLK"],
            sdata=host["SDATA"],
            vin=pad[f"{follower}.{(1, 7)[j]}"],
        )
        assert expected["vin"] == pad[f"{follower}.{(2, 6)[j]}"]
        for role, net in expected.items():
            assert pad[f"AU{i}.{adc['pin_map'][role]}"] == net
        assert pad[f"ARP{i}.1"] == "VREF" and pad[f"ARP{i}.2"] == cs
    for x in components:
        if x.get("module") == "header":
            (part,) = read("library/modules/header/1.0.0.json")["parts"]
            ref = x["id"] + "_" + part["ref"]
            from connector_readback import replacements
            assert bom[ref] == replacements(brief, d).get(ref, part["mpn"])
            for i, name in enumerate(part["pins"], 1):
                assert pad[f"{ref}.{i}"] == x["bind"][name]
        if x.get("module") == "probe":
            assert x["bind"]["P"] in {z["net"] for z in d["contacts"]}
    assert ports == d["analog"]["spi"]["schedule"]
    return ports


def verify_can(brief, d):
    """Rebuild bus ends, bias, clock and DC load expectations independently."""
    from math import dist, isclose

    parts = brief["instances"]
    (phy,) = [v for v in parts if v.get("module") == "can_phy"]
    (cpu,) = [v["bind"] for v in parts if v.get("module") == "spi_host"]
    w = phy["bind"]
    assert w["VCC"] == cpu["VCC"] == "VCC" and w["GND"] == cpu["GND"] == "GND"
    assert w["TXD"] == cpu["CAN_TX"] and w["RXD"] == cpu["CAN_RX"]
    assert len(set(w.values())) == 6
    (head,) = [
        v
        for v in parts
        if v.get("module") == "header" and v["bind"] == dict(P=w["H"], Q=w["L"], GND="GND")
    ]
    u, r, c = (phy["id"] + tag for tag in ("_U", "_R", "_C"))
    j = head["id"] + "_J"
    nets, bom = (d["schematic"][k] for k in ("nets", "bom"))
    (chip,) = [k for k, v in bom.items() if v == "STM32F103C8T6"]
    iface = read("library/can485/parts.json")
    b = iface["interfaces"]["can"]
    assert bom[u] == b["mpn"] and bom[c] == b["bypass_mpn"] and bom[r] == b["bias_mpn"]
    assert d["package_revisions"][bom[u]] == "D0008A-01"
    for name, term in (("H", 7), ("L", 6)):
        assert sorted(nets[w[name]]) == sorted([f"{u}.{term}", f"{j}.{8 - term}"])
    assert {u + ".3", c + ".1", r + ".1"} <= set(nets["VCC"])
    assert {u + ".2", c + ".2", j + ".3", j + ".4"} <= set(nets["GND"])
    assert {u + ".5", u + ".8"} <= set(d["schematic"]["nc"])
    assert [c + ".1", u + ".3", 4500, 6500] in d["bypass"]
    mcu = read("library/STM32F103C8T6.json")
    gpio = {p["name"]: f"{chip}.{p['number']}" for p in mcu["pins"]}
    port = d["port"]
    bus = port["can"]
    assert bus["verified"] is False and bus["termination"] == "external"
    assert bus["mpn"] == bom[u] and bus["unit"] == "CAN1"
    # RM0008 Table 34. Use the primary-source combinations, independent of the module IR.
    tx, rx = {"CAN_REMAP=00": ("PA12", "PA11"), "CAN_REMAP=10": ("PB9", "PB8")}[
        bus["pins"]["config"]
    ]
    assert (bus["pins"]["tx"], bus["pins"]["rx"]) == (tx, rx)
    for role, pin, name, direction in [
        ("CAN_TX", tx, "TXD", "output"),
        ("CAN_RX", rx, "RXD", "input"),
    ]:
        assert port["roles"][role] == dict(pin=pin, terminal=gpio[pin], net=w[name], role=direction)
    assert sorted(nets[w["TXD"]]) == sorted([gpio[tx], u + ".1", r + ".2"])
    assert sorted(nets[w["RXD"]]) == sorted([gpio[rx], u + ".4"])
    hz = d["electrical"]["i2c"]["pclk1_hz"]
    t = bus["timing"]
    spec = phy.get("params", {}).get("rate_bps", 500000)
    rate = spec["value"] if isinstance(spec, dict) else spec
    div, a, z = [t[k] for k in ("prescaler", "bs1", "bs2")]
    assert 1 <= div <= 1024 and 1 <= a <= 16 and 1 <= z <= 8 and 1 <= t["sjw"] <= min(z, 4)
    assert 10000 <= rate <= b["max_bps"] and rate == t["nominal_bps"]
    assert t["clock_hz"] == hz == rate * div * (1 + a + z)
    assert 0.75 <= t["sample_fraction"] == (1 + a) / (1 + a + z) <= 0.875
    conditions = d["mixed_cases"]
    caps = iface["parts"][bom[u]]["limits"]
    assert caps["i_cc_max_ma"] == b["i_cc_max_ma"] and caps["voltage_v"] == b["voltage_v"]
    assert b["voltage_v"][0] <= bus["supply_v"][0] < bus["supply_v"][1] <= b["voltage_v"][1]
    ctrl = read("library/mixed_spi/parts.json")["interfaces"]["controller"]
    low, high = ctrl["vi_ttl_fraction"]
    lo, hi = bus["supply_v"]
    dv = ctrl["vo_drop_v"]
    levels = [
        lo - dv - caps["v_ih_min_v"],
        caps["v_il_max_v"] - dv,
        lo * caps["voh_min_vcc_fraction"] - high * hi,
        low * lo - caps["vol_max_v"],
    ]
    assert min(levels) > 0 and all(
        isclose(x, y) for x, y in zip(levels, bus["level_margins_v"], strict=True)
    )
    from module_readback import controller_loads

    for case in conditions["cases"]:
        power = case["conditions"]
        loads = controller_loads(d,power)["VCC"]
        (ic,) = [v for v in loads if v["sink"][0] == u + ".3"]
        (pull,) = [v for v in loads if v["sink"][0] == r + ".1"]
        assert ic["sink"] == [u + ".3", u + ".2"] and ic["amps"] == b["i_cc_max_ma"] * 0.001
        assert pull["sink"][0] == r + ".1" and pull["sink"][1].startswith(chip + ".")
        assert pull["sink"][1] in nets["GND"] and 0 < pull["amps"] < 0.001
        assert all(item["source"] == loads[1]["source"] for item in (ic, pull))
        assert all(item["voltage_v"] == loads[1]["voltage_v"] for item in (ic, pull))
        for name, pads, load in ((u, (1, 2, 3, 4, 6, 7), ic), (r, (1, 2), pull)):
            heat = {key: val for key, val in power["watts"].items() if key.startswith(name + ".")}
            assert set(heat) == {f"{name}.{i}" for i in pads}
            assert all(
                isclose(val, load["amps"] * bus["supply_v"][1] / len(pads)) for val in heat.values()
            )
        for expected, actual in zip(bus["loads"], (ic, pull), strict=True):
            assert expected["sink"] == actual["sink"] and expected["amps"] == actual["amps"]
    traces = {r["net"]: r for r in d["routes"]}
    return dict(
        pin_pair=[tx, rx],
        nominal_bps=rate,
        sample_fraction=t["sample_fraction"],
        loads_ma=[v["amps"] * 1000 for v in (ic, pull)],
        trace_um={w[k]: sum(dist(a, z) for a, z, _ in traces[w[k]]["lines"]) for k in ("H", "L")},
        termination="external",
        verified=False,
    )


def inspect(folder, source, brief, *, edited=False):
    from verify_048 import drawing

    live = read(folder / "design.json")
    ports = crosscheck(brief, live)
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    links = compose_review_050.readback(
        source["request"], source["bypass"], live, lib, True, input_count=len(ports)
    )
    cam = cam_022.verify(folder / "cam", live["board"], live["routes"], lib)
    result = dict(ports=ports, geometry=links, drawing=drawing(folder), artwork=cam)
    if any(i.get("module") == "can_phy" for i in brief["instances"]):
        result["can"] = verify_can(brief, live)
    if any("mux" in i for i in brief["instances"]):
        from module_readback import attachment

        result["attachment"] = attachment(brief, live, source)
    else:
        assert "attachment" not in live["port"]
        if any("mpn" in i for i in brief["instances"]):
            from module_readback import passive_network
            result["rail_shunts"] = passive_network(brief, live, source)
            assert result["rail_shunts"]
        else:
            assert "rail_shunts" not in live["port"]
    if "thermal_search" in source or "thermal_sensitivity" in source:
        from module_readback import thermal_readback

        # Parent thermal searches and probe values belong to the parent copper only.
        current = read(folder / "source.json") if edited else source
        result["thermal"] = thermal_readback(brief, live, current, read(folder / "review.json"))
        if edited:
            result["thermal"]["mesh_review"] = "UNKNOWN"
    return result


def audit(folder, report=None):
    import general_fab_061
    import mixed_050

    t = perf_counter()
    src, review, index, live = [
        read(folder / (key + ".json")) for key in ("source", "review", "receipt", "design")
    ]
    brief = index["execution"]["brief"]
    assert brief == read(folder / "request.json")
    assert src["source"]["composition"]["instances"] == brief["instances"]
    if "copper_um" in brief or "copper_um" in src["source"]:
        assert brief["copper_um"] == src["source"]["copper_um"] == live["board"]["copper"]
    if "laminate_entry" in brief or "laminate_entry" in src["source"]:
        assert brief["laminate_entry"] == src["source"]["laminate_entry"] == live["laminate"]["entry"]
    assert src["source"]["common"] == index["execution"]["common"]
    assert index["board"] == review["board"] == live["key"]
    assert live["schematic"] == src["schematic"] and live["routes"] == review["candidate"]["routes"]
    assert all(sha(folder / k) == v for k, v in index["entries"].items())
    modules = index["engine"] == "module_assembly"
    if modules:
        import module_readback
        from verify_048 import drawing

        assert src["source"] == live["source"]
        assert index["execution_digest"] == general_fab_061.geo.canonical(index["execution"])
        lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
        evidence = dict(
            modules=module_readback.inspect(brief, live, index),
            drawing=drawing(folder),
            artwork=cam_022.verify(folder / "cam", live["board"], live["routes"], lib),
        )
        cases = []
    else:
        evidence = inspect(folder, src, brief)
        cases = mixed_050.check(src, review, len(evidence["ports"]))
        if "stack.json" in index["entries"] or "stack_index" in index:
            from module_readback import stack_selection

            evidence["stack"] = stack_selection(read(folder / "stack.json"), index, live, src, review)
    from outline_readback import physical

    evidence.update(physical(folder, live, src, index))
    fab = general_fab_061.audit(folder, require_pressure=True)
    assert fab["identity"]["revision"] == index["revision"]
    status = {
        k: {f: v.get(f) for f in ("status", "failures", "gaps")}
        for k, v in dict(
            fab["checks"], l2=fab["l2"], geometry=fab["geometry_drc"], cam=fab["cam"]
        ).items()
    }
    if report:
        save(report, dict(fabrication=fab, solved=cases, readback=evidence))
    return dict(
        revision=index["revision"],
        board=index["board"],
        **evidence,
        checks=status,
        cases=len(cases),
        rejected=len(fab["rejected"]) if "rejected" in fab else None,
        seconds=perf_counter() - t,
        scope=("Development module readback. Functional, rail load and thermal limits not established."
               if modules else "Development readback only. Power cases checked for consistency, no independent thermal solution."),
        qualified=False,
        measured=False,
    )


def audit_edit(root):
    """Supplement the edit transcript with the independent physical and fabrication gates."""
    import contract_051
    import general_fab_061 as fab

    parent, source, index, _ = fab.geo.package(root / "package")
    folder = root / "edit/cold"
    engine = read(root.parent / "freeze.json")["frozen"]["executable"]
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    lineage = contract_051.replay(root / "edit", index, parent, engine, lib)
    head, current, before_dft, review = [
        read(folder / (key + ".json")) for key in ("receipt", "design", "source", "review")
    ]
    assert head["execution"] == index["execution"]
    assert head["engine"] == index["engine"] == "mixed_capture"
    if (parent.get("port") or {}).get("swd"):
        assert before_dft.get("mux") == source["mux"], "E_SWD_MUX_SOURCE"
    assert head["board"] == current["key"] == review["board"]
    for k in ("board", "key", "routes", "contacts", "fixture"):
        assert current[k] == before_dft[k] == review["candidate"][k]
    for k in ("source", "mixed_cases", "schematic", "bypass", "port", "fixture", "contacts"):
        assert parent[k] == current[k] == before_dft[k]
    for k in ("measured", "production", "qualified"):
        assert all(v[k] is False for v in (review, head, current))
    files = fab.rb.contents(folder / "cam")
    digest = fab.rb.sha(files["manifest.json"])
    assert digest == head["entries"]["cam/manifest.json"] == review["artifact"]["manifest_sha256"]
    evidence = inspect(folder, source, index["execution"]["brief"], edited=True)
    from outline_readback import physical

    evidence.update(physical(folder, current, before_dft, head))
    identity = dict(
        board=current["key"],
        revision=lineage["child"],
        parent=lineage["parent"],
        routes_sha256=fab.geo.canonical(current["routes"]),
        manifest_sha256=digest,
        receipt_sha256=sha(folder / "receipt.json"),
        design_sha256=sha(folder / "design.json"),
    )
    checks = fab.inspect(current, files, before_dft, identity, folder, True, ".", True)
    assert checks["connected"] and all(
        checks[k]["status"] == "PASS" for k in ("cam", "geometry_drc", "l2")
    )
    return dict(lineage=lineage, readback=evidence, fabrication=checks)


def cost(wire, bpe):
    stats = {}
    for k, text in zip(("input", "output"), wire, strict=True):
        stats[k + "_bytes"] = len(text.encode())
        if bpe:
            stats[k + "_tokens"] = len(bpe.encode_ordinary(text))
    return stats


def negatives(exe, base, live):
    rejected = {}
    queries = {
        "bad_unit": lambda b: b["instances"][1]["params"].update(rate_hz=dict(value=3, unit="V")),
        "stale_module": lambda b: b["instances"][0].update(requires="=99.0.0"),
        "extra_wire": lambda b: b["instances"][0]["bind"].update(LED="VCC"),
        "missing_bus": lambda b: b["instances"][1]["bind"].pop("SCLK"),
        "select_short": lambda b: b["instances"][0]["bind"].update(CS=["CS1", "CS1"]),
        "swapped_domain": lambda b: b["instances"][1]["bind"].update(GND="VCC"),
        "coordinates": lambda b: b["instances"][0].update(at=[0, 0]),
        "mixed_intent": lambda b: b.update(text="MCU"),
        "supplies": lambda b: b["instances"][0]["params"].update(supply_v=6),
        "unsupported_stack": lambda b: b.update(layers=3),
        "rate": lambda b: b["instances"][1]["params"].update(rate_hz=1000000),
    }
    tamper = {
        "lock": lambda d: d["source"]["composition"]["ir"]["hierarchy"]["lock"].pop("spi_host"),
        "rewire": lambda d: d["source"]["composition"]["instances"][1]["bind"]["CS"].reverse(),
        "hole": lambda d: d["board"]["through_um"].__setitem__(2, 650),
        "geometry": lambda d: d["board"]["rules"].update(edge_um=300),
        "material": lambda d: d["stock_provenance"].update(sha256="stale"),
        "corner": lambda d: d["mixed_cases"]["cases"].pop(),
        "probe": lambda d: d["fixture"]["drill_pressure"].update(tool_plus_um=0),
        "schedule": lambda d: d["analog"]["spi"]["schedule"].reverse(),
    }
    for key, fn in {**queries, **tamper, "min_drill": None}.items():
        if key in tamper:
            q = dict(op="fabrication_review", design=deepcopy(live))
            fn(q["design"])
        else:
            q = deepcopy(base)
            if fn:
                fn(q["brief"])
            else:
                q["common"]["min_finished_via_mm"] = 0.4
        a = run(q, exe=exe, strict=False)
        assert not a.get("ok") and not a.get("written") and not a.get("artifacts"), (
            key,
            str(a)[:240],
        )
        rejected[key] = a.get("error") or a["failure"]
    return rejected


def can_negatives(exe, original, live):
    rejected = {}
    changes = {
        "missing_ground": lambda x: x[2]["bind"].pop("GND"),
        "alias": lambda x: x[2]["bind"].update(H="CS1"),
        "bus_short": lambda x: x[2]["bind"].update(L="CAN_H"),
        "missing_header": lambda x: x.pop(),
        "crossed_pair": lambda x: x[3]["bind"].update(Q="CAN_H", P="CAN_L"),
        "swapped_rx": lambda x: x[2]["bind"].update(RXD="CTX"),
        "host_rail": lambda x: x[0]["bind"].update(VCC="VREF"),
        "no_timing": lambda x: x[2]["params"].update(rate_bps=333333),
        "invalid_rate": lambda x: x[2]["params"].update(rate_bps=2000000),
    }
    tamper = {
        "bit_clock": lambda d: d["port"]["can"]["timing"].update(prescaler=127),
        "supply_load": lambda d: d["mixed_cases"]["cases"][0]["conditions"]["loads"][
            d["mixed_cases"]["limits"]["host_load_count"] - 2
        ].update(amps=0),
        "phy_role": lambda d: d["port"]["roles"]["CAN_TX"].update(pin="PA11"),
        "nc": lambda d: d["schematic"]["nc"].remove("line_U.5"),
        "termination": lambda d: d["port"]["can"].update(termination="on-board"),
        "footprint": lambda d: d["package_revisions"].pop("TCAN332DR"),
    }
    for k, fn in (changes | tamper).items():
        if k in tamper:
            q = dict(op="fabrication_review", design=deepcopy(live))
            fn(q["design"])
        else:
            q = deepcopy(original)
            fn(q["brief"]["instances"])
        a = run(q, exe=exe, strict=False)
        assert not a.get("ok") and not a.get("written") and not a.get("artifacts"), k
        rejected[k] = a.get("error") or a["failure"]
    return rejected


def edit(exe, q, root, bpe, *, on_net=None, local_parent=None, profile=False):
    start = perf_counter()
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            branch_048.verify(
                branch_048.Client(proc),
                q,
                exe,
                root / "edit",
                on_net=on_net,
                local_parent=local_parent,
                profile=profile,
            )
        finally:
            proc.stdin.close()
    return edit_proof(q, root, bpe, on_net=on_net, start=start)


def edit_proof(q, root, bpe, *, on_net=None, start=None):
    """Bind the transcript to this exact parent, including its copper revision."""
    info = read(root / "edit/summary.json")
    receipt = read(root / "package/receipt.json")
    old = read(root / "edit/before.json")
    assert q == read(root / "input.json") == read(root / "edit/replay.json")["package"]
    assert info["opened"]["revision"] == receipt["revision"], "stale parent revision"
    assert old == read(root / "package/design.json")
    cold = root / "edit/cold"
    head = read(cold / "receipt.json")
    assert head["parent"] == receipt["revision"]
    for key in ("schematic", "mixed_cases", "port", "source", "contacts", "fixture"):
        assert old[key] == read(cold / "design.json")[key]
    verified = audit_edit(root)
    save(root / "edited-independent.json", verified)
    updated = info["updated"]
    if on_net is not None:
        assert on_net in info["changed"]
    return dict(
        edited=head["revision"],
        undo=head["parent"],
        move=head["moves"],
        nets=info["changed"],
        delta=updated["delta"],
        replay_s=info["cold_s"],
        unchanged=info["unaffected"],
        local_us=updated["local_us"],
        replay_cli=cost(info["replay_cli"], bpe),
        mcp=pipe_cost(info["mcp"]),
        seconds=perf_counter() - start if start is not None else None,
        readback=verified["readback"],
        independent_process_recheck={
            k: v["status"] for k, v in verified["fabrication"]["checks"].items()
        },
    )


def transaction(exe, q, folder, bpe, net, *, existing=False, local=False, profile=False):
    frozen = fingerprint(exe)
    assert frozen == read(folder.parent / "freeze.json")["frozen"]
    if existing:
        report = edit_proof(q, folder, bpe, on_net=net)
    else:
        report = edit(
            exe,
            q,
            folder,
            bpe,
            on_net=net,
            local_parent=folder / "package" if local else None,
            profile=profile,
        )
    result = dict(frozen=frozen, on_net=net, edit=report, frozen_after=fingerprint(exe))
    assert result["frozen_after"] == frozen
    save(folder / "transaction.json", result)


def tx_transaction(exe, q, folder, bpe, *, existing=False):
    """Keep the focused interface edit separate from the general branch trials."""
    (tx,) = [p["bind"]["TXD"] for p in q["brief"]["instances"] if p.get("module") == "can_phy"]
    transaction(exe, q, folder, bpe, tx, existing=existing)


def fingerprint(exe):
    return dict(executable=sha(exe), **library_snapshot())


def library_snapshot():
    # Include data-only dependencies as well as the executable.
    library = [(p.as_posix(), sha(p)) for p in sorted(Path("library").rglob("*.json"))]
    return dict(
        library_json=sha256(enc(library)).hexdigest(),
        library_files=len(library),
    )


def measure(exe, q, path, bpe):
    wire = []
    reply, stats = hardware_037.call(exe, q, path, wire=wire)
    stats.update(cost(wire, bpe))
    return reply, stats


def compare_cold(folder):
    cold = read(folder / "cold/receipt.json")
    index = read(folder / "package/receipt.json")
    assert cold["entries"].keys() == index["entries"].keys()
    different = [
        k
        for k, digest in index["entries"].items()
        if not sha(folder / "package" / k) == digest == sha(folder / "cold" / k)
    ]
    same_receipt = sha(folder / "cold/receipt.json") == sha(folder / "package/receipt.json")
    report = dict(entries=len(cold["entries"]), different=different, same_receipt=same_receipt)
    assert not different and same_receipt, report
    return cold, report


def cold_run(exe, q, folder, bpe, revision):
    detailed, stats = measure(exe, dict(q, detail=True), folder / "cold", bpe)
    cold, report = compare_cold(folder)
    assert detailed["revision"] == cold["revision"] == revision
    assert cold == detailed["receipt"]
    assert stats["seconds"] < q["common"]["budget"]["time_s"]
    if "peak_rss_sampled" in stats:
        assert stats["peak_rss_sampled"] < q["common"]["budget"]["rss_mib"] * 2**20
    return dict(detail=stats, cold=report)


def replay_meshes(exe, folder, report, *, pitches=None):
    """Cold native solves of every corner. Independent CAM checks remain separate."""
    from math import isclose

    # An edit gets new solutions. Only the grid spacings transfer from the parent.
    if pitches is not None:
        assert 2 <= len(pitches) == len(set(pitches)) <= 3 and "stack" not in report
        probe = dict(case=None, rows=[dict(pitch_um=h, plane_refinement=2) for h in pitches])
    else:
        probe = report["thermal"]["sensitivity"]
    live = read(folder / "design.json")
    assert report["board"] == live["key"]
    bpe = hardware_037.tokenizer()
    rows = []
    selected_probes = {p["case"]: p for p in probe.get("other_cases", [])}
    if "stack" in report:
        history = read(folder / "stack.json")
        selected_probes = {r["case"]: r for r in history["trials"][history["selected"]]["samples"]}
    for j, case in enumerate(live["mixed_cases"]["cases"]):
        reference = selected_probes.get(j, probe)
        for selected in reference["rows"]:
            pitch = selected["pitch_um"]
            refine = selected["plane_refinement"]
            c = dict(case["conditions"], pitch_um=pitch, plane_refinement=refine)
            q = dict(
                op="rail_audit",
                board=live["board"],
                routes=live["routes"],
                conditions=c,
            )
            start = perf_counter()
            wire = []
            result = run(q, exe=exe, strict=False, wire=wire)
            row = dict(
                index=j,
                channel=case["channel"],
                corner=case["corner"],
                pitch_um=pitch,
                plane_refinement=refine,
                seconds=perf_counter() - start,
                input_sha256=sha256(enc(q)).hexdigest(),
                **cost(wire, bpe),
            )
            if "error" in result:
                row.update(error=result["error"], status="UNKNOWN")
            else:
                assert result["board"] == live["key"] and result["basis"] == c["basis"]
                assert (
                    result["pitch_um"] == pitch and result["plane_refinement"] == refine
                )
                assert not result["mesh_qualified"] and not result["measured"]
                rise = result["max_rise_k"]
                assert isclose(
                    rise, result["hotspot"][2] - c["ambient_c"], abs_tol=1e-10
                )
                valid = result["converged"] and abs(result["balance_w"]) < 1e-7
                if j == reference["case"] and "error" not in selected:
                    # Keep raw deltas from the JSON round trip. A changed cell,
                    # limit decision or residual above 1 microkelvin is unresolved.
                    delta = max(
                        abs(rise - selected["max_rise_k"]),
                        abs(result["hotspot"][2] - selected["hotspot"][2]),
                    )
                    matched = (
                        result["hotspot"][:2] == selected["hotspot"][:2]
                        and result["ok"] == selected["ok"]
                        and delta <= 1e-6
                    )
                    row.update(
                        delta_k=delta,
                        within_1e_minus_9_k=delta <= 1e-9,
                        selected_hotspot=selected["hotspot"],
                        replay_agrees=matched,
                    )
                status = "UNKNOWN"
                if valid and rise > c["max_rise_c"]:
                    status = "FAIL"
                elif valid and result["ok"] and row.get("replay_agrees", True):
                    status = "screened"
                row.update(
                    status=status,
                    max_rise_k=rise,
                    hotspot=result["hotspot"],
                    balance_w=result["balance_w"],
                    converged=result["converged"],
                )
            rows.append(row)
    count = len(probe["rows"]) * len(live["mixed_cases"]["cases"])
    status = "UNKNOWN"
    if any(r["status"] == "FAIL" for r in rows):
        status = "FAIL"
    elif 2 <= len(probe["rows"]) <= 3 and len(rows) == count and all(r["status"] == "screened" for r in rows):
        status = "screened"
    return dict(
        revision=report["revision"],
        board=report["board"],
        executable=sha(exe),
        calls=len(rows),
        tokenizer="o200k_base" if bpe else None,
        rows=rows,
        status=status,
        mesh_qualified=False,
        measured=False,
        scope="Native solver replay across all declared cases and requested pitches. No independent thermal reference.",
    )


def thermal_sensitivity(exe, folder, bpe, *, concentrate=1.0, hottest=False):
    """Move a fraction of each auxiliary load's heat to its positive contact."""
    from math import isclose

    d = read(folder / "design.json")
    receipt = read(folder / "receipt.json")
    review = read(folder / "review.json")
    key = receipt["revision"]
    assert sha(folder / "design.json") == receipt["entries"]["design.json"]
    assert sha(folder / "review.json") == receipt["entries"]["review.json"]
    rows = []
    assert 0 <= concentrate <= 1
    pairs = list(zip(d["mixed_cases"]["cases"], review["power"]["cases"], strict=True))
    if hottest:
        pairs = [max(pairs, key=lambda row: row[1]["rise_k"])]
    for case, solved in pairs:
        cond = deepcopy(case["conditions"])
        heat = cond["watts"]
        total = sum(heat.values())
        for load in d["port"]["can"]["loads"]:
            pad = load["sink"][0]
            name = pad.split(".")[0]
            leads = [p for p in heat if p.startswith(name + ".")]
            assert len(leads) >= 2 and pad in leads
            watts = sum(heat[p] for p in leads)
            if concentrate == 1:
                for p in leads:
                    del heat[p]
                heat[pad] = watts
            else:
                for p in leads:
                    heat[p] *= 1 - concentrate
                heat[pad] += concentrate * watts
            assert isclose(watts, sum(heat.get(p, 0) for p in leads))
        assert isclose(total, sum(heat.values()))
        label = (
            "Concentrated supply-pad stress"
            if not hottest and concentrate == 1
            else f"Supply-pad heat concentration fraction {concentrate}"
        )
        cond["basis"] = (
            f"{label}. Unchanged loads and total module dissipation. No hardware observation."
        )
        query = dict(op="rail_audit", board=d["board"], routes=d["routes"], conditions=cond)
        t = perf_counter()
        wire = []
        x = run(query, exe=exe, wire=wire, strict=False)
        assert "error" not in x and x["converged"] and x["max_rise_k"] > 0, str(x)[:300]
        rows.append(
            dict(
                channel=case["channel"],
                corner=case["corner"],
                concentrate=concentrate,
                distributed_k=solved["rise_k"],
                stress_k=x["max_rise_k"],
                status=x["status"],
                hotspot=x["hotspot"],
                ok=x["ok"],
                limit_k=cond["max_rise_c"],
                watts=total,
                seconds=perf_counter() - t,
                **cost(wire, bpe),
            )
        )
    return dict(
        revision=key,
        board=d["key"],
        engine=sha(exe),
        cases=rows,
        scope="Same routed copper and same rail solver. Concentrated heat is a separate stress case, no independent thermal or junction validation.",
    )


def thermal_bracket(exe, folder, bpe):
    """Bracket one change of status. No assumption of global monotonicity."""
    lo, hi = 0.0, 1.0
    report = thermal_sensitivity(exe, folder, bpe, concentrate=lo, hottest=True)
    rows = report["cases"]
    first = rows[0]
    assert first["ok"] and abs(first["distributed_k"] - first["stress_k"]) < 1e-6
    for i in range(7):
        weight = hi if i == 0 else (lo + hi) / 2
        result = thermal_sensitivity(exe, folder, bpe, concentrate=weight, hottest=True)
        assert result["revision"] == report["revision"] and result["engine"] == report["engine"]
        (row,) = result["cases"]
        assert (row["channel"], row["corner"], row["watts"]) == (
            first["channel"],
            first["corner"],
            first["watts"],
        )
        rows.append(row)
        exceeded = row["stress_k"] > row["limit_k"]
        assert exceeded == (not row["ok"])
        if i == 0:
            assert exceeded, "endpoint does not bracket an over-limit case"
        if exceeded:
            hi = weight
        else:
            lo = weight
    report["bracket"] = [lo, hi]
    return report


def compare_before(exe, q, package, bpe):
    wire = []
    start = perf_counter()
    reply = run(q, package, exe=exe, strict=False, wire=wire)
    result = dict(seconds=perf_counter() - start, **cost(wire, bpe))
    if reply.get("written"):
        assert reply["ok"] and sha(package / "receipt.json") == reply["receipt_sha256"]
        receipt = read(package / "receipt.json")
        assert receipt["revision"] == reply["revision"]
        assert all(sha(package / k) == v for k, v in receipt["entries"].items())
        result.update(
            revision=reply["revision"], receipt=reply["receipt_sha256"], status=reply["status"]
        )
    else:
        assert not package.exists() and not reply.get("ok")
        result["reason"] = reply.get("error") or reply["failure"]
    return result


def diagnosis_session(exe, root, combined, hot):
    """Use the old detail fallback or the same-session diagnostic, then retry once."""
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            c = branch_048.Client(proc)
            blocked = c.call(combined)
            save(root / "blocked.json", blocked)
            assert blocked["open"] and not blocked["ok"] and not blocked["artifacts"]
            step = deepcopy(blocked["next"])
            short = step.get("op") == "project_read"
            if short:
                assert step["diagnostic"] == {"view": "ports"}
                step["diagnostic"]["nets"] = host_ports(combined)["CS"]
                info = c.call(step)
                assert info["diagnostic"]["diagnostic_sha256"] == step["diagnostic_sha256"]
                assert set(info["diagnostic"]["pads_um_layer"]) == set(step["diagnostic"]["nets"])
                assert info["project_status"] == "blocked" and not info["artifacts"]
                save(root / "read.json", step)
            else:
                assert step["retry_patch"] == {"detail": True}
                info = c.call(dict(combined, detail=True))
            save(root / "details.json", info)
            attempt, ranks = select_retry(combined, info)
            save(root / "selection.json", dict(source=sha(root / "details.json"), ranked=ranks))
            save(root / "assigned/input.json", attempt)
            result = c.call(attempt)
            save(root / "retry.json", result)
            assert result["ok"] and result["status"] == "review_only"
            assert result["independent_review"] == "UNKNOWN" and not result["written"]
            metrics = dict(frozen=fingerprint(exe), retry=c.rows.copy())
            save(root / "metrics.json", metrics)
            if short:
                # Success expires the failure. A later refusal must keep this success readable.
                c.call(step, True)
                receipt = result["next"]
                before = c.call(receipt)
                assert before["sha256"] == result["receipt_sha256"]
                thermal = c.call(hot)
                assert not thermal["ok"] and thermal["failure"] == "power_or_thermal"
                save(root / "limited.json", thermal)
                request = thermal["next"]
                power = c.call(request)
                save(root / "power.json", power)
                assert power["diagnostic"]["view"] == "power"
                assert request["diagnostic_sha256"] == power["diagnostic"]["diagnostic_sha256"]
                assert not power["artifacts"] and not power["production"]
                for invalid in [
                    step,
                    dict(request, file="receipt.json"),
                    dict(request, revision=result["revision"]),
                    dict(request, diagnostic={"view": "ports", "nets": ["absent"]}),
                    dict(request, diagnostic={"view": "ports", "nets": ["VCC", "VCC"]}),
                    dict(request, diagnostic={"view": "routes"}),
                    dict(receipt, diagnostic_sha256=request["diagnostic_sha256"]),
                ]:
                    c.call(invalid, True)
                again = c.call(request)
                assert again["diagnostic"] == power["diagnostic"]
                after = c.call(receipt)
                assert (
                    before["content"] == after["content"]
                    and after["revision"] == result["revision"]
                )
                metrics.update(checks=c.rows[3:], retained=result["receipt_sha256"])
                save(root / "metrics.json", metrics)
            return attempt, ranks, result
        finally:
            proc.stdin.close()


def check_views(combined, compact, detail):
    """Independently reconstruct pad positions from the original component library."""
    view = compact["diagnostic"]
    d = detail["design"]
    assert detail["open"] and view["board"] == detail["review"]["board"]
    assert view["unit"] == d["port"]["unit"]
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    cs = host_ports(combined)["CS"]
    board = d["solution"]["board"]
    xy, nets, _ = compose_review_050.poses(board, lib, len(cs))
    assert all(not part.get("bottom") for part in board["parts"])
    assert view["pads_um_layer"] == {
        net: {pin: [list(xy[pin]), 1] for pin, v in nets.items() if v == net} for net in cs
    }
    assert view["roles"] == {k: p for k, p in d["port"]["roles"].items() if p["net"] in cs}
    assert "design" not in compact and "review" not in compact and "attempts" not in compact
    assert select_retry(combined, compact) == select_retry(combined, detail)


def check_hot(compact, detail):
    power = compact["diagnostic"]
    assert power["board"] == detail["review"]["board"]
    rows = power["cases"]
    assert len(rows) == 4 and sum(not row["ok"] for row in rows) == 2
    for row, source, calculated in zip(
        rows,
        detail["design"]["mixed_cases"]["cases"],
        detail["review"]["power"]["cases"],
        strict=True,
    ):
        assert row == dict(
            index=calculated["index"],
            channel=source["channel"],
            ambient_c=source["conditions"]["ambient_c"],
            limit_k=source["conditions"]["max_rise_c"],
            rise_k=calculated["rise_k"],
            hotspot=calculated["solved"]["hotspot"],
            status=calculated["status"],
            ok=calculated["combined"]["ok"],
        )


def experiment(exe, root, before, pool, with_can=False):
    root.mkdir(parents=True, exist_ok=False)
    frozen = fingerprint(exe)
    bpe = hardware_037.tokenizer()
    result = dict(
        frozen=frozen,
        tokenizer=bpe.name if bpe else None,
        runs={},
        baseline=sha(before) if before else None,
        public_grade=None,
    )
    save(root / "freeze.json", result)
    jobs = []
    for name, q in trials(root, with_can):
        assert fingerprint(exe) == frozen
        folder = root / name
        save(folder / "input.json", q)
        entry = result["runs"][name] = {}
        package = folder / "package"
        if before:
            entry["before"] = compare_before(before, q, folder / "control", bpe)
        reply, entry["daily"] = measure(exe, q, package, bpe)
        save(folder / "answer.json", reply)
        print(name, reply.get("status"), reply.get("revision"), flush=True)
        entry["status"] = reply["status"]
        entry["risk"] = reply["risk"]
        daily = entry["daily"]
        limits = q["common"]["budget"]
        assert daily["seconds"] < limits["time_s"]
        if "peak_rss_sampled" in daily:
            assert daily["peak_rss_sampled"] < limits["rss_mib"] * 2**20
        assert reply["independent_review"] == "UNKNOWN"
        assert not any(reply[k] for k in ("measured", "qualified", "production"))
        if not reply["ok"]:
            patch = reply.get("next", {}).get("retry_patch", {"detail": True})
            if (
                "diagnostic" in patch
                and patch["diagnostic"]["view"] == "ports"
                and reply.get("open")
            ):
                patch = dict(diagnostic=dict(view="ports", nets=host_ports(q)["CS"]))
            detail, entry["detail"] = measure(exe, dict(q, **patch), None, bpe)
            assert not detail["ok"] and not package.exists()
            assert detail.get("open") == reply.get("open")
            save(folder / "attempts.json", detail)
            entry.update(open=reply.get("open"), failure=reply["failure"])
            save(root / "summary.json", result)
            continue
        assert reply["written"] and all((package / f).is_file() for f in reply["artifacts"])
        assert sha(package / "receipt.json") == reply["receipt_sha256"]
        proof = audit(package, folder / "independent.json")
        entry["audit"] = proof
        assert all(proof["checks"][k]["status"] == "PASS" for k in ("l2", "geometry", "cam"))
        live = read(package / "design.json")
        src = read(package / "source.json")
        rows = [r for a in src["variants"] for r in a["history"] if r["stage"] == "route"]
        entry["search"] = dict(
            routes=len(rows),
            expanded=sum(r.get("expanded", 0) for r in rows),
            cuts=sum(len(r.get("repair", {}).get("trials", [])) for r in rows),
        )
        base = read(root / "dual/package/design.json")["schematic"]
        current = live["schematic"]
        old, new = Counter(base["bom"].values()), Counter(current["bom"].values())
        nets = set(base["nets"]) | set(current["nets"])
        entry["change"] = dict(
            added=new - old,
            removed=old - new,
            nets=sorted(k for k in nets if base["nets"].get(k) != current["nets"].get(k)),
        )
        if name == "quad":
            assert len(proof["ports"]) == 4 and proof["cases"] == 8
            assert new[live["adc"]] == 2 * old[live["adc"]]
        if name == "rebind":
            assert entry["change"]["added"] and entry["change"]["removed"]
        if name == "dual":
            entry["rejected"] = negatives(exe, q, live)
        if name == "probe":
            assert current == base and live["required_access"] == ["SCLK"]
        assert reply["revision"] == proof["revision"]
        if name in ("can", "combined", "assigned"):
            if name != "can":
                assert len(proof["ports"]) == 4 and proof["cases"] == 8
            assert proof["can"]["nominal_bps"] == 500000 and new["TCAN332DR"] == 1
            if name == "can":
                entry["rejected"] = can_negatives(exe, q, live)
            entry["stress"] = thermal_sensitivity(exe, package, bpe)
        if name in ("dual", "quad", "can"):
            jobs.append((name, "edit", pool.submit(edit, exe, q, folder, bpe)))
        if name in ("combined", "assigned"):
            jobs.append((name, "tx", pool.submit(tx_transaction, exe, q, folder, bpe)))
        jobs.append((name, "cold", pool.submit(cold_run, exe, q, folder, bpe, proof["revision"])))
        assert fingerprint(exe) == frozen
        save(root / "summary.json", result)
    for name, kind, job in jobs:
        report = job.result()
        assert fingerprint(exe) == frozen
        if kind == "edit":
            result["runs"][name]["edit"] = report
        elif kind == "cold":
            result["runs"][name].update(report)
        save(root / "summary.json", result)
    assert fingerprint(exe) == frozen
    result["frozen_after"] = frozen
    runs = result["runs"]
    incomplete = {k for k, v in runs.items() if v["status"] != "review_only"}
    if incomplete == {"combined"} and runs.get("assigned", {}).get("cold"):
        assert runs["combined"]["open"]
        result["retry"] = dict(
            blocked="combined",
            changed="spi_host.bind.CS",
            rebuilt="assigned",
            selection_sha256=sha(root / "assigned/selection.json"),
        )
    save(root / "summary.json", result)
    if incomplete and "retry" not in result:
        raise SystemExit("Incomplete designs retained in summary.json")


def diagnostics(exe, root, before, pool):
    """Targeted replay. Generate the retry before consulting archived evidence."""
    root.mkdir(parents=True, exist_ok=False)
    bpe = hardware_037.tokenizer()
    frozen = fingerprint(exe)
    result = dict(frozen=frozen, tokenizer=bpe.name if bpe else None, public_grade=None)
    save(root / "freeze.json", result)
    cases = dict(requests(True))
    combined = with_bus(cases["quad"])
    hot = deepcopy(cases["can"])
    hot["common"]["max_temperature_rise_c"] = 20
    save(root / "input.json", combined)
    save(root / "limit.json", hot)
    if before:
        old = pool.submit(diagnosis_session, before, root / "previous", combined, hot)
    session = pool.submit(diagnosis_session, exe, root, combined, hot)
    inline = dict(combined, diagnostic=dict(view="ports", nets=host_ports(combined)["CS"]))
    failed, result["inline"] = measure(exe, inline, root / "refused", bpe)
    save(root / "inline.json", failed)
    assert failed["open"] and not failed["ok"] and not (root / "refused").exists()
    assert not failed["artifacts"] and failed["independent_review"] == "UNKNOWN"
    attempt, ranks = select_retry(combined, failed)
    folder = root / "assigned"
    package = folder / "package"
    response, result["daily"] = measure(exe, attempt, package, bpe)
    save(folder / "answer.json", response)
    assert response["ok"] and response["written"]
    assert response["receipt_sha256"] == sha(package / "receipt.json")
    retry, scored, stored = session.result()
    assert stored["receipt_sha256"] == response["receipt_sha256"]
    assert retry == attempt and ranks == scored
    assert read(root / "details.json")["diagnostic"] == failed["diagnostic"]
    assert fingerprint(exe) == frozen
    print("same retry via MCP and CLI", response["revision"], flush=True)
    transaction = pool.submit(tx_transaction, exe, attempt, folder, bpe)
    cold = pool.submit(cold_run, exe, attempt, folder, bpe, response["revision"])
    if before:
        previous, ordering, prior = old.result()
        assert (previous, ordering) == (attempt, ranks)
        assert prior["receipt_sha256"] == stored["receipt_sha256"]
        result["baseline"] = sha(before)
    # Full independent controls are only used after both decisions.
    refs = Path("output/composition-process")
    check_views(combined, read(root / "details.json"), read(refs / "combined/attempts.json"))
    check_hot(read(root / "power.json"), read(refs / "limit20/detail.json"))
    result["audit"] = audit(package, folder / "independent.json")
    assert all(v["status"] == "PASS" for v in result["audit"]["checks"].values())
    assert response["revision"] == result["audit"]["revision"]
    assert response["receipt_sha256"] == sha(refs / "assigned/package/receipt.json")
    save(root / "summary.json", result)
    result.update(cold.result())
    transaction.result()
    edit_receipt = folder / "edit/cold/receipt.json"
    assert sha(edit_receipt) == sha(refs / "assigned/edit/cold/receipt.json")
    result["edited_receipt_sha256"] = sha(edit_receipt)
    limits = combined["common"]["budget"]
    for key in ("inline", "daily", "detail"):
        assert result[key]["seconds"] < limits["time_s"]
        if "peak_rss_sampled" in result[key]:
            assert result[key]["peak_rss_sampled"] < limits["rss_mib"] * 2**20
    result["frozen_after"] = fingerprint(exe)
    assert result["frozen_after"] == frozen
    save(root / "summary.json", result)


def edit_control(exe, root, source, net, *, local, profile=False):
    """Reuse the original transaction, decoder, independent criteria and output format."""
    from shutil import copytree

    folder = root / source.name
    q = read(source / "input.json")
    save(folder / "input.json", q)
    copytree(source / "package", folder / "package")
    transaction(exe, q, folder, hardware_037.tokenizer(), net, local=local, profile=profile)
    assert sha(folder / "edit/cold/receipt.json") == sha(source / "edit/cold/receipt.json")
    return read(folder / "transaction.json")["edit"]


def pipe_cost(rows):
    totals = Counter()
    for row in rows:
        totals.update(
            {k: v for k, v in row.items() if k.endswith(("_bytes", "_tokens")) or k == "ms"}
        )
    return dict(calls=len(rows), **totals)


def daily_move(exe, folder, source, net, *, compact, probe=False):
    """Select a two-binding part in deck order. Consult the archive only after the live edit."""
    q = read(source / "input.json")
    frozen = fingerprint(exe)
    result = dict(frozen=frozen, net=net)
    extra = []

    def exercise(c):
        opened = c.open_detail(q)
        base = opened["revision"]
        select = dict(op="review_read", revision=base, net=net)
        if compact:
            selection = c.call(select)["selection"]
            result["selection"] = selection
            assert selection["next_offset"] is None
            ref = next(p["id"] for p in selection["parts"] if p["bindings"] == 2)
        else:
            receipt = c.get(base, "receipt.json")
            old = c.get(base, "design.json")
            ref = next(
                p["id"]
                for p in old["board"]["parts"]
                if len(p["bind"]) == 2 and net in p["bind"].values()
            )
        step, preview, failed = branch_048.preview_shift(c, base, [ref])
        if failed:
            result["failed"] = failed
        move = dict(op="review_move", step=step)
        revision = preview["revision"]
        commit = preview["next"] if compact else move
        if compact:
            assert commit == dict(move, expected=revision)
        if probe:
            start = len(c.rows)
            for request in (
                dict(select, net=""),
                dict(select, net="nonexistent"),
                dict(select, revision=revision),
                dict(select, offset=selection["count"]),
                dict(select, file="design.json"),
                dict(select, changes_from=base),
                dict(move, expected=None),
                dict(commit, preview=True),
                dict(commit, expected=base),
            ):
                c.call(request, True)
            extra.extend(c.rows[start:])
        unchanged = c.get(base)
        updated = c.call(commit)
        assert updated["committed"] and updated["revision"] == revision == updated["head"] != base
        undo = dict(op="review_undo", revision=revision)
        if compact:
            assert updated["next"] == undo and "impact" not in updated
            if probe:
                start = len(c.rows)
                query = dict(op="review_read", revision=revision, changes_from=base)
                assert c.call(query)["impact"] == preview["impact"]
                c.call(dict(query, changes_from=revision), True)
                c.call(commit, True)
                extra.extend(c.rows[start:])
        else:
            new = c.get(revision, "design.json")
            child = c.get(revision, "receipt.json")
        restored = c.call(undo)
        current = c.get(base)
        assert restored["revision"] == current["revision"] == unchanged["revision"] == base
        if probe:
            start = len(c.rows)
            c.call(query, True)
            c.call(dict(query, revision=base), True)
            c.call(undo, True)
            extra.extend(c.rows[start:])
        assert c.call(dict(op="review_close", revision=base))["status"] == "closed"
        probe_ids = {id(row) for row in extra}
        rows = [r for r in c.rows if id(r) not in probe_ids]
        result.update(
            step=step,
            opened=opened,
            preview=preview,
            updated=updated,
            restored=restored,
            transport=rows,
            mcp=pipe_cost(rows),
            probes=extra,
            probe_cost=pipe_cost(extra),
        )
        save(folder / "daily.json", result)
        parent, cold = source / "package", source / "edit/cold"
        assert read(cold / "receipt.json")["moves"] == [step]
        for directory, answers in [
            (parent, [opened, unchanged, restored, current]),
            (cold, [preview, updated]),
        ]:
            index = read(directory / "receipt.json")
            for answer in answers:
                assert answer["revision"] == index["revision"]
                assert answer["board"] == index["board"]
                assert answer["manifest_sha256"] == index["entries"]["cam/manifest.json"]
                if compact:
                    assert answer["independent_review"] == "UNKNOWN"
                    assert answer["design_sha256"] == sha(directory / "design.json")
                    assert answer["receipt_sha256"] == sha(directory / "receipt.json")
        if not compact:
            assert old == read(parent / "design.json") and receipt == read(parent / "receipt.json")
            assert new == read(cold / "design.json") and child == read(cold / "receipt.json")

    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            exercise(branch_048.Client(proc))
        finally:
            proc.stdin.close()
    result["frozen_after"] = fingerprint(exe)
    assert result["frozen_after"] == frozen
    save(folder / "daily.json", result)
    return result


def impact_heat(source, cases):
    """Derive the branch's mesh summary from the same revision as the nominal review."""
    probe = source.get("thermal_sensitivity")
    if probe is None:
        return {}
    rows = probe["rows"]
    assert rows and probe["mesh_qualified"] is False
    case = probe["case"]
    assert 0 <= case < len(cases) and probe["nominal_k"] == cases[case]["rise_k"]
    summary = dict(
        status=probe["status"],
        limit_k=probe["limit_k"],
        case=case,
        mesh_qualified=False,
        max_rise_k=max((r["max_rise_k"] for r in rows if "max_rise_k" in r), default=None),
    )
    if "other_cases" in probe:
        from module_readback import probe_order

        summary.update(
            sampled_cases=len(probe_order(probe, len(cases))),
            declared_cases=len(cases),
            grids=len(rows),
        )
    return dict(thermal_sensitivity=summary)


def validate_impact(day, folder):
    """Check a live preview against separate raw packages, including routed copper and link bounds."""
    from math import dist, isclose

    parent, child = folder / "package", folder / "edit/cold"
    opened, preview, updated, restored = (
        day[k] for k in ("opened", "preview", "updated", "restored")
    )
    old, a = branch_048.bound_files(opened, parent)
    new, b = branch_048.bound_files(updated, child)
    assert branch_048.bound_files(restored, parent) == (old, a)
    assert branch_048.bound_files(preview, child) == (new, b)
    impact = preview["impact"]
    assert impact["from"] == old["revision"] == new["parent"] and new["moves"] == [day["step"]]
    assert a["schematic"] == b["schematic"] and a["board"]["rules"] == b["board"]["rules"]
    assert a["fixture"] == b["fixture"] and a["contacts"] == b["contacts"]
    assert impact["constraints"]["rules_unchanged"] and impact["constraints"]["fixture_unchanged"]
    assert impact["artifacts"]["logical_schematic_unchanged"]
    assert impact["risks"] == {k: new[k] for k in ("holds", "evidence_gaps")}
    assert impact["artifacts"]["changed"] == sorted(
        k
        for k in old["entries"].keys() | new["entries"].keys()
        if old["entries"].get(k) != new["entries"].get(k)
    )
    board = a["board"]
    rules = board["rules"]
    selection = day["selection"]
    net = day["net"]
    on_net = [p for p in board["parts"] if net in p["bind"].values()]
    assert selection["net"] == net and selection["count"] == len(on_net)
    for part, row in zip(on_net, selection["parts"], strict=True):
        assert row == dict(
            id=part["id"],
            mpn=part["mpn"],
            at_um=part["at"],
            pins=sorted(k for k, v in part["bind"].items() if v == net),
            bindings=len(part["bind"]),
            fixed=part["id"] in rules["fixed"],
        )
    moved = [
        dict(
            id=p["id"],
            mpn=p["mpn"],
            from_um=p["at"],
            to_um=q["at"],
            window_um=rules["window"].get(p["id"]),
        )
        for p, q in zip(board["parts"], b["board"]["parts"], strict=True)
        if p != q
    ]
    assert moved == impact["parts"] and len(moved) == 1
    routes = [{r["net"]: r for r in d["routes"]} for d in (a, b)]
    before, after = routes
    changed = {k for k in before if before[k] != after[k]}
    assert sorted(changed) == sorted(row["net"] for row in impact["nets"] if row["changed"])
    assert preview["delta"] == updated["delta"] and preview["delta"]["changed"] == len(changed)
    assert sorted(row["net"] for row in impact["nets"]) == preview["delta"]["touched"]

    def trace(r):
        return sum(round(dist(p, q)) for p, q, _ in r["lines"])

    for row in impact["nets"]:
        name = row["net"]
        start, end = before[name], after[name]
        assert row["length_delta_um"] == trace(end) - trace(start)
        assert row["default_width_um"] == rules["width_um"].get(name, board["line"])
        assert row["spacing_um"] == rules["clearance"].get(name, board["gap"])
        assert row["added"] - row["segments_replaced"] == len(end["lines"]) - len(start["lines"])
        assert row["moved_vias"] == [
            {"index": i, "from": v["at"], "to": w["at"]}
            for i, (v, w) in enumerate(zip(start["vias"], end["vias"], strict=True))
            if v["at"] != w["at"]
        ]
    links = [
        dict(kind=key, before=x, after=y)
        for key in ("clock", "bypass")
        for x, y in zip(old["links"][key], new["links"][key], strict=True)
        if x != y
    ]
    assert impact["constraints"]["changed_links"] == links
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    for side, path, d, copper in zip(
        ("before", "after"), (parent, child), (a, b), routes, strict=True
    ):
        review = read(path / "review.json")
        cases = review["power"]["cases"]
        assert len(cases) == len(d["mixed_cases"]["cases"]) and cases
        assert all(c["solved"]["board"] == d["key"] and c["solved"]["ok"] for c in cases)
        extra = impact_heat(read(path / "source.json"), cases)
        if extra or "thermal_sensitivity" in opened:
            reports = (opened, restored) if side == "before" else (preview, updated)
            expected = extra.get(
                "thermal_sensitivity", dict(status="UNKNOWN", mesh_qualified=False)
            )
            assert all(r.get("thermal_sensitivity") == expected for r in reports)
        assert impact["screen"][side] == dict(
            **extra,
            artifact=review["artifact"]["status"],
            access=review["access"]["status"],
            power_ok=review["power"]["ok"],
            cases=len(cases),
            max_rise_k=max(c["rise_k"] for c in cases),
            min_thermal_margin_k=min(c["solved"]["thermal_margin_k"] for c in cases),
        )
        if links:
            count = len(crosscheck(read(path / "request.json"), d))
            pos, nets, _ = compose_review_050.poses(d["board"], lib, count)
            for link in links:
                if link["kind"] == "bypass":
                    v = link[side]
                    x, y = v["from"], v["to"]
                    assert isclose(v["center_um"], dist(pos[x], pos[y]))
                    assert v["upper_um"] == compose_review_050.top(copper[nets[x]], pos[x], pos[y])
    assert impact["screen"]["opens"] == len(b["open"]) == 0
    assert impact["screen"]["schematic_held"] == new["projection"]["held"]
    return new["revision"]


def impact_negatives(day, folder):
    """Reject plausible but false summaries without modifying the live or archived packages."""
    paths = [
        ("updated", "receipt_sha256"),
        ("restored", "design_sha256"),
        ("selection", "parts", 0, "pins"),
        ("preview", "impact", "parts", 0, "to_um"),
        ("preview", "impact", "nets", 0, "length_delta_um"),
        ("preview", "impact", "nets", 0, "default_width_um"),
        ("preview", "impact", "screen", "after", "max_rise_k"),
        ("preview", "impact", "risks", "evidence_gaps"),
        ("preview", "impact", "artifacts", "changed"),
    ]
    if "thermal_sensitivity" in day["preview"]["impact"]["screen"]["before"]:
        paths.extend([
            ("preview", "impact", "screen", "before", "thermal_sensitivity", "max_rise_k"),
            ("updated", "thermal_sensitivity", "status"),
        ])
    if day["preview"]["impact"]["constraints"]["changed_links"]:
        paths.append(("preview", "impact", "constraints", "changed_links", 0, "after", "upper_um"))
    rejected = []
    for path in paths:
        changed = deepcopy(day)
        obj = changed
        for k in path[:-1]:
            obj = obj[k]
        key = path[-1]
        value = obj[key]
        if isinstance(value, list):
            value.pop()
        elif isinstance(value, str):
            obj[key] = "0" * len(value)
        else:
            obj[key] += 1
        try:
            validate_impact(changed, folder)
        except AssertionError:
            rejected.append(".".join(map(str, path)))
        else:
            raise AssertionError(path)
    return rejected


def checked_edits(root, packages=None, *, profile=False):
    """Compare full, locally bound and daily sessions on the same revisions."""
    bpe = hardware_037.tokenizer()
    result = dict(
        tokenizer=bpe.name if bpe else None,
        public_grade=None,
        cases={},
    )
    frozen = read(root / "current/freeze.json")["frozen"]
    assert frozen == read(root / "bound/freeze.json")["frozen"]
    result["frozen"] = frozen
    if profile:
        if (root / "scaling.json").exists():
            check_scaling(root, read(root / "scaling.json"))
            result["scaling_sha256"] = sha(root / "scaling.json")
        guards = read(root / "guards.json")
        prior = read("output/composition-impact/compat/sar/summary.json")
        total = prior["preview"]["impact"]["screen"]["after"]["cases"]
        assert (
            guards["frozen"] == frozen
            and guards["receipt_sha256"] == prior["updated"]["receipt_sha256"]
        )
        drift = guards["library_guard"]
        assert drift["original"] == sha("library/hdi/parts23.json") != drift["changed"]
        assert "footprints changed" in drift["rejection"] and drift["restored"] == dict(
            solved=total, reused=0
        )
        assert pipe_cost(guards["transport"]) == guards["mcp"]
        assert guards["checks"] == {
            mode: dict(solved=total, reused=0) for mode in ("replaced", "unguarded", "rejected")
        } | {"matched": dict(solved=0, reused=total)}
        result["guards"] = {
            key: value for key, value in guards.items() if key not in ("transport", "frozen")
        }
    for name in ("dual", "assigned"):
        current = root / "current" / name
        bound = root / "bound" / name
        day = read(current / "daily.json")
        assert day["frozen"] == day["frozen_after"] == frozen
        raw = packages / name if packages else bound
        revision = validate_impact(day, raw)
        assert pipe_cost(day["transport"]) == day["mcp"]
        assert pipe_cost(day["probes"]) == day["probe_cost"]
        record = dict(
            revision=revision,
            net=day["net"],
            daily=day["mcp"],
            probe_cost=day["probe_cost"],
            rejected_summaries=impact_negatives(day, raw),
            parent=day["step"]["from"],
            local_us=day["updated"]["local_us"],
        )
        result["cases"][name] = record
        previous = root / "previous" / name
        if previous.exists():
            baseline = read(previous / "daily.json")
            engine = read(previous.parent / "freeze.json")["frozen"]
            assert engine["library_json"] == frozen["library_json"]
            assert baseline["frozen"] == baseline["frozen_after"] == engine
            assert baseline["step"] == day["step"] and baseline["updated"]["revision"] == revision
            assert pipe_cost(baseline["transport"]) == baseline["mcp"]
            record["previous_daily"] = baseline["mcp"]
            result["previous"] = engine
            if profile:
                assert validate_impact(baseline, raw) == revision
                assert baseline["preview"]["impact"] == day["preview"]["impact"]
                assert len(baseline["transport"]) == len(day["transport"]) == 8
                record["daily_ms"] = {
                    side: {
                        row["status"]: row["elapsed_us"] / 1000
                        for row in (run["opened"], run["preview"], run["updated"])
                    }
                    for side, run in (("before", baseline), ("after", day))
                }
                for a, b in zip(baseline["transport"], day["transport"], strict=True):
                    assert all(a[k] == b[k] for k in ("op", "error", "query_bytes"))
        for key in (
            ("bound", "current", "previous") if name == "assigned" and not profile else ("bound",)
        ):
            folder = root / key / name
            if key == "previous" and not folder.exists():
                continue
            engine = read(folder.parent / "freeze.json")["frozen"]
            assert engine["library_json"] == frozen["library_json"]
            tx = read(folder / "transaction.json")
            assert tx["frozen_after"] == tx["frozen"] == engine
            edit = tx["edit"]
            assert edit["edited"] == revision and edit["move"] == [day["step"]]
            assert edit["delta"] == day["updated"]["delta"]
            info = read(folder / "edit/summary.json")
            assert info["engine"] == engine["executable"]
            assert pipe_cost(info["mcp"]) == edit["mcp"]
            assert info["opened"]["revision"] == day["step"]["from"]
            assert info["preview"]["revision"] == info["updated"]["revision"] == revision
            if profile:
                compare_profile(record, day, info)
            if key != "previous":
                assert info["preview"]["impact"] == day["preview"]["impact"]
            else:
                new_rows = read(current / "edit/summary.json")["mcp"]
                for a, b in zip(info["mcp"], new_rows, strict=True):
                    assert all(a[k] == b[k] for k in ("op", "error", "query_bytes"))
            # The compact archive stores identical peer reports only once per design.
            peer_path = bound / "edited-independent.json"
            if packages and profile:
                # Identical reports are content-checked against the earlier archive.
                peer_path = (
                    Path("output/composition-impact/bound") / name / "edited-independent.json"
                )
            if not packages:
                assert sha(folder / "edited-independent.json") == sha(peer_path)
            peer = read(peer_path)
            fab = peer["fabrication"]
            assert peer["lineage"]["child"] == fab["identity"]["revision"] == revision
            assert fab["identity"]["receipt_sha256"] == day["updated"]["receipt_sha256"]
            gates = {k: v["status"] for k, v in fab["checks"].items()}
            assert all(gates[k] == "PASS" for k in ("M09", "M10", "M11"))
            record[key] = dict(
                mcp=edit["mcp"],
                cold_s=edit["replay_s"],
                cli=edit["replay_cli"],
                total_s=edit["seconds"],
                checks=gates,
                rejected=len(fab["rejected"]),
                peer_sha256=sha(peer_path),
            )
    return result


def compare_profile(record, day, info):
    """Bind timings to the same child as the separate cold CLI and peer review."""
    count = day["preview"]["impact"]["screen"]["after"]["cases"]
    solved = dict(solved=count, reused=0)
    reused = dict(solved=0, reused=count)
    assert day["preview"]["rail_cases"] == solved and day["updated"]["rail_cases"] == reused
    detail = {"phases_us", "rail_us", "rail_workers", "rail_phases_us"}
    assert all(detail.isdisjoint(day[key]) for key in ("preview", "updated"))
    stages = {}
    for key in ("preview", "updated", "fresh_commit"):
        sample = info[key]
        assert sample["committed"] == (key != "preview")
        assert sample["revision"] == day["updated"]["revision"]
        assert sample["receipt_sha256"] == day["updated"]["receipt_sha256"]
        assert sample["delta"] == day["updated"]["delta"]
        assert sample["rail_cases"] == (reused if key == "updated" else solved)
        times = sample["phases_us"]
        assert set(times) == {"source", "local", "contract", "access", "power", "cam", "package"}
        spans = sample["rail_us"]
        assert len(spans) == count and 0 <= min(spans) <= max(spans) <= times["power"]
        workers = sample.get("rail_workers", 1)
        assert sum(spans) <= workers * times["power"]
        assert sum(times.values()) <= sample["elapsed_us"]
        stages[key] = dict(
            elapsed_us=sample["elapsed_us"],
            phases_us=times,
            rail_cases=sample["rail_cases"],
            rail_us=sample["rail_us"],
        )
        # Old serial archives omit both fields. Parallel spans overlap in wall time.
        assert ("rail_workers" in sample) == ("rail_phases_us" in sample)
        if "rail_workers" in sample:
            phases = sample["rail_phases_us"]
            if key == "updated":
                assert workers == 0 and phases == [] and not any(spans)
            else:
                assert 1 <= workers <= min(count, 4)
                parts = {"net_setup", "heat_setup", "electrical", "feedback", "thermal", "update"}
                for us, row in zip(spans, phases, strict=True):
                    assert row["total"] == us >= sum(row[k] for k in parts)
                    assert 0 <= row["electrical_pcg"] <= row["electrical"]
                    assert all(row[k] >= 0 for k in parts)
            stages[key].update(rail_workers=workers, rail_phases_us=phases)
    cold = json.loads(info["replay_cli"][1])
    assert cold["written"] and cold["revision"] == day["updated"]["revision"]
    assert cold["receipt_sha256"] == day["updated"]["receipt_sha256"]
    assert cold["rail_cases"] == solved
    record.update(stages=stages, cold_cases=cold["rail_cases"])


def cold_review(design, cap):
    design["source"]["common"]["budget"]["logical_cpus"] = cap
    return dict(op="fabrication_review", design=design, fixture=design["fixture"], detail=True, repair=False)


def check_scaling(root, report):
    """Bind archived samples to the published design and thermal refusal."""
    archive = Path("output/composition-process")
    source = archive / "assigned/package/design.json"
    d = read(source)
    assert report["design"] == sha(source)
    assert report["public_grade"] is None
    for key in ("current", "previous"):
        assert report["frozen"][key] == read(root / key / "freeze.json")["frozen"]
    rows = report["reviews"]
    assert [(r["engine"], r["logical_cpus"]) for r in rows] == [
        ("current", c) for c in (8, 4, 2, 1)
    ] + [("previous", 8)]
    assert len({(r["output_sha256"], r["output_bytes"]) for r in rows}) == 1
    for r in rows:
        budget = d["source"]["common"]["budget"]
        q = cold_review(d, r["logical_cpus"])
        assert r["input_sha256"] == sha256(enc(q)).hexdigest()
        assert r["cases"] == len(d["mixed_cases"]["cases"])
        assert 0 < r["seconds"] < budget["time_s"]
        if "peak_rss_sampled" in r:
            assert r["peak_rss_sampled"] < budget["rss_mib"] * 2**20
    hot = archive / "limit20"
    q = dict(read(hot / "input.json"), detail=True)
    held = read(hot / "detail.json")
    assert [r["engine"] for r in report["rejected"]] == ["current", "previous"]
    for r in report["rejected"]:
        assert r["input_sha256"] == sha256(enc(q)).hexdigest()
        assert r["failure"] == held["failure"] and r["independent"] == "UNKNOWN"
        assert r["review_sha256"] == sha256(enc(held["review"])).hexdigest()
        assert r["cases"] == rejected_cases(held["review"])
        assert sum(not x["ok"] for x in r["cases"]) == 2


def rejected_cases(review):
    return [
        dict(
            index=x["index"],
            status=x["status"],
            rise_k=x["rise_k"],
            ok=x["combined"]["ok"],
        )
        for x in review["power"]["cases"]
    ]


def rail_scaling(exe, root, before):
    """Isolate one cold fabrication review per budget. No competing sessions."""
    archive = Path("output/composition-process")
    source = archive / "assigned/package/design.json"
    bpe = hardware_037.tokenizer()
    engines = {"current": exe, "previous": before}
    frozen = {k: fingerprint(v) for k, v in engines.items()}
    assert frozen["current"]["library_json"] == frozen["previous"]["library_json"]
    report = dict(
        frozen=frozen,
        tokenizer=bpe.name if bpe else None,
        design=sha(source),
        reviews=[],
        rejected=[],
        public_grade=None,
    )
    d = read(source)
    reference = None
    for label, cap in [("current", c) for c in (8, 4, 2, 1)] + [("previous", 8)]:
        query = cold_review(d, cap)
        wire = []
        reply, stats = hardware_037.call(engines[label], query, None, wire=wire)
        stats.update(cost(wire, bpe))
        assert reply["ok"] and reply["artifact"]["status"] == "ready"
        cases = reply["power"]["cases"]
        assert len(cases) == len(d["mixed_cases"]["cases"])
        assert all(row["index"] == i and row["solved"]["converged"] for i, row in enumerate(cases))
        if reference is None:
            reference = wire[1]
        assert wire[1] == reference
        stats.update(
            engine=label,
            logical_cpus=cap,
            cases=len(cases),
            input_sha256=sha256(wire[0].encode()).hexdigest(),
            output_sha256=sha256(wire[1].encode()).hexdigest(),
        )
        report["reviews"].append(stats)
        print("fabrication_review", label, cap, stats["seconds"], flush=True)
    hot = archive / "limit20"
    q = dict(read(hot / "input.json"), detail=True)
    for label, engine in engines.items():
        reply, stats = measure(engine, q, None, bpe)
        assert not reply["ok"] and not reply["written"] and not reply["artifacts"]
        assert reply["independent_review"] == "UNKNOWN"
        assert reply["failure"] == "power_or_thermal" and reply["holds"] == ["power_or_thermal"]
        assert reply["review"]["artifact"]["status"] == "blocked"
        assert reply["review"] == read(hot / "detail.json")["review"]
        stats.update(
            engine=label,
            failure=reply["failure"],
            independent=reply["independent_review"],
            input_sha256=sha256(enc(q)).hexdigest(),
            review_sha256=sha256(enc(reply["review"])).hexdigest(),
            cases=rejected_cases(reply["review"]),
        )
        report["rejected"].append(stats)
        print("limit20", label, stats["seconds"], flush=True)
    assert frozen == {k: fingerprint(v) for k, v in engines.items()}
    check_scaling(root, report)
    save(root / "scaling.json", report)


def profile_edits(exe, root, before, pool, *, scaling=False):
    """Run the same eight requests serially. Separate the slower acceptance jobs."""
    root.mkdir(parents=True, exist_ok=False)
    archive = Path("output/composition-process")
    targets = {
        "assigned": host_ports(read(archive / "assigned/input.json"))["CAN_TX"],
        "dual": host_ports(read(archive / "dual/input.json"))["VIN"],
    }
    for role, engine in (("previous", before), ("current", exe)):
        if not engine:
            continue
        path = root / role
        save(path / "freeze.json", dict(frozen=fingerprint(engine)))
        for name, net in targets.items():
            daily_move(engine, path / name, archive / name, net, compact=True)
    if scaling:
        rail_scaling(exe, root, before)
    profile_controls(exe, root, pool, targets)
    save(root / "summary.json", checked_edits(root, profile=True))


def profile_controls(exe, root, pool, targets):
    archive = Path("output/composition-process")
    save(root / "bound/freeze.json", dict(frozen=fingerprint(exe)))
    check_preview_guards(exe, root)
    jobs = [
        pool.submit(
            edit_control,
            exe,
            root / "bound",
            archive / name,
            net if name == "assigned" else None,
            local=True,
            profile=True,
        )
        for name, net in targets.items()
    ]
    for job in jobs:
        job.result()
    assert fingerprint(exe) == read(root / "current/freeze.json")["frozen"]


def check_preview_guards(exe, root):
    """Exercise singleton preview lifetime using the earlier SAR move, with no new geometry."""
    import os
    from shutil import copytree

    # Private test copy only. A self-consistent data update between calls must
    # still invalidate a live branch created with the previous process.
    library = copytree("library", root / "test-library")
    env = dict(os.environ, AIEDA_LIBRARY=str(library.resolve()))
    prior = read("output/composition-impact/compat/sar/summary.json")
    move = prior["preview"]["next"]
    count = prior["preview"]["impact"]["screen"]["after"]["cases"]
    step = move["step"]
    request = dict(op="review_move", step=step, preview=True)
    replaced = dict(step, budget=step["budget"] + 1)
    fresh = dict(solved=count, reused=0)
    checks = {}
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env
    ) as proc:
        c = branch_048.Client(proc)
        try:
            base = c.call(
                dict(op="review_open", package=read("examples/acceptance/review-package.json"))
            )
            assert base["revision"] == step["from"]
            for mode in ("replaced", "unguarded", "rejected", "matched"):
                candidate = c.call(request)
                assert candidate["rail_cases"] == fresh and candidate["next"] == move
                if mode == "replaced":
                    other = c.call(dict(request, step=replaced))
                    assert (
                        other["rail_cases"] == fresh and other["revision"] != candidate["revision"]
                    )
                    assert other["design_sha256"] == candidate["design_sha256"]
                if mode == "rejected":
                    c.call(dict(move, expected=base["revision"]), True)
                    assert c.get(base["revision"])["receipt_sha256"] == base["receipt_sha256"]
                    c.call(dict(op="review_undo", revision=base["revision"]), True)
                actual = c.call(dict(op="review_move", step=step) if mode == "unguarded" else move)
                assert actual["committed"] and actual["revision"] == move["expected"]
                assert actual["receipt_sha256"] == prior["updated"]["receipt_sha256"]
                expected = dict(solved=0, reused=count) if mode == "matched" else fresh
                assert actual["rail_cases"] == expected
                checks[mode] = actual["rail_cases"]
                assert c.call(actual["next"])["receipt_sha256"] == base["receipt_sha256"]
            process = c.get(base["revision"], "design.json")["board"]["process"]
            data = library / "hdi/parts23.json"
            digest = data.with_suffix(".sha256")
            original, stamp = data.read_bytes(), digest.read_bytes()
            altered = read(data)
            line = altered[process]["min_line"]
            altered[process]["min_line"] = line + 1
            assert c.call(request)["rail_cases"] == fresh
            try:
                save(data, altered)
                replacement = sha(data)
                digest.write_bytes(replacement.encode("ascii"))
                rejected = c.call(move)
                assert (
                    not rejected["ok"]
                    and not rejected["committed"]
                    and rejected["head"] == base["revision"]
                )
                assert (
                    "footprints changed" in rejected["rejection"] and "rail_cases" not in rejected
                )
            finally:
                data.write_bytes(original)
                digest.write_bytes(stamp)
            assert c.get(base["revision"])["receipt_sha256"] == base["receipt_sha256"]
            recovered = c.call(move)
            assert (
                recovered["rail_cases"] == fresh
                and recovered["receipt_sha256"] == actual["receipt_sha256"]
            )
            assert c.call(recovered["next"])["receipt_sha256"] == base["receipt_sha256"]
            for invalid in (
                dict(request, rail_cases=[]),
                dict(request, profile="yes"),
                dict(request, step=dict(step, batch={})),
            ):
                c.call(invalid, True)
            c.call(dict(op="review_close", revision=base["revision"]))
        finally:
            proc.stdin.close()
    result = dict(
        frozen=fingerprint(exe),
        revision=move["expected"],
        checks=checks,
        library_guard=dict(
            process=process,
            min_line_um=[line, line + 1],
            original=sha(data),
            changed=replacement,
            rejection=rejected["rejection"],
            restored=recovered["rail_cases"],
        ),
        parent=base["revision"],
        receipt_sha256=actual["receipt_sha256"],
        mcp=pipe_cost(c.rows),
        transport=c.rows,
    )
    save(root / "guards.json", result)
    return result


def impact_experiment(exe, root, before, pool):
    """The archive supplies a parent package for digest comparisons, never a target placement."""
    root.mkdir(parents=True, exist_ok=False)
    archive = Path("output/composition-process")
    combined = archive / "assigned"
    (tx,) = [
        i["bind"]["TXD"]
        for i in read(combined / "input.json")["brief"]["instances"]
        if i["module"] == "can_phy"
    ]
    vin = host_ports(read(archive / "dual/input.json"))["VIN"]
    jobs = []
    engines = {"current": exe, "bound": exe}
    if before:
        engines["previous"] = before.resolve()
    for label, engine in engines.items():
        target = root / label
        save(target / "freeze.json", dict(frozen=fingerprint(engine)))
        jobs.append(pool.submit(edit_control, engine, target, combined, tx, local=label == "bound"))
        if label != "bound":
            jobs.append(
                pool.submit(
                    daily_move,
                    engine,
                    target / "assigned",
                    combined,
                    tx,
                    compact=label == "current",
                )
            )
    jobs.append(pool.submit(edit_control, exe, root / "bound", archive / "dual", None, local=True))
    jobs.append(
        pool.submit(
            daily_move, exe, root / "current/dual", archive / "dual", vin, compact=True, probe=True
        )
    )
    for job in jobs:
        job.result()
    for label, engine in engines.items():
        assert fingerprint(engine) == read(root / label / "freeze.json")["frozen"]
    save(root / "summary.json", checked_edits(root))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--audit-edit", type=Path)
    parser.add_argument("--atlas", type=Path, help="local OpenHardwareAtlas checkout for the pinned MCP experiment")
    parser.add_argument("--atlas-input", type=Path, action="append",
                        help="folder with platform.json and selection.json. Repeat to share one verified snapshot")
    parser.add_argument("--atlas-python", type=Path, help="interpreter with Atlas MCP dependencies")
    parser.add_argument("--two-layer", action="store_true", help="run the two-layer development matrix with --modules")
    parser.add_argument("--modules", action="store_true", help="exercise scalar leaves and edits, or use --with-can for ADC and two interfaces")
    parser.add_argument(
        "--with-can",
        action="store_true",
        help="exercise CAN with two and four inputs, or attach CAN to the RS-485 board with --modules",
    )
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help="compare failure projections and retry the four-channel interface",
    )
    parser.add_argument(
        "--edit-impact",
        action="store_true",
        help="compare live edits, cold packages and independent acceptance costs",
    )
    parser.add_argument(
        "--profile",
        action="store_true",
        help="measure guarded and fresh commits with --edit-impact",
    )
    parser.add_argument(
        "--scaling",
        action="store_true",
        help="also compare the same cold fabrication review over CPU budgets and a thermal refusal",
    )
    args = parser.parse_args()
    if args.scaling and not (args.profile and args.before):
        parser.error("--scaling requires --profile and --before")
    if args.profile and not args.edit_impact:
        parser.error("--profile requires --edit-impact")
    if args.edit_impact and (args.with_can or args.diagnostics):
        parser.error("select one experiment")
    if not __debug__:
        parser.error("requires enabled assertions")
    if args.atlas:
        if not args.exe or not args.out or any((args.before, args.audit, args.audit_edit, args.modules,
                                                args.two_layer, args.diagnostics, args.edit_impact, args.with_can)):
            parser.error("--atlas requires --exe and a new --out directory")
        import atlas_review

        return atlas_review.experiment(
            sys.modules[__name__], args.exe.resolve(), args.out, args.atlas,
            args.atlas_input or [Path("examples/composition/atlas")],
            args.atlas_python.resolve() if args.atlas_python else None,
        )
    if args.atlas_input or args.atlas_python:
        parser.error("use --atlas for Atlas inputs")
    if args.two_layer and (not args.modules or args.with_can):
        parser.error("--two-layer requires --modules without --with-can")
    if args.modules:
        import module_trials

        if args.two_layer and args.audit:
            print(json.dumps(module_trials.two_face_check(args.audit, sys.modules[__name__])))
            return
        if not args.exe or not args.out or any((args.edit_impact, args.diagnostics, args.audit, args.audit_edit)):
            parser.error("--modules requires --exe and a new --out directory")
        if args.two_layer:
            return module_trials.two_face_study(args.exe.resolve(), args.out, args.before, sys.modules[__name__])
        module_trials.experiment(args.exe.resolve(), args.out, args.before, sys.modules[__name__], args.with_can)
    elif args.audit_edit:
        inspect_edit = audit_edit
        if (args.audit_edit / "edit/session.json").exists():
            from module_trials import audit_edit as inspect_edit
        print(json.dumps(inspect_edit(args.audit_edit), ensure_ascii=False))
    elif args.audit:
        report = audit(args.audit)
        if args.exe and "sensitivity" in report.get("thermal", {}):
            report["mesh_replay"] = replay_meshes(args.exe.resolve(), args.audit, report)
            if "stack" in report:
                history = read(args.audit / "stack.json")
                if history["request"].get("stress_cases"):
                    from module_heat import replay

                    report["stress_replay"] = replay(
                        args.exe.resolve(), args.audit, history, history["selected"], sys.modules[__name__]
                    )
                if history["request"].get("contact_grids_um"):
                    from module_heat import replay_contacts

                    report["contact_replay"] = replay_contacts(
                        args.exe.resolve(), args.audit, history, history["selected"], sys.modules[__name__]
                    )
        print(json.dumps(report, ensure_ascii=False))
    elif args.exe and args.out:
        # Parallel sessions write disjoint files. Each MCP client has its own process.
        with ThreadPoolExecutor(max_workers=3) as pool:
            if args.profile:
                profile_edits(args.exe.resolve(), args.out, args.before, pool, scaling=args.scaling)
            elif args.edit_impact:
                impact_experiment(args.exe.resolve(), args.out, args.before, pool)
            elif args.diagnostics:
                diagnostics(args.exe.resolve(), args.out, args.before, pool)
            else:
                experiment(args.exe.resolve(), args.out, args.before, pool, args.with_can)
    else:
        parser.error("supply --audit or --exe and --out")


if __name__ == "__main__":
    main()
