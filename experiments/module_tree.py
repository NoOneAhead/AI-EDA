"""Reconstruct the local hierarchy from requests and library files, before comparing IR."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from carrier_physical_061 import canonical
from common_024 import read


def version(text):
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", text)
    return tuple(int(v) for v in text.split("."))


def compatible(text, requirement):
    base = version(requirement.removeprefix("^").removeprefix("="))
    actual = version(text)
    if not requirement.startswith("^"):
        return actual == base
    prefix = 1 if base[0] else 2 if base[1] else 3
    return actual >= base and actual[:prefix] == base[:prefix]


def library(name, requirement):
    assert re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", name)
    root = Path("library/modules") / name
    candidates = [p for p in root.glob("*.json") if compatible(p.stem, requirement)]
    assert candidates, (name, requirement)
    path = max(candidates, key=lambda f: version(f.stem))
    value = read(path)
    assert value["id"] == name and value["version"] == path.stem
    return value


def literal(value, env):
    """The physical library uses bounded scalars, indices and parameter references."""
    if not isinstance(value, str):
        if isinstance(value, dict) and "op" in value:
            assert value["op"] == "eq"
            return literal(value["a"], env) == literal(value["b"], env)
        return value
    if value.startswith("$"):
        return env[value[1:]]

    def replacement(match):
        scalar = env[match.group(1)]
        return (
            scalar if isinstance(scalar, str) else json.dumps(scalar, allow_nan=False)
        )

    return re.sub(r"\{([a-zA-Z0-9_]+)\}", replacement, value)


def parameters(module, given, ordinal):
    specs = module.get("params", {})
    assert given.keys() <= specs.keys() and "i" not in specs
    values = {"i": ordinal}
    for k, rule in specs.items():
        default = rule["default"]
        val = given.get(k, default)
        if isinstance(val, dict):
            assert val["unit"] == rule["unit"]
            val = val["value"]
        if type(default) in (float, int):
            assert type(val) in (float, int) and rule.get(
                "min", val
            ) <= val <= rule.get("max", val)
        else:
            assert type(val) is type(default)
        if "choices" in rule:
            assert val in rule["choices"]
        values[k] = val
    return values


def leaves(brief, ir, attached, tests, catalog_part):
    rows = brief["instances"]
    assert len(rows) == len({x["id"] for x in rows})
    root = dict(id="project_root", version="1.0.0", ports={}, instances=[], parts=[])
    exposed = set()
    definitions = {"project_root": root}
    extensions = {}
    labels = {}
    for item in rows:
        if "mpn" in item:
            part = catalog_part(item)
            root["parts"].append(part)
            exposed.update(set(part["pins"]) - {"-"})
            labels[part["ref"]] = item
            continue
        child = dict(deepcopy(item), prefix=item["id"] + "_")
        child.pop("mux", None)
        root["instances"].append(child)
        name = item["module"]
        assert name != "project_root"
        module = library(name, item["requires"])
        rules = module.get("constraints", {})
        if attached:
            for k, v in rules.get("host_ports", {}).items():
                assert extensions.setdefault(k, v) == v
            if "vector" in rules:
                v = rules["vector"]
                signals = child["bind"].pop(v["name"])
                assert v["min"] <= len(signals) <= v["max"]
                for n, net in enumerate(signals, 1):
                    pin = f"{v['name']}{n}"
                    assert pin not in child["bind"] and pin not in module["ports"]
                    child["bind"][pin] = net
                    module["ports"][pin] = v["role"]
        exposed.update(child["bind"].values())
        assert definitions.setdefault(name, module) == module
    root["globals"] = sorted(exposed)
    for module in definitions.values():
        if module.get("constraints", {}).get("provider") == "mcu_design":
            assert module["ports"].keys().isdisjoint(extensions)
            module["ports"].update(extensions)

    hierarchy = ir["hierarchy"]
    seen, used = set(), set()
    holes = []

    def visit(item, name, scope, owner, prefix, nets, args, index, ancestors):
        assert name not in ancestors and len(ancestors) < 40
        assert len(seen) < 16384 and scope not in seen
        seen.add(scope)
        module = definitions[name]
        used.add(name)
        assert hierarchy["lock"][name] == dict(
            digest=canonical(module),
            version=module["version"],
            deprecated=bool(module.get("deprecated")),
        )
        assert nets.keys() == module["ports"].keys()
        env = parameters(module, args, index)
        for hole in module.get("holes", []):
            assert not attached and set(hole) == {"at", "diameter", "guard"}
            holes.append(dict(id=f"H{len(holes)}", type="NPTH",
                              at=[literal(v, env) for v in hole["at"]],
                              diameter=hole["diameter"], guard=hole["guard"]))
        if name == "project_root":
            nets.update({k: k for k in root["globals"]})
        else:
            assert "globals" not in module
        for bus in module.get("buses", []):
            count = literal(bus["count"], env)
            assert type(count) is int and 0 < count <= 4096
            for n in range(count):
                pin = f"{bus['name']}{n}"
                assert pin not in nets
                nets[pin] = prefix + pin
        for k in module.get("local", []):
            assert k not in nets
            nets[k] = "L" + sha256(f"{scope}/{k}".encode()).hexdigest()[:20]
        assert hierarchy["instances"][scope] == dict(
            module=name,
            version=module["version"],
            parameters=env,
            nets=nets,
            region=None,
            **{
                k: module.get(k)
                for k in ("name", "scope", "firmware", "test", "constraints", "power_w")
            },
        ), scope
        tests.update(nets[literal(k, env)] for k in module.get("test", []))
        if module.get("constraints", {}).get("provider"):
            assert attached and not module["parts"]
        for part in module["parts"]:
            leaf = dict(part)
            for key in ("ref", "id", "zone"):
                if key in leaf:
                    leaf[key] = literal(leaf[key], env)
            leaf["pins"] = [literal(v, env) for v in leaf["pins"]]
            request = labels[part["ref"]] if name == "project_root" else item
            yield request, prefix, scope, owner, nets, env, leaf
        for child in module.get("instances", []):
            live = literal(child.get("when", True), env)
            assert isinstance(live, bool)
            if not live:
                continue
            target = child["module"]
            if target not in definitions:
                definitions[target] = library(target, child["requires"])
            assert compatible(definitions[target]["version"], child["requires"])
            count = literal(child.get("count", 1), env)
            assert type(count) is int and 0 < count <= 4096 and "box" not in child
            for n in range(count):
                sub = dict(env, i=n if "count" in child else index)
                path = f"{scope}/{child['id']}[{n}]"
                stem = (
                    prefix + literal(child["prefix"], sub)
                    if "prefix" in child
                    else "I" + sha256(path.encode()).hexdigest()[:10] + "_"
                )
                group = literal(child.get("owner", path), sub)
                ports = {k: nets[literal(v, sub)] for k, v in child["bind"].items()}
                settings = {
                    k: literal(v, sub) for k, v in child.get("params", {}).items()
                }
                req = item if item else next(r for r in rows if r["id"] == child["id"])
                yield from visit(
                    req,
                    target,
                    path,
                    group,
                    stem,
                    ports,
                    settings,
                    sub["i"],
                    ancestors | {name},
                )

    yield from visit(None, "project_root", "root", "root", "", {}, {}, 0, set())
    assert holes == ir.get("holes", [])
    assert set(hierarchy["lock"]) == used and set(hierarchy["instances"]) == seen
