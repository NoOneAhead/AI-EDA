"""Zero lower bounds for independently optional nonnegative supply currents.

Internal to resolve.certify. Both the terminal transfer and the reciprocal
articulation certificate are regenerated from the same matrix, never accepted
as an external authority. Correct only the signed support observation in a
copy. Original coefficients and the raw magnitude test remain unchanged.
"""

from copy import deepcopy
from itertools import product
from math import isfinite

import rail_sign_058 as sign
import rail_topology_058 as topology
from mcu_supply_f0 import check
from .components import model
from .plane import need

MODES = ("domains", "declared_domains")


def number(x):
    return type(x) in (int, float) and isfinite(x)


def zero(pair):
    return (
        isinstance(pair, list)
        and len(pair) == 2
        and all(number(x) and x == 0 for x in pair)
    )


def axes(d):
    """The current columns of both banks must cover exactly the same boundary."""
    check(d)
    p = sign.subject(d)
    g, _ = topology.returns(d, p)
    names = {p["net"], p["separate_rail"], "VIN", g["net"]}
    need(len(names) == 4, "mixed rails")
    nets = d["schematic"]["nets"]
    terminals = {n: set(nets[n]) for n in names}
    need(
        sum(len(nets[n]) for n in names) == len(set.union(*terminals.values())),
        "aliased rail ports",
    )
    by_pin = {pin: n for n, ps in terminals.items() for pin in ps}
    need(terminals[p["net"]] == {p["source"], *p["sinks"]}, "positive port coverage")
    signatures = []
    for mode in MODES:
        drives = {}
        owners = {}
        links = set()
        for b in d["supply_audit"][mode]:
            name, n, amp = b["name"], b["net"], b["current_a"]
            need(
                number(amp)
                and amp >= 0
                and number(1000 * amp)
                and n in names - {g["net"]}
                and name not in drives,
                "invalid or repeated current bank",
            )
            pos, neg = b["source"]
            need(
                by_pin[pos] == n
                and by_pin[neg] == g["net"]
                and ((neg == g["source"]) == (n == "VIN"))
                and owners.setdefault(n, (pos, neg)) == (pos, neg)
                and ((pos == p["source"]) == (n == p["net"])),
                "source or reference mixing",
            )
            binding = []
            for pad, role, net in [(pos, "feed", n), (neg, "returns", g["net"])]:
                destination = b[role]
                need(
                    isinstance(destination, list)
                    and destination
                    and len(set(destination)) == len(destination)
                    and all(
                        by_pin.get(k) == net and k != pad and k != g["source"]
                        for k in destination
                    ),
                    "mixed or duplicated supply/return",
                )
                binding.append(tuple(sorted(destination)))
                links.update((pad, k) for k in destination)
            drives[name] = (n, pos, neg, *binding)
        need(set(owners) == names - {g["net"]}, "missing domain rail")
        signatures.append((drives, links))
    need(signatures[0] == signatures[1], "different domain axes")
    return p, g, by_pin, links


def capture(d, pairs, rows, scratch):
    """Called by mcu_supply_f0.audit's existing sparse transfer hook."""
    p, _, by_pin, links = axes(d)
    need(
        not scratch
        and len(pairs) == len(links)
        and set(pairs) == links
        and rows.keys() == by_pin.keys(),
        "missing transfer port or column",
    )
    for pin, v in rows.items():
        need(
            len(v) == len(pairs)
            and all(
                isfinite(x) and (by_pin[pin] == by_pin[a] or x == 0)
                for x, (a, b) in zip(v, pairs, strict=True)
            ),
            "coupled or nonfinite rail transfer",
        )
    gains = {
        k: [
            1000 * float(a - b) for a, b in zip(rows[p["high"]], rows[pad], strict=True)
        ]
        for k, pad in p["low"].items()
    }
    data = dict(columns=[list(pair) for pair in pairs], uv_per_ma=gains, board=d["key"])
    scratch.update(data, sha256=sign.digest(data))


def lower(graph, label, banks, recorded, reference, projection):
    t = graph["cuts"][label]
    kcl = graph["kcl_positive"][label]
    signs = graph["bounds"][label]
    need(
        t["status"] == "ONE_BOUNDARY"
        and kcl["cut"] is True
        and signs["status"] == "NONNEGATIVE"
        and signs["negative"] == []
        and signs["uncertain"] == [],
        "no one-boundary proof",
    )
    proof = t["proof"]
    coefficients = signs["coefficients_uv_per_ma"]
    isolated = set(proof["isolated"])
    downstream = set(proof["downstream"])
    need(
        proof["isolated"]
        == signs["exact_zero"]
        == kcl["forced_zeros"]
        == sorted(isolated)
        and proof["downstream"] == sorted(downstream)
        and graph["high"] in isolated
        and graph["low"][label] in downstream
        and not isolated & downstream
        and isolated | downstream == coefficients.keys(),
        "incomplete cut coverage",
    )
    need(
        all(
            zero(v)
            if k in isolated
            else len(v) == 2 and all(map(number, v)) and 0 < v[0] <= v[1]
            for k, v in coefficients.items()
        ),
        "indeterminate sign",
    )
    need(zero(reference), "continuous sign not proven")
    source = graph["source"]
    for (a, b), gain in projection.items():
        need(number(gain), "nonfinite probe gain")
        if a != source:
            need(gain == 0, "non-target or ground coupling")
        elif b not in isolated:
            lo, hi = coefficients[b]
            # Every non-structural term must agree with the fresh reciprocal
            # enclosure. No voltage tolerance and no rounded sign comparison.
            need(lo <= gain <= hi, "non-structural gain outside certificate")
    minimum = maximum = 0.0
    attainable = []
    expected = []
    for bank in banks:
        origin, ground = bank["source"]
        if origin != source:
            continue
        current = bank["current_a"]
        need(number(current) and current >= 0, "negative current")
        choices = [
            (projection[origin, f] + projection[ground, r], f, r)
            for f, r in product(bank["feed"], bank["returns"])
        ]
        attainable.append(
            min([0.0, *(coefficients[pad][0] * current * 1000 for pad in bank["feed"])])
        )
        gain, f, r = min(choices)
        low = gain * current
        if low < 0:
            need(f in isolated, "non-structural reversal")
            minimum += low
            expected.append(
                dict(
                    domain=bank["name"],
                    feed=f,
                    ground=r,
                    current_ma=current * 1000,
                    mv=low,
                )
            )
        maximum += max(0.0, max(choices)[0] * current)
    lo, hi = recorded["interval_mv"]
    need(
        number(lo) and number(hi) and (lo, hi) == (minimum, maximum),
        "raw extrema not reproduced",
    )
    witnesses = recorded["minimum_witness"]
    need(
        witnesses == expected
        and all(number(w["current_ma"]) and number(w["mv"]) for w in witnesses),
        "unreproduced minimum assignment",
    )
    # Independent relaxed banks can all be off, including the preload.
    # VIN and GND have identically zero projection. The remaining nonzero
    # transfer coefficients are positive. This gives an attained minimum.
    need(attainable, "no signed bank")
    return sum(attainable)


def replay(src, reports, rows, pairs):
    from .resolve import request

    p, g, by_pin, links = axes(src)
    ref = topology.strip(src, p)
    models = {n: model(src, n)[0] for n in set(by_pin.values())}
    need(
        len(reports) == len(rows) >= 2
        and len({r["pitch"] for r in rows}) == len(rows)
        and len({r["answer"] for r in rows}) == len(rows),
        "missing or duplicate grids",
    )
    revised = []
    proofs = []
    for raw, graph in zip(reports, rows, strict=True):
        need(
            raw["board"] == src["key"]
            and raw["routes_sha256"] == sign.digest(src["routes"])
            and raw["matrix_sha256"] == graph["answer"]
            and raw["grid_um"] == graph["pitch"]
            and graph["request_semantics"]
            == sign.digest(request(src, graph["pitch"], "polar"))
            and raw["refine"] == graph["refine"]
            and graph["ground_reference"] == g["source"]
            and all(graph[k] == p[k] for k in ("high", "low", "source")),
            "wrong signed operator",
        )
        need(
            graph["nets"].keys() == models.keys()
            and all(
                graph["nets"][n]["terminal_count"] == len(pins)
                and graph["nets"][n]["port_sha256"] == sign.digest(sorted(pins.items()))
                for n, pins in models.items()
            ),
            "incomplete rail topology",
        )
        need(
            all(
                graph[k].keys() == p["low"].keys()
                for k in ("cuts", "bounds", "kcl_positive")
            ),
            "probe set",
        )
        for label in p["low"]:
            cut = graph["cuts"][label]
            need(
                cut["status"] == ref[label]["status"] == "ONE_BOUNDARY"
                and all(
                    cut["proof"][k] == ref[label]["proof"][k]
                    for k in ("downstream", "isolated")
                )
                and graph["bounds"][label]["coefficients_uv_per_ma"].keys()
                == set(p["sinks"]),
                "cut differs from whole-board support",
            )
        gain = raw["signed_gains"]
        cols = [tuple(x) for x in gain["columns"]]
        need(
            gain["board"] == src["key"]
            and gain["sha256"]
            == sign.digest({k: v for k, v in gain.items() if k != "sha256"})
            and len(cols) == len(links)
            and set(cols) == links
            and gain["uv_per_ma"].keys() == p["low"].keys(),
            "stale or incomplete signed gains",
        )
        report = deepcopy(raw)
        account = {}
        need(
            report["terminal_voltage"]["bounds"].keys() == set(MODES),
            "current mode set",
        )
        for mode in MODES:
            bounds = report["terminal_voltage"]["bounds"][mode]
            table = bounds["VDDA_to_digital"]
            need(table.keys() == {"VDDA_minus_" + k for k in p["low"]}, "probe scope")
            before = bounds["minimum_VDDA_mv"]
            need(
                number(before)
                and before == min(v["interval_mv"][0] for v in table.values())
                and bounds["ordering_proven_in_model"] is (before >= 0),
                "raw signed summary",
            )
            need(zero(pairs["margin/vdda/" + mode]), "unresolved lower margin")
            for label in p["low"]:
                field = "VDDA_minus_" + label
                key = "differential/" + mode + "/" + field + "/lo"
                record = table[field]
                column = dict(zip(cols, gain["uv_per_ma"][label], strict=True))
                minimum = lower(
                    graph, label, src["supply_audit"][mode], record, pairs[key], column
                )
                account[key] = dict(
                    raw_uv=record["interval_mv"][0] * 1000,
                    exact_minimum_uv=minimum,
                    witnesses=record["minimum_witness"],
                )
                record["interval_mv"][0] = minimum / 1000
            bounds["minimum_VDDA_mv"] = min(v["interval_mv"][0] for v in table.values())
        proofs.append(
            dict(matrix=graph["answer"], pitch_um=graph["pitch"], probe_zero=account)
        )
        revised.append(report)
    return revised, proofs
