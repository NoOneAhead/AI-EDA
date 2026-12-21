"""Independent source-to-output checks and reproducible Atlas composition experiments."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
import module_readback
import csv
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from common_024 import enc, read, run, save, sha
import atlas_link as link
import module_trials as trials
import hardware_037


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_ref = {row["ref"]: row for row in rows}
    assert len(by_ref) == len(rows)
    return by_ref


def part_value(mpn, unit):
    """Read the marked value from the sealed BOM part, independently of projection."""
    part, _ = module_readback.device(mpn)
    assert len(part["pins"]) == 2 and all(
        pin["role"] == "passive" for pin in part["pins"]
    )
    text = part["parameters"]["value"]
    assert text.endswith("F") == (unit == "farad")
    assert part["package"].startswith("C" if unit == "farad" else "R")
    text = text.removesuffix("F")
    for prefix, power in (("k", 3), ("M", 6), ("u", -6), ("n", -9), ("p", -12)):
        if text.endswith(prefix):
            return Decimal(text[:-1]) * Decimal(10) ** power
    return Decimal(text)


def check_projection(spec, case, cards, folder, claims):
    """Rebuild pin expectations from the source nets, never from the generated request."""
    design = read(folder / "design.json")
    doc = read(folder / "schematic.json")
    bom = read_table(folder / "cam/BOM.csv")
    placed = read_table(folder / "cam/placement.csv")
    graph = design["schematic"]
    board = design["board"]
    positions = {part["id"]: part for part in board["parts"]}
    assert len(positions) == len(board["parts"])
    assert (
        set(positions)
        == placed.keys()
        == bom.keys()
        == doc["parts"].keys()
        == graph["bom"].keys()
    )
    sheet = {(p["part"], p["pin"]): p for p in doc["terminals"]}
    assert len(sheet) == len(doc["terminals"])
    flat = {terminal: net for net, ends in graph["nets"].items() for terminal in ends}
    assert len(flat) == sum(map(len, graph["nets"].values()))
    assert not design["open"]
    for ref, p in positions.items():
        assert placed[ref]["face"] == ("B" if p["bottom"] else "T")
        assert (
            [int(placed[ref][a + "_um"]) for a in ("x", "y")]
            == p["at"]
            == doc["parts"][ref]["at_um"]
        )
        assert (
            p["mpn"]
            == doc["parts"][ref]["mpn"]
            == graph["bom"][ref]
            == bom[ref]["part"]
        )

    # A projection includes only the selected functions. In particular a
    # connector mapping is not a claim that the original part survived.
    expected = []
    origins = {}
    internal = set()
    isolated = set()
    base = spec.get("derived", {}).get(case, {}).get("from", case)
    for key in spec["cases"][base]:
        choice = spec["choices"][key]
        alias = choice["source"]
        card = cards[alias]
        src = spec["sources"][alias]
        origin = card["source"]
        assert origin["revision"] == src["revision"] and origin["id"] == src["id"]
        assert (
            origin["board"]["revision"]
            == origin["schematic"]["revision"]
            == origin["revision"]
        )
        assert origin["board"]["checked"] and origin["schematic"]["checked"]
        assert card["part"]["ref"] == src["ref"] and not card["part"].get("holds")
        assert (
            card["part"]["mpn"] == src["mpn"]
            and card["part"]["footprint"] == src["footprint"]
        )
        geom = card["geometry"]
        nc = set(src.get("nc_pins", []))
        assert set(src["pins"]) == card["ports"].keys() and nc <= card["ports"].keys()
        for pad, row in card["ports"].items():
            if pad in nc:
                assert row["witness"] == "declared_nc" and row["net"] not in src["bind"]
                g = geom["selected"][row["net"]]
                assert (
                    geom["state"] == "read"
                    and g["tracks"]["count"] == g["via_drills"]["count"] == 0
                )
            else:
                assert row["witness"] == "same_group" and row["net"] in src["bind"]
        files = {k: origin[k]["sha256"] for k in ("board", "schematic")}
        files["project"] = geom["project"]["sha256"]
        tree = origin["schematic"].get("hierarchy", {})
        if tree.get("status") == "expanded":
            files["hierarchy"] = tree["digest"]
            loc = card["part"]["schematic"]["locator"]
            assert loc == src["locator"]
            child = origin["sheets"][loc["sheet_file"]]
            assert child["id"] == loc["sheet_file"] and child["checked"]
            assert (
                child["revision"] == origin["revision"]
                and child["repo"] == origin["repo"]
            )
            files["anchor_sheet"] = child["sha256"]
        else:
            assert "locator" not in src
        assert files == src["files_sha256"] and geom["project"]["state"] == "read"
        assert geom["board"]["tracks"]["min_um"] >= board["line"]
        origins[alias] = files
        branch_ref = choice.get("branch")
        if isinstance(branch_ref, dict):
            assert "direct_refs" not in card and not card["partial"]
            assert card["branch_count"] == len(card["branches"])
            nets = sorted(card["ports"][k]["net"] for k in branch_ref["pins"])
            assert len(nets) == 2 and nets[0] != nets[1]
            (branch_ref,) = [
                b["ref"]
                for b in card["branches"]
                if choice["branch"]["unit"] in b and sorted(b["pads"].values()) == nets
            ]
        if "series" in choice:
            (branch,) = [r for r in card["branches"] if r["ref"] == branch_ref]
            assert branch["witness"] == "same_group" and not branch.get("holds")
            assert branch["value"] == branch["schematic"]["value"] and choice["change"]
            rows = choice["series"]
            joints = choice["junctions"]
            resistance = Decimal(0)
            for i, row in enumerate(rows):
                designator = row["id"]
                actual = bom[designator]["part"]
                assert actual == row["mpn"]
                resistance += part_value(actual, "ohm")
                left = src["bind"][branch["pads"]["1"]] if i == 0 else joints[i - 1]
                right = (
                    src["bind"][branch["pads"]["2"]]
                    if i == len(rows) - 1
                    else joints[i]
                )
                if i:
                    assert set(graph["nets"][left]) == {
                        rows[i - 1]["id"] + ".2",
                        designator + ".1",
                    }
                    assert left not in internal
                    internal.add(left)
                expected.append(
                    (alias, branch["ref"], designator, {"1": left, "2": right})
                )
            assert resistance == Decimal(branch["ohm"]) and len(joints) == len(rows) - 1
            continue
        if "boundary" in choice:
            rule = choice["boundary"]
            start, unit, port = rule["pin"], rule["unit"], rule["port"]
            net = card["ports"][start]["net"]
            group = card["boundary"]
            assert not group["partial"] and len(group["items"]) == group["total"]
            (lead,) = [
                r for r in group["items"] if start in r["from_pins"] and unit in r
            ]
            assert lead["witness"] == "same_group" and not lead.get("holds")
            assert not lead.get("rail_names_only")
            if "rail_net" in rule:
                assert (
                    lead.get("external_rail_name") is True
                    and rule["rail_net"] == lead["external_net"]
                )
                (provider,) = [
                    r
                    for r in sheet.values()
                    if r["net"] == port and r["role"] == "source"
                ]
                # A small unbundled rail is drawn as NET. Verify which
                # physical land actually sources it independent of styling.
                assert (
                    provider["kind"] in ("NET", "RAIL")
                    and provider["part"] != choice["id"]
                )
                assert provider["id"] in graph["nets"][port]
                terminal = positions[provider["part"]]
                assert terminal["bind"][provider["pin"]] == port
                assert [
                    p[2]
                    for p in terminal["package"]["sites"]
                    if p[0] == provider["pin"]
                ] == ["source"]
            else:
                assert not lead.get("external_rail_name")
            assert lead["value"] == lead["schematic"]["value"] and choice["change"]
            assert set(lead["pads"]) == {"1", "2"}
            (external,) = set(lead["pads"].values()) - set(src["bind"])
            assert external == lead["external_net"] and external in geom["selected"]
            assert net in lead["pads"].values() and port not in src["bind"].values()
            target = choice["id"]
            mpn = bom[target]["part"]
            assert mpn == spec["catalog"][unit][lead[unit]]
            assert part_value(mpn, unit) == Decimal(lead[unit])
            expected.append(
                (
                    alias,
                    lead["ref"],
                    target,
                    {
                        p: port if n == external else src["bind"][net]
                        for p, n in lead["pads"].items()
                    },
                )
            )
            continue
        if "branch" in choice:
            refs = [(branch_ref, choice["id"])]
        elif "id" in choice:
            target = choice["id"]
            actual = bom[target]["part"]
            if choice.get("equivalent"):
                part = card["part"]
                (unit,) = [x for x in ("ohm", "farad") if x in part]
                assert part["value"] == part["schematic"]["value"] and choice["change"]
                assert actual == spec["catalog"][unit][part[unit]]
                assert part_value(actual, unit) == Decimal(part[unit])
            else:
                assert actual == src["mpn"]
            pins = {
                p: ("-" if p in nc else src["bind"][r["net"]])
                for p, r in card["ports"].items()
            }
            assert set(pins) == {p for ref, p in sheet if ref == target}
            expected.append((alias, src["ref"], target, pins))
            continue
        else:
            dest = choice.get("extend") or choice["instance"]["id"]
            target = choice.get("target", dest + "_" + choice["part"])
            names = {n for group in choice.get("mux", []) for n in group["nets"]}
            if names and choice.get("providers"):
                (target,) = [
                    ref for ref, row in bom.items() if row["part"] == src["mpn"]
                ]
            pins = {
                pin: ("-" if pin in nc else src["bind"][port["net"]])
                for pin, port in card["ports"].items()
                if not names or src["bind"][port["net"]] in names
            }
            assert pins and (not names or set(pins.values()) == names)
            if "map_ports" in choice:
                assert choice["change"] and set(choice["map_ports"]) == pins.keys()
            else:
                assert bom[target]["part"] == src["mpn"]
            if names:
                for g in choice["mux"]:
                    group = {p: k for p, k in pins.items() if k in g["nets"]}
                    assert len(group) == len(g["nets"])
                    expected.append((alias, src["ref"], target, group))
            else:
                expected.append((alias, src["ref"], target, pins))
            refs = [(k, dest + "_" + v) for k, v in choice.get("verify", {}).items()]
        for ref, target in refs:
            (branch,) = [b for b in card["branches"] if b["ref"] == ref]
            assert branch["witness"] == "same_group" and not branch.get("holds")
            assert branch["value"] == branch["schematic"]["value"]
            (unit,) = [k for k in ("ohm", "farad") if k in branch]
            assert bom[target]["part"] == spec["catalog"][unit][branch[unit]]
            assert part_value(bom[target]["part"], unit) == Decimal(branch[unit])
            pins = {k: src["bind"][v] for k, v in branch["pads"].items()}
            # These are verified non-polar R/C parts. Only a local
            # equivalent may exchange the two terminal numbers.
            assert set(pins) == {"1", "2"}
            if target != choice.get("id"):
                assert sorted(positions[target]["bind"].values()) == sorted(
                    pins.values()
                )
                pins = positions[target]["bind"]
            expected.append((alias, ref, target, pins))

    seen = set()
    for (alias, ref, target, pins), claim in zip(expected, claims, strict=True):
        assert claim == dict(
            source=alias, ref=ref, target=target, mpn=bom[target]["part"], pads=pins
        )
        for pad, name in pins.items():
            assert (target, pad) not in seen
            seen.add((target, pad))
            if name == "-":
                contact = sheet[target, pad]
                assert (
                    contact["kind"] == "NC"
                    and contact["role"] == "nc"
                    and contact["net"] == ""
                )
                assert (
                    target + "." + pad not in flat
                    and pad not in positions[target]["bind"]
                )
                isolated.add((target, pad))
                continue
            assert (
                positions[target]["bind"][pad]
                == flat[target + "." + pad]
                == sheet[(target, pad)]["net"]
                == name
            )
    return dict(
        sources=origins,
        verified_terminals=len(seen),
        source_pins=len(seen) - 2 * len(internal),
        isolated_pins=sorted(".".join(pair) for pair in isolated),
        series_junctions=sorted(internal),
        board_terminals=len(sheet),
        parts=len(bom),
        nets=len(graph["nets"]),
        layers=len(board["copper"]),
        copper_um=board["copper"],
        line_um=board["line"],
        gap_um=board["gap"],
        min_finished_um=board["min_finished_um"],
        size_um=board["size"],
        strokes=sum(len(r["lines"]) for r in design["routes"]),
        vias=sum(len(r["vias"]) for r in design["routes"]),
        pages=len(doc["pages"]),
    )


def difference(left, right):
    before, after = [read(f / "design.json") for f in (left, right)]

    def changed(a, b):
        return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))

    a, b = before["schematic"], after["schematic"]

    def placement(d):
        return {p["id"]: (p["at"], p["rot"], p["bottom"]) for p in d["board"]["parts"]}

    old, new = placement(before), placement(after)
    routes = [{r["net"]: r for r in d["routes"]} for d in (before, after)]
    return dict(
        bom=changed(a["bom"], b["bom"]),
        nets=changed(a["nets"], b["nets"]),
        moved=sorted(k for k in old.keys() & new.keys() if old[k] != new[k]),
        routed=changed(*routes),
    )


def denials(exe, spec, cards, queries, *, wire=None):
    request = queries[spec["shift"]["from"]][0]
    rejected = {}
    ref = spec["reject"]["against"]
    choice = spec["sources"][ref]

    def reject(key, changed):
        try:
            link.validate(choice, changed)
        except link.Refused as error:
            rejected[key] = str(error)
        else:
            raise AssertionError(key)

    if spec.get("evidence", "selected") == "selected":
        for alias in spec["sources"]:
            chosen = cards[alias]
            refs = link.requested_refs(spec, alias)
            link.verify_selection(refs, chosen)
            faults = {
                "request": dict(direct_refs=(refs or []) + ["unexpected"]),
                "count": dict(branch_count=-1),
                "partial": dict(partial=not chosen["partial"]),
            }
            if refs:
                faults["missing"] = dict(branches=chosen["branches"][:-1])
                faults["extra"] = dict(
                    branches=chosen["branches"] + chosen["branches"][:1]
                )
            for field, replacement in faults.items():
                try:
                    link.verify_selection(refs, {**chosen, **replacement})
                except link.Refused as err:
                    rejected[f"selection_{alias}_{field}"] = str(err)
                else:
                    raise AssertionError(field)
    actual = spec["reject"].get("name", "same_value_other_mpn")
    reject(actual, cards["negative"])
    if reason := spec["reject"].get("reason"):
        assert reason == rejected[actual]
    if "locator" in choice:
        corrupted = deepcopy(cards[ref])
        corrupted["source"]["schematic"]["hierarchy"]["digest"] = "0" * 64
        reject("stale_tree", corrupted)
        corrupted = deepcopy(cards[ref])
        corrupted["part"]["schematic"]["locator"]["path"] = "/not-this-instance"
        reject("wrong_instance", corrupted)
        corrupted = deepcopy(cards[ref])
        corrupted["source"]["sheets"][choice["locator"]["sheet_file"]]["revision"] = (
            "0" * 40
        )
        reject("wrong_child_revision", corrupted)
    if choice.get("nc_pins"):
        corrupted = deepcopy(cards[ref])
        p = choice["nc_pins"][0]
        net = corrupted["ports"][p]["net"]
        corrupted["geometry"]["selected"][net]["tracks"]["count"] = 1
        reject("wired_nc", corrupted)
    for label, field in [("unresolved", "unresolved"), ("split", "different")]:
        corrupted = deepcopy(cards[ref])
        next(iter(corrupted["ports"].values()))["witness"] = field
        reject(label, corrupted)
    corrupted = deepcopy(cards[ref])
    corrupted["source"]["schematic"]["revision"] = "0" * 40
    reject("stale_sheet", corrupted)
    corrupted = deepcopy(cards[ref])
    corrupted["geometry"]["project"]["sha256"] = "1" * 64
    reject("stale_project", corrupted)
    corrupted = deepcopy(cards[ref])
    corrupted["source"]["board"]["sha256"] = "2" * 64
    reject("different_board_bytes", corrupted)
    for key, observation in [
        ("narrow_source", {"trace_mm": [0.09, 0.4]}),
        ("unknown_width", {"trace_mm": None}),
    ]:
        try:
            link.screen(
                choice, {**cards[ref]["observed"], **observation}, request["common"]
            )
        except link.Refused as err:
            rejected[key] = str(err)
        else:
            raise AssertionError(key)
    corrupted = deepcopy(cards[ref])
    corrupted["part"]["holds"] = ["dnp"]
    reject("not_fitted", corrupted)

    for key, row in spec["choices"].items():
        if "boundary" in row:
            card = cards[row["source"]]
            ref, _, _ = link.external_passive(spec, row, card)
            for reason in (
                "omitted",
                "ambiguous",
                "moved",
                "unpaired",
                "rail",
                "changed_value",
                "normalized_value",
            ):
                altered = deepcopy(card)
                page = altered["boundary"]
                (part,) = [v for v in page["items"] if v["ref"] == ref]
                if reason == "omitted":
                    page.update(partial=True, total=page["total"] + 1)
                elif reason == "ambiguous":
                    page["items"].append(deepcopy(part))
                    page["total"] += 1
                elif reason == "moved":
                    part["external_net"] = next(
                        iter(spec["sources"][row["source"]]["bind"])
                    )
                elif reason == "unpaired":
                    part["witness"] = "unresolved"
                elif reason == "rail":
                    part["external_rail_name"] = not part.get("external_rail_name")
                elif reason == "changed_value":
                    part["schematic"]["value"] = "?"
                else:
                    unit = row["boundary"]["unit"]
                    marked = part[unit]
                    part[unit] = next(
                        (k for k in spec["catalog"][unit] if k != marked),
                        str(Decimal(marked) + 1),
                    )
                try:
                    link.external_passive(spec, row, altered)
                except link.Refused as err:
                    if reason == "normalized_value":
                        assert str(err) == "normalized value disagrees with marking"
                    rejected[key + "_" + reason] = str(err)
                else:
                    raise AssertionError((key, reason))
            rule = row["boundary"]
            if "rail_net" in rule:
                changed = deepcopy(row)
                changed["boundary"]["rail_net"] += "_changed"
                try:
                    link.external_passive(spec, changed, card)
                except link.Refused as err:
                    rejected[key + "_wrong_source_net"] = str(err)
                else:
                    raise AssertionError(key)
                case = next(name for name, keys in spec["cases"].items() if key in keys)
                sample = queries[case][0]
                owner, _, _ = link.target_supply(sample, rule["port"])
                for fault in ("absent", "duplicate"):
                    trial = deepcopy(sample)
                    parts = trial["brief"]["instances"]
                    (supply,) = [v for v in parts if v["id"] == owner]
                    if fault == "absent":
                        parts.remove(supply)
                    else:
                        parts.append(dict(supply, id=owner + "_other"))
                    try:
                        link.verify_junctions(spec, case, trial)
                    except link.Refused as err:
                        assert (
                            str(err) == "external rail needs one explicit local source"
                        )
                        rejected[key + "_provider_" + fault] = str(err)
                    else:
                        raise AssertionError((key, fault))
        if isinstance(row.get("branch"), dict):
            card = cards[row["source"]]
            for fault in ("same_pin", "ambiguous"):
                trial, selection = deepcopy(card), deepcopy(row)
                if fault == "same_pin":
                    pins = selection["branch"]["pins"]
                    pins[1] = pins[0]
                else:
                    ref = link.direct_ref(row, card)
                    (edge,) = [b for b in card["branches"] if b["ref"] == ref]
                    trial["branches"].append(dict(edge, ref=ref + "_other"))
                    trial["branch_count"] += 1
                try:
                    link.direct_ref(selection, trial)
                except link.Refused as err:
                    rejected[key + "_" + fault] = str(err)
                else:
                    raise AssertionError((key, fault))
        if "series" not in row:
            continue
        alias = row["source"]
        branch, ends = link.branch_data(
            spec["sources"][alias], cards[alias], link.direct_ref(row, cards[alias])
        )
        changed = deepcopy(branch)
        changed["ohm"] = str(Decimal(changed["ohm"]) + 1)
        try:
            link.series_parts(row, changed, ends)
        except link.Refused as err:
            assert str(err) == "different series resistance"
            rejected[key + "_nominal"] = str(err)
        else:
            raise AssertionError("series value")
        name = next(n for n, keys in spec["cases"].items() if key in keys)
        bad = deepcopy(queries[name][0])
        bad["brief"]["instances"].append(
            dict(id="extra", bind={"1": row["junctions"][0]})
        )
        try:
            link.verify_junctions(spec, name, bad)
        except link.Refused as err:
            assert str(err) == "loaded series junction"
            rejected[key + "_tap"] = str(err)
        else:
            raise AssertionError("series tap")
    # Exercise the solver independently of the projection filters.
    keys = ["unmet_line_rule"]
    instances = request["brief"]["instances"]
    if any(row.get("mux") for row in instances):
        keys.append("reused_pin")
    if any(row.get("params", {}).get("driver") == choice["mpn"] for row in instances):
        keys.append("bad_driver")
    for key in keys:
        q = deepcopy(request)
        rows = q["brief"]["instances"]
        if key == "reused_pin":
            mux = next(r["mux"] for r in rows if r.get("mux"))
            mux.append(deepcopy(mux[0]))
        elif key == "unmet_line_rule":
            q["common"]["minimum_trace_gap_mm"] = [0.9, 0.9]
        else:
            item = next(
                x for x in rows if x.get("params", {}).get("driver") == choice["mpn"]
            )
            item["params"]["driver"] = cards["negative"]["part"]["mpn"]
        reply = run(q, strict=False, exe=exe, wire=wire)
        assert not reply.get("ok") and not reply.get("written"), (
            key,
            reply.get("status"),
        )
        rejected[key] = reply.get("error") or reply.get("failure") or reply.get("holds")
        assert rejected[key], (key, reply)
    for key, ctl in spec.get("control_changes", {}).items():
        bad = trials.patched(queries[ctl["case"]][0], ctl["changes"])
        reply = run(bad, strict=False, exe=exe, wire=wire)
        assert not reply.get("ok") and not reply.get("written"), key
        assert ctl["reason"] in reply["error"], reply
        rejected[key] = reply["error"]
    return rejected


def digest(exe, inputs, api):
    return {
        **api.fingerprint(exe),
        "inputs": {k: sha(inputs / k) for k in ("selection.json", "platform.json")},
        "experiment": {
            k: sha(Path(__file__).with_name(k))
            for k in (
                "atlas_link.py",
                "atlas_review.py",
                "composition.py",
                "module_readback.py",
                "module_trials.py",
                "delivery_042.py",
                "module_routes.py",
            )
        },
    }


def summary(document):
    groups = {}
    for row in document["calls"]:
        section = groups.setdefault(row["group"], dict(calls=0))
        section["calls"] += 1
        for item in (
            "input_bytes",
            "output_bytes",
            "input_tokens",
            "output_tokens",
            "sdk_result_bytes",
            "seconds",
        ):
            if item in row:
                section[item] = section.get(item, 0) + row[item]
    return dict(startup_s=document["startup_s"], **groups)


def sample(api, exe, spec, cards, name, pair, root, bpe):
    folder = root / name
    request, claims = pair
    save(folder / "input.json", request)
    save(folder / "projection.json", claims)
    ans, cost = api.measure(exe, request, folder / "package", bpe)
    save(folder / "build.json", dict(reply=ans, cost=cost))
    assert ans["written"] and ans["ok"] and ans["independent_review"] == "UNKNOWN", ans
    assert not any(ans[k] for k in ("measured", "qualified", "production"))
    budget = request["common"]["budget"]
    assert (
        cost["seconds"] < budget["time_s"]
        and cost.get("peak_rss_sampled", 0) < budget["rss_mib"] * 2**20
    )
    cold = api.cold_run(exe, request, folder, bpe, ans["revision"])
    save(folder / "cold.json", cold)
    audit = api.audit(folder / "package", folder / "independent.json")
    assert audit["revision"] == ans["revision"]
    start = perf_counter()
    derived = check_projection(spec, name, cards, folder / "package", claims)
    stats = dict(
        revision=ans["revision"],
        board=ans["board"],
        artifacts=len(read(folder / "package/receipt.json")["entries"]),
        cam_files=ans["cam_files"],
        cost=cost,
        checks={k: v["status"] for k, v in audit["checks"].items()},
        independent_s=audit["seconds"],
        power_cases=audit["cases"],
        transfer=audit.get("modules", {}).get("transfer"),
        pullups=audit.get("attachment", {}).get("pullups", {}),
        evidence_scope=audit["scope"],
        source_check_s=perf_counter() - start,
        unverified=ans["evidence_gaps"],
        cold=cold,
        **derived,
    )
    save(folder / "audit.json", stats)
    return stats


def retention_evidence(old, new, free, impact):
    """Count directed route segments at effective widths, then corrupt individual claims."""

    def lines(d):
        board = d["board"]
        rules = board["rules"]
        pairs = rules.get("pair_width_um", {})
        widths = dict(rules.get("width_um", {}))
        for pair in board.get("coupled", []):
            keys = pair["nets"]
            if keys[0] in pairs:
                widths.update(dict.fromkeys(keys, pairs[keys[0]]))
        counts = Counter()
        for route in d["routes"]:
            net = route["net"]
            base = widths.get(net, board["line"])
            for i, (a, b, layer) in enumerate(route["lines"]):
                width = route.get("width_um", {}).get(str(i), base)
                counts[(net, layer, tuple(a), tuple(b), width)] += 1
        return counts

    parent, edited, rebuilt = map(lines, (old, new, free))
    shared = {p["id"] for p in old["board"]["parts"]}
    trials.retained_parts(old, new, free, impact)
    denied = []
    for fault in (
        "pose",
        "pin_role",
        "land",
        "rules",
        "count",
        "routes",
        "terminals",
        "mode",
    ):
        changed = deepcopy(new)
        claim = deepcopy(impact)
        part = next(
            p for p in changed["board"]["parts"] if p["id"] in shared and p["package"]
        )
        if fault == "pose":
            part["at"][0] += 1
        elif fault == "pin_role":
            part["package"]["sites"][0][2] += "?"
        elif fault == "land":
            part["package"]["sites"][0][3][0] += 1
        elif fault == "rules":
            changed["board"]["gap"] += 1
        elif fault == "count":
            claim["retained_parts"] += 1
        elif fault == "routes":
            claim["rerouted"].append("extra")
        elif fault == "terminals":
            claim["same_terminals_rerouted"].append("extra")
        else:
            claim["signal_reuse"] = "unchecked"
        try:
            trials.retained_parts(old, changed, free, claim)
        except AssertionError:
            denied.append(fault)
        else:
            raise AssertionError(f"accepted inconsistent retained {fault}")
    return dict(
        before=parent.total(),
        after=edited.total(),
        free=rebuilt.total(),
        matched=sum((parent & edited).values()),
        matched_free=sum((parent & rebuilt).values()),
        denied=denied,
    )


def edits(exe, spec, cards, queries, root, bpe, api):
    def compare(old, new, changes, plan):
        assert changes and trials.patched(queries[old][0], changes) == queries[new][0]
        step = dict(changes=changes)
        if "keep_placement" in plan:
            assert isinstance(plan["keep_placement"], bool)
            step["keep_placement"] = plan["keep_placement"]
        row = trials.exchange(exe, root / old, root / new, step, bpe, api)
        cold = root / new / "edit/cold"
        row["physical_revision"] = read(cold / "receipt.json")["physical_revision"]
        row["difference"] = difference(root / old / "package", cold)
        assert row["restored"] == read(root / old / "package/receipt.json")["revision"]
        if step.get("keep_placement"):
            assert row["impact"]["retained_parts"] and not row["difference"]["moved"]
            row["free_layout"] = difference(
                root / old / "package", root / new / "package"
            )
            row["retention"] = retention_evidence(
                read(root / old / "package/design.json"),
                read(cold / "design.json"),
                read(root / new / "package/design.json"),
                row["impact"],
            )
        else:
            assert (
                row["physical_revision"]
                == read(root / new / "package/receipt.json")["revision"]
            )
        check_projection(spec, new, cards, cold, queries[new][1])
        return row

    out = {}
    if "edit" in spec:
        plan = spec["edit"]
        old, new = plan["from"], plan["to"]
        before, after = queries[old][0], queries[new][0]
        previous = {row["id"]: row for row in before["brief"]["instances"]}
        changes = []
        for row in after["brief"]["instances"]:
            ref = row["id"]
            if ref not in previous:
                changes.append(dict(op="add", instance=row))
            elif row != previous[ref]:
                saved = previous[ref]
                assert "bind" in row and row["bind"].keys() == saved["bind"].keys()
                assert dict(saved, bind=row["bind"]) == row
                ports = {k: v for k, v in row["bind"].items() if v != saved["bind"][k]}
                changes.append(dict(op="bind", id=ref, ports=ports))
        action = "rebind" if any(c["op"] == "bind" for c in changes) else "add"
        out[action] = compare(old, new, changes, plan)
    shift = spec["shift"]
    base = shift["from"]
    before = root / base / "package"
    grid = read(before / "design.json")["board"]["grid"]
    step = dict(
        shifts=[dict(id=shift["id"], delta_um=[grid * n for n in shift["grid_steps"]])],
        budget=shift["budget"],
    )
    result = trials.exchange(exe, root / base, root / "shift", step, bpe, api)
    local = root / "shift/edit/cold"
    check_projection(spec, base, cards, local, queries[base][1])
    result["difference"] = delta = difference(before, local)
    assert delta["moved"] == [shift["id"]] and not delta["bom"] and not delta["nets"]
    nets = {
        n
        for n, ends in read(before / "design.json")["schematic"]["nets"].items()
        if any(t.split(".")[0] == shift["id"] for t in ends)
    }
    assert delta["routed"] and set(delta["routed"]) <= nets
    assert result["restored"] == read(before / "receipt.json")["revision"]
    out["shift"] = result
    for case, delta in spec.get("derived", {}).items():
        out[case] = compare(delta["from"], case, delta["changes"], delta)
    return out


def script_fingerprint(folder):
    files = {
        p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob("*.py"))
    }
    assert files
    return dict(files=len(files), sha256=sha256(enc(files)).hexdigest())


def experiment(api, exe, root, atlas, inputs, python=None):
    start = perf_counter()
    assert root and not root.exists() and inputs
    group = len(inputs) > 1
    stems = [p.name for p in inputs]
    if group:
        assert len(set(x.casefold() for x in stems)) == len(stems)
        assert all(s.isascii() and s.isidentifier() for s in stems)

    def snapshot():
        return dict(
            **api.fingerprint(exe),
            experiments=script_fingerprint(Path(__file__).parent),
            atlas=script_fingerprint(atlas / "atlas"),
            declarations={
                p.name: {
                    key: sha(p / key) for key in ("selection.json", "platform.json")
                }
                for p in inputs
            },
        )

    frozen = snapshot()
    bpe = hardware_037.tokenizer()
    jobs = []
    for path in inputs:
        spec = read(path / "selection.json")
        platform = read(path / "platform.json")
        names = [*spec["cases"], *spec.get("derived", {})]
        lower = {name.casefold() for name in names}
        assert len(names) == len(lower) and lower.isdisjoint({"shift", "add", "atlas"})
        assert all(k.isascii() and k.isidentifier() for k in (*names, *spec["sources"]))
        dest = root / path.name if group else root
        lock = digest(exe, path, api)
        save(dest / "freeze.json", lock)
        jobs.append((dest, path, spec, platform, lock))
    save(root / "session-freeze.json", frozen)
    pages = link.collect(
        atlas,
        [(spec, dest / "atlas", base["common"]) for dest, _, spec, base, _ in jobs],
        bpe,
        python,
    )
    session = dict(freeze=frozen, sets={}, snapshot=jobs[0][2]["snapshot"])
    for (dest, path, spec, platform, lock), cards in zip(jobs, pages, strict=True):
        data = evaluate(
            api,
            exe,
            dest,
            spec,
            platform,
            cards,
            bpe,
            path,
            lock,
            start if not group else perf_counter(),
        )
        session["sets"][path.name] = dict(
            report=sha(dest / "report.json"),
            designs=len(data["designs"]),
            changes=len(data["changes"]),
            rejected=len(data["rejected"]),
            diagnostics=data["control_cost"],
            atlas=data["atlas"],
            seconds=data["elapsed_s"],
            all_readbacks_pass=data["all_readbacks_pass"],
        )
        print(enc_brief(dest, data))
        assert data["all_readbacks_pass"]
    assert frozen == snapshot()
    session.update(
        same_freeze=True,
        elapsed_s=perf_counter() - start,
        scope="One read-only Atlas session. In a batch, set times exclude source collection. No hardware measurement.",
    )
    save(root / "session.json", session)


def evaluate(api, exe, root, spec, platform, cards, bpe, inputs, lock, start):
    queries = {k: link.project(platform, spec, cards, k) for k in spec["cases"]}
    for name, variant in spec.get("derived", {}).items():
        assert variant["from"] in spec["cases"]
        before, claims = queries[variant["from"]]
        queries[name] = (trials.patched(before, variant["changes"]), claims)
        link.verify_junctions(spec, name, queries[name][0])
    data = dict(
        freeze=lock,
        snapshot=spec["snapshot"],
        atlas=summary(read(root / "atlas/cost.json")),
        evidence=spec.get("evidence", "selected"),
        scope=spec["limits"],
        designs={},
    )
    for k, q in queries.items():
        data["designs"][k] = sample(api, exe, spec, cards, k, q, root, bpe)
        save(root / "report.json", data)
    data["changes"] = edits(exe, spec, cards, queries, root, bpe, api)
    wire = []
    started = perf_counter()
    data["rejected"] = denials(exe, spec, cards, queries, wire=wire)
    costs = [
        dict(group="solver", **api.cost(wire[i : i + 2], bpe))
        for i in range(0, len(wire), 2)
    ]
    data["control_cost"] = dict(
        seconds_with_local_checks=perf_counter() - started,
        **summary(dict(startup_s=0, calls=costs))["solver"],
    )
    assert lock == digest(exe, inputs, api)
    data["elapsed_s"] = perf_counter() - start
    data["same_freeze"] = True
    data["all_readbacks_pass"] = all(
        all(
            item["checks"][k] == "PASS"
            for k in ("l2", "geometry", "cam", "M09", "M10", "M11")
        )
        for item in [*data["designs"].values(), *data["changes"].values()]
    )
    save(root / "report.json", data)
    return data


def enc_brief(root, report):
    import json

    packages = {}
    for name, value in report["designs"].items():
        unresolved = [k for k, v in value["checks"].items() if v != "PASS"]
        folder = root / name / "package"
        packages[name] = dict(
            revision=value["revision"],
            path=str(folder),
            parts=value["parts"],
            nets=value["nets"],
            independent="PASS" if not unresolved else unresolved,
            next=["python", "-B", "experiments/composition.py", "--audit", str(folder)],
        )
    return json.dumps(
        dict(
            artifacts=packages,
            report=str(root / "report.json"),
            risk=report["scope"],
            production=False,
            measured=False,
            qualified=False,
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
