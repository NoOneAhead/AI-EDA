"""Reconstruct resistive rail paths from the independent schematic expansion."""

from math import fsum, isclose
from pathlib import Path

import module_transfer as tx
import readback_034 as rb
from common_024 import read, sha


def resistor(ref, card):
    mpn = card["mpn"]
    assert card["package"].startswith("R") and len(card["pins"]) == 2
    assert all(p["role"] == "passive" for p in card["pins"])
    model, digest = tx._device(mpn)
    book = Path("library/system/passive_ratings.json")
    standard = tx._standard(rb.reference(book), sha(book), mpn, card, model, digest)
    assert standard is not None
    params = model["parameters"]
    kind, r, limit = tx._passive(card, params, {}, ref, [])
    tol = params["tolerance"]
    assert kind == "R" and 0 < tol < 1 and r > 0
    return dict(mpn=mpn, ohm=r, tolerance=tol, p70=standard, model_sha256=digest), limit


def _branches(cards, nets, board, exempt):
    # Index by physical terminal, not by the path list in the design.
    names = {p: k for k, pads in nets.items() for p in pads}
    visited = set()
    for line in sorted(nets.get("VCC", [])):
        lead = line
        branch = []
        while True:
            ref, pos = lead.rsplit(".", 1)
            if not branch and (ref in exempt or len(cards[ref]["pins"]) != 2):
                break
            assert ref not in visited and ref not in exempt and pos in ("1", "2")
            visited.add(ref)
            other = ref + "." + str(3 - int(pos))
            net = names[other]
            assert net != names[lead] and net not in ("VCC", "VIN", "VREF", "VEXT", "-")
            branch.append((ref, [lead, other], [names[lead], net]))
            if net == "GND":
                yield branch
                break
            assert len(board[net]) == 2 and sorted(board[net]) == sorted(nets[net])
            (lead,) = [p for p in board[net] if p != other]


def _power(rows, limits, high):
    minimum = [p["ohm"] * (1 - p["tolerance"]) for p in rows]
    current = high / fsum(minimum)
    for i, (part, limit) in enumerate(zip(rows, limits, strict=True)):
        maximum = part["ohm"] * (1 + part["tolerance"])
        rest = fsum(minimum[:i] + minimum[i + 1 :])
        # Evaluate both endpoints and the internal maximum at matched loads.
        maxima = [r * (high / (rest + r)) ** 2 for r in (minimum[i], maximum)]
        if minimum[i] < rest < maximum:
            maxima.append(high**2 / (4 * rest))
        voltage = high / (1 + rest / maximum)
        assert 0 < max(maxima) <= part["p70"]["standard_w"]
        assert voltage <= limit["rated_v"]
        part.update(max_power_w=max(maxima), max_drop_v=voltage)
    return current


def branches(live, cards, nets, exempt, high, controller_loads):
    import module_networks
    results, owners, mesh = module_networks.verify(
        live, cards, nets, exempt, high, controller_loads
    )
    biases, links = {}, {}
    groups = live["mixed_cases"]
    for branch in _branches(cards, nets, live["schematic"]["nets"], exempt | owners):
        start = branch[0][0]
        sink = [branch[0][1][0], branch[-1][1][1]]
        rows, limits = [], []
        for name, pads, names in branch:
            owners.add(name)
            part, limit = resistor(name, cards[name])
            rows.append(dict(part, pads=pads, nets=names))
            limits.append(limit)
        amps = _power(rows, limits, high)
        load = dict(
            sink=sink, amps=amps, power_w=amps * high, rail_max_v=high, qualified=False
        )
        if len(rows) == 1:
            load.update(
                {
                    k: v
                    for k, v in rows[0].items()
                    if k not in {"pads", "nets", "max_power_w", "max_drop_v"}
                }
            )
        else:
            load["series"] = rows
            pairs = [[a["pads"][1], b["pads"][0]] for a, b in zip(rows, rows[1:])]
            links[start] = dict(sink=sink, links=pairs)
            for a, b in pairs:
                biases[a], biases[b] = amps, -amps
        results[start] = load
        for entry in groups["cases"]:
            case = entry["conditions"]
            output = controller_loads(live, case)["VCC"]
            at_ends = [
                v for v in output if sink[0] in v["sink"] or sink[1] in v["sink"]
            ]
            assert len(at_ends) == 1, ("rail load count", sink[0], len(at_ends))
            actual = at_ends[0]
            assert actual["sink"] == sink
            assert isclose(actual["amps"], amps, abs_tol=1e-12)
            for row in rows:
                for pad in row["pads"]:
                    assert isclose(
                        case["watts"][pad], row["max_power_w"] / 2, abs_tol=1e-12
                    )
    assert groups["limits"].get("series_links", []) == [links[n] for n in sorted(links)]
    for entry in groups["cases"]:
        supplied = entry["conditions"].get("bias_injections_a", {})
        assert supplied.keys() - mesh.keys() == biases.keys()
        assert all(isclose(supplied[p], i, abs_tol=1e-12) for p, i in biases.items())
        # Balanced bridge arms may be exactly zero in one solver and differ
        # by a rounding unit in the other. Only declared terminals qualify.
        assert all(isclose(supplied.get(p, 0.0), i, abs_tol=1e-12) for p, i in mesh.items())
    return results, owners


def confirm(value, target):
    if type(target) is float:
        assert type(value) in (float, int) and isclose(
            value, target, rel_tol=1e-11, abs_tol=1e-12
        )
    elif isinstance(target, list):
        assert isinstance(value, list) and len(value) == len(target)
        for a, b in zip(value, target, strict=True):
            confirm(a, b)
    elif isinstance(target, dict):
        assert isinstance(value, dict) and value.keys() == target.keys()
        for key, entry in target.items():
            confirm(value[key], entry)
    else:
        assert value == target and (type(target) is not bool or target is value)


def copper(live, review):
    limits = live["mixed_cases"]["limits"]
    rows = limits["series_links"]
    summary = []
    for row, report in zip(
        live["mixed_cases"]["cases"], review["power"]["cases"], strict=True
    ):
        c = row["conditions"]
        solved = report["solved"]
        offsets = solved["bias_port_offset_v"]
        assert c["bias_injections_a"].keys() == offsets.keys()
        expected = []
        for item in rows:
            sink = item["sink"]
            (index,) = [i for i, load in enumerate(c["loads"]) if load["sink"] == sink]
            load, term = c["loads"][index], solved["terminals"][index]
            assert term["sink"] == sink and term["source"] == load["source"]
            volts = [offsets[a] - offsets[b] for a, b in item["links"]]
            assert min(volts) >= -1e-10
            drop = fsum(max(0, v) for v in volts)
            total = 1000 * (load["voltage_v"] - term["actual_v"] + drop)
            margin = 1000 * load["voltage_v"] * c["max_drop_fraction"] - abs(total)
            expected.append(
                dict(
                    sink=sink,
                    links_mv=1000 * drop,
                    links_w=drop * load["amps"],
                    total_mv=total,
                    margin_mv=margin,
                )
            )
            if margin < 0:
                assert (
                    not report["combined"]["host"]["ok"]
                    and not report["combined"]["ok"]
                )
        confirm(report["combined"]["host"]["series_copper"], expected)
        summary.append(expected)
    assert summary and rows
    return summary


def plan():
    import module_catalog as catalog
    import module_trials as trials

    versions = catalog.rail_plan()[0]
    r = catalog.resistor
    one = "CRCW08051K00FKEA"
    pull = "CRCW08054K70FKEA"
    wire = [r("top", "VCC", "half", one), r("bottom", "half", "GND", one)]
    more = [
        dict(op="bind", id="bottom", port="1", net="third"),
        r("section", "third", "half", pull),
    ]
    boot = dict(
        id="taps",
        module="boot",
        requires="=1.0.0",
        bind=dict(BOOT0="left", BOOT1="right", GND="GND"),
    )
    grouped = [
        dict(op="add", instance=boot),
        r("up1", "VCC", "left", one),
        r("up2", "right", "VCC", pull),
    ]
    cases = dict(
        pair=trials.patched(versions["host"], wire),
        group=trials.patched(versions["host"], grouped),
        interface=trials.patched(versions["module"], wire),
    )
    edits = {
        "three": ("pair", more),
        "second": (
            "interface",
            [r("extra", "GND", "tap", one), r("lead", "tap", "VCC", pull)],
        ),
        "revalue": (
            "group",
            [dict(op="set", id="up2", param="mpn", value="CRCW0805330RFKEA")],
        ),
    }
    for key, (parent, changes) in edits.items():
        cases[key] = trials.patched(cases[parent], changes)
    misses = {
        "dangling": ("pair", [dict(op="remove", id="bottom")], "E_MODULE_NET"),
        "tap": ("pair", [r("short", "half", "GND", pull)], "E_MODULE_NET"),
        "unrated": (
            "pair",
            [dict(op="set", id="bottom", param="mpn", value="CRCW0805120RFKEA")],
            "E_MODULE_MODEL",
        ),
        "overload": (
            "pair",
            [r("burn", "VCC", "GND", "CRCW080533R0FKEA")],
            "E_MODULE_POWER",
        ),
        "loop": (
            "pair",
            [dict(op="bind", id="bottom", port="2", net="VCC")],
            "E_MODULE_MODEL",
        ),
    }
    return cases, edits, misses


def previous(root, api, cases, exe=None):
    """The same declarations on the engine before series rail support."""
    from hashlib import sha256
    from common_024 import enc, save
    import hardware_037 as hardware
    import module_catalog as catalog

    file = root / "unsupported.json"
    if exe:
        assert not file.exists()
        frozen = api.fingerprint(exe)
        blocked = {}
        for key, q in cases.items():
            blocked[key] = catalog.blocked(
                exe, q, root / ("unsupported-" + key), api, hardware.tokenizer()
            )
            assert api.fingerprint(exe) == frozen
        save(file, dict(frozen=frozen, rows=blocked))
    earlier = read(file)
    current = read(root / "freeze.json")["frozen"]
    assert earlier["frozen"] | {"executable": current["executable"]} == current
    assert earlier["frozen"] != current and earlier["rows"].keys() == cases.keys()
    result = {}
    for key, q in cases.items():
        row = earlier["rows"][key]
        assert row["input_sha256"] == sha256(enc(q)).hexdigest()
        assert not (root / ("unsupported-" + key)).exists()
        reply = row["reply"]
        assert reply["status"] == "error" and not reply.get("artifacts")
        if key in ("group", "revalue"):
            assert (
                "unbound physical provider" in reply["error"]
                and '"boot"' in reply["error"]
            )
        elif key in ("interface", "second"):
            assert "unsupported or repeated peripheral load" in reply["error"]
        else:
            assert "explicit carrier peripheral mux" in reply["error"]
        result[key] = reply["code"]
    return result


def currents(root, api, cases, exe=None):
    import module_bias

    frozen = read(root / "freeze.json")["frozen"]
    result = {}
    for key in cases:
        n = len(read(root / key / "package/design.json")["mixed_cases"]["cases"])
        if exe:
            assert api.fingerprint(exe) == frozen
        result[key] = [module_bias.matrices(root, key, i, api, exe) for i in range(n)]
    if exe:
        assert api.fingerprint(exe) == frozen
    return result


def controls(root):
    from copy import deepcopy
    import module_readback

    pkg = root / "three/package"
    q = read(pkg / "request.json")
    d = read(pkg / "design.json")
    main = read(pkg / "source.json")
    power = read(pkg / "review.json")
    rejected = []
    for field in (
        "pad",
        "voltage",
        "power",
        "tolerance",
        "digest",
        "amp",
        "net",
        "line",
        "bias",
        "heat",
        "link",
        "margin",
        "sign",
        "loss",
    ):
        live, source, review = map(deepcopy, (d, main, power))
        graph = live["source"]["composition"]["rail_shunts"]
        row = graph["top"]
        cond = live["mixed_cases"]["cases"][-1]["conditions"]
        hand = live["mixed_cases"]["limits"]["series_links"][0]
        edge = row["series"][1]
        a, b = edge["pads"]
        result = review["power"]["cases"][-1]
        report = result["combined"]["host"]["series_copper"][0]
        if field == "pad":
            edge["pads"].reverse()
        elif field == "voltage":
            edge["max_drop_v"] *= 0.9
        elif field == "power":
            edge["max_power_w"] *= 0.9
        elif field == "tolerance":
            edge["tolerance"] = 0.0
        elif field == "digest":
            edge["model_sha256"] = "0" * 64
        elif field == "net":
            edge["nets"].reverse()
        elif field == "amp":
            row["amps"] *= 2
        elif field == "line":
            hand["links"][0].reverse()
        elif field == "bias":
            # KCL is still zero, but all private currents run backwards.
            cond["bias_injections_a"] = {
                k: -v for k, v in cond["bias_injections_a"].items()
            }
        elif field == "heat":
            cond["watts"][b] += cond["watts"][a]
            cond["watts"][a] = 0.0
        elif field == "link":
            report["links_mv"] = 0.0
        elif field == "margin":
            report["margin_mv"] += report["links_mv"]
        elif field == "sign":
            x, y = hand["links"][0]
            volts = result["solved"]["bias_port_offset_v"]
            volts[x], volts[y] = volts[y], volts[x]
        else:
            assert field == "loss"
            report["links_w"] *= 0.9
        live["port"]["rail_shunts"] = deepcopy(graph)
        for name in ("port", "source", "mixed_cases"):
            source[name] = deepcopy(live[name])
        try:
            module_readback.passive_network(q, live, source)
            copper(live, review)
        except AssertionError:
            rejected.append(field)
        else:
            raise AssertionError(field)
    return rejected


def verify(root, api, *, prior=False):
    import module_ranges as ranges

    cases, edits, misses = plan()
    report = ranges.verify(root, api, cases, edits, misses)
    assert set(report["checks"]) == cases.keys() | {"edit/" + k for k in edits}
    affected = {
        key for key, checks in report["checks"].items() if checks["M09"] != "PASS"
    }
    assert affected == ({"second", "edit/second"} if prior else set())
    for key, checks in report["checks"].items():
        assert len(checks) == 6
        assert all(
            v == ("UNKNOWN" if k == "M09" and key in affected else "PASS")
            for k, v in checks.items()
        )
    stats = {}
    summaries = {}
    for k, q in cases.items():
        folder = root / k
        live = read(folder / "package/design.json")
        summary = read(folder / "build.json")["reply"]
        shunts = live["port"]["rail_shunts"]
        response = summaries[k] = summary["rail_shunts"]
        assert response["count"] == len(shunts)
        assert response["parts"] == sum(len(s["series"]) for s in shunts.values())
        for name in ("amps", "power_w"):
            confirm(response[name], fsum(v[name] for v in shunts.values()))
        assert response["film_temperature"] == "UNKNOWN" and response["power_basis"]
        assert (
            "rail_shunt_film_temperature_drift_and_pulses" in summary["evidence_gaps"]
        )
        assert summary["surface_estimate"]["pending_nets"] == int(k in affected)
        assert (
            not live["open"] and not summary["qualified"] and not summary["production"]
        )
        if k in edits:
            parent, _ = edits[k]
            log = read(folder / "edit/session.json")
            for field in ("opened", "restored"):
                assert log[field]["rail_shunts"] == summaries[parent]
            for field in ("preview", "committed", "cold"):
                assert log[field]["rail_shunts"] == response
            impact = log["preview"]["impact"]
            assert impact["screen"]["before"]["rail_shunts"] == summaries[parent]
            assert impact["screen"]["after"]["rail_shunts"] == response
        stats[k] = dict(
            parts=len(live["schematic"]["bom"]),
            nets=len(live["schematic"]["nets"]),
            amp=response["amps"],
            branches=len(shunts),
            vias=sum(len(s["vias"]) for s in live["routes"]),
        )
    assert stats["pair"]["branches"] == stats["three"]["branches"] == 1
    assert stats["three"]["parts"] == stats["pair"]["parts"] + 1
    assert stats["three"]["amp"] < stats["pair"]["amp"]
    assert stats["second"]["parts"] == stats["interface"]["parts"] + 2
    assert stats["second"]["amp"] > stats["interface"]["amp"]
    assert stats["group"]["parts"] == stats["revalue"]["parts"]
    assert stats["group"]["amp"] < stats["revalue"]["amp"]
    for k in misses:
        r = read(root / "refused" / (k + "-direct.json"))["reply"]
        assert r["hint"] and r["location"]
        if k == "overload":
            assert r["stress"]["demand_w"] > r["stress"]["standard_p70_w"] == 0.125
    matrix = currents(root, api, cases)
    samples = [v for rows in matrix.values() for v in rows]
    assert len(samples) == sum(
        2
        * sum(
            len(m["bind"]["CS"])
            for m in q["brief"]["instances"]
            if m.get("module") == "sar_pair"
        )
        for q in cases.values()
    )
    return dict(
        report,
        cases=stats,
        tampered=controls(root),
        currents=dict(
            cases=len(samples),
            private_nets=sum(v["nets"] for v in samples),
            kcl_a=max(v["max_kcl_a"] for v in samples),
            terminal_error_v=max(v["terminal_error_v"] for v in samples),
        ),
    )


def return_bridges(package, delivered):
    """Remove only the recorded ground additions, checking both complete route sets."""
    from hashlib import sha256
    from common_024 import enc

    s = read(package / "source.json")["solution"]
    b = s["process_search"]["balance"]
    assert b["changed"] and b["board"] == s["key"]
    assert b["net"] == s["board"]["ground"] and b["layer"] == len(s["board"]["copper"])
    paths = s["routes"]
    (ground,) = [p for p in paths if p["net"] == b["net"]]
    live = delivered[b["net"]]
    assert ground["probe"] is None and live["probe"][1] == b["layer"]
    assert live | {"probe": None} == ground
    assert sha256(enc(paths)).hexdigest() == b["after_sha256"]
    added = []
    for run in b["bridges"]:
        pts = run["points"]
        for anchor, pt in zip(run["anchors"], (pts[0], pts[-1]), strict=True):
            net, k = anchor.rsplit(":via", 1)
            assert net == b["net"] and 0 <= int(k) < len(ground["vias"])
            assert pt == ground["vias"][int(k)]["at"]
        length = 0
        for a, z in zip(pts, pts[1:]):
            assert (a[0] == z[0]) != (a[1] == z[1])
            length += abs(a[0] - z[0]) + abs(a[1] - z[1])
            added.append([a, z, b["layer"]])
        assert length == run["length_um"]
    assert added and ground["lines"][-len(added) :] == added
    end = len(ground["lines"])
    for i in range(end - len(added), end):
        assert ground["width_um"].pop(str(i)) == b["width_um"]
    del ground["lines"][-len(added) :]
    if not ground["width_um"]:
        del ground["width_um"]
    assert sha256(enc(paths)).hexdigest() == b["before_sha256"]
    return ground, dict(
        segments=len(added), count=len(b["bridges"]), probe=live["probe"]
    )


def audit(root, api):
    before = root / "before"
    cases, _, _ = plan()
    first, last = [read(p / "freeze.json") for p in (before, root)]
    assert first["series_links"] and first["frozen"] != last["frozen"]
    assert (
        first
        | {"frozen": first["frozen"] | {"executable": last["frozen"]["executable"]}}
        == last
    )
    prev = verify(before, api, prior=True)
    current = verify(root, api)
    baseline = previous(before, api, cases)
    differences = {}
    for k in cases:
        a, b = [folder / k / "package" for folder in (before, root)]

        def files(folder):
            return {
                f.relative_to(folder).as_posix(): sha(f)
                for f in folder.rglob("*")
                if f.is_file()
            }

        old, new = files(a), files(b)
        assert old.keys() == new.keys()
        changed = differences[k] = sorted(key for key in old if old[key] != new[key])
        if k != "second":
            assert not changed
            continue
        x, y = [read(p / "design.json") for p in (a, b)]
        assert x["schematic"] == y["schematic"] and x["mixed_cases"] == y["mixed_cases"]
        assert x["board"] == y["board"]
        left, right = [{r["net"]: r for r in d["routes"]} for d in (x, y)]
        assert left.keys() == right.keys()
        m09 = [
            read(path / k / "independent.json")["fabrication"]["checks"]["M09"]
            for path in (before, root)
        ]
        (slot,) = m09[0]["geometry"]["open_slits"]
        assert (
            m09[0]["gaps"] == ["SAME_NET_VOID_REVIEW"]
            and not m09[1]["geometry"]["open_slits"]
        )
        solution = read(b / "source.json")["solution"]["process_search"]
        assert solution["tried"] <= 384 and not solution["after"]
        (move,) = [p for p in solution["edits"] if "moved_via" in p]
        net, other = move["net"], move["offset_net"]
        assert net == slot["net"] and other and net != other
        prior, was = return_bridges(a, left)
        final, now = return_bridges(b, right)
        assert prior == final and was["probe"] != now["probe"]
        changed = {key for key in left if left[key] != right[key]}
        assert changed == {net, other, prior["net"]}
        current["ground"] = dict(
            before=was,
            after=now,
            unchanged_vias=len(prior["vias"]),
            unchanged_lines=len(prior["lines"]),
        )
        assert left[other]["vias"] == right[other]["vias"]
        original, actual = [
            {tuple(v["at"]) for v in r[net]["vias"]} for r in (left, right)
        ]
        assert original - actual == {tuple(move["moved_via"])}
        assert actual - original == {tuple(move["to"])}
        current["repair"] = dict(slot=slot, move=move, tried=solution["tried"])
    if (root / "comparison.json").exists():
        current["comparison"] = comparisons(root, api)
    return dict(current, changed_files=differences, before=prev, unsupported=baseline)


def study(root, api, exe, intermediate, original):
    import module_ranges as ranges

    cases, edits, misses = plan()
    before = root / "before"
    for path, program in ((root, exe), (before, intermediate)):
        ranges.execute(path, api, program, cases, edits, misses, series_links=True)
        currents(path, api, cases, program)
    previous(before, api, cases, original)
    return audit(root, api)


def comparisons(root, api):
    """Check input and receipt bindings for the extra timed runs and the unchanged inventory."""
    from common_024 import enc
    from hashlib import sha256
    from statistics import mean
    import module_capture

    witness = read(root / "comparison.json")
    programs = {
        k: read(d / "freeze.json")["frozen"]
        for k, d in (("after", root), ("before", root / "before"))
    }
    order = ["before", "after", "after", "before"]
    cases = plan()[0]
    timed = {}
    assert set(witness["paired"]) == {"second", "three"}
    for name, rows in witness["paired"].items():
        q = cases[name]
        for entry, kind in zip(rows, order, strict=True):
            program = programs[kind]
            base = root if kind == "after" else root / "before"
            receipt = base / name / "package/receipt.json"
            assert entry["case"] == name and entry["kind"] == kind
            assert entry["executable"] == program["executable"]
            assert (
                entry["receipt"] == sha(receipt)
                and entry["revision"] == read(receipt)["revision"]
            )
            assert entry["input_sha256"] == sha256(enc(q)).hexdigest()
            cost = entry["cost"]
            assert (
                cost["input_bytes"] == len(enc(q))
                and cost["seconds"] > 0
                and cost["cpu_s_sampled"] > 0
            )
        timed[name] = {
            k: {
                key: mean(row["cost"][key] for row in rows if row["kind"] == k)
                for key in (
                    "seconds",
                    "cpu_s_sampled",
                    "input_bytes",
                    "output_bytes",
                    "input_tokens",
                    "output_tokens",
                    "peak_rss_sampled",
                )
            }
            for k in programs
        }

    regression = witness["regression"]
    assert regression["frozen"] == programs["after"]
    rows = regression["rows"]
    folders = root.parent
    thermal = module_capture.thermal_plan(api)[0]
    assert {k.split("/")[1] for k in rows if k.startswith("thermal/")} == thermal.keys()
    assert len(rows) == 34
    for key, record in rows.items():
        category, name = key.split("/")
        if category == "examples":
            q = read(Path("examples/composition") / (name + ".json"))
            baseline = witness["control"]["projects"][name]
            assert (
                record["revision"] == baseline["revision"]
                and record["receipt"] == baseline["receipt"]
            )
        else:
            assert category in ("four", "thermal")
            parent = (
                folders
                / ("rail-shunts" if category == "four" else "thermal-copper")
                / name
            )
            q = read(parent / "input.json") if category == "four" else thermal[name]
            assert sha(parent / "package/receipt.json") == record["receipt"]
            assert (
                read(parent / "package/receipt.json")["revision"] == record["revision"]
            )
        assert record["input"] == sha256(enc(q)).hexdigest()
        assert not record["changed"] and record["files"] > 0
        assert len(record["checks"]) == 6 and set(record["checks"].values()) == {"PASS"}
    assert {k[9:] for k in rows if k.startswith("examples/")} == witness["control"][
        "projects"
    ].keys()
    return dict(
        timed=timed, unchanged=len(rows), files=sum(r["files"] for r in rows.values())
    )
