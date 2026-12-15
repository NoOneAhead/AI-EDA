"""Compare fixed CCR and synchronized Fast-mode timing without changing the design.

F103 inputs carry a hypothetical F0 comparison. For fitted F0 inputs, independently
reconstruct passive edges, counters, supply domains and pin assignments.
"""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import math
from clock_fitted_055 import audit as fitted_clock
from pathlib import Path

FAMILY = "STM32F072C8T6"
PROFILE_HASH = "6d6f6adbde7d3ff30c022b1b43c8d3ac53f01fc7f7aca84d7d00cb25e7310b9a"
FMAX = 400000
T = 1e9 / FMAX
AF = (50.0, 260.0)
PULLS = {"CRCW08051K80FKEA": 1800, "CRCW08052K20FKEA": 2200}


def need(check, why):
    if not check:
        raise ValueError(why)


def one(seq):
    (item,) = seq
    return item


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    def unique(pairs):
        v = dict(pairs)
        need(len(v) == len(pairs), "duplicate JSON key")
        return v

    def reject(value):
        raise ValueError(f"non-finite JSON number: {value}")

    return json.loads(p.read_bytes(), object_pairs_hook=unique, parse_constant=reject)


def equal(x, y):
    need(math.isfinite(x) and abs(x - y) < 1e-6, "value mismatch")


def packet(base):
    receipt = read(base / "receipt.json")
    ordered = ["request.json", "design.json", "schematic.json", "cam/manifest.json"]
    required = {"source.json", *ordered}
    need(required <= receipt["entries"].keys(), "missing input")
    for fn, digest in receipt["entries"].items():
        file = (base / fn).resolve()
        need(file.is_relative_to(base.resolve()) and file.is_file(), "entry path")
        need(sha(file) == digest, "wrong assembly")
    manifest = read(base / "cam/manifest.json")
    need(
        manifest
        == {
            name[4:]: digest
            for name, digest in receipt["entries"].items()
            if name.startswith("cam/") and name != "cam/manifest.json"
        },
        "CAM provenance",
    )
    revision = sha256(
        json.dumps(
            [receipt["entries"][k] for k in ordered], separators=(",", ":")
        ).encode()
    ).hexdigest()
    need(revision == receipt["revision"], "revision")
    d = read(base / "source.json")
    graph = read(base / "schematic.json")
    request = read(base / "request.json")
    need(
        graph["board"] == d["key"] and request["text"] == receipt["base_spec"]["text"],
        "request",
    )
    if "layers" in request:
        need(request["layers"] == len(d["board"]["copper"]), "layer count")
    if "size_mm" in request:
        need([v * 1000 for v in request["size_mm"]] == d["board"]["size"], "size")

    def canonical(q):
        return (
            q["bom"],
            sorted(q["nc"]),
            {k: sorted(row) for k, row in q["nets"].items()},
        )

    need(canonical(graph["schematic"]) == canonical(d["schematic"]), "mapped schematic")
    board = read(base / "design.json")
    for k in ("board", "routes", "schematic", "key", "bypass", "contacts", "fixture"):
        need(board[k] == d[k], "inconsistent " + k)
    need(
        d["key"] == receipt["board"] == receipt["source_key"] == d["timing"]["parent"],
        "identity",
    )
    need(receipt["signal_check"] == d["signal_check"], "summary")
    h = sha256(
        json.dumps(d["routes"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    need(h == d["timing"]["routes_sha256"], "route identity")
    return d, dict(
        board=d["key"],
        revision=receipt["revision"],
        routes_sha256=h,
        receipt_sha256=sha(base / "receipt.json"),
        source_sha256=sha(base / "source.json"),
        request_sha256=sha(base / "request.json"),
    )


def catalogs(lib, vendor):
    path = lib / "timing" / f"{FAMILY}.json"
    need(sha(path) == PROFILE_HASH, "timing inputs")
    t = read(path)
    part = lib / f"{FAMILY}.json"
    if not part.exists():
        part = lib / "options" / "devices" / part.name
    for k, h in t["files"].items():
        file = part if k == part.name else lib / k
        if k.startswith("mux/"):
            file = lib / "options" / k
        need(
            sha(file) == h == file.with_suffix(".sha256").read_text("utf8").strip(),
            "device identity",
        )
    if vendor:
        for k, e in t["sources"].items():
            need(sha(vendor / (k + ".pdf")) == e["sha256"], "datasheet")
    return (
        t,
        read(part),
        read(lib / "options" / "mux" / f"{FAMILY}.json"),
        read(lib / "mux_caps" / f"{FAMILY}.json"),
    )


def substitution(d, books):
    dev, part, mux, caps = books
    need(dev["id"] == part["mpn"] == mux["id"] == caps["id"] == FAMILY, "wrong device")
    pins = {p["number"]: p["name"] for p in part["pins"]}
    need(
        len(pins) == len(set(pins.values())) == 48 and set(pins) == set(range(1, 49)),
        "pinout",
    )
    need(
        caps["boot"] == ["BOOT0"] and pins[20] == "PB2" and pins[44] == "BOOT0",
        "boot source",
    )
    need([pins[k] for k in [5, 6]] == mux["clock"] == ["PF0", "PF1"], "oscillator")
    need(
        {k for k in pins if pins[k] == "VDDIO2"}
        == set(dev["supply_pins"]["VDDIO2"])
        == {36},
        "VDDIO2",
    )
    need(
        dev["io_domain"]["VDDIO2"] == [29, 30, 31, 32, 33, 34, 37, 38], "affected pins"
    )
    need(
        dev["digital_sync_ticks"] == [2, 3] and dev["analog_filter_ns"] == list(AF),
        "filter range",
    )
    need(dev["pll"]["absolute_period_error_max_ps"] is None, "unbounded phase")
    chip = d["mux"]["controller"]
    obj = one(p for p in d["board"]["parts"] if p["id"] == chip)
    need(
        obj["mpn"] == d["schematic"]["bom"][chip]
        and obj["mpn"] in (FAMILY, "STM32F103C8T6"),
        "source device",
    )
    assigned = []
    used = set()
    for i in d["mux"]["selected"]:
        unit = i["unit"]
        if unit == "SWD":
            keys = ("SWDIO", "SWCLK")
            opts = [dict(unit="SWD", pins=["PA13", "PA14"], config="AF0")]
        elif unit.startswith("USART"):
            keys = ("TX", "RX")
            opts = mux["groups"]["uart"]
        else:
            need(unit.startswith("I2C"), "unsupported peripheral")
            keys = ("SCL", "SDA")
            opts = mux["groups"]["i2c"]
        signals = [i["assignments"][k] for k in keys]
        pads = [s["pad"] for s in signals]
        for s in signals:
            pad = s["pad"]
            need(
                pad not in used
                and pins[pad] == s["pin"]
                and obj["bind"][str(pad)] == s["net"],
                "pin conflict",
            )
            need(f"{chip}.{pad}" in d["schematic"]["nets"][s["net"]], "missing net")
            used.add(pad)
        match = one(
            x
            for x in opts
            if x["unit"] == unit and x["pins"] == [s["pin"] for s in signals]
        )
        if obj["mpn"] == FAMILY:
            expect = (
                one(p for p in mux["groups"]["debug"] if p["unit"] == unit)
                if unit == "SWD"
                else match
            )
            need(i["firmware"] == expect["config"], "wrong alternate")
        assigned.append(
            dict(
                match,
                pads=pads,
                signals=keys,
                domains=[
                    "VDDIO2" if pad in dev["io_domain"]["VDDIO2"] else "VDD"
                    for pad in pads
                ],
            )
        )
    return dict(
        part=FAMILY,
        af_subset=assigned,
        fitted=obj["mpn"] == FAMILY,
        supply_pins=dev["supply_pins"],
        sequence=dev["sequence"],
        bypass_nf=dev["external_capacitors_nf"],
        boot=caps["boot"],
        boot_high_requires="nBOOT1=1 for system memory; PB2 is not BOOT1",
        not_drop_in=[
            "boot",
            "oscillator",
            "domain sequencing and bypass",
            "clocking",
            "rail current",
            "peripheral electrical behavior",
            "layout and assembly",
        ],
    )


def wire(d, name, hot):
    b = d["board"]
    h = sum(b["copper"]) + sum(b["dielectric"])
    width = b["rules"]["width_um"].get(name, b["line"])
    p = one(i for i in d["routes"] if i["net"] == name)
    local = p.get("width_um", {})
    need(
        all(
            str(i) == str(int(i)) and 0 <= int(i) < len(p["lines"]) and v > 0
            for i, v in local.items()
        ),
        "line override",
    )
    squares = sum(
        math.dist(i, j) / local.get(str(n), width) / b["copper"][layer - 1]
        for n, (i, j, layer) in enumerate(p["lines"])
    )

    def barrel(tool, finished):
        need(tool > finished > 0, "barrel")
        return 4 * h / math.pi / (tool**2 - finished**2)

    for v in p["vias"]:
        need([v["first"], v["last"]] == [1, len(b["copper"])], "unsupported via")
        squares += barrel(v["tool"], v["finished"])
    for obj in b["parts"]:
        package = obj["package"]
        for pin, _, _, _, g in package["sites"]:
            land = package["lands"][g]
            if obj["bind"].get(pin) == name and land.get("pth_um"):
                squares += barrel(*land["pth_um"][:2])
    return squares * 0.01724 * (1 + 0.00393 * (hot - 20))


def edges(d):
    t = d["timing"]
    c = t["contract"]
    k = c["limits"]
    a = c["electrical"]
    b = t["conditions"]
    pn = b["i2c"]["profile"]["mpn"]
    need(pn in PULLS and PULLS[pn] == k["nominal_pullup"], "pull-up")
    need(k["rail_v"] == [3.201, 3.399] and b["ambient_c"] == [0, 75], "model boundary")
    need(k["bus_hz"] == FMAX and k["hse_hz"] == 8000000, "clock")
    need(
        a["pins"] == 2
        and a["assumed_ua"] == 20
        and a["total_pf"] == b["bus_pf"] == 120,
        "load",
    )
    need(
        a["sink"]["assumed_bus_fall_ns"] == 300
        and not a["sink"]["dynamic_fall_bounded"],
        "fall",
    )
    m = one(x for x in d["mux"]["selected"] if x["unit"].startswith("I2C"))
    wires = []
    need(len(b["i2c"]["pullups"]) == 2, "matched pair")
    for key, ref in zip(("SCL", "SDA"), b["i2c"]["pullups"], strict=True):
        net = m["assignments"][key]["net"]
        obj = one(p for p in d["board"]["parts"] if p["id"] == ref)
        need(d["schematic"]["bom"][ref] == obj["mpn"] == pn, "assembly")
        need(
            net in obj["bind"].values() and f"{ref}.2" in d["schematic"]["nets"][net],
            "pull-up net",
        )
        need(
            b["i2c"]["profile"]["catalog_sha256"] in obj["package"]["source"]["ref"],
            "origin",
        )
        ohm = wire(d, net, b["ambient_c"][1])
        equal(ohm, a["limits"]["series_ohm"][len(wires)])
        wires.append(ohm)
    lo, hi = k["rail_v"]
    p = PULLS[pn]
    rmin = p * 0.99 * (1 - 0.0055)
    rmax = p * 1.01 * (1 + 0.0055) + max(wires)
    cap = b["bus_pf"]
    leak = a["assumed_ua"] * 1e-6

    def charge(r, v, i, v0, v1):
        vinf = v - r * i
        need(0 <= v0 < v1 < vinf, "voltage thresholds")
        # Reconstruct dt=C dV/I from 4096 voltage intervals. This calculation
        # is independent of both logarithmic charge implementations.
        delta = (v1 - v0) / 4096
        integral = math.fsum(
            cap * 0.001 * delta / ((v - v0 - (j + 0.5) * delta) / r - i)
            for j in range(4096)
        )
        exact = r * cap * 0.001 * math.log((vinf - v0) / (vinf - v1))
        need(abs(integral - exact) < 1e-5, "RC convergence")
        return exact

    slow = charge(rmax, lo, leak, 0.3 * hi, 0.7 * hi)
    fast = charge(rmin, hi, -leak, 0.3 * lo, 0.7 * lo)
    equal(slow, a["rise_ns"])
    equal(fast, a["limits"]["fast_cross_ns"])
    # Wider threshold interval than that of an individual endpoint.
    shift = charge(rmax, lo, leak, 0.3 * lo, 0.7 * hi)
    sink = (hi - 0.4) / rmin + leak
    start = 0.4 + sink * max(wires)
    # Only if the lumped bus was settled at or below start when released.
    minimum = charge(rmin, hi, -leak, start, 0.3 * lo)
    latest = charge(rmax, lo, leak, 0, 0.7 * hi)
    # Independent pressure. The pull-up return is the reference. Allow separate
    # driver and receiver returns at either end of a symmetric 50 mV interval.
    delta = 0.05
    vmax = lo - leak * rmax
    grounding = dict(
        bound_per_node_v=delta,
        rise_min_ns=charge(rmin, hi, -leak, 0.3 * lo - delta, 0.7 * lo - delta),
        rise_max_ns=charge(rmax, lo, leak, 0.3 * hi + delta, 0.7 * hi + delta),
        onset_min_ns=charge(rmin, hi, -leak, start + delta, 0.3 * lo - delta),
        steady_low_margin_v=0.3 * lo - start - 2 * delta,
        steady_high_margin_v=vmax - 0.7 * hi - delta,
        rise_limit_receiver_shift_v=vmax
        - 0.7 * hi
        - 0.4 * hi / math.expm1(300 / (rmax * cap * 1e-3)),
        scope="Sensitivity only. A grounded passive pull and independently shifted driver/receiver grounds. Quiescent low only, no crosstalk or ringing.",
    )
    return dict(
        shifted_references=grounding,
        wire_ohm=wires,
        pull_ohm=p,
        bus_pf=cap,
        total_leakage_ua=leak * 1e6,
        rise_30_70_ns=[fast, slow],
        rise_margin_ns=300 - slow,
        wide_threshold_ns=shift,
        max_assumed_release_v=start,
        release_to_input_low_threshold_min_ns=minimum,
        release_to_input_high_threshold_sensitivity_ns=latest,
        dc_sink_required_ma=sink * 1000,
        total_fall_model_ns=[0, 300],
        output_fall_limit_ns=250,
        assumed_only=[
            "lumped line, same physical load including fitted pins",
            "no parallel pull-ups, edge accelerator or active pull-up",
            "20uA total absolute leakage during charge, including release through 30%",
            "settled low at release with static 0.4V limit plus wire rise",
            "post-release and fall response unknown outside the model",
        ],
    )


def ccr(d, line):
    con = d["timing"]["contract"]
    tree = con["clock_tree"]
    z = tree["selected"]
    ppm = con["positive_ppm"]
    need(ppm == d["timing"]["bus"]["rated_load_positive_ppm"] > 0, "clock bound")
    need(
        con["electrical"]["feedback"]["min_extra_delay_proved"] is False
        and tree["minimum_guaranteed_extra_delay_ns"] == 0,
        "unproved stretching",
    )
    need([z["high"], z["low"]] in [[1, 2], [9, 16]], "duty")
    p = 8000000 * z["multiplier"] / z["pre"] / z["ahb"] / z["apb1"]
    need(
        p == z["pclk_hz"] and p % 10000000 == 0 and z["trise"] == 1 + p * 300 // 10**9,
        "PCLK1 or TRISE",
    )
    step = 1e9 / p / (1 + ppm * 1e-6)
    high = z["high"] * z["ccr"] * step
    low = z["low"] * z["ccr"] * step
    nominal = p / z["ccr"] / (z["high"] + z["low"])
    fast = 1e9 / (high + low)
    equal(nominal, FMAX)
    equal(fast, z["fast_hz"])
    equal(high - 600 - line["rise_30_70_ns"][1], z["high_margin_ns"])
    equal(low - 1300 - 300, z["low_margin_ns"])
    equal(FMAX - fast, d["signal_check"]["rate_margin_hz"])
    return dict(
        ideal_hz=nominal,
        rated_full_scale_ppm=ppm,
        fast_no_wait_hz=fast,
        rate_margin_hz=FMAX - fast,
        high_ns=high - line["rise_30_70_ns"][1],
        low_ns=low - 300,
        high_margin_ns=z["high_margin_ns"],
        low_margin_ns=z["low_margin_ns"],
        release_to_70_assuming_zero_initial_high_margin_ns=high
        - 600
        - line["release_to_input_high_threshold_sensitivity_ns"],
        min_extra_every_cycle_ns=max(0, T - high - low),
        feedback_credited_ns=0,
        maximum_static_center_hz_if_untrimmed=FMAX / (1 + ppm * 1e-6),
        upper_bound_on_linear_compensator=1 / (1 + ppm * 1e-6),
        max_guaranteed_lower_hz_after_static_compensation=FMAX
        * (1 - ppm * 1e-6)
        / (1 + ppm * 1e-6),
        status="FAIL" if fast > FMAX else "UNKNOWN",
        installed_clock_hz=None,
        measured_hz=None,
        hypothetical_release_reference_only=True,
    )


def loaded_bound(line, ppm):
    """Analyze the stronger center-rate condition without inventing a service floor."""
    fast = line["rise_30_70_ns"][0]
    nominal = line["bus_pf"] * line["pull_ohm"] * 0.001 * math.log(7 / 3)
    need(nominal >= fast, "rise bounds")
    ceiling = 1e9 / (T + nominal - fast)
    counterexamples = []
    # Relax all high/low, sync and data constraints except the count quantum.
    # A witness can demonstrate a conflict, never qualify a configuration.
    tick = 1e9 / 32000000
    for analog in (0.0, 2 * AF[0]):
        minimum = math.ceil((T - fast - analog) * (1 + ppm / 1e6) / tick)
        maximum = math.floor((T - nominal - analog) / tick)
        # Hold the assumed falling time fixed in the continuous bound.
        # For this discrete example allow tf=0 on the fast corner only.
        rows = []
        for n in range(maximum, minimum + 1):
            assumed_fall = T - nominal - analog - n * tick
            fast_period = analog + n * tick / (1 + ppm / 1e6) + fast
            rows.append(
                dict(
                    ticks=n,
                    center_fall_needed_ns=assumed_fall,
                    upper_hz_allowing_zero_fall=1e9 / fast_period,
                    meets_model_upper=fast_period >= T,
                    nonnegative_center_fall=assumed_fall >= 0,
                )
            )
        counterexamples.append(
            dict(
                analog_min_total_ns=analog,
                min_counts_for_upper=minimum,
                max_counts_for_center=maximum,
                rows=rows,
            )
        )
    return dict(
        untrimmed_nominal_rise_ns=nominal,
        fast_rise_ns=fast,
        loaded_center_upper_hz_optimistic=ceiling,
        strict_center_feasible_in_box=ceiling >= FMAX,
        relaxed_counter_examples=counterexamples,
        scope="Conditional AN4235, same clock ratios and fall duration, ideal central pull-up with zero series R and equal rails. Independent fast corner allows the shortest rise, clock and synchronization times. Quantized example separately allows zero fall. No theorem about unrelated receivers or architectures.",
    )


def reconstruction(d, books):
    t = d["timing"]
    c = t["contract"]
    dev, part, mux, caps = books
    chip = d["mux"]["controller"]
    u = one(x for x in d["board"]["parts"] if x["id"] == chip)
    need(u["mpn"] == FAMILY and d["mux"]["mpn"] == FAMILY, "fitted MCU")
    need(
        u["package"]["source"]["ref"]
        == f"catalog:{FAMILY} SHA256 " + dev["files"][FAMILY + ".json"],
        "MCU seal",
    )
    for key, tag in [
        ("device", "f0"),
        ("rcc", "rmf0"),
        ("timing", "an"),
        ("errata", "ef"),
    ]:
        need(t["evidence"][key] == dev["sources"][tag], "source " + key)
    pads = {int(s[0]): s for s in u["package"]["sites"]}
    need(len(pads) == len(u["package"]["sites"]) == 48, "pin numbering")
    for p in part["pins"]:
        i = p["number"]
        need(pads[i][1] == p["name"], "pin name")
        row = (i - 1) // 12
        k = (i - 1) % 12
        xy = [
            [-4250, 2750 - 500 * k],
            [-2750 + 500 * k, -4250],
            [4250, -2750 + 500 * k],
            [2750 - 500 * k, 4250],
        ][row]
        need(pads[i][3] == xy, "pad pitch")
        land = u["package"]["lands"][pads[i][4]]
        need(land["size"] == ([1200, 300] if row % 2 == 0 else [300, 1200]), "F0 land")
    nets = d["schematic"]["nets"]

    def term(p, pin):
        n = p["bind"][str(pin)]
        need(f"{p['id']}.{pin}" in nets[n], "terminal assignment")
        need(d["schematic"]["bom"][p["id"]] == p["mpn"], "BOM")
        return n

    rail = term(u, 24)
    g = d["board"]["ground"]
    need(rail != g, "supply short")
    for n in (1, 9, 36, 48):
        need(term(u, n) == rail, "power domain")
    for n in (8, 23, 35, 47):
        need(term(u, n) == g, "return")
    osc = [term(u, 5), term(u, 6)]
    need(osc[0] != osc[1], "crystal short")
    y = one(o for o in d["board"]["parts"] if o["mpn"] == c["crystal"])
    need(
        y["mpn"] == "ABM7-8.000MHZ-D2Y-T" and [term(y, n) for n in (1, 2)] == osc,
        "rated crystal or terminals",
    )
    need(
        y["package"]["source"]["ref"]
        == "https://abracon.com/parametric/crystals/ABM7-8.000MHZ-D2Y-T",
        "crystal source",
    )
    shunts = []
    for n in osc:
        need(len(nets[n]) == 3, "oscillator fanout")
        cap = one(
            p
            for p in d["board"]["parts"]
            if p["bind"].get("1") == n and p["bind"].get("2") == g
        )
        need(
            term(cap, 1) == n
            and term(cap, 2) == g
            and cap["mpn"] == t["current"]["mpn"],
            "shunt",
        )
        shunts.append(cap["id"])
    need(shunts == t["conditions"]["refs"], "capacitor references")
    need(c["positive_ppm"] == 20 + 30 + 5, "frequency assumptions")
    gmcritical = 4e3 * 100 * (2 * math.pi * 8e6 * (7 + 18) * 1e-12) ** 2
    startup = t["startup_at_rated_load"]
    equal(gmcritical, startup["gmcrit_ma_v"])
    equal(10 / gmcritical, startup["gain_ratio"])
    need(
        startup["mounted_startup"] is None and t["drive"]["corner_uw"] is None,
        "no startup evidence",
    )
    matched = one(x for x in d["mux"]["selected"] if x["unit"].startswith("I2C"))
    i2c = t["conditions"]["i2c"]
    binding = i2c["binding"]
    need(binding["timing_sha256"] == PROFILE_HASH, "bound profile")
    need(
        binding["kernel"] == {"I2C1": "SYSCLK", "I2C2": "PCLK"}[matched["unit"]],
        "I2C kernel",
    )
    p = i2c["profile"]
    need(
        p["pll_x"] == 4 and p["hpre"] == p["pre"] == p["ppre1"] == 1 and "ccr" not in p,
        "clock ratios",
    )
    pins = []
    pullups = []
    for j, key in enumerate(["SCL", "SDA"]):
        a = matched["assignments"][key]
        pins.append(a["pin"])
        n = term(u, a["pad"])
        need(
            n == i2c["nets"][j] == a["net"] and str(a["pad"]) == i2c["pins"][j],
            "I2C pin",
        )
        need(len(nets[n]) == 3, "I2C topology")
        pull = one(
            z
            for z in d["board"]["parts"]
            if z["bind"].get("2") == n and z["bind"].get("1") == rail
        )
        need(
            term(pull, 1) == rail and term(pull, 2) == n and pull["mpn"] == p["mpn"],
            "resistor pair",
        )
        pullups.append(pull["id"])
    need(pullups == i2c["pullups"], "resistor references")
    af = one(
        x
        for x in mux["groups"]["i2c"]
        if x["unit"] == matched["unit"] and x["pins"] == pins
    )
    need(af == binding["mux"], "I2C port alternate")
    return dict(
        mpn=FAMILY,
        controller=chip,
        supply=rail,
        return_net=g,
        oscillator=osc,
        crystal=y["id"],
        caps=shunts,
        pulls=pullups,
        mux=af,
        kernel=binding["kernel"],
        gm_ratio=10 / gmcritical,
    )


def external_scl(result, e):
    """Check an externally clocked port, with no change to the controller record."""
    z = result["best"]
    need(z and not z["analog_filter"], "external SCL digital profile")
    div = z["presc"] + 1
    dnf = z["dnf"]
    rt = e["rise_30_70_ns"]
    fall = max(e["total_fall_model_ns"][1], 300.0)
    low = 1300.0
    high = 600.0
    top = T - high - rt[1] - fall
    # The host provides the waveform. Search the intersection between the
    # allowed LOW intervals of all minimum/maximum rise/fall corner pairs.
    slowest = T
    for r in rt:
        for f in [20 * 3.399 / 5.5, fall]:
            slowest = min(slowest, T - r - f - high)
    equal(top, slowest)
    samples = []
    latest = []
    for cycle in result["tick_ns"]:
        for synchronizer in [2, 3]:
            delay = ((synchronizer + dnf) + z["sdadel"] * div + 1) * cycle
            valid = delay + max(rt[1], fall)
            latest.append(valid)
            samples.append(
                dict(
                    kernel_low=low - cycle * (4 + dnf),
                    kernel_high=high - cycle,
                    apb=4 * T / 3 - cycle,
                    remote_setup_vs_tick=100 - cycle,
                    tx_setup_no_stretch=low - valid - 100,
                    data_delay_hold=delay - fall,
                    data_delay_valid=900 - valid,
                    programmed_setup=(z["scldel"] + 1) * div * cycle
                    - 100
                    - max(rt[1], fall),
                    spike=dnf * cycle - 50,
                )
            )
    m = {k: min(v[k] for v in samples) for k in samples[0]}
    ok = (
        min(m.values()) >= 0
        and min(m[n] for n in ("kernel_low", "kernel_high", "apb")) > 0
        and top >= low
        and 20 <= rt[0] <= rt[1] <= 300
        and fall <= 300
    )
    return dict(
        external_hz=FMAX,
        mode="addressed_7bit",
        nostretch=True,
        period_ns=T,
        fall_ceiling_ns=fall,
        delay_fields_shared=True,
        scl_low_interval_ns=[low, top] if top >= low else None,
        scl_high_at_min_low_ns=T - low - rt[1] - fall,
        cycle_slack_ns=top - low,
        data_ack_valid_latest_ns=max(latest),
        margins_ns=m,
        window_in_model=ok,
        peer_verified=False,
        guaranteed_hz=None,
    )


def match_values(actual, expected):
    if type(expected) in (int, float):
        equal(actual, expected)
    elif isinstance(expected, dict):
        for key, value in expected.items():
            match_values(actual[key], value)
    elif isinstance(expected, list):
        for x, y in zip(actual, expected, strict=True):
            match_values(x, y)
    else:
        need(actual == expected, "external port status")


def counter_results(d, rows, e):
    t = d["timing"]
    c = t["contract"]
    tr = c["clock_tree"]
    need(
        tr["model"] == "synchronized"
        and c["strict_matches"] is None
        and not c["qualification"],
        "unknown timing",
    )
    need(
        t["bus"]["measured_hz"] is None and not t["measured"] and not t["qualified"],
        "measurement",
    )
    a = c["electrical"]["feedback"]
    need(
        a["settled_low_verified"] is False and a["sync_cycles_per_edge"] == [2, 3],
        "passive hypothesis",
    )
    for i in [
        "release_to_input_low_threshold_min_ns",
        "wide_threshold_ns",
        "max_assumed_release_v",
    ]:
        equal(a[i], e[i])
    for ref, guard in [("selected", 0.0), ("absolute_tick_sensitivity", 0.30)]:
        z = tr[ref]
        result = one(
            row
            for row in rows
            if row["kernel_hz"] == 32000000 and row["abs_tick_stress_ns"] == guard
        )
        need(z["feasible_exact"] == result["exact_count"], "exhaustive count")
        need(z["physical_nominal_hz"] is None, "clock evidence")
        need(z["hclk_hz"] == z["pclk_hz"] == 32000000, "clock profile")
        need(
            z["multiplier"] == 4 and z["pre"] == z["ahb"] == z["apb1"] == 1,
            "clock hierarchy",
        )
        equal(z["abs_tick_stress_ns"], guard)
        equal(z["nominal_hz"], FMAX)
        for x, y in zip(z["tick_ns"], result["tick_ns"], strict=True):
            equal(x, y)
        if not result["best"]:
            need(
                min(z["margins_ns"].values()) < 0, "empty domain must report a failure"
            )
            continue
        expected = set(result["best"]["margins_ns"]) - {"high", "low"}
        need(set(z["margins_ns"]) == expected, "counter margin set")
        for k, v in result["best"].items():
            if k == "nominal_min_sync_hz":
                k = "nominal_hz"
            if k == "analog_ns":
                continue
            if isinstance(v, list):
                for x, y in zip(v, z[k], strict=True):
                    equal(x, y)
            elif isinstance(v, dict):
                for x, y in v.items():
                    if x in ("high", "low") and k == "margins_ns":
                        equal(y, z[x + "_ns"][0] - (600 if x == "high" else 1300))
                    else:
                        equal(y, z[k][x])
            elif v is None or isinstance(v, bool):
                need(z[k] is v, "type " + k)
            else:
                equal(z[k], v)
        match_values(z["external_scl"], external_scl(result, e))
        equal(z["fast_hz"], z["upper_hz_if_passive_settled"])
        equal(z["high_margin_ns"], z["margins_ns"]["early_high"])
        equal(z["low_margin_ns"], z["margins_ns"]["early_low"])
    sel = tr["selected"]
    need(
        t["bus"]["ideal_rate_ok"] is (sel["upper_hz_if_slope_zero"] <= FMAX),
        "ideal rate",
    )
    need(t["bus"]["passive_rate_ok"] is (sel["fast_hz"] <= FMAX), "passive rate")
    for term in ["fast_hz", "high_margin_ns", "low_margin_ns", "nominal_hz"]:
        equal(t["bus"][term], sel[term])
    equal(t["bus"]["rise_ns"], e["rise_30_70_ns"][1])
    equal(d["signal_check"]["rate_margin_hz"], FMAX - sel["fast_hz"])
    service = d["signal_check"]["service"]
    need(
        service["finite_edges_reach_target"]
        is sel["reaches_400k_with_finite_edges_in_model"],
        "finite rate",
    )
    equal(service["target_hz"], FMAX)
    equal(service["nominal_counter_hz"], sel["nominal_hz"])
    equal(service["settled_release_high_hz"], sel["fast_hz"])
    equal(service["ideal_edge_high_hz"], sel["upper_hz_if_slope_zero"])
    return sel


def compare_f0(d, rows, e):
    sel = counter_results(d, rows, e)
    verified = fitted_clock(d)
    return dict(
        model="synchronized",
        physical_rate_confirmed=verified is not None
        and verified["m07"]["status"] == "PASS",
        bound_if_settled_hz=sel["fast_hz"],
        minimum_large_signal_gain=verified["m06"]["minimum_large_signal_gain"]
        if verified
        else None,
    )


def scan(mul, dev, ppm, e, guard):
    """Search exact digital periods. Keep the physical pin rate separate."""
    f = 8000000 * mul
    fast = f * (1 + ppm / 1e6)
    slow = f * (1 - ppm / 1e6)
    t0 = 1e9 / f
    tf = 1e9 / fast - guard
    ts = 1e9 / slow + guard
    base = dict(
        multiplier=mul,
        kernel_hz=f,
        clock_interval_hz=[slow, fast],
        abs_tick_stress_ns=guard,
        tick_ns=[tf, ts],
        pre=1,
        hpre=1,
        ppre=1,
    )

    def reject(why):
        return dict(base, blocked=why, exact_count=0, best=None)

    if mul > 1 and (
        fast > dev["pll"]["output_mhz"][1] * 1e6
        or slow < dev["pll"]["output_mhz"][0] * 1e6
    ):
        return reject("PLL output outside limits at a static corner")
    if ts > 100 or slow < dev["min_fast_recv_mhz"] * 1e6:
        return reject("ES0223 2.11.7 remote setup 100ns")
    need(tf > 0 and ts < 4 * T / 3, "kernel timing")
    total = f // FMAX
    need(total * FMAX == f, "integer period")
    n = 0
    best = None
    score = None
    onset = e["release_to_input_low_threshold_min_ns"]
    wide = e["wide_threshold_ns"]
    sync_min, sync_max = dev["digital_sync_ticks"]
    for analog in [False, True]:
        amin, amax = AF if analog else (0.0, 0.0)
        # SCLH+SCLL dwell plus unavoidable digital delay and analog minimum.
        # Keep only modes with an exact nominal zero-edge, minimum-sync period.
        counts = total - round(2 * amin / t0)
        if abs(counts * t0 + 2 * amin - T) > 1e-9:
            continue
        for dn in range(16):
            if dn * tf + amin < 50 or ts * 4 >= 1300 - amax - dn * ts or ts >= 600:
                continue
            h = dn + sync_min
            budget = counts - 2 * h
            for p in range(1, 17):
                if budget <= 0 or budget % p:
                    continue
                halves = budget // p
                # Cover 300ns for both SDA transitions even when tr is smaller.
                for sd in range(16):
                    held = (sd * p + dn + 3) * tf + amin - 300
                    valid = 900 - 300 - amax - (sd * p + dn + 4) * ts
                    if min(held, valid) < 0:
                        continue
                    for sc in range(16):
                        setup = (sc + 1) * p * tf - 300 - 100
                        if setup < 0:
                            continue
                        for x in range(1, halves):
                            y = halves - x
                            if max(x, y) > 256 or y * p < (sc + sd + 1) * p + 1:
                                continue
                            hi, lo = x * p, y * p
                            # Raw dwell inequalities are additional conservative
                            # screens for START, STOP and bus-free duration.
                            high = (hi + h) * tf + amin
                            low = (lo + h) * tf + amin
                            margins = dict(
                                data_hold=held,
                                data_valid=valid,
                                data_setup=setup,
                                raw_high=hi * tf - 600,
                                raw_low=lo * tf - 1300,
                                high=high - 600,
                                low=low - 1300,
                                early_high=high - 600 - wide,
                                early_low=low - 1300 - 300,
                                spike=dn * tf + amin - 50,
                                passive_cycle=counts * tf + 2 * amin + onset - T,
                            )
                            if min(margins.values()) < 0:
                                continue
                            n += 1
                            rank = (
                                min(
                                    v
                                    for k, v in margins.items()
                                    if k not in ("spike", "passive_cycle")
                                ),
                                -amax,
                                -dn,
                                -p,
                                -sc,
                                -sd,
                                -hi,
                            )
                            if score is not None and rank <= score:
                                continue
                            score = rank
                            tedge_min = counts * tf + 2 * amin
                            tedge_max = (
                                counts + 2 * (sync_max - sync_min)
                            ) * ts + 2 * amax
                            rmin, rmax = e["rise_30_70_ns"]
                            fmin, fmax = e["total_fall_model_ns"]
                            period = [tedge_min + rmin + fmin, tedge_max + rmax + fmax]
                            best = dict(
                                nominal_min_sync_hz=1e9 / (counts * t0 + 2 * amin),
                                dnf=dn,
                                analog_filter=analog,
                                analog_ns=[amin, amax],
                                digital_filter_ns=[dn * tf, dn * ts],
                                presc=p - 1,
                                sclh=x - 1,
                                scll=y - 1,
                                sdadel=sd,
                                scldel=sc,
                                margins_ns=margins,
                                sync_excluding_slope_each_ns=[
                                    h * tf + amin,
                                    (dn + sync_max) * ts + amax,
                                ],
                                high_ns=[high, (hi + dn + sync_max) * ts + amax],
                                low_ns=[low, (lo + dn + sync_max) * ts + amax],
                                sdadel_programmed_ns=[sd * p * tf, sd * p * ts],
                                sdadel_effective_ns=[
                                    (sd * p + 1) * tf,
                                    (sd * p + 1) * ts,
                                ],
                                scldel_ns=[(sc + 1) * p * tf, (sc + 1) * p * ts],
                                period_no_edge_ns=[tedge_min, tedge_max],
                                upper_hz_if_slope_zero=1e9 / tedge_min,
                                upper_hz_if_passive_settled=1e9 / (tedge_min + onset),
                                an4235_period_ns=period,
                                an4235_hz=[1e9 / period[1], 1e9 / period[0]],
                                physical_nominal_hz=None,
                                reaches_400k_with_finite_edges_in_model=period[0]
                                <= T
                                <= period[1],
                            )
    if not best:
        return reject(
            "No exact counts under the additional onset and guard assumptions"
        )
    return dict(base, exact_count=n, best=best)


def forward(row, e):
    """Rebuild the full corner box from counter fields, independently of search."""
    z = row["best"]
    if z is None:
        need(row["exact_count"] == 0, "missing witness")
        return
    p = z["presc"] + 1
    high = (z["sclh"] + 1) * p
    low = (z["scll"] + 1) * p
    sd = z["sdadel"] * p
    sc = (z["scldel"] + 1) * p
    dn = z["dnf"]
    need(
        0 <= dn <= 15 and all(0 <= z[k] <= 15 for k in ("sdadel", "scldel", "presc")),
        "field width",
    )
    need(0 <= z["sclh"] <= 255 and 0 <= z["scll"] <= 255, "field width")
    am = AF if z["analog_filter"] else (0, 0)
    need(list(am) == z["analog_ns"], "wrong filter")
    equal((high + low + 2 * (2 + dn)) * 1e9 / row["kernel_hz"] + 2 * am[0], T)
    need(low >= sd + sc + 1, "extra clock stretch")
    rates = []
    for tick in row["tick_ns"]:
        for filt in am:
            delay = dn * tick + filt
            need(
                delay >= 50 and (4 * tick + delay) < 1300 and tick <= 100,
                "filter/receive",
            )
            need(tick * sc >= 400, "setup")
            need(
                (sd + 3) * tick + delay >= 300 and (sd + 4) * tick + delay + 300 <= 900,
                "data window",
            )
            for sync1 in [2, 3]:
                for sync2 in [2, 3]:
                    h = (high + sync2) * tick + delay
                    low_time = (low + sync1) * tick + delay
                    need(
                        h >= 600 + e["wide_threshold_ns"] and low_time >= 1600,
                        "SCL guard",
                    )
                    need(
                        h + low_time + e["release_to_input_low_threshold_min_ns"] >= T,
                        "passive upper",
                    )
                    for rise in e["rise_30_70_ns"]:
                        for fall in e["total_fall_model_ns"]:
                            rates.append(1e9 / (h + low_time + rise + fall))
    equal(min(rates), z["an4235_hz"][0])
    equal(max(rates), z["an4235_hz"][1])
    equal(1e9 / T, z["nominal_min_sync_hz"])


def inspect(d, books):
    proposal = substitution(d, books)
    line = edges(d)
    prior = reconstruction(d, books) if proposal["fitted"] else ccr(d, line)
    dev = books[0]
    rows = [
        scan(m, dev, d["timing"]["contract"]["positive_ppm"], line, guard)
        for guard in (0, 0.30)
        for m in range(1, 7)
    ]
    for row in rows:
        forward(row, line)
    if proposal["fitted"]:
        prior.update(compare_f0(d, rows, line))
    return dict(
        original=prior,
        external_scl=[
            dict(stress=x["abs_tick_stress_ns"], **external_scl(x, line))
            for x in rows
            if x["kernel_hz"] == 32_000_000 and x["best"]
        ],
        external_scl_record_present="external_scl"
        in d["timing"]["contract"]["clock_tree"]["selected"],
        bus=line,
        center_constraint=loaded_bound(line, d["timing"]["contract"]["positive_ppm"]),
        substitution=proposal,
        clock_options=rows,
        physical_service_hz=(
            d["signal_check"]["service"]["guaranteed_hz"]
            if prior.get("physical_rate_confirmed")
            else None
        ),
        hardware="UNKNOWN",
        scope=[
            "F103 fixed ratio checked at rated CL; measured load and clock unavailable.",
            "F0 timing analysis. SYSCLK=PCLK=I2CCLK from HSE or HSE PLL. Only one tree is fitted.",
            "Ideal nominal means zero transition times, minimum hardware sync and filter latency.",
            "AN4235 pin rate includes finite 30 to 70 percent transitions with no other stretching.",
            "Passive bound needs settled low, input low threshold and a single lumped passive bus.",
            "0.30 ns absolute error per tick is a stress assumption, not a bound from cycle-to-cycle jitter.",
            "SCL early guard subtracts full threshold traversal. This is an additional design screen.",
            "Does not validate operating current, thermal, assembly or actual clock performance.",
            "External SCL assumes a separate 400 kHz source, valid pin waveform, no stretch, awake 7-bit operation and ready data. Neither peer nor throughput is proved.",
            "No minimum throughput is invented; lower physical rates do not prove 400 kHz service.",
        ],
        measured=False,
        qualified=False,
    )


def mutations(d, books, answer):
    rejected = {}

    def attempt(label, fn):
        try:
            fn()
        except (ValueError, KeyError) as exc:
            rejected[label] = str(exc)
        else:
            raise AssertionError(label)

    for label, patch in {
        "pin_conflict": lambda x, a: a[1]["pins"][20].update(name="PB11"),
        "boot": lambda x, a: a[3].update(boot=["BOOT0", "PB2"]),
        "supply": lambda x, a: a[0]["supply_pins"].update(VDDIO2=[48]),
        "missing_domain": lambda x, a: a[0]["io_domain"]["VDDIO2"].remove(34),
        "jitter": lambda x, a: a[0]["pll"].update(absolute_period_error_max_ps=300),
        "sync": lambda x, a: a[0].update(digital_sync_ticks=[3, 3]),
        "derate": lambda x, a: x["timing"]["contract"]["limits"].update(bus_hz=395000),
        "cap": lambda x, a: x["timing"]["conditions"].update(bus_pf=100),
        "fall": lambda x, a: x["timing"]["contract"]["electrical"]["sink"].update(
            dynamic_fall_bounded=True
        ),
        "slope": lambda x, a: x["timing"]["contract"]["electrical"]["feedback"].update(
            min_extra_delay_proved=True, settled_low_verified=True
        ),
        "clipped": lambda x, a: x["signal_check"].update(rate_margin_hz=0),
        "counter": lambda x, a: x["timing"]["contract"]["clock_tree"][
            "selected"
        ].update(ccr=100, sclh=0),
    }.items():
        bad = deepcopy(d)
        lib = deepcopy(books)
        patch(bad, lib)
        attempt(label, lambda: inspect(bad, lib))
    if answer["substitution"]["fitted"]:
        bad = deepcopy(d)
        one(m for m in bad["mux"]["selected"] if m["unit"].startswith("I2C"))[
            "firmware"
        ] = "AF99"
        attempt("altered_mux", lambda: inspect(bad, books))
        if "fitted_proof" in d["timing"]["contract"]:
            from clock_fitted_055 import mutations as fitted_mutations

            rejected.update(fitted_mutations(d))
        if answer["external_scl_record_present"]:
            bad = deepcopy(d)
            bad["timing"]["contract"]["clock_tree"]["selected"]["external_scl"][
                "guaranteed_hz"
            ] = FMAX
            attempt("external_promoted", lambda: inspect(bad, books))
        for label, patch in {
            "missing_external": lambda x: x["contract"]["clock_tree"]["selected"].pop(
                "external_scl"
            ),
            "nominal_vs_ideal": lambda x: x["bus"].update(ideal_rate_ok=True),
            "wrong_hse": lambda x: x["conditions"].update(refs=["absent", "pair"]),
            "wrong_pull": lambda x: x["conditions"]["i2c"].update(
                pullups=["absent", "pair"]
            ),
            "analog_delay": lambda x: x["contract"]["clock_tree"]["selected"].update(
                analog_filter=True
            ),
            "loaded_claim": lambda x: x["contract"]["clock_tree"]["selected"].update(
                physical_nominal_hz=FMAX
            ),
            "changed_profile": lambda x: x["conditions"]["i2c"]["binding"].update(
                timing_sha256="0" * 64
            ),
        }.items():
            bad = deepcopy(d)
            patch(bad["timing"])
            attempt(label, lambda: inspect(bad, books))
    witness = next((x for x in answer["clock_options"] if x["best"] is not None), None)
    if witness is None:
        return rejected
    for key, val in {
        "dnf": 0,
        "scll": 0,
        "sdadel": 15,
        "scldel": 0,
        "presc": 16,
        "sclh": 0,
        "an4235_hz": [FMAX, FMAX],
    }.items():
        bad = deepcopy(witness)
        bad["best"][key] = val
        attempt("timing_" + key, lambda: forward(bad, answer["bus"]))
    return rejected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    p.add_argument("--vendor", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    books = catalogs(a.library, a.vendor)
    d, proof = packet(a.package)
    ans = inspect(d, books)
    ans.update(
        inputs=proof,
        vendor_local_hashes_checked=a.vendor is not None,
        sources=books[0]["sources"],
        profile=PROFILE_HASH,
        source_refs={
            k: d["timing"]["evidence"][k] for k in ["device", "rcc", "i2c", "pullup"]
        },
    )
    if a.mutate:
        ans["rejected"] = mutations(d, books, ans)
    a.out.parent.mkdir(exist_ok=True, parents=True)
    with a.out.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(ans, stream, allow_nan=False, indent=2)
        stream.write("\n")
    print(
        ans["inputs"]["revision"],
        len(ans.get("rejected", {})),
        [x["exact_count"] for x in ans["clock_options"]],
    )


if __name__ == "__main__":
    main()
