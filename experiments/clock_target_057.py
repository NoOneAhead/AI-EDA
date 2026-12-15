"""Receiver-side capability of the fitted F0 under fully declared external Fast-mode stimulus."""

import argparse
from copy import deepcopy
import json
from fractions import Fraction as F
from math import log, isclose
from pathlib import Path
from clock_replay_057 import current_inputs, canonical, same, methods
from clock_feedback_053 import need, read, sha
from clock_service_056 import audit
from clock_topology_057 import SOURCES


def f(n):
    need(type(n) in (int, float), "finite scalar")
    return F(str(n))


def as_float(row):
    return {k: float(v) for k, v in row.items()}


def port_limits(conditions, lines, cap):
    a, b = map(float, conditions["rail_v"])
    micro = 1e-6 * conditions["total_leakage_ua"]
    v = conditions["vol_v"]
    need(0 < a <= b and 0 <= v < 0.3 * a and micro > 0, "test-driver domain")
    rows = {}
    for s in lines:
        lo, hi = s["resistance_bounds_ohm"]
        wire = s["wire_ohm"]
        top = hi + wire
        lower, upper = a - micro * top, b + micro * lo
        need(lo > 0 and wire >= 0 and lower > 0.7 * b, "rail domain")

        def delay(r, final, start, end):
            return 1e-3 * cap * r * log((final - start) / (final - end))

        io = (b - v) / lo + micro
        rows[s["signal"]] = dict(
            terminal=s["host"],
            pin=s["pin"],
            contact=s["header"],
            route=s["route_sha256"],
            rise_max_ns=delay(top, lower, 0.3 * b, 0.7 * b),
            cross_endpoint_ns=delay(top, lower, 0.3 * a, 0.7 * b),
            rise_min_ns=delay(lo, upper, 0.3 * a, 0.7 * a),
            zero_release_to_70_ns=delay(top, lower, 0, 0.7 * b),
            dc_sink_required_ma=1000 * io,
            high_margin_v=lower - 0.7 * b,
            low_margin_v=0.3 * a - v - wire * io,
            low_noise_reserve_v=0.2 * a - v - wire * io,
            high_noise_reserve_v=lower - 0.9 * b,
            compliance_sink_margin_ma=conditions["peer_iol_ma_at_vol"] - 1000 * io,
        )
    need(set(rows) == {"SDA", "SCL"} and len(lines) == 2, "port count")
    return rows


def calculate(x, t):
    k = x["counters"]
    cond = x["assumptions"]
    stim = x["scopes"]["original"]
    target = f(stim["bus_hz"])
    pf = stim["total_pf"]
    period = F(10**9) / target
    need(
        target == 400000 and pf == 120 and stim["rise_limit_ns"] == 300,
        "outside reviewed stimulus",
    )
    need(
        x["binding"]["clock_kernel"] == "PCLK"
        and x["binding"]["af"] == dict(config="AF1", unit="I2C2", pins=["PB10", "PB11"])
        and not k["analog_filter"]
        and 1 <= k["dnf"] <= 15,
        "outside selected kernel",
    )
    need(k["pclk_hz"] == x["model"]["kernel_hz"] == k["hclk_hz"], "clock tree")
    need(
        t["bits"] == 7
        and t["one_controller"]
        and t["target_only"]
        and t["no_stretch"]
        and t["matched_address"]
        and t["steady_state"]
        and not t["stop_mode"]
        and not t["byte_control"]
        and not t["reload"],
        "mode or errata",
    )
    need(
        t["rx_empty"] and t["tx_ready"] and t["clear_stop"] and t["single_byte"],
        "buffer contract",
    )
    tick_lo, tick_hi = map(f, t["tick_ns"])
    need(0 < tick_lo <= tick_hi, "clock interval")
    pins = port_limits(cond, x["binding"]["lines"], pf)
    min_edge = F(20) + F(1, 10) * f(pf)
    # ST AN4235 table 2 (Rev.03 Fm). Common ceiling also satisfies the later table.
    tf0, tf1 = map(f, t["scl_fall_ns"])
    out0, tfout = map(f, t["target_output_fall_ns"])
    need(
        min_edge <= tf0 <= tf1 <= 300 and min_edge <= out0 <= tfout <= 250,
        "fall boundary",
    )
    need(
        t["host_setup_min_ns"] >= 100
        and t["host_data_valid_max_ns"] <= 900
        and t["host_ack_valid_max_ns"] <= 900,
        "transmitter timing",
    )
    need(
        t["hold_start_ns"] >= 600
        and t["setup_restart_ns"] >= 600
        and t["setup_stop_ns"] >= 600
        and t["free_ns"] >= 1300,
        "bus framing",
    )
    need(
        stim["bus_hz"] == t["scl_hz"] and stim["total_pf"] == t["pf_each"],
        "wrong clock or total capacitance",
    )
    need(
        all(
            v["rise_min_ns"] >= min_edge
            and v["rise_max_ns"] <= 300
            and min(
                v["high_margin_v"],
                v["low_margin_v"],
                v["low_noise_reserve_v"],
                v["high_noise_reserve_v"],
                v["compliance_sink_margin_ma"],
            )
            >= 0
            for v in pins.values()
        ),
        "electrical limits",
    )
    low = f(t["input_low_ns"])
    slow_rise = f(pins["SCL"]["cross_endpoint_ns"])
    high = period - low - slow_rise - tf1
    need(low >= 1300 and high >= 600, "invalid duty even at exact 400 kHz")
    ts, th = f(t["host_setup_min_ns"]), f(t["host_hold_min_ns"])
    need(
        th >= 0
        and t["host_data_valid_max_ns"] >= 0
        and t["host_ack_valid_max_ns"] >= 0,
        "hold or valid",
    )
    p = k["presc"] + 1
    d = k["dnf"]
    a = d + 3 + p * k["sdadel"]
    b = a + 1
    count = p * (k["scldel"] + 1)
    edge = f(pins["SDA"]["cross_endpoint_ns"])
    fall_bus = F(300)
    # In ordinary Fast-mode the bus may fall in up to 300 ns. Do not transfer
    # this bound to the MCU output pin, whose own output limit is 250 ns.
    early = a * tick_lo
    valid = b * tick_hi + max(edge, fall_bus)
    footnote = b * tick_hi + 260 + max(edge, tfout)
    margins = dict(
        kernel_high=600 - tick_hi,
        kernel_low=1300 - (4 + d) * tick_hi,
        apb=4 * period / 3 - tick_hi,
        input_setup_erratum=ts - tick_hi,
        spike=d * tick_lo - 50,
        hold=early - tf1,
        programmed_setup=count * tick_lo - 400,
        data_and_ack_valid=900 - valid,
        setup_no_stretch=1300 - valid - 100,
        host_valid_vs_setup=1300
        - max(t["host_data_valid_max_ns"], t["host_ack_valid_max_ns"])
        - ts,
        p639_extra_rise=900 - b * tick_hi - 260 - edge,
        data_if_released_at_zero=900
        - b * tick_hi
        - f(pins["SDA"]["zero_release_to_70_ns"]),
        extra_guard_for_output_transition=900 - footnote,
    )
    need(
        all(value >= 0 for value in margins.values())
        and min(margins[key] for key in ("kernel_high", "kernel_low", "apb")) > 0,
        "timing margin",
    )
    earliest = max(F(50, d), tf1 / a, F(400, count))
    primary_limit = min(
        F(600), F(1300, 4 + d), 4 * period / 3, ts, (900 - max(edge, fall_bus)) / b
    )
    latest = min(
        primary_limit,
        (900 - f(pins["SDA"]["zero_release_to_70_ns"])) / b,
        (900 - 260 - max(edge, tfout)) / b,
    )
    need(earliest <= tick_lo <= tick_hi <= latest, "outside tick window")
    # One supported byte in either direction. More bytes need actual buffer service.
    phases = dict(
        write=[
            "host_address_and_write",
            "target_ACK",
            "host_data",
            "target_ACK",
            "host_STOP",
        ],
        read=[
            "host_address_and_read",
            "target_ACK",
            "target_data",
            "host_NACK",
            "host_STOP",
        ],
    )
    return dict(
        pins=pins,
        minimum_edge_ns=float(min_edge),
        scl_pin_dwell_ns=dict(
            low=float(low), minimum_high=float(high), period=float(period)
        ),
        margins_ns=as_float(margins),
        primary_tick_window_ns=[float(earliest), float(primary_limit)],
        tick_window_ns=[float(earliest), float(latest)],
        input_low_window_ns=[1300, float(period - 600 - tf1 - slow_rise)],
        uniform_absolute_error_room_ns=float(min(tick_lo - earliest, latest - tick_hi)),
        latest_data_or_ack_ns=float(valid),
        extra_output_pressure_ns=float(footnote),
        zero_release_panel_ns=float(b * tick_hi) + pins["SDA"]["zero_release_to_70_ns"],
        phases=phases,
        scl_pulses_per_isolated_case=18,
        intervals_satisfy_constraints=True,
    )


def coexist(source):
    """Bind simultaneous resources to fitted device, selected roles and header pads."""
    mux = source["mux"]
    mpn = mux["mpn"]
    need(mpn == "STM32F072C8T6", "other controller")
    profile = mux["controller_profile"]

    def card(folder, digest):
        p = Path("library", folder, mpn + ".json")
        need(sha(p) == digest, "resource card " + folder)
        return read(p)

    funcs = card("options/mux", mux["sha256"])
    device = card("options/devices", profile["device_sha256"])
    caps = card("mux_caps", profile["capability_sha256"])
    need(
        device["mpn"] == caps["id"] == funcs["id"] == mpn
        and caps["i2c_max_hz"] >= 400000,
        "resource mismatch",
    )
    raw = source["board"]["parts"]
    parts = {p["id"]: p for p in raw}
    host = parts[mux["controller"]]
    need(len(raw) == len(parts) and host["mpn"] == mpn, "part identity")
    pins = {str(p["number"]): p["name"] for p in device["pins"]}
    sites = {p[0]: p[1] for p in host["package"]["sites"]}
    need(
        len(sites) == len(pins) == len(device["pins"]) == len(host["package"]["sites"])
        and pins == sites,
        "pad map",
    )
    nets = {pins[pad]: net for pad, net in host["bind"].items()}
    need(
        len(nets) == len(host["bind"])
        and nets["NRST"] == "NRST"
        and all(nets[key] == key for key in caps["boot"]),
        "boot/reset pins",
    )
    need([nets[k] for k in funcs["clock"]] == ["OSCIN", "OSCOUT"], "HSE pins")
    (status,) = [pin for pin, net in nets.items() if net == "STATUS_N"]
    need([status] in [g["pins"] for g in funcs["groups"]["gpio"]], "indicator pin")
    occupied = {status, "NRST", *caps["boot"], *funcs["clock"]}
    order = {"debug": ("SWDIO", "SWCLK"), "uart": ("TX", "RX"), "i2c": ("SCL", "SDA")}
    units = {}
    signals = set()
    families = []
    for row in mux["selected"]:
        unit = row["unit"]
        entries = row["assignments"]
        family = row["interface"].rstrip("0123456789")
        need(
            family in order
            and set(entries) == set(order[family])
            and unit not in units,
            "unavailable peripheral",
        )
        names = [entries[k]["pin"] for k in order[family]]
        proposal = dict(unit=unit, pins=names, config=row["firmware"])
        need(proposal in funcs["groups"][family], "not supported by mux")
        units[unit] = proposal
        families.append(family)
        h = parts[row["header"]]
        need(h["id"] != host["id"] and "GND" in h["bind"].values(), "header ground")
        for entry in entries.values():
            pin, net = entry["pin"], entry["net"]
            need(
                pin not in occupied
                and net not in signals
                and pins[str(entry["pad"])] == pin
                and nets[pin] == net == h["bind"][str(entry["header_pin"])],
                "pin reuse or bad header",
            )
            if family == "i2c":
                need(entry["role"] == "open_drain", "I2C output mode")
            occupied.add(pin)
            signals.add(net)
    need(
        sorted(families) == ["debug", "i2c", "uart", "uart"], "simultaneous interfaces"
    )
    return dict(
        resources=units,
        clock=funcs["clock"],
        indicator=status,
        reset="NRST",
        boot=caps["boot"],
        mux_sha256=mux["sha256"],
        device_sha256=profile["device_sha256"],
        caps_sha256=profile["capability_sha256"],
    )


def mutation_tests(source):
    failures = []
    selection = source["mux"]["selected"]
    (i2c,) = [row for row in selection if row["unit"].startswith("I2C")]
    uart, other = [row for row in selection if row["unit"].startswith("USART")]
    for key, row, changes in (
        ("second UART not present", other, dict(unit=uart["unit"])),
        ("incorrect alternate function", i2c, dict(firmware="AF0")),
        ("wrong header", i2c, dict(header=uart["header"])),
        ("not open-drain", i2c["assignments"]["SDA"], dict(role="output")),
    ):
        previous = row.copy()
        try:
            row.update(changes)
            coexist(source)
        except ValueError:
            failures.append(key)
        finally:
            row.update(previous)
        need(key in failures, key + " was accepted")
    return failures


def stimulus(x):
    stim = x["scopes"]["original"]
    pf = stim["total_pf"]
    pins = port_limits(x["assumptions"], x["binding"]["lines"], pf)
    low = (
        1300 + 1e9 / stim["bus_hz"] - 600 - 300 - pins["SCL"]["cross_endpoint_ns"]
    ) / 2
    return dict(
        bits=7,
        matched_address=True,
        one_controller=True,
        target_only=True,
        no_stretch=True,
        steady_state=True,
        stop_mode=False,
        byte_control=False,
        reload=False,
        rx_empty=True,
        tx_ready=True,
        clear_stop=True,
        single_byte=True,
        tick_ns=[x["model"]["fast_tick_ns"], x["model"]["slow_tick_ns"]],
        scl_fall_ns=[20 + 0.1 * pf, 300],
        target_output_fall_ns=[20 + 0.1 * pf, 250],
        host_setup_min_ns=100,
        host_hold_min_ns=0,
        host_data_valid_max_ns=900,
        host_ack_valid_max_ns=900,
        hold_start_ns=600,
        setup_restart_ns=600,
        setup_stop_ns=600,
        free_ns=1300,
        scl_hz=stim["bus_hz"],
        pf_each=pf,
        input_low_ns=low,
    )


def injection(x, stim, expected):
    cases = {
        "low_too_short": dict(input_low_ns=1299),
        "high_too_short_at_slowest_edges": dict(input_low_ns=1380),
        "different_cap": dict(pf_each=119),
        "different_clock": dict(scl_hz=399999),
        "ten_bit": dict(bits=10),
        "master": dict(target_only=False),
        "not_addressed": dict(matched_address=False),
        "stretched": dict(no_stretch=False),
        "stop_mode": dict(stop_mode=True),
        "sbc": dict(byte_control=True),
        "reload": dict(reload=True),
        "old_stop": dict(clear_stop=False),
        "tx_empty": dict(tx_ready=False),
        "rx_full": dict(rx_empty=False),
        "multi_byte": dict(single_byte=False),
        "competing_controllers": dict(one_controller=False),
        "late_host_data": dict(host_data_valid_max_ns=901),
        "short_host_setup": dict(host_setup_min_ns=99),
        "negative_hold": dict(host_hold_min_ns=-1),
        "short_start": dict(hold_start_ns=599),
        "short_stop": dict(setup_stop_ns=599),
        "out_of_spec_fall": dict(scl_fall_ns=[32, 301]),
        "out_of_spec_pin": dict(target_output_fall_ns=[32, 251]),
        "short_tick": dict(tick_ns=[28.57, 31.26]),
        "outside_extra_guard": dict(tick_ns=[31.24, 32.501]),
    }
    changes = {
        "wrong_function": ("binding", "af", {}),
        "weak_peer": ("assumptions", "peer_iol_ma_at_vol", 1),
        "extra_leakage": ("assumptions", "total_leakage_ua", 400),
        "unsafe_hold": ("counters", "sdadel", 0),
        "unsafe_setup": ("counters", "scldel", 1),
        "filter_changed": ("counters", "analog_filter", True),
    }
    rejected = {}
    for name in (*cases, *changes):
        mutant = deepcopy(x)
        if name in changes:
            field, key, value = changes[name]
            mutant[field][key] = value
        try:
            calculate(mutant, {**stim, **cases.get(name, {})})
        except ValueError as exc:
            rejected[name] = str(exc)
        else:
            raise ValueError("negative accepted: " + name)
    counts = deepcopy(x)
    counts["counters"].update(sclh=1, scll=1)
    same(calculate(counts, stim), expected, "controller timing used for target")
    return dict(rejected=rejected, controller_counter_independence=True)


def crosscheck(native, result, model):
    need(
        native["mode"] == "addressed_7bit"
        and native["delay_fields_shared"] is True
        and native["nostretch"] is True
        and native["window_in_model"] is True
        and native["external_hz"] == 400000
        and native["period_ns"] == 2500
        and native["peer_verified"] is False
        and native["guaranteed_hz"] is None,
        "external scope",
    )

    def close(u, v):
        need(
            isclose(u, v, rel_tol=1e-12, abs_tol=1e-8), "native mismatch " + str((u, v))
        )

    close(min(v["rise_min_ns"] for v in result["pins"].values()), model["edge_ns"][0])
    close(max(v["rise_max_ns"] for v in result["pins"].values()), model["edge_ns"][1])
    close(result["latest_data_or_ack_ns"], native["data_ack_valid_latest_ns"])
    names = dict(
        apb="apb",
        data_delay_hold="hold",
        data_delay_valid="data_and_ack_valid",
        kernel_high="kernel_high",
        kernel_low="kernel_low",
        programmed_setup="programmed_setup",
        remote_setup_vs_tick="input_setup_erratum",
        spike="spike",
        tx_setup_no_stretch="setup_no_stretch",
    )
    need(set(names) == set(native["margins_ns"]), "native schema")
    for key, other in names.items():
        close(native["margins_ns"][key], result["margins_ns"][other])
    return sorted(names)


def run(package, expected_receipt=None):
    basis = current_inputs(package, expected_receipt)
    x = audit(package)
    same(x["identity"], basis["identity"], "receipt changed")
    model = x["model"]
    stim = stimulus(x)
    result = calculate(x, stim)
    source = read(package / "source.json")
    resources = coexist(source)
    same(
        resources["resources"][x["binding"]["af"]["unit"]],
        x["binding"]["af"],
        "selected I2C mismatch",
    )
    native = source["timing"]["contract"]["clock_tree"]["selected"]["external_scl"]
    checks = crosscheck(native, result, model)
    card = Path("library/timing/STM32F072C8T6.json")
    refs = read(card)["sources"]
    docs = dict(refs)
    docs["UM10204"] = dict(zip(("url", "locator", "sha256"), SOURCES["UM10204.pdf"]))
    docs["UM10204"]["locator"] = "Rev 7.0 tables 10 and 11, figure 38 pp43-45"
    docs["rmf0"]["locator"] += "; pp645-652"
    docs["ef"]["locator"] += "; §§2.11.1-6"
    return dict(
        schema="ai-eda.clock-target.057",
        identity=x["identity"],
        receipt_pinned=basis["receipt_pinned"],
        assembly_sha256=basis["assembly_sha256"],
        execution_sha256=basis["execution_sha256"],
        methods={
            **methods(),
            Path(__file__).name: sha(Path(__file__)),
            card.name: sha(card),
        },
        sources=docs,
        stimulus=stim,
        configuration=x["counters"],
        ppm_pressure=model["ppm"],
        af=x["binding"]["af"],
        board_conditions={
            key: value
            for key, value in x["assumptions"].items()
            if key not in ("scope", "tick_pressure_ns")
        },
        conditional_window=result,
        matched_native_fields=checks,
        coexistence=resources,
        resource_rejections=mutation_tests(source),
        challenges=injection(x, stim, result),
        exclusions=[
            "Assumes valid external Fast-mode drive, common ground, stated voltage and leakage, one lumped load per line.",
            "Threshold dwell, bus framing, address, readiness and service are conditions, not fitted peers or executed transactions.",
            "No sustained throughput or arbitrary transaction sequences. ES0223 section 2.11.11 can silently output 0xff under underrun.",
            "The rated ppm screen does not bound the actual mounted crystal or instantaneous kernel period.",
            "Active-controller service and all historical tests stay separate.",
        ],
        retained=dict(
            M06=x["m06_status"],
            M07=x["m07"],
            unverified=x["unverified"],
            failures=x["failures"],
            violations=x["violations"],
        ),
        peer_verified=False,
        guaranteed_hz=None,
        credit_to_controller=False,
        board_credit=False,
        measured=False,
        production=False,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", required=True, type=Path)
    ap.add_argument("--expect-receipt")
    outputs = ap.add_mutually_exclusive_group(required=True)
    outputs.add_argument("--out", type=Path)
    outputs.add_argument("--verify", type=Path)
    args = ap.parse_args()
    report = run(args.package, args.expect_receipt)
    if args.out:
        with args.out.open("xb") as fh:
            fh.write(canonical(report) + b"\n")
    else:
        same(read(args.verify), report, "target report mismatch")
    w = report["conditional_window"]
    print(
        json.dumps(
            dict(
                revision=report["identity"]["revision"],
                conditional_window=w["intervals_satisfy_constraints"],
                tick_ns=w["tick_window_ns"],
                rejected=len(report["challenges"]["rejected"])
                + len(report["resource_rejections"]),
                retained=report["retained"],
                board_credit=report["board_credit"],
            ),
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
