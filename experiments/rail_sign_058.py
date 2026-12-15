"""Independent sign proof for steady currents on a positive rail.

The source of every perturbation is the same regulated pad. Only DC fixed
copper with nonnegative sink currents is unconditional inside this model.
"""

from collections import Counter
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from math import isfinite, floor as floor_int
import argparse
import json

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

import mcu_leakage_056 as leakage_review
from mcu_leakage_056 import assess, TDK, PRODUCT
from sheet_review.cuts import proof
from sheet_review.plane import need
from sheet_review.port_bound import assemble, binary, rounded
from sheet_review.rational import Exact

RATING = "https://www.vishay.com/docs/20035/dcrcwe3.pdf"
ORDERING = "https://product.tdk.com/en/contact/faq/capacitors-0117.html"
MLCC = "https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf"
R = 1 << 68


def unique(items):
    table = dict(items)
    need(len(table) == len(items), "duplicate JSON key")
    return table


def read(path, expected):
    raw = path.read_bytes()
    need(sha256(raw).hexdigest() == expected, "untrusted " + path.name)

    def reject(k):
        raise ValueError("nonfinite JSON: " + k)

    def finite(s):
        n = float(s)
        need(isfinite(n), "nonfinite JSON number")
        return n

    return json.loads(
        raw, object_pairs_hook=unique, parse_constant=reject, parse_float=finite
    )


def digest(obj):
    return sha256(
        json.dumps(
            obj,
            sort_keys=True,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def span(pair):
    return [rounded(v, up) for v, up in zip(pair, [False, True], strict=True)]


def subject(src):
    leakage = assess(src)
    p = src["supply_audit"]
    sc = src["schematic"]
    pairs = p["supply_groups"]["pairs"]
    obs = pairs["VDDA"][0]
    lows = {k: pair[0] for k, pair in pairs.items() if k.startswith("VDD_")}
    reg = p["regulator_id"]
    source = src["terminal_map"][reg + ".OUT"]
    [net] = [n for n, term in sc["nets"].items() if source in term]
    part = {v["id"]: v for v in src["board"]["parts"]}
    need(len(part) == len(src["board"]["parts"]), "duplicate component")
    chip = src["mux"]["controller"]

    def claim(owner, role, kind):
        [pin] = [
            x[0] for x in part[owner]["package"]["sites"] if x[1:3] == [role, kind]
        ]
        pad = owner + "." + pin
        need(
            src["terminal_map"][owner + "." + role] == pad
            and part[owner]["bind"][pin] == net,
            "port orientation",
        )
        return pad

    [origin] = {x["source"][0] for x in p["domains"] if x["net"] == net}
    need(
        source == claim(reg, "OUT", "source") == origin
        and obs == claim(chip, "VDDA", "power")
        and all(pin == claim(chip, label, "power") for label, pin in lows.items()),
        "signed transfer orientation",
    )
    physical = {
        k + "." + pin
        for k, a in part.items()
        for pin, wire in a["bind"].items()
        if wire == net
    }
    need(
        physical == set(sc["nets"][net]) and len(physical) == len(sc["nets"][net]),
        "positive terminal binding",
    )
    sinks = sorted(physical - {source})
    caps = {
        n: {k: v["mpn"] for k, v in leakage["rails"][n]["items"].items()}
        for n in (net, p["split"]["net"])
    }
    ownership = {}
    for branch, row in p["demand"]["rails"][net]["branches"].items():
        for pin in branch.split("+"):
            need(pin not in ownership, "overlapping sink")
            ownership[pin] = row["scope"]
    need(
        set(ownership) == set(sinks)
        and {obs, *lows.values()} <= set(sinks)
        and len(lows) == 2
        and len(caps[net]) + len(caps[p["split"]["net"]])
        == leakage["direct_output_count"],
        "incomplete sink set",
    )
    for rail, items in caps.items():
        for pin, mpn in items.items():
            key, digit = pin.split(".")
            part_row = part[key]
            provenance = part_row["package"]["source"]["ref"]
            if provenance != PRODUCT + mpn:
                expected = (
                    "fe4569658092a78b0de2687e0423b3262e97f757e62dff1a195de8e662b2e166"
                )
                need(
                    mpn in TDK
                    and provenance == "catalog:" + mpn + " SHA256 " + expected,
                    "component evidence",
                )
                card = read(
                    Path(leakage_review.__file__).resolve().parents[1]
                    / "library"
                    / (mpn + ".json"),
                    expected,
                )
                need(
                    card["mpn"] == mpn
                    and card["package"] == part_row["package"]["kind"]
                    and card["manufacturer"] == "TDK",
                    "catalog identity",
                )
            need(
                mpn in TDK
                and sc["bom"][key] == mpn == part_row["mpn"]
                and part_row["package"]["kind"].removeprefix("C") == TDK[mpn][3]
                and part_row["bind"] == {digit: rail, "2": src["board"]["ground"]}
                and pin in sc["nets"][rail],
                "capacitor suffix",
            )
    ref = p["preload"]["id"]
    pin = ref + ".1"
    need(
        sc["bom"][ref] == part[ref]["mpn"] == "CRCW08052K20FKEA"
        and part[ref]["package"]["kind"] == "R0805"
        and part[ref]["bind"] == {"1": net, "2": src["board"]["ground"]}
        and pin in sinks
        and ref + ".2" in sc["nets"][src["board"]["ground"]],
        "unsupported preload",
    )
    return dict(
        net=net,
        source=source,
        high=obs,
        low=lows,
        preload=pin,
        sinks=sinks,
        scope=ownership,
        swd=leakage["swd"]["pad"],
        capacitors=caps,
        separate_rail=p["split"]["net"],
        separate_scope="The other regulated positive rail does not enter this differential probe under an independent positive-port model. Return and upstream coupling are not bounded.",
        rated_only={
            k: {
                "source": PRODUCT + k,
                "condition": "Rated voltage, specification test at 60 s only. No extrapolation to lower applied voltage or elevated temperature.",
                "rated_v": TDK[k][1],
                "ir_mohm": TDK[k][2],
                "test_ma": span([F(TDK[k][1], TDK[k][2] * 1000)] * 2),
            }
            for k in sorted({mpn for items in caps.values() for mpn in items.values()})
        },
        unknown=leakage["unknown"],
        working_ma=leakage["operating_upper_ma"],
    )


def preload(src, ports):
    p = src["supply_audit"]
    vmin, vmax = map(F, p["output_spec_v"])
    task = src["source"]
    cold, hot = map(F, task["ambient_c"])
    hot += F(task["max_rise_c"])
    dt = max(abs(hot - 20), abs(cold - 20))
    rlo = 2200 * F(99, 100) * (1 - dt / 10000)
    rhi = 2200 * F(101, 100) * (1 + dt / 10000)
    lower = vmin * 1000 / rhi
    upper = vmax * 1000 / rlo
    need(
        -55 <= cold <= hot <= 155
        and 0 < lower <= upper
        and all(
            abs(x - F(p["preload"][k])) < F(1, 10**10)
            for x, k in [(lower, "min_ma"), (upper, "max_ma")]
        ),
        "preload condition drift",
    )
    return (lower, upper), dict(
        pad=ports["preload"],
        r_ohm=span((rlo, rhi)),
        target_pad_v=span((vmin, vmax)),
        conditional_ma=span((lower, upper)),
        film_c=span((cold, hot)),
        source=RATING,
        limitations="Requires target voltage at preload pads, initial tolerance, 20 C reference, no service drift. Does not prove regulation.",
    )


def evaluate(ports, current, rows):
    lower, upper = current
    need(0 < lower <= upper, "preload current range")
    need(set(rows) == set(ports["low"]), "ordered pairs")
    out = {}
    for name, terms in rows.items():
        need(set(terms) == set(ports["sinks"]), "missing sign term")
        need(all(x <= y for x, y in terms.values()), "inverted gain")
        negative = sorted(pin for pin, (x, y) in terms.items() if y < 0)
        open_terms = sorted(pin for pin, (x, y) in terms.items() if x < 0 <= y)
        fixed = sorted(pin for pin, (x, y) in terms.items() if x == y == 0)
        guaranteed = not negative and not open_terms
        floor = terms[ports["preload"]][0] * lower
        peak = max(y for _, y in terms.values())
        probe = terms[ports["swd"]][1]
        witness = None
        # Compensate a negative connector load with an equal positive draw
        # at the high pin. Net regulator current is still positive.
        delta = terms[ports["swd"]][0] - terms[ports["high"]][1]
        if guaranteed and delta > 0:
            rise = terms[ports["preload"]][1] * upper
            amplitude = floor_int(rise / delta) + 1
            final = rise - amplitude * delta
            need(final < 0, "reverse witness")
            witness = dict(
                swd_ma=-amplitude,
                high_ma=amplitude,
                other_excluding_preload_ma=0,
                upper_uv=rounded(final, True),
                scope="Algebraic reversal at all stated preload currents. No actual probe, MCU mode or pin-current limit asserted.",
            )
        out[name] = dict(
            counterexample_without_direction=witness,
            status="COUNTEREXAMPLE"
            if negative
            else "UNKNOWN"
            if open_terms
            else "NONNEGATIVE",
            negative=negative,
            uncertain=open_terms,
            exact_zero=fixed,
            coefficients_uv_per_ma={k: span(t) for k, t in terms.items()},
            preload_margin_uv=rounded(floor, False) if guaranteed else None,
            reverse_sum_ceiling_ma=rounded(floor / peak, False)
            if guaranteed and peak > 0
            else None,
            reverse_swd_only_ceiling_ma=rounded(floor / probe, False)
            if guaranteed and probe > 0
            else None,
        )
    return out


def plate(src, ports, item, audit=None):
    m = assemble(src, item["planes"], 75, audit=audit)
    cuts = proof(src)
    solver = Exact(src, m, cuts)
    pos = ports["source"]
    out = {}
    for label, low in ports["low"].items():
        row = {}
        for k in ports["sinks"]:
            mid, rad = solver.term((ports["high"], low), pos, k)
            row[k] = ((mid - rad) * 1000, (mid + rad) * 1000)
        out[label] = row
    return out


def finite_graph(ports, g):
    """Reciprocal one-amp drive. Exact KCL on binary edge values bounds solve error."""
    n = g["nodes"]
    edges = g["conductance_s"]
    terminal = g["ports"]
    need(
        type(n) is int
        and type(g["edges"]) is int
        and 2 <= n <= 250000
        and len(edges) >= n - 1
        and len(edges) == g["edges"] <= 1200000
        and set(terminal) == {ports["source"], *ports["sinks"]}
        and len(set(terminal.values())) == len(terminal)
        and all(type(i) is int and 0 <= i < n for i in terminal.values()),
        "matrix terminals",
    )
    need(
        all(
            type(i) is int
            and type(j) is int
            and i != j
            and 0 <= i < n
            and 0 <= j < n
            and type(y) in (float, int)
            and 0 < y < 1e15
            and isfinite(y)
            for i, j, y in edges
        ),
        "invalid graph",
    )
    a, b, y = np.asarray(edges).T
    i, j = a.astype(int), b.astype(int)
    lap = coo_matrix(
        (np.r_[y, y, -y, -y], (np.r_[i, j, i, j], np.r_[i, j, j, i])), shape=(n, n)
    ).tocsc()
    ys, e = binary(y)
    adj = [[] for _ in range(n)]
    for (a, b, _), num in zip(edges, ys, strict=True):
        weight = -(-(R << e) // num)
        adj[a].append((b, weight))
        adj[b].append((a, weight))

    def paths(start, cut=None):
        cost = {start: 0}
        queue = [start]
        for point in queue:
            for peer, w in adj[point]:
                if peer != cut and peer not in cost:
                    cost[peer] = cost[point] + w
                    queue.append(peer)
        return cost

    supply = terminal[ports["source"]]
    high = terminal[ports["high"]]
    bound = paths(supply)
    need(len(bound) == n, "island")
    lu = splu(lap[1:, 1:], permc_spec="MMD_AT_PLUS_A")
    out = {}
    proofs = {}
    for label, pin in ports["low"].items():
        low = terminal[pin]
        rhs = np.zeros(n)
        rhs[high] = 1
        rhs[low] = -1
        v = np.r_[0.0, lu.solve(rhs[1:])]
        vi, bits = binary(v)
        current = (vi[i] - vi[j]) * ys
        mismatch = [0] * n
        for (a, b, _), mag in zip(edges, current, strict=True):
            mismatch[a] += mag
            mismatch[b] -= mag
        unit = 1 << (e + bits)
        mismatch[high] -= unit
        mismatch[low] += unit
        need(sum(mismatch) == 0, "unbalanced residual")
        l1 = F(sum(map(abs, mismatch)), unit)
        need(l1 < F(1, 10**6), "excessive KCL residual")
        downstream = paths(low, high)
        row = {}
        unforced = []
        for k in ports["sinks"]:
            jx = terminal[k]
            # A unit drive between supply and jx produces a range no larger
            # than any series path resistance. Apply reciprocity to residuals.
            rad = l1 * F(bound[jx], R)
            mid = F(vi[supply] - vi[jx], 1 << bits)
            if supply not in downstream and jx not in downstream:
                need(abs(mid) <= rad, "zero contradicts residual")
                unforced.append(k)
                mid = rad = F()
            row[k] = ((mid - rad) * 1000, (mid + rad) * 1000)
        out[label] = row
        proofs[label] = dict(
            kcl_l1_a=rounded(l1, True),
            cut=supply not in downstream,
            forced_zeros=sorted(unforced),
        )
    return out, proofs


def certified(path, token, source, n):
    item = read(path, token)
    need(
        item["n"] == n and item["source"] == source and item["planes"], "different mesh"
    )
    for plane in item["planes"].values():
        for k in ("lo", "hi"):
            v = plane[k].get("verification", {})
            need(
                v.get("rounding_guard_squares", 0) > 0
                and v.get("relative_energy_guard", 0) > 0
                and (k == "lo" or v.get("after_quanta") == 0),
                "uncertified plate",
            )
    return item


def summary(rows):
    values = [entry for row in rows for entry in row["bounds"].values()]
    terms = Counter()
    for entry in values:
        for x, y in entry["coefficients_uv_per_ma"].values():
            terms[
                "positive"
                if x > 0
                else "negative"
                if y < 0
                else "zero"
                if x == y == 0
                else "uncertain"
            ] += 1

    def worst(key):
        seq = [entry[key] for entry in values]
        return min(seq) if seq and None not in seq else None

    witnesses = [entry["counterexample_without_direction"] for entry in values]
    common = (
        bool(witnesses)
        and all(witnesses)
        and len({w["swd_ma"] for w in witnesses}) == 1
    )
    return dict(
        terms=dict(terms),
        models=len(rows),
        directions=len(values),
        preload_margin_uv=worst("preload_margin_uv"),
        reverse_sum_ceiling_ma=worst("reverse_sum_ceiling_ma"),
        reverse_swd_only_ceiling_ma=worst("reverse_swd_only_ceiling_ma"),
        common_counterexample=dict(
            swd_ma=witnesses[0]["swd_ma"],
            high_ma=witnesses[0]["high_ma"],
            max_upper_uv=max(w["upper_uv"] for w in witnesses),
        )
        if common
        else None,
        scope="Intersection of the listed signed DC models only. Not a bound for arbitrary geometries or tap currents.",
    )


def verify(project, sheets, continuum, expected_sha256):
    checked = read(continuum, expected_sha256)
    pkg = project / "cold/initial/package"
    receipt = read(pkg / "receipt.json", checked["package_sha256"])
    src = read(pkg / "source.json", checked["source"])
    loads = read(project / "loads.json", checked["loads_sha256"])
    need(
        receipt["entries"]["source.json"] == loads["source_sha256"] == checked["source"]
        and receipt["revision"] == checked["revision"]
        and receipt["board"] == src["key"] == loads["board"]
        and src["board"]["planes"] == checked["layers"]
        and checked["qualified"] is False
        and receipt["qualified"] is False,
        "source lineage",
    )
    ports = subject(src)
    current, pre = preload(src, ports)
    need(
        loads["load_unknown"] == ports["unknown"]
        and loads["operating_load_max_ma"] == ports["working_ma"],
        "load evidence drift",
    )
    rows = []
    stages = checked["refinements"]
    for n in (96, 128):
        token = stages[str(n)]["matrix_artifact"]
        obj = certified(sheets / f"mesh-{n}.json", token, checked["source"], n)
        stage = stages[str(n)]
        witness = {
            net: {
                side: {k: v for k, v in side_obj.items() if k not in ("z", "initial")}
                for side, side_obj in group.items()
            }
            for net, group in obj["planes"].items()
        }
        need(
            witness == stage["witnesses"]
            and set(witness) == set(checked["layers"].values()),
            "plate metadata",
        )
        audit = {}
        values = plate(src, ports, obj, audit=audit)
        need(
            set(audit) == set(stage["ports"])
            and all(
                all(
                    row[k] == stage["ports"][net][k] for k in ("bits", "nodes", "edges")
                )
                and all(
                    row[s]["unknowns"] == stage["ports"][net][s]["unknowns"]
                    for s in ("lo", "hi")
                )
                for net, row in audit.items()
            ),
            "plate shape",
        )
        rows.append(
            dict(
                model="sheet",
                n=n,
                sha256=token,
                proof=audit[ports["net"]],
                bounds=evaluate(ports, current, values),
            )
        )
    for pitch in (500, 400):
        [dc] = [d for d in loads["dc"] if d["grid_um"] == pitch]
        meta = checked["grids"][str(pitch)]
        need(
            dc["matrix_sha256"] == meta["base_matrix"]
            and dc["exe_sha256"] == checked["engine"]
            and dc["nodes"] == meta["nodes"]
            and dc["routes_sha256"] == digest(src["routes"])
            and dc["refine"] == 4
            and dc["copper_c"] == 75,
            "matrix origin",
        )
        for form, folder, key, req in [
            ("base", project / str(pitch), "base_matrix", dc["request_sha256"]),
            ("circle", sheets / str(pitch), "circle_matrix", meta["candidate_request"]),
        ]:
            q = read(folder / "request.json", req)
            y = read(folder / "answer.json", meta[key])
            need(
                q["op"] == "rail_envelope"
                and q["matrices"] is True
                and q["board"] == src["board"]
                and q["routes"] == src["routes"]
                and q["domains"] == src["supply_audit"]["domains"]
                and q.get("circular_land", False) is (form == "circle")
                and y.get("circular_land", False) is (form == "circle")
                and y["ok"] is True
                and y["board"] == src["key"]
                and y["pitch_um"] == q["pitch_um"] == pitch
                and y["plane_refinement"] == q["plane_refinement"] == 4
                and y["copper_c"] == q["copper_c"] == 75
                and not y["contact_retries"]
                and sum(c["nodes"] for c in y["conductors"].values())
                == meta["nodes" if form == "base" else "candidate_nodes"],
                "native identity",
            )
            values, proofs = finite_graph(ports, y["conductors"][ports["net"]])
            rows.append(
                dict(
                    model=form,
                    pitch_um=pitch,
                    sha256=meta[key],
                    proofs=proofs,
                    bounds=evaluate(ports, current, values),
                )
            )
    counters = Counter(v["status"] for item in rows for v in item["bounds"].values())
    return dict(
        schema="RailSign/1",
        continuum=expected_sha256,
        source=checked["source"],
        solver=checked["engine"],
        board=src["key"],
        ports=ports,
        preload=pre,
        results=rows,
        signs=dict(counters),
        summary=summary(rows),
        references=[MLCC, ORDERING, RATING],
        scope="DC only at 75 C. Same positive source for every sink. Reverse budgets test ordering only, are not admissible currents. No bound on actual leakage, SWD, startup, current, voltage or temperature.",
        operating_qualified=False,
        adopted=False,
        measured=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "sheets", "continuum"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--expect-sha256", required=True)
    opt = parser.parse_args()
    print(
        json.dumps(
            verify(opt.project, opt.sheets, opt.continuum, opt.expect_sha256),
            sort_keys=True,
            allow_nan=False,
            indent=2,
        )
    )
