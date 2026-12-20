"""Independent nodal analysis of branched rail loads from physical lands."""

from math import fsum, isclose
from itertools import product

import numpy as np

from common_024 import read
from module_series import confirm, resistor


def _islands(cards, nets, board, exempt):
    # Grow groups from the physical supply contacts. The supply itself
    # and ground are boundaries and must not join unrelated subnetworks.
    by_pad = {p: net for net, pins in nets.items() for p in pins}
    seen = set()
    for lead in sorted(nets.get("VCC", ())):
        start = lead.split(".")[0]
        if start in seen or start in exempt or len(cards[start]["pins"]) != 2:
            continue
        work = {start}
        group = {}
        inside = set()
        while work:
            key = work.pop()
            assert key not in exempt and len(cards[key]["pins"]) == 2
            pads = [key + ".1", key + ".2"]
            ends = [by_pad[pad] for pad in pads]
            assert ends[0] != ends[1]
            group[key] = (pads, ends)
            seen.add(key)
            for net in ends:
                if net in ("VCC", "GND"):
                    continue
                assert net not in ("VIN", "VREF", "VEXT", "-")
                assert len(nets[net]) >= 2 and sorted(board[net]) == sorted(nets[net])
                inside.add(net)
                work.update(
                    p.split(".")[0] for p in nets[net] if p.split(".")[0] not in seen
                )
        if any(len(nets[k]) > 2 for k in inside):
            assert 3 <= len(group) <= 12
            assert any("GND" in rows for _, rows in group.values())
            yield dict(sorted(group.items())), sorted(inside)


def _solve(rows, private, high):
    # Use a reduced conductance matrix, with the two supply potentials
    # as Dirichlet data. No exported circuit matrix or solution is read.
    m = len(rows)
    incidence = np.zeros((m, len(private)))
    span = np.zeros(m)
    for j, row in enumerate(rows):
        for sign, n in zip((1, -1), row["nets"], strict=True):
            if n == "VCC":
                span[j] += sign * high
            elif n != "GND":
                incidence[j, private.index(n)] = sign
    ohm = np.array([r["ohm"] for r in rows])
    tol = np.array([r["tolerance"] for r in rows])
    signs = np.array(list(product((-1.0, 1.0), repeat=m)))
    r = ohm * (1.0 + signs * tol)
    g = 1.0 / r
    matrix = incidence.T @ (g[:, :, None] * incidence)
    rhs = -(g * span) @ incidence
    u = np.linalg.solve(matrix, rhs[:, :, None])[:, :, 0]
    v = span + u @ incidence.T
    i = v * g
    assert np.isfinite(u).all() and np.max(abs(i @ incidence)) < 1e-11
    # With all other components fixed, recover the Thevenin resistance
    # and check the power at an interior impedance match as well as both
    # endpoints. Endpoints suffice for voltage but can miss the power peak.
    for j, row in enumerate(rows):
        low = signs[:, j] < 0
        currents = i[:, j]
        voltage = v[:, j]
        vmax = float(np.max(abs(voltage)))
        peak = float(np.max(voltage * currents))
        for v0, v1, i0, i1 in zip(
            voltage[low], voltage[~low], currents[low], currents[~low], strict=True
        ):
            if i1 == i0:
                continue
            req = (v1 - v0) / (i0 - i1)
            if r[0, j] < req < r[-1, j]:
                vt = v0 + req * i0
                peak = max(peak, float(vt * vt / (4 * req)))
        assert 0 < peak <= row["p70"]["standard_w"]
        row.update(max_drop_v=vmax, max_power_w=peak, current_a=float(currents[0]))
    delivered = i @ span
    assert isclose(float(delivered[0]), float(max(delivered)), abs_tol=1e-12)
    assert np.max(abs(delivered - (i * v).sum(axis=1))) < 1e-10
    return float(delivered[0]) / high


def _network(group, private, cards, high):
    nodes = {n: {} for n in private}
    feeds, returns = {}, {}
    rows = []
    max_v = []
    for name, (pads, ends) in group.items():
        part, limit = resistor(name, cards[name])
        rows.append(dict(part, pads=pads, nets=ends))
        max_v.append(limit["rated_v"])
    amps = _solve(rows, private, high)
    for row, rated in zip(rows, max_v, strict=True):
        assert row["max_drop_v"] <= rated
        for pin, node, sign in zip(row["pads"], row["nets"], (1, -1), strict=True):
            flow = sign * row["current_a"]
            if node == "VCC":
                feeds[pin] = flow
            elif node == "GND":
                returns[pin] = -flow
            else:
                nodes[node][pin] = -flow
    for values in (feeds, returns):
        assert all(v > 0 for v in values.values()) and isclose(
            fsum(values.values()), amps, abs_tol=1e-12
        )
    for values in nodes.values():
        assert abs(fsum(values.values())) < 1e-11
    loads = [
        dict(sink=[a, b], amps=feeds[a] * returns[b] / amps)
        for a in sorted(feeds)
        for b in sorted(returns)
    ]
    return dict(
        network=rows,
        loads=loads,
        junctions=nodes,
        vertices=2 ** len(rows),
        amps=amps,
        rail_max_v=high,
        power_w=amps * high,
        qualified=False,
    )


def verify(live, cards, nets, exempt, high, controller_loads):
    owners = set()
    wanted = {}
    injections = {}
    groups = live["mixed_cases"]
    for group, private in _islands(cards, nets, live["schematic"]["nets"], exempt):
        assert not owners.intersection(group)
        owners.update(group)
        value = wanted[min(group)] = _network(group, private, cards, high)
        expected = value["loads"]
        power = {
            p: row["max_power_w"] / 2 for row in value["network"] for p in row["pads"]
        }
        for node in value["junctions"].values():
            injections.update(node)
        for case in groups["cases"]:
            c = case["conditions"]
            output = controller_loads(live, c)["VCC"]
            actual = [
                dict(sink=r["sink"], amps=r["amps"])
                for r in output
                if set(r["sink"]).intersection(power)
            ]
            confirm(actual, expected)
            for pad, watts in power.items():
                assert isclose(c["watts"][pad], watts, abs_tol=1e-12)
    links = [
        {k: wanted[key][k] for k in ("junctions", "loads")} for key in sorted(wanted)
    ]
    confirm(groups["limits"].get("network_links", []), links)
    return wanted, owners, injections


def copper(live, review):
    limits = live["mixed_cases"]["limits"]["network_links"]
    output = []
    for request, report in zip(
        live["mixed_cases"]["cases"], review["power"]["cases"], strict=True
    ):
        c = request["conditions"]
        solved = report["solved"]
        offsets = solved["bias_port_offset_v"]
        assert offsets.keys() == c["bias_injections_a"].keys()
        expected = []
        for group in limits:
            span = loss = 0.0
            for pads in group["junctions"].values():
                # Zero-injection interior terminals are bounded by driven terminals.
                values = [offsets[p] for p in pads if p in offsets]
                if values:
                    span += max(values) - min(values)
                work = fsum(x * offsets.get(p, 0.0) for p, x in pads.items())
                assert work >= -1e-12
                loss += max(work, 0.0)
            outside = []
            budgets = []
            for port in group["loads"]:
                (idx,) = [
                    j for j, r in enumerate(c["loads"]) if port["sink"] == r["sink"]
                ]
                pair = c["loads"][idx]
                t = solved["terminals"][idx]
                assert port["sink"] == t["sink"] and t["source"] == pair["source"]
                assert isclose(port["amps"], pair["amps"], abs_tol=1e-12)
                outside.append(abs(t["feed_mv"]) + abs(t["return_mv"]))
                budgets.append(1000 * pair["voltage_v"] * c["max_drop_fraction"])
            total = max(outside) + 1000 * span
            margin = min(budgets) - total
            if margin < 0:
                assert (
                    not report["combined"]["host"]["ok"]
                    and not report["combined"]["ok"]
                )
            expected.append(
                dict(
                    junctions=sorted(group["junctions"]),
                    span_mv=span * 1000,
                    links_w=loss,
                    external_mv=max(outside),
                    bound_mv=total,
                    margin_mv=margin,
                )
            )
        confirm(report["combined"]["host"]["network_copper"], expected)
        output.append(expected)
    return output


def plan():
    import module_catalog as catalog
    import module_series as series
    from module_trials import patched

    source, _, blocked = series.plan()
    versions = catalog.rail_plan()[0]

    def r(name, a, b, value="1K00"):
        return catalog.resistor(name, a, b, "CRCW0805" + value + "FKEA")

    def change(name, value):
        return dict(op="set", id=name, param="mpn", value="CRCW0805" + value + "FKEA")

    # Replay the previous "tap" refusal exactly. Use both orientations,
    # two feeds and two returns, a bridge reversal and a separate series pair.
    fork = patched(source["pair"], blocked["tap"][1])
    bridge = [
        r("left", "VCC", "W"),
        r("out1", "W", "GND"),
        r("feed", "Z", "VCC"),
        r("out2", "GND", "Z"),
        r("cross", "Z", "W"),
    ]
    cases = dict(
        fork=fork,
        balanced=patched(versions["host"], bridge),
        interface=patched(versions["module"], bridge + [change("left", "4K70")]),
    )
    edits = {
        "return_arm": ("fork", [r("input2", "half", "VCC", "2K20")]),
        "unbalance": ("balanced", [change("left", "4K70")]),
        "reverse": ("interface", [change("left", "1K00"), change("feed", "4K70")]),
        "separate": (
            "fork",
            [r("third", "VCC", "point", "2K20"), r("tail", "GND", "point", "3K30")],
        ),
    }
    for key, (parent, steps) in edits.items():
        cases[key] = patched(cases[parent], steps)
    misses = {
        "dangling": (
            "fork",
            [dict(op="bind", id="short", port="2", net="loose")],
            "E_MODULE_NET",
        ),
        "unmodeled": ("balanced", [change("cross", "120R")], "E_MODULE_MODEL"),
        "excess": (
            "fork",
            [change(k, "33R0") for k in ("top", "bottom", "short")],
            "E_MODULE_POWER",
        ),
        "power_net": (
            "fork",
            [dict(op="bind", id="short", port="2", net="VIN")],
            "E_MODULE_MODEL",
        ),
        "isolated": (
            "fork",
            [dict(op="bind", id=k, port="2", net="VCC") for k in ("bottom", "short")],
            "E_MODULE_MODEL",
        ),
    }
    return cases, edits, misses


def mutations(root, cases):
    from copy import deepcopy
    import module_readback as rb

    count = 0
    for key, q in cases.items():
        pkg = root / key / "package"

        def reject(field):
            live, main, review = map(deepcopy, original)
            graph = live["source"]["composition"]["rail_shunts"]
            (g,) = [row for row in graph.values() if "network" in row]
            row = g["network"][0]
            limits = live["mixed_cases"]["limits"]["network_links"][0]
            c = live["mixed_cases"]["cases"][-1]["conditions"]
            result = review["power"]["cases"][-1]
            report = result["combined"]["host"]["network_copper"][0]
            if field == "pads":
                row["pads"].reverse()
            elif field == "voltage":
                row["max_drop_v"] += 0.001
            elif field == "p70":
                row["max_power_w"] *= 0.9
            elif field == "current":
                row["current_a"] += 1e-5
            elif field == "part":
                row["model_sha256"] = "0" * 64
            elif field == "supply":
                g["loads"][0]["amps"] *= 0.9
            elif field == "heat":
                a, b = row["pads"]
                c["watts"][a] += c["watts"][b]
                c["watts"][b] = 0.0
            elif field == "kcl":
                # A global sign error still conserves terminal current.
                c["bias_injections_a"] = {
                    k: -v for k, v in c["bias_injections_a"].items()
                }
            elif field == "return":
                limits["loads"][0]["sink"].reverse()
            elif field == "bias":
                node = next(iter(limits["junctions"].values()))
                node[next(iter(node))] += 0.01
            elif field == "loss":
                report["links_w"] += 1e-6
            elif field == "drop":
                report["bound_mv"] += 0.1
            elif field == "volts":
                volts = result["solved"]["bias_port_offset_v"]
                pad = max(volts, key=lambda p: abs(volts[p]))
                volts[pad] += 0.02
            else:
                raise AssertionError(field)
            live["port"]["rail_shunts"] = deepcopy(graph)
            for k in ("port", "source", "mixed_cases"):
                main[k] = deepcopy(live[k])
            try:
                rb.passive_network(q["brief"], live, main)
                copper(live, review)
            except AssertionError:
                return
            raise AssertionError((key, field))

        original = [read(pkg / (k + ".json")) for k in ("design", "source", "review")]
        rb.passive_network(q["brief"], original[0], original[1])
        copper(original[0], original[2])
        for field in (
            "pads",
            "voltage",
            "p70",
            "current",
            "part",
            "supply",
            "heat",
            "kcl",
            "return",
            "bias",
            "loss",
            "drop",
            "volts",
        ):
            reject(field)
            count += 1
    return count


def audit(root, api):
    from hashlib import sha256
    from common_024 import enc
    import module_series as series
    import module_ranges as ranges

    cases, edits, misses = plan()
    proof = ranges.verify(root, api, cases, edits, misses)
    assert all(
        set(check.values()) == {"PASS"} and len(check) == 6
        for check in proof["checks"].values()
    )
    freeze = read(root / "freeze.json")
    prior = freeze["before"]
    assert (
        prior | {"executable": freeze["frozen"]["executable"]}
        == freeze["frozen"]
        != prior
    )
    for name, q in cases.items():
        baseline = read(root / "prior" / (name + ".json"))
        assert baseline["frozen"] == prior
        assert baseline["input_sha256"] == sha256(enc(q)).hexdigest()
        assert (
            baseline["reply"]["code"] == "E_MODULE_NET"
            and "series junction" in baseline["reply"]["error"]
        )
    # Bind to the historical declaration and rejection, never edit its score.
    former = read("output/composition-modules/series/refused/tap-direct.json")
    for k in ("reply", "input_sha256"):
        assert former[k] == read(root / "prior/fork.json")[k]

    def current(name):
        g = read(root / name / "package/design.json")["port"]["rail_shunts"]
        (bridge,) = [
            x for v in g.values() for x in v["network"] if x["pads"][0] == "cross.1"
        ]
        assert bridge["max_power_w"] > 1e-7
        return bridge["current_a"]

    assert abs(current("balanced")) < 1e-14
    assert current("unbalance") > 0 > current("reverse")
    assert isclose(current("unbalance"), current("interface"), abs_tol=1e-12)
    assert isclose(current("unbalance"), -current("reverse"), abs_tol=1e-12)
    return dict(
        proof,
        rejected=len(misses),
        tampered=mutations(root, cases),
        matrices=series.currents(root, api, cases),
    )


def study(root, api, exe, before):
    from common_024 import save
    import module_catalog as catalog
    import module_ranges as ranges
    import module_series as series
    import hardware_037 as hw

    cases, edits, misses = plan()
    prior = api.fingerprint(before)
    assert (
        prior | {"executable": api.fingerprint(exe)["executable"]}
        == api.fingerprint(exe)
        != prior
    )
    ranges.execute(
        root, api, exe, cases, edits, misses, resistor_graphs=True, before=prior
    )
    for k, q in cases.items():
        row = catalog.blocked(before, q, root / "prior" / k, api, hw.tokenizer())
        save(root / "prior" / (k + ".json"), dict(frozen=prior, **row))
    assert api.fingerprint(before) == prior
    series.currents(root, api, cases, exe)
    return audit(root, api)
