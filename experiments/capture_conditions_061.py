"""Conditional calculations from actual package bindings. No field solve or factory qualification."""

from collections import Counter
import math
from delivery_042 import match, require
from thermal_parts_042 import spi


def close(z, y, name):
    require(
        type(z) in (int, float)
        and math.isfinite(z)
        and math.isclose(z, y, abs_tol=1e-11, rel_tol=1e-10),
        "CORNER",
        name,
    )


def factor(card, delta, sign):
    q = card["parameters"]
    return (1 + sign * q["tolerance_pct"] / 100) * (
        1 + sign * q["tcr_ppm_per_k"] * delta / 1e6
    )


def frame(timing, adc, limits, spec, sclk):
    """Shared-data SAR. Reconstruct the high-idle clock from the requested sample rate."""
    clocks = adc["frame_clocks"]
    slot = 1e9 / (spec["channels"] * spec["rate_hz"])
    period = 1e9 / sclk
    aperture = 2.5 * period
    eoc = (clocks - 0.5) * period
    release, quiet = adc["release_max_ns"], adc["quiet_min_ns"]
    gap = slot - clocks * period
    require(
        timing["host_required"] is True
        and timing["capture_edge"] == "rising"
        and timing["clock_idle"] == "high"
        and timing["sample_on"] == "third SCLK falling"
        and timing["valid_rising_edges"] == [clocks - adc["bits"], clocks - 1]
        and timing["ignore_rising_edges"] == [*range(1, clocks - adc["bits"]), clocks],
        "SCHEDULE",
        "edge partition",
    )
    for key, x in dict(
        bits_per_frame=clocks,
        slot_ns=slot,
        cs_low_ns=clocks * period,
        first_fall_ns=period / 2,
        last_fall_ns=eoc,
        acquisition_ns=aperture,
        conversion_ns=eoc - aperture,
        release_max_ns=release,
        quiet_min_ns=quiet,
        idle_margin_ns=gap - release - quiet,
        release_margin_ns=slot - eoc - release,
        next_bit_setup_available_ns=period / 2 - adc["access_max_ns"],
        hold_available_ns=period / 2 + adc["hold_eoc_min_ns"],
        sdata_load_test_pf=adc["sdata_load_pf_test"],
        test_edge_ns=adc["edge_ns_test"],
        nominal_sdata_pf_after_inactive_output=adc["sdata_load_pf_test"]
        - limits["sdata_off_cap_pf"],
    ).items():
        close(timing[key], x, key)
    nominal = spi(sclk_hz=sclk, rate=spec["rate_hz"])["margins_ns"]
    low, high = limits["duty_pct"]
    # Duty extremes exclude host timing, path skew and clock tolerance.
    return dict(
        nominal,
        min_data_setup=period * (1 - high / 100) - adc["access_max_ns"],
        min_hold=period * low / 100 + adc["hold_eoc_min_ns"],
    )


def conditions(source, spec, common, c, book, adc):
    v = source["electrical"]
    match(v["ambient_c"], spec["ambient_c"], "ENVIRONMENT", "ADC")
    t0, t1 = v["ambient_c"]
    t1 += common["max_temperature_rise_c"]
    temp = max(abs(t0 - 25), abs(t1 - 25))
    match(v["passive_temperature_c"], [t0, t1], "TEMPERATURE", "passives")
    b = source["schematic"]["bom"]
    lookup = book["parts"]
    ref = lookup[b[c["ref"]]]
    buf = lookup[b[c["buf"]]]
    p = ref["limits"]
    u = buf["limits"]
    a = lookup[adc["mpn"]]["limits"]
    supply = [
        spec["supply_v"] * (1 + sign * spec["input_tolerance"]) for sign in (-1, 1)
    ]
    base = ref["parameters"]["output_v"]
    tol = p["initial_pct_25c"] / 100 + 1e-6 * (
        p["drift_box_ppm_per_k"] * (p["ambient_c"][1] - p["ambient_c"][0])
        + p["line_ppm_per_v"] * (p["voltage_v"][1] - base)
        + p["source_ppm_per_ma"] * p["rated_ma"]
    )
    reg = [base * (1 + sign * tol) for sign in (-1, 1)]
    require(
        0 < reg[0] <= reg[1]
        and base == spec["logic_v"]
        and v["bits"] == adc["bits"] >= spec["min_bits"]
        and len(c["adcs"]) == spec["channels"],
        "MODEL",
        "resolution, IO and ADC allocation",
    )
    require(
        v["vref_monitor"] == "high impedance only" and v["dc"]["guaranteed"] is False,
        "CLAIM",
        "ADC",
    )
    cap = [
        sum(
            lookup[m]["parameters"]["c_f"]
            * 1e6
            * (1 + sign * lookup[m]["parameters"]["tolerance_pct"] / 100)
            for target, m in c["specs"].items()
            if target != c["ref"] + ".4"
        )
        for sign in (-1, 1)
    ]
    for key, pair in (
        ("supply_v", supply),
        ("reference_v", reg),
        ("capacitance_uf", cap),
    ):
        for x, y in zip(v[key], pair, strict=True):
            close(x, y, key)
    pull = lookup[book["interfaces"]["spi"]["pullup_mpn"]]
    currents = dict(
        adc_ma=adc["iq_test_ma"],
        buffer_ma=0.002 * (u["iq_max_ua_per_channel_at_5v5"] + a["input_leak_ua"]),
        pull_ma=1000 * reg[1] / (pull["parameters"]["r_ohm"] * factor(pull, temp, -1)),
        sdata_ma=0.2,
    )
    currents["load_ma"] = sum(currents.values()) + currents["adc_ma"]
    currents["input_ma"] = currents["load_ma"] + p["iq_max_ua"] / 1000
    for key, y in currents.items():
        close(v[key], y, key)
    match(v["spi"]["schedule"], c["select"], "SCHEDULE", "exclusive CS")
    sclk = spec.get("sclk_hz", book["interfaces"]["spi"]["sclk_hz"])
    match(v["spi"]["sclk_hz"], sclk, "SCLK", "timing")
    match(source["rate_hz"], spec["rate_hz"], "SAMPLE", "per channel")
    margin = frame(v["spi"], adc, a, spec, sclk)
    choice = source["filter"]
    match(v["filter"]["selected"], choice, "RC", "summary")
    rc = lookup[choice["resistor"]]
    cc = lookup[choice["capacitor"]]
    rr = rc["parameters"]["r_ohm"]
    cf = cc["parameters"]["c_f"]
    close(choice["ohm"], rr, "R")
    close(choice["farad"], cf, "C")
    require(
        Counter(b.values())[choice["resistor"]]
        == Counter(b.values())[choice["capacitor"]]
        == len(c["adcs"]),
        "RC_COUNT",
        "BOM",
    )

    def db(hz, k):
        tau = (spec["source_ohm"] + rr * factor(rc, temp, k)) * cf * factor(cc, temp, k)
        return 10 * math.log10(1 + (math.tau * hz * tau) ** 2)

    loss = db(spec["pass_hz"], 1) + 10 * math.log10(
        1 + (spec["pass_hz"] / buf["parameters"]["gbw_typ_hz"]) ** 2
    )
    rejection = db(spec["stop_hz"], -1)
    rmin = spec["source_ohm"] + rr * factor(rc, temp, -1)
    cmin = math.sqrt(10 ** (spec["min_stop_db"] / 10) - 1) / (
        math.tau * spec["stop_hz"] * rmin
    )
    screened = cf * factor(cc, temp, -1)
    close(choice["pass_loss_db"], loss, "pass")
    close(choice["stop_loss_db"], rejection, "stop")
    score = min(spec["max_loss_db"] - loss, rejection - spec["min_stop_db"])
    close(choice["margin_db"], score, "filter margin")
    lsb = base / (2 ** v["bits"])
    bias = buf["parameters"]["input_bias_typ_pa"] * 1e-12 * (rr + spec["source_ohm"])
    offset = u["vos_max_mv_at_5v_midrail"] / 1000
    dc = (offset + bias + spec["input_v"][1] * tol) / (1 - tol) + (
        a["tue_lsb"] + 0.5
    ) * lsb
    limit = (spec["input_v"][1] - spec["input_v"][0]) * spec["max_dc_fraction"]
    match(source["dc"], v["dc"], "DC", "screen")
    close(v["dc"]["conditional_v"], dc, "model DC")
    close(v["dc"]["limit_v"], limit, "DC limit")
    # Ideal gain error at full scale, separate from the total conditional error.
    vmax = spec["input_v"][1]
    frac = common["dc_path_drop_fraction_max"]
    ideal_ref_loss = base * limit / (vmax + limit)
    thermal = cases(source, c, adc, currents, supply[1], reg[0], common)
    total = dc + thermal["worst_pair_mv"] / 1000
    close(source["physical"]["dc_with_pair_drop_v"], total, "DC PCB")
    return dict(
        status="UNKNOWN",
        screen_ok=score >= 0 and total <= limit and thermal["screen_ok"],
        supply_v=supply,
        reference_v=reg,
        temperature_c=[t0, t1],
        capacitance_uf=cap,
        currents_ma=currents,
        spi_margin_ns=margin,
        bounds=dict(
            min_effective_f=cmin,
            screened_min_f=screened,
            extra_loss_fraction=1 - cmin / screened,
            ideal_reference_loss_limit_v=ideal_ref_loss,
            ideal_error_at_drop_limit_v=vmax * frac / (1 - frac),
            dc_limit_v=limit,
            scope="First-order stop band and ideal ADC gain only. Excludes loading, offset, drift and settling.",
        ),
        pass_loss_db=loss,
        stop_loss_db=rejection,
        filter_margin_db=score,
        conditional_error_v=total,
        error_margin_v=limit - total,
        thermal=thermal,
        scope="Stress currents and typical GBW/bias, mismatched offset conditions. No operating upper bound or ADC acquisition proof.",
    )


def cases(source, c, adc, i, vin, vref, common):
    out = []
    seen = set()
    positive = str(adc["pin_map"]["vdd"])
    negative = str(adc["pin_map"]["gnd"])
    ref, buf, jp, js = c["ref"], c["buf"], c["power"], c["spi"]
    for row in source["physical"]["cases"]:
        channel = row["active"]
        spread = row["spread_over_connected_pads"]
        require(
            type(channel) is int
            and channel in (1, 2)
            and type(spread) is bool
            and (channel, spread) not in seen,
            "CENSUS",
            "ADC heat cases",
        )
        seen.add((channel, spread))
        active = c["adcs"][channel - 1]
        pull = c["pulls"][active]
        expected = [
            ([jp + ".1", jp + ".2"], [ref + ".4", ref + ".1"], vin, i["input_ma"])
        ]
        rail = [ref + ".6", ref + ".1"]
        for name in c["adcs"]:
            expected.append(
                (
                    rail,
                    [name + "." + positive, name + "." + negative],
                    vref,
                    i["adc_ma"],
                )
            )
        expected.extend(
            [
                (rail, [buf + ".8", buf + ".4"], vref, i["buffer_ma"]),
                (rail, [pull + ".1", js + ".1"], vref, i["pull_ma"]),
                (rail, [active + "." + positive, js + ".1"], vref, i["sdata_ma"]),
            ]
        )
        q = row["conditions"]
        result = row["result"]
        require(
            result["board"] == source["key"]
            and result["converged"] is True
            and not result["measured"]
            and not result["qualified"]
            and q["max_rise_c"] == common["max_temperature_rise_c"]
            and q["max_drop_fraction"] == common["dc_path_drop_fraction_max"]
            and q["ambient_c"] == common["ambient_c"][1]
            and q["h_w_m2k"] == 10
            and q["pitch_um"] == result["pitch_um"] == source["physical"]["pitch_um"],
            "HEAT",
            "scope",
        )
        losses = {ref + ".4": (vin * i["input_ma"] - vref * i["load_ma"]) / 1000}
        drops, margins = [], []
        for load, term, (src, sink, voltage, ma) in zip(
            q["loads"], result["terminals"], expected, strict=True
        ):
            for r in (load, term):
                match((r["source"], r["sink"]), (src, sink), "TERMINAL", "supply")
            close(load["amps"], ma / 1000, "stress current")
            close(load["voltage_v"], voltage, "stress rail")
            drop = term["feed_mv"] + term["return_mv"]
            close(term["actual_v"], voltage - drop / 1000, "supply voltage")
            close(
                term["drop_margin_mv"],
                voltage * q["max_drop_fraction"] * 1000 - drop,
                "supply drop",
            )
            drops.append(abs(term["feed_mv"]) + abs(term["return_mv"]))
            margins.append(term["drop_margin_mv"])
            if src == rail:
                losses[sink[0]] = losses.get(sink[0], 0) + voltage * ma / 1000

        watts = {}
        for pin, power in losses.items():
            part = pin.split(".")[0]
            pads = (
                [
                    p
                    for v in source["schematic"]["nets"].values()
                    for p in v
                    if p.split(".")[0] == part
                ]
                if spread
                else [pin]
            )
            for p in pads:
                watts[p] = power / len(pads)
        match(set(q["watts"]), set(watts), "HEAT", "ports")
        for pin, x in watts.items():
            close(q["watts"][pin], x, pin)
        close(sum(watts.values()), vin * i["input_ma"] / 1000, "power balance")
        peak = result["max_rise_k"]
        close(peak, row["max_rise_k"], "case peak")
        close(result["hotspot"][2] - q["ambient_c"], peak, "hotspot")
        close(result["thermal_margin_k"], q["max_rise_c"] - peak, "heat margin")
        close(max(drops), row["worst_pair_mv"], "loop drops")
        out.append(
            dict(
                channel=channel,
                spread=spread,
                rise_k=peak,
                drop_mv=max(drops),
                drop_margin_mv=min(margins),
                input_w=sum(watts.values()),
                copper_w=result["copper_w"],
                balance_w=result["balance_w"],
                ok=peak <= q["max_rise_c"]
                and min(t["drop_margin_mv"] for t in result["terminals"]) >= 0,
            )
        )
    require(len(out) == 4, "CENSUS", "four heat cases")
    peak = max(r["rise_k"] for r in out)
    worst = max(r["drop_mv"] for r in out)
    close(source["physical"]["worst_pair_mv"], worst, "worst pair")
    for flag, key in ((True, "spread_rise_k"), (False, "single_pin_rise_k")):
        close(
            source["physical"][key],
            max(r["rise_k"] for r in out if r["spread"] == flag),
            key,
        )
    return dict(
        cases=out,
        worst_pair_mv=worst,
        rise_k=peak,
        screen_ok=all(r["ok"] for r in out),
        scope="Archived temperature and terminal samples, not a new solve. Input power is wholly assigned to packages and copper loss evaluated separately (extra stress).",
    )


def ratings(bom, book, stress, c, spec, bypass):
    rows = {}
    supply = stress["supply_v"]
    reg = stress["reference_v"]
    currents = stress["currents_ma"]
    io = book["interfaces"]
    temp = stress["temperature_c"]
    bypass_for = {r["capacitor"]: r["target"] for r in bypass["rows"]}
    for ref, mpn in bom.items():
        record = book["parts"][mpn]
        lim = record["limits"]
        q = record["parameters"]
        missing = []
        checks = {}

        def interval(name, x, allowed, *, pressure=False):
            checks[name] = dict(
                pressure=pressure,
                applied=x,
                allowed=allowed,
                margin=(
                    allowed[1] - x[1]
                    if x[0] == allowed[0] == 0
                    else min(x[0] - allowed[0], allowed[1] - x[1])
                ),
            )

        if "ambient_c" in lim:
            interval("ambient_c", spec["ambient_c"], lim["ambient_c"])
            interval("temperature_c", temp, lim["ambient_c"], pressure=True)
        if "rated_v" in lim:
            at_input = bypass_for.get(ref) == c["ref"] + ".4"
            if at_input:
                upper = supply[1]
            elif ref in bypass_for or ref in c["pulls"].values():
                upper = reg[1]
            else:
                upper = spec["input_v"][1]
            interval(
                "voltage_v", [0, upper], [0, lim["rated_v"]], pressure=not at_input
            )
        if "voltage_v" in lim:
            interval(
                "voltage_v",
                supply if ref == c["ref"] else reg,
                lim["voltage_v"],
                pressure=ref != c["ref"],
            )
        if "model_voltage_v" in lim:
            interval("model_voltage_v", reg, lim["model_voltage_v"], pressure=True)
        if ref == c["ref"]:
            interval(
                "stress_ma",
                [0, currents["load_ma"]],
                [0, lim["rated_ma"]],
                pressure=True,
            )
            interval(
                "nominal_load_uf",
                stress["capacitance_uf"],
                lim["output_cap_uf"],
                pressure=True,
            )
            interval(
                "supply_v",
                supply,
                [reg[1] + io["reference"]["dropout_max_v"], lim["voltage_v"][1]],
                pressure=True,
            )
            missing = [
                "Actual load bound, stability with biased capacitance, startup and temperature corners"
            ]
        elif ref == c["buf"]:
            missing = [
                "Full-temperature offset and bias at actual common modes, acquisition and dynamic drive"
            ]
        elif ref in c["adcs"]:
            interval("digital_v", [0, spec["logic_v"]], [0, lim["v_digital_max_v"]])
            interval("analog_v", spec["input_v"], [0, reg[0]], pressure=True)
            missing = [
                "Operating current, sampling kickback, shared bus startup and external drive"
            ]
        elif "r_ohm" in q:
            peak = reg[1] if ref in c["pulls"].values() else spec["input_v"][1]
            least = q["r_ohm"] * factor(record, max(abs(t - 25) for t in temp), -1)
            interval(
                "static_at_70c_w",
                [0, peak**2 / least],
                [0, lim["rated_w_70c"]],
                pressure=True,
            )
            missing = ["Temperature derating above 70 C and actual impulse stress"]
        elif "c_f" in q:
            missing = [
                "Effective capacitance and leakage over temperature, bias and service time"
            ]
        elif "pitch_um" in q:
            match(q["pitch_um"], 2540, "HEADER", mpn)
            missing = ["Mating part, simultaneous contacts and temperature derating"]
        else:
            missing = ["Unsupported application profile"]
        failures = [
            k for k, v in checks.items() if v["margin"] < 0 and not v["pressure"]
        ]
        require(bool(record["source"]) and bool(record["locator"]), "EVIDENCE", mpn)
        rows[ref] = dict(
            mpn=mpn,
            source=record["source"],
            locator=record["locator"],
            limits=lim,
            checks=checks,
            requires=missing,
            violations=failures,
            pressure_exceeded=[
                k for k, v in checks.items() if v["margin"] < 0 and v["pressure"]
            ],
            status="FAIL" if failures else "UNKNOWN" if missing else "PASS",
        )
    failed = sorted(k for k, v in rows.items() if v["violations"])
    pending = sorted(k for k, v in rows.items() if v["status"] == "UNKNOWN")
    return dict(
        components=rows,
        failed=failed,
        missing=pending,
        status="FAIL" if failed else "UNKNOWN" if pending else "PASS",
    )


def operating(app, stress, common):
    """Enforce declared board screens. An in-limit screen cannot certify actual operating loads."""
    out = {}
    rows = app["components"]
    (ref,) = [r["checks"] for r in rows.values() if "stress_ma" in r["checks"]]

    from peer_061 import operating_row

    def add(key, missing, pressure, margins=None):
        out[key] = operating_row(missing, pressure, margins)

    heat = stress["thermal"]
    add(
        "M03",
        [
            "ADC demand over actual sampling, supply and temperature range. Test-point current is not a bound.",
            "Host/VREF loads, leakage and actual output current including startup.",
        ],
        dict(output_ma_at_scenario=ref["stress_ma"]["margin"]),
    )
    add(
        "M04",
        [
            "Loaded reference accuracy including effective capacitance and stability.",
            "Load, return, material and spatial errors for all voltage corners.",
        ],
        dict(
            minimum_declared_mv=min(r["drop_margin_mv"] for r in heat["cases"]),
            dropout_v=ref["supply_v"]["margin"],
        ),
        dict(
            declared_supply_v=ref["voltage_v"]["margin"],
            declared_drop_mv=min(r["drop_margin_mv"] for r in heat["cases"]),
        ),
    )
    add(
        "M05",
        [
            "Actual power distribution, board boundary and convection. No validated junction model or mesh error.",
        ],
        {},
        dict(declared_rise_k=common["max_temperature_rise_c"] - heat["rise_k"]),
    )
    add(
        "M06",
        [
            "Input bias and offset over actual common mode, temperature, effective capacitance and gain bandwidth.",
            "Reference and acquisition errors including switched kickback and buffer recovery.",
        ],
        dict(
            extra_cap_loss_fraction=stress["bounds"]["extra_loss_fraction"],
            ideal_at_rail_limit_v=stress["bounds"]["dc_limit_v"]
            - stress["bounds"]["ideal_error_at_drop_limit_v"],
        ),
        dict(filter_db=stress["filter_margin_db"], dc_v=stress["error_margin_v"]),
    )
    add(
        "M07",
        [
            "Actual host timing and logic thresholds including PCB, connectors, clock tolerance, loading and return.",
        ],
        {k + "_ns": v for k, v in stress["spi_margin_ns"].items()},
        {
            i + ".digital_v": row["checks"]["digital_v"]["margin"]
            for i, row in rows.items()
            if "digital_v" in row["checks"]
        },
    )
    add(
        "M08",
        [
            "Startup sequencing and simultaneous drive before each chip select has been initialized.",
            "Input leakage for chip select over temperature, host drive and power-off backfeed.",
        ],
        {},
    )
    return out
