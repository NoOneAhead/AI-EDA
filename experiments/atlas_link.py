"""Project selected, paired Atlas evidence into the existing hardware_project request.

Run from AI-EDA. The optional live reader uses a local, read-only stdio MCP session.
No PCB file, executable, command, coordinate or library path comes from a search result.
"""

import asyncio
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import re
import sys
from time import perf_counter

from common_024 import enc, save
from module_readback import device
from module_tree import library
from readback_034 import reference


class Refused(ValueError):
    """Evidence is insufficient for the selected projection."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def one(values, why):
    choices = list(values)
    require(len(choices) == 1, why)
    return choices[0]


def validate(choice, card):
    source, part = card["source"], card["part"]
    require(part.get("mpn") == choice["mpn"], "explicit MPN mismatch")
    require(part.get("footprint") == choice["footprint"], "footprint mismatch")
    require(
        part["ref"] == choice["ref"] and source["id"] == choice["id"], "wrong anchor"
    )
    require(not part.get("holds"), "component on hold")
    require(
        source["sheet"] and source["revision"] == choice["revision"], "wrong revision"
    )
    for name, key in [("board", "id"), ("schematic", "sheet")]:
        f = source[name]
        require(
            f["checked"]
            and f["id"] == source[key]
            and f["revision"] == source["revision"]
            and f["repo"] == source["repo"]
            and re.fullmatch("[0-9a-f]{64}", f["sha256"]),
            "source not pinned",
        )
    for kind, seal in choice.get("files_sha256", {}).items():
        if kind == "project":
            project = card.get("geometry", {}).get("project", {})
            require(project.get("state") == "read", "missing source rules")
            data = project
        else:
            data = source[kind]
        require(data["sha256"] == seal, "source digest changed")
    require(set(card["ports"]) == set(choice["pins"]), "pin selection changed")
    require(
        all(p["witness"] == "same_group" and p["net"] for p in card["ports"].values()),
        "unresolved or different pin partition",
    )
    mapping = choice["bind"]
    require(
        {p["net"] for p in card["ports"].values()} == set(mapping)
        and len(set(mapping.values())) == len(mapping),
        "split or shorted net mapping",
    )
    return {pad: mapping[p["net"]] for pad, p in card["ports"].items()}


def screen(choice, observed, common):
    """Filter examples by observed source process, never transfer it as target DRC."""
    layers = choice.get("observed_layers")
    if layers:
        require(observed.get("layers") in layers, "source layer preference")
    low = common["minimum_trace_gap_mm"][0]
    interval = observed.get("trace_mm")
    require(
        interval and low <= interval[0] <= interval[1], "unconfirmed source trace floor"
    )


async def fetch(root, spec, out, bpe, common, python=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import composition

    current = spec["snapshot"]
    params = StdioServerParameters(
        command=str(python or sys.executable),
        cwd=str(root.resolve()),
        args=["-B", "-X", "utf8", "-m", "atlas", "mcp", "--snapshot", current["file"]],
    )
    records = []
    cards = {}
    started = perf_counter()
    async with (
        stdio_client(params) as (incoming, outgoing),
        ClientSession(incoming, outgoing) as session,
    ):
        await session.initialize()
        startup = perf_counter() - started

        async def call(label, group, name, **args):
            req = dict(name=name, arguments=args)
            t = perf_counter()
            r = await session.call_tool(name, args)
            seconds = perf_counter() - t
            if r.is_error:
                raise Refused(str(r.content)[:350])
            doc = r.structured_content
            require(isinstance(doc, dict), "missing typed response")
            stats = composition.cost([enc(v).decode() for v in (req, doc)], bpe)
            stats.update(
                seconds=seconds,
                sdk_result_bytes=len(
                    r.model_dump_json(by_alias=True, exclude_none=True).encode()
                ),
            )
            records.append(dict(label=label, group=group, **stats))
            save(out / (label + ".json"), dict(request=req, result=doc))
            return doc

        info = await call("catalog", "evidence", "catalog_summary")
        require(info["index"] == current, "snapshot changed")
        for alias, choice in spec["sources"].items():
            if "follow" in choice:
                parent = cards[choice["follow"]]
                require(parent["source"]["id"] == choice["id"], "cross-project follow")
                card = await call(
                    alias,
                    "evidence",
                    "circuit_context",
                    id=choice["id"],
                    ref=choice["ref"],
                    view="module",
                    pins=choice["pins"],
                    max_peers=12,
                    review=True,
                )
                validate(choice, card)
                first = spec["sources"][choice["follow"]]["bind"]
                shared = first.keys() & choice["bind"].keys()
                require(
                    shared
                    and all(first[k] == choice["bind"][k] for k in shared)
                    and parent["source"]["sheet"] == card["source"]["sheet"],
                    "endpoint differs from parent",
                )
                cards[alias] = card
                continue
            hits = await call(
                alias + "_candidates",
                "selection",
                "find_components",
                part=choice["mpn"],
                field="mpn",
                exact=True,
                view="modules",
                pins=choice["pins"],
                offset=choice.get("offset", 0),
                **spec["filters"],
            )
            decisions = []
            for hit in hits["items"]:
                holds = list(hit.get("holds", []))
                try:
                    screen(choice, hit, common)
                except Refused as err:
                    holds.append(str(err))
                if hit.get("footprint") != choice["footprint"]:
                    holds.append("footprint")
                decisions.append(dict(id=hit["id"], ref=hit["ref"], holds=holds))
            save(out / (alias + "_screen.json"), decisions)
            match = one(
                (
                    hit
                    for hit, row in zip(hits["items"], decisions, strict=True)
                    if not row["holds"]
                    and hit["id"] == choice["id"]
                    and hit["ref"] == choice["ref"]
                ),
                "selection outside search page",
            )
            require(not match.get("holds"), "search position on hold")
            card = await call(
                alias,
                "evidence",
                "circuit_context",
                id=match["id"],
                index=match["index"],
                view="module",
                pins=choice["pins"],
                max_peers=12,
                review=True,
            )
            require(
                match["pins"] == {k: v["net"] for k, v in card["ports"].items()}
                and match.get("trace_mm") == card["observed"].get("trace_mm")
                and match["layers"] == card["observed"].get("layers")
                and match["footprint"] == card["part"]["footprint"],
                "search and detail disagree",
            )
            validate(choice, card)
            cards[alias] = card
        test = spec["reject"]
        cards["negative"] = await call(
            "negative",
            "control",
            "circuit_context",
            id=test["id"],
            ref=test["ref"],
            view="module",
            review=True,
        )
    save(
        out / "cost.json",
        dict(
            startup_s=startup,
            calls=records,
            scope="Canonical tool name + arguments and structured content. SDK serialization reported separately.",
        ),
    )
    return cards


def collect(root, spec, out, bpe, common, python=None):
    require(__debug__, "run with assertions enabled")
    return asyncio.run(fetch(root, spec, out, bpe, common, python))


def nominal(card, unit):
    # Only sealed local, explicitly valued, non-polar chip records are eligible.
    prefix = {"ohm": "R", "farad": "C"}[unit]
    require(
        re.fullmatch(prefix + r"[0-9]+", card["package"])
        and [p["role"] for p in card["pins"]] == ["passive", "passive"],
        "not a two-terminal chip",
    )
    m = re.fullmatch(
        r"([0-9]+(?:\.[0-9]+)?)([kMupn]?)(F?)", card["parameters"]["value"]
    )
    require(m and (m[3] == "F") == (unit == "farad"), "unhandled library unit")
    return Decimal(m[1]).scaleb(
        {"": 0, "k": 3, "M": 6, "u": -6, "n": -9, "p": -12}[m[2]]
    )


def branch(spec, source, card, ref):
    b = one(
        (x for x in card["branches"] if x["ref"] == ref),
        "missing or ambiguous direct branch",
    )
    require(
        not b.get("holds")
        and b["witness"] == "same_group"
        and set(b["pads"]) == {"1", "2"},
        "unsupported branch evidence",
    )
    unit = one((u for u in ("ohm", "farad") if u in b), "ambiguous nominal")
    mpn = spec["catalog"].get(unit, {}).get(b[unit])
    require(mpn, "no approved local equivalent")
    record, _ = device(mpn)
    require(
        nominal(record, unit) == Decimal(b[unit]), "nominal differs from sealed part"
    )
    end = b["pads"]
    require(
        set(end.values()) <= source["bind"].keys() and len(set(end.values())) == 2,
        "branch leaves selected nets",
    )
    return mpn, {k: source["bind"][v] for k, v in end.items()}


def mux_group(choice, mpn, pads):
    table = reference(Path("library/mux") / (mpn + ".json"))
    pin_names = {str(p["number"]): p["name"] for p in device(mpn)[0]["pins"]}
    selected = [
        one((pad for pad, net in pads.items() if net == n), "ambiguous mux pin")
        for n in choice["nets"]
    ]
    kind = choice["kind"]
    entry = one(
        (
            g
            for g in table["groups"][kind]
            if g["pins"] == [pin_names[p] for p in selected]
        ),
        "no matching local mux configuration",
    )
    require(
        len(choice["ports"]) == len(set(choice["ports"])) == len(selected),
        "mux port count",
    )
    group = dict(
        kind=kind,
        unit=entry["unit"],
        bind=dict(zip(choice["ports"], choice["nets"], strict=True)),
    )
    if "role" in choice:
        group["role"] = choice["role"]
    else:
        group["config"] = entry["config"]
    return group, {p: pads[p] for p in selected}


def project(platform, spec, cards, case):
    """Make a standard hardware_project. All non-selected circuitry stays local."""
    require(
        __debug__ and platform["op"] == "hardware_project", "hardware_project required"
    )
    req = deepcopy(platform)
    req["brief"].update(deepcopy(spec.get("bases", {}).get(case, {})))
    instances = req["brief"]["instances"]
    projection = []
    used = set()
    prefix = defaultdict(list)
    for key in spec["cases"][case]:
        choice = spec["choices"][key]
        alias = choice["source"]
        source = spec["sources"][alias]
        card = cards[alias]
        pads = validate(source, card)
        screen(source, card["observed"], req["common"])
        g = card["geometry"]
        require(g["state"] == "read" and g["unbound"] == 0, "unknown route geometry")
        min_track_um = g["board"]["tracks"].get("min_um")
        require(
            min_track_um is not None
            and min_track_um >= req["common"]["minimum_trace_gap_mm"][0] * 1000,
            "raw tracks below example floor",
        )

        def claim(ref, target, mpn, binding):
            device(mpn)
            require(
                not any((target, p) in used for p in binding), "terminal selected twice"
            )
            used.update((target, p) for p in binding)
            projection.append(
                dict(source=alias, ref=ref, target=target, mpn=mpn, pads=binding)
            )

        if "branch" in choice:
            ref = choice["branch"]
            mpn, binding = branch(spec, source, card, ref)
            item = dict(id=choice["id"], mpn=mpn, bind=binding)
            claim(ref, item["id"], mpn, binding)
            instances.append(item)
            continue
        if "extend" in choice:
            item = one(
                (u for u in instances if u["id"] == choice["extend"]),
                "unknown instance",
            )
        else:
            item = deepcopy(choice["instance"])
            instances.append(item)
        mod = library(item["module"], item["requires"])
        mpn = card["part"]["mpn"]
        if not mod["parts"] and "mux" in choice:
            provider = choice.get("providers", {}).get(item["module"])
            require(provider and mod["constraints"].get("provider"), "unknown provider")
            require(
                re.fullmatch(r"[A-Za-z0-9_]+", provider["book"]),
                "invalid interface catalog",
            )
            book = reference(Path("library") / provider["book"] / "parts.json")
            target = provider["ref"]
            part = book["interfaces"][provider["interface"]]
        else:
            part = one(
                (p for p in mod["parts"] if p["ref"] == choice["part"]),
                "missing module part",
            )
            target = item["id"] + "_" + part["ref"]
        if "mux" in choice:
            require(part["mpn"] == mpn, "host device mismatch")
            for request in choice["mux"]:
                group, binding = mux_group(request, mpn, pads)
                claim(source["ref"], target, mpn, binding)
                prefix[item["id"]].append(group)
            continue
        if "map_ports" in choice:
            require(
                choice.get("change") and choice["map_ports"].keys() == pads.keys(),
                "incomplete connector change",
            )
            mpn = part["mpn"]
            require(
                all(choice["map_ports"][s] == part["pins"][int(s) - 1] for s in pads),
                "connector port mismatch",
            )
        else:
            local = part["mpn"]
            if local.startswith("$"):
                param = local[1:]
                require(
                    mpn in mod["params"][param]["choices"], "unsupported module part"
                )
                item.setdefault("params", {})[param] = mpn
            else:
                require(mpn == local, "fixed device mismatch")
            pin_numbers = {str(p["number"]) for p in device(mpn)[0]["pins"]}
            require(
                set(pads)
                == pin_numbers
                == {str(i + 1) for i in range(len(part["pins"]))},
                "incomplete device map",
            )
        ends = defaultdict(set)
        for number, net in pads.items():
            ends[part["pins"][int(number) - 1]].add(net)
        require(
            ends.keys() == mod["ports"].keys()
            and all(len(n) == 1 for n in ends.values()),
            "module port partition differs",
        )
        item["bind"] = {k: next(iter(ends[k])) for k in mod["ports"]}
        claim(source["ref"], target, mpn, pads)
        for src, dst in choice.get("verify", {}).items():
            equivalent, signals = branch(spec, source, card, src)
            row = one(
                (p for p in mod["parts"] if p["ref"] == dst), "missing local branch"
            )
            actual = {
                str(i + 1): item["bind"][pin] for i, pin in enumerate(row["pins"])
            }
            require(
                equivalent == row["mpn"]
                and sorted(actual.values()) == sorted(signals.values()),
                "local branch mismatch",
            )
            claim(src, item["id"] + "_" + dst, equivalent, actual)
    require(len({u["id"] for u in instances}) == len(instances), "duplicate instance")
    for item in instances:
        if additions := prefix.get(item["id"]):
            item["mux"] = additions + item.get("mux", [])
    return req, projection
