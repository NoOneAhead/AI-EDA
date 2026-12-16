"""Conditional cold-board DC headroom under arbitrary nonnegative loads.
Only uses an independently sealed mesh and a matching public package.
"""

from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations
from math import isclose
from pathlib import Path
import argparse
import json
import re

import mcu_demand_054 as authority
from mcu_demand_054 import verify as demand
from mcu_accuracy_055 import verify as verify_rating
from mcu_supply_f0 import check as supply_check
from rail_sign_058 import read, subject, certified, unique, TDK
from rail_topology_058 import strip
from sheet_review.plane import need
from sheet_review.port_bound import assemble, rounded, ordered

TI = "https://www.ti.com/lit/ds/symlink/tps7a20.pdf"
REG = "TPS7A2033PDBVR"
MAX_T = 75


def lo(x):
    return rounded(x, False)


def hi(x):
    return rounded(x, True)


def decimal(v):
    need(type(v) in (int, float), "bad quantity")
    return F(str(v))


def ratio(t):
    """Relative to the 75 C assembly. All copper here has the same law."""
    need(type(t) in (int, float) and 0 <= t <= MAX_T, "temperature window")
    alpha = F(393, 100000)
    return (1 + alpha * (decimal(t) - 20)) / (1 + alpha * (MAX_T - 20))


def initial(mpn, t=75):
    m = re.fullmatch(r"CRCW0805([0-9]{1,3})([RK])([0-9]{0,2})FKEA", mpn)
    need(m and len(m[1] + m[3]) == 3, "resistor family")
    nominal = F(m[1] + "." + m[3]) * (1000 if m[2] == "K" else 1)
    need(nominal > 0 and 0 <= t <= 75, "resistor domain")
    tcr = max(F(20), abs(decimal(t) - 20)) / 10000
    return nominal * F(99, 100) * (1 - tcr), nominal * F(101, 100) * (1 + tcr)


def resistance(row):
    """All effective resistances from a Loewner upper end, in ohms."""
    names = row["ids"]
    a, b = row["lo"], row["hi"]
    need(
        len(names) == len(set(names))
        and len(names) >= 2
        and a.shape == b.shape == (len(names) - 1, len(names) - 1),
        "port matrix shape",
    )
    ordered(a, b)

    def at(i, j):
        return F(float(b[i - 1, j - 1])) if i and j else F()

    out = {}
    for i, u in enumerate(names):
        out[u, u] = F()
        for j in range(i):
            r = at(i, i) + at(j, j) - 2 * at(i, j)
            need(r > 0, "nonpositive pair")
            out[names[j], u] = out[u, names[j]] = r
    return out


def series_only(voltage_mv, current_ma, max_esr_mohm):
    """Necessary conditions for arbitrary, unbounded passive shunts.
    Applies to series-R isolation of every capacitor in the output bank.
    """
    need(
        all(type(x) is F and x > 0 for x in (voltage_mv, current_ma, max_esr_mohm)),
        "isolation parameters",
    )
    r_dc = voltage_mv / current_ma
    limit = max_esr_mohm / 1000
    return dict(
        dc_min_parallel_ohm=lo(r_dc),
        ac_ceiling_ohm=hi(limit),
        gap_ohm=lo(r_dc - limit),
        ratio=lo(r_dc / limit),
        blocked=r_dc > limit,
        scope="Universal passive-shunt bound with fixed series resistors in every branch. No claim of actual leakage or short circuit.",
    )


def load_ledger(ledger, net, voltage_mv, rating, esr):
    rail = ledger["rails"][net]
    upper = {}
    caps = []
    approved = authority.trusted()
    for label, item in rail["branches"].items():
        if item["max_ma"] is None:
            if item["scope"] == authority.CAP:
                caps.append(label)
            continue
        if item["scope"] == "series_resistance":
            r, _ = initial(item["mpn"])
            x = voltage_mv / r
        elif item["scope"] == "external_request":
            x = decimal(item["max_ma"])
            need(x == decimal(authority.EXTERNAL), "external demand")
        else:
            # Only after demand(src) has matched physical pads and exact SWD wiring.
            kind, mpn = item["scope"], item["mpn"]
            proof = approved.get(kind, {}).get(mpn)
            temp = (-40, 105) if kind == authority.MCU else authority.TEMP
            need(
                kind in (authority.CAP, authority.TAP, authority.MCU)
                and authority.applicable(proof, kind, mpn, authority.VOUT, temp)
                and item["evidence"] == proof,
                "not an operating limit",
            )
            x = decimal(proof["max_ma"])
        need(
            isclose(float(x), item["max_ma"], rel_tol=1e-12, abs_tol=1e-12),
            "changed ledger",
        )
        upper[label] = x
    total = sum(upper.values(), F())
    missing = sorted(set(rail["branches"]) - set(upper))
    need(
        rating == rail["rated_ma"]
        and missing == rail["missing"]
        and isclose(float(total), rail["bounded_subtotal_ma"], rel_tol=1e-12)
        and (
            rail["upper_ma"] is None
            if missing
            else authority.finite(rail["upper_ma"])
            and isclose(float(total), rail["upper_ma"], rel_tol=1e-12)
        ),
        "rating or bounded subtotal",
    )
    return dict(
        known_ma={k: hi(x) for k, x in upper.items()},
        known_total_ma=hi(total),
        unresolved=rail["missing"],
        direct_unknown_capacitors=sorted(caps),
        sufficient_combined_unknown_ceiling_ma=lo(rating - total),
        operating_upper_ma=None if missing else hi(total),
        isolation_if_entire_regulator_free=series_only(voltage_mv, rating, esr),
        isolation_if_all_remaining_budget_free=series_only(
            voltage_mv, rating - total, esr
        )
        if total < rating
        else None,
        scope="Same nonnegative signal and local voltage assumptions as RailDemand/1. Remaining budget is not a load or a measured upper bound.",
    )


def inputs(src):
    supply_check(src)
    p = src["supply_audit"]
    spec = src["regulation"]
    lim = spec["limits"]
    s = p["source"]
    conditions = s["conditions"]
    need(
        p["part"] == REG
        and s["regulator"] == TI
        and spec == p["regulation"]
        and spec["rail_v"] == 3.3
        and spec["output_tolerance"] == 0.03
        and conditions["line_v"] == lim["tolerance_input_v"] == [3.6, 6]
        and lim["input_v"] == [1.6, 6]
        and lim["output_tolerance"] == 0.015
        and lim["tolerance_load_ma"] == conditions["load_ma"] == [1, 300]
        and lim["rated_ma"] == 300
        and lim["tolerance_caps_uf"] == conditions["test_caps_uf"] == [1, 1]
        and lim["logic_high_min_v"] == 0.9
        and lim["tolerance_enable_v"] == conditions["enable"] == 1
        and lim["c_out_esr_max_mohm"] == 100
        and lim["loaded_ground_max_ua"] is None,
        "TPS7A20 authority",
    )
    need(
        src["source"]["ambient_c"] == [0, 45]
        and src["source"]["max_rise_c"] == 30
        and p["input_connector_v"] == [4.75, 5.25],
        "environment window",
    )
    nominal = 1000 * decimal(spec["rail_v"])

    def limits(tolerance):
        f = decimal(tolerance)
        return nominal * (1 - f), nominal * (1 + f)

    target = limits(spec["output_tolerance"])
    table = limits(lim["output_tolerance"])
    for raw, values in [(p["output_spec_v"], target), (p["source_v"], table)]:
        need(
            all(
                isclose(x * 1000, float(y), abs_tol=1e-10, rel_tol=0)
                for x, y in zip(raw, values, strict=True)
            ),
            "voltage drift",
        )
    return dict(
        target=target,
        table=table,
        vin=tuple(1000 * decimal(v) for v in p["input_connector_v"]),
        line=tuple(1000 * decimal(v) for v in lim["tolerance_input_v"]),
        enable=1000 * decimal(lim["logic_high_min_v"]),
        test_en=1000 * decimal(lim["tolerance_enable_v"]),
        max_en=F(6000),
        load_min=decimal(lim["tolerance_load_ma"][0]),
        rating=decimal(lim["rated_ma"]),
        esr=decimal(lim["c_out_esr_max_mohm"]),
    )


def binding(src, ledger):
    """Use physically connected endpoints, not a manually selected load bank."""
    p = src["supply_audit"]
    nets = src["schematic"]["nets"]
    gnd = src["board"]["ground"]
    head = src["headers"]["supply"]["id"]
    other = p["split"]
    book = src["terminal_map"]
    vin, ret = head + ".1", head + ".2"
    need(vin in nets["VIN"] and ret in nets[gnd], "input port")
    controls = {}
    positive = {i for i in nets["VIN"] if i != vin}
    for reg, pre in (
        (p["regulator_id"], p["preload"]["id"]),
        (other["reg"], other["preload"]),
    ):
        roles = {r: book[reg + "." + r] for r in ("IN", "OUT", "EN", "GND")}
        a, b, en, z = (roles[k] for k in ("IN", "OUT", "EN", "GND"))
        [net] = [n for n, t in nets.items() if b in t]
        use = set(nets[net]) - {b}
        branches = ledger["rails"][net]["branches"]
        need(
            set(pad for name in branches for pad in name.split("+")) == use
            and {a, en} <= positive
            and z in nets[gnd]
            and net not in controls
            and pre + ".1" in use
            and pre + ".2" in nets[gnd]
            and src["schematic"]["bom"][reg] == REG,
            "rail coverage",
        )
        caps = []
        for k in (a, b):
            [r] = [item for item in p["capacitors"]["bypass"] if item["supply"] == k]
            need(
                r["mpn"] == src["schematic"]["bom"][r["id"]]
                and r["pad"] in nets["VIN" if k == a else net]
                and r["mpn"] in TDK
                and TDK[r["mpn"]][0] == r["nominal_uf"],
                "local capacitor",
            )
            caps.append(r["nominal_uf"])
        controls[net] = dict(
            id=reg,
            pads=roles,
            preload=pre,
            local_nominal_uf=caps,
            test_caps_match=caps == p["source"]["conditions"]["test_caps_uf"],
            terminals=sorted(use),
        )
    need(set(controls) == set(ledger["rails"]) - {"VIN"}, "rail set")
    return dict(
        regulators=controls,
        connector=[vin, ret],
        ground=gnd,
        terminals=sorted(nets[gnd]),
        input_terminals=sorted(positive),
    )


def peak(table, pairs):
    x, y = max(pairs, key=lambda pair: table[pair])
    return x, y, table[x, y]


def envelope(src, spec, ports, all_r, t):
    # Li in [0,rating]. Define B>=0 by *both* S_VIN,S_GND <= sum(Li)+B,
    # with S the total positive current injection into that conductor.
    scale = ratio(t)
    rr = {n: {k: q * scale for k, q in r.items()} for n, r in all_r.items()}
    g = rr[ports["ground"]]
    raw = rr["VIN"]
    vin, ret = ports["connector"]
    L = spec["rating"]
    S = len(ports["regulators"]) * L
    line_lo, line_hi = spec["line"]
    in_lo, in_hi = spec["vin"]
    out_lo, out_hi = spec["table"]
    low, high = spec["target"]
    restrictions = {}

    def constrain(tag, margin, slope):
        need(slope >= 0, "negative attenuation")
        restrictions[tag] = (margin, slope)
        return dict(
            intercept_mv=lo(margin),
            loss_mv_per_extra_ma=hi(slope),
            extra_ma_at_zero_margin=lo(margin / slope) if slope else None,
        )

    def pair(tag, a, b, k, source, ground):
        return dict(
            positive=[a, b],
            reference=ground,
            positive_max_mohm=hi(k * 1000),
            source=source,
            scope=tag,
        )

    results = {}
    for net, c in ports["regulators"].items():
        pad = c["pads"]
        z = pad["GND"]
        a = pad["OUT"]
        output = rr[net]
        _, worst, r = peak(output, [(a, x) for x in c["terminals"]])
        _, wref, rg = peak(g, [(z, x) for x in ports["terminals"]])
        leg = pair(
            "all rail terminals crossed with all grounds", a, worst, r, net, [z, wref]
        )
        leg.update(
            ground_max_mohm=hi(rg * 1000),
            pair_count=len(c["terminals"]) * len(ports["terminals"]),
            low=constrain(net + "/out/min", out_lo - low - L * r - S * rg, rg),
            high=constrain(net + "/out/max", high - out_hi - S * rg, rg),
        )
        input_rows = {}
        for pin, limits in (
            ("IN", (line_lo, line_hi)),
            ("EN", (spec["enable"], spec["max_en"])),
        ):
            x = pad[pin]
            rv = raw[vin, x]
            earth = g[ret, z]
            mn, mx = limits
            row = pair("connector referenced", vin, x, rv, "VIN", [ret, z])
            row.update(
                ground_max_mohm=hi(earth * 1000),
                low=constrain(
                    net + "/" + pin + "/min", in_lo - mn - S * (rv + earth), rv + earth
                ),
                high=constrain(net + "/" + pin + "/max", mx - in_hi - S * earth, earth),
            )
            if pin == "EN":
                row["table_point_mv"] = hi(spec["test_en"])
                row["above_table_point_at_zero_extra_mv"] = lo(
                    in_lo - spec["test_en"] - S * (rv + earth)
                )
            input_rows[pin] = row
        ident = c["preload"]
        rp = output[a, ident + ".1"]
        gp = g[z, ident + ".2"]
        _, max_r = initial(src["schematic"]["bom"][ident], t)
        intercept = out_lo - L * rp - S * gp
        bias = constrain(
            net + "/minimum_load", intercept - spec["load_min"] * max_r, gp
        )
        bias.update(
            current_floor_at_zero_extra_ma=lo(intercept / max_r),
            max_r_ohm=hi(max_r),
            loss_ma_per_extra_ma=hi(gp / max_r),
            id=ident,
        )
        results[net] = dict(output=leg, regulator=input_rows, minimum_load=bias)
    a, b, m = peak(g, combinations(ports["terminals"], 2))
    contact = decimal(src["supply_audit"]["contacts"]["reference_allowance_mv"])
    ref = constrain("reference/ground", contact - S * m, m)
    ref.update(
        worst=[a, b],
        peak_mohm=hi(1000 * m),
        target_mv=hi(contact),
        max_span_at_zero_extra_mv=hi(S * m),
    )
    for net, c in ports["regulators"].items():
        x, y, r = peak(rr[net], combinations([c["pads"]["OUT"], *c["terminals"]], 2))
        delta = L * r + S * m
        signals = dict(
            worst_positive=[x, y],
            positive_peak_mohm=hi(r * 1000),
            positive_span_mv=hi(L * r),
            maximum_local_span_at_zero_extra_mv=hi(delta),
            additional_mv_per_extra_ma=hi(m),
            extra_exclusive_for_reference_ma=lo((contact - delta) / m)
            if delta < contact
            else None,
            scope="Bounds the difference of two voltages across the same rail and any two local ground pads, not the external cable or probe.",
        )
        results[net]["terminal_span"] = signals
    need(all(s > 0 for _, s in restrictions.values()), "degenerate path")
    active, limit = min(
        ((k, r / s) for k, (r, s) in restrictions.items()), key=lambda kv: kv[1]
    )
    en_floor = min(
        restrictions[net + "/EN/min"][0]
        + spec["enable"]
        - spec["test_en"]
        - max(F(), limit) * restrictions[net + "/EN/min"][1]
        for net in results
    )
    return dict(
        copper_and_film_c=[0, t],
        copper_resistance_scale_upper=hi(scale),
        combined_table_ceiling_ma=hi(S),
        rails=results,
        ground=ref,
        controlling_margin=active,
        guaranteed_positive_margin_extra_ma_exclusive=lo(limit) if limit > 0 else None,
        enable_above_test_point_mv=lo(en_floor) if limit > 0 else None,
        enable_exact_test_excluded=(limit > 0 and en_floor > 0),
    )


def review_loads(src, spec, args):
    """Rebuild before consuming. A pressure case never fills a missing upper bound."""
    ledger = demand(src)
    accuracy = True if verify_rating(src) else None
    need(
        ledger["output_missing"] == args["unknown"]
        and ledger["output_upper_ma"] == args["working_ma"]
        and src["supply_audit"]["checks"]["full_rating_accuracy"] is accuracy,
        "unverified operating evidence",
    )
    ports = binding(src, ledger)
    rows = {
        n: load_ledger(ledger, n, spec["target"][1], spec["rating"], spec["esr"])
        for n in ports["regulators"]
    }
    # Only carriers that have an approved operating/application record gain
    # the extra fields. Historical no-proof packets keep their format.
    accepted = {
        net + "/" + pin: branch["evidence"]["source_sha256"]
        for net, rail in ledger["rails"].items()
        for pin, branch in rail["branches"].items()
        if branch["scope"]
        in {authority.CAP, authority.TAP, authority.MCU, authority.LDO}
        and branch["max_ma"] is not None
    }
    vin = ledger["rails"]["VIN"]
    extras = {
        name: decimal(row["max_ma"])
        for name, row in vin["branches"].items()
        if name not in rows and row["max_ma"] is not None
    }
    for n, row in rows.items():
        transferred = vin["branches"][n]
        need(
            transferred["scope"] == "output_transfer"
            and transferred["max_ma"] == ledger["rails"][n]["upper_ma"]
            and (row["operating_upper_ma"] is None) == (n in vin["missing"]),
            "output transfer",
        )
    output_complete = all(not x["unresolved"] for x in rows.values())
    need(
        (ledger["output_upper_ma"] is not None) == output_complete
        and (ledger["input_upper_ma"] is None) == bool(vin["missing"]),
        "ledger coverage",
    )
    if not accepted:
        return ledger, ports, rows, {}
    # Use the already outward-rounded per-rail values, never the stress sum.
    output = sum((F(r["known_total_ma"]) for r in rows.values()), F())
    extra = sum(extras.values(), F())
    within = all(F(row["known_total_ma"]) <= spec["rating"] for row in rows.values())
    need(
        ledger["rated_for_operation"] is (within if output_complete else None),
        "rating boundary",
    )
    if accuracy:
        need(
            output_complete and within and not vin["missing"],
            "joint rating needs both tiers",
        )
    return (
        ledger,
        ports,
        rows,
        dict(
            operating=dict(
                approved=accepted,
                output_upper_ma=hi(output) if output_complete else None,
                input_upper_ma=None if vin["missing"] else hi(output + extra),
                vin_extra_unknown=sorted(set(vin["missing"]) - set(rows)),
                vin_extra_subtotal_ma=hi(extra),
                rated_for_operation=ledger["rated_for_operation"],
                regulator_accuracy=accuracy,
                pressure_ma={n: r["pressure_ma"] for n, r in ledger["rails"].items()},
                scope="Each rail assessed separately. VIN includes each complete output once. No ground-current injection, ramp, matrix or thermal proof inferred.",
            )
        ),
    )


def verify(pkg, mesh, expected_sha256):
    """The digest is supplied out of band, not taken from either input."""
    data = (pkg / "source.json").read_bytes()
    sha = sha256(data).hexdigest()
    src = read(pkg / "source.json", sha)
    receipt = json.loads((pkg / "receipt.json").read_bytes(), object_pairs_hook=unique)
    need(
        receipt["board"] == src["key"]
        and receipt["entries"]["source.json"] == sha
        and receipt["qualified"] is False
        and src["qualified"] is False,
        "package lineage",
    )
    item = certified(mesh, expected_sha256, sha, 128)
    spec = inputs(src)
    args = subject(src)
    ledger, ports, rows, operating = review_loads(src, spec, args)
    cut = strip(src, args)
    need(
        all(record["status"] == "ONE_BOUNDARY" for record in cut.values()),
        "VDDA bypass",
    )
    proofs = {}
    models = assemble(src, item["planes"], 75, audit=proofs)
    need(
        set(models) == {*ports["regulators"], ports["ground"], "VIN"}
        and all(
            set(row["ids"]) == set(src["schematic"]["nets"][net])
            for net, row in models.items()
        ),
        "terminal coverage",
    )
    resistances = {n: resistance(m) for n, m in models.items()}
    caps = src["source"]["ambient_c"]
    ceilings = sorted(set([0, 20, caps[1], caps[1] + src["source"]["max_rise_c"]]))
    sweep = [envelope(src, spec, ports, resistances, t) for t in ceilings]
    return dict(
        schema="RailBudget/1",
        **operating,
        board=src["key"],
        source=sha,
        mesh=expected_sha256,
        regulator=src["supply_audit"]["part"],
        authority=TI,
        table_locator="SBVS338H 5.3 / 5.5 DBV, conditional 3.3 V, 1..300 mA",
        evidence=src["supply_audit"]["source"]["conditions"]["source_sha256"],
        proof=proofs,
        ports=ports,
        ordering=cut,
        loads=rows,
        temperatures=sweep,
        extra_unresolved=[
            p for p in ledger["rails"]["VIN"]["missing"] if p not in rows
        ],
        output_unknown=ledger["output_missing"],
        operating_upper_ma=ledger["output_upper_ma"],
        full_rating_accuracy=src["supply_audit"]["checks"]["full_rating_accuracy"],
        assumptions=[
            "Fixed topology, nominal geometry. Point pads, ideal equipotential circular contacts, local positive ohmic conductivity. No copper hotter than the declared ceiling.",
            "Each delivered rail load is nonnegative, <= the table ceiling, with no output backdrive. Each rail and VIN have one positive source. Ground may have multiple sources and sinks.",
            "Total positive current on each of VIN and GND never exceeds the sum of actual rail currents plus the same nonnegative extra budget B.",
            "Margins are conditional on the specified local regulator voltage interval. B is a free parameter. B=0 is an intercept, not a no-load operating point.",
            "A positive preload floor holds only inside the regulated window. It does not establish startup. Nominal 20 C resistance reference, initial tolerance only.",
            "Extra current ceilings describe voltage-only sensitivity. They are not permissible current ratings, device heat limits, or evidence of a real load upper bound.",
        ],
        retained=src["supply_audit"]["holds"],
        qualified=False,
        adopted=False,
        measured=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pkg", type=Path)
    parser.add_argument("mesh", type=Path)
    parser.add_argument("--expect-sha256", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            verify(args.pkg, args.mesh, args.expect_sha256),
            sort_keys=True,
            allow_nan=False,
            indent=2,
        )
    )
