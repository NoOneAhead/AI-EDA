"""Independent expansion of pinned, scalar module leaves against actual pads and CAM."""

from collections import defaultdict
from hashlib import sha256
from math import dist, isclose
from pathlib import Path
import re

import compose_review_050 as paths
from common_024 import read, sha
from carrier_physical_061 import canonical
import readback_034 as rb


def device(name):
    assert re.fullmatch(r"[A-Za-z0-9_-]+", name)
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
            return card, sha(path)
    raise AssertionError(name)


def declarations(brief, live):
    """Reconstruct each pad from local module data, without using the router's netlist."""
    spec, board = live["source"], live["board"]
    assert spec["op"] == "module_assembly"
    assert (
        spec["size_um"] == board["size"] == [round(x * 1000) for x in brief["size_mm"]]
    )
    assert len(board["copper"]) == spec["layers"] == brief["layers"]
    ir = spec["composition"]["ir"]
    assert spec["composition"]["instances"] == brief["instances"]
    nets = defaultdict(list)
    tests, nc, roles, anchors = set(), [], [], []
    cards, bom, positions, kinds = {}, {}, {}, {}
    actual = {p["id"]: p for p in board["parts"]}
    assert len(actual) == len(board["parts"])
    owners = {}
    for item in brief["instances"]:
        name, label = item["module"], item["id"]
        assert re.fullmatch(r"[A-Za-z0-9_]+", name)
        assert re.fullmatch(r"=\d+\.\d+\.\d+", item["requires"])
        version = item["requires"][1:]
        module = read(Path("library/modules") / name / (version + ".json"))
        assert (
            module["id"] == name
            and module["version"] == version
            and not module.get("instances")
        )
        lock = ir["hierarchy"]["lock"][name]
        assert lock["digest"] == canonical(module) and lock["version"] == version
        prefix, scope = label + "_", f"root/{label}[0]"
        wires = dict(item["bind"])
        assert wires.keys() == module["ports"].keys()
        for key in module.get("local", []):
            wires[key] = "L" + sha256(f"{scope}/{key}".encode()).hexdigest()[:20]
        tests.update(wires[t] for t in module.get("test", []))
        params = {k: v["default"] for k, v in module.get("params", {}).items()}
        assert item.get("params", {}).keys() <= params.keys()
        params.update(item.get("params", {}))
        for k, v in params.items():
            assert v in module["params"][k]["choices"]
        inst = ir["hierarchy"]["instances"][scope]
        assert inst["nets"] == wires and inst["parameters"] == dict(params, i=0)
        for leaf in module["parts"]:
            ref = prefix + leaf["ref"]
            assert ref not in bom
            owners[ref] = scope
            mpn = leaf["mpn"]
            if mpn.startswith("$"):
                mpn = params[mpn[1:]]
            part, digest = device(mpn)
            cards[ref], bom[ref] = part, mpn
            placed = actual[ref]
            assert placed["mpn"] == mpn and not placed["bottom"]
            geometry = placed["package"]["sites"]
            row = ir["bom"][ref]
            assert row["mpn"] == mpn and row["sha256"] == digest
            binding, logical = {}, {}
            for i, (wire, pin, site) in enumerate(
                zip(leaf["pins"], part["pins"], geometry, strict=True), 1
            ):
                key = f"{ref}.{i}"
                assert pin["number"] == i and site[:2] == [str(i), pin["name"]]
                net = "-" if wire == "-" else wires[wire]
                logical[pin["name"]] = dict(net=net, pad=i)
                positions[key] = rb.pose((*placed["at"], 1, placed["rot"]), *site[3])[0]
                role = pin["role"]
                if str(i) in leaf.get("roles", {}):
                    role = leaf["roles"][str(i)]
                    roles.append([key, role])
                kinds[key] = role
                if net == "-":
                    nc.append(key)
                    assert site[2] == "unused"
                else:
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
            assert logical == row["pins"] and binding == placed["bind"]
            if "bypass" in leaf:
                anchors.append([ref + ".1", prefix + leaf["bypass"]])
    assert actual.keys() == bom.keys() == ir["bom"].keys() and ir["owner"] == owners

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
    assert tests == set(ir["test"]) == set(live.get("required_access", []))
    schematic = dict(
        bom=bom, nets={k: sorted(v) for k, v in nets.items()}, nc=sorted(nc)
    )
    assert live["schematic"] == schematic
    return cards, positions, kinds, anchors, schematic


def inspect(brief, live, receipt):
    cards, positions, roles, anchors, logical = declarations(brief, live)
    assignments = rb.assign(logical)
    supplies = {}
    for pin, role in roles.items():
        v = re.fullmatch(r"source\((\d+(?:\.\d+)?)V\)", role)
        if v:
            net = assignments[pin]
            assert net not in supplies and net != "GND"
            supplies[net] = round(float(v[1]) * 1000)
    required = {pin for pin, role in roles.items() if role == "power_in"}
    for pin, role in roles.items():
        if role == "output":
            assert assignments[pin] not in {"GND", *supplies}
        if role == "ground_in":
            assert assignments[pin] == "GND"
    links, paths_um = [], {}
    for cap, named in anchors:
        owner, signal = named.split(".")
        device = cards[owner]
        pads = {t["name"]: str(t["number"]) for t in device["pins"]}
        pin = owner + "." + pads[signal]
        required.remove(pin)
        (rule,) = [v for v in device["constraints"]["bypass"] if v["pin"] == signal]
        ref = cap.split(".")[0]
        assert cards[ref]["parameters"]["value"] == rule["value"]
        assert (
            assignments[ref + ".2"]
            == assignments[owner + "." + pads[rule["return"]]]
            == "GND"
        )
        net = assignments[pin]
        lo, hi = device["supply_mv"]
        assert net == assignments[cap] and lo <= supplies[net] <= hi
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
    assert not required and links == live.get("bypass", [])
    assert [row[:3] for row in links] == live["board"]["rules"].get("near", [])
    return dict(
        bom=logical["bom"],
        nets=len(logical["nets"]),
        pins=len(assignments),
        nc=logical["nc"],
        supplies_mv=supplies,
        bypass_upper_um=paths_um,
        probes=sorted(v["net"] for v in live["contacts"]),
    )
