"""Independently map the regulated fixture onto actual force and return pads."""

from itertools import product
from math import fsum, isclose, isfinite


def close(a, b, tol=1e-10):
    assert isfinite(a) and isfinite(b) and isclose(a, b, rel_tol=1e-10, abs_tol=tol), (
        a,
        b,
    )


def verify_injections(
    t, recorded, cards, nets, values, passive, amps, taps, sinks, heat
):
    """Recover connector, passive and active pad currents from nodal voltages.

    The independent solver eliminates ideal amplifier outputs. Recover each
    delivered current from downstream demand, without using branch measurements.
    """
    from collections import defaultdict
    from module_transfer import _device, _outputs

    expected = defaultdict(float)
    dc = {key: float(value.real) for key, value in values.items()}
    ports = t["rail_screen"]["ports"]

    def stamp(pair, amps):
        expected[pair[0]] += amps
        expected[pair[1]] -= amps

    for part, p, n, kind, resistance, _ in passive:
        if kind != "R" or p in taps or n in taps:
            continue
        a, b = (f"{part}.{pin['number']}" for pin in cards[part]["pins"])
        assert (nets[a], nets[b]) == (p, n)
        current = (dc[p] - dc[n]) / resistance
        stamp((a, b), -current)
        heat[a] = heat[b] = current**2 * resistance / 2

    source = t["input"]
    stamp(ports[source], (t["bias_v"] - dc[source]) / t["source_ohm"])
    for net, row in _outputs(t).items():
        stamp(ports[net], -dc[net] / row["load_ohm"])

    seen = set()
    for part in sorted({stage["id"].split("/")[0] for stage in amps}):
        pkg = cards[part]
        pins = {p["name"]: f"{part}.{p['number']}" for p in pkg["pins"]}
        branches = _device(pkg["mpn"])[0]["branches"]
        (iq,) = [b for b in branches if b["type"] == "load"]
        supply, ground = pins[iq["p"]], pins[iq["n"]]
        rail = nets[supply]
        assert nets[ground] == "GND" and rail in taps
        total = iq["value"]
        delivered = 0.0
        for b in branches:
            if b["type"] != "amp":
                continue
            seen.add(part + "/" + b["suffix"])
            out = pins[b["p"]]
            node = nets[out]
            assert pins[b["n"]] == ground and node not in taps and node != "GND"
            draw = -fsum(v for pin, v in expected.items() if nets[pin] == node)
            total += max(0.0, draw)
            delivered += draw * dc[node]
            stamp((out, ground), draw)
        sinks[(supply, ground)] = (rail, total)
        heat[ground] = total * dc[rail] - delivered
        assert heat[ground] >= -1e-12
    assert seen == {stage["id"] for stage in amps}
    readback = recorded["bias_injections_a"]
    assert all(p in expected and 0 < abs(i) <= 10 for p, i in readback.items())
    for pin, target in expected.items():
        close(readback.get(pin, 0), target, 1e-11)
    for node in {nets[p] for p in readback}:
        close(fsum(i for p, i in readback.items() if nets[p] == node), 0, 1e-10)


def verify_loads(
    t, recorded, cards, nets, roles, volts, passive, rails, *, values, amps
):
    from module_transfer import _device, _outputs

    s = t["rail_screen"]
    assert (
        set(s) - {"spread"} == {"ports", "h_w_m2k", "pitch_um", "basis"}
        and s["basis"].strip()
    )
    assert type(s.get("spread", False)) is bool
    assert 0 < len(s["basis"].encode()) <= 256
    ports = set(t.get("rail_load_ma", {}))
    fields = {"loads", "watts", "headroom_mv", "scope"}
    if "input" in t:
        ports |= {t["input"], *_outputs(t)}
        fields.add("bias_injections_a")
    assert s["ports"].keys() == ports
    assert set(recorded) == fields and recorded["scope"]
    taps, sinks, heat, margin = {}, {}, {}, {}

    def plug(hi, lo, net):
        assert nets[hi] == net and nets[lo] == "GND" and net != "GND"
        ref = hi.split(".")[0]
        assert (
            ref == lo.split(".")[0] and cards[ref]["parameters"]["type"] == "connector"
        )

    for pad, role in roles.items():
        if role.startswith("source("):
            group = pad.split(".")[0]
            (ret,) = [
                p
                for p, v in roles.items()
                if v == "ground" and p.split(".")[0] == group
            ]
            rail = nets[pad]
            plug(pad, ret, rail)
            assert rail not in taps
            taps[rail] = [pad, ret]
    for rail, details in rails.items():
        part = details["id"]
        card = cards[part]
        labels = {p["name"]: f"{part}.{p['number']}" for p in card["pins"]}
        (branch,) = _device(card["mpn"])[0]["branches"]
        assert branch["type"] == "ldo" and rail not in taps
        feed = details["input"]
        pi, po, ret = (labels[branch[name]] for name in ("cp", "p", "n"))
        assert (nets[pi], nets[po], nets[ret]) == (feed, rail, "GND")
        taps[rail] = [po, ret]
        margin[pi] = details["headroom_mv"]
        heat[ret] = details["loss_mw"] / 1000
        sinks[(pi, ret)] = (feed, details["modeled_ma"] / 1000 + branch["iq"])
    if "input" in t:
        verify_injections(
            t, recorded, cards, nets, values, passive, amps, taps, sinks, heat
        )
    for part, a, b, kind, value, _ in passive:
        if kind == "C" or ("input" in t and a not in taps and b not in taps):
            continue
        assert kind == "R" and ((a == "GND") != (b == "GND"))
        rail = a if b == "GND" else b
        pair = tuple(
            sorted(
                (f"{part}.{pin['number']}" for pin in cards[part]["pins"]),
                key=lambda k: nets[k] == "GND",
            )
        )
        assert len(pair) == 2 and [nets[p] for p in pair] == [rail, "GND"]
        for pad in pair:
            heat[pad] = volts[rail] ** 2 / value / 2
        sinks[pair] = (rail, volts[rail] / value)
    for rail, (hi, lo) in s["ports"].items():
        plug(hi, lo, rail)
        if rail not in t.get("rail_load_ma", {}):
            assert rail not in taps
            continue
        assert rail in rails
        if t["rail_load_ma"][rail]:
            sinks[(hi, lo)] = (rail, t["rail_load_ma"][rail] / 1000)
    for key, expected in (("watts", heat), ("headroom_mv", margin)):
        assert expected.keys() == recorded[key].keys()
        for name, amount in expected.items():
            close(recorded[key][name], amount)
    assert len(recorded["loads"]) == len(sinks)
    for row in recorded["loads"]:
        assert set(row) == {"source", "sink", "amps", "voltage_v"}
        rail, current = sinks.pop(tuple(row["sink"]))
        assert row["source"] == taps[rail] and 0 < current <= 10
        close(row["amps"], current)
        close(row["voltage_v"], volts[rail])
    assert not sinks


def verify_review(d, src, review, receipt):
    assert d["source"] == src["source"] == dict(receipt["design_spec"], detail=True)
    spec = d["source"]
    user = receipt["execution"]["brief"]["electrical"]
    assert user == spec["electrical"] and spec["op"] == "module_assembly"
    setup = user["rail_screen"]
    common = receipt["execution"]["common"]
    assert common == spec["common"]
    model = spec["transfer"]["rail_screen"]
    grid, h = setup["pitch_um"], setup["h_w_m2k"]
    assert grid == sorted(set(grid), reverse=True) and 2 <= len(grid) <= 4
    assert h == sorted(set(h)) and 1 <= len(h) <= 2 and all(0.1 <= v <= 500 for v in h)
    board = d["board"]
    w, height = board["size"]
    stats = review["power"]
    limit = common["max_temperature_rise_c"]
    drop = common["dc_path_drop_fraction_max"]
    results = stats["cases"]
    for (film, pitch), row in zip(product(h, grid), results, strict=True):
        assert row["index"] == h.index(film) * len(grid) + grid.index(pitch)
        assert (
            type(pitch) is int
            and 100 <= pitch <= 1500
            and pitch % 2 == w % pitch == height % pitch == 0
            and (w // pitch) * (height // pitch) * len(board["copper"]) <= 300000
        )
        c = row["conditions"]
        assert c == dict(
            pitch_um=pitch,
            h_w_m2k=film,
            ambient_c=common["ambient_c"][1],
            watts=model["watts"],
            loads=model["loads"],
            basis=setup["basis"],
            heat_model="slices",
            plane_refinement=2,
            max_rise_c=limit,
            max_drop_fraction=drop,
            **{k: model[k] for k in ("bias_injections_a",) if k in model},
        )
        result = row["solved"]
        assert (
            result["board"] == d["key"] and result["max_rise_k"] == row["rise_k"] >= 0
        )
        assert all(
            result[k] == c[k]
            for k in ("heat_model", "plane_refinement", "pitch_um", "basis")
        )
        assert (
            result["mesh_qualified"]
            is result["measured"]
            is result["qualified"]
            is False
        )
        assert (
            row["converged"] is result["converged"] and abs(result["balance_w"]) < 1e-6
        )
        (x, y), layer, temperature = result["hotspot"]
        assert 0 < x < w and 0 < y < height and 1 <= layer <= len(board["copper"])
        assert x % pitch == y % pitch == pitch // 2
        close(temperature, row["rise_k"] + c["ambient_c"], 1e-7)
        close(result["thermal_margin_k"], limit - row["rise_k"])
        losses, headroom, gaps = [], [], []
        for load, point in zip(c["loads"], result["terminals"], strict=True):
            assert load["source"] == point["source"] and load["sink"] == point["sink"]
            dv = point["feed_mv"] + point["return_mv"]
            losses.append(dv * load["amps"] / 1000)
            close(point["actual_v"], load["voltage_v"] - dv / 1000)
            gaps.append(1000 * load["voltage_v"] * drop - abs(dv))
            close(point["drop_margin_mv"], gaps[-1])
            start = point["sink"][0]
            if start in model["headroom_mv"]:
                headroom.append(model["headroom_mv"][start] - dv)
        assert len(headroom) == len(model["headroom_mv"])
        from module_heat import bias_work

        losses.append(bias_work(c, result))
        close(result["copper_w"], fsum(losses), 1e-8)
        close(row["headroom_mv"], min(headroom))
        close(row["drop_margin_mv"], min(gaps))
        within = row["converged"] and row["rise_k"] <= limit and min(gaps) >= 0
        assert result["ok"] is within
        assert row["ok"] is (within and min(headroom) >= 0)
        assert row["status"] == (
            "regulation_lost"
            if row["converged"] and min(headroom) < 0
            else result["status"]
        )
        if row["converged"]:
            assert result["status"] == ("screened" if within else "limit_exceeded")
        else:
            assert result["status"] in ("not_converged", "outside_thermal_domain")
    ok = all(r["ok"] for r in results)
    fail = any(r["converged"] and not r["ok"] for r in results)
    hottest = max(results, key=lambda r: r["rise_k"])
    summary = dict(
        hottest=dict(
            index=hottest["index"],
            pitch_um=hottest["conditions"]["pitch_um"],
            h_w_m2k=hottest["conditions"]["h_w_m2k"],
        ),
        status="screened" if ok else "FAIL" if fail else "UNKNOWN",
        cases=len(results),
        max_rise_k=max(r["rise_k"] for r in results),
        limit_k=limit,
        minimum_drop_margin_mv=min(r["drop_margin_mv"] for r in results),
        minimum_headroom_mv=min(r["headroom_mv"] for r in results),
        qualified=False,
        mesh_qualified=False,
    )
    assert summary == stats["rail_screen"] == receipt["power"]["rail_screen"]
    assert stats["ok"] is ok and receipt["power"]["ok"] is ok
    if (
        receipt.get("schema") == "ReviewBranch/1"
        and receipt.get("moves")
        and "shifts" in receipt["moves"][-1]
    ):
        assert receipt["power"] == stats
    else:
        assert receipt["power"]["cases"] == len(results)
        assert receipt["power"]["max_rise_k"] == summary["max_rise_k"]
    assert (receipt.get("engineering_hold") is None) is ok
    assert receipt["holds"] == review["holds"] == ([] if ok else ["power_or_thermal"])


def inputs():
    import module_layers as layers
    import module_supply as supply
    import module_trials as trials
    from copy import deepcopy

    catalog = supply.inputs()[0]
    change = layers.constraints

    def supply_board(name="sources", stack=4, load=None, *, fine=False, spread=False):
        q = deepcopy(catalog[name])
        q["brief"]["layers"] = stack
        f = q["brief"]["electrical"]
        rails = f["rail_load_ma"]
        if load is not None:
            rails["V33"] = load
        pair = ["header_J.2", "header_J.4"]
        ports = (
            dict(V33=["header_J.1", "header_J.3"], REF=pair)
            if len(rails) == 2
            else {next(iter(rails)): pair}
        )
        s = f["rail_screen"] = dict(
            ports=ports,
            pitch_um=[1000, 500, 250, 200] if fine else [1000, 500],
            h_w_m2k=[5, 10] if fine else [10],
            basis="Assumed uniform film coefficient on both faces. Fixed full load. No enclosure data.",
        )
        if spread:
            s["spread"] = True
        return q

    cases = {
        "two_low": supply_board(stack=2, load=10),
        "two_full": supply_board(stack=2),
        "outside": supply_board(stack=2, load=250),
        "single": supply_board("single"),
        "precision": supply_board("precision"),
        "shunt": supply_board("shunt", load=40),
        "shunt_two": supply_board("shunt", stack=2, load=10),
        "literal": supply_board("literal", load=25),
    }
    cases["tight_drop"] = deepcopy(cases["two_low"])
    cases["tight_drop"]["common"]["dc_path_drop_fraction_max"] = 1e-5
    edits = {}

    def edit(key, parent, **kw):
        edits[key] = (parent, change(**kw))
        cases[key] = trials.patched(cases[parent], edits[key][1])

    edit("two_next", "two_low", electrical=dict(rail_load_ma={"V33": 12, "REF": 5}))
    edit("four_low", "two_low", layers=4)
    for entry, inner in [(37, 35), (46, 70)]:
        edit(
            "single_" + str(entry),
            "single" if entry == 37 else "single_37",
            copper_um=[70, inner, inner, 70],
            laminate_entry=entry,
        )
    select = deepcopy(cases["single_46"]["brief"]["electrical"]["rail_screen"])
    edit(
        "single_wide",
        "single_46",
        electrical=dict(rail_screen=dict(select, spread=True)),
    )
    for tag, wide in (("standard", False), ("wide", True)):
        q = cases[tag] = supply_board(fine=True, spread=wide)
        for entry, inner in [(37, 35), (46, 70)]:
            cases[tag + "_" + str(entry)] = layers.change(
                q, copper_um=[70, inner, inner, 70], laminate_entry=entry
            )
    misses = {
        "mismatched": ("single_37", change(laminate_entry=46), "E_MODULE_BOARD"),
        "thin": ("single_37", change(layers=2), "E_MODULE_BOARD"),
    }
    for key, wrong in {
        "single_pitch": {"pitch_um": [500]},
        "equal": {"pitch_um": [500, 500]},
        "inexact": {"pitch_um": [500, 300]},
        "cells": {"pitch_um": [500, 100]},
        "film": {"h_w_m2k": [5, 5]},
        "unsupported": {"watts": {"ldo_U2.2": 0}},
        "basis": {"basis": "  "},
        "port": {"ports": {"V33": ["header_J.1", "header_J.4"]}},
        "not_connector": {"ports": {"V33": ["ldo_U2.5", "header_J.4"]}},
        "return": {"ports": {"V33": ["header_J.2", "inlet_J1.2"]}},
        "missing": {"ports": {}},
    }.items():
        misses[key] = (
            "single",
            change(electrical={"rail_screen": dict(select, **wrong)}),
            "E_MODULE_MODEL",
        )
    two = cases["two_low"]["brief"]["electrical"]["rail_screen"]
    misses["spread"] = (
        "two_low",
        change(electrical={"rail_screen": dict(two, spread=True)}),
        "E_MODULE_MODEL",
    )
    holds = {
        key: ("two_low", change(electrical=dict(rail_load_ma={"V33": load, "REF": 5})))
        for key, load in (("two_full", 80), ("outside", 250))
    }

    def change_inlet(volts):
        inlet = dict(
            id="supply",
            mpn="TSW-102-07-G-D",
            bind={"1": "VIN", "2": "GND", "3": "-", "4": "GND"},
            roles={"1": f"source({volts}V)", "2": "ground"},
        )
        return [
            dict(op="remove", id="inlet"),
            dict(op="add", instance=inlet),
            *change(layers=2),
        ]

    for name, level, group in (("margin", "3.802", edits), ("lost", "3.801", holds)):
        group[name] = ("precision", change_inlet(level))
        cases[name] = trials.patched(cases["precision"], group[name][1])
    misses["undervoltage"] = ("precision", change_inlet("3.799"), "E_MODULE_POWER")
    for original, project in BASELINE.items():
        q = cases[original] = deepcopy(cases[project])
        screening = q["brief"]["electrical"].pop("rail_screen")
        edits[project] = (original, change(electrical={"rail_screen": screening}))
    for name, (parent, changes) in {**edits, **holds}.items():
        assert trials.patched(cases[parent], changes) == cases[name]
    return cases, edits, misses, holds


BASELINE = {"base_two": "two_low", "base_one": "single", "base_shunt": "shunt"}

WIDEN = (
    ("standard", "wide"),
    ("standard_37", "wide_37"),
    ("standard_46", "wide_46"),
    ("single_46", "single_wide"),
)


def compare_profiles(folder):
    from common_024 import read
    from reinforcement_054 import replay_profiles

    rows = {}
    for a, b in WIDEN:
        x, y = (read(folder / k / "package/source.json") for k in (a, b))
        assert x["board"] == y["board"] and x["schematic"] == y["schematic"]
        assert x["source"]["transfer"] == y["source"]["transfer"]
        trace = y["cleanup"]["surface"]["spread"]
        assert (
            len(trace["actions"]) <= 4 and len(trace["actions"]) <= trace["tried"] <= 12
        )
        replay_profiles(
            x["board"],
            x["routes"],
            y["routes"],
            trace,
            y["source"]["transfer"]["rail_screen"],
        )
        assert "spread" not in x["cleanup"]["surface"]
        assert bool(trace["actions"]) == (x["routes"] != y["routes"])
        pins = [v["pin"] for v in trace["actions"]]
        assert (
            read(folder / b / "build.json")["reply"]["surface_estimate"]["spread_pads"]
            == pins
        )
        ra, rb = (read(folder / k / "package/receipt.json") for k in (a, b))
        assert ra["revision"] != rb["revision"]
        assert bool(pins) == (
            ra["entries"]["cam/manifest.json"] != rb["entries"]["cam/manifest.json"]
        )
        rows[b] = dict(
            parent=a,
            pins=pins,
            change_k=rb["power"]["max_rise_k"] - ra["power"]["max_rise_k"],
        )
    return rows


def rejected(folder, api, holds, exe=None):
    from common_024 import read
    from module_trials import _reject_preview

    frozen = read(folder / "freeze.json")["frozen"]
    for key, (name, changes) in holds.items():
        base = folder / name
        rev = read(base / "package/receipt.json")["revision"]
        step = {"from": rev, "changes": changes}
        out = folder / "refused" / (key + ".json")
        _reject_preview(base, step, out, frozen, api, exe, target=folder / key)
        log = read(out)
        assert log["rejected"]["candidate"]["rail_screen"]["status"] == (
            "UNKNOWN" if key == "outside" else "FAIL"
        )
        assert (
            log["opened"]["rail_screen"]
            == log["current"]["rail_screen"]
            == read(base / "build.json")["reply"]["rail_screen"]
        )
        assert any(not row["ok"] for row in log["audit"]["diagnostic"]["cases"])


def review_cases(folder, cases, edits, *, baseline=BASELINE):
    from common_024 import read

    outcomes = {}
    for key, q in cases.items():
        base = folder / key
        reply = read(base / "build.json")["reply"]
        pkg = base / "package"
        d, src, r, i = (
            read(pkg / (k + ".json")) for k in ("design", "source", "review", "receipt")
        )
        if key in baseline:
            assert (
                "rail_screen" not in reply
                and "rail_screen" not in d["source"]["transfer"]
            )
            paired = read(folder / baseline[key] / "package/design.json")
            assert all(
                d[f] == paired[f] for f in ("schematic", "board", "routes", "key")
            )
            continue
        verify_review(d, src, r, i)
        assert dict(books=[], **q) == i["execution"]
        brief = reply["rail_screen"]
        assert brief == i["power"]["rail_screen"]
        assert reply["written"] and reply["independent_review"] == "UNKNOWN"
        assert not any(reply[k] for k in ("qualified", "measured", "production"))
        ok = brief["status"] == "screened"
        assert reply["ok"] is ok
        assert reply["status"] == ("review_only" if ok else "structure_only")
        assert reply["risk"] == ("application_unverified" if ok else "engineering_hold")
        if not ok:
            assert reply["engineering_hold"] == i["engineering_hold"]
            assert (
                i["engineering_hold"]["manifest"] == i["entries"]["cam/manifest.json"]
            )
            assert reply["holds"] == i["holds"]
        if key in edits:
            log = read(base / "edit/session.json")
            parent = read(folder / edits[key][0] / "build.json")["reply"].get(
                "rail_screen"
            )
            assert all(
                log[label].get("rail_screen") == parent
                for label in ["opened", "restored"]
            )
            assert all(
                log[label]["rail_screen"] == brief
                for label in ["preview", "committed", "cold"]
            )
            assert log["preview"]["impact"]["rail_screen"] == dict(
                before=parent, after=brief
            )
            if key == "two_next":
                assert log["preview"]["impact"]["routes_unchanged"]
                assert not any(
                    f.startswith("cam/")
                    for f in log["preview"]["impact"]["artifacts"]["changed"]
                )
        outcomes[key] = brief["status"]
    if {"margin", "lost"} <= cases.keys():
        good, bad = (
            read(folder / k / "package/design.json") for k in ("margin", "lost")
        )
        assert good["board"] == bad["board"] and good["routes"] == bad["routes"]
        for key, expected in (("margin", "screened"), ("lost", "regulation_lost")):
            rows = read(folder / key / "package/review.json")["power"]["cases"]
            assert all(
                row["status"] == expected and row["solved"]["ok"] for row in rows
            )
            assert all((row["headroom_mv"] > 0) == (key == "margin") for row in rows)
            assert all(abs(row["headroom_mv"]) < 1 for row in rows)
    return outcomes


def study(folder, api, exe, before):
    import module_ranges as ranges
    from common_024 import read

    cases, edits, misses, holds = inputs()
    prior = api.fingerprint(before)
    assert prior["library_json"] == api.fingerprint(exe)["library_json"]
    ranges.execute(
        folder,
        api,
        exe,
        cases,
        edits,
        misses,
        rail_grid=True,
        holds=holds,
        before=prior,
    )
    ranges.compare_cost(folder, api, cases, BASELINE, "rail_screen", exe, before)
    rejected(folder, api, holds, exe)
    assert read(folder / "freeze.json")["frozen"] == api.fingerprint(exe)
    motions(folder, api, exe)
    references(folder, api, exe)
    return audit(folder, api)


def audit(folder, api):
    import json
    import module_ranges as ranges
    from common_024 import read, enc

    cases, edits, misses, holds = inputs()
    assert read(folder / "freeze.json")["holds"] == json.loads(enc(holds))
    proof = ranges.verify(folder, api, cases, edits, misses)
    measured = ranges.compare_cost(folder, api, cases, BASELINE, "rail_screen")
    assert measured["before"] == read(folder / "freeze.json")["before"]
    proof["outcomes"] = review_cases(folder, cases, edits)
    proof["widening"] = compare_profiles(folder)
    rejected(folder, api, holds)
    proof["controls"] = len(misses) + len(holds)
    proof["tampering"] = mutations(folder, cases)
    proof["local"] = motions(folder, api)
    proof["reference"] = references(folder, api)
    return proof


def witness_grid(folder):
    """Include every stack's worst case and the finest grid at the lower film coefficient."""
    from common_024 import read

    for key in (
        "two_full",
        "shunt_two",
        "shunt",
        "standard",
        "wide",
        "standard_37",
        "wide_37",
        "standard_46",
        "wide_46",
    ):
        rows = read(folder / key / "package/review.json")["power"]["cases"]
        worst = max(rows, key=lambda r: r["rise_k"])["index"]
        fine = min(
            rows,
            key=lambda r: (r["conditions"]["h_w_m2k"], r["conditions"]["pitch_um"]),
        )["index"]
        for idx in sorted({worst, fine}):
            yield (
                key,
                idx,
                (8, 16, 32)
                if key in ("standard_37", "wide_37", "wide", "wide_46", "two_full")
                else (8,),
            )


def check_mixed_nominal(expected, actual):
    """Mixed-case inputs round-trip through JSON. Retain the deltas to the original solve."""
    assert expected.keys() == actual.keys()
    tolerances = {
        "copper_w": 1e-8, "balance_w": 1e-7, "max_rise_k": 1e-6, "thermal_margin_k": 1e-6
    }
    for key, value in expected.items():
        if key == "terminals":
            for a, b in zip(value, actual[key], strict=True):
                assert a.keys() == b.keys()
                for field, target in a.items():
                    if field in ("feed_mv", "return_mv", "drop_margin_mv"):
                        assert abs(target - b[field]) < 1e-6
                        if field == "drop_margin_mv":
                            assert (target >= 0) == (b[field] >= 0)
                    elif field == "actual_v":
                        assert abs(target - b[field]) < 1e-9
                    else:
                        assert target == b[field], field
        elif key == "hotspot":
            assert value[:2] == actual[key][:2] and abs(value[2] - actual[key][2]) < 1e-6
        elif key in tolerances:
            assert abs(actual[key] - value) < tolerances[key]
        else:
            assert value == actual[key], key
    assert expected["converged"] and actual["converged"]
    assert max(abs(x["balance_w"]) for x in (actual, expected)) < 1e-7
    assert (actual["thermal_margin_k"] >= 0) == (expected["thermal_margin_k"] >= 0)
    return actual["max_rise_k"] - expected["max_rise_k"]


def reference_files(folder, key, index, mesh, edited):
    tag = f"{key}-{'edit-' if edited else ''}{index}"
    if mesh is not None:
        tag += f"-{mesh['pitch_um']}-{mesh['plane_refinement']}"
    out = folder / "loss" / (tag + ".json")
    return out, out.with_suffix(".json.gz")


def reference_point(folder, key, index, counts, api, exe=None, *, mesh=None, edited=False):
    from common_024 import read, enc, save, sha
    from hashlib import sha256
    from math import prod
    from module_heat import solve
    import gzip
    import hardware_037
    import json

    pkg = folder / key / "package"
    parent = None
    if edited:
        from carrier_physical_061 import package

        parent = package(pkg)[2]
        pkg = folder / key / "edit/cold"
        package(pkg, parent=parent)
    d = read(pkg / "design.json")
    row = read(pkg / "review.json")["power"]["cases"][index]
    mixed_nominal = mesh is None and "conditions" not in row
    if mesh is None:
        if "conditions" in row:
            conditions = row["conditions"]
        else:
            # Mixed-capture reviews store only the index into the routed deck.
            assert row["index"] == index and row["solved"]["board"] == d["key"]
            conditions = d["mixed_cases"]["cases"][index]["conditions"]
        q = dict(op="rail_audit", board=d["board"], routes=d["routes"], conditions=conditions)
    else:
        from module_heat import request
        assert mesh["index"] == index and row["index"] == index
        q = request(d, index, mesh)
        assert sha256(enc(q)).hexdigest() == mesh["input_sha256"]
    q["joule_map"] = True
    out, loss = reference_files(folder, key, index, mesh, edited)
    if exe:
        live, stats = api.measure(exe, q, None, hardware_037.tokenizer())
        m = live.pop("joule_map")
        if mesh is None and not mixed_nominal:
            assert live == row["solved"]
        loss.parent.mkdir(exist_ok=True, parents=True)
        loss.write_bytes(gzip.compress(enc(m), compresslevel=5, mtime=0))
        record = dict(
            input_sha256=sha256(enc(q)).hexdigest(),
            case=index,
            receipt_sha256=sha(pkg / "receipt.json"),
            revision=read(pkg / "receipt.json")["revision"],
            loss_sha256=sha(loss),
            cost=stats,
        )
        if mesh is not None or mixed_nominal:
            record["solved"] = live
    else:
        record = read(out)
    if mixed_nominal:
        check_mixed_nominal(row["solved"], record["solved"])
        row = dict(solved=record["solved"])
    if mesh is not None:
        solved = record["solved"]
        assert solved["board"] == d["key"] and solved["converged"]
        for field in ("hotspot", "max_rise_k", "pitch_um", "plane_refinement", "balance_w"):
            assert solved[field] == mesh[field], field
        row = dict(solved=solved)
    assert (
        record["input_sha256"] == sha256(enc(q)).hexdigest() and record["case"] == index
    )
    assert record["receipt_sha256"] == sha(pkg / "receipt.json")
    assert (
        record["loss_sha256"] == sha(loss)
        and record["revision"] == read(pkg / "receipt.json")["revision"]
    )
    audit = json.loads(gzip.decompress(loss.read_bytes()))
    assert prod(audit["shape"]) == len(audit["watts"]) <= 300000
    result = dict(row["solved"], joule_map=audit)
    rows = [solve(pkg, q, result, n, parent=parent) for n in counts]
    if exe:
        save(out, dict(record, rows=rows))
    saved = read(out)
    for old, new in zip(saved["rows"], rows, strict=True):
        for k in (
            "revision",
            "board",
            "trial_board",
            "subdivisions",
            "pitch_um",
            "hotspot",
            "same_cell",
            "within_rise_limit",
        ):
            assert old[k] == new[k], (key, index, k)
        for k in ("peak_k", "delta_k", "device_w", "copper_w", "balance_w"):
            close(old[k], new[k], 1e-7)
    first = rows[0]
    assert first["subdivisions"] == 8
    status = (
        "matched" if first["same_cell"] and abs(first["delta_k"]) < 1e-5 else "UNKNOWN"
    )
    return dict(
        key=key,
        index=index,
        same_discretization=status,
        peak_k=first["peak_k"],
        delta_k=first["delta_k"],
        balance_w=max(abs(x["balance_w"]) for x in rows),
        integration_k=[x["peak_k"] for x in rows],
        measured=False,
        qualified=False,
    )


def sensitivity(folder, api, exe=None):
    """Fixed artwork at constant nominal thickness. No manufactured stack claim."""
    from common_024 import read, enc, save, sha
    from copy import deepcopy
    from hashlib import sha256
    import hardware_037

    path = folder / "sensitivity.json"
    history = {} if exe else read(path)
    points = {}
    names = []
    for key in ("two_full", "wide"):
        pkg = folder / key / "package"
        d = read(pkg / "design.json")
        rows = read(pkg / "review.json")["power"]["cases"]
        base = next(
            r["conditions"]
            for r in rows
            if r["conditions"]["h_w_m2k"] == 10 and r["conditions"]["pitch_um"] == 500
        )
        receipt = sha(pkg / "receipt.json")
        pair = key == "two_full"
        for pitch in (500, 250):
            for outer in (35,) if pair else (35, 70, 105):
                board = deepcopy(d["board"])
                assert set(board["copper"]) == {35}
                board["copper"][0] = board["copper"][-1] = outer
                core = board["dielectric"]
                core[len(core) // 2] -= 2 * (outer - 35)
                assert min(core) > 0
                assert sum(board["copper"] + core) == sum(
                    d["board"]["copper"] + d["board"]["dielectric"]
                )
                query = dict(
                    op="rail_audit",
                    board=board,
                    routes=d["routes"],
                    conditions=dict(base, pitch_um=pitch),
                )
                if pair:
                    query["foil_sensitivity_um"] = [70, 105]
                name = f"{key}-{pitch}-{outer}"
                names.append(name)
                digest = sha256(enc(query)).hexdigest()
                if exe:
                    result, cost = api.measure(
                        exe, query, None, hardware_037.tokenizer()
                    )
                    history[name] = dict(
                        key=key,
                        outer_um=outer,
                        dielectric_um=core,
                        request_sha256=digest,
                        receipt_sha256=receipt,
                        result=result,
                        cost=cost,
                        physical_revision=outer == 35,
                        qualified=False,
                        measured=False,
                    )
                r = history[name]
                assert r["request_sha256"] == digest and r["receipt_sha256"] == receipt
                assert (
                    r["key"] == key
                    and r["outer_um"] == outer
                    and r["dielectric_um"] == core
                )
                assert r["physical_revision"] == (outer == 35) and not (
                    r["qualified"] or r["measured"]
                )
                x = dict(r["result"])
                assert (
                    x["pitch_um"] == pitch
                    and x["basis"] == base["basis"]
                    and x["converged"]
                )
                assert abs(x["balance_w"]) < 1e-6 and (x["board"] == d["key"]) == (
                    outer == 35
                )
                assert not any(
                    x[k] for k in ("measured", "qualified", "mesh_qualified")
                )
                points[name] = x["max_rise_k"]
                if pair:
                    hypothetical = x.pop("foil_sensitivity")
                    assert (
                        hypothetical["manufacturing"] == "UNKNOWN"
                        and not hypothetical["qualified"]
                        and not hypothetical["measured"]
                    )
                    for foil, trial in zip(
                        (70, 105), hypothetical["rows"], strict=True
                    ):
                        assert (
                            trial["foil_um"] == foil
                            and trial["core_um"] + 2 * foil == 1600
                        )
                        assert trial["converged"] and abs(trial["balance_w"]) < 1e-6
                        close(
                            trial["hotspot"][2],
                            trial["max_rise_k"] + base["ambient_c"],
                            1e-7,
                        )
                        points[f"{key}-{pitch}-{foil}"] = trial["max_rise_k"]
                if outer == 35:
                    for row in rows:
                        if row["conditions"] == query["conditions"]:
                            assert x == row["solved"]
    assert set(names) == set(history)
    if exe:
        save(path, history)
    return points


def references(folder, api, exe=None):
    from common_024 import read

    frozen = read(folder / "freeze.json")["frozen"]
    if exe:
        assert api.fingerprint(exe) == frozen
    foil = sensitivity(folder, api, exe)
    runs = []
    for key, index, counts in witness_grid(folder):
        row = reference_point(folder, key, index, counts, api, exe)
        runs.append(row)
        if exe:
            print(
                key, index, row["same_discretization"], row["integration_k"], flush=True
            )
    if exe:
        assert api.fingerprint(exe) == frozen
    return dict(sensitivity=foil, cam=runs)


def mutations(folder, cases):
    from common_024 import read
    from copy import deepcopy
    import module_readback

    rejected = 0

    def deny(operation):
        nonlocal rejected
        try:
            operation()
        except (AssertionError, KeyError, ValueError):
            rejected += 1
            return
        raise AssertionError("accepted altered rail evidence")

    for key, q in cases.items():
        if key in BASELINE:
            continue
        pkg = folder / key / "package"
        d, src, r, i = (
            read(pkg / (k + ".json")) for k in ("design", "source", "review", "receipt")
        )
        ref = d["source"]["transfer"]["rail_screen"]
        # Keep modified loads mirrored in every design copy checked by the reader.
        for edit in (
            lambda t: t["loads"][0].update(amps=0.1 + t["loads"][0]["amps"]),
            lambda t: t["loads"][-1].update(source=["absent.0", "absent.1"]),
            lambda t: t["loads"][-1].update(sink=["absent.0", "absent.1"]),
            lambda t: t["loads"][0].update(voltage_v=4.98),
            lambda t: t["watts"].update({next(iter(ref["watts"])): 0}),
            lambda t: t.update(headroom_mv={}),
        ):
            v = deepcopy(d)
            item = v["source"]["transfer"]["rail_screen"]
            edit(item)
            receipt = deepcopy(i)
            receipt["design_spec"]["transfer"]["rail_screen"] = item
            deny(lambda: module_readback.inspect(q["brief"], v, receipt))
        if key in ("shunt", "shunt_two"):
            v = deepcopy(d)
            item = v["source"]["transfer"]["rail_screen"]
            item["watts"]["Rtest.1"] += item["watts"].pop("Rtest.2")
            receipt = deepcopy(i)
            receipt["design_spec"]["transfer"]["rail_screen"] = item
            deny(lambda: module_readback.inspect(q["brief"], v, receipt))
        for edit in (
            lambda t: t["cases"].pop(),
            lambda t: t["cases"].reverse(),
            lambda t: t["cases"][0]["conditions"].update(h_w_m2k=20),
            lambda t: t["cases"][0]["conditions"].update(watts={}),
            lambda t: t["cases"][0]["solved"].update(copper_w=1.0),
            lambda t: t["cases"][0]["solved"]["terminals"][0].update(return_mv=2.0),
            lambda t: t["cases"][0]["solved"]["hotspot"].__setitem__(2, 0),
            lambda t: t["cases"][0].update(headroom_mv=-1),
            lambda t: t["cases"][0].update(drop_margin_mv=-1),
            lambda t: t["cases"][0].update(ok=not t["cases"][0]["ok"]),
            lambda t: t["rail_screen"].update(mesh_qualified=True),
            lambda t: t["rail_screen"]["hottest"].update(pitch_um=15),
            lambda t: t["rail_screen"].update(status="PASS"),
        ):
            trial = deepcopy(r)
            edit(trial["power"])
            receipt = deepcopy(i)
            receipt["power"]["rail_screen"] = trial["power"]["rail_screen"]
            deny(lambda: verify_review(d, src, trial, receipt))
    from carrier_window_061 import stricter_limits, public_common

    common = public_common()
    strict = dict(common, max_temperature_rise_c=20.0, dc_path_drop_fraction_max=1e-5)
    assert stricter_limits(common, strict) == strict
    for invalid in (
        dict(strict, max_temperature_rise_c=common["max_temperature_rise_c"] + 1),
        dict(
            strict, dc_path_drop_fraction_max=common["dc_path_drop_fraction_max"] * 1.01
        ),
        dict(strict, max_temperature_rise_c=0),
        dict(strict, dc_path_drop_fraction_max=True),
        dict(strict, budget=dict(strict["budget"], manual_edits=1)),
        dict(strict, minimum_trace_gap_mm=[0.1, 0.1]),
        dict(strict, finish="HASL"),
    ):
        deny(lambda: stricter_limits(common, invalid))
    return rejected


# Independent of the declaration trials. Keep every attempted direction, including
# moves which were routable but raised a manufacturing question on readback.
NUDGES = [
    ("shunt_two", "Rtest", [100, 0], None),
    ("shunt_two", "Rtest", [-100, 0], "via conflict"),
    ("shunt_two", "Rtest", [0, 100], "spacing"),
    ("shunt_two", "Rtest", [0, -100], None),
    ("two_low", "ldo_CP", [100, 0], "via conflict"),
    ("two_low", "ldo_CP", [0, -100], "courtyard"),
    ("two_low", "ldo_CQ", [100, 0], None),
    ("two_low", "reference_CR", [100, 0], None),
    ("two_low", "reference_CS", [100, 0], "via conflict"),
    ("two_low", "reference_CS", [-100, 0], None),
    ("single", "ldo_CP", [100, 0], None),
    ("single_wide", "ldo_CP", [100, 0], None),
    ("precision", "reference_CR", [100, 0], None),
    ("shunt", "Rtest", [100, 0], "courtyard"),
    ("shunt", "Rtest", [-100, 0], None),
    ("shunt", "Rtest", [0, 100], "courtyard"),
]


def motions(folder, api, exe=None):
    from common_024 import read, save, enc
    import json
    import hardware_037
    import module_trials as trials

    frozen = read(folder / "freeze.json")["frozen"]
    plan = folder / "moves.json"
    archive = folder / "local.json"
    if exe:
        assert api.fingerprint(exe) == frozen and not plan.exists()
        save(plan, dict(frozen=frozen, nudges=NUDGES))
    assert read(plan) == dict(frozen=frozen, nudges=json.loads(enc(NUDGES)))
    instances = {} if exe else read(archive)
    stats = dict(accepted=0, rejected=0, review=[], cases=0, files=0)
    for n, (key, part, delta, fail) in enumerate(NUDGES):
        path = folder / key
        label = f"shift_{n + 1:02}"
        step = dict(budget=3000, shifts=[dict(id=part, delta_um=delta)])
        original = read(path / "package/receipt.json")
        if fail:
            step["from"] = original["revision"]
            denied = folder / "refused" / (label + ".json")
            trials._reject_preview(
                path, step, denied, frozen, api, exe, target=None, expected=fail
            )
            stats["rejected"] += 1
            continue
        if exe:
            instances[label] = trials.exchange(
                exe, path, path, step, hardware_037.tokenizer(), api, label
            )
        item = instances[label]
        log = read(path / label / "session.json")
        proof = trials.audit_edit(path, label)
        assert log["step"] == dict(step, **{"from": original["revision"]})
        assert item["checks"] == trials._edit_checks(proof)
        assert proof["identity"] == read(path / label / "independent.json")["identity"]
        assert (
            item["revision"] == log["committed"]["revision"] == log["cold"]["revision"]
        )
        assert item["restored"] == original["revision"] == log["restored"]["revision"]
        assert (
            item["mcp"] == api.pipe_cost(log["transport"])
            and item["cold"] == log["cost"]
        )
        assert item["impact"] == log["preview"]["impact"]
        updated = read(path / label / "cold/receipt.json")
        assert item["files"] == len(updated["entries"])
        assert updated["revision"] != original["revision"]
        assert (
            updated["entries"]["cam/manifest.json"]
            != original["entries"]["cam/manifest.json"]
        )
        before = original["power"]["rail_screen"]
        after = updated["power"]["rail_screen"]
        assert before["status"] == after["status"] == "screened"
        assert before["cases"] == after["cases"]
        for name in ("opened", "restored"):
            assert log[name]["rail_screen"] == before
        for name in ("preview", "committed", "cold"):
            row = log[name]
            assert row["rail_screen"] == after
            if name != "cold":
                assert row["delta"] == log["preview"]["delta"]
                assert 0 <= row["expanded"] <= step["budget"]
            count = after["cases"]
            assert row["rail_cases"] == (
                dict(reused=count, solved=0)
                if name == "committed"
                else dict(reused=0, solved=count)
            )
        if set(item["checks"].values()) != {"PASS"}:
            stats["review"].append(label)
        stats["accepted"] += 1
        stats["cases"] += after["cases"]
        stats["files"] += item["files"] + 1
    assert stats["accepted"] == len(instances)
    if exe:
        assert api.fingerprint(exe) == frozen
        save(archive, instances)
    return stats
