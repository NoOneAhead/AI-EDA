"""Read-only M07 evidence for the fitted F0 self-clocked, passive-pull profile.

The controller fields come from the same design as the physical pins. Material
sensitivities never inherit the installed status or alter the design.
"""

import argparse
from copy import deepcopy
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re

import clock_feedback_053 as feedback
import clock_fitted_055 as fitted
from stack_parts_051 import deck_key

LIB = Path(feedback.__file__).resolve().parents[1] / "library"
PUBLIC = Path("examples/acceptance/public.json")
VENDOR = "https://www.vishay.com/docs/20035/dcrcwe3.pdf"
VENDOR_SHA = "ef9bb1e10a526cc550b6629d0a8b0f5485a61fd56ec75d71b3dc337c42d6fb47"
one, need, read, sha = feedback.one, feedback.need, feedback.read, feedback.sha


# Keep runtime and independent proof inputs in the same method manifest.
CLOCK_FILES = (
    "src/hdi/clock/proof.rs",
    "src/hdi/clock/proof/admission.rs",
    "src/hdi/clock/proof/applicability.rs",
    "src/hdi/clock/proof/spatial.rs",
    "experiments/clock_service_056.py",
    "experiments/clock_fitted_055.py",
    "experiments/clock_applicability_060.py",
    "experiments/clock_spatial_060.py",
)


def review_files(*extra):
    root = Path(__file__).resolve().parents[1]
    return {name: sha(root / name) for name in CLOCK_FILES} | {
        name: sha(Path(name)) for name in extra
    }


def digest(v):
    return sha256(fitted.canonical(v)).hexdigest()


def same(x, y, tag):
    need(fitted.canonical(x) == fitted.canonical(y), tag)


def near(x, y):
    need(
        type(x) in (float, int)
        and math.isfinite(x)
        and math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-7),
        "M07 value",
    )


def parts(items):
    p = {v["id"]: v for v in items}
    need(len(items) == len(p), "duplicate reference")
    return p


def resistance(mpn):
    path = LIB / (mpn + ".json")
    code = re.fullmatch(r"CRCW0805(\d)K(\d\d)FKEA", mpn)
    need(
        code and sha(path) == path.with_suffix(".sha256").read_text().strip(),
        "M07 pull provenance",
    )
    card = read(path)
    value = 1000 * int(code[1]) + 10 * int(code[2])
    need(
        card["mpn"] == mpn
        and card["manufacturer"] == "Vishay"
        and card["package"] == "R0805"
        and card["parameters"]["value"] == f"{value / 1000:g}k"
        and all(s.startswith(VENDOR + " ") for s in card["sources"])
        and card["sources"],
        "M07 pull rating",
    )
    return dict(mpn=mpn, ohm=value, sha256=sha(path), tolerance_pct=1, tcr_ppm_k=100)


def crystal(mpn):
    choices = []
    for collection in ["hse", "mcu_carrier"]:
        path = LIB / collection / "parts.json"
        card = read(path)["parts"].get(mpn)
        if card:
            need(
                sha(path) == path.with_suffix(".sha256").read_text().strip(),
                "M07 Y digest",
            )
            q = card["parameters"]
            choices.append(
                dict(
                    mpn=mpn,
                    frequency_hz=q["frequency_hz"],
                    load_pf=q["load_pf"],
                    ppm_pressure=sum(
                        q[k]
                        for k in (
                            "tolerance_ppm",
                            "stability_ppm",
                            "aging_first_year_ppm",
                        )
                    ),
                    sha256=sha(path),
                    source=card["source"],
                    ta_c=card["limits"]["ta_c"],
                )
            )
    return one(choices)


def stimulus(q, t):
    request = q["request"]
    public = read(PUBLIC)
    one(
        v
        for v in public["projects"]
        if v["requirement"] == request["text"]
        and v["layers"] == request["layers"]
        and v["size_mm"] == request["size_mm"]
    )
    same(q["receipt"]["execution"]["brief"], request, "M07 request")
    same(q["receipt"]["execution"]["common"], public["common"], "M07 common")

    def amount(pattern):
        return float(one(re.findall(pattern, request["text"])))

    target = amount(r"([0-9.]+)\s*kHz") * 1e3
    rise = amount(r"上升时间\s*≤\s*([0-9.]+)\s*ns")
    pf = amount(r"总负载\s*([0-9.]+)\s*pF")
    hz = amount(r"外置\s*([0-9.]+)\s*MHz\s*晶体") * 1e6
    k = t["contract"]["limits"]
    need(
        target == k["bus_hz"] == 400000
        and pf == t["conditions"]["bus_pf"]
        and rise == 300
        and hz == k["hse_hz"],
        "M07 demand",
    )
    return dict(bus_hz=target, total_pf=pf, rise_limit_ns=rise, hse_hz=hz)


def bind(q, books):
    d = q["source"]
    t = d["timing"]
    u = t["conditions"]
    i = u["i2c"]
    requested = stimulus(q, t)
    same(q["receipt"]["signal_check"], d["signal_check"], "M07 summary")
    same(q["design"]["board"], d["board"], "M07 board")
    same(q["design"]["routes"], d["routes"], "M07 route")
    need(
        deck_key(d["board"])
        == q["assembly"]["board"]
        == q["receipt"]["board"]
        == d["key"]
        == q["identity"]["board"],
        "M07 key",
    )
    need(
        t["routes_sha256"] == digest(d["routes"]) == q["identity"]["routes_sha256"],
        "M07 copper",
    )
    rec = feedback.reconstruction(d, books)
    al = parts(q["assembly"]["parts"])
    physical = parts(d["board"]["parts"])
    bom = d["schematic"]["bom"]
    for table in [
        q["cam_bom"],
        {k: v["mpn"] for k, v in physical.items()},
        {k: v["mpn"] for k, v in al.items()},
        q["design"]["schematic"]["bom"],
    ]:
        same(table, bom, "M07 BOM")
    pinlist = [p for x in al.values() for p in x["pins"]]
    terminal = parts(pinlist)
    change = d.get("clock_change")
    original = bom
    if change:
        same(change["to"], bom, "M07 fitted clock BOM")
        need(
            change["after"] == d["key"] and set(change["from"]) == set(bom),
            "M07 clock chain",
        )
        original = change["from"]
    prev = d["supply_audit"]["pull_override"]
    same(prev["ids"], i["pullups"], "M07 supply ids")
    fitted_pull = resistance(prev["mpn"])
    need(
        fitted_pull["ohm"]
        == prev["ohm"]
        == i["profile"]["pull_ohm"]
        == t["bus"]["pull_ohm"]
        and prev["mpn"] == i["profile"]["mpn"]
        and fitted_pull["sha256"] == i["profile"]["catalog_sha256"],
        "M07 pull reassignment",
    )
    current = crystal(bom[rec["crystal"]])
    prior = crystal(original[rec["crystal"]])
    need(
        current["frequency_hz"] == prior["frequency_hz"] == requested["hse_hz"]
        and current["ppm_pressure"]
        == t["contract"]["positive_ppm"]
        == t["bus"]["rated_load_positive_ppm"],
        "M07 ppm",
    )
    y = physical[rec["crystal"]]
    need(
        y["package"]["source"]["ref"] == current["source"]
        and y["mpn"] == t["contract"]["crystal"],
        "M07 Y source",
    )
    need(
        u["refs"] == rec["caps"]
        and all(bom[ref] == t["current"]["mpn"] for ref in u["refs"]),
        "M07 fitted caps",
    )
    link = one(
        v for v in d["mux"]["selected"] if v["unit"] == i["binding"]["mux"]["unit"]
    )
    history = {}
    for ref in sorted(set(i["pullups"] + u["refs"] + [rec["crystal"], link["header"]])):
        chain = [v for v in d["changes"] if v.get("id") == ref and "new" in v]
        if chain:
            need(
                all(a["new"] == b["old"] for a, b in zip(chain, chain[1:]))
                and chain[-1]["new"] == original[ref],
                "M07 pre-clock component",
            )
        history[ref] = dict(
            initial_mpn=chain[0]["old"] if chain else None,
            pre_clock_mpn=original[ref],
            fitted_mpn=bom[ref],
        )
    if change:
        for stage, name in ((original, "old"), (bom, "new")):
            need(
                all(stage[ref] == change[name]["mpn"] for ref in u["refs"]),
                "M07 clock material",
            )
        need(
            {ref for ref in bom if original[ref] != bom[ref]}
            <= set(u["refs"] + [rec["crystal"]]),
            "M07 clock altered unrelated parts",
        )
        snapshot = d.get("clock_placement_before_reroute")
        if snapshot:
            for name in ("from", "to", "before", "old"):
                same(change[name], snapshot[name], "M07 pre-layout " + name)
    rails = d["supply_audit"]["demand"]["rails"]
    chains = []
    pins = []
    for j, (signal, ref) in enumerate(zip(["SCL", "SDA"], i["pullups"], strict=True)):
        item = link["assignments"][signal]
        net = i["nets"][j]
        mcu = rec["controller"] + "." + i["pins"][j]
        connector = link["header"] + "." + str(item["header_pin"])
        group = [mcu, ref + ".2", connector]
        same(sorted(group), sorted(d["schematic"]["nets"][net]), "M07 wiring")
        for point in group:
            name, number = point.split(".")
            need(
                terminal[point]["net"] == physical[name]["bind"][number] == net,
                "M07 pin",
            )
        source = physical[ref]["package"]["source"]["ref"]
        need(
            source
            == prev["source"]
            == f"catalog:{fitted_pull['mpn']} SHA256 {fitted_pull['sha256']}"
            and original[ref] == bom[ref] == fitted_pull["mpn"],
            "M07 card",
        )
        rail = physical[ref]["bind"]["1"]
        need(terminal[ref + ".1"]["net"] == rail == rec["supply"], "M07 supply")
        load = rails[rail]["branches"][ref + ".1"]
        need(
            load["mpn"] == bom[ref] and load["evidence"]["id"] == ref, "M07 loaded pull"
        )
        chain = [v for v in d["changes"] if v.get("id") == ref and "new" in v]
        if chain:
            need(
                all(b["old"] == a["new"] for a, b in zip(chain, chain[1:]))
                and chain[-1]["new"] == bom[ref],
                "M07 history",
            )
        predecessor = resistance(chain[-1]["old"]) if chain else fitted_pull
        need(predecessor["ohm"] == prev["previous_ohm"], "M07 previous pull")
        chains.append(predecessor)
        route = one(v for v in d["routes"] if v["net"] == net)
        pins.append(
            dict(
                signal=signal,
                net=net,
                ref=ref,
                host=mcu,
                pin=item["pin"],
                header=connector,
                header_mpn=bom[link["header"]],
                pull_to=rail,
                route_sha256=digest(route),
                resistance_bounds_ohm=load["evidence"]["ohm"],
                rail_load_ma=load["max_ma"],
            )
        )
    same(chains[0], chains[1], "M07 unequal pre-change")
    return dict(
        stimulus=requested,
        history=history,
        lines=pins,
        af=i["binding"]["mux"],
        clock_kernel=i["binding"]["kernel"],
        mcu=bom[rec["controller"]],
        pull=fitted_pull,
        pre_pull=chains[0],
        crystal=current,
        pre_crystal=prior,
        shunts={r: dict(mpn=bom[r], previous_mpn=original[r]) for r in u["refs"]},
        assembled_bom_sha256=digest(bom),
    )


def rc_step(r, cap, source, leak, start, end):
    # Solve v(t)=Vs-(Vs-v0)exp(-t/RC) without using the native logarithm.
    final = source - r * leak
    need(0 <= start < end < final and r > 0 and cap > 0, "RC domain")
    left, right = 0.0, 40.0 * r * cap * 1e-3
    for _ in range(61):
        t = (left + right) * 0.5
        v = final - (final - start) * math.exp(-1e3 * t / (r * cap))
        if v >= end:
            right = t
        else:
            left = t
    near(v, end)
    return right


def model(t, spec, wires, rp, ppm):
    c = t["contract"]
    k = c["limits"]
    z = c["clock_tree"]["selected"]
    hz = spec["hse_hz"]
    kernel = hz * z["multiplier"] / (z["pre"] * z["ahb"] * z["apb1"])
    need(
        z["analog_filter"] is False
        and z["use_pll"] is True
        and kernel == z["pclk_hz"] == z["hclk_hz"],
        "M07 clock profile",
    )
    factor = z["presc"] + 1
    dl, dh = ((z[f] + 1) * factor for f in ("scll", "sclh"))
    nf = z["dnf"]
    count = dl + dh + 2 * (nf + 2)
    tick = 1e9 / kernel
    early = tick / (1 + ppm * 1e-6)
    late = tick / (1 - ppm * 1e-6)
    target = spec["bus_hz"]
    period = 1e9 / target
    pf = spec["total_pf"]
    lo, hi = k["rail_v"]
    wire = max(wires)
    leakage = k["per_pin_ua"] * 2e-6
    sink = min(k["peer_iol_ma"], k["mc_iol_ma"]) * 1e-3
    vol = k["vol_v"]
    need(
        lo < hi
        and 0 < leakage < sink
        and count > 0
        and set(k["rail_v"]) == {3.201, 3.399},
        "M07 SI assumptions",
    )
    dt = max(abs(t0 - 20) for t0 in t["conditions"]["ambient_c"])
    low_factor = 0.99 * (1 - 100e-6 * dt)
    high_factor = 1.01 * (1 + 100e-6 * dt)
    low_r = rp * low_factor
    high_r = rp * high_factor

    def fastest(res):
        return rc_step(res, pf, hi, -leakage, 0.3 * lo, 0.7 * lo)

    def slowest(res):
        return rc_step(res + wire, pf, lo, leakage, 0.3 * hi, 0.7 * hi)

    minimum = fastest(low_r)
    maximum = slowest(high_r)
    worst = rc_step(high_r + wire, pf, lo, leakage, 0.3 * lo, 0.7 * hi)
    required = (hi - vol) / low_r + leakage
    release = rc_step(low_r, pf, hi, -leakage, vol + required * wire, 0.3 * lo)
    quick = count * early
    slow = (count + 2) * late
    upper = 1e9 / (quick + minimum)
    passive = 1e9 / (quick + release)
    fall = 300.0
    margin = {
        "early_low": (dl + nf + 2, 1300 + fall),
        "early_high": (dh + nf + 2, 600 + worst),
        "raw_low": (dl, 1300),
        "raw_high": (dh, 600),
        "spike": (nf, 50),
        "passive_cycle": (count, period - release),
        "data_setup": ((z["scldel"] + 1) * factor, 100 + fall),
        "data_hold": (z["sdadel"] * factor + nf + 3, fall),
    }
    slack = {k: early * n - limit for k, (n, limit) in margin.items()}
    cost = {k: slack[k] / n for k, (n, _) in margin.items() if n > 0}
    valid = z["sdadel"] * factor + nf + 4
    slack["data_valid"] = 900 - fall - valid * late
    cost["data_valid"] = slack["data_valid"] / valid
    # External input compliance is a separate assumption; no active peer on board.
    compliant = 20 + 0.1 * pf
    # With one lumped pull, charge time increases with R. For constant current
    # leakage I, the integrand is CR/(Vhi - v + IR), with positive derivative
    # throughout the receiving range. Thus the DC lower R endpoint is optimistic.
    floor_r = (hi - vol) / (sink - leakage)
    optimistic = fastest(floor_r)
    high_bound = (lo - 0.7 * hi) / leakage - wire
    a, b = 0.0, high_bound * 0.99999
    for _ in range(59):
        guess = (a + b) / 2
        if slowest(guess) <= spec["rise_limit_ns"]:
            a = guess
        else:
            b = guess
    need(a > 0 and slowest(a) <= spec["rise_limit_ns"] + 1e-6, "rise inversion")
    near(slowest(a), spec["rise_limit_ns"])
    near((hi - vol) / floor_r + leakage, sink)
    return dict(
        pull_ohm=rp,
        ppm=ppm,
        kernel_hz=kernel,
        min_ticks=count,
        max_ticks=count + 2,
        count_hz=kernel / count,
        fast_tick_ns=early,
        slow_tick_ns=late,
        zero_slope_upper_hz=1e9 / quick,
        no_slope_remaining_ns=period - quick,
        edge_ns=[minimum, maximum],
        rise_headroom_ns=spec["rise_limit_ns"] - maximum,
        r_ohm=[low_r, high_r],
        pull_current_ma_each=1e3 * hi / low_r,
        required_iol_ma=1e3 * required,
        conditional_iol_margin_ma=1e3 * (sink - required),
        conditional_onset_ns=release,
        settled_upper_hz=passive,
        overspeed_margin_hz=target - passive,
        an4235_hz=[1e9 / (slow + maximum + fall), upper],
        an4235_margin_hz=upper - target,
        finite_edge_shortfall_hz=max(0.0, target - upper),
        shortest_period_excess_ns=quick + minimum - period,
        window_margins_ns=slack,
        per_tick_allowance_ns=cost,
        tightest_guard=min(cost, key=cost.get),
        necessary_uniform_tick_speedup_ns=(quick + minimum - period) / count,
        max_pf_to_reach_if_zero_fall=max(0.0, pf * (period - quick) / minimum),
        st03_both_edges_minimum_ns=2 * compliant,
        st03_max_hz_no_rc_if_both_edges_minimum=1e9 / (quick + 2 * compliant),
        st03_upper_hz_with_rc=1e9 / (quick + max(compliant, minimum) + compliant),
        base_cycle_screen=dict(
            ns_floor_for_settled_guard=period - release,
            ns_ceiling_for_contact_with_target=period - minimum,
            overlap_ns=release - minimum,
            compatible=release >= minimum,
            scope="Same fastest no-slope period. The settled-release guard is sufficient, not necessary. A negative overlap excludes retiming under these two tests only; it is not a device impossibility proof.",
        ),
        continuous_pull=dict(
            nominal_ohm_by_sink=floor_r / low_factor,
            nominal_ohm_by_rise=a / high_factor,
            min_rise_if_dc_at_vol_ns=optimistic,
            optimistic_hz_if_zero_fall=1e9 / (quick + optimistic),
            necessary_shortfall_hz=max(0.0, target - 1e9 / (quick + optimistic)),
        ),
    )


def verify_native(s, row):
    t = s["timing"]
    tree = t["contract"]["clock_tree"]["selected"]
    f = t["contract"]["fitted_proof"]
    report = s["signal_check"]
    m = report["service"]
    need(
        m["target_hz"] == t["contract"]["limits"]["bus_hz"]
        and m["status"] == f["m07"]["status"],
        "M07 service identity",
    )
    need(
        tree["abs_tick_stress_ns"] == 0
        and t["contract"]["electrical"]["feedback"]["sync_cycles_per_edge"] == [2, 3],
        "M07 sync",
    )
    for k, x in row["window_margins_ns"].items():
        near(x, tree["margins_ns"][k])
    for a, b in zip(row["an4235_hz"], tree["an4235_hz"], strict=True):
        near(a, b)
    for a, b in zip(row["an4235_hz"], t["bus"]["an4235_hz"], strict=True):
        near(a, b)
    near(row["overspeed_margin_hz"], report["rate_margin_hz"])
    near(row["overspeed_margin_hz"], t["bus"]["frequency_headroom_hz"])
    near(row["finite_edge_shortfall_hz"], f["m07"]["finite_edge_shortfall_hz"])
    near(row["rise_headroom_ns"], report["rise_margin_ns"])
    near(row["count_hz"], m["nominal_counter_hz"])
    near(row["zero_slope_upper_hz"], m["ideal_edge_high_hz"])
    near(row["settled_upper_hz"], m["settled_release_high_hz"])
    near(row["edge_ns"][0], t["contract"]["electrical"]["limits"]["fast_cross_ns"])
    near(
        row["conditional_onset_ns"],
        t["contract"]["electrical"]["feedback"][
            "release_to_input_low_threshold_min_ns"
        ],
    )
    near(
        row["required_iol_ma"] * 1e3, t["contract"]["electrical"]["sink"]["required_ua"]
    )
    need(
        m["finite_edges_reach_target"]
        is (row["an4235_hz"][0] <= m["target_hz"] <= row["an4235_hz"][1]),
        "M07 finite-edge flag",
    )
    if row["finite_edge_shortfall_hz"] > 0:
        need(
            m["guaranteed_hz"] is None and f["m07"]["status"] != "PASS",
            "M07 false promotion",
        )
    return f


def load(package):
    base = Path(package)
    s, identity = feedback.packet(base)
    q = {
        k: read(base / (k + ".json"))
        for k in ("receipt", "design", "request", "assembly")
    }
    need(
        {"assembly.json", "cam/BOM.csv"} <= q["receipt"]["entries"].keys(),
        "M07 missing receipt inputs",
    )
    with (base / "cam" / "BOM.csv").open(encoding="utf8", newline="") as f:
        header, *rows = csv.reader(f, strict=True)
    need(
        header == ["ref", "part"]
        and len(rows) == len(dict(rows))
        and all(len(row) == 2 for row in rows),
        "M07 CAM BOM",
    )
    q.update(source=s, identity=identity, cam_bom=dict(rows))
    return q


def inspect(q, books, *, published_056=False):
    assigned = bind(q, books)
    s = q["source"]
    t = s["timing"]
    e = feedback.edges(s)
    pitch = assigned["stimulus"]
    wires = e["wire_ohm"]
    row = model(
        t, pitch, wires, assigned["pull"]["ohm"], assigned["crystal"]["ppm_pressure"]
    )
    for line, r in zip(assigned["lines"], wires, strict=True):
        for a, b in zip(line["resistance_bounds_ohm"], row["r_ohm"], strict=True):
            near(a, b)
        near(line["rail_load_ma"], row["pull_current_ma_each"])
        line["wire_ohm"] = r
    f = verify_native(s, row)
    verified = fitted.audit(s, required=True, published_056=published_056)
    same(f["m07"], verified["m07"], "M07 verified")
    m = s["signal_check"]
    need(
        m["hardware"] == {"measured": False, "status": "UNKNOWN"}
        and f["hardware"] == m["hardware"],
        "M07 hardware claim",
    )
    need(not m["failures"] or f["m07"]["status"] != "PASS", "M07 conflict")
    for name in ["high", "low"]:
        near(m[name + "_margin_ns"], row["window_margins_ns"]["early_" + name])
    same(m["unverified"], f["missing"] + f["violations"], "M07 open conditions")
    return assigned, row, e


def recorded(t, binding, installed, wires):
    cases = []
    for name, pull, y in [
        ("pre_values", "pre_pull", "pre_crystal"),
        ("pull_only", "pull", "pre_crystal"),
        ("clock_only", "pre_pull", "crystal"),
        ("fitted", "pull", "crystal"),
    ]:
        c = model(
            t,
            binding["stimulus"],
            wires,
            binding[pull]["ohm"],
            binding[y]["ppm_pressure"],
        )
        if name == "fitted":
            same(c, installed, "M07 material replay")
        cases.append(
            dict(
                case=name,
                pull_mpn=binding[pull]["mpn"],
                crystal_mpn=binding[y]["mpn"],
                rise_headroom_ns=c["rise_headroom_ns"],
                maximum_rise_ns=c["edge_ns"][1],
                shortest_period_excess_ns=c["shortest_period_excess_ns"],
                conditional_max_service_hz=c["an4235_hz"][1],
                conditional_service_gap_hz=c["finite_edge_shortfall_hz"],
                overspeed_margin_hz=c["overspeed_margin_hz"],
                pair_supply_ceiling_ma=2 * c["pull_current_ma_each"],
                fitted=name == "fitted",
            )
        )
    old, new = cases[0], cases[-1]
    delta = {
        k: new[k] - old[k]
        for k in (
            "maximum_rise_ns",
            "conditional_max_service_hz",
            "overspeed_margin_hz",
            "pair_supply_ceiling_ma",
        )
    }
    return dict(
        cases=cases,
        fitted_minus_pre_values=delta,
        scope="Counterfactual material values on the FINAL copper and counters only. Crystal rating at CL, not its installed frequency. No counterfactual inherits a clock source, electrical pass, measured value or full design eligibility.",
    )


def mutations(q, books, binding, *, published_056=False):
    original = q["source"]
    service = original["signal_check"]["service"]
    residual = original["timing"]["contract"]["fitted_proof"]["m07"][
        "finite_edge_shortfall_hz"
    ]
    already_pass = service["status"] == "PASS"
    ch = binding["lines"][0]
    edits = (
        (
            "lost_history",
            lambda p: p["source"]["clock_change"]["from"].update(
                {next(iter(binding["shunts"])): "other"}
            ),
        ),
        (
            "wrong_frequency",
            lambda p: p["source"]["signal_check"]["service"].update(target_hz=399999),
        ),
        (
            "sync_stages",
            lambda p: p["source"]["timing"]["contract"]["electrical"][
                "feedback"
            ].update(sync_cycles_per_edge=[1, 2]),
        ),
        ("CAM_pull", lambda p: p["cam_bom"].update({ch["ref"]: "other"})),
        (
            "clock_material",
            lambda p: p["source"]["clock_change"]["to"].update({ch["ref"]: "other"}),
        ),
        (
            "header_pin",
            lambda p: one(
                x
                for x in p["assembly"]["parts"]
                if x["id"] == ch["header"].split(".")[0]
            )["pins"].clear(),
        ),
        (
            "old_pull",
            lambda p: p["source"]["supply_audit"]["pull_override"].update(
                previous_ohm=-1
            ),
        ),
        (
            "branch_current",
            lambda p: p["source"]["supply_audit"]["demand"]["rails"][ch["pull_to"]][
                "branches"
            ][ch["ref"] + ".1"].update(max_ma=0),
        ),
        (
            "mcu_leg",
            lambda p: p["source"]["timing"]["conditions"]["i2c"]["pins"].reverse(),
        ),
        ("route_digest", lambda p: p["identity"].update(routes_sha256="other")),
        ("changed_copper", lambda p: p["source"]["routes"].reverse()),
        ("different_input", lambda p: p["request"].update(text="different")),
        (
            "raw_counter",
            lambda p: p["source"]["timing"]["contract"]["clock_tree"][
                "selected"
            ].update(scll=0),
        ),
        (
            "lost_residual",
            lambda p: p["source"]["timing"]["contract"]["fitted_proof"]["m07"].update(
                finite_edge_shortfall_hz=0 if residual else 1
            ),
        ),
        (
            "leak_omitted",
            lambda p: p["source"]["timing"]["contract"]["electrical"].update(
                assumed_ua=0
            ),
        ),
        (
            "stale_ppm",
            lambda p: p["source"]["timing"]["contract"].update(positive_ppm=-1),
        ),
        (
            "ground_settled",
            lambda p: p["source"]["timing"]["contract"]["electrical"][
                "feedback"
            ].update(settled_low_verified=True),
        ),
        (
            "change_spec",
            lambda p: p["source"]["timing"]["contract"]["limits"].update(bus_hz=399999),
        ),
        (
            "claim_service",
            lambda p: p["source"]["signal_check"]["service"].update(
                guaranteed_hz=None if already_pass else service["target_hz"],
                status="UNKNOWN" if already_pass else "PASS",
            ),
        ),
        (
            "missing_errors",
            lambda p: p["source"]["signal_check"].update(
                unverified=[] if original["signal_check"]["unverified"] else ["missing"]
            ),
        ),
        (
            "false_margin",
            lambda p: p["source"]["signal_check"].update(
                rate_margin_hz=0 if original["signal_check"]["rate_margin_hz"] else 1
            ),
        ),
        (
            "claim_hardware",
            lambda p: p["source"]["signal_check"]["hardware"].update(
                status="PASS", measured=True
            ),
        ),
    )
    rejected = {}
    for label, edit in edits:
        trial = deepcopy(q)
        edit(trial)
        trial["receipt"]["signal_check"] = deepcopy(trial["source"]["signal_check"])
        try:
            inspect(trial, books, published_056=published_056)
        except (KeyError, ValueError) as exc:
            rejected[label] = str(exc)
        else:
            raise AssertionError(label)
    return rejected


def current_projection(package, review):
    """Bind a service audit to the same report, allowing genuine failures."""
    d, identity = feedback.packet(Path(package))
    same(identity, review["identity"], "changed package after service audit")
    proof = d["timing"]["contract"]["fitted_proof"]
    same(review["m07"], proof["m07"], "installed M07")
    same(review["m06_status"], proof["m06"]["status"], "installed M06")
    same(review["unverified"], proof["missing"], "installed gaps")
    same(review["violations"], proof["violations"], "installed violations")
    same(review["failures"], d["signal_check"]["failures"], "installed failures")
    same(
        review["provenance"]["registry_sha256"],
        proof["registry_sha256"],
        "installed registry",
    )
    return d


def audit(package, mutate=False, *, vendor=None, st=None, published_056=False):
    q = load(package)
    if vendor is not None:
        need(sha(Path(vendor)) == VENDOR_SHA, "M07 supplier")
    books = feedback.catalogs(LIB, Path(st) if st is not None else None)
    b, row, edge = inspect(q, books, published_056=published_056)
    s = q["source"]
    t = s["timing"]
    f = t["contract"]["fitted_proof"]
    z = t["contract"]["clock_tree"]["selected"]
    # Re-run the independent legal counter search at both existing pressures.
    scans = [
        feedback.scan(z["multiplier"], books[0], b["crystal"]["ppm_pressure"], edge, v)
        for v in [0.0, 0.30]
    ]
    for h in scans:
        feedback.forward(h, edge)
    feedback.counter_results(s, scans, edge)
    material = recorded(t, b, row, edge["wire_ohm"])
    rejected = mutations(q, books, b, published_056=published_056) if mutate else {}
    need(q["identity"] == feedback.packet(Path(package))[1], "M07 changed during audit")
    need(
        len(scans) == 2 and z["feasible_exact"] == scans[0]["exact_count"],
        "M07 reproduced scan",
    )
    return dict(
        schema="ClockService/1",
        identity=q["identity"],
        m07=f["m07"],
        m06_status=f["m06"]["status"],
        failures=s["signal_check"]["failures"],
        unverified=f["missing"],
        violations=f["violations"],
        counters={k: z[k] for k in fitted.FIELDS},
        binding=b,
        model=row,
        material=material,
        provenance=dict(
            method_sha256=sha(Path(__file__)),
            feedback_sha256=sha(Path(feedback.__file__)),
            fitted_sha256=sha(Path(fitted.__file__)),
            public_sha256=sha(PUBLIC),
            registry_sha256=f["registry_sha256"],
            pull_document=dict(
                url=VENDOR,
                locator="20035 pp1-3,11 CRCW0805 FKEA, 14-Apr-2026",
                sha256=VENDOR_SHA,
                bytes_checked=vendor is not None,
            ),
            st=books[0]["sources"],
            st_bytes_checked=st is not None,
        ),
        scopes=dict(
            original=b["stimulus"],
            digital=dict(
                source="RM0091 26.4, AN4235, DS9826, ES0223 and selected counters",
                zero_edge_nominal_hz=row["count_hz"],
                legal_counter_count=z["feasible_exact"],
                total_cycle_ticks_including_sync=[row["min_ticks"], row["max_ticks"]],
                conservative_guard_ns=min(row["per_tick_allowance_ns"].values()),
                guard_valid_if="Every tick stays within the rated ppm interval enlarged by this absolute budget. This is not established for the mounted clock.",
            ),
            passive_model=dict(
                overspeed_margin_hz=row["overspeed_margin_hz"],
                signed_target_margin_hz=row["an4235_margin_hz"],
                clock_guard_overlap_ns=row["base_cycle_screen"]["overlap_ns"],
                requires="Shared zero-offset return, release from settled low, no extra pull, total load and receiver thresholds, bounded leakage.",
            ),
            controller=f["m07"],
            service_proof_window_ns=[1e9 / b["stimulus"]["bus_hz"]] * 2,
            externally_clocked=dict(
                period_ns=z["external_scl"]["period_ns"],
                conditional_window=z["external_scl"]["window_in_model"],
                peer_verified=z["external_scl"]["peer_verified"],
                guaranteed_hz=z["external_scl"]["guaranteed_hz"],
                scope=z["external_scl"]["scope"],
            ),
        ),
        assumptions=dict(
            rail_v=t["contract"]["limits"]["rail_v"],
            temperature_c=t["conditions"]["ambient_c"],
            total_leakage_ua=edge["total_leakage_ua"],
            peer_iol_ma_at_vol=t["contract"]["limits"]["peer_iol_ma"],
            vol_v=t["contract"]["limits"]["vol_v"],
            tick_pressure_ns=[0, 0.30],
            scope=[
                "Conditional F0 self-clocked control, no stretching. No settings are written.",
                "Shared return and independent rail corners. One lumped total load on each line. No additional pull-up assumed. Peer and cable characteristics unknown.",
                "Idle level at release and DC sink strength do not certify falling slew or instantaneous dynamic behavior.",
                "Rated ppm pressure at nominal load. PLL cycle jitter is not an absolute tick error bound.",
                "AN4235 Table 2 Rev.03 lower slew is an additional screen. The native optimistic bound credits zero fall.",
                "Only the specified integrated field constraints govern the M07 status. Settled release bounds overspeed. A nominal count or an assumed external source never establishes self-clocked service.",
            ],
        ),
        rejected=rejected,
        measured=False,
        qualified=False,
        production=False,
    )


def compare(package, previous):
    now = audit(package)
    old = audit(previous)
    same(
        now["binding"]["stimulus"],
        old["binding"]["stimulus"],
        "M07 incompatible demands",
    )
    same(
        now["identity"]["request_sha256"],
        old["identity"]["request_sha256"],
        "M07 different original",
    )

    def nets(p):
        s, i = feedback.packet(Path(p))
        table = {x["net"]: digest(x) for x in s["routes"]}
        need(len(s["routes"]) == len(table), "duplicate route")
        return table, i

    new, i = nets(package)
    prior, j = nets(previous)
    need(i == now["identity"] and j == old["identity"], "M07 revisions changed")
    delta = sorted(k for k in set(new) | set(prior) if new.get(k) != prior.get(k))
    swapped = None
    if delta:
        trial = load(package)
        trial["identity"] = j
        try:
            inspect(trial, feedback.catalogs(LIB, None))
        except ValueError as exc:
            swapped = str(exc)
        else:
            raise AssertionError("wrong revision accepted")
    return dict(
        current=i,
        previous=j,
        changed_routes=delta,
        wrong_revision_rejected=swapped,
        same_material=now["binding"]["assembled_bom_sha256"]
        == old["binding"]["assembled_bom_sha256"],
        same_bus_legs=now["binding"]["lines"] == old["binding"]["lines"],
        same_counter=now["counters"] == old["counters"],
        same_reduced_model=now["model"] == old["model"],
        same_paired_sensitivity=now["material"] == old["material"],
        new_minus_old_gap_hz=now["model"]["finite_edge_shortfall_hz"]
        - old["model"]["finite_edge_shortfall_hz"],
        scope="Reconstructed independently. Equality of a shared-ground scalar model does not prove equality of actual ground offsets or SI.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("package", "out", "compare", "vendor", "st"):
        p.add_argument("--" + k, type=Path, required=k in ("package", "out"))
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    ans = audit(a.package, a.mutate, vendor=a.vendor, st=a.st)
    if a.compare:
        result = compare(a.package, a.compare)
        same(result["current"], ans["identity"], "M07 current package")
        ans["comparison"] = result
    with a.out.open("x", encoding="utf8") as f:
        json.dump(ans, f, indent=2, allow_nan=False, ensure_ascii=False)
    print(ans["identity"]["revision"][:8], ans["m07"], len(ans["rejected"]))
