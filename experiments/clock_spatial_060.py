"""Requalify reviewed fitted F0 transitions using two independent line envelopes.
No JSON ingress: bounds here must already be matched to the reviewed registry.
"""

from math import inf, nextafter

LINE_KEYS = "rise_ns fall_ns output_fall_ns wide_ns wide_fall_ns release_ns release_to_high_ns recross_margin_ns".split()
COMMON = "bus_pf controller_vdd_v scl_pull_v sda_pull_v peer_vdd_v logic_low_margin_v logic_high_margin_v absolute_tick_ns filter_ns rise_ns fall_ns output_fall_ns".split()
LINES = ("scl", "sda")


def required():
    return set(COMMON) | {p + "_" + k for p in LINES for k in LINE_KEYS}


def extension(bands):
    return any(key == "bus_pf" or key.startswith(("scl_", "sda_")) for key in bands)


def violations(bands, earliest, output_limit):
    rules = {key: (0, inf) for key in ("logic_low_margin_v", "logic_high_margin_v")}
    for name in LINES:
        for key, lower, upper in [
            ("rise_ns", 20, 300),
            ("fall_ns", earliest, 300),
            ("output_fall_ns", earliest, output_limit),
            ("recross_margin_ns", 0, inf),
        ]:
            rules[name + "_" + key] = (lower, upper)
    return [
        k
        for k, (a, b) in rules.items()
        if k in bands and not a <= bands[k][0] <= bands[k][1] <= b
    ]


def requalify(t, bands):
    """Return a certified edge interval and *additional* necessary service check."""
    c = t["contract"]
    z = c["clock_tree"]["selected"]
    rc = c["electrical"]
    rails = c["limits"]["rail_v"]
    target = c["limits"]["bus_hz"]
    if (
        required() - bands.keys()
        or rc["total_pf"] != 120
        or tuple(bands["bus_pf"]) != (120, 120)
    ):
        return None

    def inside(k, r):
        return r[0] <= bands[k][0] <= bands[k][1] <= r[1]

    sink = rc["sink"]
    floor = sink["required_min_bus_fall_ns"]
    if (
        z["analog_filter"] is not False
        or z["pclk_hz"] != 32_000_000
        or target != 400000
        or any(
            not inside(k, rails)
            for k in ["controller_vdd_v", "scl_pull_v", "sda_pull_v", "peer_vdd_v"]
        )
        or min(bands[k][0] for k in ["logic_high_margin_v", "logic_low_margin_v"]) < 0
        or not inside("rise_ns", (20, 300))
        or not inside("fall_ns", (floor, min(sink["assumed_bus_fall_ns"], 300)))
        or not inside("output_fall_ns", (floor, c["limits"]["output_fall_max_ns"]))
        or not inside("absolute_tick_ns", z["tick_ns"])
        or not inside("filter_ns", z["digital_filter_ns"])
    ):
        return None
    for line in LINES:

        def get(k, prefix=line):
            return bands[prefix + "_" + k]

        if (
            any(not 0 <= get(k)[0] <= get(k)[1] for k in LINE_KEYS)
            or get("recross_margin_ns")[0] <= 0
            or get("wide_ns")[1] < get("rise_ns")[1]
            or get("wide_fall_ns")[1] < get("fall_ns")[1]
            or get("release_to_high_ns")[1]
            < max(get("rise_ns")[1], get("release_ns")[1])
            or any(
                not inside(line + "_" + k, bands[k])
                for k in ("rise_ns", "fall_ns", "output_fall_ns")
            )
        ):
            return None
    d, p, h, lw, sd, sc = [
        z[k] for k in ("dnf", "presc", "sclh", "scll", "sdadel", "scldel")
    ]
    if not (
        1 <= d <= 15
        and 0 <= p <= 15
        and 0 <= sd <= 15
        and 0 <= sc <= 15
        and 0 <= h <= 255
        and 0 <= lw <= 255
    ):
        return None
    high, low, setup, hold = [n * (p + 1) for n in (h + 1, lw + 1, sc + 1, sd)]
    n = high + low + 2 * d + 4
    a, b = bands["absolute_tick_ns"]

    def lower(x):
        return nextafter(x, -inf)

    def upper(x):
        return nextafter(x, inf)

    def early(x):
        return lower(x * a)

    def late(x):
        return upper(x * b)

    worst_fall = max(300, bands["scl_wide_fall_ns"][1], bands["sda_wide_fall_ns"][1])
    worst_slew = max(worst_fall, bands["sda_wide_ns"][1], bands["scl_rise_ns"][1])
    latency = late(hold + d + 4)
    if (
        n != 80
        or low <= hold + setup
        or a <= 0
        or b > 100
        or late(d + 4) >= 1300
        or bands["filter_ns"][0] < 50
        or early(d) < 50
        or not inside("filter_ns", (early(d), late(d)))
        or early(hold + d + 3) < worst_fall
        or upper(latency + worst_slew) > 900
        or lower(early(setup) - 100) < worst_slew
        or early(high) < 600
        or early(low) < 1300
        or lower(early(high + d + 2) - 600) < bands["scl_wide_ns"][1]
        or lower(early(low + d + 2) - 1300) < bands["scl_wide_fall_ns"][1]
        or lower(early(n) + bands["scl_release_ns"][0]) < 2500
        or upper(latency + bands["sda_release_to_high_ns"][1]) > 900
        or upper(
            upper(latency + 260)
            + max(bands["sda_wide_ns"][1], bands["sda_output_fall_ns"][1])
        )
        > 900
    ):
        return None
    lo = lower(lower(early(n) + bands["scl_rise_ns"][0]) + bands["scl_fall_ns"][0])
    hi = upper(upper(late(n + 2) + bands["scl_rise_ns"][1]) + bands["scl_fall_ns"][1])
    return bands["rise_ns"], lo <= 2500 <= hi
