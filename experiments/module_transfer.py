"""Reconstruct connector transfer from checked physical pin assignments.

The independent oracle eliminates prescribed voltages and replaces driven node
equations. It never consumes Rust's circuit, solver or reported matrices.
"""

from math import degrees, isclose, log10, tau
from cmath import phase
from pathlib import Path
import re

import numpy as np

from carrier_physical_061 import canonical
from common_024 import sha
import readback_034 as rb


def _device(name):
    for path in ("", "options", "knowledge"):
        model = Path("library") / path / "electrical" / (name + ".json")
        if model.is_file():
            m = rb.reference(model)
            assert m["mpn"] == name and m["format"] == 1 and m["sources"]
            return m, sha(model)
    raise AssertionError(name)


def _standard(book, digest, name, card, model, model_digest):
    # Derive limits independently of the package's operating-mode claim.
    assert book["schema"] == "PassiveRatings/1"
    if name not in book["parts"]:
        return None
    link = book["parts"][name]
    record = book["profiles"][link["profile"]]
    assert link["model_sha256"] == model_digest
    assert model["mpn"] == card["mpn"] == name
    assert record["maker"] == card["manufacturer"]
    assert record["package"] == card["package"] and card["package"].startswith("R")
    assert record["url"].startswith("https://")
    for obj in (card, model):
        assert record["url"] in [line.split()[0] for line in obj["sources"]]
    assert re.fullmatch("[0-9a-f]{64}", record["pdf_sha256"])
    assert record["document"] and record["revision"] and record["pages"] and record["scope"]
    std, ext = record["standard_w_70c"], record["extended_w_70c"]
    params = model["parameters"]
    assert 0 < std < ext == params["rated_w"] and record["film_max_c"] > 70
    assert 0 < record["rated_v"] == params["rated_v"]
    return dict(
        profile=link["profile"], book_sha256=digest, mode="standard",
        standard_w=std, extended_w=ext, film_max_c=record["film_max_c"],
        pdf_sha256=record["pdf_sha256"],
    )


def _dissipation(tr, identities, cards, passive, values):
    # Compute nominal heating from independent node potentials.
    rows = {}
    for ref, p, n, kind, ohm, rating in passive:
        if "p70" not in identities[cards[ref]["mpn"]]:
            continue
        assert kind == "R"
        limit = rating["rated_w"]
        watts = float(abs(values[p] - values[n]) ** 2 / ohm)
        assert 0 <= watts <= limit
        rows[ref] = dict(dc_w=watts, limit_w=limit, margin_w=limit - watts)
    assert bool(rows) == ("dc_p70" in tr) == ("dissipation" in tr)
    if not rows:
        return None
    reported = tr["dissipation"]["nominal"]
    assert tr["dissipation"]["scope"] and set(rows) == set(reported)
    for ref, row in rows.items():
        assert row.keys() == reported[ref].keys()
        for k, value in row.items():
            assert isclose(value, reported[ref][k], rel_tol=1e-8, abs_tol=1e-12)
    info = tr["dc_p70"]
    ref = info["limiting"]
    assert info == dict(mode="standard", count=len(rows), limiting=ref,
                        dc_w=reported[ref]["dc_w"], limit_w=reported[ref]["limit_w"])
    assert isclose(rows[ref]["dc_w"]/rows[ref]["limit_w"],
                   max(row["dc_w"]/row["limit_w"] for row in rows.values()),
                   rel_tol=1e-8, abs_tol=1e-12)
    return rows


def _passive(card, params, limits, ref, conflicts):
    from catalog_029 import nominal

    label = card["parameters"]["value"]
    assert params["nominal"] == label
    kind = card["package"][0]
    assert kind in {"R", "C"}
    if kind == "R" and re.fullmatch(r"\d+(?:\.\d+)?R", label):
        number = float(label[:-1])
    else:
        number = nominal(label.removesuffix("F") if kind == "C" else label)[0]
    assert number > 0
    rating = {k: params[k] for k in ("rated_w", "rated_v") if k in params}
    if "rated_w" in rating and "rated_w_70c" in limits:
        a, b = rating["rated_w"], limits["rated_w_70c"]
        if a != b:
            conflicts.append(dict(id=ref, model_w=a, assembly_w_70c=b, qualified=False))
            rating["rated_w"] = min(a, b)
    return kind, number, rating


def _outputs(t):
    if "outputs" in t:
        return t["outputs"]
    if "output" in t:
        return {t["output"]: {k: t[k] for k in ("load_ohm", "dc_v", "ac") if k in t}}
    return {}


def _frequencies(t):
    return {b["hz"] for row in _outputs(t).values() for b in row.get("ac", [])}


def _solve(nodes, fixed, passive, amps, t, hz, capture=None, *, input_loads=None):
    # Use a Norton equivalent at the input. Ideal voltage drivers have no
    # output impedance in these models, so eliminate their output KCL rows.
    order = sorted(nodes - fixed.keys())
    size = len(order)
    index = {n: i for i, n in enumerate(order)}
    m = np.zeros((size, size), dtype=complex)
    rhs = np.zeros(size, dtype=complex)

    def add(i, net, val):
        if net in index:
            m[i, index[net]] += val
        else:
            rhs[i] -= val * fixed[net]

    def conduct(p, n, y):
        for a, b in [(p, n), (n, p)]:
            if a in index:
                add(index[a], a, y)
                add(index[a], b, -y)

    for ref, p, n, kind, num, ratings in passive:
        conduct(p, n, 1 / num if kind == "R" else 1j * tau * hz * num)
    if "input" in t:
        for net, row in t.get("drives", {}).items():
            conduct(net, "GND", 1 / row["source_ohm"])
            amplitude = row.get("ac_ratio", 0.0) if hz else row["bias_v"]
            rhs[index[net]] += amplitude / row["source_ohm"]
        conduct(t["input"], "GND", 1 / t["source_ohm"])
        for net, row in _outputs(t).items():
            conduct(net, "GND", 1 / row["load_ohm"])
        rhs[index[t["input"]]] += (1.0 if hz else t["bias_v"]) / t["source_ohm"]
    used = set()
    for part in amps:
        out = part["p"]
        assert out not in used and part["n"] == "GND" and out != t.get("input")
        assert out not in t.get("drives", {})
        used.add(out)
        i = index[out]
        m[i] = 0
        rhs[i] = 0
        add(i, out, 1 / part["value"])
        add(i, part["cp"], -1)
        add(i, part["cn"], 1)
    for pin, current in (input_loads or {}).items():
        assert not hz and 0 < current <= 10
        rhs[index[pin]] -= current
    v = np.linalg.solve(m, rhs)
    assert np.all(np.isfinite(v)) and np.allclose(m @ v, rhs, rtol=1e-9, atol=1e-10)
    values = {**fixed, **dict(zip(order, v, strict=True))}
    if capture is not None:
        sign, _ = np.linalg.slogdet(m)
        assert sign != 0
        capture.append((complex(sign), values))
    if not hz:
        for ref, p, n, kind, num, ratings in passive:
            voltage = abs(values[p] - values[n])
            if "rated_v" in ratings:
                assert voltage <= ratings["rated_v"], ref
            if "rated_w" in ratings:
                assert kind == "R" and voltage**2 / num <= ratings["rated_w"], ref
        for part in amps:
            assert part["min_v"] <= values[part["p"]].real <= part["max_v"]
    return complex(values[t["output"]]) if "output" in t else None


def endpoints(passive, tolerances, solve, frequencies):
    """One complete independent solve per frequency per vertex, including DC."""
    from itertools import product

    axes = []
    for ref, _p, _n, kind, nominal, _ratings in sorted(
        passive, key=lambda row: (row[3], row[0])
    ):
        tol = tolerances[ref]
        assert 0 < tol < 1
        axes.append(
            dict(
                id=ref,
                unit="F" if kind == "C" else "Ohm",
                nominal=nominal,
                tolerance=tol,
            )
        )
    assert 1 <= len(axes) <= 12
    values = []
    for vector in product((-1, 1), repeat=len(axes)):
        factors = {
            a["id"]: 1 + direction * a["tolerance"]
            for direction, a in zip(reversed(vector), axes, strict=True)
        }
        parts = [
            (ref, p, n, kind, factors[ref] * v, rating)
            for ref, p, n, kind, v, rating in passive
        ]
        values.append(
            [solve(parts, 0).real]
            + [20 * log10(abs(solve(parts, f))) for f in frequencies]
        )
    assert np.isfinite(values).all()
    return axes, values


def envelope(axes, rows, t, recorded):
    n = 2 ** len(axes)
    bands = t.get("ac", [])
    count = 2 ** sum(a["unit"] == "Ohm" for a in axes)
    assert all(type(recorded[k]) is int for k in ("vertices","dc_solves","ac_solves"))
    assert n == recorded["vertices"] == len(rows)
    frequencies = len(_frequencies(t)) if "outputs" in t else len(bands)
    assert recorded["ac_solves"] == n * frequencies and recorded["dc_solves"] == count
    assert ("interval" in recorded) == (t["tolerance"] == "interval")
    if "interval" not in recorded:
        assert "Interior extrema are not covered" in recorded["scope"]
    for a, b in zip(axes, recorded["axes"], strict=True):
        assert a["id"] == b["id"] and a["unit"] == b["unit"]
        for field in ("nominal", "tolerance"):
            assert isclose(a[field], b[field], rel_tol=1e-13)
    bounds = [t["dc_v"], *(b["gain_db"] for b in bands)]
    spans = [recorded["dc_v"], *recorded["gain_db"]]
    ids = [recorded["masks"]["dc_v"], *recorded["masks"]["gain_db"]]
    ranges = []
    for values, target, actual, masks in zip(
        zip(*rows, strict=True), bounds, spans, ids, strict=True
    ):
        ends = [min(values), max(values)]
        assert target[0] <= ends[0] <= ends[1] <= target[1]
        for idx, x, reported in zip(masks, ends, actual, strict=True):
            assert type(idx) is int and 0 <= idx < n
            assert isclose(values[idx], x, rel_tol=1e-9, abs_tol=1e-9)
            assert isclose(reported, x, rel_tol=1e-9, abs_tol=1e-9)
        ranges.append(ends)
    return dict(
        vertices=n,
        dc_v=ranges[0],
        gain_db=ranges[1:],
        axes=axes,
        independent_solves=n * (1 + len(bands)),
    )


def _power_profile(axes, source, terminals, voltages, report):
    """Calculate Thevenin resistance independently on every resistor edge."""
    from math import isfinite

    powers = {}
    for bit, a in enumerate(axes):
        ref = a["id"]
        p, n, limits = terminals[ref]
        if "rated_w" not in limits:
            continue
        assert a["unit"] == "Ohm"
        claim = report[ref]
        lo = a["nominal"] * (1 - a["tolerance"])
        hi = a["nominal"] * (1 + a["tolerance"])
        peak = 0.0
        step = 1 << bit
        for left, v in enumerate(voltages):
            if left & step:
                continue
            right = voltages[left | step]
            u0 = (v[p] - v[n]).real
            u1 = (right[p] - right[n]).real
            peak = max(peak, u0 * u0 / lo, u1 * u1 / hi)
            i0, i1 = u0 / lo, u1 / hi
            if i0 != i1:
                resistance = (u1 - u0) / (i0 - i1)
                if lo < resistance < hi:
                    peak = max(peak, (u0 + resistance * i0) ** 2 / (4 * resistance))
        assert isfinite(peak) and peak <= limits["rated_w"] == claim["limit_w"]
        assert isclose(peak, claim["peak_w"], rel_tol=1e-8, abs_tol=1e-15)
        mask = claim["other_endpoints"]
        assert type(mask) is int and 0 <= mask < len(voltages) and not mask & step
        assert lo - 1e-12 * hi <= claim["ohm"] <= hi + 1e-12 * hi
        actual = source(mask, ref, claim["ohm"])
        replay = abs(actual[p] - actual[n]) ** 2 / claim["ohm"]
        assert isclose(peak, replay, rel_tol=1e-8, abs_tol=1e-15)
        powers[ref] = peak
    assert powers.keys() == report.keys()
    return powers


def continuous(axes, samples, t, recorded, passive, point):
    """Check projections against reduced nodal determinants without using native pivots."""
    assert recorded["dc_fixed_sign"] is True
    assert recorded["guard_db"] == 1e-8
    lines = list(zip(*samples, strict=True))
    dc = lines[0]
    assert len(dc) == (1 << len(axes)) and all(s == dc[0][0] for s, _ in dc)
    terminals = {ref: (p, n, limits) for ref, p, n, _, _, limits in passive}
    power = _power_profile(
        axes, point, terminals, [values for _, values in dc], recorded["power"]
    )
    out = []
    for entries, band, report in zip(
        lines[1:], t.get("ac", []), recorded["ac"], strict=True
    ):
        assert report["hz"] == band["hz"]
        directions = [
            complex(*report[k]) for k in ["numerator_axis", "denominator_axis"]
        ]
        assert all(isclose(abs(z), 1.0, rel_tol=1e-12) for z in directions)
        lower, upper = float("inf"), 0.0
        for sign, values in entries:
            d = sign / entries[0][0]
            h = values[t["output"]]
            proj = (d * directions[1].conjugate()).real
            assert proj > 0
            lower = min(lower, (d * h * directions[0].conjugate()).real)
            upper = max(upper, abs(h) / proj)
        assert 0 < lower <= upper * (1 + 1e-10)
        spans = [20 * log10(lower) - 1e-8, 20 * log10(upper) + 1e-8]
        assert band["gain_db"][0] <= spans[0] <= spans[1] <= band["gain_db"][1]
        assert np.allclose(spans, report["gain_db"], rtol=1e-10, atol=1e-9)
        out.append(spans)
    return dict(gain_db=out, peak_w=power, power_replays=len(power))


def network(t, spec, cards, assignments, roles, supplies_mv, *, regulated=None):
    from module_readback import device

    mode = t.get("tolerance", "nominal")
    records = rb.reference("library/analog/parts.json")["parts"]
    book = None
    if "dc_p70" in spec.get("transfer", {}):
        path = Path("library/system/passive_ratings.json")
        book = rb.reference(path)
        book_digest = sha(path)
    nodes = {v for v in assignments.values() if not v.startswith("!")}
    feeds = {}
    pins, passive, amps, conflicts = set(), [], [], []
    branch, identities = [], {}
    tolerances = {}
    supplies = {k: v / 1000 for k, v in supplies_mv.items()}
    for key, role in spec["composition"]["ir"]["roles"]:
        assert roles[key] == role
        if role.startswith("source("):
            n = assignments[key]
            branch.append(
                dict(
                    id="@rail/" + n,
                    type="V",
                    p=n,
                    n="GND",
                    value=supplies[n],
                    supply=True,
                )
            )
        else:
            assert (role, assignments[key]) in {
                ("ground", "GND"),
                ("output", t.get("input")),
                *(("output", key) for key in t.get("drives", {})),
            }
    for ref, card in sorted(cards.items()):
        name = card["mpn"]
        mapping = {
            p["name"]: assignments.get(f"{ref}.{p['number']}", "-")
            for p in card["pins"]
        }
        if card["parameters"].get("type") == "connector":
            pins.update(mapping.values())
            continue
        for pin in card["pins"]:
            net = mapping[pin["name"]]
            assert (net.startswith("!") and pin["role"] == "nc") or net in nodes
        model, h = _device(name)
        identities[name] = dict(
            device=device(name)[1], model=h, level=model["level"], scope=model["scope"]
        )
        if re.fullmatch(r"[RC][0-9]{4}", card["package"]):
            assert all(p["role"] == "passive" for p in card["pins"])
            limits = records.get(name, {}).get("limits", {})
            params = model["parameters"]
            if book is not None:
                mode_record = _standard(book, book_digest, name, card, model, h)
                if mode_record:
                    identities[name]["p70"] = mode_record
                    params = dict(params, rated_w=mode_record["standard_w"])
            kind, num, rating = _passive(card, params, limits, ref, conflicts)
            p, n = mapping.values()
            if mode != "nominal":
                tolerances[ref] = model["parameters"]["tolerance"]
            passive.append((ref, p, n, kind, num, rating))
            branch.append(
                dict(
                    id=ref,
                    mpn=name,
                    type=kind,
                    p=p,
                    n=n,
                    value=card["parameters"]["value"],
                    **rating,
                )
            )
        else:
            (rail,) = [
                mapping[p["name"]] for p in card["pins"] if p["role"] == "power_in"
            ]
            assert model["branches"]
            for b in model["branches"]:
                z = dict(
                    b, mpn=name, id=ref + ("/" + b["suffix"] if "suffix" in b else "")
                )
                for key in ("p", "n", "cp", "cn"):
                    if key in b:
                        z[key] = mapping[b[key]]
                if z["type"] == "amp":
                    assert (
                        z["max_v"] == supplies[rail]
                        and z["min_v"] == 0
                        and z["n"] == "GND"
                    )
                    amps.append(z)
                    feeds.setdefault(rail, []).append(z["id"])
                elif z["type"] == "ldo":
                    assert z["n"] == "GND" and z["cp"] == rail and z["p"] in supplies
                    assert (
                        z["value"] == supplies[z["p"]] == model["parameters"]["vout_v"]
                    )
                    assert z["rated_a"] == model["parameters"]["rated_a"] > 0
                    assert z["iq"] == model["parameters"]["iq_a"]["nominal"] >= 0
                    assert z["dropout"] >= 0
                    assert [
                        p["name"]
                        for p in card["pins"]
                        if p["role"].startswith("source(")
                    ] == [b["p"]]
                else:
                    assert (
                        z["type"] == "load"
                        and z["p"] == rail
                        and z["n"] == "GND"
                        and z["value"] >= 0
                    )
                branch.append(z)
    regulators = {}
    for stage in branch:
        if stage["type"] == "ldo":
            node = stage["p"]
            assert node not in regulators
            regulators[node] = stage
    for node, row in regulators.items():
        downstream = {node}
        while True:
            extra = {n for n, reg in regulators.items() if reg["cp"] in downstream}
            if extra <= downstream:
                break
            downstream |= extra
        row["amp_loads"] = [amp for n in sorted(downstream) for amp in feeds.get(n, [])]
        if "input" in t and row["cp"] not in supplies:
            row["input_range_mv"] = cards[row["id"]]["supply_mv"]
    if "rail_load_ma" in t:
        assert t["rail_load_ma"]
        for net, ma in sorted(t["rail_load_ma"].items()):
            assert (
                net in pins
                and net in regulators
                and type(ma) in (float, int)
                and ma >= 0
            )
            branch.append(
                dict(id="@load/" + net, type="load", p=net, n="GND", value=ma / 1000)
            )
    if regulated is not None:
        regulated.update(
            outputs=regulators, loads=[z for z in branch if z["type"] == "load"]
        )
    assert "GND" in pins
    if "input" in t:
        signals = _outputs(t)
        assert {t["input"], *t.get("drives", {}), *signals} <= pins - supplies.keys() - {"GND"}
        branch.extend(
            [
                ["@stimulus", "V", "@source", "GND", float(t["bias_v"]), {"ac": 1}],
                ["@series", "R", "@source", t["input"], float(t["source_ohm"])],
            ]
        )
        for net, drive in sorted(t.get("drives", {}).items()):
            source = "@source/" + net
            branch.extend([
                ["@stimulus/" + net, "V", source, "GND", float(drive["bias_v"]),
                 {"ac": float(drive.get("ac_ratio", 0.0))}],
                ["@series/" + net, "R", source, net, float(drive["source_ohm"])],
            ])
        for net, row in sorted(signals.items()):
            tag = "@load" if len(signals) == 1 else "@terminal/" + net
            branch.append([tag, "R", net, "GND", float(row["load_ohm"])])
    digest = canonical(
        dict(ground="GND", parts=branch, devices=identities, conflicts=conflicts)
    )
    return (
        digest,
        conflicts,
        identities,
        nodes,
        {"GND": 0.0, **supplies},
        passive,
        amps,
        tolerances,
    )


def rail_conditions(ledger, values, parts, amps, request, *, overload=None, active=None):
    """Recompute DC KCL from the external loads and solved voltage differences."""
    from collections import defaultdict

    draws = defaultdict(float)
    for rule in ledger["loads"]:
        assert rule["n"] == "GND" and rule["value"] >= 0
        draws[rule["p"]] += rule["value"]
    for _, p, n, kind, value, _ in parts:
        if kind == "R":
            current = (values[p] - values[n]).real / value
            draws[p] += current
            draws[n] -= current
    for net, port in _outputs(request).items():
        draws[net] += values[net].real / port["load_ohm"]
    sourced = {z["id"]: max(draws[z["p"]], 0.0) for z in amps}
    results = {}
    pending = dict(ledger["outputs"])
    while pending:
        downstream = {row["cp"] for row in pending.values()}
        net = next(n for n in sorted(pending) if n not in downstream)
        branch = pending.pop(net)
        feed = branch["cp"]
        vin, vout = values[feed].real, values[net].real
        headroom = vin - vout - branch["dropout"]
        delta = sum(sourced[key] for key in branch["amp_loads"])
        if active is not None and "input_range_mv" in branch:
            low, high = branch["input_range_mv"]
            assert low <= vin * 1000 <= high
            active.update(k for k in branch["amp_loads"] if sourced[k] > 0)
        demand = draws[net] + delta
        assert headroom >= -1e-12
        assert -1e-12 <= draws[net] <= demand
        if overload == branch["id"]:
            assert demand > branch["rated_a"]
        else:
            assert demand <= branch["rated_a"] + 1e-12
        # The ideal output source supplies signal current on the local rail.
        # Input to the series element also includes its own quiescent current.
        # The downstream amplifier KCL terms are already included by
        # "amp_loads" at each upstream source.
        draws[feed] += draws[net] + branch["iq"]
        loss = vin * (demand + branch["iq"]) - vout * demand
        results[net] = dict(
            id=branch["id"],
            input=feed,
            output_v=vout,
            external_ma=request.get("rail_load_ma", {}).get(net, 0.0),
            headroom_mv=1000 * headroom,
            limit_ma=1000 * branch["rated_a"],
            amp_draw_ma=1000 * delta,
            modeled_ma=1000 * demand,
            loss_mw=1000 * loss,
        )
    return results


def _biased(nodes, fixed, parts, amps, t, ledger, feeds, capture, signs=None):
    """Solve the signal network first, then load each private input once."""
    from module_feeds import draws

    currents = None
    if feeds:
        unloaded = []
        _solve(nodes, fixed, parts, amps, t, 0, unloaded)
        pilot = rail_conditions(ledger, unloaded[0][1], parts, amps, t)
        currents = draws(feeds, ledger, pilot)
    value = _solve(nodes, fixed, parts, amps, t, 0, capture, input_loads=currents)
    active = set()
    rails = rail_conditions(ledger, capture[-1][1], parts, amps, t, active=active)
    if feeds:
        again = draws(feeds, ledger, rails)
        for pin, amps_requested in currents.items():
            assert isclose(again[pin], amps_requested, rel_tol=1e-10, abs_tol=1e-12)
        if signs is not None:
            signs.add(frozenset(active))
            assert len(signs) == 1
    return value, rails


def compare_rails(actual, measured):
    assert actual.keys() == measured.keys()
    for net, record in measured.items():
        row = actual[net]
        assert record.keys() == row.keys()
        for key, val in record.items():
            if key in ("id", "input"):
                assert row[key] == val
            else:
                assert not isinstance(row[key], bool) and isclose(
                    row[key], val, rel_tol=1e-10, abs_tol=1e-8
                )


def verify(t, spec, cards, assignments, roles, supplies_mv, *, feeds=None):
    assert t == spec["electrical"]
    assert set(t) <= {
        "input",
        "output",
        "outputs",
        "source_ohm",
        "drives",
        "load_ohm",
        "bias_v",
        "dc_v",
        "ac",
        "tolerance",
        "rail_load_ma",
        "rail_screen",
    }
    mode = t.get("tolerance", "nominal")
    assert mode in ("nominal", "corners", "interval")
    tr = spec["transfer"]
    assert tr["status"] == "conditional" and tr["scope"]
    grouped = "outputs" in t
    assert grouped == ("outputs" in tr) == ("fixture_solves" in tr)
    assert ("drives" in t) == ("drives" in tr)
    if "drives" in t:
        assert t["drives"] and "input" in t
        assert not t["drives"].keys() & {t["input"], *_outputs(t)}
        for drive in t["drives"].values():
            assert {"source_ohm", "bias_v"} <= drive.keys() <= {"source_ohm", "bias_v", "ac_ratio"}
            assert all(type(x) in (int, float) and np.isfinite(x) for x in drive.values())
            assert drive["source_ohm"] > 0
    if "input" in t:
        assert type(t["source_ohm"]) in (int, float) and t["source_ohm"] > 0
        signals = _outputs(t)
        assert isinstance(signals, dict) and signals and t["input"] not in signals
        assert len(_frequencies(t)) <= 16
        for signal in signals.values():
            assert {"load_ohm", "dc_v"} <= set(signal) <= {"load_ohm", "dc_v", "ac"}
            assert type(signal["load_ohm"]) in (int, float) and signal["load_ohm"] > 0
            assert isinstance(signal.get("ac", []), list)
            for bounds in [signal["dc_v"], *(b["gain_db"] for b in signal.get("ac", []))]:
                assert len(bounds) == 2 and all(type(x) in (int, float) for x in bounds)
                assert bounds[0] <= bounds[1]
        if grouped:
            assert not {"output", "load_ohm", "dc_v", "ac"}.intersection(t)
            assert not {"output", "dc_v", "ac"}.intersection(tr)
            assert tr["outputs"].keys() == signals.keys()
            assert all(type(v) is int for v in tr["fixture_solves"].values())
            assert tr["fixture_solves"] == {"dc": 1, "ac": len(_frequencies(t))}
        else:
            assert t["output"] == tr["output"]
    else:
        assert set(t) in ({"rail_load_ma"}, {"rail_load_ma", "rail_screen"})
        assert not {"output", "dc_v", "ac", "corners"}.intersection(tr)
    ledger = {}
    digest, conflicts, identities, nodes, fixed, passive, amps, tolerances = network(
        t, spec, cards, assignments, roles, supplies_mv, regulated=ledger
    )
    assert tr["rating_conflicts"] == conflicts and tr["devices"] == identities
    assert digest == tr["eir_sha256"]
    dc_capture = []
    _, rails = _biased(nodes, fixed, passive, amps, t, ledger, feeds, dc_capture)
    import module_feeds
    banks = module_feeds.verify(t,tr,cards,assignments,identities,passive,ledger,
                                feeds or {},dc_capture[0][1],rails)
    assert bool(rails) == ("rails" in tr) == ("rail_scope" in tr)
    if rails:
        assert tr["rail_scope"]
        compare_rails(tr["rails"], rails)
    result = dict(status="conditional", eir_sha256=digest, rating_conflicts=conflicts)
    if "drives" in t:
        actual = tr["drives"]
        assert actual["reference"] == t["input"] and actual["scope"]
        ports = actual["ports"]
        assert ports.keys() == {t["input"], *t["drives"]}
        for net, drive in {t["input"]: t, **t["drives"]}.items():
            ac = 1.0 if net == t["input"] else drive.get("ac_ratio", 0.0)
            voltage = float(dc_capture[0][1][net].real)
            injected = (drive["bias_v"] - voltage) / drive["source_ohm"]
            expected = dict(source_ohm=drive["source_ohm"], bias_v=drive["bias_v"],
                            ac_ratio=ac, terminal_v=voltage, injected_a=injected)
            assert ports[net].keys() == expected.keys()
            for key, v in expected.items():
                observed = ports[net][key]
                assert type(observed) in (int, float)
                assert isclose(observed, v, rel_tol=1e-9, abs_tol=1e-12 if key=="injected_a" else 1e-9)
            result.setdefault("drives", {})[net] = expected
    power = _dissipation(tr, identities, cards, passive, dc_capture[0][1])
    if banks:
        result["series_feeds"] = banks
    if power:
        result["nominal_dc_w"] = power
    if rails:
        result["rails"] = rails
    assert ("rail_screen" in t) == ("rail_screen" in tr)
    if "rail_screen" in t:
        from module_screen import verify_loads

        assert rails and (not amps or "input" in t)
        verify_loads(
            t, tr["rail_screen"], cards, assignments,
            dict(spec["composition"]["ir"]["roles"]), fixed, passive, rails,
            values=dc_capture[0][1], amps=amps, feeds=banks,
        )
    if "input" not in t:
        return result
    assert ("corners" in tr) == (mode != "nominal")
    details = tr.get("corners", {})
    if grouped and details:
        assert set(details["outputs"]) == set(signals)
        assert not {"dc_v", "gain_db", "masks"}.intersection(details)
        if mode == "interval":
            assert set(details["interval"]["ac"]) == set(signals)
    for net, port in signals.items():
        # Independently solve each measurement, always keeping every other
        # termination connected. Do not reuse the engine's frequency grouping.
        req = dict(t, output=net, **port)
        reported = dict(tr["outputs"][net]) if grouped else tr
        if grouped:
            assert set(reported) == {"dc_v", "ac"}
            if details:
                field = details["outputs"][net]
                assert set(field) == {"dc_v", "gain_db", "masks"}
                report = reported["corners"] = dict(details, **field)
                if "interval" in details:
                    interval = details["interval"]
                    report["interval"] = dict(interval, ac=interval["ac"][net])
        value = _verify_output(
            req, reported, dc_capture[0][1][net].real,
            nodes, fixed, passive, amps, tolerances, ledger, rails, feeds,
        )
        if grouped:
            result.setdefault("outputs", {})[net] = value
        else:
            result.update(value)
    return result


def _verify_output(t, tr, dc, nodes, fixed, passive, amps, tolerances, ledger, rails, feeds):
    result = {}
    mode = t.get("tolerance", "nominal")
    assert isclose(dc, tr["dc_v"], rel_tol=1e-8, abs_tol=1e-9)
    lo, hi = t["dc_v"]
    assert lo <= dc <= hi
    hz = 0
    bands = []
    assert isinstance(tr["ac"], list) and len(t.get("ac", [])) == len(tr["ac"])
    for band, row in zip(t.get("ac", []), tr["ac"], strict=True):
        assert type(band["hz"]) in (int, float) and type(row["hz"]) in (int, float)
        assert set(band) == {"hz", "gain_db"} and hz < band["hz"] == row["hz"]
        hz = band["hz"]
        h = _solve(nodes, dict.fromkeys(fixed, 0.0), passive, amps, t, hz)
        db, angle = 20 * log10(abs(h)), degrees(phase(h))
        lo, hi = band["gain_db"]
        assert lo <= db <= hi and isclose(db, row["gain_db"], abs_tol=1e-7)
        assert abs((row["phase_deg"] - angle + 180) % 360 - 180) < 1e-6
        bands.append(dict(hz=hz, gain_db=db, phase_deg=angle))
    result.update(dc_v=dc, ac=bands)
    assert ("corners" in tr) == (mode != "nominal")
    if mode != "nominal":
        records = [] if mode == "interval" else None
        signs = set() if mode == "interval" else None

        def solve(parts, hz):
            if records is not None and not hz:
                records.append([])
            bias = dict.fromkeys(fixed, 0.0) if hz else fixed
            capture = (
                records[-1]
                if records is not None
                else ([] if rails and not hz else None)
            )
            if rails and not hz:
                return _biased(nodes, bias, parts, amps, t, ledger, feeds, capture, signs)[0]
            return _solve(nodes, bias, parts, amps, t, hz, capture)

        axes, rows = endpoints(passive, tolerances, solve, [b["hz"] for b in bands])
        result["corners"] = envelope(axes, rows, t, tr["corners"])
        if mode == "interval":

            def point(mask, ref, ohm):
                values = {
                    a["id"]: a["nominal"]
                    * (1 + a["tolerance"] * (1 if mask & (1 << i) else -1))
                    for i, a in enumerate(axes)
                }
                values[ref] = ohm
                trial = [
                    (k, p, n, kind, values[k], rating)
                    for k, p, n, kind, _, rating in passive
                ]
                log = []
                _biased(nodes, fixed, trial, amps, t, ledger, feeds, log, signs)
                return log[0][1]

            test = continuous(
                axes, records, t, tr["corners"]["interval"], passive, point
            )
            result["corners"]["interval"] = test
    return result
