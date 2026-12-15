"""Recheck cuts, endpoint windows and copper-loss on edited copper only."""

import math
from collections import Counter
from bank_pressure.extract import binding, need
from bank_pressure.selection import identity
from bank_pressure.verify_cut import ordering, verify
from bank_pressure.evaluate import case
from bank_pressure.proof import Direct, reverse, analog
from bank_pressure.endpoint import endpoints
from bank_pressure.loss import confirm


def graph_cut(g, sources, hi, lo):
    # New matrix, disjoint set union with the ordered pad removed. Verify using
    # the independent BFS in bank_pressure.verify_cut, including source count.
    ports = g["ports"]
    n = g["nodes"]
    root = list(range(n))

    def find(x):
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    blocked = ports[hi]
    near = set()
    for a, b, y in g["conductance_s"]:
        need(
            0 <= a < n and 0 <= b < n and a != b and y > 0 and math.isfinite(y),
            "physical edge",
        )
        if blocked in (a, b):
            near.add(a + b - blocked)
        else:
            root[find(a)] = find(b)
    down = {find(ports[x]) for x in lo}
    counts = Counter(find(x) for x in range(n) if x != blocked)
    need({find(v) for v in near} == set(counts), "already disconnected before cut")
    rows = []
    for pin in sources:
        up = find(ports[pin])
        hit = [x for x in lo if find(ports[x]) == up]
        row = dict(
            source=pin,
            higher=hi,
            lower=sorted(lo),
            node=blocked,
            nodes=n,
            upstream_nodes=counts[up],
            downstream_nodes=sum(counts[k] for k in down),
            downstream_components=len(down),
            downstream_neighbors=sum(find(x) in down for x in near),
            reachable_after_cut=hit,
            proved=not hit,
            lower_bound_uv=None if hit else 0.0,
        )
        rows.append(row)
    proof = dict(contacts=rows, proved=all(x["proved"] for x in rows))
    verify(g, proof, sources, hi, lo)
    return proof


def fast_cut(src, t, res):
    hi, lo = ordering(src["supply_audit"])
    [net] = [n for n, x in t["schematic"]["nets"].items() if hi in x]
    outputs = t["power_banks"][net]["ports"]["output"]
    graph = res["conductors"][net]
    cut = graph_cut(graph, outputs, hi, lo)
    cut.update(net=net, pitch_um=res["pitch_um"], graph_sha256=identity(graph))
    return cut


def bound(src, t, row, book, res, cut):
    report = case(src, t, row, book, res)
    need(
        cut["proved"] == all(m["cut"] for m in report["vdduv"]),
        "separator disagrees with package bridge check",
    )
    g = res["conductors"]
    stages = t["power_banks"]
    layout = binding(src, t, row, book)
    vin, _, (source, _), _ = layout
    u = src["supply_audit"]
    pressure = report["pressure"]
    mcu = analog(g[cut["net"]], u, stages, cut["net"], report["vdduv"])
    back = reverse(g[vin], source, stages, pressure)
    windows = endpoints(Direct, g, stages, layout, pressure)
    confirm(Direct, g, report["copper_loss_zero_aux"])
    lo, hi = u["output_spec_v"]
    margins = {
        k: min(
            p["output_at_zero_aux"]["low"] - lo, hi - p["output_at_zero_aux"]["high"]
        )
        * 1e3
        for k, p in pressure.items()
    }
    point = mcu["sweep"]
    declared = {
        k: [
            min(v["declared_uv"][k] for v in point),
            max(v["declared_uv"][k] for v in point),
        ]
        for k in point[0]["declared_uv"]
    }
    fixed = min(k["fixed_total_uv"][0] for k in report["vdduv"])
    relaxed = min(k["relaxed_uv"][0] for k in report["vdduv"])
    need(
        not (
            cut["proved"]
            and min(fixed, relaxed, *[v[0] for v in declared.values()]) < -1e-5
        ),
        "incompatible cut and voltage sign",
    )
    summary = dict(
        margin_mv=margins,
        declared_uv=declared,
        fixed_min_uv=fixed,
        relaxed_numerical_min_uv=relaxed,
        max_reverse_input_ma=max(p["extrema_ma"][1] for p in back["pins"].values()),
        conditional_copper_loss_mw=1000
        * report["copper_loss_zero_aux"]["sum_independent_upper_w"],
        terminal_boundaries=windows["boundaries"],
        terminal_error_v=windows["max_delta_v"],
        kcl_a=max(
            mcu["residual_a"],
            back["residual_a"],
            *[v["residual_a"] for v in windows["conductors"].values()],
        ),
        energy_w=max(
            mcu["energy_w"],
            back["energy_w"],
            *[v["energy_w"] for v in windows["conductors"].values()],
        ),
        reduction_kcl_a=max(r["residual_a"] for r in report["conductors"].values()),
    )
    return summary
