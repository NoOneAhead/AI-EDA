"""One DC design drives signal transfer, physical power drops and heat."""

from copy import deepcopy
from pathlib import Path

from common_024 import read, save, sha
import module_ranges as ranges
import module_screen as screens
import module_trials as trials

BASELINE = {"fanout": "triple", "divider": "sink"}


def inputs():
    examples = Path("examples/composition")
    cases = {"fanout": read(examples / "buffer-fanout.json")}
    cases["divider"] = read(examples / "load-direction.json")
    grid = cases["divider"]["brief"]["electrical"].pop("rail_screen")
    edits, rejected = {}, {}

    def change(key, parent, *steps, code=None, **fields):
        moves = list(steps)
        if fields:
            moves.append(dict(op="constrain", electrical=fields))
        if code:
            rejected[key] = parent, moves, code
        else:
            edits[key] = parent, moves
            cases[key] = trials.patched(cases[parent], moves)

    ports = {
        "AIN": ["J1.1", "J1.4"],
        "AOUT": ["J1.2", "J1.4"],
        "V33": ["J1.3", "J1.4"],
        "BOUT": ["taps_J.2", "taps_J.4"],
        "BUFFERED": ["taps_J.1", "taps_J.3"],
    }
    survey = dict(grid, ports=ports)
    change("triple", "fanout", rail_screen=survey)
    target = deepcopy(cases["triple"]["brief"]["electrical"]["outputs"])
    target["BUFFERED"]["load_ohm"] = 1000
    change("lower", "triple", outputs=target)
    change("rail", "lower", rail_load_ma={"V33": 80})
    change("sink", "divider", rail_screen=grid)
    change("source", "sink", {"op": "bind", "id": "R3", "port": "A", "net": "GND"})
    change("no_external", "sink", rail_load_ma={"V33": 0})
    change("mixed", "source", {"op": "constrain", "layers": 4})
    change("hot", "sink", rail_load_ma={"V33": 20})
    change("heavy", "sink", {"op": "constrain", "copper_um": [70, 70]})
    change("return", "source", {"op": "constrain", "copper_um": [70, 70]})
    change("wide", "heavy", rail_load_ma={"V33": 20})
    change("planes", "sink", {"op": "constrain", "layers": 4}, rail_load_ma={"V33": 20})
    change("bare", "divider", {"op": "constrain", "copper_um": [70, 70]})
    change(
        "unsupported",
        "sink",
        {"op": "constrain", "copper_um": [105, 105]},
        code="E_MODULE_BOARD",
    )
    fine = dict(grid, pitch_um=[1000, 500, 250, 200])
    change("planes_fine", "planes", rail_screen=fine)
    for key, parent in (("hot_fine", "sink"), ("wide_fine", "heavy")):
        change(key, parent, rail_load_ma={"V33": 20}, rail_screen=fine)
    bad = "E_MODULE_MODEL"
    for k, net, pair in (
        ("net", "AIN", ["J1.2", "J1.4"]),
        ("wrong_ground", "BUFFERED", ["taps_J.1", "J1.4"]),
        ("not_ground", "V33", ["J1.3", "J1.2"]),
        ("device", "BUFFERED", ["buffer_U1.1", "buffer_U1.4"]),
        ("extra", "VIO", ["J1.3", "J1.4"]),
        ("missing", "BOUT", None),
    ):
        binds = {k: v for k, v in ports.items() if k != net}
        if pair:
            binds[net] = pair
        change(k, "triple", rail_screen=dict(survey, ports=binds), code=bad)
    for label in ("bias_injections_a", "loads", "watts"):
        change(
            "forged_" + label, "sink", rail_screen=dict(grid, **{label: {}}), code=bad
        )
    change("excess", "lower", rail_load_ma={"V33": 499}, code="E_MODULE_LIMIT")
    holds = {key: edits.pop(key) for key in ("hot", "wide", "hot_fine", "wide_fine")}
    return cases, edits, rejected, holds


def matrix_request(design, conditions):
    pads = {
        p["id"] + "." + pin: net
        for p in design["board"]["parts"]
        for pin, net in p["bind"].items()
    }
    used = set(conditions["bias_injections_a"])
    for load in conditions["loads"]:
        used.update(load["source"] + load["sink"])
    nets = sorted({pads[pad] for pad in used})
    return dict(
        op="rail_audit",
        board=design["board"],
        routes=design["routes"],
        conditions=conditions,
        detail=True,
        electric_nets=nets,
    ), pads


def electrical(row, data, nets, pads):
    """Rebuild the complete signed current vector, then solve via sparse LU."""
    from collections import defaultdict
    from math import fsum
    import rails_033 as ref

    c = row["conditions"]
    flows = defaultdict(list)
    for pad, amps in c["bias_injections_a"].items():
        flows[pad].append(amps)
    for load in c["loads"]:
        for pair, sign in (("source", 1.0), ("sink", -1.0)):
            pos, neg = load[pair]
            flows[pos].append(load["amps"] * sign)
            flows[neg].append(-load["amps"] * sign)
    assert sorted(u["net"] for u in data) == nets
    error = balance = 0.0
    for u in data:
        nodes = u["nodes"]
        size = len(u["injection_a"])
        assert all(
            p in pads and pads[p] == u["net"] and type(i) is int and 0 <= i < size
            for p, i in nodes.items()
        )
        wanted = defaultdict(list)
        for pad, currents in flows.items():
            if pads[pad] == u["net"]:
                wanted[nodes[pad]].extend(currents)
        for i, actual in enumerate(u["injection_a"]):
            assert abs(actual - fsum(wanted[i])) < 1e-12
            error = max(error, abs(actual - fsum(wanted[i])))
        balance = max(balance, abs(fsum(u["injection_a"])))
    assert balance < 1e-10
    stats, voltage = ref.electrical(
        dict(row["solved"], conductors=data), c, dot=ref.energy_dot
    )
    return dict(
        nets=len(stats),
        nodes=sum(s["size"] for s in stats.values()),
        branches=sum(s["branches"] for s in stats.values()),
        max_kcl_a=max(s["residual_inf"] for s in stats.values()),
        balance_a=balance,
        injection_error_a=error,
        terminal_error_v=voltage,
        copper_w=fsum(s["gradient_energy"] for s in stats.values()),
    )


def matrices(folder, key, index, api, exe=None, *, split_ground=False):
    from common_024 import enc
    from hashlib import sha256
    import gzip
    import json
    import hardware_037

    pkg = folder / key / "package"
    row = read(pkg / "review.json")["power"]["cases"][index]
    design = read(pkg / "design.json")
    mixed = "mixed_cases" in design
    if mixed:
        assert row["index"] == index
        c = design["mixed_cases"]["cases"][index]["conditions"]
        assert row.get("conditions", c) == c
        row = dict(row, conditions=c)
    q, pads = matrix_request(design, row["conditions"])
    if mixed:
        # Adaptive supply planes may exceed the export budget. The private
        # nets have known contacts and no unrelated rail loads.
        # Still solve the complete board with all the original conditions.
        q["electric_nets"] = sorted(
            {pads[t] for t in row["conditions"]["bias_injections_a"]}
        )
    target = folder / "currents" / f"{key}-{index}.json"
    path = target.with_suffix(".json.gz")
    meta = dict(
        input_sha256=sha256(enc(q)).hexdigest(), receipt=sha(pkg / "receipt.json")
    )
    if split_ground:
        assert not mixed
        return_net = design["board"]["ground"]
        other = [n for n in q["electric_nets"] if n != return_net]
        assert other and return_net in q["electric_nets"]
        batches = [dict(q, electric_nets=nets) for nets in ([return_net], other)]
        meta["requests"] = [sha256(enc(r)).hexdigest() for r in batches]
        if exe:
            conductors, costs = [], []
            for r in batches:
                v, stats = api.measure(exe, r, None, hardware_037.tokenizer())
                costs.append(stats)
                # Only the projection changes. Both solves must cover the
                # whole board with the exact same conditions and solution.
                assert {k: v[k] for k in row["solved"]} == row["solved"]
                detail = [u for u in v["conductors"] if "conductance_s" in u]
                assert sorted(u["net"] for u in detail) == r["electric_nets"]
                assert sum(len(u["conductance_s"]) for u in detail) <= 150_000
                conductors.extend(detail)
            cost = dict(calls=len(costs), batches=costs)
    elif exe:
        v, cost = api.measure(exe, q, None, hardware_037.tokenizer())
        conductors = v["conductors"]
        if mixed:
            conductors = [net for net in conductors if net["net"] in q["electric_nets"]]
            assert v["board"] == row["solved"]["board"] and v["converged"] and v["ok"]
            for field in ("max_rise_k", "copper_w"):
                screens.close(v[field], row["solved"][field], 1e-5)
            assert v["hotspot"][:2] == row["solved"]["hotspot"][:2]
            for pad, ref in row["solved"]["bias_port_offset_v"].items():
                screens.close(v["bias_port_offset_v"][pad], ref, 1e-10)
        else:
            assert {k: v[k] for k in row["solved"]} == row["solved"]
    if exe:
        target.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(enc(conductors), compresslevel=5, mtime=0))
    data = json.loads(gzip.decompress(path.read_bytes()))
    if mixed:
        from math import fsum

        host = row["combined"]["host"]
        internal = host.get("series_copper", []) + host.get("network_copper", [])
        total = fsum(link["links_w"] for link in internal)
        assert total > 0
        for item in data:
            actual = set(item["nodes"])
            net = item["net"]
            active = {p for p in row["conditions"]["bias_injections_a"] if pads[p] == net}
            assert len(active) >= 2 and active <= actual
            assert actual <= {p for p in pads if pads[p] == net}
            if "network_copper" not in host:
                assert len(actual) == 2
        row = dict(
            conditions=dict(row["conditions"], loads=[]),
            solved=dict(row["solved"], terminals=[], copper_w=total),
        )
        meta["scope"] = "private series junctions only, supply planes excluded"
    checked = electrical(row, data, q["electric_nets"], pads)
    if mixed:
        assert checked["terminal_error_v"] < 1e-10
        assert abs(checked["copper_w"] - total) < 1e-13 + 1e-7 * total
    if exe:
        save(
            target,
            dict(
                **meta,
                sha256=sha(path),
                measured=False,
                qualified=False,
                cost=cost,
                audit=checked,
            ),
        )
    out = read(target)
    assert out["sha256"] == sha(path) and all(out[k] == v for k, v in meta.items())
    assert out["measured"] is out["qualified"] is False
    if split_ground:
        assert out['cost']['calls'] == len(out['cost']['batches']) == len(batches)
        for r, stats in zip(batches, out['cost']['batches'], strict=True):
            assert stats['input_bytes'] == len(enc(r))
    assert out["audit"].keys() == checked.keys()
    for k, value in checked.items():
        screens.close(out["audit"][k], value, 1e-10)
    return checked


def points():
    for key in ("triple", "rail", "source", "sink", "heavy", "return"):
        yield key, 1, [8, 16, 32]
    for key in ("hot_fine", "wide_fine", "planes_fine"):
        for i in range(4):
            yield key, i, [8, 16, 32] if i < 2 else [8, 16]


def controls(root):
    import gzip
    import json
    import module_readback

    rejected = []

    def reject(label, check):
        try:
            check()
        except AssertionError:
            rejected.append(label)
            return
        raise AssertionError("accepted mutation " + label)

    for key in ("sink", "source", "triple"):
        pkg = root / key / "package"
        design = read(pkg / "design.json")
        row = read(pkg / "review.json")["power"]["cases"][1]
        receipt = read(pkg / "receipt.json")
        data = json.loads(
            gzip.decompress((root / "currents" / f"{key}-1.json.gz").read_bytes())
        )
        req, pads = matrix_request(design, row["conditions"])
        # Move a current pair while preserving KCL and the total injected current.
        trial = deepcopy(data)
        target = max(trial, key=lambda x: max(map(abs, x["injection_a"])))
        target["injection_a"] = [-v for v in target["injection_a"]]
        reject(
            key + "_delivery",
            lambda: electrical(row, trial, req["electric_nets"], pads),
        )
        trial = deepcopy(row)
        volts = trial["solved"]["bias_port_offset_v"]
        volts[min(volts)] += 1e-3
        reject(
            key + "_potential",
            lambda: electrical(trial, data, req["electric_nets"], pads),
        )
        for field in ("bias_injections_a", "watts"):
            alternative = deepcopy(design)
            values = alternative["source"]["transfer"]["rail_screen"][field]
            if field == "watts":
                values[max(values, key=values.get)] *= 0.8
            else:
                values.update({pad: -i for pad, i in values.items()})
            reject(
                key + "_" + field,
                lambda: module_readback.inspect(
                    receipt["execution"]["brief"], alternative, receipt
                ),
            )
    return rejected


def changes(root):
    def design(k):
        return read(root / k / "package/design.json")

    a, b = design("sink"), design("source")
    x, y = (
        d["source"]["transfer"]["rail_screen"]["bias_injections_a"]["buffer_U.7"]
        for d in (a, b)
    )
    assert x < 0 < y
    assert a["schematic"]["bom"] == b["schematic"]["bom"]
    impact = read(root / "source/edit/session.json")["preview"]["impact"]
    assert impact["nets"] == ["GND", "IN"] and not impact["routes_unchanged"]
    assert sha(root / "sink/package/cam/BOM.csv") == sha(
        root / "source/package/cam/BOM.csv"
    )
    for key in ("heavy", "return", "bare"):
        effect = read(root / key / "edit/session.json")["preview"]["impact"]
        assert effect["board"] == {"copper_um": {"before": None, "after": [70, 70]}}
        assert (
            not effect["routes_unchanged"] and not effect["nets"] and not effect["bom"]
        )
    grids = {}
    for key in ("hot", "wide", "planes"):
        coarse, fine = design(key), design(key + "_fine")
        assert all(coarse[k] == fine[k] for k in ("board", "routes", "schematic"))
        before, after = (
            read(root / name / "package/review.json")["power"]["cases"]
            for name in (key, key + "_fine")
        )
        assert before == after[: len(before)]
        grids[key] = [item["rise_k"] for item in after]
    assert all(
        design(k)["schematic"] == design("hot")["schematic"] for k in ("wide", "planes")
    )
    return dict(dc_pad_ma=[1000 * x, 1000 * y], rise_k=grids)


def study(root, api, exe, before):
    cases, edits, bad, holds = inputs()
    prior = api.fingerprint(before)
    ranges.execute(
        root, api, exe, cases, edits, bad, holds=holds, dc_ports=True, before=prior
    )
    screens.rejected(root, api, holds, exe)
    ranges.compare_cost(
        root, api, cases, {"fanout": "triple"}, "rail_screen", exe, before
    )
    for k in matrix_names(cases):
        matrices(root, k, 1, api, exe)
    for key, index, counts in points():
        screens.reference_point(root, key, index, counts, api, exe)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    return audit(root, api)


def matrix_names(cases):
    return [
        k
        for k, q in cases.items()
        if "rail_screen" in q["brief"]["electrical"] and not k.endswith("_fine")
    ]


def audit(root, api):
    import json
    from common_024 import enc

    cases, edits, bad, holds = inputs()
    frozen = read(root / "freeze.json")
    assert frozen["holds"] == json.loads(enc(holds))
    proof = ranges.verify(root, api, cases, edits, bad)
    assert all(set(v.values()) == {"PASS"} for v in proof["checks"].values())
    screens.rejected(root, api, holds)
    measured = ranges.compare_cost(
        root, api, cases, {"fanout": "triple"}, "rail_screen"
    )
    assert measured["before"] == frozen["before"]
    subset = {
        k: q
        for k, q in cases.items()
        if k in BASELINE or "rail_screen" in q["brief"]["electrical"]
    }
    proof["outcomes"] = screens.review_cases(root, subset, edits, baseline=BASELINE)
    assert set(holds) == {k for k, v in proof["outcomes"].items() if v == "FAIL"}
    proof["rejected"] = len(bad) + len(holds)
    proof["changes"] = changes(root)
    proof["electrical"] = {k: matrices(root, k, 1, api) for k in matrix_names(cases)}
    proof["tampering"] = controls(root)
    proof["references"] = [
        screens.reference_point(root, k, i, sub, api) for k, i, sub in points()
    ]
    return proof
