"""Independently replay the Fast-mode contract, including all 12-bit CCR choices."""

import argparse
from copy import deepcopy
from itertools import product
import math
import os
from pathlib import Path

from clock_parts_052 import (
    XTAL,
    evidence,
    exact_copper,
    native,
    numeric,
    previous,
    pulls,
    verify,
)
from delivery_042 import AuditError, digest, match, read, require, save


def revised_copper(case):
    live = read(case / "design.json")
    receipt = previous.check_manifest(case)
    match(live["key"], previous.deck_key(live["board"]), "DECK", "new artwork")
    match(receipt["board"], live["key"], "DECK", "receipt")
    for p in live["board"]["parts"]:
        for land in p["package"]["lands"].values():
            if not land.get("pth_um"):
                match(land["mask"], [w + 100 for w in land["size"]], "MASK", p["id"])
    areas = previous.projections(live, case)
    return live, [areas["OSCIN"], areas["OSCOUT"]]


def line_ohm(q, name):
    live = q["design"]
    b = live["board"]
    path = next(p for p in live["routes"] if p["net"] == name)
    steps = sum(b["dielectric"]) + sum(b["copper"])
    width = b["rules"]["width_um"].get(name, b["line"])
    squares = sum(
        math.dist(i, j) / (width * b["copper"][layer - 1])
        for i, j, layer in path["lines"]
    )

    def cylinder(hole):
        tool, bore = hole[:2]
        return steps / (math.pi * (tool + bore) * (tool - bore) / 4)

    for via in path["vias"]:
        match((via["first"], via["last"]), (1, 4), "LAYER", name)
        squares += cylinder([via["tool"], via["finished"]])
    for p in b["parts"]:
        part = p["package"]
        for n, _, _, _, g in part["sites"]:
            if p["bind"].get(n) == name and part["lands"][g].get("pth_um"):
                squares += cylinder(part["lands"][g]["pth_um"])
    return 1.724e-8 * (1 + 0.00393 * (75 - 20)) * 1e6 * squares


def rc(q, contract):
    a = contract["electrical"]
    f = a["limits"]
    wires = [line_ohm(q, n) for n in ("I2C1_SCL", "I2C1_SDA")]
    for x, y in zip(f["series_ohm"], wires, strict=True):
        numeric(x, y, "R", 1e-10)
    nominal = pulls(q)
    upper = nominal * 1.01 * 1.0055 + max(wires)
    lower = nominal * 0.99 * 0.9945
    peers = q.get("test", {}).get("peer_count", 1)
    cap = q["bus_pf"]
    ua = (1 + peers) * 10
    vl, vh = 3.3 * 0.97, 3.3 * 1.03

    # Numerically propagate the charging equation over 16384 equal
    # voltage intervals, avoiding the implementation's time-domain log.
    def travel(r, pull, ref, leak):
        start, end = 0.3 * ref, 0.7 * ref
        if pull - r * leak * 1e-6 <= end:
            return None
        dv = (end - start) / 16384
        return math.fsum(
            cap * 0.001 * dv / ((pull - start - (i + 0.5) * dv) / r - leak * 1e-6)
            for i in range(16384)
        )

    expected = travel(upper, vl, vh, ua)
    if expected is None:
        require(
            a["rise_ns"] is None and not a["rise_ok"], "PHYSICS", "unreachable high"
        )
    else:
        numeric(a["rise_ns"], expected, "RC", 1e-4)
        numeric(a["margin_ns"], 300 - expected, "RC", 1e-4)
        match(a["rise_ok"], expected <= 300, "RISE", "voltage crossing")
    match(contract["rise_ns"], a["rise_ns"], "RISE", "summary")
    match(
        contract["rise_result"],
        "PASS_IN_MODEL" if a["rise_ok"] else "FAIL_IN_MODEL",
        "RISE",
        "status",
    )
    near_low = 1e6 * (vh - 0.4) / lower + ua
    numeric(a["sink"]["required_ua"], near_low, "IOL")
    numeric(a["sink"]["dc_margin_ua"], 3000 - near_low, "peer")
    numeric(
        a["sink"]["low_margin_v"], 0.3 * vl - 0.4 - near_low * 1e-6 * max(wires), "sink"
    )
    match(a["sink"]["dynamic_fall_bounded"], False, "SINK", "static limits only")
    numeric(travel(upper, vl, vh, a["max_ua"]), 300, "inverse leakage", 1e-4)
    match(a["pins"], peers + 1, "LOAD", "endpoints")
    numeric(a["assumed_ua"], ua, "leak")
    fb = a["feedback"]
    require(
        fb["trise_included_in_high"]
        and fb["tfall_included_in_low"]
        and not fb["min_extra_delay_proved"]
        and fb["feedback_delay_ns"] is None,
        "TRISE",
        "feedback",
    )
    numeric(
        fb["zero_leak_to_vih_ns"],
        math.log(1 / 0.35) * (nominal + wires[0]) * cap * 0.001,
        "VIH",
    )
    return expected


def divisors(q, contract, rise):
    t = contract["clock_tree"]
    fall = q.get("test", {}).get("fall_ns", 300.0)
    trees = []
    exact = []
    best = 0.0
    n = 0
    # Re-enumerate RCC paths and brute force every CCR in a separate
    # implementation. Integer ppm tests keep boundary comparisons exact.
    for pre, mul in [(1, 1)] + list(product([1, 2], range(2, 17))):
        sys = 8_000_000 * mul // pre
        if mul != 1 and (sys * 999945 < 16e12 or sys * 1000055 > 72e12):
            continue
        for h, p in product([1, 2, 4, 8, 16, 64, 128, 256, 512], [1, 2, 4, 8, 16]):
            num = sys // h // p
            if num % 1_000_000 or num * 999945 < 4e12 or num * 1000055 > 36e12:
                continue
            trees.append((pre, mul, h, p))
            for hi, lo in [(1, 2), (9, 16)]:
                for ccr in range(4 if hi == 1 else 1, 4096):
                    den = (hi + lo) * ccr
                    if den * 400000 == num:
                        n += 1
                        if num % 10_000_000 == 0:
                            exact.append((pre, mul, h, p, hi, lo, ccr))
                    if (
                        rise is None
                        or rise > 300
                        or fall > 300
                        or num * 1000055 > 400000 * den * 1_000_000
                    ):
                        continue
                    if num / den <= best:
                        continue
                    if (
                        1e9 * hi * ccr / (num * 1.000055) >= 600 + rise
                        and 1e9 * lo * ccr / (num * 1.000055) >= 1300 + fall
                    ):
                        best = num / den
    match(
        (t["trees"], t["exact_before_pclk_note"], t["nominal_exact"]),
        (len(trees), n, len(exact)),
        "TREES",
        "RCC",
    )
    match(t["incompatible_pclk"], n - len(exact), "TREES", "10 MHz condition")
    chosen = (2, 15, 2, 1, 1, 2, 25) if pulls(q) == 1800 else (1, 5, 1, 2, 9, 16, 2)
    match(t["selected"], t["exact"][exact.index(chosen)], "TREES", "selected")
    match(
        [
            tuple(
                e[x] for x in ["pre", "multiplier", "ahb", "apb1", "high", "low", "ccr"]
            )
            for e in t["exact"]
        ],
        exact,
        "TREES",
        "divider list",
    )
    for e in t["exact"]:
        f = 8e6 * e["multiplier"] / e["pre"] / e["ahb"] / e["apb1"]
        match(e["pclk_hz"], f, "CLOCK", "PCLK1")
        match(e["trise"], math.floor(300 * f / 1e9) + 1, "CLOCK", "TRISE")
        numeric(e["nominal_hz"], 400000, "clock")
        numeric(e["fast_hz"], 400022, "clock corner")
        numeric(
            e["low_margin_ns"],
            1e9 * e["low"] / (e["low"] + e["high"]) / 400022 - fall - 1300,
            "low",
        )
        if rise is None:
            match(e["high_margin_ns"], None, "EDGE", "never rises")
        else:
            numeric(
                e["high_margin_ns"],
                1e9 * e["high"] / (e["low"] + e["high"]) / 400022 - rise - 600,
                "high",
                1e-4,
            )
    if best:
        numeric(t["diagnostic_lower_rate"]["nominal_hz"], best, "counterfactual")
    else:
        match(t["diagnostic_lower_rate"], None, "CLOCK", "empty diagnostic")
    match(t["strict_qualified_dividers"], 0, "STRICT", "rate")
    match(contract["strict_matches"], 0, "STRICT", "summary")
    numeric(contract["max_rate_headroom_hz"], -22, "frequency headroom")
    numeric(t["required_extra_delay_ns"], 2500.0 - 1e9 / 400022.0, "delay")
    match(t["minimum_guaranteed_extra_delay_ns"], 0, "CLOCK", "no delay guarantee")
    require(
        not t["lower_rate_is_repair"] and not t["strict_rate_at_positive_corner"],
        "STRICT",
        "no speed substitution",
    )
    return len(exact)


def bias(a):
    b = a["contract"]["bias_constraints"]
    require(not b["approved"] and b["cm_min_from_vendor"] is None, "MODEL", "no Cm")
    match(len(b["sweep"]), len(a["trials"]), "SWEEP", "complete")
    for row, trial in zip(b["sweep"], a["trials"], strict=True):
        match(row["mpn"], trial["mpn"], "SWEEP", "part")
        x = trial["corner_pf"][0]

        def tested(ff):
            # Rate ratio at the two capacitances using eq.4.
            return 400022 * (1 + ff / 2000 / (7 + x)) / (1 + ff / 2000 / 25)

        cm = row["required_cm_ff_at_c0max"]
        if cm is None:
            require(tested(1e12) > 400000, "BIAS", "positive branch")
        else:
            require(
                cm > 0 and tested(0.999 * cm) > 400000 > tested(1.001 * cm),
                "BIAS",
                "threshold",
            )
        shift = trial["pull_ppm"]
        if shift is None:
            match(row["would_bound_fast_rate"], None, "BIAS", "hypothetical")
        else:
            f = 400022 * (1 + shift[1] * 1e-6)
            numeric(row["hypothetical_fast_scl_hz"], f, "hypothetical pull")
            match(row["would_bound_fast_rate"], f <= 400000, "BIAS", "direction")


def branch(a):
    out = a["contract"]["candidate"]
    expected = deepcopy(a["candidate"])
    p = next(x for x in expected["board"]["parts"] if x["id"] == "Y1")
    expected["schematic"]["bom"]["Y1"] = p["mpn"] = XTAL
    p["package"]["source"]["ref"] = "https://abracon.com/parametric/crystals/" + XTAL
    expected["key"] = previous.deck_key(expected["board"])
    match(out, expected, "BRANCH", "only crystal delta")
    match(a["contract"]["crystal"], XTAL, "BOM", "direct MPN")
    match(a["contract"]["qualification"], False, "SCOPE", "clock")
    match(a["contract"]["positive_ppm"], 55, "CLOCK", "D2Y")
    return out["key"]


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--exe", type=Path, required=True)
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--base", type=Path, default=previous.OLD)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--mutate", action="store_true")
    cli.add_argument(
        "--revised",
        action="store_true",
        help="check a new artwork with the +50 um per edge SMT mask rule",
    )
    cli.add_argument("--face-um", type=float)
    cli.add_argument("--er", type=float)
    opts = cli.parse_args()
    if opts.revised != (opts.er is not None and opts.face_um is not None) or (
        opts.er is None
    ) != (opts.face_um is None):
        cli.error("use --revised, --face-um and --er together")
    opts.out.mkdir(parents=True, exist_ok=True)
    sources = evidence(Path(os.environ.get("AIEDA_LIBRARY", "library")))
    ref, _, _ = previous.parent(opts.base)
    data = dict(
        executable=digest(opts.exe),
        cases={},
        rejected={},
        measured=False,
        qualified=False,
    )
    for label, folder in [("base", opts.base), ("alternate", opts.package)]:
        changed = label == "alternate" and opts.revised
        live, areas = revised_copper(folder) if changed else exact_copper(folder, ref)
        q = dict(
            op="clock_margin",
            contract=True,
            design=live,
            detail=True,
            er=[opts.er, opts.er] if changed else [4.1, 4.1],
            anchor=dict(dielectric_um=180, stray_pf=10),
            ambient_c=[0, 75],
            bus_pf=120,
        )
        scenarios = [(label, {})]
        if label == "alternate":
            if pulls(q) == 1800:
                scenarios += [
                    ("peer18", dict(peer_count=18)),
                    ("peer19", dict(peer_count=19)),
                ]
            scenarios += [
                ("peer6", dict(peer_count=6)),
                ("peer7", dict(peer_count=7)),
                ("unreachable", dict(peer_count=100)),
                (
                    "probe",
                    dict(
                        peer_count=1,
                        motional_ff=25,
                        shunt_pf=7,
                        crystal_ma_rms=1.1,
                        fall_ns=250,
                    ),
                ),
            ]
        for tag, test in scenarios:
            z = dict(q, test=dict(test, face_um=opts.face_um) if changed else test)
            a = native(opts.exe, z)
            r = verify(z, a, areas, sources)
            b = a["contract"]
            rise = rc(z, b)
            r.update(
                exact=divisors(z, b, rise),
                branch=branch(a),
                rise_ns=rise,
                limit_ua=b["electrical"]["max_ua"],
            )
            bias(a)
            data["cases"][tag] = r
            save(opts.out / f"{tag}.source.json", z)
            save(opts.out / f"{tag}.json", a)
            if not test:
                again = native(opts.exe, dict(z, design=b["candidate"]))
                match(branch(again), r["branch"], "REPLAY", "D2Y")
                short = native(opts.exe, dict(z, detail=False))
                require(
                    not {"candidate", "clock_tree", "limits"}
                    & short["contract"].keys(),
                    "SIZE",
                    "compact",
                )
                for k, v in short["contract"].items():
                    match(v, b[k], "SIZE", k)
        if opts.mutate and label == "alternate":
            for tag, update in [
                ("zero_peers", {"peer_count": 0}),
                ("huge_peers", {"peer_count": 129}),
                ("layer_mismatch", {"face_um": 199}),
            ]:
                data["rejected"][tag] = native(opts.exe, dict(q, test=update), True)
            for tag, ref, field, value in [
                (
                    "mixed_resistor",
                    "R4",
                    "mpn",
                    "CRCW08052K20FKEA" if pulls(q) == 1800 else "CRCW08051K80FKEA",
                ),
                ("wrong_pull_source", "R5", "source", "missing"),
                ("wrong_pull_mask", "R5", "mask", 12),
                ("altered_solder", "C11", "paste", 2),
                ("altered_mask", "C11", "mask", 2),
                ("altered_osc_mask", "Y1", "mask", 2),
            ]:
                bad = deepcopy(q)
                d = bad["design"]
                p = next(v for v in d["board"]["parts"] if v["id"] == ref)
                if field == "mpn":
                    d["schematic"]["bom"][ref] = p["mpn"] = value
                elif field == "source":
                    p["package"]["source"]["ref"] = value
                else:
                    next(iter(p["package"]["lands"].values()))[field][0] += value
                d["key"] = previous.deck_key(d["board"])
                data["rejected"][tag] = native(opts.exe, bad, True)
            for tag, fn in {
                "mask_leakage": lambda x: x["contract"]["electrical"].update(
                    max_ua=999
                ),
                "ignore_clock": lambda x: x["contract"].update(strict_matches=1),
                "wrong_selected": lambda x: x["contract"]["clock_tree"].update(
                    selected=None
                ),
                "delay": lambda x: x["contract"]["clock_tree"].update(
                    minimum_guaranteed_extra_delay_ns=50
                ),
                "claim_measured": lambda x: x["contract"]["candidate"].update(
                    measured=True
                ),
                "wrong_sku": lambda x: x["contract"]["candidate"]["schematic"][
                    "bom"
                ].update(Y1="ABM7"),
                "drop_divider": lambda x: x["contract"]["clock_tree"]["exact"].pop(),
                "omit_copper": lambda x: x["contract"]["electrical"]["limits"].update(
                    series_ohm=[0, 0]
                ),
                "use_typical_cm": lambda x: x["contract"]["bias_constraints"].update(
                    cm_min_from_vendor=25
                ),
            }.items():
                bad = deepcopy(a)
                fn(bad)
                try:
                    rise = rc(z, bad["contract"])
                    divisors(z, bad["contract"], rise)
                    bias(bad)
                    branch(bad)
                except AuditError as e:
                    data["rejected"][tag] = e.code
                else:
                    raise AssertionError(tag)
    save(opts.out / "contract.json", data)
    print(
        "MATCH",
        len(data["cases"]),
        "clock contracts,",
        len(data["rejected"]),
        "mutations rejected, strict rate remains blocked",
    )


if __name__ == "__main__":
    run()
