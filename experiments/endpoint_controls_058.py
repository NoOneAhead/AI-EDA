"""Negative and positive controls only. No synthetic row is an approved source."""

from copy import deepcopy
from endpoint_rules_058 import need, band
import mcu_io_058 as review


def synthetic(binding):
    # Every number below is an artificial witness for *rule reachability*.
    table = {}

    def add(prefix, **items):
        for key, x in items.items():
            row = x if isinstance(x, list) else [x, x, 0]
            table[prefix + "/" + key] = dict(source="fixture", interval=row)

    for key in ("NRST", "BOOT0"):
        add(
            key,
            ambient_c=[0, 55, 0],
            rh_pct=[40, 55, 0],
            surface_above_frost_or_dew_k=1,
            reference_v=[-0.01, 0.01, 0],
            open_gap_v=3.2,
            supply_v=3.3,
            closed_steady_ma=2,
            closed_path_ohm=0.1,
            contact_leakage_abs_ua=0.1,
            modeled_leakage_limit_ua=0.2,
            settle_us=10,
            dwell_us=6000,
            valid_window_us=20,
            inrush_ma=5,
            pulse_rating_ma=10,
            inrush_uj=1,
            pulse_rating_uj=2,
            activation_cycles=100,
            dynamic_rated_cycles=200,
            low_at_pin_v=0.2,
            high_at_pin_v=3,
            including_edges_v=[0.1, 3.3, 0],
        )
    add(
        "NRST",
        effective_cap_nf=95,
        modeled_load_nf=[85, 105, 0],
        reset_after_supply_ready_us=25,
        debugger_release_margin_v=0.1,
        external_sink_capacity_margin_ma=2,
        internal_pull_envelope_margin_ua=3,
    )
    add(
        "BOOT0",
        main_stable_start_us=-1,
        alternate_stable_start_us=-1,
        fourth_sysclk_us=[0.1, 0.2, 0],
        main_stable_end_us=1,
        alternate_stable_end_us=1,
    )
    for unit, signals in binding["ports"].items():
        for k, p in signals.items():
            for direction in p["directions"]:
                name = unit + "." + k + "." + direction
                add(
                    name,
                    reference_v=[-0.01, 0.01, 0],
                    load_pf=10,
                    allowed_pf=20,
                    current_ma=2,
                    receiver_leakage_abs_ma=0.15,
                    opposing_bias_ma=0.1,
                    sink_rating_ma=4,
                    source_rating_ma=4,
                    low_at_driver_v=0.2,
                    high_at_driver_v=3.2,
                    low_path_delta_v=[-0.01, 0.01, 0],
                    high_path_delta_v=[-0.01, 0.01, 0],
                    low_at_receiver_v=[0.17, 0.23, 0],
                    high_at_receiver_v=[3.17, 3.23, 0],
                    including_edges_v=[0, 3.3, 0],
                    receiver_floor_v=-0.3,
                    receiver_ceiling_v=3.5,
                    setup_margin_ns=1,
                    hold_margin_ns=1,
                    startup_backdrive_margin_ua=1,
                )
                if direction == "out":
                    add(name, vil_v=0.8, vih_v=2.4)
        add(unit, peer_supply_v=3.3, min_supply_v=3, max_supply_v=3.6)
        if unit == "SWD":
            add(
                unit,
                clock_hz=100000,
                max_clock_hz=1000000,
                turnaround_margin_ns=10,
                reset_bias_margin_ua=1,
            )
        else:
            add(
                unit,
                host_baud=[115000, 115200, 0],
                pclk_hz=[31980000, 32020000, 0],
                brr=278,
                peer_baud=[115200, 115400, 0],
                host_tolerance_ppm=30000,
                peer_tolerance_ppm=20000,
                line_error_ppm=100,
                idle_glitch_noise_margin_v=0.1,
                stop_bit_completion_margin_ns=1,
            )
    add(
        "board",
        simultaneous_source_margin_ma=1,
        simultaneous_sink_margin_ma=1,
        vddio2_source_margin_ma=1,
        power_sequence_margin_v=0.1,
        reset_sequence_margin_ns=1,
        io_ground_coverage_mv=1,
    )
    test_source = dict(
        kind="validated_interval_model",
        url="https://example.invalid/fixture-only",
        sha256="a1" * 32,
        locator="synthetic test not accepted by the authority registry",
    )
    return dict(
        binding=deepcopy(binding),
        scope="installed_simultaneous_pvt_including_reset_and_edges",
        sources=dict(fixture=test_source),
        peers={
            u: dict(
                source="fixture",
                mpn="synthetic-" + u,
                mode="swd" if u == "SWD" else "pclk_8n1_over16_majority_no_wakeup",
            )
            for u in binding["ports"]
        },
        boot="main_and_either_nonflash",
        bands=table,
    )


def run(package, receipt):
    book, binding, trace = review.context(package, receipt)
    fake = synthetic(binding)
    checks = {}

    def check(label, value):
        need(label not in checks and value is True, "control " + label)
        checks[label] = True

    def rejected(label, fn, *args):
        try:
            fn(*args)
        except ValueError:
            check(label, True)
        else:
            check(label, False)

    def decide(row, used=trace):
        return review.decide(binding, [row], used)

    rejected("self_appointment", review.catalog, dict(book, reviewed=[fake]))
    rejected("bad_receipt", review.audit, package, "a" * 64)
    bad = deepcopy(book)
    bad["sources"][review.SW]["sha256"] = "2" * 64
    rejected("bad_catalogue", review.catalog, bad)
    check("synthetic_reachable", decide(fake)["status"] == "PASS")
    check(
        "real_without_reviews", review.decide(binding, [], trace)["status"] == "UNKNOWN"
    )
    check(
        "empty_preserves_static_fail",
        review.decide(binding, [], {"contact": {"margin": -1}})["status"] == "FAIL",
    )
    rejected("duplicate", review.reviewed, [fake, fake], binding)
    for key in ("routes_sha256", "revision", "receipt_sha256", "request_sha256"):
        bad = deepcopy(fake)
        bad["binding"]["identity"][key] = "0" * 64
        check("foreign_" + key, decide(bad)["status"] == "UNKNOWN")
    for label, change in (
        ("self_status", lambda r: r.update(status="PASS")),
        ("self_qualified", lambda r: r.update(qualified=True)),
        ("scope", lambda r: r.update(scope="rated_only")),
        ("bad_kind", lambda r: r["sources"]["fixture"].update(kind="typical")),
        (
            "wrong_citation",
            lambda r: r["bands"]["NRST/ambient_c"].update(source="other"),
        ),
        ("no_peer", lambda r: r["peers"].pop("USART2")),
        ("boot", lambda r: r.update(boot="assume")),
        ("self_peer", lambda r: r["peers"]["SWD"].update(peer_validated=True)),
    ):
        x = deepcopy(fake)
        change(x)
        rejected(label, decide, x)
    for k, test in enumerate(
        (
            [True, 1, 0],
            [2, 1, 0],
            [1, 2, -1],
            [0, float("nan"), 1],
            [0, float("inf"), 1],
        )
    ):
        rejected("invalid_range_" + str(k), band, test)

    for key, value in {
        "NRST/open_gap_v": 2.99,
        "NRST/supply_v": 12.1,
        "NRST/closed_steady_ma": 0.01,
        "NRST/ambient_c": 70.1,
        "BOOT0/rh_pct": 61,
        "BOOT0/surface_above_frost_or_dew_k": 0,
        "NRST/valid_window_us": 0.299,
        "NRST/dwell_us": 5000,
        "NRST/inrush_uj": 2.01,
        "BOOT0/alternate_stable_end_us": 0.11,
        "BOOT0/low_at_pin_v": -0.01,
        "NRST/modeled_load_nf": 94,
        "BOOT0/dynamic_rated_cycles": 99,
        "USART1/peer_baud": 119000,
        "USART2/line_error_ppm": 30000,
        "USART2/idle_glitch_noise_margin_v": 0,
        "USART1/stop_bit_completion_margin_ns": -1,
        "USART2.TX.out/current_ma": 8.01,
        "USART1.RX.in/opposing_bias_ma": 2,
        "USART2.TX.out/vih_v": 3.2,
        "USART2.RX.in/low_path_delta_v": 1,
        "USART1.RX.in/receiver_floor_v": 0.1,
        "SWD.SWDIO.in/source_rating_ma": 1,
        "SWD.SWDIO.out/load_pf": 21,
        "USART2/brr": 278.5,
        "USART1/brr": 279,
        "USART1/host_tolerance_ppm": 33301,
        "SWD/turnaround_margin_ns": -1,
        "board/vddio2_source_margin_ma": -1,
    }.items():
        x = deepcopy(fake)
        x["bands"][key]["interval"] = [value, value, 0]
        check("fails_" + key, decide(x)["status"] == "FAIL")
    for key, stress in (
        ("SWD.SWCLK.in/reference_v", -0.051),
        ("BOOT0/reference_v", 0.051),
        ("NRST/closed_path_ohm", 1.11),
    ):
        x = deepcopy(fake)
        x["bands"][key]["interval"] = [stress, stress, 0]
        if key.startswith("SWD."):
            for lvl, centre in (("low", 0.2), ("high", 3.2)):
                x["bands"]["SWD.SWCLK.in/" + lvl + "_at_receiver_v"]["interval"] = [
                    centre - 0.08,
                    centre + 0.08,
                    0,
                ]
        check("scope_" + key, decide(x)["status"] == "UNKNOWN")
    bad = deepcopy(fake)
    bad["bands"]["NRST/valid_window_us"]["interval"] = [0.3, 0.3, 1e-20]
    check("outward_error_at_limit", decide(bad)["status"] == "FAIL")
    bad["bands"]["NRST/valid_window_us"]["interval"] = [0.3, 0.3, 0]
    check("exact_reset_threshold", decide(bad)["status"] == "PASS")
    # Check each scalar separately and ensure a surviving violation takes precedence.
    droppable = []
    for k in list(fake["bands"]):
        row = fake["bands"].pop(k)
        if decide(fake)["status"] != "UNKNOWN":
            droppable.append(k)
        fake["bands"][k] = row
    check("no_optional_scalar", not droppable)
    bad = deepcopy(fake)
    del bad["bands"]["USART1/host_baud"]
    bad["bands"]["BOOT0/closed_steady_ma"]["interval"] = [60, 61, 0]
    check("missing_and_violation", decide(bad)["status"] == "FAIL")
    return dict(
        controls=checks,
        total=len(checks),
        individual_omissions=len(fake["bands"]),
        identity=binding["identity"],
        scope="Reachability and rejection tests only. No synthetic inputs admitted to the design.",
    )
