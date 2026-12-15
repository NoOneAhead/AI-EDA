"""Direction theorem and local ground shifts on a sealed rail_sign_058 input."""

import argparse
from collections import defaultdict
from fractions import Fraction as F
import json
from math import isfinite
from pathlib import Path

import rail_sign_058 as base
from mcu_supply_f0 import PAIRS
from sheet_review.components import model
from sheet_review.plane import need, planes
from sheet_review.port_bound import UNIT, edges, rounded


def vector(x):
    return [rounded(t, flag) for t, flag in zip(x, [False, True], strict=True)]


def sign_flip(x):
    return -x[1], -x[0]


def bounds(a, b):
    values = [x * y for x in a for y in b]
    return min(values), max(values)


def add(*args):
    return tuple(sum(q[i] for q in args) for i in (0, 1))


def partition(pins, links, p):
    """Connected positive resistor graph; verify the *only* boundary is h.

    None as an edge cost means a plane incidence (no numerical lower bound).
    Parallel edges are combined at their actual conductance limit.
    """
    g = defaultdict(dict)
    for a, b, r in links:
        need(a != b and (r is None or type(r) is F and r > 0), "positive finite links")
        if b in g[a]:
            old = g[a][b]
            r = old * r / (old + r) if old and r else None
        g[a][b] = g[b][a] = r
    need(
        set(pins) == {p["source"], *p["sinks"]}
        and len(pins) == len(set(pins.values()))
        and set(pins.values()) <= g.keys(),
        "port binding",
    )
    h, source = pins[p["high"]], pins[p["source"]]
    need(
        h != source
        and len(set(p["low"].values()) | {p["source"], p["high"]}) == len(p["low"]) + 2,
        "probe endpoints",
    )

    def region(start, skip=None):
        q = [start]
        seen = {start}
        for n in q:
            for j in g[n]:
                if j != skip and j not in seen:
                    seen.add(j)
                    q.append(j)
        return seen

    need(len(region(source)) == len(g), "open graph")

    out = {}
    for tag, pad in p["low"].items():
        inside = region(pins[pad], h)
        if source in inside:
            out[tag] = dict(status="BYPASS", proof=None)
            continue
        active = sorted(k for k, n in pins.items() if n in inside)
        # A serial prefix before the first tap, device or branch is traversed
        # by the whole current. Never count a plane incidence as resistance.
        node = h
        prev = None
        trunk = []
        terminals = set(pins.values())
        while node == h or node not in terminals:
            choices = [b for b in g[node] if b != prev and b in inside]
            if len(choices) != 1:
                break
            nxt = choices[0]
            need(nxt != h, "trunk cycle")
            r = g[node][nxt]
            if r is None:
                break
            trunk.append((node, nxt, r))
            prev, node = node, nxt
            need(len(trunk) <= len(g), "trunk overrun")
        lower = sum((r for _, _, r in trunk), F())
        out[tag] = dict(
            status="ONE_BOUNDARY",
            proof=dict(
                count=len(inside),
                downstream=active,
                isolated=sorted(set(p["sinks"]) - set(active)),
                preload_inside=p["preload"] in active,
                series=[
                    dict(start=a, end=b, min_ohm=rounded(r, False)) for a, b, r in trunk
                ],
                trunk_min_uv_per_ma=rounded(lower * 1000, False),
            ),
        )
    return out


def strip(src, p):
    net = p["net"]
    terminals, arcs = model(src, net)
    # Conditional lower bound for the entire metallic prefix at 0..75 C.
    need(
        src["source"]["ambient_c"][0] == 0
        and sum([src["source"]["ambient_c"][1], src["source"]["max_rise_c"]]) == 75,
        "temperature window",
    )
    rho = F(1724, 100000) * (1 - F(393, 100000) * 20)
    links = [(a, b, rho * F(UNIT, y[1])) for a, b, y in edges(src, net, arcs)]
    [pair] = [
        (layer, area)
        for layer, name, area in planes(src["board"], src["routes"])
        if name == net
    ]
    layer, area = pair
    taps = {(layer, x, y) for x, y, d in area.contacts}
    need(
        taps
        and taps <= {t for a, b, _ in links for t in (a, b)}
        and terminals[p["high"]] not in taps,
        "plane incidence",
    )
    # All plane contacts share a single connected region. This star is only
    # for component membership, not an electrical substitution.
    links.extend((t, ("plane", layer), None) for t in taps)
    return partition(terminals, links, p)


def native(g, p):
    need(
        type(g["nodes"]) is int
        and set(range(g["nodes"]))
        == {i for a, b, y in g["conductance_s"] for i in (a, b)}
        and len(g["conductance_s"]) == g["edges"],
        "native topology",
    )

    def links():
        for a, b, y in g["conductance_s"]:
            need(
                type(y) in (float, int) and isfinite(y) and 0 < y < 1e15,
                "native conductance",
            )
            yield a, b, 1 / F(y)

    return partition(g["ports"], links(), p)


def returns(src, p):
    domain = src["supply_audit"]
    pairs = domain["supply_groups"]["pairs"]
    ground = src["board"]["ground"]
    reg = domain["regulator_id"]
    ext = domain["split"]
    [reference] = {r["source"][1] for r in domain["domains"] if r["net"] == "VIN"}
    need(reference == src["headers"]["supply"]["id"] + ".2", "input ground")
    terms = dict(
        source=reference,
        high=pairs["VDDA"][1],
        low={k: pairs[k][1] for k in p["low"]},
        net=ground,
        sinks=sorted(set(src["schematic"]["nets"][ground]) - {reference}),
    )
    need(
        set(terms["sinks"])
        == {
            a["id"] + "." + pin
            for a in src["board"]["parts"]
            for pin, net in a["bind"].items()
            if net == ground and a["id"] + "." + pin != reference
        },
        "return ports",
    )
    pre = domain["preload"]["id"]
    pre2 = ext["preload"]
    by_id = {a["id"]: a for a in src["board"]["parts"]}
    need(
        by_id[pre2]["mpn"] == by_id[pre]["mpn"]
        and by_id[pre2]["bind"] == {"1": ext["net"], "2": ground},
        "separate preload",
    )
    chip = src["mux"]["controller"]
    roles = {
        chip + "." + x[0]: x[1]
        for x in by_id[chip]["package"]["sites"]
        if x[2] == "ground"
    }
    chosen = {terms["high"], *terms["low"].values(), pairs["VDDIO2"][1]}
    need(
        chosen == set(roles)
        and len(chosen) == len(terms["low"]) + 2
        and roles[terms["high"]] == "VSSA"
        and all(
            src["terminal_map"][chip + "." + role] == pin for pin, role in roles.items()
        )
        and pairs
        == {name: [chip + "." + str(idx) for idx in xy] for name, xy in PAIRS.items()},
        "adjacent local return model",
    )
    pins = dict(
        analog=terms["high"],
        preload=pre + ".2",
        external_preload=pre2 + ".2",
        external_load=ext["port"][1],
        quiescent=src["terminal_map"][reg + ".GND"],
        external_quiescent=src["terminal_map"][ext["reg"] + ".GND"],
    )
    need(
        set(pins.values()) <= set(terms["sinks"])
        and len(pins) == len(set(pins.values())),
        "return binding",
    )
    for part, label in [(pre, "preload"), (pre2, "external_preload")]:
        [bank] = [r for r in domain["domains"] if r["feed"] == [part + ".1"]]
        need(bank["returns"] == [pins[label]], "preload return")
    [bank] = [r for r in domain["domains"] if r["feed"] == [ext["port"][0]]]
    need(bank["returns"] == [pins["external_load"]], "external return")
    [core] = [
        r
        for r in domain["domains"]
        if p["high"] in r["feed"] and terms["high"] in r["returns"]
    ]
    need(
        set(terms["low"].values()) | {terms["high"]} <= set(core["returns"]),
        "return pairing",
    )
    return terms, pins


def local(signed, ground, pins, p, current):
    """ground drives are connector -> return; current actually flows in reverse."""
    out = {}
    for key, row in signed.items():
        x = row["coefficients_uv_per_ma"]
        positive = tuple(map(F, x[p["preload"]]))
        analog = tuple(map(F, x[p["high"]]))
        g = {tag: sign_flip(ground[key][r]) for tag, r in pins.items()}
        # A local analog-digital observation is Vhigh-Vlow-(Ghigh-Glow).
        # The high pin's positive-side coefficient is zero only with a cut.
        baseline = add(
            bounds(add(positive, sign_flip(g["preload"])), current),
            bounds(sign_flip(g["external_preload"]), current),
        )
        lift = add(g["analog"], sign_flip(analog))
        counter = None
        if lift[0] > 0 and baseline[0] > 0:
            amp = baseline[1] // lift[0] + 1
            witness = add(baseline, sign_flip(bounds(lift, (amp, amp))))
            need(witness[1] < 0, "ground reversal")
            pos = add(bounds(positive, current), bounds(analog, (amp, amp)))
            if pos[0] > 0:
                counter = dict(
                    analog_ma=amp,
                    local_uv=vector(witness),
                    positive_uv=vector(pos),
                    assumption="Both preload currents within their conditional intervals, equal added VDDA to VSSA current, all other incremental currents zero. No simultaneous MCU or regulator operating claim.",
                )
        out[key] = dict(
            ground_difference_uv_per_ma={k: vector(v) for k, v in g.items()},
            local_preloads_only_uv=vector(baseline),
            counterexample=counter,
        )
    return out


def verify(project, sheets, continuum, expected_sha256):
    # Recompute in memory. The standalone sign report is not a trust root.
    report = base.verify(project, sheets, continuum, expected_sha256)
    src = base.read(project / "cold/initial/package/source.json", report["source"])
    p = report["ports"]
    current, _ = base.preload(src, p)
    terms, pins = returns(src, p)
    rows = []
    for item in report["results"]:
        kind = item["model"]
        if kind == "sheet":
            n = item["n"]
            obj = base.certified(
                sheets / f"mesh-{n}.json", item["sha256"], report["source"], n
            )
            structural = strip(src, p)
            ground = base.plate(src, terms, obj)
            evidence = dict(
                n=n,
                series_condition="0..75 C metallic prefix, nominal dimensions and copper law",
            )
        else:
            pitch = item["pitch_um"]
            folder = project if kind == "base" else sheets
            obj = base.read(folder / str(pitch) / "answer.json", item["sha256"])[
                "conductors"
            ]
            structural = native(obj[p["net"]], p)
            ground, residual = base.finite_graph(terms, obj[terms["net"]])
            evidence = dict(
                pitch_um=pitch,
                ground_residual=residual,
                series_condition="Encoded 75 C conductances only",
            )
        for name, t in structural.items():
            if t["status"] != "ONE_BOUNDARY":
                continue
            b = t["proof"]
            signed = item["bounds"][name]
            need(
                set(b["isolated"]) == set(signed["exact_zero"]),
                "topology disagrees with retained zero",
            )
            need(
                signed["status"] == "NONNEGATIVE"
                and all(
                    signed["coefficients_uv_per_ma"][pad][1] >= b["trunk_min_uv_per_ma"]
                    for pad in b["downstream"]
                ),
                "direction conflicts with numeric gain",
            )
            if b["preload_inside"]:
                b["preload_only_floor_uv"] = rounded(
                    current[0] * F(b["trunk_min_uv_per_ma"]), False
                )
        rows.append(
            dict(
                model=kind,
                sha256=item["sha256"],
                cuts=structural,
                **evidence,
                ground=local(item["bounds"], ground, pins, p, current),
            )
        )
    counts = [x["status"] == "ONE_BOUNDARY" for r in rows for x in r["cuts"].values()]
    examples = [x["counterexample"] for r in rows for x in r["ground"].values()]
    return dict(
        schema="RailTopology/1",
        source=report["source"],
        board=report["board"],
        continuum=expected_sha256,
        high=p["high"],
        low=p["low"],
        supply=p["source"],
        return_connector=terms["source"],
        ground_high=terms["high"],
        ground_low=terms["low"],
        return_pins=pins,
        preload=report["preload"],
        rows=rows,
        directions=len(counts),
        one_boundary=sum(counts),
        ground_reversal=sum(x is not None for x in examples),
        scope="Only unchanged topology with local positive conductances and no independent source or backdrive inside the isolated component. A connected passive sheet here means local ohmic conduction obeying the maximum principle, not an arbitrary SPD multiport. No proof of actual operating voltage, return-current split, ground shift, temperature, or qualification.",
        approved=False,
        measured=False,
        adopted=False,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "sheets", "continuum"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--expect-sha256", required=True)
    args = cli.parse_args()
    print(
        json.dumps(
            verify(args.project, args.sheets, args.continuum, args.expect_sha256),
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )
