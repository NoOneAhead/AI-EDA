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
from module_tree import library, literal, parameters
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
    nc = set(choice.get("nc_pins", []))
    require(
        nc
        == {p for p, row in card["ports"].items() if row["witness"] == "declared_nc"},
        "explicit NC mismatch",
    )
    for pad in nc:
        name = card["ports"][pad]["net"]
        geometry = card.get("geometry", {})
        net = geometry.get("selected", {}).get(name, {})
        require(
            name
            and geometry.get("state") == "read"
            and all(net.get(k, {}).get("count") == 0 for k in ("tracks", "via_drills")),
            "source NC has routes or lacks geometry",
        )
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
    seals = choice.get("files_sha256", {})
    tree = source["schematic"].get("hierarchy", {})
    if tree.get("status") == "expanded" or "hierarchy" in seals:
        require(
            tree.get("status") == "expanded"
            and tree.get("digest") == seals.get("hierarchy")
            and re.fullmatch("[0-9a-f]{64}", tree.get("digest") or ""),
            "sheet hierarchy changed",
        )
        loc = part.get("schematic", {}).get("locator", {})
        page = source.get("sheets", {}).get(loc.get("sheet_file"), {})
        require(
            loc
            and loc == choice.get("locator")
            and loc.get("path")
            and loc.get("uuid")
            and page.get("id") == loc["sheet_file"]
            and page.get("checked")
            and page.get("revision") == source["revision"]
            and page.get("repo") == source["repo"]
            and page.get("sha256") == seals.get("anchor_sheet")
            and re.fullmatch("[0-9a-f]{64}", page.get("sha256") or ""),
            "unverified child sheet",
        )
    else:
        require(
            not choice.get("locator") and "anchor_sheet" not in seals,
            "unexpected child sheet",
        )
    require({"schematic", "board", "project"} <= seals.keys(), "missing source digest")
    for kind, seal in seals.items():
        if kind in ("hierarchy", "anchor_sheet"):
            continue
        require(kind in ("board", "schematic", "project"), "unknown source file")
        if kind == "project":
            project = card.get("geometry", {}).get("project", {})
            require(project.get("state") == "read", "missing source rules")
            data = project
        else:
            data = source[kind]
        require(data["sha256"] == seal, "source digest changed")
    require(set(card["ports"]) == set(choice["pins"]), "pin selection changed")
    live = {k: p for k, p in card["ports"].items() if k not in nc}
    require(
        live and all(p["witness"] == "same_group" and p["net"] for p in live.values()),
        "unresolved or different pin partition",
    )
    mapping = choice["bind"]
    require(
        {p["net"] for p in live.values()} == set(mapping)
        and not set(mapping.values()) & {"", "-"}
        and len(set(mapping.values())) == len(mapping),
        "split or shorted net mapping",
    )
    return {
        pad: "-" if pad in nc else mapping[p["net"]] for pad, p in card["ports"].items()
    }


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


async def fetch(root, jobs, bpe, python):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    current = jobs[0][0]["snapshot"]
    require(all(job[0]["snapshot"] == current for job in jobs), "mixed snapshots")
    params = StdioServerParameters(
        command=str(python or sys.executable),
        cwd=str(root.resolve()),
        args=["-B", "-X", "utf8", "-m", "atlas", "mcp", "--snapshot", current["file"]],
    )
    pages = []
    started = perf_counter()
    async with (
        stdio_client(params) as (incoming, outgoing),
        ClientSession(incoming, outgoing) as session,
    ):
        await session.initialize()
        startup = perf_counter() - started

        for spec, out, common in jobs:
            pages.append(await page(session, spec, out, bpe, common, startup))
            startup = 0.0
    return pages


def requested_refs(spec, alias):
    """Only explicitly selected or cross-checked direct branches may be projected."""
    refs = set()
    for row in spec["choices"].values():
        if row.get("source") == alias:
            if "branch" in row:
                if isinstance(row["branch"], dict):
                    # Pin-directed discovery needs all neighbouring candidates.
                    return None
                refs.add(row["branch"])
            refs.update(row.get("verify", {}))
    return sorted(refs)


def verify_selection(refs, card):
    branches = card["branches"]
    total = card["branch_count"]
    if refs is None:
        require(
            "direct_refs" not in card
            and card["partial"] is False
            and type(total) is int
            and len(branches) == total,
            "incomplete direct discovery",
        )
        return
    require(
        card.get("direct_refs") == refs
        and sorted(row["ref"] for row in branches) == refs
        and type(total) is int
        and total >= len(refs)
        and card["partial"] is (total > len(refs)),
        "inconsistent direct selection",
    )


async def page(session, spec, out, bpe, common, startup):
    import composition

    records = []
    cards = {}
    current = spec["snapshot"]
    labels = set()

    async def call(label, group, name, **args):
        require(label.casefold() not in labels, "duplicate trace label")
        labels.add(label.casefold())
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

    level = spec.get("evidence", "selected")
    require(level in ("selected", "full"), "unknown evidence mode")
    selected = level == "selected"
    info = await call(
        "catalog",
        "evidence",
        "catalog_summary",
        **({"view": "identity"} if selected else {}),
    )
    require(info["index"] == current, "snapshot changed")
    boundaries = {r["source"] for r in spec["choices"].values() if "boundary" in r}
    for alias, choice in spec["sources"].items():
        extra = {"boundary": True} if alias in boundaries else {}
        requested = requested_refs(spec, alias)
        if selected and requested is not None:
            extra["direct_refs"] = requested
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
                **extra,
            )
            if selected or requested is None:
                verify_selection(requested, card)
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
            if set(hit.get("nc_pins", [])) != set(choice.get("nc_pins", [])):
                holds.append("nc_pins")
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
            **extra,
        )
        require(
            match["pins"] == {k: v["net"] for k, v in card["ports"].items()}
            and match.get("trace_mm") == card["observed"].get("trace_mm")
            and match["layers"] == card["observed"].get("layers")
            and match["footprint"] == card["part"]["footprint"],
            "search and detail disagree",
        )
        if selected or requested is None:
            verify_selection(requested, card)
        if spec["filters"].get("boundary") and alias in boundaries:
            verify_crossings(match.get("boundary", {}), card)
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


def collect(root, jobs, bpe, python=None):
    require(__debug__, "run with assertions enabled")
    return asyncio.run(fetch(root, jobs, bpe, python))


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


def source_value(part):
    """Recompute the nominal from both markings before accepting a normalized field."""
    unit = one((u for u in ("ohm", "farad") if u in part), "ambiguous nominal")
    raw = part.get("value")
    require(
        isinstance(raw, str)
        and 0 < len(raw.strip()) <= 28
        and part.get("schematic", {}).get("value") == raw,
        "different schematic nominal",
    )
    kind = "R" if unit == "ohm" else "C"
    require(re.fullmatch(kind + r"[0-9]+", part["ref"]), "passive unit mismatch")
    text = raw.strip().replace("μ", "u").replace("µ", "u")
    if kind == "R":
        text = re.sub(r"\s*(?:Ω|[Oo]hms?)$", "", text)
        scale = {"": 0, "R": 0, "m": -3, "k": 3, "K": 3, "M": 6}
    else:
        text = re.sub(r"(?<=[munp])F$", "", text)
        scale = {"F": 0, "m": -3, "u": -6, "n": -9, "p": -12}
    if match := re.fullmatch(r"([0-9]+)([a-zA-Z])([0-9]+)", text):
        number, suffix = match[1] + "." + match[3], match[2]
    else:
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]?)", text)
        require(match, "unclear passive marking")
        number, suffix = match.groups()
    require(suffix in scale, "unknown unit in passive marking")
    actual = Decimal(number).scaleb(scale[suffix])
    require(
        format(actual.normalize(), "f") == part[unit],
        "normalized value disagrees with marking",
    )
    return unit


def local_equivalent(spec, b):
    unit = source_value(b)
    mpn = spec["catalog"].get(unit, {}).get(b[unit])
    require(mpn, "no approved local equivalent")
    record, _ = device(mpn)
    require(
        nominal(record, unit) == Decimal(b[unit]), "nominal differs from sealed part"
    )
    return mpn


def external_passive(spec, choice, card):
    """Resolve one signal-to-external branch by pin and kind, never by proximity."""
    rule = choice["boundary"]
    source = spec["sources"][choice["source"]]
    pin, unit, port = rule["pin"], rule["unit"], rule["port"]
    require(
        set(rule) in ({"pin", "unit", "port"}, {"pin", "unit", "port", "rail_net"})
        and (
            "rail_net" not in rule
            or isinstance(rule["rail_net"], str)
            and bool(rule["rail_net"])
        )
        and choice.get("change")
        and unit in ("ohm", "farad")
        and pin in source["pins"]
        and pin not in source.get("nc_pins", [])
        and port not in ("", "-")
        and port not in source["bind"].values(),
        "invalid external port",
    )
    page = card.get("boundary", {})
    rows = page.get("items", [])
    require(
        page.get("partial") is False and page.get("total") == len(rows),
        "incomplete external branches",
    )
    inside = card["ports"][pin]["net"]
    prefix = {"ohm": "R", "farad": "C"}[unit]
    found = one(
        (
            x
            for x in rows
            if x["ref"].startswith(prefix) and inside in x["pads"].values()
        ),
        "ambiguous or missing external branch",
    )
    outside = found.get("external_net")
    require(
        found["witness"] == "same_group"
        and not found.get("holds")
        and (found.get("external_rail_name", False) is ("rail_net" in rule))
        and ("rail_net" not in rule or rule["rail_net"] == outside)
        and not found.get("rail_names_only")
        and pin in found.get("from_pins", [])
        and unit in found
        and set(found["pads"]) == {"1", "2"}
        and set(found["pads"].values()) == {inside, outside}
        and outside
        and outside not in source["bind"]
        and outside in card["geometry"]["selected"],
        "unverified external branch",
    )
    mpn = local_equivalent(spec, found)
    names = {outside: port, inside: source["bind"][inside]}
    return found["ref"], mpn, {p: names[n] for p, n in found["pads"].items()}


def direct_ref(choice, card):
    rule = choice["branch"]
    if isinstance(rule, str):
        return rule
    require(
        isinstance(rule, dict)
        and set(rule) == {"unit", "pins"}
        and rule["unit"] in ("ohm", "farad")
        and isinstance(rule["pins"], list)
        and len(rule["pins"]) == 2
        and all(p in card["ports"] for p in rule["pins"]),
        "invalid direct pin pair",
    )
    verify_selection(None, card)
    nets = {card["ports"][p]["net"] for p in rule["pins"]}
    require(len(nets) == 2 and all(nets), "shorted or unbound direct pin pair")
    prefix = "R" if rule["unit"] == "ohm" else "C"
    found = one(
        (
            b
            for b in card["branches"]
            if b["ref"].startswith(prefix) and set(b["pads"].values()) == nets
        ),
        "ambiguous or missing direct branch",
    )
    require(rule["unit"] in found, "unknown direct value")
    return found["ref"]


def verify_crossings(summary, card):
    page = card["boundary"]
    require(
        summary.get("skipped") == 0
        and summary.get("omitted") == 0
        and not page["partial"]
        and page["total"] == len(page["items"]),
        "unresolved boundary in candidates",
    )
    edges = []
    for row in page["items"]:
        unit = one(
            (u for u in ("ohm", "farad") if u in row), "unresolved external value"
        )
        require(
            row["witness"] == "same_group"
            and not row.get("holds")
            and not row.get("rail_names_only"),
            "external branch on hold",
        )
        edges.append(
            [
                row["ref"],
                unit,
                row[unit],
                row["from_pins"],
                row["external_net"],
                bool(row.get("external_rail_name")),
            ]
        )
    require(summary.get("items") == edges, "external search and detail disagree")


def branch_data(source, card, ref):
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
    require(
        b.get("schematic", {}).get("value") == b["value"], "different branch nominal"
    )
    end = b["pads"]
    require(
        set(end.values()) <= source["bind"].keys() and len(set(end.values())) == 2,
        "branch leaves selected nets",
    )
    return b, {k: source["bind"][v] for k, v in end.items()}


def branch(spec, source, card, ref):
    b, ends = branch_data(source, card, ref)
    return local_equivalent(spec, b), ends


def series_parts(choice, b, ends):
    rows = choice["series"]
    junctions = choice["junctions"]
    require(
        choice.get("change")
        and 2 <= len(rows) <= 8
        and len(junctions) + 1 == len(rows)
        and len(set(junctions)) == len(junctions)
        and not set(junctions).intersection(ends.values()),
        "invalid series substitution",
    )
    resistance = sum(nominal(device(row["mpn"])[0], "ohm") for row in rows)
    require(
        "ohm" in b and Decimal(b["ohm"]) == resistance and resistance > 0,
        "different series resistance",
    )
    require(source_value(b) == "ohm", "non-resistive series source")
    nets = [ends["1"], *junctions, ends["2"]]
    return [
        dict(id=row["id"], mpn=row["mpn"], bind={"1": nets[i], "2": nets[i + 1]})
        for i, row in enumerate(rows)
    ]


def target_supply(request, port):
    """A named source rail requires a single explicit local source on the target."""
    providers = []
    for item in request["brief"]["instances"]:
        if "module" not in item or port not in item.get("bind", {}).values():
            continue
        module = library(item["module"], item["requires"])
        env = parameters(module, item.get("params", {}), 0)
        for part in module["parts"]:
            if "when" in part or not isinstance(part.get("pins"), list):
                continue
            for i, key in enumerate(part["pins"], 1):
                if item["bind"].get(key) != port:
                    continue
                role = literal(part.get("roles", {}).get(str(i), ""), env)
                if isinstance(role, str) and re.fullmatch(
                    r"source\([0-9]+(?:\.[0-9]+)?V\)", role
                ):
                    providers.append((item["id"], part["ref"], i))
    return one(providers, "external rail needs one explicit local source")


def verify_junctions(spec, case, request):
    """Check explicit rail providers and isolation of new series junctions."""
    base = spec.get("derived", {}).get(case, {}).get("from", case)
    items = request["brief"]["instances"]
    for key in spec["cases"][base]:
        rule = spec["choices"][key]
        if "rail_net" in rule.get("boundary", {}):
            target_supply(request, rule["boundary"]["port"])
        for i, net in enumerate(rule.get("junctions", [])):
            endpoints = [
                (row["id"], pin)
                for row in items
                for part in [row, *row.get("mux", [])]
                for pin, signal in part["bind"].items()
                if net in (signal if isinstance(signal, list) else [signal])
            ]
            left, right = rule["series"][i : i + 2]
            require(
                sorted(endpoints) == sorted([(left["id"], "2"), (right["id"], "1")]),
                "loaded series junction",
            )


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

        if "series" in choice:
            ref = direct_ref(choice, card)
            b, ends = branch_data(source, card, ref)
            for row in series_parts(choice, b, ends):
                claim(ref, row["id"], row["mpn"], row["bind"])
                instances.append(row)
            continue
        if "branch" in choice or "boundary" in choice:
            if "boundary" in choice:
                require("branch" not in choice, "ambiguous branch choice")
                ref, mpn, binding = external_passive(spec, choice, card)
            else:
                ref = direct_ref(choice, card)
                mpn, binding = branch(spec, source, card, ref)
            item = dict(id=choice["id"], mpn=mpn, bind=binding)
            claim(ref, item["id"], mpn, binding)
            instances.append(item)
            continue
        if "id" in choice:
            part = card["part"]
            if "equivalent" in choice:
                require(
                    choice["equivalent"]
                    and choice.get("change")
                    and set(pads) == {"1", "2"}
                    and len(set(pads.values())) == 2,
                    "incomplete passive choice",
                )
                mpn = local_equivalent(spec, part)
            else:
                mpn = part["mpn"]
            pins = device(mpn)[0]["pins"]
            require(
                {str(i["number"]) for i in pins} == pads.keys()
                and all(
                    (pads[str(i["number"])] == "-") == (i["role"] == "nc") for i in pins
                ),
                "incomplete device map",
            )
            claim(source["ref"], choice["id"], mpn, pads)
            instances.append(
                dict(
                    id=choice["id"],
                    mpn=mpn,
                    bind={k: v for k, v in pads.items() if v != "-"},
                )
            )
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
            port = part["pins"][int(number) - 1]
            require((port == "-") == (net == "-"), "local NC mismatch")
            if port != "-":
                ends[port].add(net)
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
    verify_junctions(spec, case, req)
    return req, projection
