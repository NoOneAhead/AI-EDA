"""Search upstream current-switch windows; no operating-current or board qualification."""

from argparse import ArgumentParser
from pathlib import Path
from math import fsum
from hashlib import sha256
import json

if __package__:
    from .mcu_probe_057 import assess, need, interval, digest
else:
    from mcu_probe_057 import assess, need, interval, digest

SWITCH = "TPS2553DBVR-1"
BOOK = "686f82d42681fe1cc8bdd1b12adf84c1c7285bfc75a32fedcbba9b62a56139f8"
SERIES = (
    100,
    102,
    105,
    107,
    110,
    113,
    115,
    118,
    121,
    124,
    127,
    130,
    133,
    137,
    140,
    143,
    147,
    150,
    154,
    158,
    162,
    165,
    169,
    174,
    178,
    182,
    187,
    191,
    196,
    200,
    205,
    210,
    215,
    221,
    226,
)
REFERENCES = {
    "switch": [
        "https://www.ti.com/lit/ds/symlink/tps2553.pdf",
        "SLVS841G, Tables 5-1, 6.3-6.5, Sec. 8.5.1 equations 1-3, Table 9-2, package option addendum",
    ],
    "resistor": [
        "https://www.vishay.com/docs/20035/dcrcwe3.pdf",
        "D/CRCW e3 0805 E96, 1%, 100 ppm/K, initial tolerance and TCR only",
    ],
    "controller": [
        "https://www.st.com/resource/en/datasheet/stm32f072c8.pdf",
        "DS9826 Rev6 pp. 56-62, tables 29, 30, 32 and 33 do not jointly bound actual operation",
    ],
}
RON = 0.135


def threshold(r, drift=0.0055):
    need(
        type(r) in (float, int) and type(drift) in (float, int) and 0 <= drift < 1,
        "component input",
    )
    low, high = r * 0.99 * (1 - drift), r * 1.01 * (1 + drift)
    need(15 <= low <= high <= 232, "resistor range")
    return [25230 / high**1.016, 23950 / r**0.977, 22980 / low**0.94]


def inverse(minimum, maximum, drift=0.0055):
    """Strict open window. Test limits already reserve initial ±1% and TCR."""
    need(0 < minimum < maximum and 0 <= drift < 1, "inverse inputs")
    floor = (22980 / maximum) ** (1 / 0.94) / (0.99 * (1 - drift))
    ceiling = (25230 / minimum) ** (1 / 1.016) / (1.01 * (1 + drift))
    need(
        15 < floor * 0.99 * (1 - drift) and floor * 1.01 * (1 + drift) < 232,
        "outside reviewed limiter window",
    )
    edge = threshold(floor, drift)[0]
    return dict(
        strict_floor_kohm=floor,
        strict_ceiling_kohm=ceiling,
        supremum_extra_ma=edge - minimum,
        example_extra_10ma_fits=edge > minimum + 10,
        nonempty=floor < ceiling,
    )


def screen(pressure, rated, vin, required_v, subtotal, rise):
    need(
        0 < pressure and 0 < rated and 0 < required_v and 0 < rise and 0 <= subtotal,
        "budget input",
    )
    vmin, vmax = interval(vin)
    need(2.5 <= vmin <= vmax <= 6.5, "switch voltage")
    rows = []
    for r in SERIES:
        low, nominal, high = threshold(r)
        pressure_gap = low - pressure
        capacity_gap = rated - high
        drop = RON * high
        input_reserve_mv = (vmin - required_v) * 1000 - drop
        valid = pressure_gap > 0 and capacity_gap > 0 and input_reserve_mv > 0
        rows.append(
            dict(
                r_kohm=r,
                estimated_ios_ma=[low, nominal, high],
                pressure_extra_before_trip_ma=pressure_gap,
                ldo_rating_above_clamp_ma=capacity_gap,
                normal_max_drop_mv=drop,
                unallocated_input_drop_mv=input_reserve_mv,
                normal_fet_mw=drop * high / 1000,
                full_short_fet_mw_at_model_clamp=vmax * high,
                short_continuous_required_theta_k_w=1000 * rise / (vmax * high),
                conditional_remaining_to_low_trip_ma=low - subtotal,
                admitted_for_further_study=valid,
            )
        )
    accepted = [row for row in rows if row["admitted_for_further_study"]]
    preferred = max(
        accepted,
        key=lambda v: min(
            v["pressure_extra_before_trip_ma"], v["ldo_rating_above_clamp_ma"]
        ),
        default=None,
    )
    return dict(rows=rows, preferred=preferred)


def application(source, trial, book, sw):
    rail = sw["port"]["rail"]
    branch = source["supply_audit"]["demand"]["rails"][rail]
    [controller] = [
        k
        for k, b in branch["branches"].items()
        if b["scope"] == "all_active_modes_crystal_io_drive_internal_pulls_vbat"
    ]
    need(
        sw == assess(source) and sw["covers_ambient"],
        "unsupported controller or accessory",
    )
    core_max = branch["branches"][controller]["max_ma"]
    banks = trial["power_banks"]
    stage = banks[rail]
    card = book["parts"][stage["mpn"]]["limits"]
    nets = trial["schematic"]["nets"]
    by_pin = {p: n for n, pins in nets.items() for p in pins}
    parts = {z["id"]: z for z in trial["parts"]}
    need(
        len(by_pin) == sum(map(len, nets.values()))
        and len(parts) == len(trial["parts"])
        and by_pin
        == {k + "." + i: n for k, v in parts.items() for i, n in v["bind"].items() if n}
        and {k: v["mpn"] for k, v in parts.items()} == trial["schematic"]["bom"],
        "ECO identity",
    )
    supply = stage["id"]
    need(
        parts[supply]["mpn"] == stage["mpn"]
        and stage["operating_max_ma"] is None
        and stage["pressure_only_ma"] == branch["pressure_ma"],
        "supply evidence",
    )
    need(
        stage["ports"]
        == {
            g: [supply + "." + str(pin) for pin in v]
            for g, v in card["terminal_groups"].items()
        },
        "power pins",
    )
    output = set(stage["ports"]["output"])
    expected = {k for name in branch["branches"] for k in name.split("+")}
    need(set(nets[rail]) == expected | output, "changed branch set")
    out_cap = stage["cout"]
    [condition] = [x for x in trial["conditions"] if x["rail"] == rail]
    need(parts[out_cap]["mpn"] == condition["output_part"], "output cap")
    for pin in expected:
        owner = pin.split(".")[0]
        mpn = parts[owner]["mpn"]
        if mpn == source["schematic"]["bom"][owner]:
            continue
        need(
            owner == out_cap
            and trial["substitutions"][owner] == mpn
            and branch["branches"][pin]["scope"] == "dielectric_dc_leakage"
            and book["parts"][mpn]["functions"] == ["ANODE", "CATHODE"]
            and parts[owner]["bind"] == {"1": rail, "2": source["board"]["ground"]}
            and condition["output_points_only"]["operating_leakage_max_ua"] is None,
            "changed loads",
        )
    cid = stage["cin"]
    cap_input = [
        cid + "." + i
        for i, n in parts[cid]["bind"].items()
        if n != source["board"]["ground"]
    ]
    need(len(cap_input) == 1, "input capacitor")
    through = stage["ports"]["input"] + stage["ports"]["enable"] + cap_input
    [vin] = {by_pin[k] for k in through}
    need(
        vin != rail
        and vin
        == next(
            v["net"] for v in source["supply_audit"]["domains"] if v["net"] not in banks
        ),
        "upstream net",
    )
    need(
        all(
            set(p["ports"]["input"] + p["ports"]["enable"]).isdisjoint(through)
            for k, p in banks.items()
            if k != rail
        ),
        "other rail affected",
    )
    nominal = source["supply_audit"]["input_connector_v"]
    lo, hi = card["tolerance_input_v"]
    need(lo < nominal[0] and hi > nominal[1], "input guarantee window")
    low, high = source["source"]["ambient_c"]
    rise = source["source"]["max_rise_c"]
    need(0 <= low <= high and high + rise <= 75, "resistor film review")
    [core] = [
        entry
        for entry in source["supply_audit"]["domains"]
        if entry["net"] == rail and entry["name"] == "controller"
    ]
    need(
        set(core["feed"]) <= set(controller.split("+")) and core["current_a"] > 0,
        "controller stress binding",
    )
    # Separate pressure from the active limit, substitute the actual probe
    # profile once and remove only a capacitor that this ECO really replaces.
    exclude = {controller, sw["port"]["target"]["VTref"]}
    if parts[out_cap]["mpn"] != source["schematic"]["bom"][out_cap]:
        exclude.add(out_cap + ".1")
    fixed = fsum(
        row["max_ma"]
        for k, row in branch["branches"].items()
        if k not in exclude and row["max_ma"] is not None
    )
    fixed += sw["conditional_probe_reference_upper_ma"]
    rebuilt = max(core["current_a"] * 1000, core_max or 0) + fixed
    old = screen(
        stage["pressure_only_ma"],
        card["rated_ma"],
        nominal,
        lo,
        fixed,
        rise,
    )
    pressure = max(rebuilt, stage["pressure_only_ma"])
    budget = screen(
        pressure,
        card["rated_ma"],
        nominal,
        lo,
        fixed,
        rise,
    )
    patch = dict(
        rail=rail,
        regulator=supply,
        switch=SWITCH,
        isolated_net="switch.OUT",
        move_from=vin,
        move_to_switched_input=through,
        remaining_unswitched_pins=sorted(set(nets[vin]) - set(through)),
        ports={
            "1": vin,
            "2": source["board"]["ground"],
            "3": vin,
            "4": "fault",
            "5": "adjust",
            "6": "switch.OUT",
        },
        add_shunts=[
            {"pins": [vin, source["board"]["ground"]], "effective_min_uf": 0.1},
            {"pins": [vin, "fault"], "ohm": 10000},
            {
                "pins": ["adjust", source["board"]["ground"]],
                "kohm": budget["preferred"]["r_kohm"] if budget["preferred"] else None,
            },
        ],
    )
    return dict(
        cut=patch,
        output_capacitor=parts[out_cap]["mpn"],
        leakage_max_ua=None,
        controller_pins=controller.split("+"),
        original_pressure_ma=stage["pressure_only_ma"],
        original_screen_choice=old["preferred"],
        controller_stress_ma=core["current_a"] * 1000,
        pressure_screen_ma=pressure,
        strict_inverse=inverse(pressure, card["rated_ma"])
        if pressure < card["rated_ma"]
        else None,
        rated_ma=card["rated_ma"],
        conditional_fixed_subtotal_ma=fixed,
        **budget,
    )


def study(source, trials, book):
    src = json.loads(source.read_bytes())
    variants = json.loads(trials.read_bytes())
    parts = json.loads(book.read_bytes())
    need(
        sha256(book.read_bytes()).hexdigest() == BOOK == variants["reviewed_book"]
        and sha256(source.read_bytes()).hexdigest() == variants["source_sha256"],
        "identity",
    )
    probe = assess(src)
    checked = {}
    trace = []
    for i, (t, row) in enumerate(
        zip(variants["alternatives"], variants["layout"], strict=True)
    ):
        need(row["trial"] == digest(t), "trial digest")
        model = application(src, t, parts, probe)
        key = digest(model)
        checked[key] = model
        trace.append(dict(index=i, trial=row["trial"], electrical_screen=key))
    need(trace, "no trials")
    return dict(
        schema="AI-EDA.limiter_screen/1",
        profiles=checked,
        trials=trace,
        input_sha256=variants["source_sha256"],
        trials_sha256=sha256(trials.read_bytes()).hexdigest(),
        accessory_source_configuration=probe["configuration_sha256"],
        scope="Hypothetical upstream ECO. Original stress and independent resistor envelope kept separate.",
        sources=REFERENCES,
        model_limits=[
            "TI threshold equations, no claim of tested limits at interpolated resistances",
            "No backfeed or alternate supply, static load and nonnegative currents only",
            "Pressure does not certify operating draw. No proof below minimum trip including startup and per-pin loads",
            "LDO loaded ground, SHDN, switch input current, leakage and actual Ceff unresolved",
            "No geometry, copper, coupled thermal, signal, sequence, transient or fault verification",
        ],
        eligible_for_board=False,
        controller_operating_upper_ma=src["supply_audit"]["supply_groups"][
            "actual_operating_upper_ma"
        ],
        qualified=False,
    )


if __name__ == "__main__":
    cli = ArgumentParser()
    for name in ("source", "trials", "parts", "output"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    result = study(args.source, args.trials, args.parts)
    args.output.write_bytes(
        json.dumps(
            result, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2
        ).encode()
        + b"\n"
    )
    print(json.dumps([data["preferred"] for data in result["profiles"].values()]))
