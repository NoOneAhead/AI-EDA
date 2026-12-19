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


def _passive(card, params, limits, ref, conflicts):
    from catalog_029 import nominal

    label = card["parameters"]["value"]
    assert params["nominal"] == label
    kind = card["package"][0]
    assert kind in {"R", "C"}
    number = nominal(label.removesuffix("F"))[0]
    assert number > 0
    rating = {k: params[k] for k in ("rated_w", "rated_v") if k in params}
    if "rated_w" in rating and "rated_w_70c" in limits:
        a, b = rating["rated_w"], limits["rated_w_70c"]
        if a != b:
            conflicts.append(dict(id=ref, model_w=a, assembly_w_70c=b, qualified=False))
            rating["rated_w"] = min(a, b)
    return kind, number, rating


def _solve(nodes, fixed, passive, amps, t, hz):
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
    conduct(t["input"], "GND", 1 / t["source_ohm"])
    conduct(t["output"], "GND", 1 / t["load_ohm"])
    rhs[index[t["input"]]] += (1.0 if hz else t["bias_v"]) / t["source_ohm"]
    used = set()
    for part in amps:
        out = part["p"]
        assert out not in used and part["n"] == "GND" and out != t["input"]
        used.add(out)
        i = index[out]
        m[i] = 0
        rhs[i] = 0
        add(i, out, 1 / part["value"])
        add(i, part["cp"], -1)
        add(i, part["cn"], 1)
    v = np.linalg.solve(m, rhs)
    assert np.all(np.isfinite(v)) and np.allclose(m @ v, rhs, rtol=1e-9, atol=1e-10)
    values = {**fixed, **dict(zip(order, v, strict=True))}
    if not hz:
        for ref, p, n, kind, num, ratings in passive:
            voltage = abs(values[p] - values[n])
            if "rated_v" in ratings:
                assert voltage <= ratings["rated_v"], ref
            if "rated_w" in ratings:
                assert kind == "R" and voltage**2 / num <= ratings["rated_w"], ref
        for part in amps:
            assert part["min_v"] <= values[part["p"]].real <= part["max_v"]
    return complex(values[t["output"]])


def verify(t, spec, cards, assignments, roles, supplies_mv):
    from module_readback import device

    assert t == spec["electrical"]
    assert set(t) <= {
        "input",
        "output",
        "source_ohm",
        "load_ohm",
        "bias_v",
        "dc_v",
        "ac",
    }
    assert t["source_ohm"] > 0 and t["load_ohm"] > 0 and len(t.get("ac", [])) <= 16
    tr = spec["transfer"]
    assert tr["status"] == "conditional" and tr["output"] == t["output"]
    assert tr["scope"] and t["input"] != t["output"]
    records = rb.reference("library/analog/parts.json")["parts"]
    nodes = set(assignments.values())
    pins, passive, amps, conflicts = set(), [], [], []
    branch, identities = [], {}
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
                ("output", t["input"]),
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
        assert "-" not in mapping.values()
        model, h = _device(name)
        identities[name] = dict(
            device=device(name)[1], model=h, level=model["level"], scope=model["scope"]
        )
        if re.fullmatch(r"[RC][0-9]{4}", card["package"]):
            assert all(p["role"] == "passive" for p in card["pins"])
            limits = records.get(name, {}).get("limits", {})
            kind, num, rating = _passive(
                card, model["parameters"], limits, ref, conflicts
            )
            p, n = mapping.values()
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
                else:
                    assert (
                        z["type"] == "load"
                        and z["p"] == rail
                        and z["n"] == "GND"
                        and z["value"] >= 0
                    )
                branch.append(z)
    assert {"GND", t["input"], t["output"]} <= pins - supplies.keys()
    assert tr["rating_conflicts"] == conflicts and tr["devices"] == identities
    branch.extend(
        [
            ["@stimulus", "V", "@source", "GND", float(t["bias_v"]), {"ac": 1}],
            ["@series", "R", "@source", t["input"], float(t["source_ohm"])],
            ["@load", "R", t["output"], "GND", float(t["load_ohm"])],
        ]
    )
    digest = canonical(
        dict(ground="GND", parts=branch, devices=identities, conflicts=conflicts)
    )
    assert digest == tr["eir_sha256"]
    fixed = {"GND": 0.0, **supplies}
    dc = _solve(nodes, fixed, passive, amps, t, 0).real
    assert isclose(dc, tr["dc_v"], rel_tol=1e-8, abs_tol=1e-9)
    lo, hi = t["dc_v"]
    assert lo <= dc <= hi
    hz = 0
    bands = []
    for band, row in zip(t.get("ac", []), tr["ac"], strict=True):
        assert set(band) == {"hz", "gain_db"} and hz < band["hz"] == row["hz"]
        hz = band["hz"]
        h = _solve(nodes, dict.fromkeys(fixed, 0.0), passive, amps, t, hz)
        db, angle = 20 * log10(abs(h)), degrees(phase(h))
        lo, hi = band["gain_db"]
        assert lo <= db <= hi and isclose(db, row["gain_db"], abs_tol=1e-7)
        assert abs((row["phase_deg"] - angle + 180) % 360 - 180) < 1e-6
        bands.append(dict(hz=hz, gain_db=db, phase_deg=angle))
    return dict(
        status="conditional",
        eir_sha256=digest,
        dc_v=dc,
        ac=bands,
        rating_conflicts=conflicts,
    )
