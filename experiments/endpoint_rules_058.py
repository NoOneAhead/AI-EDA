"""Evidence requirements on the installed F072 controller, independent of claims."""

from fractions import Fraction as Q


def need(value, tag):
    if not value:
        raise ValueError(tag)


def q(v):
    need(type(v) in (float, int, Q), "non-numeric bound")
    return Q(str(v))


def band(b):
    need(isinstance(b, list) and len(b) == 3, "[lower, upper, error]")
    a, z, e = map(q, b)
    need(a <= z and e >= 0, "reversed or negative uncertainty")
    return (a - e, z + e)


class Sheet:
    """Signed margins are evaluated with exact rational arithmetic before display."""

    def __init__(self, data):
        self.data = data
        self.rows = {}
        self.keys = set()

    def check(self, prefix, rule, keys, fn, *, strict=False):
        code = prefix + "/" + rule
        need(code not in self.rows, "duplicate rule")
        names = [prefix + "/" + k for k in keys.split()]
        self.keys.update(names)
        absent = [k for k in names if k not in self.data]
        if absent:
            self.rows[code] = dict(status="UNKNOWN", missing=absent)
            return
        margin = fn(*(band(self.data[k]) for k in names))
        need(isinstance(margin, (Q, int)), "invalid margin")
        ok = margin > 0 if strict else margin >= 0
        self.rows[code] = dict(
            status="PASS" if ok else "FAIL", margin=float(margin), strict=strict
        )

    def within(self, prefix, k, lo=None, hi=None, strict=False, scope=False):
        def margin(b):
            candidates = []
            if lo is not None:
                candidates.append(b[0] - q(lo))
            if hi is not None:
                candidates.append(q(hi) - b[1])
            return min(candidates)

        self.check(prefix, k, k, margin, strict=strict)
        row = self.rows[prefix + "/" + k]
        if scope and row["status"] == "FAIL":
            row.update(status="UNKNOWN", scope_exceeded=True)

    def close(self):
        need(self.data.keys() <= self.keys, "unrecognized endpoint evidence")
        missing = [k for k, v in self.rows.items() if v["status"] == "UNKNOWN"]
        fail = [k for k, v in self.rows.items() if v["status"] == "FAIL"]
        return dict(
            status="FAIL" if fail else "UNKNOWN" if missing else "PASS",
            failed=fail,
            pending=missing,
            checks=self.rows,
        )


def switches(t, rail, limits):
    for name in ("NRST", "BOOT0"):
        # DUT ambient is not the ambient air at a contact. Humidity is conditional.
        t.within(name, "ambient_c", *limits["ambient_c"])
        t.within(name, "rh_pct", 0, limits["max_rh_pct"])
        t.check(
            name,
            "humidity_window",
            "ambient_c rh_pct",
            lambda c, h: h[0] - 35 if c[0] <= 35 and c[1] >= 5 else h[0],
        )
        t.within(name, "surface_above_frost_or_dew_k", 0, strict=True)
        t.within(name, "reference_v", -0.05, 0.05, scope=True)
        t.within(name, "open_gap_v", *limits["resistive_v"])
        t.within(name, "supply_v", *limits["resistive_v"])
        t.within(name, "closed_steady_ma", *limits["resistive_ma"])
        t.within(name, "closed_path_ohm", 0, 1.1, scope=True)
        t.within(name, "contact_leakage_abs_ua", 0)
        t.check(
            name,
            "leakage_coverage_ua",
            "contact_leakage_abs_ua modeled_leakage_limit_ua",
            lambda e, lmt: lmt[0] - e[1],
        )
        t.within(name, "settle_us", 0)
        t.check(
            name,
            "bounce_and_hold_us",
            "dwell_us settle_us valid_window_us",
            lambda d, s, w: min(d[0] - 1000 * limits["bounce_ms"] - s[1] - w[1], w[0]),
            strict=True,
        )
        # The independent model must cover the actual pulse and contact energy.
        # A resistive-only rating cannot populate these limits.
        for unit in ("ma", "uj"):
            t.within(name, "inrush_" + unit, 0)
            t.check(
                name,
                "pulse_margin_" + unit,
                "inrush_" + unit + " pulse_rating_" + unit,
                lambda x, r: r[0] - x[1],
            )
        t.within(name, "activation_cycles", 0)
        t.check(
            name,
            "capacitive_life",
            "activation_cycles dynamic_rated_cycles",
            lambda a, r: r[0] - a[1],
        )
        low, high = rail
        boot = name == "BOOT0"
        floor, ceil = (0, q(5.5)) if boot else (-q(0.3), low + q(0.3))
        vil = q(0.3) * low + (-q(0.3) if boot else q(0.07))
        vih = q(0.2) * high + q(0.95) if boot else q(0.445) * high + q(0.398)
        t.within(name, "low_at_pin_v", floor, vil)
        t.within(name, "high_at_pin_v", vih, ceil)
        t.within(name, "including_edges_v", floor, ceil)
        t.check(
            name,
            "edges_cover_states_v",
            "including_edges_v low_at_pin_v high_at_pin_v",
            lambda e, low_side, h: min(low_side[0] - e[0], e[1] - h[1]),
        )
    # NRST table 56, 300 ns is a design-simulation limit restricted to this rail.
    t.within("NRST", "effective_cap_nf", 0, strict=True)
    t.check(
        "NRST",
        "cap_model_nf",
        "effective_cap_nf modeled_load_nf",
        lambda actual, model: min(actual[0] - model[0], model[1] - actual[1]),
    )
    t.within("NRST", "valid_window_us", q(0.3))
    t.within("NRST", "reset_after_supply_ready_us", 0)
    t.within("NRST", "debugger_release_margin_v", 0)
    t.within("NRST", "external_sink_capacity_margin_ma", 0)
    t.within("NRST", "internal_pull_envelope_margin_ua", 0)
    t.within("BOOT0", "valid_window_us", 0, strict=True)
    for state in ("main", "alternate"):
        t.check(
            "BOOT0",
            state + "_fourth_sysclk_us",
            state + "_stable_start_us fourth_sysclk_us " + state + "_stable_end_us",
            lambda a, c, b: min(c[0] - a[1], b[0] - c[1]),
            strict=True,
        )
    t.within("BOOT0", "fourth_sysclk_us", 0, strict=True)


def port(t, key, host_tx, rail):
    """All voltage offsets refer to the direction from driver to receiver."""
    vmin, vmax = rail
    t.within(key, "reference_v", -0.05, 0.05, scope=True)
    t.within(key, "load_pf", 0)
    t.check(key, "capacitive_limit_pf", "load_pf allowed_pf", lambda a, b: b[0] - a[1])
    t.within(key, "current_ma", 0, 8)
    t.within(key, "receiver_leakage_abs_ma", 0)
    t.within(key, "opposing_bias_ma", 0)
    t.check(
        key,
        "included_bias_ma",
        "current_ma receiver_leakage_abs_ma opposing_bias_ma",
        lambda c, low_side, b: c[1] - low_side[1] - b[1],
    )
    for direction in ("sink", "source"):
        t.check(
            key,
            direction + "_capacity_ma",
            "current_ma " + direction + "_rating_ma",
            lambda c, r: r[0] - c[1],
        )
    # The wire interval must include all DC losses and both signed transport extrema.
    for level in ("low", "high"):
        t.check(
            key,
            level + "_transfer_v",
            level
            + "_at_driver_v "
            + level
            + "_path_delta_v reference_v "
            + level
            + "_at_receiver_v",
            lambda a, b, g, c: min(
                a[0] + b[0] - g[1] - c[0], c[1] - a[1] - b[1] + g[0]
            ),
        )
        t.check(
            key,
            level + "_absolute_v",
            "including_edges_v " + level + "_at_receiver_v",
            lambda a, b: min(b[0] - a[0], a[1] - b[1]),
        )
    t.check(
        key,
        "receiver_operating_limits_v",
        "including_edges_v receiver_floor_v receiver_ceiling_v",
        lambda a, b, c: min(a[0] - b[1], c[0] - a[1]),
    )
    if host_tx:
        t.within(key, "low_at_driver_v", 0, 0.4)
        t.within(key, "high_at_driver_v", vmin - q(0.4), vmax)
        t.check(
            key,
            "low_level_v",
            "low_at_receiver_v vil_v",
            lambda low_side, r: r[0] - low_side[1],
            strict=True,
        )
        t.check(
            key,
            "high_level_v",
            "high_at_receiver_v vih_v",
            lambda h, r: h[0] - r[1],
            strict=True,
        )
        t.check(
            key,
            "peer_threshold_order",
            "vil_v vih_v",
            lambda low_side, h: h[0] - low_side[1],
            strict=True,
        )
    else:
        t.within(key, "low_at_receiver_v", None, q(0.3) * vmin, strict=True)
        t.within(key, "high_at_receiver_v", q(0.7) * vmax, None, strict=True)
        t.within(key, "including_edges_v", -0.3, vmin + q(0.3))
    t.within(key, "setup_margin_ns", 0)
    t.within(key, "hold_margin_ns", 0)
    t.within(key, "startup_backdrive_margin_ua", 0)


def divisor(b):
    return (
        b[0] if b[0] == b[1] and b[0].denominator == 1 and 16 <= b[0] <= 65535 else None
    )


def rate_enclosure(clock, brr, host):
    n = divisor(brr)
    return min(clock[0] / n - host[0], host[1] - clock[1] / n) if n else -1


def rx_limit(brr, m):
    # RM0091 T107–108. 8-N-1, OVER8=0, ONEBIT=0, no wakeup.
    n = divisor(brr)
    return (37500 if n % 16 == 0 else 33300) - m[1] if n else -1


def assess(values, wiring, voltage, limits):
    sheet = Sheet(values)
    lo, hi = rail = tuple(map(q, voltage))
    need(q(2.7) < lo <= hi < q(3.6), "unsupported NRST table 56 range")
    switches(sheet, rail, limits)
    for unit, signals in wiring.items():
        for signal, route in signals.items():
            for direction in route["directions"]:
                port(
                    sheet,
                    unit + "." + signal + "." + direction,
                    direction == "out",
                    rail,
                )
        sheet.within(unit, "peer_supply_v", 0, strict=True)
        sheet.check(
            unit,
            "peer_rail_limits_v",
            "peer_supply_v min_supply_v max_supply_v",
            lambda a, b, c: min(a[0] - b[1], c[0] - a[1]),
        )
        if unit == "SWD":
            sheet.within(unit, "clock_hz", 0, strict=True)
            sheet.check(
                unit,
                "clock_limit_hz",
                "clock_hz max_clock_hz",
                lambda a, b: b[0] - a[1],
            )
            sheet.within(unit, "turnaround_margin_ns", 0)
            sheet.within(unit, "reset_bias_margin_ua", 0)
        else:
            # Asynchronous direction-specific rate mismatch. Neither a canned
            # peer budget nor the diagnostic baud rate can satisfy the bounds.
            sheet.within(unit, "pclk_hz", 0, 48000000)
            sheet.check(unit, "baud_enclosure", "pclk_hz brr host_baud", rate_enclosure)
            sheet.check(unit, "rm0091_limit_ppm", "brr host_tolerance_ppm", rx_limit)
            for k in ("host_baud", "peer_baud"):
                sheet.within(unit, k, 0, strict=True)
            for k in ("host_tolerance_ppm", "peer_tolerance_ppm"):
                sheet.within(unit, k, 0, strict=True)
            sheet.within(unit, "line_error_ppm", 0)
            for side, tx, rx in (("host", "peer", "host"), ("peer", "host", "peer")):

                def mismatch(x, y, allowed, error):
                    if min(x[0], y[0]) <= 0:
                        return -1
                    peak = max(abs(x[0] / y[1] - 1), abs(x[1] / y[0] - 1))
                    return allowed[0] - peak * 1000000 - error[1]

                sheet.check(
                    unit,
                    side + "_rate_margin_ppm",
                    tx
                    + "_baud "
                    + rx
                    + "_baud "
                    + side
                    + "_tolerance_ppm line_error_ppm",
                    mismatch,
                    strict=True,
                )
            sheet.within(unit, "idle_glitch_noise_margin_v", 0, strict=True)
            sheet.within(unit, "stop_bit_completion_margin_ns", 0)
    for key in (
        "simultaneous_source_margin_ma",
        "simultaneous_sink_margin_ma",
        "vddio2_source_margin_ma",
        "power_sequence_margin_v",
        "reset_sequence_margin_ns",
        "io_ground_coverage_mv",
    ):
        sheet.within("board", key, 0)
    return sheet.close()
