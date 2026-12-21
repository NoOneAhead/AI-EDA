"""Independent source-to-output checks and reproducible Atlas composition experiments."""

from copy import deepcopy
import csv
from pathlib import Path
from time import perf_counter

from common_024 import read, run, save, sha
import atlas_link as link
import module_trials as trials
import hardware_037


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_ref = {row["ref"]: row for row in rows}
    assert len(by_ref) == len(rows)
    return by_ref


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
        assert all(row["witness"] == "same_group" for row in card["ports"].values())
        geom = card["geometry"]
        files = {k: origin[k]["sha256"] for k in ("board", "schematic")}
        files["project"] = geom["project"]["sha256"]
        assert files == src["files_sha256"] and geom["project"]["state"] == "read"
        assert geom["board"]["tracks"]["min_um"] >= board["line"]
        origins[alias] = files
        if "branch" in choice:
            refs = [(choice["branch"], choice["id"])]
        else:
            dest = choice.get("extend") or choice["instance"]["id"]
            target = choice.get("target", dest + "_" + choice["part"])
            names = {n for group in choice.get("mux", []) for n in group["nets"]}
            if names and choice.get("providers"):
                (target,) = [
                    ref for ref, row in bom.items() if row["part"] == src["mpn"]
                ]
            pins = {
                pin: src["bind"][port["net"]]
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
            assert (
                positions[target]["bind"][pad]
                == flat[target + "." + pad]
                == sheet[(target, pad)]["net"]
                == name
            )
    return dict(
        sources=origins,
        verified_terminals=len(seen),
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


def denials(exe, spec, cards, queries):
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

    reject("same_value_other_mpn", cards["negative"])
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

    # Exercise the solver independently of the projection filters.
    for key in ("reused_pin", "unmet_line_rule", "bad_driver"):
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
        reply = run(q, strict=False, exe=exe)
        assert not reply.get("ok") and not reply.get("written"), (
            key,
            reply.get("status"),
        )
        rejected[key] = reply.get("error") or reply.get("failure") or reply.get("holds")
        assert rejected[key], (key, reply)
    for key, ctl in spec.get("control_changes", {}).items():
        bad = trials.patched(queries[ctl["case"]][0], ctl["changes"])
        reply = run(bad, strict=False, exe=exe)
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
        pullups=audit.get("attachment", {}).get("pullups", {}),
        evidence_scope=audit["scope"],
        source_check_s=perf_counter() - start,
        unverified=ans["evidence_gaps"],
        cold=cold,
        **derived,
    )
    save(folder / "audit.json", stats)
    return stats


def edits(exe, spec, cards, queries, root, bpe, api):
    plan = spec["edit"]
    old, new = plan["from"], plan["to"]
    before, after = queries[old][0], queries[new][0]
    changes = [
        dict(op="add", instance=row)
        for row in after["brief"]["instances"]
        if row not in before["brief"]["instances"]
    ]

    def compare(old, new, changes):
        assert changes and trials.patched(queries[old][0], changes) == queries[new][0]
        row = trials.exchange(
            exe, root / old, root / new, dict(changes=changes), bpe, api
        )
        cold = root / new / "edit/cold"
        row["physical_revision"] = read(cold / "receipt.json")["physical_revision"]
        row["difference"] = difference(root / old / "package", cold)
        assert row["restored"] == read(root / old / "package/receipt.json")["revision"]
        assert (
            row["physical_revision"]
            == read(root / new / "package/receipt.json")["revision"]
        )
        check_projection(spec, new, cards, cold, queries[new][1])
        return row

    edit = compare(old, new, changes)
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
    out = dict(add=edit, shift=result)
    for case, delta in spec.get("derived", {}).items():
        out[case] = compare(delta["from"], case, delta["changes"])
    return out


def experiment(api, exe, root, atlas, inputs, python=None):
    start = perf_counter()
    spec = read(inputs / "selection.json")
    platform = read(inputs / "platform.json")
    assert root and not root.exists()
    names = [*spec["cases"], *spec.get("derived", {})]
    assert len(names) == len({name.lower() for name in names})
    assert set(names).isdisjoint({"shift", "add", "atlas"})
    assert all(k.isascii() and k.isidentifier() for k in (*names, *spec["sources"]))
    lock = digest(exe, inputs, api)
    save(root / "freeze.json", lock)
    bpe = hardware_037.tokenizer()
    cards = link.collect(atlas, spec, root / "atlas", bpe, platform["common"], python)
    queries = {k: link.project(platform, spec, cards, k) for k in spec["cases"]}
    for name, variant in spec.get("derived", {}).items():
        assert variant["from"] in spec["cases"]
        before, claims = queries[variant["from"]]
        queries[name] = (trials.patched(before, variant["changes"]), claims)
    data = dict(
        freeze=lock,
        snapshot=spec["snapshot"],
        atlas=summary(read(root / "atlas/cost.json")),
        scope=spec["limits"],
        designs={},
    )
    for k, q in queries.items():
        data["designs"][k] = sample(api, exe, spec, cards, k, q, root, bpe)
        save(root / "report.json", data)
    data["changes"] = edits(exe, spec, cards, queries, root, bpe, api)
    data["rejected"] = denials(exe, spec, cards, queries)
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
    print(enc_brief(root, data))
    assert data["all_readbacks_pass"]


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
